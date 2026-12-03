"""Lossless snapshots of the administrative rows shared by SQLite and Dolt."""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "admin" / "tools"))
import decision_store
import schema as admin_schema


KEY_LENGTH = 512
INTEGER_MIN = -(2 ** 63)
INTEGER_MAX = 2 ** 63 - 1


class ProjectionConflict(ValueError):
    """Working SQLite data diverged from the expected projection."""


IDENTITY = '_local_dolt_projection'


def binding(db):
    if not db.is_file():
        return None
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
        if not con.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (IDENTITY,)).fetchone():
            return None
        rows = con.execute(f'SELECT project_id FROM {IDENTITY}').fetchall()
        if len(rows) != 1:
            raise ProjectionConflict('Invalid local Dolt projection identity')
        return rows[0][0]


def bind(db, project_id):
    if not db.is_file():
        raise ProjectionConflict('Cannot bind a missing SQLite projection')
    with closing(sqlite3.connect(str(db))) as con, con:
        con.execute('BEGIN IMMEDIATE')
        con.execute(f'CREATE TABLE IF NOT EXISTS {IDENTITY} (project_id TEXT PRIMARY KEY)')
        rows = con.execute(f'SELECT project_id FROM {IDENTITY}').fetchall()
        if rows and rows != [(project_id,)]:
            raise ProjectionConflict('SQLite projection belongs to another project')
        if not rows:
            con.execute(f'INSERT INTO {IDENTITY} VALUES (?)', (project_id,))


@dataclass(frozen=True)
class Table:
    fields: tuple[str, ...]
    types: tuple[str, ...]
    key: tuple[str, ...]
    unique: tuple[tuple[str, ...], ...]
    sqlite_key: tuple[str, ...]


def _table(fields, integers, *, key=("id",), unique=(), sqlite_key=None):
    fields = tuple(fields.split())
    return Table(fields, tuple("int" if field in integers else "text" for field in fields),
                 key, unique, sqlite_key or key)


TABLES = {
    "journal": _table("id at owner action subject note", ("id",)),
    "tasks": _table("id at owner kind title rounds outcome note", ("id", "rounds")),
    "runs": _table("id folder subject orderedBy assignedTo status createdAt updatedAt note",
                   ("id",), key=("folder",), unique=(("id",),), sqlite_key=("id",)),
    "chats": _table("name subject startedAt", (), key=("name",)),
    "decisions": _table("id at goal text ref status scope updatedAt supersededBy", ("id", "supersededBy")),
    "decision_events": _table("id decisionId at actor statusFrom statusTo note ref replacementId",
                              ("id", "decisionId", "replacementId")),
    "messages": _table("id at sender recipient subject body readAt threadId replyTo kind ref",
                       ("id", "threadId", "replyTo")),
    "message_reads": _table("msgId chat at", ("msgId",), key=("msgId", "chat")),
}


def _dolt_ddl(table, spec):
    def columns(fields):
        return ", ".join(f"`{field}`" for field in fields)

    keyed = {*spec.key, *(field for fields in spec.unique for field in fields)}
    definitions = []
    for field, kind in zip(spec.fields, spec.types):
        datatype = "BIGINT" if kind == "int" else f"VARCHAR({KEY_LENGTH})" if field in keyed else "LONGTEXT"
        definitions.append(f"`{field}` {datatype}" + (" NOT NULL" if field in keyed else ""))
    definitions.append(f"PRIMARY KEY ({columns(spec.key)})")
    definitions.extend(f"UNIQUE KEY ({columns(fields)})" for fields in spec.unique)
    return (f"CREATE TABLE `{table}` (" + ", ".join(definitions)
            + ") CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;\n")


DOLT_DDL = "".join(_dolt_ddl(table, spec) for table, spec in TABLES.items())


def empty():
    return {table: [] for table in TABLES}


def key(table, row):
    return tuple(row[field] for field in TABLES[table].key)


def normalize(data):
    """Validate the portable row contract and return ordered rows without coercing values."""
    if not isinstance(data, dict) or data.keys() != TABLES.keys():
        raise ValueError("Dolt projection must contain exactly the supported administrative tables")
    normalized = empty()
    for table, spec in TABLES.items():
        if not isinstance(data[table], list):
            raise ValueError(f"{table}: expected a list of rows")
        keys = (spec.key, *spec.unique)
        required = {field for fields in keys for field in fields}
        seen = {fields: set() for fields in keys}
        for row in data[table]:
            if not isinstance(row, dict) or row.keys() != set(spec.fields):
                raise ValueError(f"{table}: unexpected row columns")
            for field, kind in zip(spec.fields, spec.types):
                value = row[field]
                if value is None and field not in required:
                    continue
                if kind == "int" and type(value) is int and INTEGER_MIN <= value <= INTEGER_MAX:
                    continue
                if kind == "text" and isinstance(value, str):
                    value.encode("utf-8")
                    if field not in required or len(value) <= KEY_LENGTH:
                        continue
                raise ValueError(f"{table}.{field}: value cannot be preserved by the Dolt projection")
            for fields, seen_keys in seen.items():
                identity = tuple(row[field] for field in fields)
                if identity in seen_keys:
                    raise ValueError(f"{table}: duplicate key ({', '.join(fields)})")
                seen_keys.add(identity)
            normalized[table].append({field: row[field] for field in spec.fields})
        normalized[table].sort(key=lambda row: key(table, row))
    return normalized


def _identifier(name):
    return '"' + name.replace('"', '""') + '"'


def _sqlite_columns(fields):
    return ", ".join(map(_identifier, fields))


def _connect_readonly(db):
    return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=180)


def _sqlite_tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _snapshot(con):
    tables = _sqlite_tables(con)
    if "_project_meta_schema" in tables:
        version = con.execute("SELECT version FROM _project_meta_schema WHERE component=?",
                              (admin_schema.COMPONENT,)).fetchone()
        if version is not None and (type(version[0]) is not int or not 0 <= version[0] <= admin_schema.VERSION):
            raise ValueError("SQLite administrative schema version is unsupported by the Dolt projection")
    result = empty()
    for table, spec in TABLES.items():
        info = con.execute(f"PRAGMA table_xinfo({_identifier(table)})").fetchall()
        actual = {row[1]: row[2].upper() for row in info}
        expected = {field: "INTEGER" if kind == "int" else "TEXT" for field, kind in zip(spec.fields, spec.types)}
        if table == "chats":
            expected["lastSeen"] = "TEXT"
        indexed_key = tuple(row[1] for row in sorted(info, key=lambda row: row[5]) if row[5])
        if table not in tables or actual != expected or indexed_key != spec.sqlite_key or any(row[6] for row in info):
            raise ValueError(f"{table}: incompatible SQLite columns or primary key; update the source schema first")
        rows = con.execute(f"SELECT {_sqlite_columns(spec.fields)} FROM {_identifier(table)}")
        result[table] = [dict(zip(spec.fields, row)) for row in rows]
    unique_indexes = con.execute('SELECT name FROM pragma_index_list(?) WHERE "unique" AND NOT partial', ("runs",))
    if not any(tuple(row[0] for row in con.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (name,)))
               == ("folder",) for (name,) in unique_indexes):
        raise ValueError("runs: incompatible SQLite schema; expected a unique folder")
    return normalize(result)


def snapshot(db: Path):
    """Read a single committed SQLite state, including WAL, without constructing missing tables."""
    with closing(_connect_readonly(db)) as con:
        con.execute("BEGIN")
        return _snapshot(con)


def backup(source: Path, destination: Path):
    """Copy one consistent committed state, including WAL and sqlite_sequence, to a new file."""
    with closing(_connect_readonly(source)) as before:
        with destination.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(destination, timeout=180)) as after:
                before.backup(after)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def _changes(table, before, after):
    old = {key(table, row): row for row in before[table]}
    new = {key(table, row): row for row in after[table]}
    return [(previous, new.get(row_key)) for row_key, previous in old.items() if previous != new.get(row_key)] + [
        (None, row) for row_key, row in new.items() if row_key not in old
    ]


def _write_changes(con, table, changes):
    spec = TABLES[table]
    where = " AND ".join(f"{_identifier(field)} = ?" for field in spec.key)
    target = _identifier(table)
    columns = _sqlite_columns(spec.fields)
    parameters = ", ".join("?" for _ in spec.fields)
    update_fields = tuple(field for field in spec.fields if field not in spec.key)
    assignments = ", ".join(f"{_identifier(field)} = ?" for field in update_fields)
    deletes = [key(table, previous) for previous, row in changes if row is None]
    if deletes:
        con.executemany(f"DELETE FROM {target} WHERE {where}", deletes)
    for previous, row in changes:
        if row is None:
            continue
        if previous is None:
            con.execute(f"INSERT INTO {target} ({columns}) VALUES ({parameters})", tuple(row.values()))
        else:
            values = tuple(row[field] for field in update_fields)
            con.execute(f"UPDATE {target} SET {assignments} WHERE {where}", values + key(table, previous))


def _audit_decisions(data, changes):
    affected = {row["id"] for pair in changes["decisions"] for row in pair if row is not None}
    affected.update(row["decisionId"] for pair in changes["decision_events"] for row in pair if row is not None)
    if not affected:
        return
    decisions = {row["id"]: (row["status"], row["scope"], row["supersededBy"]) for row in data["decisions"]}
    events = {}
    for row in data["decision_events"]:
        events.setdefault(row["decisionId"], []).append((row["statusFrom"], row["statusTo"], row["replacementId"]))
    referring = {identity for identity, (_, _, replacement) in decisions.items() if replacement in affected}
    for identity in sorted(affected | referring, key=lambda value: (value is None, value)):
        if identity not in decisions:
            if identity in events:
                raise ValueError(f"Decision {identity}: event without its decision")
            continue
        status, scope, replacement = decisions[identity]
        reasons = decision_store.audit_rows(status, replacement, events.get(identity, ()))
        if reasons:
            raise ValueError(f"Decision {identity}: {', '.join(reasons)}")
        visited = {identity}
        while replacement is not None:
            target = decisions.get(replacement)
            if (replacement in visited or target is None or target[0] not in ("accepted", "superseded")
                    or target[1] != scope or decision_store.audit_rows(target[0], target[2], events.get(replacement, ()))):
                raise ValueError(f"Decision {identity}: invalid replacement chain")
            visited.add(replacement)
            replacement = target[2]


def validate_changed_decisions(before, after):
    """Audit the changed decision histories in two normalized projections."""
    tables = ("decisions", "decision_events")
    changes = {table: _changes(table, before, after) for table in tables}
    _audit_decisions(after, changes)


def apply(db: Path, expected, incoming):
    """Apply the incoming projection iff the live rows still match the expected snapshot."""
    expected, incoming = normalize(expected), normalize(incoming)
    if not db.exists() and expected != empty():
        raise ProjectionConflict("SQLite projection is missing")
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db, timeout=180)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not _sqlite_tables(con).intersection(TABLES):
            if expected != empty():
                raise ProjectionConflict("SQLite projection has no authoritative tables")
            admin_schema.ensure(con)
        current = _snapshot(con)
        if current == incoming:
            return
        if current != expected:
            raise ProjectionConflict("SQLite authoritative rows changed after the expected snapshot")
        changes = {table: _changes(table, current, incoming) for table in TABLES}
        _audit_decisions(incoming, changes)
        for table, rows in changes.items():
            _write_changes(con, table, rows)
        if _snapshot(con) != incoming:
            raise ProjectionConflict("SQLite changed the authoritative rows during projection")

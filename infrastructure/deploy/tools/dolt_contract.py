"""Declarative, Git-pinned subject data for a direct Dolt project."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re

from dolt_native import GRAPH_TABLES
from dolt_projection import TABLES

CONTRACT = 'index/db-native.json'
_IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,62}\Z')
_TYPE = re.compile(r'bigint|text|varchar\(([1-9][0-9]{0,3})\)\Z')
_QUOTED = re.compile(r"""'(?:''|\\.|[^'\\])*'|`(?:``|[^`])*`|"(?:\\"|""|[^"])*" """, re.VERBOSE)
ALPHABET = ' CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin'


def identifier(name):
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
        raise ValueError(f'Invalid native dataset identifier: {name!r}')
    return name


def quote(name):
    return '`' + identifier(name) + '`'


def _keys(data, required, optional=()):
    if not isinstance(data, dict) or not set(required) <= data.keys() or data.keys() - set(required) - set(optional):
        raise ValueError('Invalid fields in native dataset contract')


def _list(data):
    if not isinstance(data, list):
        raise ValueError('Native dataset contract requires an array')
    return data


def _distinct(names):
    items = tuple(map(identifier, names))
    if len({name.casefold() for name in items}) != len(items):
        raise ValueError('Duplicate native dataset identifiers')
    return items


def _select(value):
    if not isinstance(value, str) or not re.match(r'\s*SELECT\b', value, re.I):
        raise ValueError('A native view or invariant requires a SELECT statement')
    plain = _QUOTED.sub(' ', value)
    if re.search(r';|--|/\*|#|\b(?:INTO|OUTFILE|DUMPFILE|LOAD_FILE|CALL)\b|\bdolt_', plain, re.I):
        raise ValueError('Only a single read-only query is allowed here')
    return value.strip()


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool

    @property
    def ddl(self):
        sql_type = 'LONGTEXT' if self.type == 'text' else self.type.upper()
        return f'{quote(self.name)} {sql_type}' + ('' if self.nullable else ' NOT NULL')


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    unique_keys: tuple[tuple[str, ...], ...]
    auto_increment: str | None

    @property
    def fields(self):
        return tuple(column.name for column in self.columns)

    @property
    def ddl(self):
        columns = [column.ddl + (' AUTO_INCREMENT' if column.name == self.auto_increment else '')
                   for column in self.columns]
        columns.append('PRIMARY KEY (' + ', '.join(map(quote, self.primary_key)) + ')')
        for i, key in enumerate(self.unique_keys, 1):
            columns.append(f'UNIQUE KEY `subject_key_{i}` (' + ', '.join(map(quote, key)) + ')')
        return f'CREATE TABLE {quote(self.name)} (' + ', '.join(columns) + ')' + ALPHABET


@dataclass(frozen=True)
class NativeContract:
    checksum: str
    expected_definitions: str | None
    tables: tuple[Table, ...]
    views: tuple[tuple[str, str], ...]
    checks: tuple[tuple[str, str], ...]
    discard: dict[str, str]
    legacy_sets: tuple[str, ...]

    @property
    def table_names(self):
        return tuple(table.name for table in self.tables)

    @property
    def view_names(self):
        return tuple(name for name, _ in self.views)

    @property
    def ddl(self):
        tables = [table.ddl for table in self.tables]
        views = [f'CREATE VIEW {quote(name)} AS {query}' for name, query in self.views]
        return ';\n'.join(tables + views) + ';\n'


def _table(row):
    _keys(row, ('name', 'columns', 'primaryKey'), ('uniqueKeys', 'autoIncrement'))
    name = identifier(row['name'])
    columns = []
    for data in _list(row['columns']):
        _keys(data, ('name', 'type', 'nullable'))
        kind = data['type']
        match = _TYPE.fullmatch(kind) if isinstance(kind, str) else None
        if not match or (match[1] and int(match[1]) > 768) or type(data['nullable']) is not bool:
            raise ValueError(f'Unsupported type or nullability in {name}')
        columns.append(Column(identifier(data['name']), kind, data['nullable']))
    fields = dict(zip(_distinct(c.name for c in columns), columns))
    primary = _distinct(_list(row['primaryKey']))
    unique = tuple(_distinct(_list(key)) for key in _list(row.get('uniqueKeys', [])))
    for key in (primary, *unique):
        if not key or any(col not in fields or fields[col].type == 'text' or fields[col].nullable for col in key):
            raise ValueError(f'{name}: keys require declared non-null, indexable columns')
    auto = row.get('autoIncrement')
    if auto is not None and (primary != (auto,) or fields[auto].type != 'bigint'):
        raise ValueError(f'{name}: autoIncrement must name an integer primary key')
    return Table(name, tuple(columns), primary, unique, auto)


def _queries(data):
    pairs = []
    for row in _list(data):
        _keys(row, ('name', 'query'))
        pairs.append((identifier(row['name']), _select(row['query'])))
    _distinct(name for name, _ in pairs)
    return tuple(pairs)


def parse_contract(raw):
    data = json.loads(raw)
    _keys(data, ('version', 'tables', 'views'), ('checks', 'definitionsSha256', 'sqliteDiscard', 'legacySets'))
    if type(data['version']) is not int or data['version'] != 1:
        raise ValueError('Unsupported native dataset contract version')
    tables = tuple(_table(row) for row in _list(data['tables']))
    views = _queries(data['views'])
    checks = _queries(data.get('checks', []))
    names = _distinct([*TABLES, *GRAPH_TABLES, *(t.name for t in tables), *(name for name, _ in views)])
    if not tables or any(name.casefold().startswith(('_project_meta', 'dolt_', 'sqlite_')) for name in names):
        raise ValueError('Native tables or views use reserved identifiers')
    discard = data.get('sqliteDiscard', {})
    if not isinstance(discard, dict) or any(not identifier(name) or not isinstance(reason, str) or not reason.strip()
                                           for name, reason in discard.items()):
        raise ValueError('Each discarded SQLite object needs a migration reason')
    if set(discard) & set(names):
        raise ValueError('SQLite migration cannot both import and discard the same object')
    legacy = _distinct(_list(data.get('legacySets', [])))
    expected = data.pop('definitionsSha256', None)
    if expected is not None and (not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected)):
        raise ValueError('Invalid Git-pinned native schema fingerprint')
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return NativeContract(hashlib.sha256(canonical).hexdigest(), expected, tables, views, checks, discard, legacy)

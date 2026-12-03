"""Версия административной схемы и её миграции в общей базе. Теги: архитектура, индекс"""
import json
import sqlite3

VERSION = 4
COMPONENT = "project-meta"
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, owner TEXT, action TEXT, subject TEXT, note TEXT)",
    "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, owner TEXT, kind TEXT, title TEXT, rounds INTEGER, outcome TEXT, note TEXT)",
    "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT UNIQUE, subject TEXT, orderedBy TEXT, assignedTo TEXT, status TEXT, createdAt TEXT, updatedAt TEXT, note TEXT)",
    "CREATE TABLE IF NOT EXISTS chats (name TEXT PRIMARY KEY, subject TEXT, startedAt TEXT, lastSeen TEXT)",
    # решения владельца - отдельно от сырого журнала сессии (П31а, 30.09.2026)
    "CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, goal TEXT, text TEXT, ref TEXT, status TEXT DEFAULT 'legacy', scope TEXT DEFAULT '', updatedAt TEXT, supersededBy INTEGER)",
    "CREATE TABLE IF NOT EXISTS decision_events (id INTEGER PRIMARY KEY AUTOINCREMENT, decisionId INTEGER, at TEXT, actor TEXT, statusFrom TEXT, statusTo TEXT, note TEXT, ref TEXT, replacementId INTEGER)",
    "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, sender TEXT, recipient TEXT, subject TEXT, body TEXT, readAt TEXT, threadId INTEGER, replyTo INTEGER, kind TEXT DEFAULT 'info', ref TEXT DEFAULT '')",
    # Прочтение - у каждого чата своё: письмо «всем» иначе пропадало у остальных, как только
    # его прочитал первый. readAt остаётся отметкой для писем в один адрес.
    "CREATE TABLE IF NOT EXISTS message_reads (msgId INTEGER, chat TEXT, at TEXT, PRIMARY KEY (msgId, chat))",
    "CREATE TABLE IF NOT EXISTS tools (name TEXT PRIMARY KEY, kind TEXT, summary TEXT, params TEXT, deprecated INTEGER, usesIndex INTEGER, usesPaths INTEGER)",
    "CREATE TABLE IF NOT EXISTS docs (kind TEXT, name TEXT, path TEXT, title TEXT, summary TEXT, PRIMARY KEY (kind, name))",
    "CREATE TABLE IF NOT EXISTS tags (kind TEXT, name TEXT, tag TEXT, source TEXT, PRIMARY KEY (kind, name, tag))",
    "CREATE TABLE IF NOT EXISTS tag_vocab (tag TEXT PRIMARY KEY, meaning TEXT, stems TEXT)",
]


def validate_dump(path):
    if path.exists():
        validate_dump_text(path.read_text(encoding="utf-8"))


def validate_dump_text(exported):
    for line in exported.split("\n"):
        if line.strip():
            row = json.loads(line)
            if row.get("component") == COMPONENT and int(row.get("version", 0)) > VERSION:
                raise RuntimeError("выгрузка использует более новую административную схему: обнови общий набор")


def initial(con):
    for sql in SCHEMA:
        con.execute(sql)
    # Старая база может иметь таблицу, но не позднее добавленную колонку.
    reference = sqlite3.connect(":memory:")
    try:
        for sql in SCHEMA:
            reference.execute(sql)
        tables = [row[0] for row in reference.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            actual = {row[1] for row in con.execute('PRAGMA table_info("%s")' % table)}
            for _, name, kind, _, default, pk in reference.execute('PRAGMA table_info("%s")' % table):
                if name in actual:
                    continue
                if pk:
                    raise RuntimeError("несовместимая таблица %s: отсутствует ключ %s" % (table, name))
                column = '"%s" %s' % (name, kind)
                if default is not None:
                    column += " DEFAULT " + default
                con.execute('ALTER TABLE "%s" ADD COLUMN %s' % (table, column))
    finally:
        reference.close()


def threaded_mail(con):
    columns = {row[1] for row in con.execute("PRAGMA table_info(messages)")}
    for name, kind in (("threadId", "INTEGER"), ("replyTo", "INTEGER"), ("kind", "TEXT DEFAULT 'info'"), ("ref", "TEXT DEFAULT ''")):
        if name not in columns:
            con.execute('ALTER TABLE messages ADD COLUMN "%s" %s' % (name, kind))


def decision_lifecycle(con):
    con.execute(next(sql for sql in SCHEMA if sql.startswith("CREATE TABLE IF NOT EXISTS decisions ")))
    columns = {row[1] for row in con.execute("PRAGMA table_info(decisions)")}
    for name, kind in (("status", "TEXT DEFAULT 'legacy'"), ("scope", "TEXT DEFAULT ''"),
                       ("updatedAt", "TEXT"), ("supersededBy", "INTEGER")):
        if name not in columns:
            con.execute('ALTER TABLE decisions ADD COLUMN "%s" %s' % (name, kind))
    con.execute(next(sql for sql in SCHEMA if sql.startswith("CREATE TABLE IF NOT EXISTS decision_events ")))


def decision_replacements(con):
    columns = {row[1] for row in con.execute("PRAGMA table_info(decision_events)")}
    if "replacementId" not in columns:
        con.execute("ALTER TABLE decision_events ADD COLUMN replacementId INTEGER")


MIGRATIONS = {1: initial, 2: threaded_mail, 3: decision_lifecycle, 4: decision_replacements}


def ensure(con):
    # SAVEPOINT включает DDL в транзакцию и не коммитит транзакцию вызывающего кода.
    con.execute("SAVEPOINT project_meta_migration")
    try:
        con.execute("CREATE TABLE IF NOT EXISTS _project_meta_schema (component TEXT PRIMARY KEY, version INTEGER NOT NULL)")
        row = con.execute("SELECT version FROM _project_meta_schema WHERE component=?", (COMPONENT,)).fetchone()
        version = row[0] if row else 0
        if version > VERSION:
            raise RuntimeError("база использует административную схему новее инструментов: обнови общий набор")
        for next_version in range(version + 1, VERSION + 1):
            MIGRATIONS[next_version](con)
            con.execute("INSERT INTO _project_meta_schema VALUES (?,?) ON CONFLICT(component) DO UPDATE SET version=excluded.version",
                        (COMPONENT, next_version))
        con.execute("RELEASE project_meta_migration")
    except BaseException:
        con.execute("ROLLBACK TO project_meta_migration")
        con.execute("RELEASE project_meta_migration")
        raise

"""One native Dolt SQL session for the project's interactive journal commands."""

from __future__ import annotations

import json
import queue
import re
import secrets
import subprocess
import threading

from dolt_native import DoltError, WORK_BRANCH, literal, quote_id
from dolt_projection import TABLES
from save_lock import SaveLock


_READ_PREFIX = re.compile(r'\A\s*(SELECT|SHOW|DESCRIBE|DESC|EXPLAIN)\b', re.IGNORECASE)
_WRITE_PREFIX = re.compile(r'\A\s*(INSERT|UPDATE|DELETE|REPLACE)\b', re.IGNORECASE)
_QUOTED = re.compile(r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.|\"\")*\"|`(?:[^`]|``)*`", re.DOTALL)
_PROJECTION = re.compile(r'\A\s*SELECT\s+([\w`*,.\s]+?)\s+FROM\s+`?(\w+)`?\b', re.IGNORECASE)


def _columns(sql, rows, relation_columns):
    # JSONL does not include NULL fields or preserve result column order.
    # The journal commands that access values positionally use plain SELECT lists.
    selected = _PROJECTION.match(sql)
    if selected:
        items = [part.strip().rsplit('.', 1)[-1].strip('`') for part in selected[1].split(',')]
        if items == ['*']:
            columns = relation_columns(selected[2].lower())
            if columns is not None:
                return columns
        if all(re.fullmatch(r'\w+', item) for item in items):
            return tuple(items)
    return tuple(dict.fromkeys(column for row in rows for column in row))


class Row:
    def __init__(self, values, columns):
        self.values = values
        self.columns = columns

    def keys(self):
        return self.columns

    def __getitem__(self, column):
        if isinstance(column, (int, slice)):
            values = tuple(self.values.get(name) for name in self.columns)
            return values[column]
        return self.values.get(column)

    def __iter__(self):
        return (self.values.get(name) for name in self.columns)


class Result:
    def __init__(self, rows=(), rowcount=-1, description=None):
        self.rows = iter(rows)
        self.rowcount = rowcount
        self.description = description

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


class DoltSession:
    """Use Dolt's local CLI with a transaction and no socket or external SQL driver."""

    QUERY_TIMEOUT = 30

    def __init__(self, store, *, under_save_lock=False):
        self.lock = None if under_save_lock else SaveLock(store.local / 'save.lock', report=False)
        self.in_transaction = False
        self.written = False
        self.process = None
        self.failed = False
        if self.lock:
            self.lock.__enter__()
        try:
            store.require_readable()
            self.native = native = store.native
            self.columns = {name: table.fields for name, table in TABLES.items()}
            self.views = {}
            if native.contract:
                self.columns.update((table.name.lower(), table.fields) for table in native.contract.tables)
                self.views = {name.lower(): name for name in native.contract.view_names}
            self.lines = queue.Queue()
            self.process = subprocess.Popen(
                [str(native.executable), 'sql', '-r', 'jsonl', '--disable-auto-gc'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=native.repo, env=native._environment(), text=True, encoding='utf-8',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self.reader = threading.Thread(target=self._read_stdout, daemon=True)
            self.reader.start()
            self.token = secrets.token_hex(16)
            self._begin()
            branch, = self._exchange('SELECT ACTIVE_BRANCH() AS branch')
            if branch.get('branch') != WORK_BRANCH:
                raise DoltError('Dolt SQL is not connected to the project working branch')
        except BaseException:
            self.close()
            raise

    def _read_stdout(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line)
        finally:
            self.lines.put(None)

    def _exchange(self, sql, *, count=False):
        marker = {'_project_meta_sql_boundary': self.token}
        following = 'SELECT ROW_COUNT() AS affected; ' if count else ''
        delimiter = f"SELECT '{self.token}' AS _project_meta_sql_boundary;"
        records = []
        try:
            self.process.stdin.write(f'{sql};\n{following}{delimiter}\n')
            self.process.stdin.flush()
            while True:
                line = self.lines.get(timeout=self.QUERY_TIMEOUT)
                if line is None:
                    self.failed = True
                    raise DoltError('Dolt SQL statement failed. Uncommitted changes were rolled back.')
                row = json.loads(line)
                if row == marker:
                    return records
                records.append(row)
        except (BrokenPipeError, OSError, queue.Empty, ValueError) as error:
            # SQL diagnostics can contain literal record values. Keep them out of the journal.
            self.failed = True
            if self.process.poll() is None:
                self.process.kill()
            raise DoltError('Dolt SQL did not complete. Uncommitted changes were rolled back.') from error

    def _begin(self):
        if not self.in_transaction:
            self._exchange('START TRANSACTION')
            self.in_transaction = True

    def execute(self, sql, params=()):
        if self.process is None or self.failed:
            raise DoltError('Dolt SQL session is closed')
        if params:
            parts = sql.split('?')
            if len(parts) != len(params) + 1:
                raise ValueError('incorrect number of SQL parameters')
            if any(value is not None and type(value) not in (str, int) for value in params):
                raise ValueError('a SQL parameter must be text, an integer, or null')
            sql = ''.join(fragment + literal(value) for fragment, value in zip(parts, params)) + parts[-1]
        self._begin()
        if sql.upper() in ('BEGIN', 'BEGIN IMMEDIATE', 'START TRANSACTION'):
            return Result()
        write = bool(_WRITE_PREFIX.match(sql))
        result = self._exchange(sql, count=write)
        if write:
            if len(result) != 1 or type(result[0].get('affected')) is not int:
                raise DoltError('Dolt SQL did not return the write result')
            self.written |= result[0]['affected'] != 0
            return Result(rowcount=result[0]['affected'])
        columns = _columns(sql, result, self._relation_columns)
        return Result((Row(row, columns) for row in result), description=columns if _READ_PREFIX.match(sql) else None)

    def _relation_columns(self, name):
        if name not in self.columns and name in self.views:
            relation = quote_id(self.views[name])
            self.columns[name] = tuple(row['Field'] for row in self._exchange(f'SHOW COLUMNS FROM {relation}'))
        return self.columns.get(name)

    def diagnostic(self, sql):
        text = sql.strip().removesuffix(';').rstrip()
        neutral = _QUOTED.sub(' ', text)
        if not _READ_PREFIX.match(neutral) or re.search(r';|--|/\*|#|\bINTO\b', neutral, re.IGNORECASE):
            raise ValueError('Dolt sql accepts one read-only SELECT, SHOW, DESCRIBE, or EXPLAIN statement')
        return self.execute(text)

    def commit(self):
        if self.in_transaction:
            if self.written:
                for name, query in self.native.subject_check_queries():
                    if self._exchange(query):
                        self.rollback()
                        raise DoltError('Native dataset invariant failed: ' + name)
            self._exchange('COMMIT')
            self.in_transaction = False
            self.written = False

    def rollback(self):
        if self.in_transaction and not self.failed and self.process is not None and self.process.poll() is None:
            self._exchange('ROLLBACK')
            self.in_transaction = False
            self.written = False

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if kind is None:
            self.commit()
        else:
            self.rollback()

    def close(self):
        try:
            if self.process is not None:
                process = self.process
                try:
                    try:
                        process.stdin.close()
                    except OSError:
                        if not self.failed and process.poll() is None:
                            raise
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                finally:
                    self.reader.join(timeout=5)
                    process.stdout.close()
                    self.process = None
        finally:
            if self.lock:
                self.lock.__exit__(None, None, None)
                self.lock = None

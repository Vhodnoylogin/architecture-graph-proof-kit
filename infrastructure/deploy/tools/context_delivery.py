"""Session-bound, restartable delivery of the complete start result."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import cycle_supervisor as supervisor

MAX_ESCAPED_PAGE = 4200
MAX_RESULT = 4_000_000
LIFETIME_SECONDS = 6 * 60 * 60
_sweep_guard = threading.Lock()
_sweeper = None
TABLE = '''CREATE TABLE IF NOT EXISTS context_deliveries (
    target TEXT NOT NULL, session TEXT NOT NULL, token TEXT NOT NULL,
    revision TEXT, pages TEXT, digest TEXT, cursor INTEGER NOT NULL, confirmed INTEGER NOT NULL,
    planned INTEGER NOT NULL, plan_attempt TEXT, plan_evidence TEXT,
    last_sha TEXT, receipt TEXT, expires REAL,
    PRIMARY KEY (target, session)
)'''


@contextmanager
def database(target, session, root=None):
    # A failure or writer lock in another chat's store cannot lock this store.
    host = Path(root) if root is not None else supervisor.host_state()
    folder = host.resolve() / 'context-deliveries'
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve() != folder or folder.is_symlink():
        raise ValueError('The context delivery directory is redirected')
    name = hashlib.sha256((target + '\0' + session).encode('utf-8')).hexdigest() + '.sqlite'
    path = folder / name
    if path.is_symlink() or (path.exists() and path.resolve() != path):
        raise ValueError('The context delivery store is redirected')
    db = sqlite3.connect(path, timeout=1)
    try:
        db.execute('PRAGMA secure_delete=ON')
        db.execute(TABLE)
        with db:
            yield db
    finally:
        db.close()


def expire(target, session, root=None):
    """Remove expired payload on this session's next use, without visiting other sessions."""
    with database(target, session, root) as db:
        db.execute('DELETE FROM context_deliveries WHERE target=? AND session=? AND expires<=?',
                   (target, session, time.time()))


def sweep_expired(root=None):
    """Best-effort expiry, no waiting for a chat whose store is in use."""
    host = Path(root) if root is not None else supervisor.host_state()
    folder = host.resolve() / 'context-deliveries'
    if not folder.is_dir() or folder.resolve() != folder or folder.is_symlink():
        return
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not re.fullmatch(r'[0-9a-f]{64}\.sqlite', entry.name) or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    # Recent stores cannot contain a payload older than its full lifetime.
                    # Avoid even opening active chats' stores during normal cleanup.
                    if entry.stat(follow_symlinks=False).st_mtime > time.time() - LIFETIME_SECONDS:
                        continue
                    db = sqlite3.connect(entry.path, timeout=0)
                    try:
                        db.execute('PRAGMA secure_delete=ON')
                        with db:
                            db.execute('DELETE FROM context_deliveries WHERE expires<=?', (time.time(),))
                    finally:
                        db.close()
                except (OSError, sqlite3.Error):
                    continue
    except OSError:
        return


def schedule_sweep(root=None):
    global _sweeper
    with _sweep_guard:
        if _sweeper is None or not _sweeper.is_alive():
            _sweeper = threading.Thread(target=sweep_expired, args=(root,), daemon=True)
            _sweeper.start()


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def split_pages(text):
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_RESULT:
        raise ValueError('Start result exceeds the supported delivery size')
    pages, current, size = [], [], 0
    for char in text:
        cost = len(json.dumps(char, ensure_ascii=True)) - 2
        if size + cost > MAX_ESCAPED_PAGE and current:
            pages.append(''.join(current))
            current, size = [], 0
        current.append(char)
        size += cost
    if current or not pages:
        pages.append(''.join(current))
    return pages


def begin(target, session, *, token=None):
    token = token or uuid4().hex
    if not re.fullmatch(r'[0-9a-f]{32}', token):
        raise ValueError('Invalid delivery token')
    with database(target, session) as db:
        db.execute('INSERT OR REPLACE INTO context_deliveries VALUES (?, ?, ?, NULL, NULL, NULL, -1, 0, 0, NULL, NULL, NULL, NULL, ?)',
                   (target, session, token, time.time() + LIFETIME_SECONDS))
    # Cleanup never holds the requesting chat on another chat's store.
    schedule_sweep()
    return token


def store(target, session, token, revision, document, *, require_context=True):
    if not supervisor.COMMIT.fullmatch(revision or '') or not isinstance(document, dict):
        raise ValueError('Start did not report a valid checkout revision')
    if require_context and (not isinstance(document.get('context'), dict) or document['context'].get('complete') is not True):
        raise ValueError('Start did not supply complete mandatory context')
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    pages = split_pages(text)
    expire(target, session)
    with database(target, session) as db:
        updated = db.execute('UPDATE context_deliveries SET revision=?, pages=?, digest=? '
                             'WHERE target=? AND session=? AND token=? AND pages IS NULL AND confirmed=0',
                             (revision, json.dumps(pages, ensure_ascii=False), digest(text), target, session, token))
        if updated.rowcount != 1:
            raise ValueError('A newer start replaced this delivery; repeat start')
    return page(target, session, token, 0, '')


def page(target, session, token, number, previous):
    if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token) or type(number) is not int:
        raise ValueError('Use the delivery token and integer page number')
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT pages,digest,cursor FROM context_deliveries '
                         'WHERE target=? AND session=? AND token=?', (target, session, token)).fetchone()
        if not row or row[0] is None:
            raise ValueError('This delivery is unavailable in this chat; repeat start')
        pages, full_digest, cursor = json.loads(row[0]), row[1], row[2]
        if not isinstance(pages, list) or not all(isinstance(item, str) for item in pages) or digest(''.join(pages)) != full_digest:
            raise ValueError('The stored start delivery changed; repeat start')
        if not 0 <= number < len(pages) or number not in (cursor, cursor + 1):
            raise ValueError('Read pages in order; retry only the last delivered page')
        expected = '' if number == 0 else digest(pages[number - 1])
        if previous != expected:
            raise ValueError('The previous page hash does not match; retry that page')
        if number == cursor + 1:
            db.execute('UPDATE context_deliveries SET cursor=? WHERE target=? AND session=? AND token=?',
                       (number, target, session, token))
    text = pages[number]
    return {'delivery': token, 'page': number, 'pages': len(pages), 'pageSha256': digest(text),
            'resultSha256': full_digest, 'text': text,
            'next': ('Request context-page with the next index and this pageSha256.'
                     if number + 1 < len(pages) else 'Confirm delivery with this final pageSha256 before plan.')}


def confirm(target, session, token, last_hash, *, persistent=True, include_document=False):
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT pages,cursor,digest,confirmed,last_sha,receipt FROM context_deliveries '
                         'WHERE target=? AND session=? AND token=?', (target, session, token)).fetchone()
        if not row:
            raise ValueError('This delivery is unavailable in this chat; repeat start')
        if row[3] == 1 and row[0] is None:
            if last_hash != row[4]:
                raise ValueError('The final page hash does not match the confirmed delivery')
            receipt = json.loads(row[5]) if row[5] else None
            result = {'delivery': token, 'status': 'confirmed',
                      'note': 'The chat confirmed receipt; this does not establish that it understood the material.'}
            return (result, receipt) if include_document else result
        if row[0] is None:
            raise ValueError('This delivery is unavailable in this chat; repeat start')
        pages, cursor = json.loads(row[0]), row[1]
        if not isinstance(pages, list) or not pages or not all(isinstance(item, str) for item in pages) or digest(''.join(pages)) != row[2]:
            raise ValueError('The stored start delivery changed; repeat start')
        if cursor != len(pages) - 1 or last_hash != digest(pages[-1]):
            raise ValueError('Read every page and confirm the final page hash')
        document = json.loads(''.join(pages)) if include_document else None
        receipt = ({key: document[key] for key in ('operation', 'exitCode', 'planToken', 'revision',
                                                    'planAttempt', 'planEvidence', 'planId', 'primaryPlan', 'w2Task', 'w2Fixture') if key in document}
                   if isinstance(document, dict) else None)
        expires = None if persistent else time.time() + LIFETIME_SECONDS
        db.execute('UPDATE context_deliveries SET confirmed=1,pages=NULL,last_sha=?,receipt=?,expires=? '
                   'WHERE target=? AND session=? AND token=?',
                   (last_hash, json.dumps(receipt) if receipt is not None else None, expires, target, session, token))
    result = {'delivery': token, 'status': 'confirmed',
              'note': 'The chat confirmed receipt; this does not establish that it understood the material.'}
    return (result, receipt) if include_document else result


def require_confirmed(target, session, revision, *, root=None, require_plan=False, expected_evidence=None,
                      return_evidence=False):
    expire(target, session, root)
    with database(target, session, root) as db:
        row = db.execute('SELECT revision,confirmed,pages,digest,token,planned,plan_evidence FROM context_deliveries WHERE target=? AND session=?',
                         (target, session)).fetchone()
    if not row or row[:2] != (revision, 1):
        raise ValueError('Read and confirm every start context page for this chat and current revision before plan')
    if row[2] is not None or not isinstance(row[3], str) or not re.fullmatch(r'[0-9a-f]{64}', row[3]):
        raise ValueError('The stored start confirmation is invalid; repeat start')
    if require_plan and (row[5] != 1 or not isinstance(row[6], str) or not re.fullmatch(r'[0-9a-f]{64}', row[6])
                         or (expected_evidence is not None and row[6] != expected_evidence)):
        raise ValueError('Prepare and check a plan from this chat for the current start')
    return row[6] if return_evidence else row[4]


def begin_plan(target, session, token, revision):
    attempt = uuid4().hex
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        changed = db.execute('UPDATE context_deliveries SET planned=0, plan_attempt=?, plan_evidence=NULL '
                             'WHERE target=? AND session=? AND token=? AND revision=? AND confirmed=1',
                             (attempt, target, session, token, revision))
        if changed.rowcount != 1:
            raise ValueError('Start changed before planning; read and confirm the current context')
    return attempt


@contextmanager
def plan_guard(target, session, token, revision, attempt):
    """Hold only this chat's lock while publishing its plan receipt and selector."""
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT 1 FROM context_deliveries WHERE target=? AND session=? AND token=? '
                         'AND revision=? AND confirmed=1 AND plan_attempt=?',
                         (target, session, token, revision, attempt)).fetchone()
        if not row:
            raise ValueError('Start or plan attempt changed while proving; retry the current plan')
        yield


@contextmanager
def start_guard(target, session, token):
    """Do not let an older start publish a marker after a newer start began."""
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT 1 FROM context_deliveries WHERE target=? AND session=? AND token=? '
                         'AND confirmed=0 AND pages IS NULL', (target, session, token)).fetchone()
        if not row:
            raise ValueError('A newer start replaced this attempt; use the current start')
        yield


def mark_plan(target, session, token, revision, attempt, evidence):
    if not isinstance(evidence, str) or not re.fullmatch(r'[0-9a-f]{64}', evidence):
        raise ValueError('A completed plan requires its exact receipt SHA-256')
    expire(target, session)
    with database(target, session) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT pages,digest FROM context_deliveries WHERE target=? AND session=? '
                         'AND token=? AND revision=? AND confirmed=1 AND plan_attempt=?',
                         (target, session, token, revision, attempt)).fetchone()
        if not row:
            raise ValueError('Start or plan attempt changed while planning; read the current context and replan')
        if row[0] is not None or not isinstance(row[1], str) or not re.fullmatch(r'[0-9a-f]{64}', row[1]):
            raise ValueError('The stored start confirmation is invalid; repeat start')
        db.execute('UPDATE context_deliveries SET planned=1, plan_evidence=? WHERE target=? AND session=? AND token=?',
                   (evidence, target, session, token))

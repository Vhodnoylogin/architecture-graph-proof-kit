"""Host-local evidence and independent supervision for enrolled development cycles."""
from contextlib import contextmanager
from functools import wraps
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import time


STEPS = {'start', 'plan', 'source-graph', 'commit-gate', 'test', 'acceptance',
         'graph', 'saved', 'delivery-gate', 'researcher', 'lean', 'developer', 'critic', 'review',
         'test-efficacy', 'primary-critic', 'w2-acceptance-review'}
OUTCOMES = {'running', 'reused', 'passed', 'failed', 'pending', 'not-applicable', 'blocked'}
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}')
INTERVAL = 5
MAX_COMMITS = 100
WATCHER_PROTOCOL = '6'
SCHEMA = """
CREATE TABLE IF NOT EXISTS journals (
    repo TEXT, project TEXT, PRIMARY KEY (repo, project)
);
CREATE TABLE IF NOT EXISTS observation_history (
    seq INTEGER PRIMARY KEY, target TEXT NOT NULL, suspended INTEGER NOT NULL, observed REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS observation_order ON observation_history(target,seq);
CREATE TABLE IF NOT EXISTS targets (
    id TEXT PRIMARY KEY, repo TEXT, project TEXT, product TEXT, checkout TEXT UNIQUE,
    initial TEXT, required_test INTEGER, audit TEXT, scanned REAL
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY, target TEXT, actor TEXT, step TEXT, outcome TEXT,
    revision TEXT, evidence TEXT, run TEXT, session TEXT, artifact TEXT, dolt_pin TEXT, observed REAL
);
CREATE INDEX IF NOT EXISTS event_target ON events(target, seq);
CREATE TABLE IF NOT EXISTS sessions (
    repo TEXT, project TEXT, client TEXT, session TEXT, turn TEXT, event TEXT, observed REAL,
    PRIMARY KEY (repo, project, client, session, turn, event)
);
CREATE TABLE IF NOT EXISTS chat_graph_turns (
    id INTEGER PRIMARY KEY, repo TEXT NOT NULL, project TEXT NOT NULL, client TEXT NOT NULL,
    session TEXT NOT NULL, turn TEXT NOT NULL, native INTEGER NOT NULL, opened REAL NOT NULL,
    ended REAL, work INTEGER NOT NULL DEFAULT 0, queries INTEGER NOT NULL DEFAULT 0,
    context_product TEXT, generation TEXT, context_work INTEGER,
    result_product TEXT, observation TEXT, persistence TEXT, result_work INTEGER,
    UNIQUE (repo, project, client, session, turn)
);
CREATE TABLE IF NOT EXISTS chat_replayed (id TEXT PRIMARY KEY, observed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chat_workspace_events (
    id INTEGER PRIMARY KEY, turn_id INTEGER NOT NULL, event TEXT NOT NULL,
    task TEXT NOT NULL, after_work INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_workspace_event_order ON chat_workspace_events(turn_id,id);
CREATE TABLE IF NOT EXISTS chat_graph_calls (
    call_id TEXT PRIMARY KEY, turn_id INTEGER NOT NULL, observed REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_graph_events (
    id INTEGER PRIMARY KEY, turn_id INTEGER NOT NULL, kind TEXT NOT NULL,
    product TEXT NOT NULL, reference TEXT NOT NULL, after_work INTEGER NOT NULL,
    persistence TEXT, revision TEXT, journal_revision TEXT
);
CREATE INDEX IF NOT EXISTS chat_graph_event_order ON chat_graph_events(turn_id, id);
CREATE TABLE IF NOT EXISTS chat_graph_writes (
    turn_id INTEGER NOT NULL, product TEXT NOT NULL, observation TEXT NOT NULL,
    PRIMARY KEY (turn_id, product, observation)
);
CREATE TABLE IF NOT EXISTS chat_graph_prompt_context (
    turn_id INTEGER PRIMARY KEY, product TEXT NOT NULL, generation TEXT NOT NULL,
    after_work INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_graph_readbacks (
    turn_id INTEGER PRIMARY KEY, through_work INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    target TEXT, code TEXT, subject TEXT, remedy TEXT, first_seen REAL, last_seen REAL, resolved REAL,
    PRIMARY KEY (target, code, subject, first_seen)
);
CREATE TABLE IF NOT EXISTS state (
    name TEXT PRIMARY KEY, value TEXT
);
"""
_SCHEMA_OBJECTS = {(kind.lower(), name) for kind, name in
                   re.findall(r'CREATE (TABLE|INDEX) IF NOT EXISTS (\w+)', SCHEMA)}


def host_state():
    from resource_manager import host_state as shared_state

    return shared_state()


def _path(path):
    return os.path.normcase(str(Path(path).resolve()))


def draft_directory(repo, project):
    """Return the real per-project scratch root, never a redirected path."""
    if not isinstance(project, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', project):
        raise ValueError('A valid journal project ID is required')
    draft = Path(repo).resolve().parent / 'local' / 'agpk-requests' / project
    if draft.resolve() != draft:
        raise ValueError('The AGPK draft directory must remain at its assigned path')
    return draft


def _target(repo, project, product, checkout):
    return sha256(json.dumps([_path(repo), project, product, _path(checkout)]).encode()).hexdigest()


@contextmanager
def database(root=None, *, timeout=10):
    folder = Path(root) if root is not None else host_state()
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / 'cycle-supervision.sqlite', timeout=timeout)
    try:
        connection.row_factory = sqlite3.Row
        # A cold start or upgrade should publish all missing tables at once.
        # Existing readers must not queue for a write lock just to check schema.
        # A concurrent recovery can return BUSY before the busy handler has
        # consumed the connection budget. Retry only this read, never the caller.
        deadline = time.monotonic() + timeout
        while True:
            try:
                present = set(map(tuple, connection.execute('SELECT type, name FROM sqlite_master')))
                break
            except sqlite3.OperationalError as exc:
                remaining = deadline - time.monotonic()
                if (getattr(exc,'sqlite_errorcode',0) & 255) != sqlite3.SQLITE_BUSY or remaining <= 0:
                    raise
                time.sleep(min(0.01,remaining))
                connection.execute('PRAGMA busy_timeout='+str(max(0,int((deadline-time.monotonic())*1000))))
        connection.execute('PRAGMA busy_timeout='+str(int(timeout*1000)))
        if not _SCHEMA_OBJECTS.issubset(present):
            connection.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + '\nCOMMIT;')
        with connection:
            yield connection
    finally:
        connection.close()


def _database_exists(root=None):
    folder = Path(root) if root is not None else host_state()
    return (folder / 'cycle-supervision.sqlite').is_file()


def enable(repo, project, *, root=None):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', project):
        raise ValueError('A valid journal project ID is required')
    with database(root) as db:
        db.execute('INSERT OR IGNORE INTO journals VALUES (?, ?)', (_path(repo), project))
        _retire_legacy_watch(db)


def enabled(repo, project, *, root=None, timeout=10):
    if not _database_exists(root):
        return False
    with database(root, timeout=timeout) as db:
        return db.execute('SELECT 1 FROM journals WHERE repo=? AND project=?',
                          (_path(repo), project)).fetchone() is not None


def register(repo, project, product, checkout, initial, required_test, *, verified_tests=False, root=None):
    if not enabled(repo, project, root=root):
        return False
    if not COMMIT.fullmatch(initial) or not ID.fullmatch(product):
        raise ValueError('Registration requires an enrolled product and an exact revision')
    target = _target(repo, project, product, checkout)
    with database(root) as db:
        other = db.execute('SELECT id FROM targets WHERE checkout=?', (_path(checkout),)).fetchone()
        if other and other['id'] != target:
            raise ValueError('This checkout is already monitored under another product journal')
        db.execute("""
            INSERT INTO targets VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            ON CONFLICT(id) DO UPDATE SET required_test=excluded.required_test
            """, (target, _path(repo), project, product, _path(checkout), initial, 2 if verified_tests else int(required_test)))
    return True


def restore_verified_target(repo, project, product, checkout, initial, required_test, *, verified_tests=False, root=None):
    """Atomically restore a target whose binding and saved graph were already verified."""
    if (not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', project)
            or not COMMIT.fullmatch(initial) or not ID.fullmatch(product)):
        raise ValueError('Registration requires an enrolled product and an exact revision')
    target = _target(repo, project, product, checkout)
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        other = db.execute('SELECT id FROM targets WHERE checkout=?', (_path(checkout),)).fetchone()
        if other and other['id'] != target:
            raise ValueError('This checkout is already monitored under another product journal')
        db.execute('INSERT OR IGNORE INTO journals VALUES (?, ?)', (_path(repo), project))
        _retire_legacy_watch(db)
        db.execute('''INSERT INTO targets VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            ON CONFLICT(id) DO UPDATE SET required_test=excluded.required_test''',
            (target, _path(repo), project, product, _path(checkout), initial,
             2 if verified_tests else int(required_test)))
    return target


def _session(value):
    return sha256(value.encode()).hexdigest() if isinstance(value, str) and value else None


def _record(db, target, actor, step, outcome, revision, evidence, run, artifact=None, dolt_pin=None, *, session_id=None):
    if (step not in STEPS or outcome not in OUTCOMES
            or (revision and not COMMIT.fullmatch(revision))
            or (evidence and not COMMIT.fullmatch(evidence))
            or (run and not ID.fullmatch(run)) or (dolt_pin and not re.fullmatch(r'[0-9a-v]{32}', dolt_pin))
            or (artifact and not re.fullmatch(r'knowledge/product-changes/[a-zA-Z0-9_.-]+\.json', artifact))):
        raise ValueError('Supervisor telemetry requires fixed step names and exact artifact identifiers')
    session = _session(session_id or os.environ.get('AGPK_CHAT_ID') or os.environ.get('CODEX_THREAD_ID')
                       or os.environ.get('CLAUDE_CODE_SESSION_ID'))
    db.execute('INSERT INTO events VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (target, actor, step, outcome, revision, evidence, run, session, artifact, dolt_pin, time.time()))


def _passive(callback):
    """A failed telemetry sink must never abort a worker or its error handler."""
    @wraps(callback)
    def observe(*args, **kwargs):
        try:
            return callback(*args, **kwargs)
        except (OSError, sqlite3.Error, subprocess.SubprocessError):
            # The observer never grants execution or acceptance on missing evidence.
            return None
    return observe


@_passive
def record(repo, project, product, checkout, step, outcome, *, revision=None, evidence=None, artifact=None,
           ticket=None, dolt_pin=None, root=None):
    if not _database_exists(root):
        return
    target = _target(repo, project, product, checkout)
    with database(root, timeout=0.12) as db:
        if db.execute('SELECT 1 FROM targets WHERE id=?', (target,)).fetchone():
            _record(db, target, 'coordinator', step, outcome, revision, evidence, ticket, artifact, dolt_pin)


@_passive
def record_agent(product, checkout, run, step, outcome, revision, *, root=None):
    if not _database_exists(root):
        return
    with database(root, timeout=0.12) as db:
        target = db.execute('SELECT id FROM targets WHERE checkout=? AND product=?',
                            (_path(checkout), product)).fetchone()
        if target:
            actor = 'primary-agent' if step == 'primary-critic' else 'local-agent'
            _record(db, target['id'], actor, step, outcome, revision, None, run)


@_passive
def confirmed_save(repo, project, revision, *, root=None):
    """Correlate validated save callback with exact registered product record bytes."""
    if not enabled(repo, project, root=root, timeout=0.12):
        return
    with database(root, timeout=0.12) as db:
        pending = db.execute("""
            SELECT DISTINCT e.target, e.revision, e.evidence, e.artifact
            FROM events e JOIN targets t ON t.id=e.target
            WHERE t.repo=? AND t.project=? AND e.step='graph' AND e.outcome='passed'
              AND e.artifact IS NOT NULL AND NOT EXISTS (
                 SELECT 1 FROM events s WHERE s.target=e.target AND s.revision=e.revision
                    AND s.step='saved' AND s.outcome='passed')
            """, (_path(repo), project)).fetchall()
    if not pending:
        return
    import dependency_graph as graph
    from dolt_project import checkpoint

    prefix = f'projects/{project}/'
    journal = str(repo)
    try:
        dolt_pin = checkpoint(_git(journal, 'show', f'{revision}:{prefix}index/dolt-head.json').decode())
    except ValueError:
        return
    for row in pending:
        try:
            artifact = _git(journal, 'show', f'{revision}:{prefix}{row["artifact"]}')
            digest = graph.digest(graph.compact(graph.parse(artifact)).encode())
        except ValueError:
            continue
        if digest == row['evidence']:
            with database(root, timeout=0.12) as db:
                _record(db, row['target'], 'coordinator', 'saved', 'passed', row['revision'], revision, None,
                        dolt_pin=dolt_pin)


def _git(checkout, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    # A detached Windows watcher has no console for Git to inherit.
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    result = subprocess.run(['git', '--no-replace-objects', '-c', 'core.fsmonitor=false', '-C', checkout, *args],
                            capture_output=True, check=False, timeout=8, env=env, creationflags=flags)
    if result.returncode:
        raise ValueError('Git command failed in the enrolled checkout')
    return result.stdout


def inspect(target):
    checkout = target['checkout']
    observed = _git(checkout, 'show', '-s', '--format=%H %T %P', 'HEAD', '--').decode('ascii').split()
    head, tree = observed[:2]
    if not all(COMMIT.fullmatch(item) for item in observed):
        raise ValueError('Git did not return exact object IDs')
    dirty = bool(_git(checkout, 'status', '--porcelain=v1', '-z', '--untracked-files=all'))
    initial = target['initial']
    commits = []
    if initial != head:
        lines = _git(checkout, 'log', f'--max-count={MAX_COMMITS + 1}', '--format=%H %T %P',
                     '--first-parent', head, f'^{initial}', '--').decode('ascii').splitlines()
        commits = [row.split() for row in lines]
        if not all(len(row) >= 2 and all(COMMIT.fullmatch(item) for item in row) for row in commits):
            raise ValueError('Git did not return exact history objects')
    if _git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip() != head:
        raise ValueError('The checkout changed during polling')
    gitdir = Path(os.fsdecode(_git(checkout, 'rev-parse', '--path-format=absolute', '--git-common-dir')).strip())
    hook_dir = gitdir / 'hooks'
    hooks = not hook_dir.is_symlink()
    for name in ('pre-commit', 'pre-merge-commit', 'pre-applypatch', 'pre-push'):
        hook = hook_dir / name
        if not hook.is_file() or hook.is_symlink():
            hooks = False
            continue
        with hook.open('rb') as stream:
            hooks &= b'# Managed by ai-project-meta product-gate.py' in stream.read(256)
    return {'head': head, 'tree': tree, 'dirty': dirty, 'commits': commits, 'hooksPresent': hooks}


def evaluate(target, snapshot, events):
    findings = []

    def finding(code, remedy, revision=None):
        findings.append({'code': code, 'revision': revision, 'remedy': remedy})

    # An earlier success cannot hide a failed rerun. Keep ordered witnesses
    # separately so a later repeat of an earlier step does not invalidate a
    # previously observed sequence for the same implementation.
    latest = {}
    starts, plans, gates, graphs, saved = set(), set(), set(), set(), set()
    tested_before_graph = set()
    for event in events:
        step, revision, outcome = event['step'], event['revision'], event['outcome']
        latest[step, revision] = outcome
        if outcome != 'passed':
            continue
        if step == 'start':
            starts.add(revision)
        elif step == 'plan' and revision in starts:
            plans.add(revision)
        elif step == 'commit-gate' and revision in plans:
            gates.add((revision, event['evidence']))
        elif step == 'graph':
            graphs.add(revision)
            if latest.get(('test', revision)) == 'passed':
                tested_before_graph.add(revision)
        elif step == 'saved' and revision in graphs:
            saved.add(revision)
    head = snapshot['head']
    if not snapshot['hooksPresent']:
        finding('missing-product-hooks', 'Run product-gate.py audit and reinstall the managed hooks.', head)
    if snapshot['dirty'] and (head not in plans or latest.get(('plan', head)) != 'passed'):
        finding('edit-without-observed-plan',
                'Local draft edits can be saved in Git. For AGPK acceptance, prove the requirements on the implementation baseline.', head)
    if len(snapshot['commits']) > MAX_COMMITS:
        finding('history-window-exceeded', 'Review the older revisions explicitly against the exact saved journal.')
    pending = snapshot['commits'][:MAX_COMMITS]
    if pending and len(snapshot['commits']) <= MAX_COMMITS and target['initial'] not in pending[-1][2:]:
        finding('baseline-disconnected', 'Confirm the checkout branch and its monitored starting revision.', head)
    for revision, tree, *parents in reversed(pending):
        if len(parents) != 1 or (parents[0], tree) not in gates:
            finding('commit-without-observed-gate',
                    'Local Git checkpoint observed. For AGPK acceptance, validate the implementation tree against its plan.', revision)
        tested = latest.get(('test', revision)) == 'passed'
        if target['required_test'] and not tested:
            finding('implementation-test-pending', 'Run product-development.py test on the exact clean checkout.', revision)
        if target['required_test'] == 2 and tested:
            if latest.get(('test-efficacy', revision)) != 'passed':
                finding('test-efficacy-pending', 'Run the graph-bound assertion and its failing control.', revision)
            if latest.get(('primary-critic', revision)) != 'passed':
                finding('primary-review-pending', 'Have a separate primary-model agent review the tested revision.',
                        revision)
        if latest.get(('acceptance', revision)) in {'pending', 'running', 'blocked', 'failed'}:
            finding('product-acceptance-incomplete',
                    'Check the latest product scenario result before delivery.', revision)
        if revision in graphs:
            if target['required_test'] and tested and revision not in tested_before_graph:
                finding('graph-before-test', 'Confirm the product record against the exact test results.', revision)
            if revision not in saved:
                finding('graph-not-confirmed-saved',
                        'Save the journal locally and run product-gate.py verify for the exact product commit.', revision)
        elif not target['required_test'] or tested:
            finding('graph-registration-pending',
                    'Complete the applicable product check, then run product-development.py finish and save.', revision)

    completed = {}
    observed_efficacy = set()
    prerequisites = {'lean': 'researcher', 'developer': 'lean', 'critic': 'developer',
                     'review': 'critic', 'primary-critic': 'critic'}
    for event in events:
        if event['step'] == 'test-efficacy':
            if event['outcome'] == 'passed':
                observed_efficacy.add(event['revision'])
            else:
                observed_efficacy.discard(event['revision'])
        reused = (event['actor'] == 'local-agent' and event['outcome'] == 'reused'
                  and event['step'] in {'researcher','lean','developer'})
        if event['actor'] not in {'local-agent', 'primary-agent'} or not (reused or event['outcome'] == 'passed'):
            continue
        run = event['run']
        prior = completed.setdefault(run, set())
        required = prerequisites.get(event['step'])
        if event['step'] == 'primary-critic' and event['revision'] not in observed_efficacy:
            finding('primary-review-before-test',
                    f'Review run {run} after the graph-verified tests on the exact commit.', event['revision'])
        if required and required not in prior:
            finding('worker-stage-out-of-order',
                    f'Review run {run}: complete {required} before {event["step"]}.', event['revision'])
        prior.add(event['step'])
    return findings


_WATCHED = 'COALESCE((SELECT suspended FROM observation_history WHERE target=targets.id ORDER BY seq DESC LIMIT 1),0)=0'


def observations(repo,project,*,root=None,target=None,action=None,preview=None):
    """Suspend scans only. Keep admissions, events, drafts and target identity intact."""
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        key = (_path(repo),project)
        rows = list(db.execute('SELECT id,product,checkout,'+_WATCHED+' AS watching FROM targets WHERE repo=? AND project=? ORDER BY id',key))
        if action is None:
            return [dict(row,available=Path(row['checkout']).is_dir()) for row in rows]
        row = next((r for r in rows if r['id']==target),None)
        if row is None or action not in ('suspend','resume'):
            raise ValueError('Select a registered target and suspend or resume')
        if bool(row['watching'])==(action=='resume'):
            return dict(status='unchanged',target=target)
        if action=='suspend':
            if db.execute("""SELECT 1 FROM sessions s WHERE repo=? AND project=?
                    AND event='UserPromptSubmit' AND NOT EXISTS
                    (SELECT 1 FROM sessions e WHERE e.repo=s.repo AND e.project=s.project
                     AND e.session=s.session AND e.client=s.client AND e.turn=s.turn
                     AND e.event='Stop' AND e.observed>=s.observed)""",key).fetchone():
                raise ValueError('Open client turn in this journal. Finish or reconcile it before suspension')
            if db.execute("""SELECT 1 FROM events e WHERE target=? AND outcome='running'
                    AND NOT EXISTS (SELECT 1 FROM events f WHERE f.target=e.target AND f.run IS e.run
                    AND f.actor=e.actor AND f.step=e.step AND f.seq>e.seq AND f.outcome!='running')""",(target,)).fetchone():
                raise ValueError('Open job. Finish or reconcile the registered run first')
        elif not Path(row['checkout']).is_dir():
            raise ValueError('Verify the restored checkout before resuming observation')
        state = [db.execute('SELECT max(seq) FROM '+table+' WHERE target=?',(target,)).fetchone()[0]
                 for table in ('events','observation_history')]
        token = sha256(json.dumps([dict(row),action,state,Path(row['checkout']).is_dir()]).encode()).hexdigest()
        if preview is None:
            return dict(status='preview',target=target,action=action,preview=token)
        if preview!=token:
            raise ValueError('Observation changed. Preview again')
        db.execute('INSERT INTO observation_history VALUES(NULL,?,?,?)',(target,int(action=='suspend'),time.time()))
        return dict(status='applied',target=target,action=action)


def service_tick(root=None, *, heartbeat=False):
    with database(root) as db:
        targets = list(db.execute('SELECT * FROM targets WHERE '+_WATCHED+' ORDER BY id'))
        # Older single-scan callers may still pass heartbeat=False. A scan
        # never identifies its caller as a recurring watcher.
    for target in targets:
        try:
            snapshot = inspect(target)
        except (ValueError, OSError, subprocess.SubprocessError):
            snapshot = {'findings': [{'code': 'checkout-unreadable', 'revision': None,
                                     'remedy': 'Check the enrolled checkout path and its local Git health.'}]}
        with database(root) as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM targets WHERE id=? AND '+_WATCHED,(target['id'],)).fetchone():
                continue
            if 'findings' not in snapshot:
                events = list(db.execute('SELECT * FROM events WHERE target=? ORDER BY seq', (target['id'],)))
                snapshot['findings'] = evaluate(target, snapshot, events)
            now = time.time()
            db.execute('UPDATE targets SET audit=?, scanned=? WHERE id=?',
                       (json.dumps(snapshot, separators=(',', ':')), now, target['id']))
            active = {(row['code'], row['subject']): row['first_seen']
                      for row in db.execute('SELECT * FROM incidents WHERE target=? AND resolved IS NULL',
                                            (target['id'],))}
            findings = {(item['code'], item['revision'] or ''): item for item in snapshot['findings']}
            for key, finding in findings.items():
                if key in active:
                    db.execute("""
                        UPDATE incidents SET last_seen=? WHERE target=? AND code=? AND subject=? AND first_seen=?
                        """, (now, target['id'], *key, active.pop(key)))
                else:
                    db.execute('INSERT INTO incidents VALUES (?, ?, ?, ?, ?, ?, NULL)',
                               (target['id'], *key, finding['remedy'], now, now))
            for key, started in active.items():
                db.execute('UPDATE incidents SET resolved=? WHERE target=? AND code=? AND subject=? AND first_seen=?',
                           (now, target['id'], *key, started))
    return len(targets)


def _retire_legacy_watch(db):
    # Protocol 5 could be started implicitly. Fence its pending start too.
    # The legacy loop reads 'stop' between scans. Never signal a PID.
    db.execute('''INSERT OR IGNORE INTO state (name,value)
                  SELECT 'stop','true' WHERE EXISTS (SELECT 1 FROM state WHERE name='starting')
                   OR (EXISTS (SELECT 1 FROM state WHERE name='pid')
                       AND NOT EXISTS (SELECT 1 FROM state WHERE name='protocol' AND value=?))''',
               (WATCHER_PROTOCOL,))


def upgrade_observation(root=None):
    if _database_exists(root):
        with database(root) as db:
            _retire_legacy_watch(db)


def _running_watcher(entries):
    from host_resources import process_identity

    if 'pid' not in entries:
        return None, None
    pid = int(entries['pid'])
    identity = process_identity(pid)
    if identity is None or (identity != '?' and entries.get('identity') not in (None, '', '?', identity)):
        return None, None
    protocol = (entries.get('protocol') if entries['pid'] == entries.get('protocolPid')
                and identity == entries.get('identity') else None)
    return pid, protocol


def status(repo, project, *, root=None, target=None, include_products=True):
    if not _database_exists(root):
        return {'supervisor': 'not-enabled', 'products': [], 'clientEvents': 0}
    with database(root) as db:
        key = (_path(repo), project)
        active = db.execute('SELECT 1 FROM journals WHERE repo=? AND project=?', key).fetchone()
        state = dict(db.execute('SELECT name, value FROM state'))
        pid, protocol = _running_watcher(state)
        products = []
        rows = ()
        if include_products:
            query = 'SELECT * FROM targets WHERE repo=? AND project=? AND '+_WATCHED
            if target is None:
                rows = db.execute(query + ' ORDER BY product, checkout', key)
            else:
                rows = db.execute(query + ' AND id=?', (*key, target))
        for row in rows:
            last = list(db.execute("""
                SELECT actor, step, outcome, revision, evidence, run, session, dolt_pin AS doltPin, observed FROM events
                WHERE target=? ORDER BY seq DESC LIMIT 20
                """, (row['id'],)))
            incidents = list(db.execute("""
                SELECT code, subject, remedy, first_seen, last_seen, resolved FROM incidents
                WHERE target=? ORDER BY first_seen DESC LIMIT 20
                """, (row['id'],)))
            products.append({'product': row['product'], 'checkout': row['checkout'], 'lastScan': row['scanned'],
                             'observation': json.loads(row['audit']) if row['audit'] else None,
                             'events': [dict(event) for event in last], 'incidents': [dict(item) for item in incidents]})
        sessions = db.execute('SELECT COUNT(*) FROM sessions WHERE repo=? AND project=?', key).fetchone()[0]
    health = 'not-enabled'
    if active:
        health = 'event-driven'
        if pid is not None:
            health = ('stopping' if 'stop' in state else 'watching' if protocol == WATCHER_PROTOCOL
                      else 'incompatible')
    return {'supervisor': health, 'watcherPid': pid, 'watcherProtocol': protocol,
            'expectedWatcherProtocol': WATCHER_PROTOCOL,
            'products': products, 'clientEvents': sessions}


def begin_explicit_watch(root=None):
    """Called only from the watch command after acquiring the host singleton."""
    from host_resources import process_identity

    pid = os.getpid()
    with database(root) as db:
        db.execute("DELETE FROM state WHERE name IN ('stop','starting','startingProtocol','heartbeat')")
        db.executemany("INSERT OR REPLACE INTO state VALUES (?, ?)", (
            ('pid', str(pid)), ('protocolPid', str(pid)),
            ('identity', process_identity(pid) or ''), ('protocol', WATCHER_PROTOCOL),
        ))


def stop_requested(root=None):
    with database(root) as db:
        return db.execute("SELECT 1 FROM state WHERE name='stop'").fetchone() is not None


def request_stop(root=None):
    with database(root) as db:
        db.execute("INSERT OR REPLACE INTO state VALUES ('stop', 'true')")


def add_client_hooks(hooks, repo, project, client, python):
    script = (repo / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py').as_posix()
    argv = [Path(python).as_posix(), script, '--journal', repo.as_posix(), '--project', project, '--client', client]
    quote = subprocess.list2cmdline if os.name == 'nt' else shlex.join
    command = quote(argv)
    handler = {'type': 'command', 'command': command, 'timeout': 12}
    entries = {name: {'hooks': [handler]} for name in ('SessionStart', 'UserPromptSubmit')}
    # Codex Stop is passive telemetry and cannot request another turn.
    entries['Stop'] = {'hooks': [handler]} if client == 'codex' else None
    request_handler = {'type': 'command', 'command': quote([*argv, '--pre-edit']), 'timeout': 670}
    matcher = '^(Bash|apply_patch|exec_command|shell_command|shell)$' if client == 'codex' else '^(Bash|Edit|Write|MultiEdit)$'
    entries['PreToolUse'] = {'matcher': matcher, 'hooks': [request_handler]}

    def managed(item):
        try:
            parts = shlex.split(item.get('command', ''))
        except ValueError:
            return False
        if (len(parts) not in {8, 9} or parts[2:3] != ['--journal']
                or parts[4:8] != ['--project', project, '--client', client]
                or parts[8:] not in ([], ['--pre-edit'])):
            return False
        prior = Path(parts[3]).resolve()
        prior_script = prior / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        return prior.parent == repo.parent and _path(parts[1]) == _path(prior_script)

    for name, entry in entries.items():
        current = []
        for group in hooks.get(name, []):
            others = [item for item in group.get('hooks', []) if not managed(item)]
            if others:
                current.append({**group, 'hooks': others})
        if entry:
            current.append(entry)
        if current:
            hooks[name] = current
        elif name in hooks:
            del hooks[name]


def configure_client(repo, project, client, python=sys.executable):
    from storage_io import atomic_write

    if client not in {'codex', 'claude'}:
        return False
    config = repo.parent / ('.codex/hooks.json' if client == 'codex' else '.claude/settings.json')
    if not config.resolve().is_relative_to(repo.parent):
        raise ValueError('The supervisor client configuration escapes the journal root')
    data = json.loads(config.read_text(encoding='utf-8-sig')) if config.is_file() else {}
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError('Invalid client hooks configuration')
    add_client_hooks(data.setdefault('hooks', {}), repo, project, client, python)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    if not config.is_file() or config.read_text(encoding='utf-8-sig') != payload:
        atomic_write(config, payload)
    return True


def _live_plan(repo, project, target, revision, evidence, *, session_hash=None):
    """Recheck the selected task against its current journal scope, without running a solver."""
    import product_bootstrap
    gate = product_bootstrap._gate_for(repo, project)
    product_plan = import_module('product_plan')
    checkout = gate.Checkout(target['checkout'])
    binding = gate.require_binding(checkout, repo, project, target['product'])
    selector = gate.read_selector(checkout, binding)
    if selector['baseline'] != revision or selector['plan']['receiptSha256'] != evidence:
        raise ValueError('The current checkout plan is different from the session proof')
    plan, receipt = gate.selected_documents(repo, project, selector['plan'])
    active, _ = gate.graph_cli.active_project(repo)
    if active != project:
        raise ValueError('The enrolled product journal is not on its active branch')
    store = gate.ProjectStore(repo, project)
    primary = isinstance(receipt.get('inputs'), dict) and 'primaryModel' in receipt['inputs']
    def check_primary():
        # Primary collection acquires its own lock; do not recursively lock it.
        product_plan.check_scope(repo, project, store, plan, receipt, [], [], revision, session_hash=session_hash)
    if primary:
        check_primary()
    lock = gate.SaveLock(store.local / 'save.lock', report=False)
    lock.WAIT_SEC = 8
    with lock:
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        if not primary:
            product_plan.check_scope(repo, project, store, plan, receipt, rows, edges, revision, session_hash=session_hash)
        if gate.read_selector(checkout, binding) != selector:
            raise ValueError('The chosen plan changed during edit admission')
    if primary:
        check_primary()


def protected_targets(root=None):
    with database(root) as db:
        return [dict(row) for row in db.execute('SELECT id, repo, project, product, checkout FROM targets')]


def git_checkout(path):
    """Resolve a canonical or linked checkout, including additions and renames."""
    folder = path if path.is_dir() else path.parent
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    try:
        checkout, common = _git(str(folder), 'rev-parse', '--show-toplevel', '--path-format=absolute',
                                '--git-common-dir').decode('utf-8').splitlines()
        return _path(checkout), _path(common)
    except ValueError:
        return None, None


def matching_checkout(path, targets, discovered=None):
    checkout, common = discovered or git_checkout(path)
    enclosing = [target for target in targets if path.is_relative_to(Path(target['checkout']))]
    if enclosing:
        nearest = max(enclosing, key=lambda target: len(Path(target['checkout']).parts))
        if not checkout or nearest['checkout'] == checkout:
            return nearest
    if not checkout or not path.is_relative_to(Path(checkout)):
        return None
    for target in targets:
        try:
            own_common = _path(_git(target['checkout'], 'rev-parse', '--path-format=absolute',
                                    '--git-common-dir').decode('utf-8').strip())
        except ValueError:
            continue
        if common == own_common:
            return {**target, 'checkout': checkout,
                    'id': _target(target['repo'], target['project'], target['product'], checkout)}
    return None


def command_tool(name):
    return name in {'Bash', 'exec_command', 'shell_command', 'shell'}


def plan_admission(repo, project, target, session, *, root=None, session_id=None):
    if (target['repo'], target['project']) != (_path(repo), project):
        return (f'AGPK supervisor ({target["product"]}): select this product through AGPK '
                '["enrolled-products"] and use the checkout returned by isolate in this chat.')
    revision = _git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    prepare = (f'AGPK supervisor ({target["product"]}): prepare the start and plan from this chat. '
               'In Codex use the bounded AGPK requests in the cycle-supervisor guide. '
               'Select the enrolled checkout with isolate, start on its returned checkout, confirm '
               'the context pages, register the task, then draft and check the plan.')
    if not session:
        return prepare
    with database(root) as db:
        observed = db.execute("SELECT 1 FROM events WHERE target=? AND session=? AND step='start' LIMIT 1",
                              (target['id'], session)).fetchone()
    if not observed:
        return prepare
    try:
        import context_delivery
        receipt = context_delivery.require_confirmed(target['id'], session, revision, root=root,
                                                      require_plan=True, return_evidence=True)
    except ValueError as error:
        return f'AGPK supervisor ({target["product"]}): {error}'
    def events():
        with database(root) as db:
            start = db.execute("""SELECT seq, outcome, evidence, revision FROM events
                WHERE target=? AND actor='coordinator' AND step='start' AND session=?
                ORDER BY seq DESC LIMIT 1""", (target['id'], session)).fetchone()
            plan = db.execute("""SELECT seq, outcome, evidence, revision FROM events
                WHERE target=? AND actor='coordinator' AND step='plan' AND session=?
                AND outcome='passed' AND evidence=? ORDER BY seq DESC LIMIT 1""",
                (target['id'], session, receipt)).fetchone()
            return start, plan

    start, plan = events()
    if (not session or not start or not plan or start['revision'] != revision or plan['revision'] != revision
            or plan['seq'] <= start['seq']
            or start['outcome'] != 'passed' or plan['outcome'] != 'passed' or not plan['evidence']):
        return prepare
    try:
        context_delivery.require_confirmed(target['id'], session, revision, root=root, require_plan=True,
                                           expected_evidence=plan['evidence'])
        _live_plan(repo, project, target, revision, plan['evidence'], session_hash=session)
        import experimental_w2_standard as w2
        if w2.applies_to(repo, target['checkout']) or w2.session_workspace(repo):
            try:
                import product_bootstrap
                gate = product_bootstrap._gate_for(repo, project)
                policy = gate.policy_at(repo, project, gate.graph_cli.commit_sha(repo, 'HEAD'))
                gate.required_checks(policy, target['product'])
                if policy[target['product']].get('workflow', 1) == 2:
                    if not session_id or _session(session_id) != session:
                        raise ValueError('This W2 plan needs the trusted current session identity')
                    checkout = gate.Checkout(target['checkout'])
                    binding = gate.require_binding(checkout, repo, project, target['product'])
                    selector = gate.read_selector(checkout, binding)
                    selected, _ = gate.selected_documents(repo, project, selector['plan'])
                    import experimental_w2_task
                    experimental_w2_task.require(repo, project, target, session_id, target['product'],
                        target['checkout'], selected['id'], receipt=plan['evidence'])
            except ValueError as error:
                return 'AGPK W2 task: ' + str(error)
    except ValueError as error:
        return f'AGPK supervisor ({target["product"]}): {error}'
    try:
        current = context_delivery.require_confirmed(target['id'], session, revision, root=root,
                                                      require_plan=True, return_evidence=True)
    except ValueError as error:
        return f'AGPK supervisor ({target["product"]}): {error}'
    if current != receipt or events() != (start, plan):
        return 'AGPK supervisor: the current chat plan changed during edit admission.'
    return ''


def client_event(repo, project, client, data, *, root=None):
    event = data.get('hook_event_name')
    session, turn = data.get('session_id'), data.get('turn_id', '')
    if (event not in {'SessionStart', 'UserPromptSubmit', 'Stop'} or not isinstance(session, str)
            or not session or not isinstance(turn, str) or not isinstance(client, str)):
        return ''
    prompt = client == 'codex' and event == 'UserPromptSubmit'
    timeout = 0.12 if prompt else 10
    enrolled = enabled(repo, project, root=root, timeout=timeout)
    if not enrolled:
        # An installed client can deliver the owner's prompt before its first
        # isolate request restores the supervisor database. Keep the real event
        # so that recovery in this same turn can verify it.
        if not prompt:
            return ''
        from package_runtime import LOCK, read_pin
        # The local hook observes the event. Record it even if an unrelated
        # projected member is missing. Exact projection, product binding and
        # Codex source provenance are checked again at enrollment and isolate.
        if not (Path(repo) / LOCK).is_file() or read_pin(repo, 'HEAD', timeout=1) is None:
            return ''
    if not turn:
        # Some clients give no turn ID. Keep distinct turns without reading prompt content.
        turn = str(time.time_ns())
    with database(root, timeout=timeout) as db:
        db.execute('INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (_path(repo), project, client, sha256(session.encode()).hexdigest(),
                    sha256(turn.encode()).hexdigest(), event, time.time()))
        if enrolled:
            _retire_legacy_watch(db)
    # Prompt delivery records provenance without waiting for watcher health or restart.
    if prompt:
        return ''
    report = status(repo, project, root=root, include_products=False)
    if report['supervisor'] == 'incompatible':
        return ('AGPK supervisor is incompatible. Run architecture-supervisor.py stop on the shared host '
                'state, wait for its process to exit, then enable it again.')
    return ''

"""Host-local evidence and independent supervision for enrolled development cycles."""
from contextlib import contextmanager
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
         'test-efficacy', 'primary-critic'}
OUTCOMES = {'running', 'passed', 'failed', 'pending', 'not-applicable', 'blocked'}
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}')
INTERVAL = 5
MAX_COMMITS = 100
WATCHER_PROTOCOL = '4'
SCHEMA = """
CREATE TABLE IF NOT EXISTS journals (
    repo TEXT, project TEXT, PRIMARY KEY (repo, project)
);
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
CREATE TABLE IF NOT EXISTS incidents (
    target TEXT, code TEXT, subject TEXT, remedy TEXT, first_seen REAL, last_seen REAL, resolved REAL,
    PRIMARY KEY (target, code, subject, first_seen)
);
CREATE TABLE IF NOT EXISTS state (
    name TEXT PRIMARY KEY, value TEXT
);
"""


def host_state():
    from resource_manager import host_state as shared_state

    return shared_state()


def _path(path):
    return os.path.normcase(str(Path(path).resolve()))


def _target(repo, project, product, checkout):
    return sha256(json.dumps([_path(repo), project, product, _path(checkout)]).encode()).hexdigest()


@contextmanager
def database(root=None):
    folder = Path(root) if root is not None else host_state()
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / 'cycle-supervision.sqlite', timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.executescript(SCHEMA)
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


def enabled(repo, project, *, root=None):
    if not _database_exists(root):
        return False
    with database(root) as db:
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


def _session(value):
    return sha256(value.encode()).hexdigest() if isinstance(value, str) and value else None


def _record(db, target, actor, step, outcome, revision, evidence, run, artifact=None, dolt_pin=None):
    if (step not in STEPS or outcome not in OUTCOMES
            or (revision and not COMMIT.fullmatch(revision))
            or (evidence and not COMMIT.fullmatch(evidence))
            or (run and not ID.fullmatch(run)) or (dolt_pin and not re.fullmatch(r'[0-9a-v]{32}', dolt_pin))
            or (artifact and not re.fullmatch(r'knowledge/product-changes/[a-zA-Z0-9_.-]+\.json', artifact))):
        raise ValueError('Supervisor telemetry requires fixed step names and exact artifact identifiers')
    session = _session(os.environ.get('AGPK_CHAT_ID') or os.environ.get('CODEX_THREAD_ID')
                       or os.environ.get('CLAUDE_CODE_SESSION_ID'))
    db.execute('INSERT INTO events VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (target, actor, step, outcome, revision, evidence, run, session, artifact, dolt_pin, time.time()))


def record(repo, project, product, checkout, step, outcome, *, revision=None, evidence=None, artifact=None,
           ticket=None, dolt_pin=None, root=None):
    if not _database_exists(root):
        return
    target = _target(repo, project, product, checkout)
    with database(root) as db:
        if db.execute('SELECT 1 FROM targets WHERE id=?', (target,)).fetchone():
            _record(db, target, 'coordinator', step, outcome, revision, evidence, ticket, artifact, dolt_pin)


def record_agent(product, checkout, run, step, outcome, revision, *, root=None):
    if not _database_exists(root):
        return
    with database(root) as db:
        target = db.execute('SELECT id FROM targets WHERE checkout=? AND product=?',
                            (_path(checkout), product)).fetchone()
        if target:
            actor = 'primary-agent' if step == 'primary-critic' else 'local-agent'
            _record(db, target['id'], actor, step, outcome, revision, None, run)


def confirmed_save(repo, project, revision, *, root=None):
    """Correlate validated save callback with exact registered product record bytes."""
    if not enabled(repo, project, root=root):
        return
    with database(root) as db:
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
            with database(root) as db:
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

    passed = {(event['step'], event['revision'], event['evidence']) for event in events
              if event['outcome'] == 'passed'}
    starts = {revision for step, revision, _ in passed if step == 'start'}
    plans = {revision for step, revision, _ in passed if step == 'plan'}
    graph = {revision for step, revision, _ in passed if step == 'graph'}
    saved = {revision for step, revision, _ in passed if step == 'saved'}
    tested = {revision for step, revision, _ in passed if step == 'test'}
    efficacious = {revision for step, revision, _ in passed if step == 'test-efficacy'}
    primary = {revision for step, revision, _ in passed if step == 'primary-critic'}
    acceptance = {event['revision']: event['outcome'] for event in events if event['step'] == 'acceptance'}
    head = snapshot['head']
    if not snapshot['hooksPresent']:
        finding('missing-product-hooks', 'Run product-gate.py audit and reinstall the managed hooks.', head)
    if snapshot['dirty'] and head not in plans:
        finding('edit-without-observed-plan',
                'Preserve the edits separately. Run start and verify a plan on its clean baseline before continuing.', head)
    if len(snapshot['commits']) > MAX_COMMITS:
        finding('history-window-exceeded', 'Review the older revisions explicitly against the exact saved journal.')
    pending = snapshot['commits'][:MAX_COMMITS]
    if pending and len(snapshot['commits']) <= MAX_COMMITS and target['initial'] not in pending[-1][2:]:
        finding('baseline-disconnected', 'Confirm the checkout branch and its monitored starting revision.', head)
    for revision, tree, *parents in reversed(pending):
        if (len(parents) != 1 or parents[0] not in starts or parents[0] not in plans
                or ('commit-gate', parents[0], tree) not in passed):
            finding('commit-without-observed-gate',
                    'Run product-gate.py audit and verify the exact commit against its plan and source graph.', revision)
        if target['required_test'] and revision not in tested:
            finding('implementation-test-pending', 'Run product-development.py test on the exact clean checkout.', revision)
        if target['required_test'] == 2 and revision in tested:
            if revision not in efficacious:
                finding('test-efficacy-pending', 'Run the graph-bound assertion and its failing control.', revision)
            if revision not in primary:
                finding('primary-review-pending', 'Have a separate primary-model agent review the tested revision.',
                        revision)
        if revision in graph:
            if acceptance.get(revision) in {'pending', 'failed'}:
                finding('product-acceptance-incomplete',
                        'Resolve the unsuccessful product scenario check before delivery.', revision)
            if revision not in saved:
                finding('graph-not-confirmed-saved',
                        'Save the journal locally and run product-gate.py verify for the exact product commit.', revision)
        elif not target['required_test'] or revision in tested:
            finding('graph-registration-pending',
                    'Complete the applicable product check, then run product-development.py finish and save.', revision)

    completed = {}
    observed_efficacy = set()
    prerequisites = {'lean': 'researcher', 'developer': 'lean', 'critic': 'developer',
                     'review': 'critic', 'primary-critic': 'critic'}
    for event in events:
        if event['step'] == 'test-efficacy' and event['outcome'] == 'passed':
            observed_efficacy.add(event['revision'])
        if event['actor'] not in {'local-agent', 'primary-agent'} or event['outcome'] != 'passed':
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


def service_tick(root=None, *, heartbeat=True):
    with database(root) as db:
        targets = list(db.execute('SELECT * FROM targets ORDER BY id'))
        if heartbeat:
            from host_resources import process_identity

            db.executemany("INSERT OR REPLACE INTO state VALUES (?, ?)", (
                ('heartbeat', str(time.time())),
                ('pid', str(os.getpid())),
                ('protocolPid', str(os.getpid())),
                ('identity', process_identity(os.getpid()) or ''),
                ('protocol', WATCHER_PROTOCOL),
            ))
            db.execute("DELETE FROM state WHERE name IN ('starting', 'startingProtocol')")
    for target in targets:
        try:
            snapshot = inspect(target)
        except (ValueError, OSError, subprocess.SubprocessError):
            snapshot = {'findings': [{'code': 'checkout-unreadable', 'revision': None,
                                     'remedy': 'Check the enrolled checkout path and its local Git health.'}]}
        with database(root) as db:
            db.execute('BEGIN IMMEDIATE')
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


def _running_watcher(entries, now):
    from host_resources import process_identity

    elapsed = now - float(entries.get('heartbeat', 0))
    if 'pid' not in entries or not 0 <= elapsed <= 4 * INTERVAL:
        return None, None
    pid = int(entries['pid'])
    identity = process_identity(pid)
    if identity is None:
        return None, None
    protocol = (entries.get('protocol') if entries['pid'] == entries.get('protocolPid')
                and identity == entries.get('identity') else None)
    return pid, protocol


def status(repo, project, *, root=None):
    if not _database_exists(root):
        return {'supervisor': 'not-enabled', 'products': [], 'clientEvents': 0}
    with database(root) as db:
        key = (_path(repo), project)
        active = db.execute('SELECT 1 FROM journals WHERE repo=? AND project=?', key).fetchone()
        state = dict(db.execute('SELECT name, value FROM state'))
        pid, protocol = _running_watcher(state, time.time())
        products = []
        for row in db.execute('SELECT * FROM targets WHERE repo=? AND project=? ORDER BY product, checkout', key):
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
        health = 'stale'
        if pid is not None:
            health = ('stopping' if 'stop' in state else 'watching' if protocol == WATCHER_PROTOCOL
                      else 'incompatible')
    return {'supervisor': health, 'watcherPid': pid, 'watcherProtocol': protocol,
            'expectedWatcherProtocol': WATCHER_PROTOCOL,
            'products': products, 'clientEvents': sessions}


def ensure_watcher(root=None):
    folder = Path(root).resolve() if root is not None else host_state()
    now = time.time()
    with database(folder) as db:
        db.execute('BEGIN IMMEDIATE')
        entries = dict(db.execute('SELECT name, value FROM state'))
        pid, protocol = _running_watcher(entries, now)
        if pid is not None:
            if 'stop' in entries:
                raise ValueError('Wait for the existing AGPK supervisor to stop before restarting it')
            if protocol != WATCHER_PROTOCOL:
                raise ValueError('Incompatible AGPK supervisor protocol. Run architecture-supervisor.py stop, '
                                 'wait for that same host process to exit, then enable the supervisor again')
            return
        pending = now - float(entries.get('starting', 0))
        if 0 <= pending <= 4 * INTERVAL and 'stop' not in entries:
            if entries.get('startingProtocol') != WATCHER_PROTOCOL:
                raise ValueError('An incompatible supervisor is starting. Wait for it and then stop it')
            return
        db.execute("DELETE FROM state WHERE name='stop'")
        db.execute("INSERT OR REPLACE INTO state VALUES ('starting', ?)", (str(now),))
        db.execute("INSERT OR REPLACE INTO state VALUES ('startingProtocol', ?)", (WATCHER_PROTOCOL,))
    options = ({'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == 'nt' else {'start_new_session': True})
    try:
        with (folder / 'cycle-supervisor.log').open('ab') as log:
            subprocess.Popen([sys.executable, str(Path(__file__).with_name('architecture-supervisor.py')), 'watch',
                              '--host-state', str(folder)],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=folder, **options)
    except OSError:
        with database(folder) as db:
            removed = db.execute("DELETE FROM state WHERE name='starting' AND value=?", (str(now),))
            if removed.rowcount:
                db.execute("DELETE FROM state WHERE name='startingProtocol'")
        raise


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
    entries = {name: {'hooks': [handler]} for name in ('SessionStart', 'UserPromptSubmit', 'Stop')}
    matcher = 'apply_patch' if client == 'codex' else 'Edit|Write|MultiEdit'
    edit_handler = {'type': 'command', 'command': quote([*argv, '--pre-edit']), 'timeout': 60}
    entries['PreToolUse'] = {'matcher': matcher, 'hooks': [edit_handler]}
    for name, entry in entries.items():
        current = hooks.setdefault(name, [])
        if name == 'PreToolUse':
            legacy = {'matcher': matcher, 'hooks': [handler]}
            if legacy in current:
                current.remove(legacy)
        if entry not in current:
            current.append(entry)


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


def _live_plan(repo, project, target, revision, evidence):
    """Recheck the selected task against its current journal scope, without running a solver."""
    gate = import_module('product-gate')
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
    lock = gate.SaveLock(store.local / 'save.lock', report=False)
    lock.WAIT_SEC = 8
    with lock:
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        product_plan.check_scope(repo, project, store, plan, receipt, rows, edges, revision)
        if gate.read_selector(checkout, binding) != selector:
            raise ValueError('The chosen plan changed during edit admission')


def pre_edit(repo, project, client, data, *, root=None):
    """Guard explicit native editor calls on a known product production path."""
    if not enabled(repo, project, root=root):
        raise ValueError('The supervisor journal is not enrolled in the current host state')
    payload = data.get('tool_input')
    cwd = data.get('cwd')
    if not isinstance(payload, dict) or not isinstance(cwd, str):
        raise ValueError('Cannot determine the paths of the managed editor request')
    if client == 'codex' and data.get('tool_name') == 'apply_patch':
        patch = payload.get('command', payload.get('patch'))
        if not isinstance(patch, str):
            raise ValueError('Cannot read the managed patch')
        names = re.findall(r'^\*\*\* (?:Update File|Add File|Delete File|Move to): (.+)$', patch, re.M)
    elif client == 'claude' and data.get('tool_name') in {'Edit', 'Write', 'MultiEdit'}:
        names = [payload.get('file_path')]
    else:
        return ''
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError('Cannot determine the paths of the managed editor request')
    session = _session(data.get('session_id'))
    paths = set()
    for name in names:
        path = Path(cwd) / name.rstrip('\r')
        paths.update((Path(os.path.normcase(os.path.abspath(path))), Path(_path(path))))
    journal = (_path(repo), project)
    authorized = []
    with database(root) as db:
        targets = list(db.execute('SELECT id, repo, project, product, checkout FROM targets'))
        for target in targets:
            production = Path(target['checkout']) / 'src' / 'main'
            physical = Path(_path(production))
            if not any(path.is_relative_to(production) or path.is_relative_to(physical) for path in paths):
                continue
            if (target['repo'], target['project']) != journal:
                return (f'AGPK supervisor ({target["product"]}): use a chat from the journal '
                        'bound to this product checkout.')
            revision = _git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
            events = {step: db.execute("""
                SELECT seq, outcome, evidence FROM events
                WHERE target=? AND actor='coordinator' AND step=? AND session=? AND revision=?
                ORDER BY seq DESC LIMIT 1
                """, (target['id'], step, session, revision)).fetchone() for step in ('start', 'plan')}
            start, plan = events['start'], events['plan']
            if (not session or not start or not plan or plan['seq'] <= start['seq']
                    or start['outcome'] != 'passed' or plan['outcome'] != 'passed' or not plan['evidence']):
                return (f'AGPK supervisor ({target["product"]}): use product-development.py start and plan '
                        'from this chat on the clean exact baseline before editing production source.')
            authorized.append((target, revision, plan['evidence']))
    for target, revision, evidence in authorized:
        try:
            _live_plan(repo, project, target, revision, evidence)
        except ValueError as error:
            return f'AGPK supervisor ({target["product"]}): {error}'
    return ''


def client_event(repo, project, client, data, *, root=None):
    if not enabled(repo, project, root=root):
        return ''
    event = data.get('hook_event_name')
    session, turn = data.get('session_id'), data.get('turn_id', '')
    if (event not in {'SessionStart', 'UserPromptSubmit', 'Stop'} or not isinstance(session, str)
            or not session or not isinstance(turn, str) or not isinstance(client, str)):
        return ''
    if not turn:
        # Some clients give no turn ID. Keep distinct turns without reading prompt content.
        turn = str(time.time_ns())
    with database(root) as db:
        db.execute('INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (_path(repo), project, client, sha256(session.encode()).hexdigest(),
                    sha256(turn.encode()).hexdigest(), event, time.time()))
    report = status(repo, project, root=root)
    if report['supervisor'] == 'stale':
        ensure_watcher(root)
        return 'AGPK supervisor is restarting. Read architecture-supervisor.py status before editing.'
    if report['supervisor'] == 'incompatible':
        return ('AGPK supervisor is incompatible. Run architecture-supervisor.py stop on the shared host '
                'state, wait for its process to exit, then enable it again.')
    if report['supervisor'] == 'stopping':
        return 'AGPK supervisor is stopping. Wait for its process to exit before enabling it again.'
    for product in report['products']:
        observation = product['observation'] or {}
        if findings := observation.get('findings'):
            return f'AGPK supervisor ({product["product"]}): {findings[0]["remedy"]}'
    return ''

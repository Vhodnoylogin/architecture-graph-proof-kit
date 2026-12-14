"""Host-owned durable tickets for a finite local model run in its enrolled private journal."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time


OPERATIONS = {'agent-submit', 'agent-job', 'agent-retry'}
ACTIVE = {'queued', 'running'}
RETRYABLE = {'blocked', 'interrupted', 'cancelled', 'revision-requested'}
HEX = re.compile(r'[a-f0-9]{64}')
RUN = re.compile(r'[a-f0-9]{32}')
ROLES = ('researcher', 'developer', 'critic')


def _sha(raw):
    return sha256(raw).hexdigest()


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _ticket(message):
    # Changing the transport in the shared journal cannot launch another copy
    # of an unchanged task bound to the private verifier.
    return _sha(_encoded({key: message[key] for key in ('route', 'draft', 'pins', 'body')}))


@contextmanager
def _database():
    from cycle_supervisor import host_state
    root = host_state()
    root.mkdir(exist_ok=True, parents=True)
    path = root / 'agent-jobs.sqlite3'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The worker ticket database must be a direct host-local file')
    with closing(sqlite3.connect(path, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS jobs (ticket TEXT PRIMARY KEY, owner TEXT NOT NULL, '
                   'request TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL, '
                   'pid INTEGER, identity TEXT, detail TEXT, run TEXT, receipt TEXT, '
                   'child_pid INTEGER, child_identity TEXT)')
        db.execute('BEGIN IMMEDIATE')
        fields = {item['name'] for item in db.execute('PRAGMA table_info(jobs)')}
        if 'child_pid' not in fields:
            db.execute('ALTER TABLE jobs ADD COLUMN child_pid INTEGER')
            db.execute('ALTER TABLE jobs ADD COLUMN child_identity TEXT')
        with db:
            yield db


def _direct_bytes(path, limit):
    from storage_io import filesystem_path
    if path.resolve() != path or path.is_symlink():
        raise ValueError('Worker inputs and evidence must be direct local files')
    with filesystem_path(path).open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f'Worker input exceeds {limit} bytes: {path.name}')
    return raw


def _stop_epoch(route):
    import cycle_supervisor as monitor
    import session_drafts
    if monitor.stop_requested():
        raise ValueError('The host supervisor has an explicit stop request')
    state = session_drafts._control(session_drafts._where(route['source'], route['project'], route['session']))
    if state and state['phase'] == 'paused':
        raise ValueError('The owning chat is paused')
    return state['checkpoint'] if state else ''


def _inputs(route, draft_id):
    import agent_workflow
    import cycle_supervisor as monitor
    import package_runtime as packages
    import product_bootstrap as bootstrap
    private = Path(route['journal'])
    original = Path(route['source'])
    project = route['project']
    task_path = monitor.draft_directory(private, project) / (bootstrap._identifier(draft_id) + '.json')
    raw = _direct_bytes(task_path, agent_workflow.MAX_TASK_BYTES)
    task = json.loads(raw)
    if (not isinstance(task, dict) or task.get('product') != route['product']
            or not isinstance(task.get('plan'), dict) or not isinstance(task.get('journal'), dict)):
        raise ValueError('Use a task bound to this product and its approved Workflow 4 plan')
    bootstrap._identifier(task['id'])
    profile = private.parent / 'local/agpk-agent-profile'
    recipe = profile / 'recipe.json'
    if not recipe.exists():
        recipe = private / 'infrastructure/deploy/profiles/local-agents-pilot.json'
    body = {'task': raw.decode('utf-8'), 'host': _direct_bytes(profile / 'host.json', 512 * 1024).decode('utf-8'),
            'recipe': _direct_bytes(recipe, 512 * 1024).decode('utf-8')}
    bindings = json.loads(body['host'].encode('utf-8'))['bindings']
    if not isinstance(bindings, dict) or bindings.keys() != set(ROLES):
        raise ValueError('Bind each private worker role before submitting its task')
    for role in ROLES:
        path = Path(bindings[role])
        if not path.is_absolute():
            raise ValueError('Each machine binding must use an absolute path')
        body[role] = _direct_bytes(path, 512 * 1024).decode('utf-8')
    pins = packages.package_pins(private, 'HEAD', project)
    origin = packages.read_pin(original)
    if not pins or not origin:
        raise ValueError('A private worker requires installed source and private package pins')
    return {'route': route, 'draft': draft_id, 'origin': origin, 'pins': pins, 'body': body}


def _reply(row):
    reply = {'ticket': row['ticket'], 'attempt': row['attempt'], 'status': row['status'],
             'task': json.loads(json.loads(row['request'])['body']['task'])['id']}
    for key, field in [('detail', 'detail'), ('run', 'runId'), ('receipt', 'receiptSha256')]:
        if row[key]:
            reply[field] = row[key]
    if row['status'] in ACTIVE:
        reply.update(_progress(row))
    return reply


def _staging(route, ticket, attempt):
    import product_bootstrap
    runs = product_bootstrap._agent_runs(Path(route['journal']), route['project'])
    return runs / '.jobs' / ticket / str(attempt)


def _progress(row):
    """Names only. A partial receipt is diagnostic and can never pass acceptance."""
    from storage_io import filesystem_path
    request = json.loads(row['request'])
    task = json.loads(request['body']['task'])
    root = _staging(request['route'], row['ticket'], row['attempt']) / task['id']
    try:
        entries = iter(filesystem_path(root).iterdir())
        run = next(entries)
        if not RUN.fullmatch(run.name) or next(entries, None) is not None:
            return {}
        raw = _direct_bytes(run / 'receipt.json', 256 * 1024)
        receipt = json.loads(raw)
        if receipt['id'] != run.name or receipt['taskSha256'] != _sha(request['body']['task'].encode('utf-8')):
            return {}
        stages = receipt['stages']
        stage = next((name for name in ('researcher', 'lean', 'developer', 'critic')
                      if stages.get(name, {}).get('status') == 'running'), None)
        return {'stage': stage} if stage else {}
    except (OSError, StopIteration, ValueError, TypeError, KeyError):
        return {}


def _alive(pid, identity):
    from host_resources import process_identity
    return bool(pid and identity and process_identity(pid) in (identity, '?'))


def _attempt_result(row):
    ticket, attempt = row['ticket'], row['attempt']
    path = _directory(ticket, attempt) / 'result.json'
    result = json.loads(_direct_bytes(path, 8192))
    if not isinstance(result, dict) or result.get('ticket') != ticket or result.get('attempt') != attempt:
        raise ValueError('The worker result does not belong to this attempt')
    return result


def _terminal(row, *, result=None):
    """Publish the already verified run, including after a crash on either side of its rename."""
    from durable_file import flush_directory
    from storage_io import filesystem_path
    ticket, attempt = row['ticket'], row['attempt']
    if result is None:
        result = _attempt_result(row)
    status, detail = result['status'], result.get('detail', '')
    run, digest = result.get('runId'), result.get('receiptSha256')
    if not isinstance(detail, str) or status not in RETRYABLE | {'pending-review', 'stale'}:
        raise ValueError('Unknown terminal worker result')
    if run is None and digest is None and status in {'blocked', 'stale', 'interrupted'}:
        return status, detail, None, None
    if not isinstance(run, str) or not RUN.fullmatch(run) or not isinstance(digest, str) or not HEX.fullmatch(digest):
        raise ValueError('Missing exact terminal run or receipt')
    request = json.loads(row['request'])
    task = json.loads(request['body']['task'])
    import product_bootstrap
    route = request['route']
    runs = product_bootstrap._agent_runs(Path(route['journal']), route['project'])
    root = runs / task['id'] / run
    stashed = _staging(route, ticket, attempt) / task['id'] / run
    if stashed != stashed.resolve() or root != root.resolve():
        raise ValueError('The terminal run is indirect')
    if filesystem_path(stashed).is_dir() == filesystem_path(root).is_dir():
        raise ValueError('The verified run needs one unique publication directory')
    selected = stashed if filesystem_path(stashed).is_dir() else root
    receipt = selected / 'receipt.json'
    raw = _direct_bytes(receipt, 256 * 1024)
    record = json.loads(raw)
    execution = _direct_bytes(receipt.with_name('execution.json'), 512 * 1024)
    if (_sha(raw) != digest or _sha(execution) != result.get('executionSha256')
            or record.get('id') != run or record.get('status') != status
            or record.get('taskSha256') != _sha(request['body']['task'].encode('utf-8'))):
        raise ValueError('Final private evidence has changed since worker verification')
    if selected == stashed:
        filesystem_path(root.parent).mkdir(parents=True, exist_ok=True)
        filesystem_path(stashed).rename(filesystem_path(root))
        flush_directory(filesystem_path(root.parent))
    return status, detail, run, digest


def _live_process(row):
    return _alive(row['pid'], row['identity']) or _alive(row['child_pid'], row['child_identity'])


def _recovery_result(row):
    """Verify the selected checkout without holding the worker ticket database lock."""
    if (row is None or row['run'] or row['receipt'] or not row['child_pid'] or not row['child_identity']
            or not (row['status'] == 'blocked' or (row['status'] == 'interrupted'
                    and (row['detail'] or '').startswith('Worker exited without confirmed terminal evidence. ')))
            or _live_process(row)):
        return None
    try:
        ticket, attempt = row['ticket'], row['attempt']
        message = json.loads(row['request'])
        result = _attempt_result(row)
        if (result['status'] != 'pending-review' or _ticket(message) != ticket
                or not _permitted(message['route'], message['epoch'])):
            return None
        recorded = json.loads(_direct_bytes(_directory(ticket, attempt) / 'request.json', 32768))
        if recorded != {key: value for key, value in message.items() if key not in {'body', 'epoch'}}:
            return None
        _verify_restored(message)
        return result
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def _recover_finished_attempt(db, row, expected, result):
    if result is None or tuple(row) != tuple(expected) or _live_process(row):
        return row
    message = json.loads(row['request'])
    try:
        if (_attempt_result(row) != result or not _selected_route(message)
                or not _permitted(message['route'], message['epoch'])):
            return row
        terminal = _terminal(row, result=result)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return row
    db.execute('UPDATE jobs SET status=?,detail=?,run=?,receipt=? WHERE ticket=?', (*terminal, row['ticket']))
    return db.execute('SELECT * FROM jobs WHERE ticket=?', (row['ticket'],)).fetchone()


def _orphan(db, row):
    if row['status'] not in ACTIVE or _live_process(row):
        return row
    message = json.loads(row['request'])
    if not _permitted(message['route'], message['epoch']):
        terminal = ('cancelled', 'The owning chat was stopped', None, None)
    else:
        try:
            if not _selected_route(message):
                terminal = ('stale', 'The private route or verifier changed. Submit its current draft.', None, None)
            else:
                terminal = _terminal(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            terminal = ('interrupted', 'Worker exited without confirmed terminal evidence. ' + str(exc)[:500], None, None)
    db.execute('UPDATE jobs SET status=?,detail=?,run=?,receipt=? WHERE ticket=?', (*terminal, row['ticket']))
    return db.execute('SELECT * FROM jobs WHERE ticket=?', (row['ticket'],)).fetchone()


def _launch(db, ticket, attempt):
    from background_console import background_console_options
    from host_resources import process_identity
    script = Path(__file__).resolve()
    # This is a finite monitored job, independent of the shell hook. Its child cannot
    # run code until the SQLite transaction publishes its exact process identity.
    process = subprocess.Popen([sys.executable, '-I', '-B', str(script), 'monitor', ticket, str(attempt)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               cwd=script.parents[3], **background_console_options(start_new_session=True))
    identity = process_identity(process.pid)
    if not identity or identity == '?':
        process.kill()
        process.wait()
        raise ValueError('Could not establish the background worker process identity')
    db.execute('UPDATE jobs SET pid=?,identity=? WHERE ticket=?', (process.pid, identity, ticket))


def request(source, project, session, route, args):
    import private_verifier_dispatch as dispatch
    if (not route or len(args) < 4 or not isinstance(args[3], str)
            or len(args) != 4 and (args[0] != 'agent-retry' or len(args) != 5)):
        raise ValueError('Use the private product, checkout and one worker draft or ticket')
    dispatch._match(route, session, project, args[2], args[1])
    if dispatch._canonical(source) != route['source']:
        raise ValueError('This session belongs to a different source journal')
    owner = _sha(_encoded([route[key] for key in ('source', 'project', 'session', 'product', 'checkout')]))
    op, selector = args[0], args[3]
    previous = args[4] if len(args) == 5 else 1
    if type(previous) is not int or previous < 1:
        raise ValueError('Retry the positive attempt number returned by agent-job')
    if op == 'agent-submit':
        message = _inputs(route, selector)
        ticket = _ticket(message)
    elif op in {'agent-job', 'agent-retry'} and HEX.fullmatch(selector):
        ticket = selector
    else:
        raise ValueError('Invalid agent job request or ticket')
    with _database() as db:
        existing = db.execute('SELECT * FROM jobs WHERE ticket=? AND owner=?', (ticket, owner)).fetchone()
    recovered = _recovery_result(existing)
    restored = None
    if op == 'agent-retry':
        if existing and existing['status'] == 'stale' and existing['attempt'] == previous:
            old = json.loads(existing['request'])
            message = _inputs(route, old['draft'])
            if _ticket(message) != ticket:
                raise ValueError('Worker inputs or package changed; submit the current draft')
            _stop_epoch(route)
            _verify_restored(message)
            restored = existing['attempt']
    with _database() as db:
        row = db.execute('SELECT * FROM jobs WHERE ticket=? AND owner=?', (ticket, owner)).fetchone()
        if row:
            row = _recover_finished_attempt(db, row, existing, recovered)
            row = _orphan(db, row)
            if (op != 'agent-retry' or previous < row['attempt'] or row['status'] in ACTIVE
                    or (recovered is not None and row['status'] == 'pending-review' and previous == row['attempt'])):
                return _reply(row)
            if previous != row['attempt']:
                raise ValueError('Retry only the last observed attempt')
            if row['status'] not in RETRYABLE and not (row['status'] == 'stale' and restored == previous):
                raise ValueError('Retry only a failed attempt. Capture the successful run.')
            raw = json.loads(row['request'])
            message = _inputs(route, raw['draft'])
            if _ticket(message) != ticket:
                raise ValueError('Worker inputs or package changed; submit the current draft')
        elif op != 'agent-submit':
            raise ValueError('Unknown worker ticket for this chat and product')
        epoch = _stop_epoch(route)
        attempt = row['attempt'] + 1 if row else 1
        active = list(db.execute("SELECT * FROM jobs WHERE owner=? AND status IN ('queued','running')", (owner,)))
        if sum(_orphan(db, item)['status'] in ACTIVE for item in active) >= 8:
            raise ValueError('Poll the active worker jobs before submitting another')
        document = {**message, 'epoch': epoch}
        db.execute('INSERT OR REPLACE INTO jobs(ticket,owner,request,attempt,status) VALUES (?,?,?,?,?)',
                   (ticket, owner, _encoded(document).decode('ascii'), attempt, 'queued'))
        _launch(db, ticket, attempt)
        return _reply(db.execute('SELECT * FROM jobs WHERE ticket=?', (ticket,)).fetchone())


def _directory(ticket, attempt):
    from cycle_supervisor import host_state
    path = host_state() / 'agent-jobs' / ticket / str(attempt)
    if path != path.resolve():
        raise ValueError('Worker request storage must be direct')
    return path


def _publish(ticket, attempt, status, detail='', run=None, receipt=None):
    with _database() as db:
        db.execute("UPDATE jobs SET status=?,detail=?,run=?,receipt=? WHERE ticket=? AND attempt=? "
                   "AND pid=? AND status IN ('queued','running')",
                   (status, detail[:1500], run, receipt, ticket, attempt, os.getpid()))


def _permitted(route, epoch):
    try:
        return _stop_epoch(route) == epoch
    except ValueError:
        return False


def _selected_route(message):
    import experimental_session_router as router
    import package_runtime as packages
    route = message['route']
    project = route['project']
    return (router.resolve(Path(route['source']), project, route['session']) == route
            and packages.package_pins(Path(route['journal']), 'HEAD', project) == message['pins'])


def _verify_restored(message):
    """Reopen a stale ticket only on the same private, currently selected Git/plan/proof tuple."""
    import package_runtime as packages
    from background_console import background_console_options
    route = message['route']
    private = Path(route['journal'])
    if not _selected_route(message):
        raise ValueError('The original private selection is unavailable')
    packages.verify_projection(private, route['project'])
    task = json.loads(message['body']['task'])
    payload = {'route': route, 'pins': message['pins'],
               'task': {key: task[key] for key in ('product', 'baseline', 'plan', 'journal')}}
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('GIT_', 'PYTHON'))}
    env.update(AGPK_CHAT_ID=route['session'], GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0')
    result = subprocess.run([sys.executable, '-I', '-B', '-S', str(Path(__file__).resolve()), 'check-selection'],
                            input=_encoded(payload), cwd=private, env=env, capture_output=True, timeout=40,
                            **background_console_options())
    if result.returncode or result.stdout != b'restored':
        raise ValueError('Restore the exact approved plan and baseline before retrying this ticket. '
                         + result.stderr.decode('utf-8', 'replace')[-500:])


def _check_selection(payload):
    from importlib import import_module
    import cycle_supervisor as supervisor
    import package_runtime as packages
    import product_bootstrap as bootstrap
    route, task = payload['route'], payload['task']
    private, project = Path(route['journal']), route['project']
    if (os.path.normcase(str(Path.cwd().resolve())) != route['journal']
            or os.environ.get('AGPK_CHAT_ID') != route['session'] or task['product'] != route['product']
            or packages.package_pins(private, 'HEAD', project) != payload['pins']
            or not supervisor.enabled(private, project)):
        raise ValueError('Private package, session or enrollment changed')
    checkout = Path(route['checkout'])
    bootstrap._product(private, project, supervisor.protected_targets(), task['product'], checkout)
    gate = import_module('product-gate')
    product = gate.Checkout(checkout)
    binding = gate.require_binding(product, private, project, task['product'])
    _current_plan(gate, product, binding, task)
    plan, proof = gate.selected_documents(private, project, task['plan'])
    if (plan['version'] != 4 or plan['product'] != task['product']
            or task['journal'] != {'gitCommit': proof['journalCommit'], 'doltRevision': proof['doltRevision']}):
        raise ValueError('Selected W4 plan or recorded Git/Dolt pair changed')


def _stop_process(process):
    """Allow the pinned resource manager to release independently grouped POSIX tools."""
    from host_resources import stop_group
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    stop_group(process)


def _watch_parent():
    if os.name != 'nt':
        import signal
        from threading import Thread

        def stop(signum, frame):
            raise SystemExit('Worker supervisor stopped')

        def read_parent():
            sys.stdin.buffer.read(1)
            os.kill(os.getpid(), signal.SIGTERM)

        signal.signal(signal.SIGTERM, stop)
        Thread(target=read_parent, daemon=True).start()


def _monitor(ticket, attempt):
    import package_runtime as packages
    from background_console import background_console_options
    from durable_file import durable_bytes
    from host_resources import attach_windows_job, process_identity
    import agent_workflow
    with _database() as db:
        row = db.execute('SELECT * FROM jobs WHERE ticket=? AND attempt=?', (ticket, attempt)).fetchone()
        if (not row or row['status'] != 'queued' or row['pid'] != os.getpid()
                or row['identity'] != process_identity(os.getpid())):
            return
        message = json.loads(row['request'])
    epoch = message.pop('epoch')
    route, body = message['route'], message['body']
    private, source = Path(route['journal']), Path(route['source'])
    project, session = route['project'], route['session']
    if _ticket(message) != ticket or not _permitted(route, epoch):
        _publish(ticket, attempt, 'cancelled', 'Worker request changed or the owning chat was stopped')
        return
    if not _selected_route(message):
        _publish(ticket, attempt, 'stale', 'The private route or package selection changed; submit the current draft')
        return
    if packages.read_pin(source) != message['origin']:
        _publish(ticket, attempt, 'interrupted', 'The shared dispatcher upgraded before launch. Retry this ticket.')
        return
    installed = packages.verify_projection(source, project)
    script = Path(__file__).resolve()
    if (script != source / 'infrastructure/deploy/tools/agent_jobs.py'
            or installed.get('infrastructure/deploy/tools/agent_jobs.py') != packages.file_digest(script)):
        raise ValueError('The worker dispatcher differs from the installed source package')
    packages.verify_projection(private, project)
    directory = _directory(ticket, attempt)
    directory.mkdir(parents=True, exist_ok=False)
    for name, content in body.items():
        durable_bytes(directory / (name + '.json'), content.encode('utf-8'))
    durable_bytes(directory / 'request.json', _encoded({k: v for k, v in message.items() if k != 'body'}))
    agent_workflow._read_task(directory / 'task.json')
    recipe = json.loads(body['recipe'].encode('utf-8'))
    # Include separate allowances for plan verification, queue waits, model load,
    # and all Lean obligations. Enforce the portable recipe's own per-role maxima.
    budgets = [v['timeoutSeconds'] for v in recipe['roles'].values()]
    if len(budgets) != 3 or any(type(n) is not int or not 1 <= n <= 1800 for n in budgets):
        raise ValueError('Invalid worker recipe time budgets')
    timeout = 1200 + sum(budgets) * 2 + 12 * 120
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('GIT_', 'PYTHON'))}
    env.update(AGPK_CHAT_ID=session, GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0', PYTHONUTF8='1')
    terminal = None
    with (directory / 'worker.log').open('xb') as log, subprocess.Popen(
            [sys.executable, '-I', '-B', '-S', str(script), 'selected', ticket, str(attempt)],
            cwd=private, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log,
            **background_console_options(start_new_session=True)) as process:
        cleanup = process.kill if os.name == 'nt' else lambda: _stop_process(process)
        try:
            if os.name == 'nt':
                cleanup = attach_windows_job(process)
            child_id = process_identity(process.pid)
            if not child_id or child_id == '?':
                raise ValueError('Could not verify the selected worker identity')
            with _database() as db:
                db.execute("UPDATE jobs SET child_pid=?,child_identity=?,status='running' "
                           "WHERE ticket=? AND attempt=? AND pid=? AND status='queued'",
                           (process.pid, child_id, ticket, attempt, os.getpid()))
            process.stdin.write(b'go\n')
            process.stdin.flush()
            deadline = time.monotonic() + timeout
            while True:
                if not _permitted(route, epoch):
                    terminal = ('cancelled', 'The owning chat was stopped')
                    break
                if time.monotonic() > deadline:
                    terminal = ('interrupted', 'The bounded worker deadline expired')
                    break
                try:
                    process.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            cleanup()
            process.stdin.close()
    if terminal:
        _publish(ticket, attempt, *terminal)
    elif process.returncode:
        _publish(ticket, attempt, 'interrupted', 'The selected worker exited before recording a result')
    elif not _selected_route(message):
        _publish(ticket, attempt, 'stale', 'The private route or package changed. Submit the current draft.')
    elif not _permitted(route, epoch):
        _publish(ticket, attempt, 'cancelled', 'The owning chat was stopped')
    else:
        _publish(ticket, attempt, *_terminal(row))


class StaleTask(ValueError):
    pass


def _current_plan(gate, product, binding, task):
    try:
        selected = gate.read_selector(product, binding)
    except ValueError as exc:
        if not product.plan_path.is_file():
            raise ValueError('Restore the approved private plan, then retry this ticket.') from exc
        raise StaleTask('The private selector no longer applies. Select the current plan and submit its draft.') from exc
    if selected['plan'] != task['plan'] or selected['baseline'] != task['baseline']:
        raise StaleTask('The private selection changed. Submit a draft bound to its current plan and baseline.')
    return selected


def _selected(ticket, attempt, directory):
    """Use only the selected, verified package in this interpreter, including its preflight and agent CLI."""
    from importlib import import_module
    import argparse
    import agent_workflow
    import agent_capture
    import cycle_supervisor as monitor
    import experimental_partial_lfs as lfs
    import package_runtime as packages
    import product_bootstrap as bootstrap
    from durable_file import durable_bytes
    from local_execution import require_local_execution
    from storage_io import filesystem_path
    require_local_execution()
    message = json.loads(_direct_bytes(directory / 'request.json', 32768))
    route = message['route']
    private, project = Path(route['journal']), route['project']
    if (os.path.normcase(str(Path.cwd().resolve())) != route['journal'] or route['session'] != os.environ['AGPK_CHAT_ID']
            or packages.package_pins(private, 'HEAD', project) != message['pins']):
        raise ValueError('The worker is outside the selected pinned private journal')
    body = {name: _direct_bytes(directory / (name + '.json'), 512 * 1024).decode('utf-8')
            for name in ('task', 'recipe', 'host', *ROLES)}
    if _ticket({**message, 'body': body}) != ticket:
        raise ValueError('The immutable task or runtime configuration no longer matches its ticket')
    checkout = Path(route['checkout'])
    if not monitor.enabled(private, project):
        raise ValueError('The private journal is not enrolled')
    target = bootstrap._product(private, project, monitor.protected_targets(), route['product'], checkout)
    task_path = directory / 'task.json'
    task, _, _ = agent_workflow._read_task(task_path)
    if task.get('product') != route['product'] or not task.get('plan') or not task.get('journal'):
        raise ValueError('Use an approved W4 worker task for the selected product')
    gate = import_module('product-gate')
    product = gate.Checkout(checkout)
    binding = gate.require_binding(product, private, project, task['product'])
    selected = _current_plan(gate, product, binding, task)
    bootstrap._live(private, project, route['session'], target)
    marker = lfs._marker(private)
    if lfs.enabled(private, project) or marker.exists() or marker.is_symlink():
        lfs.require_scope(private, project, checkout, list(dict.fromkeys(task['inputs'] + task['allowedChanges'])))
    cli = import_module('local-agents')
    parser = argparse.ArgumentParser()
    cli.add_commands(parser)
    args = parser.parse_args(bootstrap._agent_command(private, project, checkout, 'agent-run', [message['draft']]))
    if args.command != 'run' or args.checkout != checkout:
        raise ValueError('The private verifier did not select its enrolled worker')
    host = json.loads(body['host'].encode('utf-8'))
    host['bindings'] = {role: str(directory / (role + '.json')) for role in ROLES}
    args.task, args.host, args.recipe = task_path, directory / 'bound-host.json', directory / 'recipe.json'
    durable_bytes(args.host, _encoded(host))
    args.runs = _staging(route, ticket, attempt)
    if args.runs.resolve() != args.runs:
        raise ValueError('The private attempt history is indirect')
    result = cli.run(args)
    run = result['id']
    if not RUN.fullmatch(run):
        raise ValueError('The worker returned an invalid attempt identity')
    path = args.runs / task['id'] / run / 'receipt.json'
    if Path(result['receiptPath']).resolve() != path.resolve() or path != path.resolve():
        raise ValueError('The returned receipt differs from its private run identity')
    raw = _direct_bytes(path, agent_workflow.MAX_ARTIFACT_BYTES)
    execution_path = filesystem_path(path.with_name('execution.json'))
    execution = cli.read_object(execution_path)
    recipe = cli.portable_recipe(cli.read_object(args.recipe))
    projected = packages.verify_projection(private, project)
    if packages.package_pins(private, 'HEAD', project) != message['pins']:
        raise StaleTask('The private verifier changed. Submit the current draft.')
    if _current_plan(gate, product, gate.require_binding(product, private, project, task['product']), task) != selected:
        raise StaleTask('The approved selection changed during execution. Submit the current plan and task.')
    files = {name: projected['infrastructure/deploy/tools/' + name] for name in cli.TOOL_FILES}
    if (execution != {'version': 1, 'recipe': recipe, 'receiptSha256': _sha(raw), 'toolSha256': files}
            or result['taskSha256'] != _sha(body['task'].encode('utf-8'))):
        raise ValueError('The terminal receipt or execution differs from the pinned task and worker')
    verified = agent_capture.portable_receipt(path, recipe=recipe)
    if verified != json.loads(raw) or verified['status'] != result['status']:
        raise ValueError('The terminal worker receipt differs from its verified portable evidence')
    reply = {'ticket': ticket, 'attempt': attempt, 'status': verified['status'], 'runId': run,
             'receiptSha256': _sha(raw), 'executionSha256': _sha(_direct_bytes(execution_path, 512 * 1024))}
    if verified['status'] in agent_capture.FAILED:
        diagnostic = cli.read_object(filesystem_path(path.with_name('diagnostic.json')))
        reply['detail'] = str(diagnostic.get('detail', 'Read the terminal diagnostic artifact'))[:1500]
    durable_bytes(directory / 'result.json', _encoded(reply))


if __name__ == '__main__':
    if sys.argv[1:] == ['check-selection'] and sys.flags.isolated and sys.flags.no_site:
        sys.path.insert(0, str(Path.cwd() / 'infrastructure/deploy/tools'))
        _check_selection(json.loads(sys.stdin.buffer.read(65537)))
        sys.stdout.buffer.write(b'restored')
        sys.exit(0)
    mode, ticket, number = sys.argv[1:]
    if not HEX.fullmatch(ticket) or not number.isdecimal() or not sys.flags.isolated:
        raise SystemExit('Invalid isolated worker entry point')
    attempt = int(number)
    if mode == 'selected':
        if not sys.flags.no_site or sys.stdin.buffer.readline() != b'go\n':
            raise SystemExit('The private worker lost its supervising process before launch')
        _watch_parent()
        sys.path.insert(0, str(Path.cwd() / 'infrastructure/deploy/tools'))
        directory = _directory(ticket, attempt)
        try:
            _selected(ticket, attempt, directory)
        except Exception as exc:
            from durable_file import durable_bytes
            status = 'stale' if isinstance(exc, StaleTask) else 'blocked'
            durable_bytes(directory / 'result.json', _encoded({'ticket': ticket, 'attempt': attempt,
                          'status': status, 'detail': str(exc)[:1500]}))
    elif mode == 'monitor':
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            _monitor(ticket, attempt)
        except Exception as exc:
            _publish(ticket, attempt, 'blocked', str(exc))
    else:
        raise SystemExit('Unknown worker mode')

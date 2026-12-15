"""Bounded plan-preparation operations for managed client tool hooks."""
import json
from hashlib import sha256
import heapq
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import sys
import tempfile
from uuid import uuid4

import cycle_supervisor as supervisor
import context_delivery


PREFIX = 'AGPK '
OUTPUT_LIMIT = 60000
PAGE_SIZE = 12000


def _primary_plan_applies(repo, project, product, checkout, session, plan_id):
    """Route only the addressed product's W4 plan to its isolated session."""
    import primary_model_plan
    if not primary_model_plan.enabled(repo, project):
        return False
    gate = _gate_for(repo, project)
    head = gate.graph_cli.commit_sha(repo, 'HEAD')
    policy = gate.policy_at(repo, project, head)
    gate.required_checks(policy, product)
    workflow = policy[product].get('workflow', 1)
    if type(workflow) is not int or workflow < 4:
        return False
    task_path = primary_model_plan._task_path(repo)
    if not task_path.exists() and not task_path.is_symlink():
        return False
    primary_model_plan.task(repo, project, session, product, checkout, plan_id)
    route = primary_model_plan._trusted_route(repo, project, session)
    if route['product'] != product or route['checkout'] != supervisor._path(checkout):
        raise ValueError('The primary W4 session route belongs to another product or checkout')
    return True


def request(command):
    if not isinstance(command, str) or not command.startswith(PREFIX):
        return None
    if len(command) > 4096:
        raise ValueError('AGPK request exceeds 4096 characters')
    args = json.loads(command.removeprefix(PREFIX))
    if not isinstance(args, list) or not args or not isinstance(args[0], str):
        raise ValueError('Use AGPK followed by a JSON array')
    return args


def _absolute(value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError('Use an absolute path')
    return Path(supervisor._path(value))


def _gate_for(repo, project):
    gate = supervisor.import_module('product-gate')
    expected = Path(repo) / 'infrastructure/deploy/tools/product-gate.py'
    if Path(gate.__file__).resolve() != expected.resolve():
        from importlib import util
        from package_runtime import verify_projection
        verify_projection(repo, project, core_only=True)
        spec=util.spec_from_file_location('isolated_product_gate',expected)
        if spec is None or spec.loader is None:raise ValueError('The isolated product gate is unavailable')
        gate=util.module_from_spec(spec);spec.loader.exec_module(gate)
    return gate


def _registered_product(repo, project, targets, product, checkout, *, exact=False):
    registered = (next((entry for entry in targets if entry['checkout'] == str(checkout)), None)
                  if exact else supervisor.matching_checkout(checkout, targets))
    if (not registered or registered['checkout'] != str(checkout)
            or (registered['repo'], registered['project'], registered['product'])
            != (supervisor._path(repo), project, product)):
        raise ValueError('Use the exact enrolled product checkout for this journal')
    return registered


def _product(repo, project, targets, product, checkout):
    registered = _registered_product(repo, project, targets, product, checkout)
    gate = _gate_for(repo, project)
    gate.require_binding(gate.Checkout(checkout), repo, project, product)
    return registered


def _repair_missing_projection(repo, project):
    """Restore only absent members from the already pinned, verified local ZIP."""
    import package_runtime as package
    from contextlib import ExitStack

    state_path = package.local_state(repo)
    missing_state = not state_path.exists() and not state_path.is_symlink()
    if missing_state:
        release = repo.parent / 'local' / 'releases'
        if not release.is_dir() or release.resolve() != release or release.is_symlink():
            raise ValueError('Local package state is missing; the verified ZIP directory is unavailable: ' + str(release))
        state = None
    else:
        if state_path.is_symlink() or state_path.resolve() != state_path:
            raise ValueError('The local package state is redirected')
        release, state = package.state_release_dir(repo)
    pins = package.package_pins(repo, 'HEAD', project)
    if not pins or (state is not None and (pins != state.get('pins') or not isinstance(state.get('files'), dict))):
        raise ValueError('The installed package state does not match the saved pin')
    members = {}
    with ExitStack() as stack:
        for pin in pins:
            archive, files = stack.enter_context(package.package(pin, release))
            for name, details in files.items():
                if name in members and members[name][1] != details:
                    raise ValueError('Pinned packages conflict on a projected member')
                members[name] = (archive, details)
        expected = {name: details['sha256'] for name, (_, details) in members.items()}
        if state is not None and expected != state['files']:
            raise ValueError('Installed package member identities changed')
        missing = []
        for name, (_, details) in members.items():
            path = package.destination(repo, name)
            if path.exists():
                if not path.is_file() or package.file_digest(path) != details['sha256']:
                    raise ValueError('A changed package member requires reviewed recovery: ' + str(path))
            else:
                missing.append(name)
        if not missing and not missing_state:
            raise ValueError('Projection failed for a reason other than missing package members')
        listed = '\0'.join(members).encode('utf-8') + b'\0'
        ignored = package.git(repo, 'check-ignore', '-z', '--stdin', data=listed, check=False)
        if ignored.returncode not in (0, 1) or set(ignored.stdout.decode('utf-8').split('\0')) != {*members, ''}:
            raise ValueError('Package recovery requires ignored projected paths')
        tracked = set(package.git(repo, 'ls-files', '-z').stdout.decode('utf-8').split('\0'))
        if members.keys() & tracked:
            raise ValueError('Package recovery refuses tracked projected paths')
        for name in missing:
            archive, details = members[name]
            path = package.destination(repo, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            if package.destination(repo, name) != path:
                raise ValueError('Package destination changed during recovery')
            fd, temporary = tempfile.mkstemp(prefix='.agpk-recovery-', dir=path.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    content = archive.read(name)
                    if package.digest(content) != details['sha256']:
                        raise ValueError('Pinned package member changed during recovery')
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                if details['executable']:
                    os.chmod(temporary, os.stat(temporary).st_mode | 0o111)
                os.link(temporary, path)  # fails if another writer created the destination
            finally:
                Path(temporary).unlink(missing_ok=True)
        if missing_state:
            # No guessed archive provenance: only the fixed local releases directory and exact Git pins.
            state_path.parent.mkdir(parents=True, exist_ok=True)
            if state_path.parent.resolve() != state_path.parent:
                raise ValueError('The package state directory is redirected')
            data = package.encode({'version': 1, 'releaseDirectory': str(release), 'pins': pins, 'files': expected})
            fd, temporary = tempfile.mkstemp(prefix='.agpk-package-state-', dir=state_path.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data.encode('utf-8'))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temporary, state_path)
            finally:
                Path(temporary).unlink(missing_ok=True)
    package.verify_projection(repo, project)


def _restore_target(repo, project, product, checkout):
    """Restore missing supervisor state only from an installed, saved product binding."""
    from package_runtime import verify_projection
    from save_lock import SaveLock
    import product_development as development

    repo, checkout = Path(supervisor._path(repo)), Path(supervisor._path(checkout))
    gate = supervisor.import_module('product-gate')
    with SaveLock(repo.parent / 'local' / 'save.lock', report=False):
        # Another chat may already have completed the same recovery while this
        # request waited. Do not repeat full ZIP and Dolt verification under
        # the shared journal lock for every waiter.
        if supervisor.enabled(repo, project):
            targets = supervisor.protected_targets()
            if supervisor.matching_checkout(checkout, targets):
                _product(repo, project, targets, product, checkout)
                return
        selected = gate.Checkout(checkout)
        gate.require_binding(selected, repo, project, product)
        baseline = selected.head()
        if not selected.clean():
            raise ValueError('Restore supervision only for a clean product checkout')
        journal_head, _, nodes, _ = gate.saved_graph(repo, project)
        item = nodes[development.product_id(nodes, product)]
        selected.verify_origin(item['payload']['repository'], repo)
        policy = gate.policy_at(repo, project, journal_head)
        checks = gate.required_checks(policy, product)
        try:
            verify_projection(repo, project)
        except ValueError:
            _repair_missing_projection(repo, project)
        if (selected.head() != baseline or not selected.clean()
                or gate.graph_cli.commit_sha(repo, 'HEAD') != journal_head):
            raise ValueError('The checkout or saved journal changed during supervisor recovery')
        supervisor.restore_verified_target(repo, project, product, checkout, baseline, 'test' in checks,
                                           verified_tests=policy[product].get('workflow', 1) >= 4)


def _readable(repo, project, targets, value):
    path = _absolute(value)
    if path.is_relative_to(repo):
        relative = path.relative_to(repo)
        if relative.parts[:1] == ('projects',) and relative.parts[1:2] != (project,):
            raise ValueError('Use the active project journal')
    elif path.is_relative_to(supervisor.draft_directory(repo, project)):
        relative = path.relative_to(supervisor.draft_directory(repo, project))
    elif path.is_relative_to(_agent_runs(repo, project)):
        relative = path.relative_to(_agent_runs(repo, project))
    else:
        target = supervisor.matching_checkout(path, targets)
        if not target or (target['repo'], target['project']) != (supervisor._path(repo), project):
            raise ValueError('Use a file in this journal or one of its enrolled products')
        relative = path.relative_to(Path(target['checkout']))
        if path.is_file():
            import experimental_partial_lfs
            experimental_partial_lfs.require_scope(repo,project,target['checkout'],[relative.as_posix()])
    if any(part.startswith('.') or part.casefold() in {'local', 'node_modules', 'credentials'}
           for part in relative.parts):
        raise ValueError('Hidden files and machine-local data are outside the AGPK read scope')
    return path


def _invoke(command, cwd, env, *, timeout=270):
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, cwd=cwd, env=env,
                          timeout=timeout, creationflags=flags)


def _identifier(value):
    if not isinstance(value, str) or ':' in value or not supervisor.ID.fullmatch(value):
        raise ValueError('Use a graph identifier')
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or value.startswith('-') or '\0' in value:
        raise ValueError('Provide text without command options')
    return value


def _git_path(checkout, name):
    if not isinstance(name, str) or '\\' in name or ':' in name or '\0' in name:
        raise ValueError('Use explicit checkout-relative source paths')
    parts = PurePosixPath(name).parts
    if (not parts or any(part in {'..', '.git', '/'} for part in parts)
            or not (checkout / name).resolve().is_relative_to(checkout.resolve())):
        raise ValueError('Use explicit checkout-relative source paths')
    return name


def _live(repo, project, session, target):
    if reason := supervisor.plan_admission(repo, project, target, supervisor._session(session), session_id=session):
        if reason.startswith('AGPK W2 task: '):
            raise ValueError(reason)
        import experimental_session_admission
        if not experimental_session_admission.enabled(repo, project):
            raise ValueError(reason)
        experimental_session_admission.require_admission(repo, project, target, session)


def _started(session, target):
    revision = supervisor._git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    with supervisor.database() as db:
        event = db.execute("""SELECT outcome, revision FROM events
            WHERE target=? AND actor='coordinator' AND step='start' AND session=?
            ORDER BY seq DESC LIMIT 1""", (target['id'], supervisor._session(session))).fetchone()
    if not event or event['outcome'] != 'passed' or event['revision'] != revision:
        raise ValueError('Start this product in this chat on its current baseline before recording a decision')


def _delivery_page(page, product, checkout, *, result=False):
    operation = 'result' if result else 'context'
    if page['page'] + 1 < page['pages']:
        page['nextRequest'] = [operation + '-page', product, str(checkout), page['delivery'],
                               page['page'] + 1, page['pageSha256']]
    else:
        page['nextRequest'] = [operation + '-confirm', product, str(checkout), page['delivery'], page['pageSha256']]
    return json.dumps(page, ensure_ascii=False)


def _product_output(op, result, target, session_key, product, checkout, *, plan=None):
    output = (result.stdout if result.returncode == 0 else result.stderr or result.stdout).decode('utf-8', 'replace')
    if op not in {'plan', 'experimental-plan'} and len(output) <= 3000:
        return _format_result(op, result)
    token = uuid4().hex
    scope = target['id'] + ':result:' + token
    revision = plan[2] if op in {'plan', 'experimental-plan'} else '0' * 40
    document = {'operation': op, 'exitCode': result.returncode, 'output': output}
    if op in {'plan', 'experimental-plan'}:
        document.update(planToken=plan[0], planAttempt=plan[1], revision=revision)
        if result.returncode == 0:
            try:
                parsed = json.loads(output)
                evidence = parsed['receiptSha256'] if op == 'experimental-plan' else parsed['plan']['receiptSha256']
                if op == 'experimental-plan':
                    document['planId'] = plan[3]
                if op == 'plan' and len(plan) == 4:
                    document.update(w2Task=True, planId=plan[3])
                if op == 'plan' and parsed.get('primaryPlan') is True:
                    document.update(primaryPlan=True, planId=parsed['planId'])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError('The successful plan did not return its receipt SHA-256') from error
            if not isinstance(evidence, str) or not re.fullmatch(r'[0-9a-f]{64}', evidence):
                raise ValueError('The successful plan returned an invalid receipt SHA-256')
            document['planEvidence'] = evidence
    try:
        context_delivery.begin(scope, session_key, token=token)
        first = context_delivery.store(scope, session_key, token, revision, document, require_context=False)
    except (ValueError, OSError, sqlite3.Error) as error:
        return (f'AGPK {op} already exited {result.returncode}, but output delivery failed: {error}. '
                'Inspect the operation state and receipts before attempting it again.')
    return (f'AGPK {op} exited {result.returncode}; output is paged. Read all pages using nextRequest.\n'
            + _delivery_page(first, product, checkout, result=True))


def _agent_runs(repo, project):
    return repo.parent / 'local' / 'agpk-agent-runs' / project


def _result_path(repo, project, session, digest):
    from product_test_run import _filesystem_path

    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise ValueError('Use the result identifier returned by AGPK start')
    supervisor.draft_directory(repo, project)  # Validate the project and its local root.
    # Keep the same native path for atomic creation, retries and all result pages.
    root = _filesystem_path(repo.parent / 'local' / 'agpk-start-results' / project)
    if root.resolve() != root:
        raise ValueError('The start result directory must not contain links')
    return root / (supervisor._session(session) + '-' + digest + '.json')


def _start_result(repo, project, session, result):
    if result.returncode:
        return _format_result('start', result)
    document = json.loads(result.stdout.decode('utf-8'))
    context = document.pop('context', None)
    diagnostics = document.pop('checkoutDiagnostics', [])
    text = json.dumps({'checkoutDiagnostics': diagnostics, 'context': context, **document},
                      ensure_ascii=False, indent=2)
    return _paged_text(repo, project, session, 'start', 0, text, {'checkoutDiagnostics': diagnostics})


def _paged_text(repo, project, session, operation, code, text, summary=None):
    header = f'AGPK {operation} exited {code}\n'
    if len(text.encode('utf-8')) <= PAGE_SIZE:
        return header + text
    data = text.encode('utf-8')
    if len(data) > 8_000_000:
        raise ValueError(f'{operation} result exceeds the supported page storage size')
    digest = sha256(data).hexdigest()
    path = _result_path(repo, project, session, digest)
    from storage_io import atomic_write
    if path.exists() and (path.is_symlink() or path.read_bytes() != data):
        raise ValueError('Stored result identifier collision')
    if not path.exists():
        atomic_write(path, text)
    return header + json.dumps({
        **(summary or {}), 'resultId': digest, 'characters': len(text),
        'nextRequest': ['result-page', digest, 0],
        'instruction': 'Read every page using AGPK ["result-page", "<resultId>", <offset>], starting at 0.'
    }, ensure_ascii=False)


def _architecture_read(repo, project, values, env):
    """Read an operator-registered architecture checkout without running shell text."""
    if len(values) not in (2, 3) or values[0] not in ('status', 'diff'):
        raise ValueError('Use architecture status or diff and a registered checkout identifier')
    operation, identifier, *paths = values
    identifier = _identifier(identifier)
    if operation == 'status' and paths:
        raise ValueError('Architecture status takes no path')
    registry = repo.parent / 'local' / 'architecture-checkouts' / (project + '.json')
    if not registry.is_file() or registry.resolve() != registry.absolute():
        raise ValueError('Architecture checkout registry is unavailable')
    raw_registry = registry.read_bytes()
    if len(raw_registry) > 65536:
        raise ValueError('Architecture checkout registry exceeds 64 KiB')
    data = json.loads(raw_registry.decode('utf-8-sig'))
    if not isinstance(data, dict) or data.keys() != {'version', 'checkouts'} or data['version'] != 1:
        raise ValueError('Invalid architecture checkout registry')
    entries = data['checkouts']
    if not isinstance(entries, dict) or identifier not in entries:
        raise ValueError('Architecture checkout is not registered')
    entry = entries[identifier]
    if not isinstance(entry, dict) or entry.keys() != {'path', 'common', 'origin'}:
        raise ValueError('Invalid architecture checkout binding')
    checkout = _absolute(entry['path'])
    if not checkout.is_dir() or Path(entry['path']).absolute() != Path(entry['path']).resolve():
        raise ValueError('Architecture checkout is unavailable')
    env = {key: value for key, value in env.items() if not key.startswith('GIT_')}
    env = dict(env, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1', GIT_PAGER='cat')
    git = ['git', '--no-optional-locks', '--literal-pathspecs', '-c', 'core.fsmonitor=false',
           '-c', 'core.attributesfile=' + os.devnull, '-C', str(checkout)]

    def run(*args):
        result = _invoke([*git, *args], checkout, env, timeout=30)
        if result.returncode:
            raise ValueError('Cannot inspect the registered architecture checkout')
        return result.stdout

    def check_identity():
        actual = run('rev-parse', '--show-toplevel', '--path-format=absolute', '--git-common-dir').decode('utf-8').splitlines()
        if (registry.resolve() != registry.absolute() or registry.read_bytes() != raw_registry
                or len(actual) != 2 or supervisor._path(actual[0]) != str(checkout)
                or supervisor._path(actual[1]) != supervisor._path(_absolute(entry['common']))
                or run('config', '--local', '--get', 'remote.origin.url').decode('utf-8').strip() != entry['origin']):
            raise ValueError('Architecture checkout identity changed')

    check_identity()
    filters = _invoke([*git, 'config', '--includes', '--get-regexp',
                       r'^filter\..*\.(clean|smudge|process)$'], checkout, env, timeout=30)
    if filters.returncode != 1:
        raise ValueError('Architecture checkout has external Git filters or unreadable configuration')
    if operation == 'status':
        output = run('status', '--short', '--branch', '--untracked-files=normal', '--ignore-submodules=all')
    else:
        options = ['diff', '--no-ext-diff', '--no-textconv', '--no-color', '--ignore-submodules=all', 'HEAD', '--']
        if paths:
            relative = _git_path(checkout, paths[0])
            path = checkout / relative
            if path.resolve() != path.absolute():
                raise ValueError('Architecture path must not contain links')
            options.append(relative)
        output = run(*options)
    check_identity()
    text = output.decode('utf-8', 'replace')
    return text[:OUTPUT_LIMIT] + ('\n[AGPK output truncated]' if len(text) > OUTPUT_LIMIT else '')


def _product_read(repo, project, targets, product, checkout, operation, details, env):
    """Inspect exactly the enrolled checkout without forwarding shell commands."""
    if (operation == 'product-status' and details) or (operation == 'product-diff' and len(details) > 1):
        raise ValueError('Use product-status or product-diff with at most one relative path')
    _product(repo, project, targets, product, checkout)
    safe_env = {key: value for key, value in env.items() if not key.startswith('GIT_')}
    safe_env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
                    GIT_NO_LAZY_FETCH='1', GIT_PAGER='cat')
    git = ['git', '--no-optional-locks', '--literal-pathspecs', '-c', 'core.fsmonitor=false',
           '-c', 'core.attributesfile=' + os.devnull, '-C', str(checkout)]
    filters = _invoke([*git, 'config', '--includes', '--get-regexp',
                       r'^filter\..*\.(clean|smudge|process)$'], checkout, safe_env, timeout=30)
    if filters.returncode != 1:
        raise ValueError('Product checkout has external Git filters or unreadable configuration')
    if operation == 'product-status':
        command = ['status', '--short', '--branch', '--untracked-files=normal', '--ignore-submodules=all']
    else:
        command = ['diff', '--no-ext-diff', '--no-textconv', '--no-color', '--ignore-submodules=all', 'HEAD', '--']
        if details:
            relative = _git_path(checkout, details[0])
            if (checkout / relative).resolve() != (checkout / relative).absolute():
                raise ValueError('Product path must not contain links')
            command.append(relative)
    result = _invoke([*git, *command], checkout, safe_env, timeout=30)
    _product(repo, project, targets, product, checkout)
    return _format_result(operation, result)


def _registered_checkout_read(repo, project, values, env, *, listing=False, chunk=False):
    """Read an operator-registered checkout without enrolling it for source edits."""
    if len(values) not in ({2, 3} if listing else {3, 4} if chunk else {4}):
        raise ValueError('Use a registered checkout ID, relative path and bounded line range')
    identifier, relative, *limits = values
    identifier = _identifier(identifier)
    registry = repo.parent / 'local' / 'read-checkouts' / (project + '.json')
    def read_registry():
        if not registry.is_file() or registry.resolve() != registry.absolute():
            raise ValueError('Read-only checkout registry is unavailable')
        with registry.open('rb') as stream:
            content = stream.read(65537)
        if len(content) > 65536:
            raise ValueError('Read-only checkout registry is unavailable')
        return content
    raw = read_registry()
    data = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(data, dict) or data.keys() != {'version', 'checkouts'} or data['version'] != 1:
        raise ValueError('Invalid read-only checkout registry')
    entries = data['checkouts']
    entry = entries.get(identifier) if isinstance(entries, dict) else None
    if not isinstance(entry, dict) or entry.keys() != {'path', 'common', 'origin'}:
        raise ValueError('Read-only checkout is not registered')
    if (os.name == 'nt' and any(isinstance(entry.get(key), str) and Path(entry[key]).drive.startswith('\\\\')
                                for key in ('path', 'common'))):
        raise ValueError('Read-only checkout must use local paths')
    checkout = _absolute(entry['path'])
    if not checkout.is_dir() or Path(entry['path']).absolute() != Path(entry['path']).resolve():
        raise ValueError('Read-only checkout is unavailable')
    relative = '.' if listing and relative == '.' else _git_path(checkout, relative)
    path = checkout if relative == '.' else checkout / relative
    if path.resolve() != path.absolute() or any(part.startswith('.') or part.casefold() in {'local', 'credentials', 'node_modules'}
                                                for part in PurePosixPath(relative).parts):
        raise ValueError('Use a direct non-hidden file or directory in the registered checkout')
    safe_env = {key: value for key, value in env.items() if not key.startswith('GIT_')}
    safe_env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
                    GIT_NO_LAZY_FETCH='1')
    git = ['git', '--no-replace-objects', '--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', str(checkout)]

    def identity():
        actual = _invoke([*git, 'rev-parse', '--show-toplevel', '--path-format=absolute', '--git-common-dir'],
                         checkout, safe_env, timeout=30)
        origin = _invoke([*git, 'config', '--local', '--get', 'remote.origin.url'], checkout, safe_env, timeout=30)
        lines = actual.stdout.decode('utf8', 'strict').splitlines()
        if (actual.returncode or origin.returncode or len(lines) != 2
                or supervisor._path(lines[0]) != str(checkout)
                or supervisor._path(lines[1]) != supervisor._path(_absolute(entry['common']))
                or origin.stdout.decode('utf8', 'strict').strip() != entry['origin']
                or read_registry() != raw):
            raise ValueError('Read-only checkout identity changed')

    identity()
    if listing:
        if not path.is_dir():
            raise ValueError('List requires a direct directory')
        cursor = limits[0] if limits else ''
        if not isinstance(cursor, str) or len(cursor) > 1024 or '\0' in cursor:
            raise ValueError('Use the directory cursor from the previous page')
        entries = heapq.nsmallest(301, (item.name for item in path.iterdir()
                                       if not item.name.startswith('.')
                                       and item.name.casefold() not in {'local', 'credentials', 'node_modules'}
                                       and item.name > cursor))
        page = entries[:300]
        while True:
            more = len(page) < len(entries)
            result = json.dumps({'entries': page, 'nextCursor': page[-1] if more and page else None}, ensure_ascii=False)
            if len(result) <= OUTPUT_LIMIT or not page:
                break
            page.pop()
    else:
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError('Read requires a regular text file of at most 2 MB')
        with path.open('rb') as stream:
            before = os.fstat(stream.fileno())
            content = stream.read(2_000_001)
            after = os.fstat(stream.fileno())
        if len(content) > 2_000_000:
            raise ValueError('Read requires a regular text file of at most 2 MB')
        if content.startswith(b'version https://git-lfs.github.com/spec/v1'):
            raise ValueError('The registered checkout file is an unmaterialized Git LFS pointer')
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError('The file changed while reading; retry the exact path')
        digest = sha256(content).hexdigest()
        text = content.decode('utf-8-sig')
        if chunk:
            offset = limits[0]
            expected = limits[1] if len(limits) == 2 else None
            if (type(offset) is not int or offset < 0 or offset > len(text)
                    or (offset and expected is None)
                    or (expected is not None and (not isinstance(expected, str) or expected != digest))):
                raise ValueError('Use a valid text offset and the digest from the first chunk')
            end = min(offset + 8000, len(text))
            result = json.dumps({'sha256': digest, 'offset': offset, 'text': text[offset:end],
                                 'nextOffset': end if end < len(text) else None}, ensure_ascii=False)
        else:
            first, count = limits
            if type(first) is not int or type(count) is not int or not 1 <= first <= 2_000_001 or not 1 <= count <= 300:
                raise ValueError('Give a positive first line and between 1 and 300 lines')
            lines = text.splitlines()
            selected = [(number, line) for number, line in enumerate(lines, 1) if first <= number < first + count]
            while True:
                next_line = first + len(selected)
                result = json.dumps({'sha256': digest,
                                     'lines': [f'{number}: {line[:1000]}' for number, line in selected],
                                     'truncatedLines': [number for number, line in selected if len(line) > 1000],
                                     'nextLine': next_line if next_line <= len(lines) else None}, ensure_ascii=False)
                if len(result) <= OUTPUT_LIMIT or not selected:
                    break
                selected.pop()
    if path.resolve() != path.absolute():
        raise ValueError('The read-only path changed while reading')
    identity()
    return result


def _agent_command(repo, project, checkout, op, details):
    drafts = supervisor.draft_directory(repo, project)
    runs = _agent_runs(repo, project)
    profile = repo.parent / 'local' / 'agpk-agent-profile'
    if op == 'agent-compose' and len(details) == 1:
        manifest = drafts / (_identifier(details[0]) + '.json')
        return ['compose', '--manifest', str(manifest), '--runs', str(runs)]
    if op == 'agent-run' and len(details) == 1:
        task = drafts / (_identifier(details[0]) + '.json')
        params = ['run', '--task', str(task), '--checkout', str(checkout),
                  '--runs', str(runs), '--host', str(profile / 'host.json')]
        if (profile / 'recipe.json').is_file():
            params += ['--recipe', str(profile / 'recipe.json')]
        return params
    common = ['--journal-checkout', str(repo), '--project', project]
    if op == 'agent-capture' and len(details) == 2:
        task, run = map(_identifier, details)
        receipt = runs / task / run / 'receipt.json'
        return ['capture', *common, '--receipt', str(receipt)]
    if (op == 'review-request' and len(details) == 5) or (op == 'review-complete' and len(details) == 4):
        change, task, run = map(_identifier, details[:3])
        record = repo / 'projects' / project / 'knowledge' / 'product-changes' / (change + '.json')
        receipt = runs / task / run / 'receipt.json'
        request = drafts / (change + '-request.json')
        params = [*common, '--checkout', str(checkout), '--record', str(record), '--receipt', str(receipt)]
        if op == 'review-request':
            reviewer, model = details[3:]
            return ['request-review', *params, '--reviewer', _identifier(reviewer), '--model', _text(model),
                    '--output', str(request)]
        response = drafts / (change + '-response.json')
        return ['complete-review', *params, '--request', str(request), '--response', str(response),
                '--evidence', 'knowledge/product-evidence/' + _identifier(details[3]) + '.json']
    raise ValueError('Invalid arguments for the AGPK ' + op + ' request')


AGENT_OPS = {'agent-run', 'agent-capture', 'agent-compose', 'review-request', 'review-complete'}
PRODUCT_OPS = {
    'accept-w2-procedure-fixture', 'accept-w2-standard-fixture', 'acceptance', 'authority-enroll',
    'commit', 'context-confirm', 'context-page', 'decision',
    'decision-commit', 'decision-find', 'decision-recover', 'experimental-decision',
    'experimental-graph', 'experimental-isolate', 'experimental-plan', 'experimental-rebind',
    'finish', 'graph', 'isolate', 'lfs-status',
    'native-toolchain', 'plan', 'prepare-graph', 'product-diff',
    'product-status', 'reassess', 'reassess-w2', 'reassess-w2-fixture',
    'record-qualification', 'result-confirm', 'result-page', 'review-procedure',
    'review-w2-procedure-fixture', 'stage', 'start', 'task-w2',
    'task-w2-fixture', 'test', 'test-w2-procedure-fixture', 'test-w2-standard-fixture',
}
BOOTSTRAP_OPS = {'recover-checkout', 'products', 'enrolled-products', 'files-page', 'read-chunk',
                 'files', 'read', 'checkout-read', 'checkout-files', 'checkout-chunk', 'agents-doctor',
                 'architecture', 'checkpoint-status', 'save'}
CLIENT_OPS = {'agent-submit', 'agent-job', 'agent-retry', 'source-product-status', 'source-product-read',
              'experimental-source-status', 'experimental-source-read', 'source-journal-read', 'source-journal-files'}


def core_operation(op):
    import product_candidate
    return (op.startswith(('graph-', 'session-')) or op in CLIENT_OPS or op in BOOTSTRAP_OPS
            or op in AGENT_OPS or op in PRODUCT_OPS or op in product_candidate.OPS)


def execute(repo, project, session, args):
    """Run only named AGPK transitions and bounded reads, without forwarding shell text."""
    if not supervisor._session(session):
        raise ValueError('AGPK bootstrap requires the enrolled journal and a client session')
    repo = Path(supervisor._path(repo))
    op, *values = args
    if not core_operation(op):
        import project_adapter
        return project_adapter.dispatch(repo, project, session, args)
    # Graph reads can produce paged results before a product checkout is enrolled.
    if op == 'result-page' and len(values) == 2:
        digest, offset = values
        path = _result_path(repo, project, session, digest)
        if type(offset) is not int or offset < 0 or offset % PAGE_SIZE:
            raise ValueError('Use a nonnegative result page offset')
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 8_000_000:
            raise ValueError('Start result is unavailable')
        data = path.read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError('Start result changed after it was produced')
        text = data.decode('utf-8')
        if offset >= len(text):
            raise ValueError('Result page offset exceeds the result')
        end = min(offset + PAGE_SIZE, len(text))
        page = {'resultId': digest, 'offset': offset, 'text': text[offset:end],
                'nextOffset': end if end < len(text) else None}
        if end < len(text):
            page['nextRequest'] = ['result-page', digest, end]
        return json.dumps(page, ensure_ascii=False)
    enrolled = supervisor.enabled(repo, project)
    targets = supervisor.protected_targets() if enrolled else []
    if op == 'recover-checkout' and len(values) == 2:
        import managed_checkout
        result = managed_checkout.recover(repo, project, _identifier(values[0]), _absolute(values[1]))
        return json.dumps(result, ensure_ascii=False)
    if op in {'start', 'isolate'} and len(values) == 3:
        product, checkout = _identifier(values[0]), _absolute(values[1])
        _text(values[2])
        if not enrolled or not supervisor.matching_checkout(checkout, targets):
            _restore_target(repo, project, product, checkout)
            enrolled = supervisor.enabled(repo, project)
            targets = supervisor.protected_targets()
    if not enrolled:
        raise ValueError('AGPK bootstrap requires the enrolled journal and a client session')
    if op == 'products' and not values:
        return json.dumps([{'product': target['product'], 'checkout': target['checkout']}
                           for target in targets
                           if (target['repo'], target['project']) == (str(repo), project)], indent=2)
    if op == 'enrolled-products' and len(values) <= 1:
        wanted = _identifier(values[0]) if values else None
        with supervisor.database() as db:
            rows = db.execute('SELECT product, checkout, initial FROM targets WHERE repo=? AND project=? '
                              'ORDER BY product, checkout', (str(repo), project)).fetchall()
        entries = []
        for row in rows:
            product, checkout = row['product'], row['checkout']
            if wanted is not None and product != wanted:
                continue
            entry = {'product': product, 'checkout': checkout, 'registeredBase': row['initial']}
            path = Path(checkout)
            entry['directoryPresent'] = path.is_dir()
            if not path.exists() and not path.is_symlink():
                entry['recoveryRequest'] = ['recover-checkout', product, checkout]
            entries.append(entry)
        return json.dumps(entries, ensure_ascii=False)
    if op == 'files-page' and len(values) == 4:
        name, offset, count, expected = values
        path = _readable(repo, project, targets, name)
        if type(offset) is not int or offset < 0 or type(count) is not int or not 1 <= count <= 10:
            raise ValueError('Use a non-negative directory offset and 1..10 entries')
        if not isinstance(expected, str) or (expected and not re.fullmatch(r'[0-9a-f]{64}', expected)):
            raise ValueError('Use an empty hash for the first page or the exact directory snapshot SHA-256')
        if offset and not expected:
            raise ValueError('A later page requires the directory snapshot SHA-256')
        def snapshot():
            if not path.is_dir() or path.resolve() != path:
                raise ValueError('The directory is unavailable or redirected')
            entries = []
            with os.scandir(path) as listing:
                for item in listing:
                    if not item.name.startswith('.'):
                        entries.append(item.name)
                        if len(entries) > 100_000:
                            raise ValueError('The directory exceeds the 100000-entry listing limit')
            entries.sort()
            if path.resolve() != path:
                raise ValueError('The directory changed during listing')
            return entries
        names = snapshot()
        if names != snapshot():
            raise ValueError('The directory changed during listing; restart from offset zero')
        raw = json.dumps(names, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > 16_000_000:
            raise ValueError('The directory listing exceeds the 16 MB limit')
        checksum = hashlib.sha256(raw).hexdigest()
        if expected and expected != checksum:
            raise ValueError('The directory changed between pages; restart from offset zero')
        if offset > len(names):
            raise ValueError('The directory offset exceeds the entry count')
        entries = names[offset:offset + count]
        end = offset + len(entries)
        result = {'offset': offset, 'nextOffset': end, 'totalEntries': len(names), 'sha256': checksum,
                  'entries': entries, 'complete': end == len(names)}
        if end < len(names):
            result['nextRequest'] = ['files-page', name, end, count, checksum]
        return json.dumps(result, ensure_ascii=False)
    if op == 'read-chunk' and len(values) == 4:
        name, offset, count, expected = values
        path = _readable(repo, project, targets, name)
        if type(offset) is not int or offset < 0 or type(count) is not int or not 1 <= count <= 600:
            raise ValueError('Use a non-negative character offset and 1..600 characters')
        if not isinstance(expected, str) or (expected and not re.fullmatch(r'[0-9a-f]{64}', expected)):
            raise ValueError('Use an empty hash for the first page or the exact file SHA-256')
        if offset and not expected:
            raise ValueError('A later page requires the file SHA-256 from the previous page')
        if not path.is_file() or path.resolve() != path or path.stat().st_size > 16_000_000:
            raise ValueError('Read-chunk requires a regular UTF-8 file of at most 16 MB')
        raw = path.read_bytes()
        if len(raw) > 16_000_000 or path.read_bytes() != raw or path.resolve() != path:
            raise ValueError('The file changed during reading; restart from offset zero')
        if raw.startswith(b'version https://git-lfs.github.com/spec/v1'):
            raise ValueError('This file is an unmaterialized Git LFS pointer')
        checksum = hashlib.sha256(raw).hexdigest()
        if expected and checksum != expected:
            raise ValueError('The file changed between pages; restart from offset zero')
        text = raw.decode('utf-8')
        if offset > len(text):
            raise ValueError('The character offset exceeds the file length')
        part = text[offset:offset + count]
        end = offset + len(part)
        result = {'offset': offset, 'nextOffset': end, 'totalChars': len(text), 'sha256': checksum,
                  'chunkSha256': hashlib.sha256(part.encode('utf-8')).hexdigest(), 'text': part,
                  'complete': end == len(text)}
        if end < len(text):
            result['nextRequest'] = ['read-chunk', name, end, count, checksum]
        return json.dumps(result, ensure_ascii=False)
    if op in {'files', 'read'} and len(values) in ({1} if op == 'files' else {3}):
        path = _readable(repo, project, targets, values[0])
        if op == 'files':
            entries = sorted(entry.name for entry in path.iterdir() if not entry.name.startswith('.'))
            result = '\n'.join(entries[:300])
            truncated = len(entries) > 300 or len(result) > 3000
            return result[:3000] + ('\n[Directory listing truncated; this response is incomplete]' if truncated else '')
        first, count = values[1:]
        if type(first) is not int or type(count) is not int or not 1 <= first <= 40000 or not 1 <= count <= 300:
            raise ValueError('Give a positive first line and between 1 and 300 lines to read')
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError('Read requires a regular text file of at most 2 MB')
        with path.open(encoding='utf-8-sig') as stream:
            if stream.readline().startswith('version https://git-lfs.github.com/spec/v1'):
                raise ValueError('This file is an unmaterialized Git LFS pointer')
            stream.seek(0)
            selected = [(number, line.rstrip('\r\n')) for number, line in enumerate(stream, 1)
                        if first <= number < first + count]
        text = '\n'.join(f'{number}: {line[:1000]}' for number, line in selected)
        incomplete = any(len(line) > 1000 for _, line in selected) or len(text) > 3000
        return text[:3000] + ('\n[Read output truncated; this response is incomplete]' if incomplete else '')
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(AGPK_CHAT_ID=session, PYTHONUTF8='1', GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0')
    # The hook may route this request to a distinct, verified session journal.
    tools = Path(repo) / 'infrastructure/deploy/tools'
    checkpoint_flag = repo.parent / 'local/agpk-experiments/session-checkpoint.json'
    if (op in {'start', 'plan', 'test', 'save', 'finish', 'checkpoint-status'}
            and checkpoint_flag.is_file() and not checkpoint_flag.is_symlink()):
        try:
            import experimental_session_checkpoint as checkpoint
            checkpoint.schedule_pending(repo, project, session, tools/'experimental_session_checkpoint.py', env)
            import experimental_checkpoint_intent as pre_intent
            pre_intent.schedule_pending(repo, project, session, tools/'experimental_checkpoint_intent.py', env)
        except (ValueError, OSError, TypeError, ImportError, subprocess.SubprocessError):
            # Recovery is background-only and cannot prevent a chat from starting.
            pass
    if op in {'checkout-read', 'checkout-files', 'checkout-chunk'}:
        return _registered_checkout_read(repo, project, values, env, listing=op == 'checkout-files',
                                         chunk=op == 'checkout-chunk')
    if op == 'agents-doctor' and not values:
        profile = repo.parent / 'local' / 'agpk-agent-profile'
        command = [sys.executable, str(tools / 'local-agents.py'), 'doctor', '--host', str(profile / 'host.json')]
        if (profile / 'recipe.json').is_file():
            command += ['--recipe', str(profile / 'recipe.json')]
        result = _invoke(command, repo, env, timeout=640)
        output = result.stdout if result.returncode == 0 else result.stderr or result.stdout
        return _paged_text(repo, project, session, op, result.returncode, output.decode('utf-8', 'replace'))
    if op == 'architecture':
        return _architecture_read(repo, project, values, env)
    if op == 'checkpoint-status' and not values:
        import experimental_session_checkpoint as checkpoint
        if not checkpoint.enabled(repo, project):
            raise ValueError('Synthetic checkpoint experiment is disabled')
        import experimental_checkpoint_intent as pre_intent
        return json.dumps({'checkpoints': checkpoint.statuses(repo, project, session),
                           'preSave': pre_intent.statuses(repo, project, session)}, ensure_ascii=False)
    if op == 'save' and len(values) == 2:
        scope = _absolute(values[0])
        if not scope.is_relative_to(supervisor.draft_directory(repo, project)) or not scope.is_file() or scope.suffix != '.json':
            raise ValueError('Use a reviewed scope manifest in the local AGPK request directory for this project')
        reviewed_scope = None
        reviewed_scope_raw = None
        pending_intent = None
        if checkpoint_flag.is_file() and not checkpoint_flag.is_symlink():
            try:
                from scoped_save import read_scope
                reviewed_scope_raw = scope.read_bytes()
                reviewed_scope = read_scope(scope, repo)
                if scope.is_symlink() or scope.read_bytes() != reviewed_scope_raw:
                    reviewed_scope = None
            except (ValueError, OSError):
                pass  # The ordinary save reports its own validation result.
            if reviewed_scope is not None:
                try:
                    import experimental_checkpoint_intent as pre_intent
                    pending_intent = pre_intent.begin(repo, project, session, scope)
                except (ValueError, OSError, TypeError, ImportError, subprocess.SubprocessError):
                    pass  # Do not block the save if the experimental intent cannot be recorded.
        command = [sys.executable, str(tools / 'save.py'), '--local-only', '--scope=' + str(scope), _text(values[1])]
        result = _invoke(command, repo, env)
        if result.returncode == 0 and checkpoint_flag.is_file() and not checkpoint_flag.is_symlink():
            # The explicitly enabled synthetic checkpoint experiment is
            # asynchronous. A failure does not undo the completed save.
            def checkpoint_output(status):
                try:
                    body = json.loads(result.stdout.decode('utf8'))
                    if not isinstance(body, dict):
                        return _format_result(op, result)
                    body['checkpoint'] = {'status': status,
                        'preSaveIntent': 'recorded' if pending_intent else 'unavailable'}
                    marked = subprocess.CompletedProcess(result.args, 0,
                                stdout=json.dumps(body, ensure_ascii=False).encode('utf8'), stderr=b'')
                    return _format_result(op, marked)
                except (TypeError, ValueError, UnicodeError):
                    return _format_result(op, result)
            try:
                import experimental_session_checkpoint as checkpoint
                if checkpoint.enabled(repo, project):
                    if (reviewed_scope is None or scope.is_symlink()
                            or scope.read_bytes() != reviewed_scope_raw):
                        raise ValueError('The exact checkpoint scope was unavailable')
                    saved = json.loads(result.stdout.decode('utf8'))
                    if pending_intent and saved.get('paths') == []:
                        try:
                            pre_intent.mark_noop(Path(pending_intent['directory']), saved)
                            return checkpoint_output('noop-confirmed')
                        except (ValueError, OSError, TypeError, subprocess.SubprocessError):
                            pass  # Unproven no-op remains pending.
                    job = checkpoint.enqueue(repo, project, session, saved['journalCommit'],
                                             scope_paths=reviewed_scope['paths'])
                    if pending_intent and saved.get('paths') != []:
                        try:
                            pre_intent.reconcile(Path(pending_intent['directory']))
                        except (ValueError, OSError, TypeError, subprocess.SubprocessError):
                            pass  # The unresolved intent remains available for recovery.
                    import experimental_checkpoint_scheduler as scheduler
                    scheduler.spawn(Path(job['directory']), tools/'experimental_session_checkpoint.py', repo, env)
                    return checkpoint_output('pending')
            except (KeyError, ValueError, OSError, TypeError, UnicodeError, subprocess.SubprocessError, ImportError):
                # The save succeeded. Do not claim its checkpoint exists.
                return checkpoint_output('unavailable')
        if result.returncode != 0 and pending_intent:
            try:
                import experimental_session_checkpoint as checkpoint
                folder = Path(pending_intent['directory']); item = pre_intent._load(folder)
                if checkpoint._git(repo, 'rev-parse', 'HEAD') == item['gitBase']:
                    checkpoint._publish(folder/'save-failed.json', checkpoint._bytes({'status': 'save-failed'}))
            except (ValueError, OSError, TypeError, subprocess.SubprocessError):
                pass
        return _format_result(op, result)
    import product_candidate
    if op not in (PRODUCT_OPS | AGENT_OPS | product_candidate.OPS) or len(values) < 2:
        raise ValueError('Use an AGPK request from the supervised development guide')
    product, path, *details = values
    product = _identifier(product)
    checkout = _absolute(path)
    target = _product(repo, project, targets, product, checkout)
    session_key = supervisor._session(session)
    if op in product_candidate.OPS:
        return json.dumps(product_candidate.execute(repo, project, session, target, product, checkout, op, details), ensure_ascii=True)
    if op=='lfs-status' and not details:
        import experimental_partial_lfs
        return json.dumps(experimental_partial_lfs.status(repo,project,checkout),ensure_ascii=False)
    if op == 'native-toolchain' and not details:
        from w2_native_toolchain import resolve
        identity, _ = resolve()
        return json.dumps(identity, sort_keys=True)
    if op in {'task-w2', 'reassess-w2', 'task-w2-fixture', 'reassess-w2-fixture'}:
        import experimental_w2_standard as w2
        if op.endswith('-fixture'):
            w2.require_fixture(repo, checkout)
        else:
            w2.require_registered(repo, project, product, checkout, session)
    if op in {'task-w2-fixture', 'task-w2'} and len(details) == 3:
        import experimental_w2_task
        plan_id, task, quote = _identifier(details[0]), _text(details[1]), _text(details[2])
        return json.dumps(experimental_w2_task.preplan(repo, project, target, session, product, checkout,
                                                       plan_id, task, quote), ensure_ascii=False)
    if op in {'reassess-w2-fixture', 'reassess-w2'} and len(details) == 2:
        import experimental_w2_task
        plan_id, rationale = _identifier(details[0]), _text(details[1])
        return json.dumps(experimental_w2_task.reassess(repo, project, target, session, product, checkout,
            plan_id, None, rationale), ensure_ascii=False)
    if op in {'context-page', 'result-page'} and len(details) == 3:
        token, number, previous = details
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Use the exact delivery token')
        result_scope = op == 'result-page'
        scope = target['id'] + (':result:' + token if result_scope else '')
        result = context_delivery.page(scope, session_key, token, number, previous)
        return _delivery_page(result, product, checkout, result=result_scope)
    if op in {'context-confirm', 'result-confirm'} and len(details) == 2:
        if not isinstance(details[0], str) or not re.fullmatch(r'[0-9a-f]{32}', details[0]):
            raise ValueError('Use the exact delivery token')
        scope = target['id'] + (':result:' + details[0] if op == 'result-confirm' else '')
        if op == 'result-confirm':
            confirmed, document = context_delivery.confirm(scope, session_key, *details,
                                                            persistent=False, include_document=True)
            if not isinstance(document, dict):
                raise ValueError('Confirmed result metadata is unavailable')
            if document.get('operation') in {'plan', 'experimental-plan'} and document.get('exitCode') == 0:
                try:
                    if document.get('w2Task') is True or document.get('w2Fixture') is True:
                        import experimental_w2_task
                        experimental_w2_task.require(repo, project, target, session, product, checkout,
                            _identifier(document['planId']), receipt=document['planEvidence'])
                    if document['operation'] == 'experimental-plan' or document.get('primaryPlan') is True:
                        plan_id = _identifier(document['planId'])
                        directory = repo / 'projects' / project / 'knowledge' / 'product-plans'
                        gate = _gate_for(repo, project)
                        if document['operation'] == 'experimental-plan':
                            gate.prepare_experimental_plan(repo, project, checkout, directory / (plan_id + '.json'),
                                                           directory / (plan_id + '.experimental-receipt.json'), session)
                        else:
                            gate.prepare_plan(repo, project, checkout, directory / (plan_id + '.json'),
                                              directory / (plan_id + '.receipt.json'))
                    context_delivery.mark_plan(target['id'], session_key, document['planToken'], document['revision'],
                                               document['planAttempt'], document['planEvidence'])
                except KeyError as error:
                    raise ValueError('Confirmed plan result metadata is incomplete') from error
                confirmed['plan'] = 'admitted' if document['operation'] == 'plan' else 'experimental-session-only'
        else:
            confirmed = context_delivery.confirm(scope, session_key, *details)
        return json.dumps(confirmed, ensure_ascii=True)
    if op in {'experimental-isolate', 'isolate'}:
        if len(details)!=1:
            raise ValueError('Supply one direct user quotation for this session task')
        import experimental_session_router
        result = experimental_session_router.create(repo, project, session, product, checkout, details[0],
                                                    primary=(op == 'isolate'))
        return json.dumps(result, ensure_ascii=False)
    if op == 'reassess' and len(details) == 1:
        import primary_model_plan
        return json.dumps(primary_model_plan.reassess(repo, project, session, product, checkout,
                                                       _identifier(details[0])), ensure_ascii=False)
    if op in {'decision', 'prepare-graph', 'experimental-decision', 'experimental-graph',
              'experimental-plan', 'experimental-rebind'}:
        import experimental_primary_operations
        if op=='decision' and experimental_primary_operations.intake_only(repo,project):
            return json.dumps(experimental_primary_operations.save_assignment(
                repo,project,session,product,checkout,details),ensure_ascii=False)
        if op != 'experimental-rebind':
            revision = supervisor._git(str(checkout), 'rev-parse', 'HEAD').decode('ascii').strip()
            plan_token = context_delivery.require_confirmed(target['id'], session_key, revision)
        if op == 'experimental-plan':
            plan_attempt = context_delivery.begin_plan(target['id'], session_key, plan_token, revision)
        result = experimental_primary_operations.execute(repo, project, session, product, checkout, op, details)
        if op == 'experimental-plan':
            output = json.dumps(result, ensure_ascii=False).encode('utf8')
            completed = subprocess.CompletedProcess([], 0, stdout=output, stderr=b'')
            return _product_output(op, completed, target, session_key, product, checkout,
                                   plan=(plan_token, plan_attempt, revision, details[0]))
        return json.dumps(result, ensure_ascii=False)
    if op in {'product-status', 'product-diff'}:
        if op=='product-diff':
            import experimental_partial_lfs
            experimental_partial_lfs.require_scope(repo,project,checkout,
                [_git_path(checkout,details[0])] if details else [],unknown_dependencies=not details)
        return _product_read(repo, project, targets, product, checkout, op, details, env)
    if op == 'authority-enroll':
        if len(details) != 1:
            raise ValueError('Provide the reviewed user message reference for this product')
        _started(session, target)
        from product_authority import enroll_primary
        from save_lock import SaveLock
        with SaveLock(repo.parent / 'local' / 'save.lock', report=False):
            result = enroll_primary(repo, project, product, details[0])
        return json.dumps(result, ensure_ascii=False)
    if op in {'decision-find', 'decision-commit', 'decision-recover'}:
        if op == 'decision-find' and len(details) == 1:
            command = [sys.executable, str(repo / 'infrastructure/admin/tools/decision-find.py'),
                       '--product', product, '--query', _text(details[0])]
        elif op in {'decision-commit', 'decision-recover'} and len(details) == 1:
            _started(session, target)
            request = supervisor.draft_directory(repo, project) / (_identifier(details[0]) + '.json')
            command = [sys.executable, str(repo / 'infrastructure/admin/tools/decision-operation.py'),
                       '--request', str(request), '--project', project, '--product', product]
            if op == 'decision-recover':
                command.append('--recover')
        else:
            raise ValueError('Use the supervised decision operation with its documented arguments')
        return _format_result(op, _invoke(command, repo, env))
    if op == 'record-qualification':
        if len(details) != 1:
            raise ValueError('Supply the product qualification record identifier')
        from product_validation import record_prefix

        record = repo / (record_prefix(project) + _identifier(details[0]) + '.json')
        command = [sys.executable, str(tools / 'product-validation.py'), 'record', str(record),
                   '--product-checkout', str(checkout), '--expected-qualification-product', product]
        return _product_output(op, _invoke(command, repo, env), target, session_key, product, checkout)
    if op in AGENT_OPS:
        if op == 'agent-run':
            _live(repo, project, session, target)
            import experimental_partial_lfs
            marker=experimental_partial_lfs._marker(repo)
            if experimental_partial_lfs.enabled(repo,project) or marker.exists() or marker.is_symlink():
                import agent_workflow
                if len(details)!=1:raise ValueError('Give the exact local agent task identifier')
                task_path=supervisor.draft_directory(repo,project)/(_identifier(details[0])+'.json')
                if task_path.is_symlink() or not task_path.is_file() or task_path.resolve()!=task_path:
                    raise ValueError('The local agent task is unavailable or indirect')
                task,_,_=agent_workflow._read_task(task_path)
                experimental_partial_lfs.require_scope(repo,project,checkout,
                    list(dict.fromkeys(task['inputs']+task['allowedChanges'])))
        command = _agent_command(repo, project, checkout, op, details)
        result = _invoke([sys.executable, str(tools / 'local-agents.py'), *command], repo, env, timeout=640)
        return _product_output(op, result, target, session_key, product, checkout)
    timeout = 270
    w2_plan = False
    if op == 'start':
        if len(details) != 1:
            raise ValueError('Describe the task as text')
        delivery_token = context_delivery.begin(target['id'], session_key)
        env['AGPK_START_DELIVERY'] = delivery_token
        revision = supervisor._git(str(checkout), 'rev-parse', 'HEAD').decode('ascii').strip()
        with supervisor.database() as db:
            supervisor._record(db, target['id'], 'coordinator', 'plan', 'running', revision, None, None,
                               session_id=session)
        command = ['start', product, _text(details[0]), '--max-chars', '48000']
    elif op == 'plan' and len(details) == 1:
        detail = _identifier(details[0])
        import experimental_w2_standard as w2
        if w2.applies_to(repo, checkout) or w2.session_workspace(repo):
            gate = _gate_for(repo, project)
            policy = gate.policy_at(repo, project, gate.graph_cli.commit_sha(repo, 'HEAD'))
            gate.required_checks(policy, product)
            w2_plan = policy[product].get('workflow', 1) == 2
            if w2_plan:
                import experimental_w2_task
                experimental_w2_task.require(repo, project, target, session, product, checkout, detail)
        directory = repo / 'projects' / project / 'knowledge' / 'product-plans'
        command = ['plan', str(directory / (detail + '.json'))]
        # Revoke any earlier admission of this chat even if the new check fails before invoking a solver.
        revision = supervisor._git(str(checkout), 'rev-parse', 'HEAD').decode('ascii').strip()
        plan_token = context_delivery.require_confirmed(target['id'], session_key, revision)
        plan_attempt = context_delivery.begin_plan(target['id'], session_key, plan_token, revision)
        env.update(AGPK_DELIVERY_TOKEN=plan_token, AGPK_PLAN_ATTEMPT=plan_attempt)
        if w2_plan:
            import experimental_w2_task
            experimental_w2_task.begin_proof(repo, project, target, session, product, checkout, detail,
                                             delivery=(plan_token, revision, plan_attempt))
        import primary_model_plan
        if _primary_plan_applies(repo, project, product, checkout, session, detail):
            response = primary_model_plan.prove(repo, project, session, product, checkout, detail,
                                                token=plan_token, attempt=plan_attempt, target=target)
            completed = subprocess.CompletedProcess([], 0, stdout=json.dumps(response, ensure_ascii=False).encode('utf8'), stderr=b'')
            return _product_output('plan', completed, target, session_key, product, checkout,
                                   plan=(plan_token, plan_attempt, revision))
        with supervisor.database() as db:
            supervisor._record(db, target['id'], 'coordinator', 'plan', 'running', revision, None, None,
                               session_id=session)
    elif op in {'stage', 'commit'}:
        import experimental_partial_lfs
        if op == 'stage' and details:
            paths=[_git_path(checkout,name) for name in details]
            experimental_partial_lfs.require_scope(repo,project,checkout,paths)
            git = ['add', '--', *paths]
        elif op == 'commit' and len(details) == 1:
            experimental_partial_lfs.require_scope(repo,project,checkout,[],unknown_dependencies=True)
            git = ['commit', '-m', _text(details[0])]
            _live(repo, project, session, target)
            gate = _gate_for(repo, project)
            product_checkout = gate.Checkout(checkout)
            expected = gate.check_staged(product_checkout, session=session)
        else:
            raise ValueError('Supply explicit paths to stage or one commit message')
        result = _invoke(['git', '--literal-pathspecs', '-c', 'core.fsmonitor=false', '-C', str(checkout),
                          *git], checkout, env)
        if op == 'commit' and result.returncode == 0:
            head = product_checkout.head()
            if tuple(gate.commit_parent_and_tree(product_checkout, head)) != expected:
                raise ValueError(f'Git saved {head}; the committed tree differs from the implementation check')
        return _product_output(op, result, target, session_key, product, checkout)
    elif op == 'graph' and not details:
        _live(repo, project, session, target)
        command = ['graph']
    elif op == 'test' and len(details) == 3:
        import experimental_partial_lfs
        experimental_partial_lfs.require_scope(repo,project,checkout,[],unknown_dependencies=True)
        plan, test, evidence = map(_identifier, details)
        gate = _gate_for(repo, project)
        policy = gate.policy_at(repo, project, gate.graph_cli.commit_sha(repo, 'HEAD'))
        gate.required_checks(policy, product)
        if policy[product].get('workflow') == 2:
            options = ['--w2-plan', plan, '--w2-procedure', test]
        else:
            options = ['--verified-plan', plan, '--test-id', test]
        command = ['test', '--product', product, *options,
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'acceptance' and len(details) == 4:
        plan, procedure, test, evidence = map(_identifier, details)
        command = ['acceptance', '--product', product, '--w2-plan', plan, '--w2-procedure', procedure,
                   '--after-test', 'knowledge/product-evidence/' + test + '.json',
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'review-procedure' and len(details) == 5:
        plan, procedure, test, evidence = map(_identifier, details[:4])
        command = ['review-procedure', '--product', product, '--plan', plan, '--procedure', procedure,
                   '--test-id', test, '--review-id', evidence, '--rationale', _text(details[4])]
    elif op == 'test-w2-standard-fixture' and len(details) == 2:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        plan, evidence = map(_identifier, details)
        command = ['test', '--product', product, '--fixture-w2-plan', plan,
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'accept-w2-standard-fixture' and len(details) == 3:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        plan, test, evidence = map(_identifier, details)
        command = ['acceptance', '--product', product, '--fixture-w2-plan', plan,
                   '--after-test', 'knowledge/product-evidence/' + test + '.json',
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'test-w2-procedure-fixture' and len(details) == 3:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        plan, procedure, evidence = map(_identifier, details)
        command = ['test', '--product', product, '--fixture-w2-plan', plan,
                   '--fixture-w2-procedure', procedure,
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'accept-w2-procedure-fixture' and len(details) == 4:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        plan, procedure, test, evidence = map(_identifier, details)
        command = ['acceptance', '--product', product, '--fixture-w2-plan', plan,
                   '--fixture-w2-procedure', procedure,
                   '--after-test', 'knowledge/product-evidence/' + test + '.json',
                   '--evidence', 'knowledge/product-evidence/' + evidence + '.json']
        timeout = 640
    elif op == 'review-w2-procedure-fixture' and len(details) == 5:
        import experimental_w2_standard
        experimental_w2_standard.require_fixture(repo, checkout)
        plan, procedure, test, review = map(_identifier, details[:4])
        command = ['review-w2-fixture', '--product', product, '--plan', plan,
                   '--procedure', procedure, '--test-id', test, '--review-id', review, '--rationale', _text(details[4])]
        timeout = 120
    elif op == 'finish' and len(details) == 1:
        import experimental_partial_lfs
        experimental_partial_lfs.require_scope(repo,project,checkout,[],unknown_dependencies=True)
        record = repo / 'projects' / project / 'knowledge' / 'product-changes' / (_identifier(details[0]) + '.json')
        from product_development import read_record
        if read_record(repo, project, record)['product'] != product:
            raise ValueError('The change record belongs to a different product')
        command = ['finish', str(record)]
    else:
        raise ValueError('Invalid arguments for the AGPK ' + op + ' request')
    result = _invoke([sys.executable, str(tools / 'product-development.py'), *command,
                      '--product-checkout', str(checkout)], repo, env, timeout=timeout)
    if op == 'plan' and w2_plan and result.returncode == 0:
        try:
            reference = json.loads(result.stdout.decode('utf8'))['plan']
            evidence = reference['receiptSha256']
        except (ValueError, KeyError, TypeError, UnicodeError) as error:
            raise ValueError('The proved W2 plan did not return its exact receipt') from error
        import experimental_w2_task
        experimental_w2_task.bind_receipt(repo, project, target, session, product, checkout, detail, evidence,
                                          delivery=(plan_token, revision, plan_attempt))
    if op == 'start' and result.returncode == 0:
        document = json.loads(result.stdout.decode('utf-8'))
        revision = document.get('checkout', {}).get('commit')
        first = context_delivery.store(target['id'], session_key, delivery_token, revision, document)
        return ('AGPK start prepared a paged result. Read every page in order before planning. '
                'Request AGPK ["context-page", product, checkout, delivery, page, previousPageSha256]; '
                'then AGPK ["context-confirm", product, checkout, delivery, finalPageSha256].\n'
                + _delivery_page(first, product, checkout))
    return _product_output(op, result, target, session_key, product, checkout,
                           plan=((plan_token, plan_attempt, revision, detail) if w2_plan else
                                 (plan_token, plan_attempt, revision)) if op == 'plan' else None)


def _format_result(op, result):
    output = (result.stdout if result.returncode == 0 else result.stderr or result.stdout)
    text = output.decode('utf-8', 'replace')
    if op == 'start':
        try:
            document = json.loads(text)
            context = document.pop('context', None)
            scope = {}
            if 'checkoutDiagnostics' in document:
                scope['checkoutDiagnostics'] = document.pop('checkoutDiagnostics')
            text = json.dumps({**scope, 'context': context, **document}, ensure_ascii=True, indent=2)
        except (ValueError, TypeError, AttributeError):
            pass
    if len(text) > 3000:
        text = text[:3000] + '\n[AGPK output truncated; this response is incomplete]'
    return f'AGPK {op} exited {result.returncode}\n' + text

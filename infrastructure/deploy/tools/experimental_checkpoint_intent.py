"""Default-off synthetic pre-save checkpoint intent; no admission or deployment."""
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import sys

import cycle_supervisor as supervisor
import experimental_session_checkpoint as checkpoint
import primary_model_plan
from scoped_save import read_scope
from storage_io import atomic_write


def begin(repo, project, session, scope_path):
    """Remember a bounded reviewed Git-only scope before the save starts."""
    repo = Path(supervisor._path(repo)); scope_path = Path(scope_path)
    if not checkpoint.enabled(repo, project):
        raise ValueError('Synthetic checkpoint experiment is disabled')
    route = primary_model_plan._trusted_route(repo, project, session)
    if not scope_path.is_relative_to(supervisor.draft_directory(repo, project)):
        raise ValueError('Use this project session scoped-save manifest')
    if not scope_path.is_file() or scope_path.is_symlink() or scope_path.stat().st_size > 1_048_576:
        raise ValueError('The pre-save manifest is unavailable or too large')
    before = scope_path.read_bytes(); scope = read_scope(scope_path, repo)
    if scope_path.is_symlink() or scope_path.read_bytes() != before:
        raise ValueError('The scope changed while creating its intent')
    if 'dolt' in scope:
        raise ValueError('The experimental pre-save recovery does not yet handle Dolt-changing scopes')
    if (len(scope['paths']) > 128 or sum(len(x.encode('utf8'))+1 for x in scope['paths']) > 7000
            or checkpoint._git(repo, 'rev-parse', 'HEAD') != scope['gitHead']):
        raise ValueError('The pre-save scope is too large or no longer at its reviewed base')
    prefix = ('projects', project); files = {}; total = 0
    for name in scope['paths']:
        path = PurePosixPath(name)
        if (name != path.as_posix() or path.parts[:2] != prefix or len(path.parts) < 3
                or any(x in {'.', '..', '.git'} for x in path.parts) or '\\' in name or ':' in name):
            raise ValueError('The pre-save scope must contain direct active-project paths')
        target = repo.joinpath(*path.parts)
        if target.is_symlink() or target.resolve() != target:
            raise ValueError('A scoped path is redirected')
        if not target.exists():
            files[name] = None
            continue
        if not target.is_file() or target.stat().st_size > 1_048_576:
            raise ValueError('A scoped file is unavailable or exceeds the pre-save bound')
        raw = target.read_bytes(); total += len(raw)
        if total > 16_000_000 or target.read_bytes() != raw:
            raise ValueError('The pre-save files changed or exceed the capture bound')
        mode = '100755' if os.name != 'nt' and target.stat().st_mode & 0o111 else '100644'
        files[name] = {'sha256': sha256(raw).hexdigest(), 'mode': mode}
    if scope['paths']:
        from experimental_checkpoint_lfs import _bounded_git
        limit = 4096 + 4 * sum(len(name.encode('utf8')) + 200 for name in scope['paths'])
        indexed = _bounded_git(repo, 'ls-files', '--stage', '-z', '--', *scope['paths'], maximum=limit, timeout=5)
        rows = {}
        for entry in filter(None, indexed.split(b'\0')):
            header, name = entry.split(b'\t', 1); decoded = name.decode('utf8')
            if decoded not in files: raise ValueError('The scope expanded to another index path')
            rows.setdefault(decoded, []).append(header.split())
        for name, entries in rows.items():
            if (len(entries) != 1 or len(entries[0]) != 3 or entries[0][0] not in (b'100644', b'100755')
                    or entries[0][2] != b'0'):
                raise ValueError('A scoped index entry is not one regular file')
            if files[name] is not None:
                files[name]['mode'] = entries[0][0].decode('ascii')
    product = Path(route['checkout']); product_commit = checkpoint._git(product, 'rev-parse', 'HEAD')
    if (checkpoint._git(repo, 'rev-parse', 'HEAD') != scope['gitHead']
            or scope_path.is_symlink() or scope_path.read_bytes() != before):
        raise ValueError('The pre-save base or scope changed during capture')
    intent = {'version': 1, 'nonce': secrets.token_hex(16), 'session': session, 'project': project, 'journal': str(repo),
              'product': str(product), 'productCommit': product_commit, 'gitBase': scope['gitHead'],
              'scopeSha256': sha256(before).hexdigest(), 'files': files}
    raw = checkpoint._bytes(intent); identifier = sha256(raw).hexdigest()[:32]
    base = Path(supervisor.host_state())/'si'/supervisor._session(session)[:32]
    base.mkdir(parents=True, exist_ok=True)
    if base.is_symlink() or base.resolve() != base:
        raise ValueError('The pre-save intent area is redirected')
    folder = base/identifier; folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError('The pre-save intent path is redirected')
    checkpoint._publish(folder/'intent.json', raw)
    checkpoint._publish(folder/'waiting.json', checkpoint._bytes({'head': scope['gitHead'], 'product': product_commit,
                                                                   'status': 'awaiting-save'}))
    return {'status': 'pending', 'intent': identifier, 'directory': str(folder)}


def _load(folder):
    folder = Path(folder); base = Path(supervisor.host_state())/'si'
    path = folder/'intent.json'
    if (folder.parent.parent != base or folder.is_symlink() or folder.resolve() != folder
            or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536):
        raise ValueError('The pre-save intent is unavailable or redirected')
    raw = path.read_bytes(); item = json.loads(raw)
    fields = {'version','nonce','session','project','journal','product','productCommit','gitBase','scopeSha256','files'}
    if (not isinstance(item, dict) or set(item) != fields or item['version'] != 1
            or not isinstance(item['nonce'], str) or not re.fullmatch(r'[0-9a-f]{32}', item['nonce'])
            or folder.name != sha256(raw).hexdigest()[:32]
            or folder.parent.name != supervisor._session(item['session'])[:32]
            or not isinstance(item['files'], dict) or len(item['files']) > 128):
        raise ValueError('The pre-save intent identity changed')
    return item


def _matches_snapshot(repo, revision, files):
    for name, expected in files.items():
        entry = checkpoint._git_raw(repo, 'ls-tree', '-z', revision, '--', name)
        if expected is None:
            if entry: return False
            continue
        match = re.fullmatch(rb'(100644|100755) blob [a-f0-9]+\t' + re.escape(name.encode('utf8')) + rb'\0', entry)
        if (not isinstance(expected, dict) or set(expected) != {'sha256', 'mode'}
                or not match or match[1].decode('ascii') != expected['mode']):
            return False
        try:
            if int(checkpoint._git(repo, 'cat-file', '-s', revision+':'+name)) > 1_048_576:
                return False
            if sha256(checkpoint._git_raw(repo, 'show', revision+':'+name)).hexdigest() != expected['sha256']:
                return False
        except (ValueError, OSError, subprocess.SubprocessError):
            return False
    return True


def mark_noop(folder, saved):
    """Mark no-op only while the actual successful save response is present."""
    folder = Path(folder); intent = _load(folder); repo = Path(intent['journal']); product = Path(intent['product'])
    route = primary_model_plan._trusted_route(repo, intent['project'], intent['session'])
    if route['journal'] != str(repo) or route['checkout'] != str(product):
        raise ValueError('The no-op intent belongs to a different session')
    if (not isinstance(saved, dict) or saved.get('paths') != [] or saved.get('journalCommit') != intent['gitBase']
            or checkpoint._git(repo, 'rev-parse', 'HEAD') != intent['gitBase']
            or checkpoint._git(product, 'rev-parse', 'HEAD') != intent['productCommit']
            or not _matches_snapshot(repo, intent['gitBase'], intent['files'])):
        raise ValueError('The successful save does not prove this exact no-op')
    store = checkpoint.ProjectStore(repo, intent['project'])
    dolt = store.point_at(intent['gitBase'])
    if not dolt or saved.get('doltCommit') != dolt or store.native.head() != dolt:
        raise ValueError('The no-op Dolt checkpoint differs')
    result = {'status': 'noop-confirmed', 'journalCommit': intent['gitBase'], 'doltCommit': dolt}
    checkpoint._publish(folder/'noop.json', checkpoint._bytes(result))
    return result


def reconcile(folder):
    """Find one exact direct-child save; never infer that an unmatched save ran."""
    from experimental_checkpoint_lfs import _bounded_git
    folder = Path(folder); intent = _load(folder)
    repo = Path(intent['journal']); product = Path(intent['product'])
    route = primary_model_plan._trusted_route(repo, intent['project'], intent['session'])
    if route['journal'] != str(repo) or route['checkout'] != str(product):
        raise ValueError('The pre-save intent belongs to a different session')
    base = intent['gitBase']; head = checkpoint._git(repo, 'rev-parse', 'HEAD')
    def wait(status):
        path = folder/'waiting.json'
        if path.is_symlink() or path.resolve() != path:
            raise ValueError('The pre-save waiting state is redirected')
        current_product = checkpoint._git(product, 'rev-parse', 'HEAD')
        atomic_write(path, json.dumps({'head': head, 'product': current_product, 'status': status}, sort_keys=True)+'\n')
        return {'status': status}
    if head == base:
        return wait('pending-no-distinct-commit')
    ancestry = checkpoint._git(repo, 'rev-list', '--max-count=257', '--reverse', base+'..'+head).splitlines()
    if len(ancestry) > 256:
        return wait('pending-history-too-long')
    matches = []
    for candidate in ancestry:
        parents = checkpoint._git(repo, 'rev-list', '--parents', '-n', '1', candidate).split()
        if len(parents) != 2 or parents[1] != base:
            continue
        raw_names = _bounded_git(repo, 'diff-tree', '--no-commit-id', '--name-only', '-r', '-z',
                                 base, candidate, maximum=1_048_576)
        names = {x.decode('utf8') for x in raw_names.split(b'\0') if x}
        if not names or not names <= set(intent['files']):
            continue
        if _matches_snapshot(repo, candidate, intent['files']):
            matches.append(candidate)
    if len(matches) != 1:
        return wait('pending-save-not-uniquely-identified')
    if matches[0] != head or checkpoint._git(product, 'rev-parse', 'HEAD') != intent['productCommit']:
        return wait('pending-exact-head-no-longer-current')
    job = checkpoint.enqueue(repo, intent['project'], intent['session'], matches[0],
                             scope_paths=list(intent['files']), expected_product_commit=intent['productCommit'])
    result = {'status': 'job-recorded', 'journalCommit': matches[0], 'job': job['job']}
    checkpoint._publish(folder/'resolved.json', checkpoint._bytes(result))
    return result


def schedule_pending(repo, project, session, worker, env):
    """Retry this session's unresolved pre-save records in background."""
    repo = Path(supervisor._path(repo))
    if not checkpoint.enabled(repo, project):
        return 0
    route = primary_model_plan._trusted_route(repo, project, session)
    base = Path(supervisor.host_state())/'si'/supervisor._session(session)[:32]
    if not base.exists(): return 0
    if base.is_symlink() or base.resolve() != base:
        raise ValueError('The pre-save intent area is redirected')
    head = checkpoint._git(repo, 'rev-parse', 'HEAD')
    product_head = checkpoint._git(Path(route['checkout']), 'rev-parse', 'HEAD')
    import experimental_checkpoint_scheduler as scheduler
    def changed(folder):
        waiting = folder/'waiting.json'
        if waiting.is_file() and not waiting.is_symlink() and waiting.stat().st_size <= 4096:
            try: value = json.loads(waiting.read_bytes())
            except (ValueError, OSError): return True
            if isinstance(value, dict) and value.get('head') == head and value.get('product') == product_head:
                return False
        return True
    entries, _ = scheduler.recent_directories(base, limit=4, skip=('resolved.json','save-failed.json','noop.json'), predicate=changed)
    started = 0
    for folder in entries:
        try:
            item = _load(folder)
            if (item['session'] != session or item['project'] != project or item['journal'] != str(repo)
                    or item['product'] != route['checkout']): continue
            if scheduler.spawn(folder, worker, repo, env): started += 1
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return started


def statuses(repo, project, session):
    repo = Path(supervisor._path(repo)); route = primary_model_plan._trusted_route(repo, project, session)
    base = Path(supervisor.host_state())/'si'/supervisor._session(session)[:32]
    if not base.exists(): return {'intents': [], 'complete': True}
    if base.is_symlink() or base.resolve() != base:
        raise ValueError('The pre-save intent area is redirected')
    import experimental_checkpoint_scheduler as scheduler
    entries, total = scheduler.recent_directories(base, limit=20)
    output = []
    for folder in entries:
        try:
            item = _load(folder)
            if (item['session'] != session or item['project'] != project or item['journal'] != str(repo)
                    or item['product'] != route['checkout']): continue
            resolved, failed, noop = folder/'resolved.json', folder/'save-failed.json', folder/'noop.json'
            if resolved.is_symlink() or failed.is_symlink() or noop.is_symlink():
                raise ValueError('The pre-save state is redirected')
            if sum(path.is_file() for path in (resolved, failed, noop)) > 1:
                raise ValueError('The pre-save terminal state is ambiguous')
            if resolved.is_file():
                value = json.loads(resolved.read_bytes())
                if (not isinstance(value, dict) or set(value) != {'status','journalCommit','job'}
                        or value['status'] != 'job-recorded' or not isinstance(value['job'], str)
                        or not re.fullmatch(r'[0-9a-f]{32}', value['job'])):
                    raise ValueError('The resolved pre-save state is invalid')
                job_dir = Path(supervisor.host_state())/'sc'/supervisor._session(session)[:32]/value['job']
                saved = checkpoint._load_job(job_dir)
                if (saved['journalCommit'] != value['journalCommit'] or saved['session'] != session
                        or saved['project'] != project or saved['journal'] != str(repo)):
                    raise ValueError('The resolved pre-save job differs')
                status = 'job-recorded'
            elif noop.is_file():
                value = json.loads(noop.read_bytes())
                if (not isinstance(value, dict) or set(value) != {'status','journalCommit','doltCommit'}
                        or value['status'] != 'noop-confirmed' or value['journalCommit'] != item['gitBase']):
                    raise ValueError('The no-op state is invalid')
                status = 'noop-confirmed'
            elif failed.is_file():
                if json.loads(failed.read_bytes()) != {'status': 'save-failed'}:
                    raise ValueError('The failed pre-save state is invalid')
                status = 'save-failed'
            else:
                waiting = folder/'waiting.json'; status = 'pending'
                if waiting.is_file() and not waiting.is_symlink() and waiting.stat().st_size <= 4096:
                    state = json.loads(waiting.read_bytes())
                    candidate = state.get('status') if isinstance(state, dict) else None
                    if candidate in {'awaiting-save', 'pending-no-distinct-commit', 'pending-history-too-long',
                                     'pending-save-not-uniquely-identified', 'pending-exact-head-no-longer-current'}:
                        status = candidate
            output.append({'id': folder.name, 'status': status, 'gitBase': item['gitBase']})
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            output.append({'id': folder.name, 'status': 'unavailable-or-corrupt'})
    return {'intents': output, 'complete': total <= 20}


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3): raise SystemExit('Supply one synthetic pre-save intent directory')
    try:
        folder = Path(sys.argv[1])
        def run():
            item = _load(folder); result = reconcile(folder)
            if result['status'] == 'job-recorded':
                job = (Path(supervisor.host_state())/'sc'/supervisor._session(item['session'])[:32]/result['job'])
                checkpoint.run_job(job)
            return result
        if len(sys.argv) == 3:
            import experimental_checkpoint_scheduler as scheduler
            result = scheduler.run(folder, sys.argv[2], run)
        else: result = run()
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'status':'pending','detail':str(error)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)

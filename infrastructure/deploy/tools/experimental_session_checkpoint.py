"""Default-off synthetic checkpoint; not a production recovery claim."""
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import subprocess
import sys

import cycle_supervisor as supervisor
from dolt_project import ProjectStore
import package_runtime
import primary_model_plan
from save_lock import SaveLock


def _hash(path):
    digest = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            digest.update(block)
    return digest.hexdigest()


def _git_raw(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
    return subprocess.run(['git', '-c', 'core.longpaths=true', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo), *args], env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=True, timeout=180,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def _git(repo, *args):
    return _git_raw(repo, *args).decode('utf8').strip()


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode('utf8')


def _publish(path, data):
    temporary = path.parent / ('.checkpoint-' + secrets.token_hex(8) + '.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != data:
                raise ValueError('The checkpoint identity already has different contents')
    finally:
        temporary.unlink(missing_ok=True)


def enabled(repo, project):
    flag = Path(repo).parent / 'local/agpk-experiments/session-checkpoint.json'
    try:
        return (flag.is_file() and not flag.is_symlink() and flag.resolve() == flag
                and json.loads(flag.read_bytes()) == {'version': 1, 'project': project,
                                                      'mode': 'synthetic-checkpoint'})
    except (OSError, ValueError):
        return False


def enqueue(repo, project, session, journal_commit, *, scope_paths=None, expected_product_commit=None):
    """Persist an exact session job; no shared journal data is written."""
    repo = Path(supervisor._path(repo))
    if not enabled(repo, project):
        raise ValueError('Synthetic checkpoint experiment is disabled')
    route = primary_model_plan._trusted_route(repo, project, session)
    product = Path(route['checkout'])
    if (expected_product_commit is not None
            and (not isinstance(expected_product_commit, str) or len(expected_product_commit) not in (40, 64)
                 or any(c not in '0123456789abcdef' for c in expected_product_commit))):
        raise ValueError('Use an exact expected product commit')
    if _git(repo, 'rev-parse', 'HEAD') != journal_commit:
        raise ValueError('The journal moved before the checkpoint intent was recorded')
    product_head = _git(product, 'rev-parse', 'HEAD')
    if expected_product_commit is not None and product_head != expected_product_commit:
        raise ValueError('The product moved before the exact checkpoint intent was recorded')
    product_commit = expected_product_commit or product_head
    binding = {'kind': 'sampled-head', 'evidence': {}}
    if scope_paths is not None:
        if not isinstance(scope_paths, list) or not all(isinstance(item, str) for item in scope_paths):
            raise ValueError('The saved scope paths are malformed')
        prefix = f'projects/{project}/knowledge/product-evidence/'
        evidence = [name for name in scope_paths if name.startswith(prefix) and name.endswith('.json')]
        commits = set()
        for name in evidence:
            path = PurePosixPath(name)
            if (name != path.as_posix() or any(part in {'.', '..', '.git'} for part in path.parts)
                    or '\\' in name or ':' in name):
                raise ValueError('The saved evidence path is invalid')
            raw = _git_raw(repo, 'show', journal_commit + ':' + name)
            record = json.loads(raw)
            commit = record.get('commit') if isinstance(record, dict) else None
            if (not isinstance(commit, str) or len(commit) not in (40, 64)
                    or any(c not in '0123456789abcdef' for c in commit)
                    or record.get('product') != route['product']):
                raise ValueError('The saved evidence does not bind this product and commit')
            verified = record.get('verifiedTest')
            if isinstance(verified, dict):
                test_result = verified.get('result')
                if not isinstance(test_result, dict) or test_result.get('commit') != commit:
                    raise ValueError('The verified test and saved evidence name different commits')
            commits.add(commit); binding['evidence'][name] = sha256(raw).hexdigest()
        if evidence:
            if len(commits) != 1:
                raise ValueError('The saved scope contains evidence for multiple product commits')
            product_commit = commits.pop()
            if expected_product_commit is not None and product_commit != expected_product_commit:
                raise ValueError('The saved evidence refers to a different product commit')
            binding['kind'] = 'saved-evidence'
    store = ProjectStore(repo, project)
    dolt_commit = store.point_at(journal_commit)
    if not dolt_commit:
        raise ValueError('The saved journal has no Dolt checkpoint')
    if (_git(repo, 'rev-parse', 'HEAD') != journal_commit
            or (expected_product_commit is not None
                and _git(product, 'rev-parse', 'HEAD') != expected_product_commit)):
        raise ValueError('The exact checkpoint inputs changed before recording the job')
    job = {'version': 1, 'session': session, 'project': project, 'journal': str(repo),
           'product': str(product), 'journalCommit': journal_commit, 'productCommit': product_commit,
           'doltCommit': dolt_commit, 'productBinding': binding}
    raw = _bytes(job); identity = sha256(raw).hexdigest()[:32]
    base = Path(supervisor.host_state()) / 'sc' / supervisor._session(session)[:32]
    if base.exists() and (base.is_symlink() or base.resolve() != base):
        raise ValueError('The checkpoint area is redirected')
    base.mkdir(parents=True, exist_ok=True)
    directory = base / identity; directory.mkdir(exist_ok=True)
    if directory.is_symlink() or directory.resolve() != directory:
        raise ValueError('The checkpoint job directory is redirected')
    _publish(directory / 'intent.json', raw)
    return {'status': 'pending', 'job': identity, 'directory': str(directory)}


def schedule_pending(repo, project, session, worker_path, env):
    """Restart a few pending jobs of this session after a future AGPK request."""
    repo = Path(supervisor._path(repo))
    if not enabled(repo, project):
        return 0
    route = primary_model_plan._trusted_route(repo, project, session)
    base = Path(supervisor.host_state())/'sc'/supervisor._session(session)[:32]
    if not base.exists():
        return 0
    if base.is_symlink() or base.resolve() != base:
        raise ValueError('The session checkpoint area is redirected')
    import experimental_checkpoint_scheduler as scheduler
    entries, _ = scheduler.recent_directories(base, limit=4, skip=('complete.json', 'stale.json'))
    started = 0
    for directory in entries:
        try:
            job = _load_job(directory)
            if (job['session'] != session or job['project'] != project
                    or job['journal'] != str(repo) or job['product'] != route['checkout']):
                continue
            if scheduler.spawn(directory, worker_path, repo, env):
                started += 1
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return started


def statuses(repo, project, session):
    """Read only this trusted session's checkpoint states."""
    repo = Path(supervisor._path(repo))
    route = primary_model_plan._trusted_route(repo, project, session)
    base = Path(supervisor.host_state())/'sc'/supervisor._session(session)[:32]
    if not base.exists():
        return {'jobs': [], 'complete': True}
    if base.is_symlink() or base.resolve() != base:
        raise ValueError('The session checkpoint area is redirected')
    import experimental_checkpoint_scheduler as scheduler
    entries, total = scheduler.recent_directories(base, limit=20)
    jobs = []
    for directory in entries:
        try:
            job = _load_job(directory)
            if (job['session'] != session or job['project'] != project
                    or job['journal'] != str(repo) or job['product'] != route['checkout']):
                continue
            if (directory/'complete.json').exists():
                done = _load_complete(directory, job)
                status = done['status']
            else:
                status = 'pending-exact-inputs-unavailable' if (directory/'stale.json').exists() else 'pending'
            jobs.append({'id': directory.name, 'status': status, 'journalCommit': job['journalCommit'],
                         'productCommit': job['productCommit']})
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            jobs.append({'id': directory.name, 'status': 'unavailable-or-corrupt'})
    return {'jobs': jobs, 'complete': total <= 20}


def _releases(repo, project, head):
    revisions = {head}
    prefix = f'projects/{project}/knowledge/product-plans/'
    names = _git(repo, 'ls-tree', '-r', '--name-only', head, '--', prefix).splitlines()
    for name in names:
        if not name.startswith(prefix) or not name.endswith('.receipt.json'):
            continue
        try:
            receipt = json.loads(_git(repo, 'show', head + ':' + name))
            if isinstance(receipt.get('journalCommit'), str):
                revisions.add(receipt['journalCommit'])
            owner = receipt.get('inputs', {}).get('primaryModel', {}).get('authorityEvidence', {}).get('ownerBaseline', {}).get('commit')
            if isinstance(owner, str):
                revisions.add(owner)
        except (TypeError, ValueError, AttributeError) as error:
            raise ValueError('A saved receipt has invalid package provenance') from error
    pins = {}
    for revision in revisions:
        for pin in package_runtime.package_pins(repo, revision, project):
            pins[pin['sha256']] = pin
    release_dir, state = package_runtime.state_release_dir(repo)
    for pin in pins.values():
        with package_runtime.package(pin, release_dir):
            pass
    return release_dir, state, pins


def _witness_backups(repo, project, session, head, support):
    """Protect only exact same-session W4 observations already saved in Git."""
    import experimental_primary_w4_key_backup as backup
    prefix = f'projects/{project}/knowledge/product-plans/'
    names = _git(repo, 'ls-tree', '-r', '--name-only', head, '--', prefix).splitlines()
    results = []
    for name in names:
        if not name.startswith(prefix) or not name.endswith('.receipt.json'):
            continue
        raw = _git_raw(repo, 'show', head + ':' + name)
        receipt = json.loads(raw)
        if not isinstance(receipt.get('inputs', {}).get('primaryModel'), dict):
            continue
        try:
            consumer = receipt['inputs']['primaryModel']['task']['binding']['consumer']
            if consumer['session'] != session:
                continue
            digest = sha256(raw).hexdigest()
            folder = support/'w4-witness'; folder.mkdir(exist_ok=True)
            result = backup.create(project, receipt, raw, folder/(digest+'.json'))
            results.append({'path': name, 'receiptSha256': digest, 'keyId': result['keyId'], 'status': 'backed-up'})
        except (KeyError, ValueError, OSError, RuntimeError, TypeError):
            results.append({'path': name, 'receiptSha256': sha256(raw).hexdigest(), 'status': 'unavailable'})
    return results


def _manifest(attempt):
    entries = {}
    for name in ('journal.bundle', 'product.bundle', 'dolt', 'releases', 'support', 'lfs'):
        root = attempt/name
        paths = [root] if root.is_file() else sorted(root.rglob('*'))
        for path in paths:
            if path.is_symlink() or path.resolve() != path:
                raise ValueError('A checkpoint file is redirected')
            if path.is_file():
                entries[path.relative_to(attempt).as_posix()] = _hash(path)
    return entries


def _promote_product(root):
    """Expose only this newly recovered, completely materialized product."""
    source, target = root/'product-incomplete', root/'product'
    if (root.resolve() != root or source.is_symlink() or not source.is_dir()
            or source.resolve() != source or source.parent.resolve() != root
            or target.parent.resolve() != root or target.exists() or target.is_symlink()):
        raise ValueError('The isolated recovered product path is unsafe')
    os.rename(source, target)


def _load_job(directory):
    base = Path(supervisor.host_state()) / 'sc'
    if (directory.parent.parent != base or directory.is_symlink() or directory.resolve() != directory
            or not (directory/'intent.json').is_file() or (directory/'intent.json').is_symlink()):
        raise ValueError('The checkpoint intent is unavailable')
    raw = (directory/'intent.json').read_bytes(); job = json.loads(raw)
    fields = {'version','session','project','journal','product','journalCommit','productCommit','doltCommit','productBinding'}
    if (directory.name != sha256(raw).hexdigest()[:32] or set(job) != fields or job['version'] != 1
            or directory.parent.name != supervisor._session(job['session'])[:32]):
        raise ValueError('The checkpoint intent identity changed')
    return job


def _load_complete(directory, job):
    path = directory/'complete.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('The checkpoint completion record is unavailable or redirected')
    done = json.loads(path.read_bytes()); name = done.get('attempt', '')
    if (not isinstance(name, str) or not name.startswith('a-')
            or len(name) != 18 or any(c not in '0123456789abcdef' for c in name[2:])
            or done.get('job') != directory.name or done.get('status') not in {'fixture-restored', 'fixture-restored-journal-only'}
            or done.get('journalCommit') != job['journalCommit']
            or done.get('productCommit') != job['productCommit']
            or done.get('doltCommit') != job['doltCommit']
            or done.get('productBinding') != job['productBinding']
            or done.get('lfsAssetsBackedUp') is not (done.get('status') == 'fixture-restored')
            or done.get('files') != _manifest(directory/name)):
        raise ValueError('The completed checkpoint integrity check failed')
    return done


def run_job(directory, *, _after_stage=lambda _stage: None):
    """Build a fresh attempt and verify the restored Git/Dolt commits."""
    directory = Path(directory)
    job = _load_job(directory)
    repo, product = Path(job['journal']), Path(job['product'])
    if not enabled(repo, job['project']):
        raise ValueError('Synthetic checkpoint experiment is disabled')
    route = primary_model_plan._trusted_route(repo, job['project'], job['session'])
    if route['journal'] != str(repo) or route['checkout'] != str(product):
        raise ValueError('The checkpoint belongs to a different session route')
    store = ProjectStore(repo, job['project'])
    lock = SaveLock(directory / 'worker.lock', report=False); lock.WAIT_SEC = 1
    with lock:
        if (directory / 'complete.json').exists():
            return _load_complete(directory, job)
        attempt = directory / ('a-' + secrets.token_hex(8)); attempt.mkdir()
        _after_stage('attempt')
        with SaveLock(store.local / 'save.lock', report=False):
            if (_git(repo, 'rev-parse', 'HEAD') != job['journalCommit']
                    or _git(product, 'rev-parse', 'HEAD') != job['productCommit']
                    or store.point_at(job['journalCommit']) != job['doltCommit']
                    or store.native.head() != job['doltCommit']):
                _publish(directory/'stale.json', _bytes({'status': 'pending-exact-inputs-unavailable'}))
                raise ValueError('Exact inputs are no longer current; checkpoint remains pending')
            if store.native._working_changes():
                raise ValueError('The session has unfinished Dolt changes; checkpoint remains pending')
            journal_ref = _git(repo, 'symbolic-ref', 'HEAD'); product_ref = _git(product, 'symbolic-ref', 'HEAD')
            _git(repo, 'bundle', 'create', str(attempt/'journal.bundle'), journal_ref)
            _git(product, 'bundle', 'create', str(attempt/'product.bundle'), product_ref)
            _after_stage('bundles')
            backup = attempt/'dolt'; backup.mkdir(); store.native._run('backup', 'sync-url', backup.as_uri(), timeout=120)
            _after_stage('dolt-backup')
            support = attempt/'support'; support.mkdir()
            for name in ('paths.json', 'architecture-lean.json'):
                source = store.local/name
                if source.is_symlink() or (source.exists() and (not source.is_file() or source.resolve() != source)):
                    raise ValueError('A session support file is redirected or invalid')
                if source.is_file(): shutil.copy2(source, support/name)
            from experimental_session_isolation import _copy_project_authority
            _copy_project_authority(store.local, support, job['project'])
            if (_git(repo, 'rev-parse', 'HEAD') != job['journalCommit']
                    or _git(product, 'rev-parse', 'HEAD') != job['productCommit']
                    or store.native.head() != job['doltCommit'] or store.native._working_changes()):
                _publish(directory/'stale.json', _bytes({'status': 'pending-exact-inputs-unavailable'}))
                raise ValueError('Inputs changed while making the checkpoint; this attempt remains pending')
        # Immutable package/receipt identities and hash-addressed LFS bytes can
        # be copied after releasing the session save lock. Missing or changing
        # bytes are reported as unavailable, never silently substituted.
        releases, state, pins = _releases(repo, job['project'], job['journalCommit'])
        (attempt/'releases').mkdir()
        for digest in pins:
            source = releases/(digest + '.zip'); destination = attempt/'releases'/(digest + '.zip')
            shutil.copy2(source, destination)
            if _hash(destination) != digest:
                raise ValueError('The archived package changed during copying')
        import experimental_checkpoint_lfs as lfs
        lfs_error = None
        try:
            lfs_descriptor = lfs.capture(product, job['productCommit'], attempt/'lfs')
        except (ValueError, OSError, subprocess.SubprocessError, UnicodeError) as error:
            (attempt/'lfs').mkdir(exist_ok=True)
            lfs_descriptor = None
            lfs_error = str(error)[:500]
        # The runtime is hash-pinned, including when sourced from host cache.
        import dolt_runtime
        _, pin, runtime = dolt_runtime._release(support)
        runtime.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(store.native.executable, runtime)
        if not dolt_runtime._installed(runtime, pin):
            raise ValueError('The checkpoint Dolt executable is unavailable or changed')
        witnesses = _witness_backups(repo, job['project'], job['session'], job['journalCommit'], support)
        state['releaseDirectory'] = str(attempt/'releases')
        (support/'package-runtime.json').write_bytes(_bytes(state))
        restore = attempt/'restored'; restore.mkdir()
        _git(restore, 'clone', '--branch', journal_ref.removeprefix('refs/heads/'),
             str(attempt/'journal.bundle'), str(restore/'journal'))
        product_complete = lfs_descriptor is not None and not lfs_descriptor['missing']
        product_name = 'product-incomplete'
        _git(restore, 'clone', '--branch', product_ref.removeprefix('refs/heads/'),
             str(attempt/'product.bundle'), str(restore/product_name))
        if os.name == 'nt':
            _git(restore/'journal', 'config', '--local', 'core.longpaths', 'true')
            _git(restore/product_name, 'config', '--local', 'core.longpaths', 'true')
        if product_complete:
            try:
                lfs_result = lfs.materialize(restore/product_name, job['productCommit'], attempt/'lfs', lfs_descriptor)
                if lfs_result['status'] != 'materialized':
                    raise ValueError('The archived LFS product did not materialize')
                _promote_product(restore); product_name = 'product'
            except (ValueError, OSError, subprocess.SubprocessError, UnicodeError) as error:
                product_complete = False; lfs_error = str(error)[:500]
        local = restore/'local'; shutil.copytree(support, local)
        dest = local/'dolt/projects'/job['project']/'repository'; dest.parent.mkdir(parents=True)
        store.native._run('clone', '--branch', 'working', '--single-branch', backup.as_uri(),
                          str(dest), cwd=dest.parent, timeout=120)
        restored = ProjectStore(restore/'journal', job['project'])
        if (_git(restore/'journal', 'rev-parse', 'HEAD') != job['journalCommit']
                or _git(restore/product_name, 'rev-parse', 'HEAD') != job['productCommit']
                or restored.point_at(job['journalCommit']) != job['doltCommit']
                or restored.native.head() != job['doltCommit'] or restored.native._working_changes()):
            raise ValueError('Restored checkpoint does not match its intent')
        _after_stage('restored')
        result = {'version': 1, 'status': 'fixture-restored' if product_complete else 'fixture-restored-journal-only',
                  'job': directory.name, 'attempt': attempt.name,
                  'journalCommit': job['journalCommit'], 'productCommit': job['productCommit'],
                  'doltCommit': job['doltCommit'], 'journalBundleSha256': _hash(attempt/'journal.bundle'),
                  'productBundleSha256': _hash(attempt/'product.bundle'), 'packages': sorted(pins),
                  'productBinding': job['productBinding'], 'witnessBackups': witnesses,
                  'lfs': lfs_descriptor, 'productAssetError': lfs_error,
                  'witnessKeyBackedUp': bool(witnesses) and all(x['status'] == 'backed-up' for x in witnesses),
                  'lfsAssetsBackedUp': product_complete, 'productionReady': False,
                  'files': _manifest(attempt)}
        _publish(directory/'complete.json', _bytes(result))
        return result


def restore(directory):
    """Restore an integrity-checked fixture without the source workspace."""
    directory = Path(directory); job = _load_job(directory); done = _load_complete(directory, job)
    attempt = directory/done['attempt']
    area = Path(supervisor.host_state())/'synthetic-checkpoint-restores'
    if area.exists() and (area.is_symlink() or area.resolve() != area):
        raise ValueError('The recovery area is redirected')
    area.mkdir(parents=True, exist_ok=True)
    target = area/('restore-' + secrets.token_hex(8)); target.mkdir()
    lfs_descriptor = done.get('lfs')
    product_complete = (isinstance(lfs_descriptor, dict)
                        and set(lfs_descriptor) == {'version', 'pointers', 'missing'}
                        and type(lfs_descriptor['version']) is int and lfs_descriptor['version'] == 1
                        and isinstance(lfs_descriptor['pointers'], list)
                        and isinstance(lfs_descriptor['missing'], list) and not lfs_descriptor['missing']
                        and done.get('lfsAssetsBackedUp') is True)
    product_name = 'product-incomplete'
    for name, expected in (('journal', job['journalCommit']), ('product', job['productCommit'])):
        bundle = attempt/(name + '.bundle')
        heads = _git(target, 'bundle', 'list-heads', str(bundle)).splitlines()
        if len(heads) != 1:
            raise ValueError('A checkpoint bundle does not have exactly one branch')
        parts = heads[0].split(' ', 1)
        if len(parts) != 2 or parts[0] != expected or not parts[1].startswith('refs/heads/'):
            raise ValueError('A checkpoint bundle differs from its committed head')
        clone_name = product_name if name == 'product' else name
        _git(target, 'clone', '--branch', parts[1].removeprefix('refs/heads/'),
             str(bundle), str(target/clone_name))
        if os.name == 'nt':
            _git(target/clone_name, 'config', '--local', 'core.longpaths', 'true')
    product_status = 'unavailable-lfs' if lfs_descriptor is not None else 'unavailable-product-assets'
    if product_complete:
        import experimental_checkpoint_lfs as lfs
        try:
            product_status = lfs.materialize(target/product_name, job['productCommit'],
                                             attempt/'lfs', lfs_descriptor)['status']
            if product_status == 'materialized':
                _promote_product(target); product_name = 'product'
        except (ValueError, OSError, subprocess.SubprocessError, UnicodeError):
            product_status = 'unavailable-lfs'
    local = target/'local'; shutil.copytree(attempt/'support', local)
    state_path = local/'package-runtime.json'; state = json.loads(state_path.read_bytes())
    state['releaseDirectory'] = str(attempt/'releases'); state_path.write_bytes(_bytes(state))
    restored = ProjectStore(target/'journal', job['project'])
    dest = local/'dolt/projects'/job['project']/'repository'; dest.parent.mkdir(parents=True)
    restored.native._run('clone', '--branch', 'working', '--single-branch',
                         (attempt/'dolt').as_uri(), str(dest), cwd=dest.parent, timeout=120)
    if (_git(target/'journal', 'rev-parse', 'HEAD') != job['journalCommit']
            or _git(target/product_name, 'rev-parse', 'HEAD') != job['productCommit']
            or restored.point_at(job['journalCommit']) != job['doltCommit']
            or restored.native.head() != job['doltCommit'] or restored.native._working_changes()):
        raise ValueError('The recovered fixture differs from the checkpoint')
    import experimental_primary_w4_key_backup as backup
    witness_results = []
    for item in done.get('witnessBackups', []):
        try:
            name, digest = item['path'], item['receiptSha256']
            prefix = f"projects/{job['project']}/knowledge/product-plans/"
            if (not isinstance(name, str) or not name.startswith(prefix) or not name.endswith('.receipt.json')
                    or any(part in {'.', '..', '.git'} for part in PurePosixPath(name).parts)
                    or not isinstance(digest, str) or len(digest) != 64
                    or any(c not in '0123456789abcdef' for c in digest)):
                raise ValueError('Invalid saved witness reference')
            if item['status'] != 'backed-up':
                witness_results.append({'receiptSha256': digest, 'status': 'unavailable'})
                continue
            raw = _git_raw(target/'journal', 'show', job['journalCommit'] + ':' + name)
            if sha256(raw).hexdigest() != digest:
                raise ValueError('The restored W4 receipt changed')
            result = backup.restore(job['project'], json.loads(raw), raw,
                                    attempt/'support/w4-witness'/(digest+'.json'))
            if result['keyId'] != item['keyId']:
                raise ValueError('The restored witness key identity differs')
            witness_results.append(result)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            witness_results.append({'status': 'unavailable'})
    return {'status': 'fixture-recovered', 'root': str(target), 'job': directory.name,
            'productStatus': product_status, 'historicalWitnesses': witness_results, 'productionReady': False}


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit('Supply one synthetic checkpoint job directory')
    try:
        folder = Path(sys.argv[1])
        if len(sys.argv) == 3:
            import experimental_checkpoint_scheduler as scheduler
            result = scheduler.run(folder, sys.argv[2], lambda: run_job(folder))
        else:
            result = run_job(folder)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'status': 'pending', 'detail': str(error)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)

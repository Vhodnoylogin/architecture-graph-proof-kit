"""Run a product test and pin its output to the clean source revision."""
from hashlib import file_digest, sha256
import json
import os
import re
from pathlib import Path, PureWindowsPath
import subprocess
import tempfile
from uuid import uuid4

from local_execution import require_local_execution
from resource_manager import Resources, run as managed_run


def _write_new(path, receipt):
    """Publish a complete receipt without replacing another run's evidence."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.test-receipt-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write((content + '\n').encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _stable(checkout, commit):
    return (checkout.head() == commit and checkout.clean() and not _hidden_paths(checkout)
            and checkout.head() == commit)


def _hidden_paths(checkout):
    # -v lowercases tags for assume-unchanged entries. S is the skip-worktree tag.
    entries = checkout.run('ls-files', '-v', '-z').stdout.split(b'\0')
    return any(entry[:1] == b'S' or entry[:1].islower() for entry in entries)


def _local_lfs_object(checkout, name, destination):
    pointer = destination.read_bytes().replace(b'\r\n', b'\n')
    match = re.fullmatch(rb'version https://git-lfs.github.com/spec/v1\noid sha256:([a-f0-9]{64})\nsize (0|[1-9][0-9]{0,19})\n?', pointer)
    if match is None:
        raise ValueError(f'Unsupported or malformed local Git LFS pointer: {name}')
    oid, size = match[1].decode('ascii'), int(match[2])
    common = Path(checkout.run('rev-parse', '--path-format=absolute', '--git-common-dir').stdout.decode('utf8').strip())
    for source in (common / 'lfs/objects' / oid[:2] / oid[2:4] / oid, checkout.path / name):
        if source.resolve() != source or not source.is_file() or source.stat().st_size != size:
            continue
        copied, content = 0, sha256()
        with source.open('rb') as stream, destination.open('wb') as output:
            while chunk := stream.read(min(1024 * 1024, size - copied + 1)):
                copied += len(chunk)
                if copied > size:
                    break
                content.update(chunk)
                output.write(chunk)
        if copied == size and content.hexdigest() == oid:
            return oid
    raise ValueError(f'The exact local Git LFS object is missing or corrupt for {name} ({oid})')


def _snapshot(checkout, commit, target, *, reject_python_bytecode=False, reject_lfs_pointers=False,
              materialize_local_lfs=False):
    entries = checkout.run('ls-tree', '-rz', '--full-tree', commit).stdout.split(b'\0')[:-1]
    objects = []
    paths = {}
    for entry in entries:
        metadata, raw_name = entry.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        name = raw_name.decode('utf-8')
        if reject_python_bytecode and name.casefold().endswith(('.pyc', '.pyo')):
            raise ValueError('The W2 fixture cannot run a snapshot containing Python bytecode caches')
        parts = name.split('/')
        if (kind != b'blob' or mode not in (b'100644', b'100755') or any(
                part in ('', '.', '..') or part.casefold() == '.git' or part.endswith((' ', '.'))
                or PureWindowsPath(part).is_reserved() or any(c in part for c in '\\:*?"<>|')
                for part in parts)):
            raise ValueError(f'Unsupported path in the exact check tree: {name}')
        for count in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:count])
            if paths.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError(f'Case-colliding path in the exact check tree: {name}')
        objects.append((name, mode, oid))

    command = ['git', '--no-replace-objects', '-C', str(checkout.path), 'cat-file', '--batch']
    hashes = {}
    environment = {**os.environ, 'GIT_NO_LAZY_FETCH': '1'} if materialize_local_lfs else None
    with subprocess.Popen(command, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        try:
            for name, mode, oid in objects:
                process.stdin.write(oid + b'\n')
                process.stdin.flush()
                header = process.stdout.readline().split()
                if len(header) != 3 or header[:2] != [oid, b'blob']:
                    raise ValueError(f'Git did not return the exact blob for {name}')
                size = remaining = int(header[2])
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                digest = sha256()
                prefix = b''
                with path.open('xb') as output:
                    while remaining:
                        data = process.stdout.read(min(remaining, 1024 * 1024))
                        if not data:
                            raise ValueError(f'Incomplete Git blob for {name}')
                        if (reject_lfs_pointers or materialize_local_lfs) and len(prefix) < 64:
                            prefix = (prefix + data)[:64]
                            if (prefix.startswith(b'version https://git-lfs.github.com/spec/v1')
                                    and (not materialize_local_lfs or size > 1024)):
                                raise ValueError(f'W2 fixture cannot run an unmaterialized Git LFS pointer: {name}')
                        output.write(data)
                        digest.update(data)
                        remaining -= len(data)
                if process.stdout.read(1) != b'\n':
                    raise ValueError(f'Invalid Git blob framing for {name}')
                if mode == b'100755':
                    path.chmod(0o755)
                if materialize_local_lfs and prefix.startswith(b'version https://git-lfs.github.com/spec/v1'):
                    hashes[name] = _local_lfs_object(checkout, name, path)
                else:
                    hashes[name] = digest.hexdigest()
        except BaseException:
            # A failed write can leave cat-file blocked on its full stdout pipe.
            # Stop only the child this snapshot created before Popen.__exit__ waits.
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            raise
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            status = process.wait(timeout=15)
        except subprocess.TimeoutExpired as error:
            process.kill()
            process.wait(timeout=5)
            raise ValueError('Git timed out materializing the exact product inputs') from error
        if status:
            raise ValueError('Git could not materialize the exact product inputs')
    return hashes


def _recorded_path(logs_root, run_id):
    if not isinstance(run_id, str) or len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id):
        raise ValueError('Invalid managed product check run ID')
    return Path(logs_root) / run_id / 'runner.json'


def verify_local_receipt(logs_root, raw, *, stage, project, product):
    """Check a proposed receipt against the local runner's independently written copy."""
    from dependency_graph import parse

    receipt = parse(raw)
    if (not isinstance(receipt, dict) or receipt.get('version') not in (2, 3) or receipt.get('stage') != stage
            or (receipt['version'] == 3 and stage != 'test')
            or receipt.get('project') != project or receipt.get('product') != product):
        raise ValueError(f'Use a managed {stage} receipt from this project and product')
    recorded = _recorded_path(logs_root, receipt.get('run'))
    if not recorded.is_file() or recorded.read_bytes() != raw:
        raise ValueError(f'Managed {stage} receipt was not issued by this local runner')
    return receipt


def _scratch_parent(checkout):
    resolved = checkout.path.resolve()
    candidates = [Path(tempfile.gettempdir()).resolve()]
    profile = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else None
    if profile:
        fallback = Path(profile) / 'Temp'
        if fallback.is_absolute() and fallback.is_dir():
            candidates.append(fallback.resolve())
    locations = [candidate for candidate in candidates if not candidate.is_relative_to(resolved)]
    if not locations:
        raise ValueError('Use a host temporary directory outside the product checkout')
    return min(locations, key=lambda path: len(str(path)))


def _filesystem_path(path):
    """Use long-path Win32 file APIs for the trusted absolute scratch path."""
    if os.name != 'nt':
        return path
    native = str(path)
    if native.startswith('\\\\?\\'):
        return path
    if native.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + native[2:])
    return Path('\\\\?\\' + native)


def execute_snapshot(checkout, commit, folder, command, *, timeout, project_id, resources, transform=None,
                     stage='test', verify_authorization=None, reject_python_bytecode=False,
                     reject_lfs_pointers=False, materialize_local_lfs=False):
    """Run a native command against an isolated exact tree, optionally with a recorded control edit."""
    require_local_execution()
    if not _stable(checkout, commit):
        raise ValueError('The product checkout changed before the exact check')
    folder.mkdir(parents=True, exist_ok=True)
    stdout, stderr = folder / 'stdout.log', folder / 'stderr.log'

    def verify_before_launch():
        if not _stable(checkout, commit):
            raise ValueError('The product checkout changed while the test waited for resources')
        if verify_authorization is not None:
            verify_authorization()

    try:
        # The journal's full path plus the run ID and source names can exceed the path
        # limit of Windows tools. Keep only the durable logs in that directory.
        scratch_parent = _scratch_parent(checkout)
        with tempfile.TemporaryDirectory(prefix='agpk-', dir=_filesystem_path(scratch_parent)) as directory:
            snapshot = Path(directory)
            working_directory = scratch_parent / snapshot.name
            hashes = _snapshot(checkout, commit, snapshot, reject_python_bytecode=reject_python_bytecode,
                               reject_lfs_pointers=reject_lfs_pointers, materialize_local_lfs=materialize_local_lfs)
            if transform is not None:
                modified = transform(snapshot)
                if modified not in hashes or (snapshot / modified).is_symlink():
                    raise ValueError('The failing control must replace one regular tracked file')
                changed = _digest(snapshot / modified)
                if changed == hashes[modified]:
                    raise ValueError('The failing control did not change the tested implementation')
                hashes[modified] = changed
            environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
            for variable in ['PYTHONPATH', *checkout.text('rev-parse', '--local-env-vars').splitlines()]:
                environment.pop(variable, None)
            if os.name == 'nt':
                environment.update(TMP=str(working_directory), TEMP=str(working_directory))
            with stdout.open('wb') as output, stderr.open('wb') as errors:
                process = managed_run(f'product-{stage}', command, cwd=working_directory, env=environment,
                                      stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=errors, timeout=timeout, check=False, shell=False, project_id=project_id,
                                      resources=resources or Resources(ram_mib=1024), prelaunch=verify_before_launch)
            if any(not (snapshot / name).is_file() or (snapshot / name).is_symlink()
                   or _digest(snapshot / name) != digest for name, digest in hashes.items()):
                raise ValueError(f'The exact check tree changed during the test. Raw logs: {folder}')
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'Product test exceeded {timeout} seconds. Raw logs: {folder}') from error
    if not _stable(checkout, commit):
        raise ValueError(f'Product checkout changed during the test. Raw logs: {folder}')
    if verify_authorization is not None:
        verify_authorization()

    return {'exitCode': process.returncode, 'stdoutSha256': _digest(stdout), 'stderrSha256': _digest(stderr),
            'stdout': str(stdout), 'stderr': str(stderr), 'resourceTicket': process.resource_ticket,
            'command': list(command)}


def run(checkout, command, receipt_path, logs_root, *, timeout=600, project_id=None, resources=None,
        product=None, stage='test', after_tests=None, verified=None, expected_commit=None,
        verify_authorization=None, reject_python_bytecode=False, reject_lfs_pointers=False,
        materialize_local_lfs=False):
    require_local_execution()
    if (verified is None and (not isinstance(command, (list, tuple)) or not command or not command[0]
            or any(not isinstance(arg, str) or '\0' in arg for arg in command))):
        raise ValueError('Provide a test executable and its argument list')
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('The product test timeout must be positive seconds')

    source = Path(checkout.path).resolve()
    if any(str(source).casefold().replace('\\', '/') in arg.casefold().replace('\\', '/') for arg in (command or ())):
        raise ValueError('Use paths relative to the exact check tree for product files')
    if stage not in {'test', 'acceptance'} or (stage == 'acceptance' and not after_tests):
        raise ValueError('Product acceptance requires an earlier passing implementation test')
    receipt_path = Path(receipt_path)
    logs_root = Path(logs_root).resolve()
    if receipt_path.resolve().is_relative_to(source) or logs_root.is_relative_to(source):
        raise ValueError('Keep test evidence and raw logs outside the product checkout')
    if receipt_path.exists() or receipt_path.is_symlink():
        raise FileExistsError(f'Product test receipt already exists: {receipt_path}')

    commit = expected_commit or checkout.head()
    if not _stable(checkout, commit):
        raise ValueError('Run the product test from the exact clean implementation checkout without hidden tracked paths')
    logs_root.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    folder = logs_root / run_id
    folder.mkdir()
    efficacy = None
    if verified is not None:
        if command or stage != 'test':
            raise ValueError('A graph-verified test runs the bound assertion without a supplied command')
        execution, efficacy = verified(checkout, commit, folder, execute_snapshot=execute_snapshot, timeout=timeout,
                                       project_id=project_id, resources=resources)
    else:
        execution = execute_snapshot(checkout, commit, folder, command, timeout=timeout, project_id=project_id,
                                     resources=resources, stage=stage, verify_authorization=verify_authorization,
                                     reject_python_bytecode=reject_python_bytecode,
                                     reject_lfs_pointers=reject_lfs_pointers, materialize_local_lfs=materialize_local_lfs)
    receipt = {'version': 3 if efficacy is not None else 2, 'commit': commit,
               **{key: execution[key] for key in ('command', 'exitCode', 'stdoutSha256', 'stderrSha256')},
               'project': project_id, 'product': product, 'run': run_id, 'stage': stage,
               'afterTests': after_tests or {}}
    if efficacy is not None:
        receipt['verifiedTest'] = efficacy
    _write_new(_recorded_path(logs_root, run_id), receipt)
    _write_new(receipt_path, receipt)
    return {'receipt': receipt, **{key: execution[key] for key in ('stdout', 'stderr', 'resourceTicket')}}

"""Run a product test and pin its output to the clean source revision."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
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


def _snapshot(checkout, commit, target):
    entries = checkout.run('ls-tree', '-rz', '--full-tree', commit).stdout.split(b'\0')[:-1]
    objects = []
    paths = {}
    for entry in entries:
        metadata, raw_name = entry.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        name = raw_name.decode('utf-8')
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
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        try:
            for name, mode, oid in objects:
                process.stdin.write(oid + b'\n')
                process.stdin.flush()
                header = process.stdout.readline().split()
                if len(header) != 3 or header[:2] != [oid, b'blob']:
                    raise ValueError(f'Git did not return the exact blob for {name}')
                remaining = int(header[2])
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                digest = sha256()
                with path.open('xb') as output:
                    while remaining:
                        data = process.stdout.read(min(remaining, 1024 * 1024))
                        if not data:
                            raise ValueError(f'Incomplete Git blob for {name}')
                        output.write(data)
                        digest.update(data)
                        remaining -= len(data)
                if process.stdout.read(1) != b'\n':
                    raise ValueError(f'Invalid Git blob framing for {name}')
                if mode == b'100755':
                    path.chmod(0o755)
                hashes[name] = digest.hexdigest()
        finally:
            process.stdin.close()
            if process.wait(timeout=15):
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


def execute_snapshot(checkout, commit, folder, command, *, timeout, project_id, resources, transform=None,
                     stage='test'):
    """Run a native command against an isolated exact tree, optionally with a recorded control edit."""
    require_local_execution()
    if not _stable(checkout, commit):
        raise ValueError('The product checkout changed before the exact check')
    folder.mkdir(parents=True, exist_ok=True)
    stdout, stderr = folder / 'stdout.log', folder / 'stderr.log'
    snapshot = folder / 'source'
    snapshot.mkdir()

    def verify_before_launch():
        if not _stable(checkout, commit):
            raise ValueError('The product checkout changed while the test waited for resources')

    try:
        hashes = _snapshot(checkout, commit, snapshot)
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
        with stdout.open('wb') as output, stderr.open('wb') as errors:
            process = managed_run(f'product-{stage}', command, cwd=snapshot, env=environment,
                                  stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=errors, timeout=timeout, check=False, shell=False, project_id=project_id,
                                  resources=resources or Resources(ram_mib=1024), prelaunch=verify_before_launch)
        if any(not (snapshot / name).is_file() or (snapshot / name).is_symlink()
               or _digest(snapshot / name) != digest for name, digest in hashes.items()):
            raise ValueError(f'The exact check tree changed during the test. Raw logs: {folder}')
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'Product test exceeded {timeout} seconds. Raw logs: {folder}') from error
    finally:
        shutil.rmtree(snapshot)
    if not _stable(checkout, commit):
        raise ValueError(f'Product checkout changed during the test. Raw logs: {folder}')

    return {'exitCode': process.returncode, 'stdoutSha256': _digest(stdout), 'stderrSha256': _digest(stderr),
            'stdout': str(stdout), 'stderr': str(stderr), 'resourceTicket': process.resource_ticket,
            'command': list(command)}


def run(checkout, command, receipt_path, logs_root, *, timeout=600, project_id=None, resources=None,
        product=None, stage='test', after_tests=None, verified=None, expected_commit=None):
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
                                     resources=resources, stage=stage)
    receipt = {'version': 3 if efficacy is not None else 2, 'commit': commit,
               **{key: execution[key] for key in ('command', 'exitCode', 'stdoutSha256', 'stderrSha256')},
               'project': project_id, 'product': product, 'run': run_id, 'stage': stage,
               'afterTests': after_tests or {}}
    if efficacy is not None:
        receipt['verifiedTest'] = efficacy
    _write_new(_recorded_path(logs_root, run_id), receipt)
    _write_new(receipt_path, receipt)
    return {'receipt': receipt, **{key: execution[key] for key in ('stdout', 'stderr', 'resourceTicket')}}

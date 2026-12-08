"""Run a product test and pin its output to the clean source revision."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import tempfile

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


def run(checkout, command, receipt_path, logs_root, *, timeout=600, project_id=None, resources=None):
    require_local_execution()
    if (not isinstance(command, (list, tuple)) or not command or not command[0]
            or any(not isinstance(arg, str) or '\0' in arg for arg in command)):
        raise ValueError('Provide a test executable and its argument list')
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('The product test timeout must be positive seconds')

    source = Path(checkout.path).resolve()
    receipt_path = Path(receipt_path)
    logs_root = Path(logs_root).resolve()
    if receipt_path.resolve().is_relative_to(source) or logs_root.is_relative_to(source):
        raise ValueError('Keep test evidence and raw logs outside the product checkout')
    if receipt_path.exists() or receipt_path.is_symlink():
        raise FileExistsError(f'Product test receipt already exists: {receipt_path}')

    commit = checkout.head()
    if not _stable(checkout, commit):
        raise ValueError('Run the product test from the exact clean implementation checkout without hidden tracked paths')
    logs_root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='test-', dir=logs_root))
    stdout, stderr = folder / 'stdout.log', folder / 'stderr.log'

    def verify_before_launch():
        if not _stable(checkout, commit):
            raise ValueError('The product checkout changed while the test waited for resources')

    try:
        with stdout.open('wb') as output, stderr.open('wb') as errors:
            process = managed_run('product-test', command, cwd=source, stdin=subprocess.DEVNULL, stdout=output,
                                  stderr=errors, timeout=timeout, check=False, shell=False, project_id=project_id,
                                  resources=resources or Resources(ram_mib=1024), prelaunch=verify_before_launch)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'Product test exceeded {timeout} seconds. Raw logs: {folder}') from error
    if not _stable(checkout, commit):
        raise ValueError(f'Product checkout changed during the test. Raw logs: {folder}')

    receipt = {'version': 1, 'commit': commit, 'command': list(command), 'exitCode': process.returncode,
               'stdoutSha256': _digest(stdout), 'stderrSha256': _digest(stderr)}
    _write_new(receipt_path, receipt)
    return {'receipt': receipt, 'stdout': str(stdout), 'stderr': str(stderr),
            'resourceTicket': process.resource_ticket}

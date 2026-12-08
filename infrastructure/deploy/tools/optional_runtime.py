"""Machine-local routing for optional compute workers. Storage stays on the host."""
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile

from resource_manager import run as managed_run


TOOLS = Path(__file__).resolve().parent
MAX_FRAME = 2 * 1024 * 1024
WORKER_NAME = re.compile(r'[a-zA-Z_][a-zA-Z0-9_]*\.py')


@dataclass(frozen=True)
class Runtime:
    python: str
    distro: str | None = None

    @property
    def platform(self):
        return 'wsl' if self.distro else 'native'


def configured(tool):
    path = os.environ.get('AI_TOOL_RUNTIME_CONFIG')
    if path == 'off':
        return None
    source = Path(path) if path else Path.home() / '.ai-project-meta/tool-runtimes.json'
    try:
        with source.open('rb') as stream:
            raw = stream.read(8193)
    except FileNotFoundError:
        if path:
            raise ValueError('The configured tool runtime file is missing') from None
        return None
    if len(raw) > 8192:
        raise ValueError('Tool runtime configuration exceeds 8 KiB')
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_fields)
    if (not isinstance(data, dict) or set(data) - {'version', 'z3', 'hyperon'}
            or type(data.get('version')) is not int or data['version'] != 1):
        raise ValueError('Expected version 1 of the tool runtime configuration')
    binding = data.get(tool)
    if binding is None:
        return None
    if (not isinstance(binding, dict) or binding.keys() not in ({'python'}, {'python', 'distribution'})
            or not isinstance(binding.get('python'), str) or len(binding['python']) > 1024
            or any(ord(char) < 32 for char in binding['python'])):
        raise ValueError(f'Invalid runtime binding for {tool}')
    python = binding['python']
    if 'distribution' not in binding:
        if not Path(python).is_absolute():
            raise ValueError(f'Expected an absolute native interpreter path for {tool}')
        return Runtime(python)
    distro = binding['distribution']
    guest = PurePosixPath(python)
    if (not isinstance(distro, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', distro)
            or not re.fullmatch(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', python)
            or '..' in guest.parts
            or guest.parts[1] in {'mnt', 'tmp', 'run', 'proc', 'dev', 'sys', 'media'}):
        raise ValueError(f'Expected a named WSL distribution and an absolute guest interpreter for {tool}')
    return Runtime(python, distro)


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f'Duplicate runtime configuration field: {key}')
        fields[key] = value
    return fields


def run_worker(worker, request, *, runtime, timeout, args=(), name='worker.py', dependencies=None, tool='formal-worker'):
    """Run approved host source bytes with a bounded request and transient guest files."""
    files = {**(dependencies or {}), name: worker}
    if any(not WORKER_NAME.fullmatch(filename) for filename in files):
        raise ValueError('Invalid worker file name')
    if len(request) + sum(map(len, files.values())) > MAX_FRAME:
        raise ValueError('Worker input exceeds the byte limit')
    if runtime.distro is None:
        with tempfile.TemporaryDirectory(prefix='ai-project-worker-') as temporary:
            directory = Path(temporary)
            for filename, source in files.items():
                (directory / filename).write_bytes(source)
            command = [runtime.python, '-I', '-B', '-X', 'utf8', str(directory / name), *args]
            return managed_run(tool, command, cwd=directory, input=request, capture_output=True, timeout=timeout)
    if os.name != 'nt' or (wsl := shutil.which('wsl.exe')) is None:
        raise FileNotFoundError('WSL is unavailable on this host')
    # A fixed bootstrap receives bytes on stdin so the worker gets no Windows path, repo or DB handle.
    frame = json.dumps({
        'entry': name, 'args': args, 'timeout': timeout,
        'files': {filename: base64.b64encode(source).decode('ascii') for filename, source in files.items()},
        'request': base64.b64encode(request).decode('ascii'),
    }).encode('ascii')
    launcher = base64.b64encode(GUEST_BOOTSTRAP).decode('ascii')
    code = f"exec(__import__('base64').b64decode('{launcher}'))"
    command = [wsl, '--distribution', runtime.distro, '--cd', '/tmp', '--exec', runtime.python,
               '-I', '-B', '-X', 'utf8', '-c', code]
    result = managed_run(tool, command, input=frame, capture_output=True, timeout=timeout)
    if result.returncode == 124:
        raise subprocess.TimeoutExpired(command[0], timeout)
    if result.returncode == 125:
        raise OSError('WSL worker requires temporary storage on tmpfs')
    if result.returncode:
        # wsl.exe launcher error codes vary with the WSL and Windows versions.
        raise OSError('The configured WSL distribution or interpreter could not start')
    if result.stderr.startswith(b'ai-project-worker:'):
        marker, _, stderr = result.stderr.partition(b'\n')
        return subprocess.CompletedProcess(command[0], int(marker.split(b':')[-1]), result.stdout, stderr)
    return result


GUEST_BOOTSTRAP = b"""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile

for temporary in ('/tmp', '/dev/shm'):
    if not Path(temporary).is_dir():
        continue
    mount = subprocess.run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE', '-T', temporary],
                           capture_output=True, timeout=1)
    if mount.returncode == 0 and mount.stdout.strip() == b'tmpfs':
        break
else:
    sys.exit(125)
raw = sys.stdin.buffer.read(3 * 1024 * 1024 + 1)
if len(raw) > 3 * 1024 * 1024:
    sys.exit(125)
packet = json.loads(raw)
with tempfile.TemporaryDirectory(prefix='ai-project-worker-', dir=temporary) as scratch:
    directory = Path(scratch)
    for name, source in packet['files'].items():
        (directory / name).write_bytes(base64.b64decode(source, validate=True))
    argv = [sys.executable, '-I', '-B', '-X', 'utf8', str(directory / packet['entry']), *packet['args']]
    try:
        result = subprocess.run(argv, input=base64.b64decode(packet['request'], validate=True),
                                cwd=directory, capture_output=True, timeout=packet['timeout'],
                                env={'HOME': scratch, 'TMPDIR': scratch, 'PATH': '/usr/bin:/bin',
                                     'LANG': 'C.UTF-8', 'XDG_CACHE_HOME': scratch, 'XDG_CONFIG_HOME': scratch})
    except subprocess.TimeoutExpired:
        sys.exit(124)
    sys.stdout.buffer.write(result.stdout)
    if result.returncode:
        sys.stderr.buffer.write(f'ai-project-worker:{result.returncode}\\n'.encode('ascii'))
    sys.stderr.buffer.write(result.stderr)
    sys.exit(0)
"""

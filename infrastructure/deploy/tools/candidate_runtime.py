"""Execute the fixed offline-check and ZIP procedures inside a private Linux namespace."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading

MAX_ZIP = 64 * 1024 * 1024
DEADLINE = 300


def _linux_path(path, prefix):
    if not prefix:
        return str(path)
    result = subprocess.run([*prefix, '/usr/bin/wslpath', '-a', path.as_posix()],
                            capture_output=True, check=True, timeout=15)
    return result.stdout.decode('utf8').strip()


def run(snapshot, phase, script, arguments):
    if os.name == 'nt':
        system = Path(os.environ['SystemRoot']) / 'System32/wsl.exe'
        prefix = [str(system), '--distribution', 'Ubuntu', '--exec']
    else:
        prefix = []
    args = [*prefix, '/usr/bin/timeout', '--kill-after=5', str(DEADLINE), '/usr/bin/bwrap',
            '--unshare-all', '--unshare-user', '--disable-userns', '--die-with-parent', '--new-session', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--dev', '/dev', '--proc', '/proc',
            '--size', str(256 * 1024 * 1024), '--tmpfs', '/work',
            '--size', str(64 * 1024 * 1024), '--tmpfs', '/tmp',
            '--ro-bind', _linux_path(snapshot, prefix), '/src',
            '--ro-bind', _linux_path(Path(__file__).resolve(), prefix), '/runner.py',
            '--setenv', 'PATH', '/usr/bin', '--setenv', 'HOME', '/tmp', '--setenv', 'LANG', 'C.UTF-8',
            '--setenv', 'PYTHONDONTWRITEBYTECODE', '1', '--chdir', '/src',
            '--', '/usr/bin/python3', '-I', '-B', '/runner.py', phase, script, *arguments]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        # Drain bounded output concurrently with a synchronous process wait.
        output = bytearray()
        def read_output():
            output.extend(proc.stdout.read(MAX_ZIP + 8193))
            if len(output) > MAX_ZIP + 8192:
                proc.kill()
        reader = threading.Thread(target=read_output,daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=DEADLINE + 25)
        finally:
            if proc.poll() is None:
                proc.kill()
            reader.join(timeout=10)
        if reader.is_alive() or len(output)>MAX_ZIP+8192:
            raise ValueError('Candidate output exceeds its bounded transport')
        data = bytes(output)
        if code:
            raise ValueError('The isolated candidate ' + phase + ' failed: '
                             + data[-1200:].decode('utf8', 'replace'))
    header, separator, payload = data.partition(b'\n')
    if not separator or len(header) > 8192:
        raise ValueError('Invalid candidate runtime response')
    info = json.loads(header)
    if info.get('phase') != phase or info.get('bytes') != len(payload) or len(payload) > MAX_ZIP:
        raise ValueError('Invalid candidate runtime output')
    return info, payload


def _guest(phase, script, arguments):
    import resource

    # Contain forks, memory, file sizes, CPU and writes inside the namespace.
    for kind, limit in [(resource.RLIMIT_AS, 1024**3), (resource.RLIMIT_FSIZE, MAX_ZIP),
                        (resource.RLIMIT_NPROC, 128), (resource.RLIMIT_CPU, DEADLINE)]:
        resource.setrlimit(kind, (limit, limit))
    src = Path('/src')
    work = Path('/work')
    output = work / 'output'
    output.mkdir()
    if phase == 'check':
        src = work / 'check'
        shutil.copytree('/src', src)
    elif phase == 'package':
        arguments = [*arguments, str(output)]
    else:
        raise ValueError('Unknown candidate phase')
    log = work / 'procedure.log'
    with log.open('wb') as stream:
        result = subprocess.run([sys.executable, '-B', str(src / script), *arguments],
                                cwd=src, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
    with log.open('rb') as stream:
        stream.seek(max(0, log.stat().st_size - 1200))
        tail = stream.read().decode('utf8', 'replace')
    if result.returncode:
        sys.stderr.write(tail)
        return 1
    info = {'phase': phase, 'bytes': 0, 'exitCode': 0, 'logTail': tail}
    raw = b''
    if phase == 'package':
        files = list(output.iterdir())
        if len(files) != 1 or not stat.S_ISREG(files[0].lstat().st_mode) or files[0].suffix.lower() != '.zip':
            raise ValueError('The selected packager must produce exactly one regular ZIP')
        with files[0].open('rb') as stream:
            raw = stream.read(MAX_ZIP + 1)
        if len(raw) > MAX_ZIP:
            raise ValueError('The packaged ZIP is too large')
        info.update(name=files[0].name, bytes=len(raw))
    sys.stdout.buffer.write(json.dumps(info, ensure_ascii=True).encode() + b'\n' + raw)
    return 0


if __name__ == '__main__':
    raise SystemExit(_guest(sys.argv[1], sys.argv[2], sys.argv[3:]))

"""Install optional, hash-pinned reasoning tools in isolated user-level environments."""
import argparse
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

from formal_runtime import REQUIREMENTS as Z3_REQUIREMENTS, interpreter
from save_lock import SaveLock
from storage_io import atomic_write


TOOLS = {
    'z3': (
        Z3_REQUIREMENTS,
        'z3-solver',
        'import z3; s = z3.Solver(); print(s.check()); s.add(False); print(s.check())',
        ['sat', 'unsat'],
    ),
    'hyperon': (
        Path(__file__).resolve().with_name('hyperon-requirements.txt'),
        'hyperon',
        'from hyperon import MeTTa; print(MeTTa().run("!(+ 2 3)"))',
        ['[[5]]'],
    ),
}


def package_version(lock, package):
    prefix = package + '=='
    return next(line.split()[0][len(prefix):] for line in lock.decode('ascii').splitlines()
                if line.startswith(prefix))


def smoke_test(python, package, version, program, expected):
    script = f'from importlib.metadata import version; print(version({package!r})); {program}'
    try:
        result = subprocess.run([str(python), '-I', '-B', '-c', script], capture_output=True,
                                text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.splitlines() == [version, *expected]


def require_direct(path):
    if path.resolve() != path:
        raise ValueError(f'Runtime path must not resolve through a symlink or junction: {path}')


def claim_environment(folder, ownership):
    require_direct(folder)
    require_direct(ownership)
    folder.mkdir(mode=0o700, exist_ok=True)
    stat = folder.stat()
    stamp = f'{stat.st_dev}:{stat.st_ino}\n'
    if ownership.is_file() and ownership.read_text(encoding='ascii') == stamp:
        return
    if any(folder.iterdir()):
        raise ValueError(f'Existing environment is unmanaged: {folder}. Choose a fresh --root.')
    atomic_write(ownership, stamp, encoding='ascii')


def install(tool, root, wheelhouse):
    requirements, package, program, expected = TOOLS[tool]
    lock = requirements.read_bytes()
    version = package_version(lock, package)
    digest = sha256(lock).hexdigest()
    folder = root / ('venv-' + tool)
    ready = folder / 'ready'
    python = interpreter(folder)
    require_direct(folder)
    require_direct(ready)
    claim_environment(folder, root / ('.venv-' + tool + '.owner'))
    if ready.is_file() and ready.read_bytes().strip() == digest.encode('ascii'):
        if smoke_test(python, package, version, program, expected):
            return {'python': str(python), 'version': version}

    if find_spec('ensurepip') is None:
        raise ValueError('Python needs venv and ensurepip support. Use an interpreter with those modules.')
    environment = {**os.environ, 'PIP_CONFIG_FILE': os.devnull}
    subprocess.run([sys.executable, '-I', '-m', 'venv', '--clear', str(folder)],
                   check=True, timeout=120, stdout=sys.stderr)
    index = (['--no-index', '--find-links', str(wheelhouse)] if wheelhouse else
             ['--index-url', 'https://pypi.org/simple'])
    command = [
        str(python), '-I', '-m', 'pip', '--isolated', 'install', '--require-hashes', '--no-deps',
        '--only-binary=:all:', '--no-cache-dir', '--disable-pip-version-check', '--no-input',
        '--retries', '1', '--timeout', '15', *index, '-r', str(requirements),
    ]
    subprocess.run(command, env=environment, check=True, timeout=150, stdout=sys.stderr)
    if not smoke_test(python, package, version, program, expected):
        raise ValueError(f'{package} {version} failed its isolated smoke test')
    atomic_write(ready, digest + '\n', encoding='ascii')
    return {'python': str(python), 'version': version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.home() / '.local/share/ai-project-meta/runtime',
                        help='Store the isolated environments under this directory')
    parser.add_argument('--tool', action='append', choices=TOOLS,
                        help='Install only this tool. Repeat to select both tools. Defaults to both.')
    parser.add_argument('--wheelhouse', type=Path, help='Use an existing wheel directory without network access')
    args = parser.parse_args()
    selection = tuple(dict.fromkeys(args.tool)) if args.tool else tuple(TOOLS)
    runtimes = {}
    try:
        if (platform.python_implementation() != 'CPython' or sys.version_info < (3, 12)
                or sys.platform not in {'win32', 'linux'} or platform.machine().lower() not in {'x86_64', 'amd64'}
                or sys.maxsize <= 2**32):
            raise ValueError('Optional runtimes require x86-64 Windows or Linux and CPython 3.12 or newer')
        if 'hyperon' in selection and sys.version_info[:2] != (3, 12):
            raise ValueError('Pinned Hyperon wheels require CPython 3.12. Select --tool z3 for newer interpreters.')
        wheelhouse = args.wheelhouse.expanduser().resolve(strict=True) if args.wheelhouse else None
        if wheelhouse is not None and not wheelhouse.is_dir():
            raise ValueError('Wheelhouse must be an existing directory')
        root = Path(os.path.abspath(args.root.expanduser()))
        require_direct(root)
        if root == Path(root.anchor):
            raise ValueError('Choose a user-level runtime directory')
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = root / 'optional-install.lock'
        require_direct(lock)
        require_direct(lock.with_name(lock.name + '.kernel'))
        with SaveLock(lock, report=False):
            for tool in selection:
                runtimes[tool] = install(tool, root, wheelhouse)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({'status': 'error', 'runtimes': runtimes, 'error': str(error)}))
        return 1
    print(json.dumps({'status': 'ready', 'runtimes': runtimes}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

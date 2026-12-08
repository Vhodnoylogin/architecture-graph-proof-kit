"""Install one hash-pinned Z3 runtime for AGPK clients on this workstation account."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from formal_runtime import (REQUIREMENTS, environment, installation_at, interpreter, lock_digest, package_version,
                            shared_environment)
from optional_runtime import configured, run_worker
from resource_manager import run as managed_run
from save_lock import SaveLock
from storage_io import atomic_write


SMOKE = (
    b'from importlib.metadata import version; import z3; '
    b'print(version("z3-solver")); solver = z3.Solver(); print(solver.check())'
)


def smoke_test(python):
    try:
        process = managed_run('z3-smoke', [python, '-I', '-c', SMOKE.decode('ascii')], check=False, capture_output=True,
                                 text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return process.returncode == 0 and process.stdout.splitlines() == [package_version(), 'sat']


def install(wheelhouse):
    folder = shared_environment()
    python = interpreter(folder)
    with SaveLock(folder.parent / 'install.lock', report=False):
        if installation_at(folder) and smoke_test(python):
            return python
        if (legacy := installation_at(environment())) and smoke_test(legacy):
            return legacy
        (folder / 'ready').unlink(missing_ok=True)
        managed_run('z3-provision', [sys.executable, '-I', '-m', 'venv', '--clear', str(folder)],
                    check=True, timeout=120)
        index = (['--no-index', '--find-links', str(wheelhouse)] if wheelhouse else
                 ['--index-url', 'https://pypi.org/simple'])
        command = [
            python, '-I', '-m', 'pip', '--isolated', 'install', '--require-hashes', '--no-deps',
            '--only-binary=:all:', '--force-reinstall', '--disable-pip-version-check', '--no-input',
            '--retries', '1', '--timeout', '15', *index, '-r', str(REQUIREMENTS),
        ]
        managed_run('z3-provision', command, env={**os.environ, 'PIP_CONFIG_FILE': os.devnull},
                    check=True, timeout=150)
        if not smoke_test(python):
            raise ValueError('Pinned Z3 package failed its isolated smoke test')
        atomic_write(folder / 'ready', lock_digest() + '\n')
        return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheelhouse', type=Path, help='Install offline from a directory of pinned wheels')
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        parser.error('Python 3.12 or newer is required')
    try:
        if args.wheelhouse and not args.wheelhouse.is_dir():
            raise ValueError('Wheelhouse must be an existing directory')
        binding = configured('z3')
        if binding is not None:
            if args.wheelhouse:
                raise ValueError('Install a configured shared runtime with install-optional-runtimes.py in its own environment')
            result = run_worker(SMOKE, b'', runtime=binding, timeout=10)
            if result.returncode or result.stdout.decode('ascii').splitlines() != [package_version(), 'sat']:
                raise ValueError('Repair the configured shared Z3 with install-optional-runtimes.py')
            python = binding.python
        else:
            python = install(args.wheelhouse.resolve() if args.wheelhouse else None)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'Formal solver installation failed: {error}', file=sys.stderr)
        return 1
    print(f'Z3 {package_version()} is available through {python}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

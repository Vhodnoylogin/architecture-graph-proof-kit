"""Locate the machine-local binding or project-local installation of pinned Z3."""
from hashlib import sha256
import os
from pathlib import Path

from local_execution import require_local_execution
from optional_runtime import Runtime, configured

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
REQUIREMENTS = TOOLS / 'formal-requirements.txt'


def package_version():
    return next(line.split()[0].split('==')[1] for line in REQUIREMENTS.read_text(
        encoding='utf-8').splitlines() if line.startswith('z3-solver=='))


def lock_digest():
    return sha256(REQUIREMENTS.read_bytes()).hexdigest()


def environment(repo=REPO):
    local = repo.parent / 'local'
    folder = local / 'formal-verification' / ('z3-' + lock_digest()[:16])
    if folder.resolve() != folder:
        raise ValueError('Formal solver environment must remain in the checkout parent local directory')
    return folder


def interpreter(folder):
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def installed(repo=REPO):
    folder = environment(repo)
    marker = folder / 'ready'
    python = interpreter(folder)
    try:
        ready = marker.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return python if ready == lock_digest() and python.is_file() else None


def solver(repo=REPO):
    require_local_execution()
    binding = configured('z3')
    if binding is not None:
        return binding
    python = installed(repo)
    return Runtime(str(python)) if python is not None else None

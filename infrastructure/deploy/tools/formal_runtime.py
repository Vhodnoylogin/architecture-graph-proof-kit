"""Locate the machine-local binding or project-local installation of pinned Z3."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys

from local_execution import require_local_execution
from optional_runtime import Runtime, configured
from resource_manager import host_state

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


def shared_environment():
    platform_pin = f'{sys.platform}-{platform.machine().lower()}-{sys.implementation.cache_tag}'
    return host_state() / 'toolchains' / 'z3' / platform_pin / lock_digest()


def interpreter(folder):
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def installation_at(folder):
    marker = folder / 'ready'
    python = interpreter(folder)
    try:
        ready = marker.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return python if ready == lock_digest() and python.is_file() else None


def _session_source_installation(repo):
    # Legacy project-local virtual environments retain their original installation path.
    # A managed product request can use the original only through its host-verified route.
    session = os.environ.get('AGPK_CHAT_ID')
    if not session or repo.name != 'journal' or repo.parent.parent.name != 'agpk-session-workspaces':
        return None
    intent = repo.parent / 'intent.json'
    if not intent.is_file() or intent.is_symlink() or intent.resolve() != intent or intent.stat().st_size > 65536:
        return None
    entry = json.loads(intent.read_bytes())
    if (not isinstance(entry, dict) or entry.get('session') != session or not isinstance(entry.get('project'), str)
            or not isinstance(entry.get('source'), str)):
        return None
    source = Path(entry['source'])
    if not source.is_absolute() or source.parent != repo.parent.parent.parent or source.resolve() != source:
        return None
    from experimental_session_router import resolve
    route = resolve(source, entry['project'], session)
    if not route or Path(route['journal']) != repo:
        return None
    return installation_at(environment(source))


def installed(repo=REPO):
    repo = Path(repo)
    return installation_at(environment(repo)) or installation_at(shared_environment()) or _session_source_installation(repo)


def solver(repo=REPO):
    require_local_execution()
    binding = configured('z3')
    if binding is not None:
        return binding
    python = installed(repo)
    return Runtime(str(python)) if python is not None else None

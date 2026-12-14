"""Resolve explicit project operations from a journal's installed extension release."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from zipfile import BadZipFile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_runtime as packages
from layout import project_relative
from storage_io import atomic_write

UNKNOWN = 'AGPK project result unknown. Check status before retrying.'
NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,95}')


@dataclass(frozen=True)
class Operation:
    pin: str
    route: str
    timeout: int


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('Duplicate project adapter declaration')
    return values


def _bundle(repo, project):
    """Capture just the adapter from the same archive handle used for verification."""
    root = Path(repo).resolve()
    prefix = project_relative(project) + '/tools/agpk/'
    if not packages.local_state(root).is_file():
        raise ValueError('No project adapter installed for this journal')
    directory, local = packages.state_release_dir(root)
    pins = packages.package_pins(root, 'HEAD', project)
    if len(pins) != 2 or pins != local.get('pins'):
        raise ValueError('Install the extension pinned by this project before calling it')
    pin = pins[1]
    files = {}
    with packages.package(pin, directory) as (archive, members):
        for name, item in members.items():
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix):]
            if '/' in relative:
                continue
            path = packages.destination(root, name)
            if packages.file_digest(path) != item['sha256']:
                raise ValueError('The installed project adapter differs from its pin')
            files[relative] = archive.read(name)
    manifest = json.loads(files.get('adapter.json', b'{}'), object_pairs_hook=_unique)
    if (not isinstance(manifest, dict) or set(manifest) != {'version', 'projectId', 'operations', 'procedures'}
            or type(manifest['version']) is not int or manifest['version'] != 1
            or manifest['projectId'] != project or not isinstance(manifest['operations'], dict)
            or not isinstance(manifest['procedures'], dict)):
        raise ValueError('Expected the project adapter v1 manifest for this project')
    return pin, manifest, files


def read(repo, project):
    try:
        return _bundle(repo, project)
    except (BadZipFile, KeyError, TypeError, AttributeError, OSError, RuntimeError) as error:
        raise ValueError('Cannot verify this project adapter: ' + str(error)) from error


def operation(repo, project, request):
    from product_bootstrap import core_operation

    name = request[0]
    if core_operation(name):
        raise ValueError('A project operation cannot replace a core operation')
    pin, manifest, files = read(repo, project)
    rule = manifest['operations'].get(name)
    if (not NAME.fullmatch(name) or 'adapter.py' not in files or not isinstance(rule, dict)
            or set(rule) - {'route', 'timeout', 'bindingArity'}
            or rule.get('route') not in ('source', 'bound', 'checked', 'full')
            or type(rule.get('timeout')) is not int or not 1 <= rule['timeout'] <= 600):
        raise ValueError('Use an operation declared in this project adapter')
    route = rule['route']
    if 'bindingArity' in rule:
        arity = rule['bindingArity']
        if type(arity) is not int or arity < 3 or route != 'full':
            raise ValueError('Invalid legacy product request shape')
        if len(request) == arity:
            route = 'bound'
    return Operation(pin['sha256'], route, rule['timeout'])


def _receipt(repo, project, session, request, spec, outcome, output):
    """Preserve compatibility with existing project replies and their domain receipts."""
    from uuid import uuid4

    record = {'version': 1, 'projectId': project, 'operation': request[0], 'extensionSha256': spec.pin,
              'sessionSha256': sha256(session.encode()).hexdigest(), 'outcome': outcome,
              'requestSha256': sha256(json.dumps(request, separators=(',', ':')).encode()).hexdigest(),
              'responseSha256': sha256(output.encode()).hexdigest()}
    folder = Path(repo).parent / 'local/project-operations' / project
    atomic_write(folder / (uuid4().hex + '.json'), packages.encode(record))


def dispatch(repo, project, session, request):
    """Resolve once from the source journal. Never downgrade a private operation."""
    if not isinstance(session, str) or not session or re.search(r'[\ud800-\udfff]', session):
        raise ValueError('An explicit project request needs a session')
    selected = operation(repo, project, request)
    if selected.route != 'source':
        import experimental_session_router as router

        resolve = router.resolve_binding if selected.route == 'bound' else router.resolve
        route = resolve(repo, project, session)
        if not route:
            raise ValueError('This project operation requires a bound workspace. Use AGPK ["session-status"].')
        repo = Path(route['journal'])
        if selected.route == 'full':
            import experimental_partial_lfs
            experimental_partial_lfs.require_scope(repo, project, route['checkout'], [], unknown_dependencies=True)
        if operation(repo, project, request) != selected:
            raise ValueError('The selected project adapter changed before dispatch')
    output, outcome = UNKNOWN, 'unknown'
    try:
        with TemporaryDirectory(prefix='project-adapter-') as directory:
            data = {'repo': str(repo), 'project': project, 'session': session, 'request': request,
                    'directory': directory, 'pin': selected.pin}
            output, outcome = _run_worker(data, selected.timeout)
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
        pass
    try:
        _receipt(repo, project, session, request, selected, outcome, output)
    except (OSError, UnicodeError):
        # A missing receipt cannot establish whether an effect has occurred.
        return UNKNOWN
    return output


def _run_worker(data, timeout):
    # On Windows subprocess.run drains captured pipes even after killing the
    # worker. A descendant holding either handle would defeat the deadline.
    with TemporaryFile() as payload, TemporaryFile() as response:
        payload.write(json.dumps(data).encode())
        payload.seek(0)
        result = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve())],
                                stdin=payload, stdout=response, stderr=subprocess.DEVNULL,
                                timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode != 0:
            return UNKNOWN, 'unknown'
        response.seek(0)
        raw = response.read(65537)
    if len(raw) <= 65536:
        reply = json.loads(raw)
        if (isinstance(reply, dict) and reply.get('outcome') in ('returned', 'rejected', 'unknown')
                and isinstance(reply.get('output'), str) and len(reply['output']) <= 60000):
            # JSON escapes can carry an unpaired surrogate. Reject it here,
            # before the result is hashed or handed to the client.
            reply['output'].encode('utf-8')
            return reply['output'], reply['outcome']
    return UNKNOWN, 'unknown'


def _prepare_worker(data):
    import importlib.util

    import product_bootstrap

    repo, project, request = Path(data['repo']), data['project'], data['request']
    if product_bootstrap.core_operation(request[0]):
        raise ValueError('Reserved core operation')
    pin, manifest, files = read(repo, project)
    if pin['sha256'] != data['pin'] or request[0] not in manifest['operations']:
        raise ValueError('Project adapter changed before execution')
    folder = Path(data['directory'])
    for name, content in files.items():
        with (folder / name).open('xb') as stream:
            stream.write(content)
    # Only this one-shot process imports extension code. The core takes precedence.
    sys.path.append(str(folder))
    spec = importlib.util.spec_from_file_location('agpk_project_operations', folder / 'adapter.py')
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter, repo, project, request


if __name__ == '__main__':
    payload = json.load(sys.stdin.buffer)
    try:
        module, journal, pid, args = _prepare_worker(payload)
    except (ValueError, OSError) as error:
        print(json.dumps({'outcome': 'rejected', 'output': 'AGPK request rejected: ' + str(error)}))
    else:
        try:
            result = module.execute(journal, pid, payload['session'], args)
        except (ValueError, OSError) as error:
            print(json.dumps({'outcome': 'unknown', 'output': UNKNOWN + ' ' + str(error)}))
        else:
            print(json.dumps({'outcome': 'returned', 'output': result}))

"""Publish immutable derived graphs using a per-project compare-and-swap pointer."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile

import dependency_graph as graph
from save_lock import SaveLock
from durable_file import durable_replace as _replace, flush_directory as _flush_directory


def encode(value):
    return (graph.compact(value) + '\n').encode('utf-8')


def _direct(path):
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError('Use a direct graph store path')
    return path


def _write(path, raw):
    _direct(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _flush_directory(path.parent.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.graph-', delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        _replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _generation_id(value):
    if not isinstance(value, str) or not graph.DIGEST.fullmatch(value):
        raise ValueError('Use the full SHA-256 generation identifier')
    return value


def _read(path, max_bytes):
    if max_bytes is None:
        return path.read_bytes()
    with path.open('rb') as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError('Published graph exceeds the automatic context read limit')
    return raw


class Store:
    def __init__(self, directory, project):
        if not graph.ID.fullmatch(project):
            raise ValueError('Invalid project identifier')
        self.root = _direct(Path(directory).absolute())
        self.project = project

    def _file(self, identifier):
        return _direct(self.root / 'generations' / (_generation_id(identifier) + '.json'))

    def _check(self, value):
        if value.get('version') != 1 or value.get('project') != self.project:
            raise ValueError('This graph generation belongs to a different project or version')
        revision = value.get('journalCommit')
        if not isinstance(revision, str) or not graph.COMMIT.fullmatch(revision):
            raise ValueError('The generation requires a full journal commit')

    def put(self, value):
        self._check(value)
        raw = encode(value)
        identifier = sha256(raw).hexdigest()
        dest = self._file(identifier)
        if dest.exists():
            if dest.read_bytes() != raw:
                raise ValueError('Stored graph generation failed its digest check')
        else:
            _write(dest, raw)
        return identifier

    def get(self, identifier, *, max_bytes=None):
        raw = _read(self._file(identifier), max_bytes)
        if sha256(raw).hexdigest() != identifier:
            raise ValueError('Stored graph generation failed its digest check')
        value = graph.parse(raw)
        self._check(value)
        return value

    def _pointer(self, *, max_bytes=None):
        path = _direct(self.root / 'current.json')
        if not path.exists():
            return {'version': 1, 'project': self.project, 'generation': None, 'previous': None,
                    'activated': []}
        state = graph.parse(_read(path, max_bytes))
        if (state.get('version') != 1 or state.get('project') != self.project
                or not isinstance(state.get('activated'), list)
                or state.get('generation') not in state['activated']):
            raise ValueError('Invalid project graph publication record')
        for identifier in state['activated']:
            _generation_id(identifier)
        return state

    def current(self, *, max_bytes=None):
        return self._pointer(max_bytes=max_bytes)['generation']

    def switch(self, identifier, expected, journal, *, rollback=False):
        if expected is not None:
            _generation_id(expected)
        obj = self.get(identifier)
        with SaveLock(self.root / 'publication.lock', report=False):
            state = self._pointer()
            current = state['generation']
            if expected != current:
                raise ValueError('The graph publication changed; read current and retry')
            if rollback:
                if identifier not in state['activated']:
                    raise ValueError('Rollback requires a previously activated generation')
            elif journal_head(journal) != obj['journalCommit']:
                raise ValueError('The journal advanced after the graph was built')
            if current == identifier:
                return state
            history = state['activated']
            state = {**state, 'generation': identifier, 'previous': current,
                     'activated': history if identifier in history else [*history, identifier]}
            _write(self.root / 'current.json', encode(state))
            return state


def journal_head(journal):
    result = subprocess.run(['git', '--no-replace-objects', '-C', str(journal), 'rev-parse',
                             '--verify', 'HEAD^{commit}'], check=True, capture_output=True, timeout=15,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                            env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    return result.stdout.decode('ascii').strip()

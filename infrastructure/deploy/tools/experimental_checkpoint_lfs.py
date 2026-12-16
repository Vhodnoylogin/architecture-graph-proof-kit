"""Offline fixture capture of LFS bytes for an exact committed product tree."""
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import subprocess
from threading import Thread


_POINTER = re.compile(rb'\Aversion https://git-lfs.github.com/spec/v1\n(?:ext-[^\n]+\n)*oid sha256:([a-f0-9]{64})\nsize ([0-9]+)\n?\Z')


from contextvars import ContextVar
from contextlib import contextmanager

_migration = ContextVar('migration_git', default=None)


@contextmanager
def migration_profile(enabled=True):
    token = _migration.set(enabled)
    try:
        yield
    finally:
        _migration.reset(token)


def status_options(repo):
    """Rebuild only normalisation settings, never inherit executable filters."""
    if not _migration.get():
        return []
    clean = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    clean.update(GIT_ALLOW_PROTOCOL='file', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
    output = subprocess.run(['git','-C',str(repo),'config','--null','--list'],
                            check=True,env=clean,capture_output=True,timeout=10,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
    cfg = {}
    for pair in output.split(bytes([0])):
        key,_,value = pair.partition(bytes([10]))
        if key.startswith((b'filter.',b'core.autocrlf',b'core.eol',b'lfs.extension.')):
            cfg[key.decode()] = value.decode()
    args = ['-c','core.fsmonitor=false','-c','core.longpaths=true']
    valid = {'core.autocrlf':{'true','false','input'},'core.eol':{'lf','crlf','native'},
             'filter.lfs.clean':{'git-lfs clean -- %f'},'filter.lfs.process':{'git-lfs filter-process'},
             'filter.lfs.smudge':{'git-lfs smudge -- %f'},'filter.lfs.required':{'true','false'}}
    for k,v in cfg.items():
        if v not in valid.get(k,()):
            raise ValueError('Unsupported offline Git profile: '+k+' in '+str(repo))
        if k.startswith('core.'):
            args.extend(['-c',k+'='+v])
    if 'filter.lfs.clean' not in cfg and 'filter.lfs.process' not in cfg:
        def query(*params,data=None):
            return subprocess.run(['git','-C',str(repo),*params],env=_env(),input=data,
                                  check=True,capture_output=True,timeout=30,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout
        attrs = query('check-attr','--stdin','-z','filter',data=query('ls-files','-z'))
        if b'lfs' in attrs.split(bytes([0]))[2::3]:
            raise ValueError('Missing LFS clean profile for tracked files in '+str(repo))
    if 'filter.lfs.clean' in cfg or 'filter.lfs.process' in cfg:
        import sys,shlex
        # Compare hydrated bytes without running Git LFS or modifying its cache.
        helper = ' '.join(shlex.quote(Path(p).as_posix()) for p in (sys.executable,))
        helper += ' -I -B '+shlex.quote(Path(__file__).resolve().as_posix())+' --pointer'
        if subprocess.run(['git','-C',str(repo),'config','--get','filter.lfs.process'],
                          env=_env(),capture_output=True,timeout=10,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).returncode!=1:
            raise ValueError('Remove checkout-local LFS process override before offline inspection')
        args.extend(['-c','filter.lfs.required=true',
                     '-c','filter.lfs.clean='+helper])
    elif 'filter.lfs.required' in cfg or 'filter.lfs.smudge' in cfg:
        raise ValueError('Incomplete LFS clean profile in '+str(repo))
    return args


def _env():
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
    return env


def _git(repo, *args, data=None):
    return subprocess.run(['git', '-c', 'core.longpaths=true', '--no-replace-objects', '-C', str(repo), *args],
                          env=_env(), input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=True, timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def _bounded_git(repo, *args, maximum, allow_not_found=False, timeout=120):
    """Stream bounded Git output; timeout or overflow affects this worker only."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    options = status_options(repo) if ('status' in args or 'diff' in args) and '--' not in args else []
    process = subprocess.Popen(['git', *options, '-c', 'core.longpaths=true', '--no-replace-objects', '--literal-pathspecs',
                                '-C', str(repo), *args], env=_env(), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
    data = bytearray(); state = {'overflow': False, 'error': None}
    def read():
        try:
            while True:
                chunk = process.stdout.read(65536)
                if not chunk: break
                if len(data) + len(chunk) > maximum:
                    state['overflow'] = True
                    try: process.kill()
                    except OSError: pass
                    break
                data.extend(chunk)
        except (OSError, ValueError) as error:
            state['error'] = error
    reader = Thread(target=read, daemon=True); reader.start()
    try:
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=5)
            raise ValueError('The offline product scan timed out') from None
    finally:
        reader.join(timeout=2)
        if not reader.is_alive(): process.stdout.close()
    if reader.is_alive():
        raise ValueError('The offline product scan output did not close')
    if state['overflow']:
        raise ValueError('The offline product scan exceeds its output limit')
    if state['error'] or (code != 0 and not (allow_not_found and code == 1)):
        raise ValueError('The offline product scan failed')
    return bytes(data)


def _digest(path):
    result = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            result.update(chunk)
    return result.hexdigest()


def _pointers(repo, commit, *, allow_crlf=False):
    tree = _bounded_git(repo, 'ls-tree', '-rlz', commit, maximum=32_000_000)
    entries = []
    for entry in tree.split(b'\0'):
        if not entry:
            continue
        head, name = entry.split(b'\t', 1)
        mode, kind, oid, size = head.split()
        if mode == b'160000':
            raise ValueError('Product submodule content is not included in this checkpoint')
        if mode not in (b'100644', b'100755') or kind != b'blob':
            continue
        if int(size) <= 1024:
            entries.append((oid, name.decode('utf8'), int(size)))
    if len(entries) > 20000 or sum(x[2]+128 for x in entries) > 64_000_000:
        raise ValueError('The product tree exceeds the bounded offline LFS scan')
    data = _git(repo, 'cat-file', '--batch', data=b''.join(oid+b'\n' for oid, _, _ in entries))
    offset = 0; pointers = []
    for oid, name, expected in entries:
        end = data.find(b'\n', offset)
        if end < 0:
            raise ValueError('The product blob scan is incomplete')
        header = data[offset:end].split(); offset = end+1
        if len(header) != 3 or header[0] != oid or header[1] != b'blob' or int(header[2]) != expected:
            raise ValueError('The product blob scan returned an unexpected object')
        raw = data[offset:offset+expected]; offset += expected
        if data[offset:offset+1] != b'\n':
            raise ValueError('The product blob scan is truncated')
        offset += 1
        if raw.startswith(b'version https://git-lfs.github.com/spec/v1'):
            candidate=raw.replace(b'\r\n',b'\n') if allow_crlf else raw
            match = _POINTER.fullmatch(candidate)
            if not match:
                raise ValueError('The product contains a malformed LFS pointer')
            path = PurePosixPath(name)
            if name != path.as_posix() or any(p in {'.', '..', '.git'} for p in path.parts) or ':' in name or '\\' in name:
                raise ValueError('An LFS path cannot be safely restored')
            pointers.append({'path': name, 'oid': match[1].decode('ascii'), 'size': int(match[2]),
                             'pointerSha256': sha256(raw).hexdigest()})
    if offset != len(data):
        raise ValueError('The product blob scan has unexpected extra output')
    found = _bounded_git(repo, 'grep', '-G', '-a', '-l', '-z', '--no-color', '--no-ext-grep', '--no-textconv',
                         '-e', '^version https://git-lfs.github.com/spec/v1', commit, '--',
                         maximum=8_000_000, allow_not_found=True)
    prefix = commit.encode('utf8') + b':'
    matches = set()
    for raw_name in filter(None, found.split(b'\0')):
        if not raw_name.startswith(prefix):
            raise ValueError('The offline LFS scan returned an unexpected revision')
        matches.add(raw_name[len(prefix):].decode('utf8'))
    if matches != {item['path'] for item in pointers}:
        raise ValueError('A potential LFS pointer is oversized or malformed')
    return pointers


def capture(repo, commit, destination):
    """Copy only hash-verified local objects; never fetch from a remote."""
    repo, destination = Path(repo), Path(destination)
    pointers = _pointers(repo, commit)
    common = Path(_git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode('utf8').strip())
    destination.mkdir()
    missing = []
    for item in pointers:
        oid, size = item['oid'], item['size']; out = destination/oid
        if out.exists():
            if out.stat().st_size == size and _digest(out) == oid:
                continue
            raise ValueError('An archived LFS object has conflicting content')
        choices = [common/'lfs/objects'/oid[:2]/oid[2:4]/oid, repo/Path(item['path'])]
        source = None
        for candidate in choices:
            if (candidate.is_file() and not candidate.is_symlink() and candidate.resolve() == candidate
                    and candidate.stat().st_size == size and _digest(candidate) == oid):
                source = candidate; break
        if source is None:
            missing.append(oid); continue
        shutil.copyfile(source, out)
        if out.stat().st_size != size or _digest(out) != oid:
            raise ValueError('A local LFS object changed during checkpoint capture')
    missing = [oid for oid in set(missing) if not (destination/oid).is_file()]
    return {'version': 1, 'pointers': pointers, 'missing': sorted(missing)}


def materialize(repo, commit, source, descriptor):
    """Materialize only a fresh recovered product; report missing bytes first."""
    repo, source = Path(repo), Path(source)
    if (not isinstance(descriptor, dict) or set(descriptor) != {'version', 'pointers', 'missing'}
            or descriptor['version'] != 1 or descriptor['pointers'] != _pointers(repo, commit)
            or not isinstance(descriptor['missing'], list)):
        raise ValueError('The saved LFS descriptor does not match the product tree')
    absent = []
    for item in descriptor['pointers']:
        path = source/item['oid']
        if (not path.is_file() or path.is_symlink() or path.resolve() != path
                or path.stat().st_size != item['size'] or _digest(path) != item['oid']):
            absent.append(item['oid'])
    if absent:
        return {'status': 'unavailable-lfs', 'missing': sorted(set(absent))}
    for item in descriptor['pointers']:
        path = repo/Path(item['path'])
        if (path.is_symlink() or not path.is_file() or path.resolve() != path
                or not path.resolve().is_relative_to(repo.resolve())):
            raise ValueError('An LFS checkout path is unavailable or redirected')
        if path.stat().st_size == item['size'] and _digest(path) == item['oid']:
            continue
        if _digest(path) != item['pointerSha256']:
            raise ValueError('An LFS checkout file differs from its committed pointer')
        temporary = path.parent/('.lfs-' + secrets.token_hex(8) + '.tmp')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as out, (source/item['oid']).open('rb') as inp:
                shutil.copyfileobj(inp, out); out.flush(); os.fsync(out.fileno())
            if temporary.stat().st_size != item['size'] or _digest(temporary) != item['oid']:
                raise ValueError('An archived LFS object changed during recovery')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return {'status': 'materialized', 'objects': len({item['oid'] for item in descriptor['pointers']})}


if __name__ == '__main__':
    import sys
    if sys.argv[1:]!=['--pointer']:
        raise SystemExit(2)
    block = sys.stdin.buffer.read(65536)
    if not block or _POINTER.fullmatch(block):
        sys.stdout.buffer.write(block)
    else:
        digest = sha256()
        size = 0
        while block:
            size += len(block)
            digest.update(block)
            block = sys.stdin.buffer.read(65536)
        sys.stdout.buffer.write(('version https://git-lfs.github.com/spec/v1\n'
                                 'oid sha256:'+digest.hexdigest()+'\nsize '+str(size)+'\n').encode())

"""File evidence and conservative, task-scoped retention. Never follow links."""
import os
from pathlib import Path
import stat
import time

from resource_manager import singleton
from workspace_layout import child, digest, direct, read, write


PERSISTENT = {'source','asset','knowledge','requirement','decision','test','proof','observation',
              'shared-tool','product-tool','dependency','package','recovery'}
TRANSIENT = {'build','cache','diagnostic','temporary'}
CATEGORIES = PERSISTENT | TRANSIENT | {'unknown'}


def stamp(path):
    s = direct(path).lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not s.st_ino:
        raise ValueError('Not an exclusive regular file: ' + str(path))
    return [s.st_dev,s.st_ino,getattr(s,"st_birthtime_ns",s.st_ctime_ns),s.st_mtime_ns,s.st_size,
            s.st_blocks * 512 if hasattr(s,'st_blocks') else None,digest(path)]


def folder_id(path):
    s = direct(path).lstat()
    if not stat.S_ISDIR(s.st_mode) or not s.st_ino:
        raise ValueError('Invalid managed directory')
    return [s.st_dev,s.st_ino]


def scan(root):
    """Unknown objects are retained. Git administration and nested mounts stop cleanup."""
    volume = folder_id(root)[0]
    def walk(directory):
        for entry in direct(directory).iterdir():
            if entry.name.lower() == '.git' or entry.is_mount() or direct(entry).stat().st_dev != volume:
                raise ValueError('Nested checkout or filesystem boundary')
            name = entry.relative_to(root).as_posix()
            if entry.is_dir():
                yield from walk(entry)
            else:
                yield name, stamp(entry)
    return dict(walk(root))


def discard(root, name, expected):
    target = child(root,name)
    if stamp(target) != expected:
        raise ValueError('Reclassify changed object')
    # The caller holds the task or cache writer lease. Pin the parent on POSIX.
    if os.name == 'posix':
        fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in target.relative_to(root).parts[:-1]:
                parent = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = parent
            s = os.stat(target.name, dir_fd=fd, follow_symlinks=False)
            if [s.st_dev,s.st_ino,getattr(s,"st_birthtime_ns",s.st_ctime_ns),s.st_mtime_ns,s.st_size] != expected[:5] or s.st_nlink != 1:
                raise ValueError('Object replaced')
            from hashlib import file_digest
            with os.fdopen(os.open(target.name,os.O_RDONLY | os.O_NOFOLLOW,dir_fd=fd),'rb') as f:
                if not os.path.samestat(s,os.fstat(f.fileno())) or file_digest(f,'sha256').hexdigest() != expected[-1]:
                    raise ValueError('Content changed under handle')
                if not os.path.samestat(s,os.stat(target.name,dir_fd=fd,follow_symlinks=False)):
                    raise ValueError('File was exchanged')
                os.unlink(target.name, dir_fd=fd)
            os.fsync(fd)
        finally:
            os.close(fd)
    elif os.name == 'nt':
        _windows_delete(target,expected)
    else:
        raise ValueError('Keep data on unsupported filesystem')


def _windows_delete(target, expected):
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt
    dll = c.WinDLL('kernel32', use_last_error=True)
    create = dll.CreateFileW
    create.argtypes = [w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE]
    create.restype = w.HANDLE
    # Exclusive delete handle, OPEN_EXISTING | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(target),0x80010000,0,None,3,0x00200000,None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle,os.O_RDONLY | os.O_BINARY)
    except BaseException:
        dll.CloseHandle(w.HANDLE(handle))
        raise
    with os.fdopen(fd,'rb') as stream:
        from hashlib import file_digest
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or
                [s.st_dev,s.st_ino,getattr(s,"st_birthtime_ns",s.st_ctime_ns),s.st_mtime_ns,s.st_size] != expected[:5] or
                file_digest(stream,'sha256').hexdigest() != expected[-1]):
            raise ValueError('Object replaced under handle')
        direct(target.parent)
        flag = w.BOOL(1)
        if not dll.SetFileInformationByHandle(w.HANDLE(handle),4,c.byref(flag),c.sizeof(flag)):
            raise c.WinError(c.get_last_error())


def cache_lease(layout):
    from hashlib import sha256
    return singleton('cache-' + sha256(str(folder_id(layout.paths['cache'])).encode()).hexdigest())


def trim_cache(layout, register=None, *, apply=False, protected=()):
    """Only explicitly renewable objects in this dedicated shared cache are candidates."""
    with cache_lease(layout):
        index = child(layout.paths['state'],'cache.json')
        root = layout.paths['cache']
        records = read(index) if index.exists() else {}
        if register:
            path = child(root,register['path'])
            if not register.get('recipe') or not register.get('owner') or not register.get('task'):
                raise ValueError('Need exact source recipe, task and owner')
            records[register['path']] = dict(register,stamp=stamp(path),used=time.time())
            write(index, records)
        files = scan(root)
        used = sum(v[4] for v in files.values())
        limit = layout.manifest['cacheBytes']
        selected = []
        for name, item in sorted(records.items(),key=lambda pair:pair[1]['used']):
            if used <= limit:
                break
            if name not in protected and files.get(name) == item['stamp']:
                selected.append(name)
                used -= files[name][4]
        if apply:
            if selected:
                from federated_graph import local_store
                store = local_store(layout.paths['journal'],layout.project,layout.paths.get('graph'))
                gen = store.current()
                if not gen:
                    raise ValueError('Refresh graph before cache eviction')
                import json
                from workspace_layout import git
                snap = store.get(gen)
                if snap['journalCommit']!=git(layout.paths['journal'],'rev-parse','HEAD'):
                    raise ValueError('Refresh graph before cache eviction')
                refs = json.dumps(snap['graph'],ensure_ascii=False).replace(chr(92),'/').lower()
                selected = [name for name in selected if records[name]['stamp'][-1] not in refs
                            and (root/name).as_posix().lower() not in refs]
                used = sum(v[4] for name,v in files.items() if name not in selected)
            for name in selected:
                discard(root,name,records[name]['stamp'])
                del records[name]
            write(index, records)
            from uuid import uuid4
            write(child(layout.paths['state'],'evictions/'+uuid4().hex+'.json'),
                  dict(removed=selected,remainingBytes=used,at=time.time()))
        return dict(selected=selected,projectedBytes=used,overLimit=used > limit,applied=apply)


def release_view(releases, keep=3, protected=()):
    """Input is oldest first. Produce a projection only, never delete historical Git data."""
    if type(keep) is not int or keep < 1:
        raise ValueError('Keep at least one release')
    protected = set(protected)
    if len({r['release'] for r in releases}) != len(releases):
        raise ValueError('Duplicate release identifier')
    all_facts = [item for r in releases for item in r['facts']]
    protected.update(item['id'] for item in all_facts if item.get('activeProof') or item.get('openIssue'))
    dependencies = {}
    for item in all_facts:
        dependencies.setdefault(item['id'],set()).update(item['dependencies'])
    pending = list(protected)
    while pending:
        new = dependencies.get(pending.pop(),set()) - protected
        pending.extend(new)
        protected.update(new)
    result = []
    for i, release in enumerate(releases):
        entries = []
        for item in release['facts']:
            required = {'id','conclusion','origin','versions','requirements','dependencies','limits',
                        'sha256','status','availability'}
            if not required <= item.keys():
                raise ValueError('Incomplete historical evidence record')
            fold = (i < len(releases)-keep and item['id'] not in protected
                    and not item.get('openIssue') and not item.get('activeProof'))
            fact = {k:item[k] for k in required} if fold else dict(item)
            fact['folded'] = fold
            fact['recheck'] = item['availability'] != 'available'
            entries.append(fact)
        result.append(dict(release=release['release'],facts=entries))
    return result

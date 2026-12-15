"""File evidence and conservative, task-scoped retention. Never follow links."""
import os
import json
from pathlib import Path
import stat
import time

from contextlib import contextmanager
from resource_manager import host_state
from workspace_layout import child, digest, direct, read, write


PERSISTENT = {'source','asset','knowledge','requirement','decision','test','proof','observation',
              'shared-tool','product-tool','dependency','package','recovery'}
TRANSIENT = {'build','cache','diagnostic','temporary'}
CATEGORIES = PERSISTENT | TRANSIENT | {'unknown','media'}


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


def cache_lease(layout, *, exclusive=False):
    """Kernel releases the lease even after a crash. Independent readers can coexist."""
    from hashlib import sha256
    name = sha256(str(folder_id(layout.paths['cache'])).encode()).hexdigest()
    return _host_lease('cache',name,exclusive)


def route_lease(project, *, exclusive=False):
    from hashlib import sha256
    return _host_lease('route',sha256(project.encode()).hexdigest(),exclusive)


@contextmanager
def _host_lease(kind,name,exclusive):
    root = direct(host_state())
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with child(root,kind+'-'+name+'.lock').open('a+b') as lock:
        if os.name == 'nt':
            import ctypes as c
            from ctypes import wintypes as w
            import msvcrt

            class Overlapped(c.Structure):
                _fields_ = [('internal',c.c_size_t),('high',c.c_size_t),
                            ('offset',w.DWORD),('offsetHigh',w.DWORD),('event',w.HANDLE)]

            kernel = c.WinDLL('kernel32',use_last_error=True)
            handle = w.HANDLE(msvcrt.get_osfhandle(lock.fileno()))
            position = Overlapped()
            # FAIL_IMMEDIATELY and optionally EXCLUSIVE_LOCK, first byte only.
            if not kernel.LockFileEx(handle,3 if exclusive else 1,0,1,0,c.byref(position)):
                error = c.get_last_error()
                if error == 33:
                    raise BlockingIOError(kind.title()+' busy. Retry after active operations finish')
                raise c.WinError(error)
            try:
                yield
            finally:
                if not kernel.UnlockFileEx(handle,0,1,0,c.byref(position)):
                    raise c.WinError(c.get_last_error())
        else:
            import fcntl
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            fcntl.flock(lock.fileno(), mode | fcntl.LOCK_NB)
            yield


def reference_index(graph):
    """Collect exact path suffixes and SHA-256 tokens from graph values once."""
    import re
    refs = set()
    def add(candidate):
        candidate = candidate.replace(chr(92),'/').casefold().rstrip('/')
        if candidate:
            refs.add(candidate)
            for pos,ch in enumerate(candidate):
                if ch == '/':
                    refs.add(candidate[pos+1:])
    def visit(value):
        if isinstance(value,str):
            for token in re.findall(r'[0-9a-fA-F]{64}',value):
                refs.add(token.lower())
            if len(value)<4096:
                add(value)
            for token in re.findall(r"[^\s,;<>\[\](){}]+",value):
                if len(token)<4096:
                    add(token.strip(chr(34)+chr(39)+'.'))
        elif isinstance(value,dict):
            for k,v in value.items():
                visit(k)
                visit(v)
        elif isinstance(value,list):
            for item in value:
                visit(item)
    visit(graph)
    return refs,json.dumps(graph,ensure_ascii=False).casefold().replace(chr(92)*2,'/')


def referenced(refs,root,name,digest):
    refs,full = refs
    path = (root/name).as_posix().casefold()
    return (digest in refs or path in full or root.as_posix().casefold() in full
            or name.casefold() in refs or Path(name).name.casefold() in refs
            or (len(name)>3 and name.casefold() in full))


def trim_cache(layout, register=None, *, apply=False, protected=()):
    """Only explicitly renewable objects in this dedicated shared cache are candidates."""
    from federated_graph import local_store
    from save_lock import SaveLock
    store = local_store(layout.paths['journal'],layout.project,layout.paths.get('graph'))
    if not store.current():
        raise ValueError('Refresh the graph before managing cache')
    with cache_lease(layout,exclusive=True), SaveLock(store.root/'publication.lock', report=False):
        index = child(layout.paths['state'],'cache.json')
        root = layout.paths['cache']
        records = read(index) if index.exists() else {}
        from host_resources import process_identity
        for metadata in direct(layout.paths['state']/'tasks').glob('*.json'):
            task = read(metadata)
            if task['phase']=='done':
                continue
            if any(v['role']=='cache' for v in task['resources'].values()):
                raise BlockingIOError('Cache is reserved by a task')
            for proc in task['processes']:
                token = process_identity(proc['pid'])
                if token and (token in ('?',proc['start']) or proc['start'] in ('?',None)):
                    raise BlockingIOError('Active process uses cache')
        if register:
            path = child(root,register['path'])
            if not register.get('recipe') or not register.get('owner') or not register.get('task'):
                raise ValueError('Need exact source recipe, task and owner')
            records[register['path']] = dict(register,stamp=stamp(path),used=time.time())
            if apply:
                write(index, records)
        files = scan(root)
        used = sum(v[4] for v in files.values())
        limit = layout.manifest['cacheBytes']
        refs = set()
        if used > limit:
            from workspace_layout import git
            snap = store.get(store.current())
            if snap['journalCommit']!=git(layout.paths['journal'],'rev-parse','HEAD'):
                raise ValueError('Refresh graph before cache eviction')
            if git(layout.paths['journal'],'status','--porcelain','--','projects/'+layout.project+'/index'):
                raise ValueError('Save changed graph inputs before cache eviction')
            refs = reference_index(snap['graph'])
        protected = {x.casefold() for x in protected}
        selected = []
        for name, item in sorted(records.items(),key=lambda pair:pair[1]['used']):
            if used <= limit:
                break
            if (name.casefold() not in protected and files.get(name) == item['stamp']
                    and not referenced(refs,root,name,item['stamp'][-1])):
                selected.append(name)
                used -= files[name][4]
        intent = child(layout.paths['state'],'cache-intent.json')
        old = read(intent) if intent.exists() else None
        if old and old['phase']=='cleaning':
            # Reconcile an interrupted eviction without retrying a name that
            # has since changed owners or silently counting missing bytes.
            for name,expected in old['files'].items():
                if name not in files:
                    records.pop(name,None)
                elif files[name] != expected:
                    raise ValueError('Changed cache object: preserve and reclassify')
            if apply:
                old['phase']='interrupted'
                old['unconfirmed']=[k for k in old['files'] if k not in files and k not in old['removed']]
                write(child(layout.paths['state'],'evictions/'+old['id']+'.json'),old)
                write(index,records)
                write(intent,old)
        if apply:
            from uuid import uuid4
            import shutil
            before = shutil.disk_usage(root).free
            receipt = dict(id=uuid4().hex,phase='cleaning',files={k:files[k] for k in selected},
                           removed=[],started=time.time())
            write(intent,receipt)
            for name in selected:
                discard(root,name,records[name]['stamp'])
                del records[name]
                receipt['removed'].append(name)
                if len(receipt['removed']) % 256 == 0:
                    write(intent,receipt)
            write(index, records)
            receipt.update(phase='done',remainingBytes=used,finished=time.time(),
                           freeBytesDelta=shutil.disk_usage(root).free-before)
            write(child(layout.paths['state'],'evictions/'+receipt['id']+'.json'),receipt)
            write(intent,receipt)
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
            fact['recheck'] = bool(item.get('recheck')) or item['availability'] != 'available'
            entries.append(fact)
        result.append(dict(release=release['release'],facts=entries))
    return result


def grouped_history(releases, keep=3, protected=()):
    """Group older facts by stable entity. Never infer a stronger group verdict."""
    view = release_view(releases,keep,protected)
    groups = {}
    for release in view:
        visible = []
        for fact in release['facts']:
            if not fact['folded']:
                visible.append(fact)
                continue
            group = groups.setdefault(fact['id'],dict(id=fact['id'],history=[],recheck=False))
            group['history'].append(dict(release=release['release'],fact=fact))
            group['recheck'] |= fact['recheck']
        release['facts'] = visible
    return dict(releases=view,groups=list(groups.values()))

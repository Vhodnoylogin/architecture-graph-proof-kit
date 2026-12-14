"""Bounded read-only view of the original checkout for one isolated session."""
from hashlib import sha256
from importlib import import_module
import os
from pathlib import Path,PurePosixPath
import subprocess

import cycle_supervisor as supervisor


def _relative(name):
    if not isinstance(name,str) or not name or '\\' in name or ':' in name or any(ord(c)<32 for c in name):
        raise ValueError('Use a direct checkout-relative non-hidden path')
    path=PurePosixPath(name)
    if (path.is_absolute() or path.as_posix()!=name or any(part in {'.','..'} or part.startswith('.')
            or part.casefold() in {'local','credentials','node_modules'} for part in path.parts)):
        raise ValueError('Use a direct checkout-relative non-hidden path')
    return name


def _identity(route):
    gate=import_module('product-gate')
    class SafeCheckout(gate.Checkout):
        def run(self,*args,check=True):return _git(self,*args,check=check)
    checkout=SafeCheckout(route['sourceCheckout'])
    gate.require_binding(checkout,Path(route['source']),route['project'],route['product'])
    if checkout.head()!=route['productCommit']:
        raise ValueError('The original product baseline changed; inspect the new revision separately')
    return checkout


def _git(checkout,*args,check=True):
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_TERMINAL_PROMPT='0',
               GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_LFS_SKIP_SMUDGE='1')
    return subprocess.run(['git','--no-replace-objects','--no-optional-locks','--literal-pathspecs',
        '-c','core.fsmonitor=false','-c','core.attributesfile='+os.devnull,
        '-C',str(checkout.path),*args],
        capture_output=True,check=check,timeout=30,env=env,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def status(route, *, cursor='', limit=100, expected=None):
    if not isinstance(cursor,str) or len(cursor)>1024 or type(limit) is not int or not 1<=limit<=100:
        raise ValueError('Use a bounded status page cursor and limit')
    checkout=_identity(route)
    filters=_git(checkout,'config','--includes','--get-regexp',r'^filter\..*\.(clean|smudge|process)$',check=False)
    if filters.returncode!=1:
        raise ValueError('Source status cannot safely run with external Git filters; read a known file directly')
    args=('status','--porcelain=v1','-z','--untracked-files=all','--ignore-submodules=all','--no-renames')
    first=_git(checkout,*args).stdout
    if len(first)>16_000_000:raise ValueError('Source status exceeds the supported snapshot size')
    if _git(checkout,*args).stdout!=first:raise ValueError('Source status changed while being read; retry')
    _identity(route)
    digest=sha256(first).hexdigest()
    if cursor and expected!=digest:raise ValueError('The status snapshot changed; restart pagination')
    items=[];omitted=0
    for record in first.split(b'\0'):
        if not record:continue
        text=record.decode('utf8','strict')
        if len(text)<4 or text[2]!=' ':raise ValueError('Unexpected Git status output')
        try:name=_relative(text[3:].replace('\\','/'))
        except ValueError:
            omitted+=1
            continue
        items.append({'path':name,'status':text[:2]})
    items.sort(key=lambda item:item['path'])
    page=[item for item in items if item['path']>cursor][:limit+1]
    more=len(page)>limit;page=page[:limit]
    return {'entries':page,'nextCursor':page[-1]['path'] if more else None,'complete':not more,
            'snapshotSha256':digest,'omittedHiddenOrUnsafe':omitted,'scope':'non-hidden product files'}


def read(route,name,*,offset=0,limit=12000,expected=None):
    name=_relative(name)
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=12000:
        raise ValueError('Use a bounded source file offset and limit')
    checkout=_identity(route);path=checkout.path/Path(*PurePosixPath(name).parts)
    if path.resolve()!=path or path.is_symlink() or not path.is_file():
        raise ValueError('The original product file is unavailable or indirect')
    before=path.stat(follow_symlinks=False)
    if before.st_size>2_000_000:raise ValueError('The source file exceeds the supported read size')
    flags=os.O_RDONLY | getattr(os,'O_BINARY',0) | getattr(os,'O_NOFOLLOW',0)
    with os.fdopen(os.open(path,flags),'rb') as stream:
        opened=os.fstat(stream.fileno());raw=stream.read(2_000_001)
    after=path.stat(follow_symlinks=False)
    identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    if identity(before)!=identity(opened) or identity(opened)!=identity(after):
        raise ValueError('The original product file changed while being read; retry')
    _identity(route)
    if raw.startswith(b'version https://git-lfs.github.com/spec/v1'):
        raise ValueError('The original product file is an unmaterialized Git LFS pointer')
    digest=sha256(raw).hexdigest()
    if offset and expected!=digest:raise ValueError('The source file changed; restart pagination')
    try:text=raw.decode('utf8')
    except UnicodeDecodeError:return {'path':name,'kind':'binary','bytes':len(raw),'sha256':digest}
    if offset>len(text):raise ValueError('The source file offset exceeds its length')
    end=min(offset+limit,len(text))
    return {'path':name,'kind':'text','sha256':digest,'offset':offset,'text':text[offset:end],
            'nextOffset':end if end<len(text) else None,'complete':end==len(text)}

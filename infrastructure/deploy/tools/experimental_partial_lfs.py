"""Fixture-only scoped LFS readiness; this is not a sandbox or live admission."""
import json
from pathlib import Path, PurePosixPath
import re

import cycle_supervisor as supervisor
import experimental_checkpoint_lfs as lfs
from storage_io import atomic_write


def enabled(repo,project):
    flag=Path(supervisor._path(repo)).parent/'local/agpk-experiments/session-partial-lfs.json'
    try:
        return (flag.is_file() and not flag.is_symlink() and flag.resolve()==flag
                and json.loads(flag.read_bytes())=={'version':1,'project':project,'mode':'synthetic-partial-lfs'})
    except (OSError,ValueError):return False


def _marker(repo):
    return Path(supervisor._path(repo)).parent/'local/agpk-experiments/lfs-readiness.json'


def record(repo,project,checkout,inventory):
    """Bind the scanner's exact committed tree to this session checkout."""
    repo=Path(supervisor._path(repo));checkout=Path(supervisor._path(checkout))
    if not enabled(repo,project):raise ValueError('Partial LFS fixture is disabled')
    head=lfs._git(checkout,'rev-parse','--verify','HEAD').decode('ascii').strip()
    pointers=lfs._pointers(checkout,head,allow_crlf=True)
    if (not isinstance(inventory,dict) or inventory.get('commit')!=head or inventory.get('pointers')!=pointers
            or lfs._git(checkout,'rev-parse','--verify','HEAD').decode('ascii').strip()!=head):
        raise ValueError('The partial LFS inventory changed during preparation')
    marker=_marker(repo);marker.parent.mkdir(parents=True,exist_ok=True)
    if marker.is_symlink() or marker.resolve()!=marker:
        raise ValueError('The partial LFS inventory path is redirected')
    value={'version':1,'project':project,'checkout':str(checkout),'commit':head,'pointers':pointers}
    atomic_write(marker,json.dumps(value,ensure_ascii=False,sort_keys=True)+'\n')
    return status(repo,project,checkout)


def _inventory(repo,project,checkout):
    repo=Path(supervisor._path(repo));checkout=Path(supervisor._path(checkout));marker=_marker(repo)
    if not enabled(repo,project):
        if marker.exists() or marker.is_symlink():
            raise ValueError('Partial LFS readiness is disabled; preserve and recheck this session')
        return None
    if marker.is_symlink() or not marker.is_file() or marker.resolve()!=marker or marker.stat().st_size>8_000_000:
        raise ValueError('The session LFS inventory is unavailable; retry session preparation')
    value=json.loads(marker.read_bytes())
    if (not isinstance(value,dict) or set(value)!={'version','project','checkout','commit','pointers'}
            or value['version']!=1 or value['project']!=project or value['checkout']!=str(checkout)
            or not isinstance(value['pointers'],list)):
        raise ValueError('The session LFS inventory belongs to another checkout')
    head=lfs._git(checkout,'rev-parse','--verify','HEAD').decode('ascii').strip()
    current=lfs._pointers(checkout,head,allow_crlf=True)
    if head!=value['commit']:
        # A later own commit gets a fresh exact tree scan; old results are not reused.
        value={'version':1,'project':project,'checkout':str(checkout),'commit':head,
               'pointers':current}
        if lfs._git(checkout,'rev-parse','--verify','HEAD').decode('ascii').strip()!=head:
            raise ValueError('The product changed during the LFS inventory scan')
        atomic_write(marker,json.dumps(value,ensure_ascii=False,sort_keys=True)+'\n')
    elif current!=value['pointers']:
        raise ValueError('The session LFS inventory differs from the exact committed tree')
    return value


def _available(checkout,item):
    name=item.get('path');oid=item.get('oid');size=item.get('size')
    if (not isinstance(name,str) or name!=PurePosixPath(name).as_posix()
            or any(p in {'.','..','.git'} for p in PurePosixPath(name).parts) or ':' in name or '\\' in name
            or not isinstance(oid,str) or not re.fullmatch(r'[a-f0-9]{64}',oid)
            or type(size) is not int or size<0):
        raise ValueError('The session LFS inventory is invalid')
    path=checkout/Path(name)
    if path.is_symlink() or not path.is_file() or path.resolve()!=path:
        return False
    return path.stat().st_size==size and lfs._digest(path)==oid


def status(repo,project,checkout):
    checkout=Path(supervisor._path(checkout));value=_inventory(repo,project,checkout)
    if value is None:return {'status':'not-enabled','missing':[]}
    missing=[{'path':item['path'],'oid':item['oid'],'size':item['size']}
             for item in value['pointers'] if not _available(checkout,item)]
    return {'status':'partial' if missing else 'ready','commit':value['commit'],'missing':missing}


def require_scope(repo,project,checkout,paths,*,unknown_dependencies=False):
    """Refuse only missing files intersecting a known path scope, or unknown dependencies."""
    checkout=Path(supervisor._path(checkout));value=_inventory(repo,project,checkout)
    if value is None:return
    if not isinstance(paths,list) or any(not isinstance(p,str) for p in paths):
        raise ValueError('Give an explicit product path scope for LFS readiness')
    normalized=[]
    for name in paths:
        p=PurePosixPath(name)
        if (not name or name!=p.as_posix() or p.is_absolute() or '\\' in name or ':' in name
                or any(x in {'.','..','.git'} for x in p.parts)):
            raise ValueError('Use direct checkout-relative paths for LFS readiness')
        normalized.append(name.casefold().rstrip('/'))
        path=checkout/Path(name)
        if path.is_symlink() or path.resolve()!=path:
            raise ValueError('The requested product path is redirected')
        if path.is_dir():
            raise ValueError('Use explicit files to prove a partial-LFS action scope')
        if path.is_file():
            with path.open('rb') as stream:prefix=stream.read(64)
            if prefix.startswith(b'version https://git-lfs.github.com/spec/v1'):
                raise ValueError('Git LFS content is unavailable for '+name+'; provide its exact local object')
    for item in value['pointers']:
        missing=item['path'].casefold()
        affected=unknown_dependencies or any(missing==path or missing.startswith(path+'/') or path.startswith(missing+'/')
                                              for path in normalized)
        if affected and not _available(checkout,item):
            raise ValueError('Git LFS content is unavailable for '+item['path']+' (sha256 '+item['oid']+'); '
                             'provide this exact local object or choose an independent path')

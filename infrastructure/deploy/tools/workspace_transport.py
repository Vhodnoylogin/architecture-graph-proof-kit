"""Rebind native transport to a relocated Git origin without changing any project ref."""
from pathlib import Path
import os
from urllib.parse import unquote

from dolt_native import DoltNative, git_remote_url
from dolt_project import ProjectStore
from package_runtime import journal_transport, journal_git_environment, restrict_transport
from save_lock import SaveLock
from workspace_layout import child, direct, git, read, write


def _current(native):
    rows, = native._queries(["SELECT url,params FROM dolt_remotes WHERE name = 'origin'"])
    if not rows:
        return None
    if len(rows)!=1 or rows[0].get('params',{}).get('git_ref')!=native.transport_ref:
        raise ValueError('Review the existing project ref before changing its origin')
    url = rows[0]['url']
    git_remote_url(url)
    return url


def _same(a,b):
    return bool(a and b and (a==b or a.startswith('git+file:') and
                             b.startswith('git+file:') and unquote(a)==unquote(b)))


def _probe(store,revision,anchor):
    """Only read from the selected origin. A network error never detaches an old remote."""
    ref = 'refs/heads/projects/'+store.pid
    raw = store.git('ls-remote','--exit-code','origin',ref,store.native.transport_ref).stdout
    refs = {name:oid for oid,name in (line.split() for line in raw.splitlines())}
    if refs.get(ref)!=anchor or not refs.get(store.native.transport_ref):
        raise ValueError('The target must contain the reviewed project branch and native ref')
    from dolt_native import _RestoreTemporaryDirectory as TemporaryDirectory
    with TemporaryDirectory(dir=store.local) as tmp:
        native = DoltNative(store.native.executable,Path(tmp).resolve(),store.pid,
                            contract=store.contract,allow_dependency_graph=store.direct)
        if native.clone_checkpoint(store.origin,revision)!=revision:
            raise ValueError('Cannot restore the exact target checkpoint')
        native.graph_snapshot(revision)
        native.validate_subject_checks(revision)
        native.assert_clean()
    return refs


def reconcile(repo,project,*,apply=False,anchor=None):
    """Preview is offline. Apply needs the full reviewed remote Git SHA, including on replay."""
    from local_execution import require_local_execution
    require_local_execution()
    repo = direct(Path(repo))
    with SaveLock(repo.parent/'local/save.lock',report=False), journal_git_environment():
        scheme = journal_transport(repo)
        store = ProjectStore(repo,project)
        native = store.native
        head = git(repo,'rev-parse','HEAD')
        if git(repo,'branch','--show-current')!='projects/'+project:
            raise ValueError('Restore the designated project branch first')
        desired = git_remote_url(store.origin)
        current = _current(native)
        pin = store.point_at(head)
        if not pin or native.head()!=pin:
            raise ValueError('Restore the exact local Git and Dolt checkpoint')
        result = dict(git=head,dolt=pin,ref=native.transport_ref,
                      gitOrigin=desired,doltOrigin=current,matches=_same(current,desired))
        if not apply:
            return result
        import re
        if not isinstance(anchor,str) or not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}',anchor):
            raise ValueError('Supply the exact expected target branch commit')
        if (store.git('merge-base','--is-ancestor',anchor,head,check=False).returncode or
                git(repo,'status','--porcelain') or store.pending.exists() or store.native_pending.exists()):
            raise ValueError('Reconcile drafts, ancestry and pending merges before rebinding')
        native.assert_clean()
        if not store.direct:
            raise ValueError('Complete direct storage migration before transport repair')
        remote_pin = store.point_at(anchor)
        if not remote_pin or not native.contains(remote_pin,pin):
            raise ValueError('The target checkpoint is not in the local history')
        restrict_transport(scheme,os.environ)
        refs = _probe(store,remote_pin,anchor)
        receipt = child(store.local,'recovery/transport/'+project+'-'+head+'.json')
        if receipt.exists():
            old = read(receipt)
            if old['phase']=='changing' and (old['gitOrigin']!=desired or old['refs']!=refs):
                raise ValueError('Resolve the interrupted transport migration before retargeting')
            if old['phase']=='changing':
                current = old['doltOrigin']
        def stable():
            if (git(repo,'rev-parse','HEAD')!=head or git(repo,'remote','get-url','origin')!=store.origin
                    or git(repo,'branch','--show-current')!='projects/'+project
                    or git(repo,'status','--porcelain') or native.head()!=pin
                    or store.pending.exists() or store.native_pending.exists()):
                raise ValueError('Local workspace moved during the independent restore')
            native.assert_clean()
            raw = store.git('ls-remote','--exit-code','origin',*refs).stdout
            if {name:oid for oid,name in (line.split() for line in raw.splitlines())} != refs:
                raise ValueError('Remote advanced. Review the new target and repeat transport')
        stable()
        if _current(native)!=result['doltOrigin']:
            raise ValueError('Native origin changed during restore')
        if not result['matches']:
            if current:
                git_remote_url(current)
            write(receipt,dict(result,phase='changing',refs=refs,doltOrigin=current))
            try:
                if _current(native):
                    native._run('remote','remove','origin')
                native.configure_remote(store.origin)
                native.fetch_checkpoint(remote_pin)
                if native.head()!=pin or not _same(_current(native),desired):
                    raise ValueError('Recheck native state after relocation')
                stable()
            except BaseException:
                if _same(_current(native),desired):
                    native._run('remote','remove','origin')
                if current and not _current(native):
                    native._run('remote','add','--ref',native.transport_ref,'origin',current)
                raise
        else:
            native.configure_remote(store.origin)
            native.fetch_checkpoint(remote_pin)
            stable()
        final = dict(result,phase='verified',refs=refs,previous=current,doltOrigin=_current(native),
                     matches=True,checkedDolt=remote_pin)
        if not receipt.exists() or read(receipt).get('phase')!='verified' or not result['matches']:
            write(receipt,final)
        return final

"""Explicit switch between two independently restored, rehearsed package roots."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import os
import shlex
import sqlite3
import cycle_supervisor
import time

from dolt_project import ProjectStore
from federated_graph import local_store
import package_runtime as packages
from resource_manager import host_state
from save_lock import SaveLock
import session_drafts
import upgrade_rehearsal as trial
from workspace_layout import Layout, active, child, digest, direct, git, read, write
from workspace_storage import route_lease
from workspace_isolation import require_separate


@contextmanager
def _offline():
    inherited = {k:v for k,v in os.environ.items() if k.upper().startswith('GIT_')}
    try:
        for k in inherited:
            del os.environ[k]
        os.environ.update(trial.CLEAN_GIT)
        from experimental_checkpoint_lfs import migration_profile
        with migration_profile():
            yield
    finally:
        for k in trial.CLEAN_GIT:
            os.environ.pop(k,None)
        os.environ.update(inherited)


def _continuations(layout, *, archive=False, destination=None, resume=None):
    import re
    import shutil
    from workspace_layout import key
    from workspace_storage import folder_id, stamp
    from workspace_task import cleanup_digest, fingerprint
    state = layout.paths['state']
    vault = child(state,'continuations')
    if archive and not vault.exists():
        return {}
    if archive and {p.name for p in vault.iterdir()} != {'records','trees'}:
        raise ValueError('Incomplete task archive')
    tasks = child(vault,'records') if archive else child(state,'tasks')
    tmp = child(vault,'trees') if archive else layout.paths['tmp']
    rows,instances = {},set()
    if destination is not None:
        destination.mkdir(mode=0o700)
        if resume is None:
            for part in ('records','trees'):
                child(destination,part).mkdir()

    def transfer(path,out):
        before = stamp(path)
        if out is not None:
            with path.open('rb') as source, out.open('xb') as target:
                shutil.copyfileobj(source,target)
            if stamp(out)[-1]!=before[-1] or stamp(path)!=before:
                raise ValueError('Task changed during transfer')
        return before[-1]

    def tree(folder,out,volume):
        identity = folder_id(folder)
        if identity[0]!=volume:
            raise ValueError('Task crosses volumes')
        entries = {}
        for item in sorted(folder.iterdir()):
            entry = child(folder,item.name)
            target = child(out,item.name) if out is not None else None
            if entry.is_dir():
                if target is not None:
                    target.mkdir()
                entries[item.name] = tree(entry,target,volume)
            else:
                entries[item.name] = transfer(entry,target)
        if folder_id(folder)!=identity:
            raise ValueError('Task directory changed')
        return entries

    for path in sorted(tasks.glob('*.json')):
        from hashlib import sha256
        import json
        raw = direct(path).read_bytes()
        row = json.loads(raw)
        if not archive and row['phase']=='done':
            continue
        name,instance = key(path.stem),row['instance']
        if (row['id']!=name or row['project']!=layout.project or row['version']!=1
                or not re.fullmatch('[0-9a-f]{64}',row['owner'])
                or not re.fullmatch('[0-9a-f]{32}',instance) or instance in instances
                or not archive and row['binding']!=fingerprint([layout.manifest,layout.machine])):
            raise ValueError('Invalid task identity')
        if row['phase']=='starting':
            roles = row.get('products')
            role = row.get('worktreeRole')
            if not isinstance(roles, list) or not isinstance(role, str) or not role.strip():
                raise ValueError('Review starting task '+name)
            if role not in roles:
                raise ValueError('Review starting task '+name)
            objective = row.get('objective')
            if not isinstance(objective, str) or not objective.strip():
                raise ValueError('Review starting task '+name)
            if 'checkout' in row or name==resume:
                raise ValueError('Review starting task '+name)
            if any(row.get(k) for k in ('groups','receipts','request','cleanupRequested','continuation','directory','workspace','workflowEntry','verified','savedJournal','removed','runner','processes','resources')):
                raise ValueError('Review starting task '+name)
            if not archive:
                import sqlite3
                from contextlib import closing
                queue = direct(host_state()/'resource-queue-v1.sqlite3')
                try:
                    with closing(sqlite3.connect(queue.as_uri()+'?mode=ro', uri=True)) as conn:
                        for table, column in (('checkout_pool','record'),('checkout_history','event')):
                            if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
                                continue
                            for cell, in conn.execute("SELECT "+column+" FROM "+table):
                                try:
                                    lease = json.loads(cell)
                                except Exception:
                                    raise ValueError('Review starting task '+name)
                                if not isinstance(lease, dict) or not isinstance(lease.get('instance'), str) or not lease['instance'].strip():
                                    raise ValueError('Review starting task '+name)
                                if lease['instance']==instance:
                                    raise ValueError('Review starting task '+name)
                except ValueError:
                    raise
                except Exception:
                    raise ValueError('Review starting task '+name)
        elif (row['phase']!='active' or any(row.get(k) for k in
                ('checkout','worktreeRole','resources','processes','runner'))
                or row.get('cleanupRequested') and row['cleanupRequested']!=cleanup_digest(row)):
            raise ValueError('Review nonportable task '+name)
        instances.add(instance)
        root = child(tmp,instance)
        identity = folder_id(root)
        if row['phase']=='starting':
            if any(root.iterdir()) or name==resume:
                raise ValueError('Starting task must be empty')
        elif not archive and identity!=row['directory']:
            raise ValueError('Replaced task directory')
        out = record = None
        if destination is not None and resume is None:
            record = child(destination,'records/'+path.name)
            out = child(destination,'trees/'+instance)
            out.mkdir()
        elif name==resume:
            out = destination
        seal = transfer(path,record)
        from workspace_isolation import _extended
        content = tree(_extended(root),_extended(out) if out is not None else None,identity[0])
        if row['phase']=='starting' and (content or any(root.iterdir())):
            raise ValueError('Unstable starting task')
        if sha256(raw).hexdigest()!=seal or read(path)!=row or folder_id(root)!=identity:
            raise ValueError('Unstable task')
        rows[name] = dict(record=seal,tree=fingerprint(content),token=fingerprint([seal,content]))
    if archive and ({p.name for p in tmp.iterdir()}!=instances or
                    {p.name for p in tasks.iterdir()}!={k+'.json' for k in rows}):
        raise ValueError('Extra task data')
    return rows


def _stage_tasks(old,candidate,expected):
    vault = child(candidate.paths['state'],'continuations')
    if vault.exists():
        raise ValueError('Preserve existing task archive')
    if expected:
        vault.parent.mkdir(parents=True,exist_ok=True)
        if (_continuations(old,destination=vault)!=expected
                or _continuations(candidate,archive=True)!=expected):
            raise ValueError('Task transfer mismatch')


def _idle(layout, *, suspend=False):
    if suspend:
        pending = _continuations(layout,archive=True)
        for name in pending:
            prior = read(child(layout.paths['state'],'tasks/'+name+'.json'))
            if prior.get('continuation')!=pending[name]:
                raise ValueError('Unresolved previous task archive')
        return _continuations(layout)
    from workspace_storage import stamp
    for item in direct(layout.paths['state']/'tasks').glob('*.json'):
        before = stamp(item)
        if read(item)['phase']!='done':
            raise ValueError('Resume or finish open tasks in their original root before switching')
        if read(item).get('continuation'):
            raise ValueError('Resume or finish open tasks in their original root before switching: completed task still holds continuation evidence')
        if stamp(item)!=before:
            raise ValueError('Task evidence changed while checking for open tasks')
    return _continuations(layout,archive=True)


def _receipt(path, expected, project):
    path = direct(Path(path))
    raw = path.read_bytes()
    if packages.digest(raw)!=expected:
        raise ValueError('Review the exact upgrade rehearsal receipt')
    r = trial.graph.parse(raw)
    if (r['version']!=1 or r['status']!='rehearsed' or r['project']!=project
            or r['draftRestoreVerified'] is not True or r['doltDraftReplay']['position']!=r['sourcePosition']
            or r['gitDraftReplay']['status'] not in ('verified','empty')):
        raise ValueError('Rehearse the complete Git and Dolt draft recovery first')
    stages = r['stages']
    operation = r.get('operation','upgrade')
    if operation not in ('upgrade','relocate'):
        raise ValueError('Unknown migration operation')
    if operation=='relocate' and (r['candidatePackage']!=r['originalPackages'][0]
                                  or stages['before']!=stages['candidate']):
        raise ValueError('Relocation must preserve journal and package')
    trial._compare(stages['before'],stages['candidate'],stages['rollback'],None,None)
    source = read(child(path.parent,'drafts/snapshot.json'))
    if (trial._digest(source)!=r['sourceSnapshotSha256'] or source['head']!=stages['before']['head']
            or source['dolt']!=r['sourcePosition'] or len(source['changes'])!=r['pendingGitPaths']):
        raise ValueError('The captured state differs from the rehearsal')
    trial._verify_drafts(path.parent/'drafts',source)
    return r, source


def _drafts(repo):
    # Fingerprint index content separately from worktree bytes. The lock is
    # the sole intended difference between these two journal commits.
    state = session_drafts._snapshot(repo,None,time.monotonic()+60,[0])
    index = trial._git(repo,'ls-files','--stage','-z')
    records = [row for row in index.split(b'\0') if row and row.split(b'\t',1)[1]!=packages.LOCK.encode()]
    return dict(head=state['head'],changes=state['changes'],index=packages.digest(index),
                withoutLock=packages.digest(b'\0'.join(records)))


def _client_files(repo, pid):
    """Bind generated entry points as well as checks the project declares."""
    parent = repo.parent
    files = {}
    for name in ('AGENTS.md','.codex/hooks.json','.claude/settings.json','local/codex-adapter.json'):
        path = child(parent,name)
        if path.is_file():
            files[name]=digest(path)
    cfg = child(parent,'local/paths.json')
    if cfg.is_file():
        settings = trial.graph.parse(cfg.read_text(encoding='utf-8-sig'))
        if settings.get('projectId')!=pid:
            raise ValueError('Review the local project identity')
        if settings.get('aiAdapter')=='codex':
            entry = child(parent,'AGENTS.md')
            if not entry.is_file() or (repo/'AI.md').as_posix() not in entry.read_text(encoding='utf-8-sig'):
                raise ValueError('Regenerate the Codex project map in the staged root')
        adapter = settings.get('aiAdapter')
        if adapter in ('codex','claude'):
            location = '.codex/hooks.json' if adapter=='codex' else '.claude/settings.json'
            if location in files:
                hooks = trial.graph.parse(child(parent,location).read_text(encoding='utf-8-sig'))['hooks']
                expected = {}
                cycle_supervisor.add_client_hooks(expected,repo,pid,adapter,'python')
                found = set()
                for event,groups in hooks.items():
                    for group in groups:
                        for handler in group['hooks']:
                            command = handler.get('command','')
                            if 'cycle-client-hook.py' not in command:
                                continue
                            if event in found or event not in expected:
                                raise ValueError('Regenerate duplicate or stale client hooks for '+event)
                            template = expected[event][0]
                            argv = shlex.split(command)
                            wanted = shlex.split(template['hooks'][0]['command'])
                            if (argv[1:]!=wanted[1:] or handler.get('type')!='command'
                                    or not Path(argv[0]).is_absolute() or not Path(argv[0]).is_file()
                                    or group.get('matcher')!=template.get('matcher')):
                                raise ValueError('Regenerate duplicate or stale client hooks for '+event)
                            found.add(event)
                if found and found!=set(expected):
                    raise ValueError('Regenerate incomplete client hooks')
                files['supervised'] = bool(found)
    return files


def _prepare_client(repo, pid, adapter, supervised):
    """Run the installed adapter only in the fresh destination. Never launch a chat."""
    import subprocess
    import sys
    if adapter not in ('codex','claude',None,''):
        raise ValueError('Check the selected client adapter')
    git(repo,'config','extensions.worktreeConfig','true')
    git(repo,'config','--worktree','core.hooksPath',str(repo/trial.TOOLS/'hooks'))
    if adapter:
        code = """import sys, importlib
from pathlib import Path
repo = Path(sys.argv[1])
sys.path.insert(0,str(repo/'infrastructure/deploy/tools'))
if sys.argv[4]=='yes':
    import cycle_supervisor
    cycle_supervisor.enable(repo,sys.argv[3])
importlib.import_module(sys.argv[2]+'_harness').sync_root(repo.parent,repo,sys.argv[3])
"""
        # Do not register the staging root in the active host supervisor.
        env = dict(os.environ,AGPK_HOST_STATE=str(repo.parent/'local/staging-host'))
        result = subprocess.run([sys.executable,'-I','-B','-c',code,str(repo),adapter,pid,'yes' if supervised else 'no'],
                                env=env,cwd=repo,stdin=subprocess.DEVNULL,capture_output=True,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=120)
        if result.returncode:
            raise ValueError('Review the staged adapter: '+result.stderr.decode('utf8','replace')[-500:])


def _state(layout, stage, pins, source, *, original):
    tasks = _idle(layout,suspend=original)
    repo, pid = layout.paths['journal'], layout.project
    if tasks and not original and not child(repo,trial.TOOLS.as_posix()+'/task_continuity_violations.py').is_file():
        raise ValueError('Choose a candidate with task continuation support')
    audit = layout.audit()
    if audit['issues']:
        raise ValueError('Repair the staged deployment or refresh the graph: '+repr(audit['issues']))
    if (not stage['generation'] or audit['generation']!=stage['generation']
            or audit['dolt']!=stage['checked']['dolt'] or audit['repos']['journal']['head']!=stage['head']):
        raise ValueError('Journal, graph or database moved. Repeat the rehearsal')
    if set(stage['checked']['products'])!=set(layout.manifest['products']):
        raise ValueError('Restore all product bindings before switching')
    if packages.package_pins(repo,'HEAD',pid)!=pins:
        raise ValueError('Package or extension differs from rehearsal')
    packages.verify_projection(repo,pid)
    for pin in [packages.LOCK,packages.extension_pin_path(pid)]:
        if git(repo,'diff','--name-only','HEAD','--',pin) or git(repo,'diff','--cached','--name-only','--',pin):
            raise ValueError('Preserve pending package changes before switching')
    store = ProjectStore(repo,pid)
    if not store.direct or store.native_pending.exists():
        raise ValueError('Finish native journal recovery before switching')
    position = store.native.retained_position()
    if position!=source['dolt'] or bool(store.native._working_changes())!=source['pendingDolt']:
        raise ValueError('Dolt draft changed. Reconcile the working and staged layers')
    local = store.local
    inputs = trial._inputs(local,pid)
    bindings = {k.as_posix():packages.digest(v) for k,v in inputs.items()}
    config = direct(local/'paths.json')
    settings = digest(config) if config.is_file() else None
    if original and (settings!=source['settings'] or bindings!=source['bindings']):
        raise ValueError('Original settings or product bindings changed after rehearsal')
    if not original and source['settings'] and not settings:
        raise ValueError('Configure project settings in the restored root')
    bound = trial.graph.parse(inputs.get(Path('graph-bindings')/(pid+'.json'),b'{}').decode('utf-8-sig'))
    if ({k:direct(Path(v)) for k,v in bound.items()} !=
            {k:layout.paths[k] for k in layout.manifest['products']}):
        raise ValueError('Rebind the graph to the restored product checkouts')
    if packages.journal_transport(repo,optional=True):
        from workspace_transport import _current, _same
        from dolt_native import git_remote_url
        if not _same(_current(store.native),git_remote_url(store.origin)):
            raise ValueError('Reconcile the Git and Dolt origins for this root')
    drafts = {role:_drafts(layout.paths[role]) for role in layout.repos}
    journal = drafts['journal']
    if (journal['changes']!=source['changes'] or journal['head']!=stage['head']
            or original and journal['index']!=source['index']):
        raise ValueError('Journal draft changed. Reconcile both Git layers before switching')
    return dict(audit=audit,tasks=tasks,settings=settings,client=_client_files(repo,pid),bindings=bindings,drafts=drafts,position=position,
                graphToken=list(local_store(repo,pid,layout.paths.get('graph')).refresh_token()))


def _pair(old,new,source,target, *, relocate=False):
    def enrollment(state):
        return {k:v for k,v in state['bindings'].items() if k.startswith('product-authority/')}
    if enrollment(source)!=enrollment(target):
        raise ValueError('Preserve the project owner enrollment during upgrade and relocation')
    previous = source['audit']['repos']
    candidate = target['audit']['repos']
    if source['client'].get('supervised') and not target['client'].get('supervised'):
        raise ValueError('Regenerate observation hooks for the new journal')
    for role in old.repos:
        a,b = previous[role],candidate[role]
        if role=='journal' and (Path(b['hooks'])!=new.paths[role]/trial.TOOLS/'hooks' or
                                'pre-commit' not in b['hookHashes']):
            raise ValueError('Restore the candidate Git hooks from its own package')
        if a['common']==b['common'] or a['branch']!=b['branch'] or a['remotes']!=b['remotes']:
            raise ValueError('Check repository independence, branch and origins for '+role)
        if ((Path(b['hooks']).is_relative_to(old.root) and not Path(b['hooks']).is_relative_to(new.root))
                or Path(a['hooks']).is_relative_to(new.root)):
            raise ValueError('Rebind repository hooks before switching '+role)
        for side, own, other in ((a,old,new),(b,new,old)):
            for path in [side['common'],side['gitDir'],*side['worktrees']]:
                if Path(path).is_relative_to(other.root) and (
                        not own.root.is_relative_to(other.root) or not Path(path).is_relative_to(own.root)):
                    raise ValueError('Cross-root Git dependency: '+role)
        before,after = source['drafts'][role],target['drafts'][role]
        if relocate:
            if before!=after or a['head']!=b['head']:
                raise ValueError('Relocation changed the Git snapshot of '+role)
        elif role=='journal':
            if (before['withoutLock']!=after['withoutLock'] or
                    git(new.paths[role],'show','-s','--format=%P',b['head'])!=a['head'] or
                    git(new.paths[role],'diff','--name-only','--no-renames',a['head'],b['head'])!=packages.LOCK):
                raise ValueError('Only the rehearsed package lock may change')
        elif before!=after or before['head']!=a['head'] or after['head']!=b['head']:
            raise ValueError('Reconcile the exact product checkout and drafts for '+role)
    from task_continuity_violations import task_continuity_violations
    left,right = source.get('tasks',{}),target.get('tasks',{})
    # Drafts, writer exclusion and separate rollback roots are hard gates above.
    if task_continuity_violations(0,int(left.keys()!=right.keys()),0,0,
                                  sum(left[k]!=right[k] for k in left.keys() & right.keys())):
        raise ValueError('Suspended task mismatch')


def _route(layout,snapshot):
    return dict(project=layout.project,root=str(layout.root),journal=str(layout.paths['journal']),
                package=snapshot['package'],pins=snapshot['pins'],
                manifest=layout.manifest,machine=layout.machine)


def _ack(record,route):
    state = read(record) if record.exists() else {}
    if state and state['route']!=route:
        raise ValueError('Check the switch record against the active route')
    write(record,dict(state,status='activated',route=route))


def _publish(registry,layout,snapshot,route,record,verify):
    # The previous root remains usable until the single registry replacement.
    from workspace_layout import mark_managed
    mark_managed(layout)
    write(layout.paths['state']/'activation.json',snapshot)
    verify()
    write(registry,route)
    if read(registry)!=route or active(layout.project).machine!=layout.machine:
        raise ValueError('Read back the active route before acknowledging the switch')
    _ack(record,route)


def _history(left,right,a,b):
    if a==b:
        return 'same'
    from federated_graph_sources import GitTree
    for repo,base,tip,result in ((right,a,b,'destination-ahead'),(left,b,a,'source-ahead')):
        tree=GitTree(repo,tip)
        if tree.run('merge-base','--is-ancestor',base,tip,check=False).returncode==0:
            return result
    return 'diverged-or-incomplete'


def compare_destination(old,new):
    """Never merge, fetch, or activate either side. Unknown inputs stay pending."""
    _independent(old,new)
    pid=old.project
    def snapshot(layout):
        repo=layout.paths['journal']
        values={}
        for role in layout.repos:
            root=direct(layout.paths[role])
            if not root.is_dir() or not (root/'.git').exists():
                raise ValueError('Missing checkout: '+role)
            from workspace_layout import identity
            fact=identity(root)
            drafts=_drafts(root)
            if fact['head']!=drafts['head']:
                raise ValueError('Checkout moved during comparison')
            values[role]=dict(head=fact['head'],branch=fact['branch'],remotes=fact['remotes'],
                              index=drafts['index'],changes=drafts['changes'],common=fact['common'])
        store=ProjectStore(repo,pid)
        if not store.direct or store.native_pending.exists():
            raise ValueError('Preserve pending database recovery')
        pins=packages.package_pins(repo,'HEAD',pid)
        if not pins:
            raise ValueError('Unknown package')
        bindings=trial._inputs(repo.parent/'local',pid)
        actual=trial.graph.parse(bindings.get(Path('graph-bindings')/(pid+'.json'),b'{}').decode('utf-8-sig'))
        return dict(repos=values,dolt=store.native.retained_position(),packages=pins,
                    clients=_client_files(repo,pid),bindingsMatch=actual=={
                        k:str(layout.paths[k]) for k in layout.manifest['products']})
    with route_lease(pid,exclusive=True), _offline():
        left,right=snapshot(old),snapshot(new)
        history={role:_history(old.paths[role],new.paths[role],left['repos'][role]['head'],
                               right['repos'][role]['head']) for role in old.repos}
        if left!=snapshot(old) or right!=snapshot(new):
            raise ValueError('Comparison inputs changed. Keep both roots and retry')
    return dict(status='pending',reason='occupied-destination',history=history,
                source=left,destination=right,applied=False,
                repair='Preserve both roots. Reconcile history and draft layers or stage in a fresh slot')


def stage(candidate, *, originalMachine, receipt, sha256, apply=False, originalManifest=None, relocate=False):
    """Restore into a fresh root without network access or activating clients."""
    from dolt_native import DoltNative, WORK_BRANCH
    from dolt_runtime import _release
    from federated_graph import build
    import shutil

    old = Layout(originalManifest if originalManifest is not None else candidate.manifest,originalMachine)
    _independent(old,candidate)
    repo = candidate.paths['journal']
    local = direct(repo.parent/'local')
    folder = direct(Path(receipt)).parent
    pid = candidate.project
    if repo.exists() and (repo/'.git').exists():
        return compare_destination(old,candidate)
    if any(child(repo.parent,name).exists() for name in ('AGENTS.md','.agents','.claude','.codex')):
        raise ValueError('Use a new client directory. Preserve existing maps, hooks and settings')
    if repo.exists() or local.exists() or repo==local:
        raise ValueError('Use a fresh destination for the journal and its local state')
    if 'graph' in candidate.paths and candidate.paths['graph'].exists():
        raise ValueError('Use a fresh graph destination')
    # Existing product checkouts are inputs. Do not place the local database inside one.
    if any(local.is_relative_to(candidate.paths[k]) or candidate.paths[k].is_relative_to(local)
           for k in candidate.manifest['products']):
        raise ValueError('Separate the local database from product repositories')
    with route_lease(pid,exclusive=True), _offline():
        old.require_current()
        if active(pid) is None:
            raise ValueError('Select the active original installation')
        r,source = _receipt(receipt,sha256,pid)
        if relocate != (r.get('operation')=='relocate'):
            raise ValueError('Use the staging operation matching the rehearsal')
        before,after = r['stages']['before'],r['stages']['candidate']
        src = old.paths['journal']
        journal = child(folder,'candidate/journal')
        releases,_ = packages.state_release_dir(journal)
        direct(releases)
        pins = [r['candidatePackage'],*r['originalPackages'][1:]]
        if (git(journal,'rev-parse','HEAD')!=after['head'] or
                (not relocate and (git(journal,'show','-s','--format=%P','HEAD')!=source['head'] or
                 git(journal,'diff','--name-only','--no-renames',source['head'],'HEAD')!=packages.LOCK))
                or packages.preflight(journal,'HEAD',pid,releases)!=pins):
            raise ValueError('Rehearsed Git or package identity changed')
        if any(d['path'] in (packages.LOCK,packages.extension_pin_path(pid)) for d in source['changes']):
            raise ValueError('Preserve draft package pins separately')
        with SaveLock(direct(src.parent/'local/save.lock'),report=False):
            require_separate(old,candidate)
            left = _state(old,before,r['originalPackages'],source,original=True)
            paths = {k:str(candidate.paths[k]) for k in candidate.manifest['products']}
            for k in paths:
                if _drafts(candidate.paths[k])!=left['drafts'][k]:
                    raise ValueError('Restore the exact product draft layers before staging '+k)
            result = dict(project=pid,journal=str(repo),dolt=source['dolt'],package=pins[0],
                          changes=len(source['changes']),activated=False,continuations=left['tasks'])
            if not apply:
                return dict(result,status='preview')
            repo.parent.mkdir(parents=True,exist_ok=True)
            local.mkdir(mode=0o700,exist_ok=False)
            trial._import(journal,repo,pid,after['head'])
            packages.install_projection(repo,pid,releases)
            if packages.journal_transport(src,optional=True):
                git(repo,'remote','add','origin',git(src,'remote','get-url','origin'))
            for k,v in trial._inputs(src.parent/'local',pid).items():
                if k.parts[0] in ('product-identities','product-authority'):
                    trial.durable_bytes(child(local,k.as_posix()),v)
            write(child(local,'graph-bindings/'+pid+'.json'),paths)
            values = {}
            cfg = direct(src.parent/'local/paths.json')
            if cfg.exists():
                # Leave credentials, old absolute paths and host-specific settings in place.
                values = trial.graph.parse(cfg.read_text(encoding='utf-8-sig'))
                write(local/'paths.json',{k:values[k] for k in ('projectId','idPrefix','aiAdapter') if k in values})
            binary = ProjectStore(src,pid).native.executable
            _,_,runtime = _release(local)
            runtime.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(binary,runtime)
            native = DoltNative(runtime,local,pid)
            native.repo.parent.mkdir(parents=True,exist_ok=True)
            native._run('config','--global','--add','init.defaultbranch',WORK_BRANCH,cwd=local)
            native._run('backup','restore',child(folder,'database').as_uri(),native.repo.name,
                        cwd=native.repo.parent,timeout=300)
            if native.retained_position()!=source['dolt']:
                raise ValueError('Restored Dolt draft differs from the rehearsal')
            if git(repo,'remote'):
                native.configure_remote(git(repo,'remote','get-url','origin'))
            graph = local_store(repo,pid,candidate.paths.get('graph'))
            if graph.current() is not None:
                raise ValueError('Preserve the existing graph and stage into a fresh store')
            rebuilt = build(repo,pid,after['head'],paths,graph)
            if rebuilt['generation']!=after['generation']:
                raise ValueError('Restored graph differs from the rehearsed candidate')
            graph.switch(rebuilt['generation'],None,repo)
            _prepare_client(repo,pid,values.get('aiAdapter'),cycle_supervisor.enabled(src,pid))
            trial._apply_drafts(repo,folder/'drafts',source)
            packages.verify_projection(repo,pid)
            right = _drafts(repo)
            if (right['changes']!=source['changes'] or right['head']!=after['head']
                    or right['withoutLock']!=left['drafts']['journal']['withoutLock']):
                raise ValueError('Check restored journal drafts before continuing')
            _stage_tasks(old,candidate,left['tasks'])
            if left!=_state(old,before,r['originalPackages'],source,original=True):
                raise ValueError('Source changed while staging. Keep both roots and rehearse again')
            return dict(result,status='staged',generation=rebuilt['generation'],
                        next='Review machine settings and client integration before previewing switch')


def _independent(old,new):
    if old.project!=new.project or set(old.repos)!=set(new.repos):
        raise ValueError('Keep the same project and enrolled products during a package update')
    # Only an explicit, otherwise unused sibling of the managed roles may
    # contain another installation. Never exclude any part of local from audit.
    slot = False
    if old.root.is_relative_to(new.root) or new.root.is_relative_to(old.root):
        if old.root.is_relative_to(new.root):
            raise ValueError('Use independent, non-nested workspace roots')
        from workspace_isolation import _managed
        if old.root.parent.name.casefold()=='migration-slots':
            raise ValueError('Do not nest additional migration slots')
        if (new.root.parent != child(old.root,'migration-slots') or
                old.manifest.get('migrationSlots') is not True):
            raise ValueError('Use independent, non-nested workspace roots or an enabled migration slot')
        from workspace_layout import key
        key(new.root.name)
        for path in [*old.paths.values(), *_managed(old)]:
            if path.is_relative_to(new.root) or new.root.is_relative_to(path):
                raise ValueError('Migration slot overlaps an existing role')
        if any(not p.is_relative_to(new.root) for p in new.paths.values()):
            raise ValueError('Isolate every slot role')
        slot = True
    if 'graph' in new.paths and not new.paths['graph'].is_relative_to(new.root):
        raise ValueError('Stage the graph in the independent candidate root')
    for layout,other in ((old,new),(new,old)):
        if slot and layout is new:
            continue
        if any(path.is_relative_to(other.root) for path in layout.paths.values()):
            raise ValueError('Do not share a workspace path across upgrade roots')


def switch(candidate, *, originalMachine, receipt, sha256, direction, apply=False, preview=None, originalManifest=None, clients=None):
    """Both directions use the original receipt and the same ordered pair of roots."""
    if direction not in ('upgrade','relocate','rollback'):
        raise ValueError('Select upgrade, relocate or rollback')
    old = Layout(originalManifest if originalManifest is not None else candidate.manifest,originalMachine)
    _independent(old,candidate)
    pid = candidate.project
    start,end = (old,candidate) if direction!='rollback' else (candidate,old)
    from workspace_clients import transition
    from uuid import uuid4
    registry = direct(host_state()/'workspaces'/(pid+'.json'))
    with route_lease(pid,exclusive=True), _offline(), ExitStack() as locks:
        live = active(pid)
        if live is None:
            raise ValueError('Activate the original project before using a managed switch')
        current = read(registry)
        roster = transition(end,current,clients)
        if (apply and preview and current.get('switch')==preview and current.get('direction')==direction
                and current.get('rehearsal')==sha256 and current.get('expectedClients',{})==roster
                and live.machine==end.machine
                and live.manifest==end.manifest):
            record = child(registry.parent,'switches/'+preview+'.json')
            live.require_current()
            require_separate(old,candidate)
            _ack(record,current)
            return _observe(end,dict(status='activated',recovered=True,root=str(end.root),
                                     preview=preview,clientTrust='verify-in-client'))
        if live.machine!=start.machine or live.manifest!=start.manifest:
            raise ValueError('Review the active root and the requested direction')
        start.require_current()
        for layout in (old,candidate):
            locks.enter_context(SaveLock(direct(layout.paths['journal'].parent/'local/save.lock'),report=False))
        r,source = _receipt(receipt,sha256,pid)
        relocate = r.get('operation')=='relocate'
        if direction!='rollback' and relocate!=(direction=='relocate'):
            raise ValueError('Use the direction matching the rehearsal')
        pins = r['originalPackages']
        def inspect():
            require_separate(old,candidate)
            left = _state(old,r['stages']['before'],pins,source,original=True)
            right = _state(candidate,r['stages']['candidate'],[r['candidatePackage'],*pins[1:]],
                           source,original=False)
            _pair(old,candidate,left,right,relocate=relocate)
            if direction=='rollback' and current.get('continuations',{})!=right['tasks']:
                raise ValueError('Rollback archive changed')
            return left,right
        left,right = inspect()
        token = trial._digest([direction,sha256,current,old.manifest,old.machine,
                               candidate.manifest,candidate.machine,left,right,roster])
        summary = dict(preview=token,clientCount=len(roster),root=str(end.root),direction=direction,project=pid,
                       clientTrust='verify-in-client',continuations=right['tasks'],
                       package=end.machine.get('packageDigest') or (right if end is candidate else left)['audit']['package'])
        if not apply:
            return dict(summary,status='preview')
        if token!=preview:
            raise ValueError('Preview changed. Inspect both roots before applying the new switch')
        destination = right if end is candidate else left
        snapshot = dict(destination['audit'],clientFiles=destination['client'])
        route = dict(_route(end,snapshot),switch=token,direction=direction,rehearsal=sha256,
                     expectedClients=roster,activationId=str(uuid4()))
        if direction!='rollback' and right['tasks']:
            route['continuations'] = right['tasks']
        record = child(registry.parent,'switches/'+token+'.json')
        write(record,dict(status='prepared',previous=current,route=route))
        def verify():
            if (inspect()!=(left,right) or read(registry)!=current
                    or read(end.paths['state']/'activation.json')!=snapshot
                    or digest(Path(receipt))!=sha256):
                raise ValueError('Inputs changed during activation. Preserve both roots and preview again')
            require_separate(old,candidate)
        for layout in (old,candidate):
            graph = local_store(layout.paths['journal'],pid,layout.paths.get('graph'))
            locks.enter_context(SaveLock(direct(graph.root/'publication.lock'),report=False))
        _publish(registry,end,snapshot,route,record,verify)
        return _observe(end,dict(summary,status='activated',recovered=False))


def _observe(layout, summary):
    summary.setdefault('clientStatus','check-migration-status')
    # Routing has committed. Observation failures remain repairable on replay.
    try:
        repo = layout.paths['journal']
        if _client_files(repo,layout.project).get('supervised'):
            cycle_supervisor.enable(repo,layout.project)
        else:
            cycle_supervisor.upgrade_observation()
    except (OSError,ValueError,KeyError,sqlite3.Error) as error:
        summary['observationWarning']=str(error)
    return summary

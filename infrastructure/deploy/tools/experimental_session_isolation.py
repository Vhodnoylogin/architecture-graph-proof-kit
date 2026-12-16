"""Prepare an isolated session copy. Admission and publication have separate owners.

Same-account processes remain trusted. The host backup may contain other working
sets and must never be exposed through session reads. Real session backups stay in the host-managed staging area.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from uuid import uuid4

import assignment_source
import cycle_supervisor as supervisor
from dolt_project import ProjectStore
from dolt_native import DoltNative, DoltError, revision_hash
from dolt_contract import quote
import dependency_graph as graph
import package_runtime
from save_lock import SaveLock
import scoped_save
from storage_io import atomic_write


def _direct(path):
    path = Path(path).absolute()
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The session path must be direct and contain no links')
    return path


def _quarantine(path, parent):
    path, parent = _direct(path), _direct(parent)
    if path.parent != parent or not path.exists():
        raise ValueError('Only this sessionРІР‚в„ўs incomplete direct copy can be quarantined')
    target = parent / (path.name + '.partial-' + uuid4().hex)
    path.rename(target)
    return target


def _native_range_used(source, saved, prefix):
    """Check integer fields in every pinned subject table without copying subject rows."""
    if source.contract is None:
        return False
    lower = prefix * 1_000_000
    upper = lower + 999_999
    queries = []
    for table in source.contract.tables:
        predicates = [
            f'{quote(column.name)} BETWEEN {lower} AND {upper}'
            for column in table.columns if column.type == 'bigint'
        ]
        if predicates:
            for clause in (f" AS OF '{revision_hash(saved)}'", ''):
                queries.append(f'SELECT 1 AS occupied FROM {quote(table.name)}{clause} '
                               f'WHERE {" OR ".join(predicates)} LIMIT 1')
    return bool(queries) and any(source.native._queries(queries))


def _prefix(source, host, token, *, expected=None):
    """Durably reserve a unique local million-ID range before any copy is exposed."""
    registry=_direct(host/'agpk-session-prefixes.json')
    with SaveLock(source.local/'save.lock',report=False):
        with SaveLock(host/'agpk-session-prefixes.lock',report=False):
            if registry.exists():
                data=json.loads(registry.read_bytes())
            else:
                data={'version':1,'prefixes':{}}
            prefixes=data.get('prefixes') if isinstance(data,dict) else None
            if (not isinstance(data,dict) or set(data)!={'version','prefixes'} or type(data['version']) is not int or data['version']!=1
                    or not isinstance(prefixes,dict)
                    or any(not isinstance(k,str) or not re.fullmatch(r'[a-f0-9]{64}',k)
                           or type(v) is not int or not 1_000_000_000_000 <= v < 8_000_000_000_000
                           for k,v in prefixes.items()) or len(set(prefixes.values()))!=len(prefixes)):
                raise ValueError('The host session prefix registry is invalid')
            if token in prefixes:
                if expected is not None and prefixes[token]!=expected:
                    raise ValueError('The reserved session ID range changed')
                return prefixes[token]
            if expected is not None:
                raise ValueError('The session ID range reservation is missing')
            saved=source.point_at('HEAD')
            snapshots=(source.native.snapshot(saved),source.native.working_snapshot())
            used=set(prefixes.values())
            for state in snapshots:
                for rows in state.values():
                    for row in rows:
                        used.update(value//1_000_000 for value in row.values() if type(value) is int and value>0)
            config=source.local/'paths.json'
            if config.exists():
                if config.is_symlink() or config.resolve()!=config:
                    raise ValueError('The source path settings must be direct')
                value=json.loads(config.read_bytes()).get('idPrefix')
                if value is not None:
                    if type(value) not in (int,str) or not str(value).isdigit():
                        raise ValueError('The source ID range is invalid')
                    if int(value)>0:used.add(int(value))
            for _ in range(128):
                candidate=1_000_000_000_000+secrets.randbelow(7_000_000_000_000)
                if (candidate not in used and (candidate+1)*1_000_000-1 <= 2**63-1
                        and not _native_range_used(source, saved, candidate)):
                    prefixes[token]=candidate
                    atomic_write(registry,json.dumps(data,sort_keys=True)+'\n')
                    return candidate
            raise ValueError('No collision-free local session ID range could be reserved')


def _complete_git(journal, expected):
    if not (journal/'.git').is_dir() or (journal/'.git').is_symlink():
        return False
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0',GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_NO_REPLACE_OBJECTS='1',GIT_OPTIONAL_LOCKS='0')
    git=['git','--no-replace-objects','-c','core.fsmonitor=false','-C',str(journal)]
    head=subprocess.run([*git,'rev-parse','--verify','HEAD'],env=env,capture_output=True,timeout=30,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if head.returncode or head.stdout.decode('ascii','replace').strip()!=expected:
        return False
    check=subprocess.run([*git,'fsck','--connectivity-only','--no-dangling','HEAD'],
                         env=env,capture_output=True,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if check.returncode:
        return False
    # A killed checkout can have a valid object graph but missing working files.
    status=subprocess.run([*git,'status','--porcelain','--untracked-files=no'],
                          env=env,capture_output=True,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return status.returncode==0 and not status.stdout


def _clone_journal(source, journal, project, expected, marker):
    """Fetch only the selected branch history, then remove the source remote."""
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_NO_REPLACE_OBJECTS='1')
    subprocess.run(['git','--no-replace-objects','clone','--config','core.longpaths=true','--single-branch','--no-tags',
                    '--branch','projects/'+project, '--', _direct(source).as_uri(), str(journal)],
                   env=env,check=True,capture_output=True,timeout=180,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    subprocess.run(['git','-C',str(journal),'remote','remove','origin'],
                   env=env,check=True,capture_output=True,timeout=30,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if not _complete_git(journal, expected):
        raise ValueError('The selected session branch clone is incomplete')
    atomic_write(marker, json.dumps({'version': 1, 'project': project, 'base': expected}, sort_keys=True)+'\n')
    if not _isolated_git(journal, project, expected, marker):
        raise ValueError('The session Git copy has unexpected refs or remotes')


def _isolated_git(journal, project, expected, marker):
    try:
        if (marker.is_symlink() or not marker.is_file() or marker.resolve()!=marker
                or json.loads(marker.read_bytes()) != {'version': 1, 'project': project, 'base': expected}):
            return False
        env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0',
                   GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_NO_REPLACE_OBJECTS='1')
        def git(*args):
            return subprocess.run(['git','-C',str(journal),*args],env=env,check=True,
                                  capture_output=True,timeout=30,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout.decode('utf8').splitlines()
        refs = git('for-each-ref','--format=%(refname)')
        alternate = journal/'.git/objects/info/alternates'
        return (refs == ['refs/heads/projects/'+project] and not git('remote')
                and not alternate.exists() and not alternate.is_symlink())
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _clone_product(source, target, branch, expected, origin, marker):
    """Fetch one product branch; retain origin identity without a fetch refspec."""
    if (not isinstance(branch,str) or (branch and not branch.startswith('refs/heads/'))
            or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})',expected)
            or not origin or any(c in origin for c in '\r\n\0')):
        raise ValueError('A product copy needs its exact revision and origin identity')
    name=branch.removeprefix('refs/heads/') if branch else 'agpk-session'
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0',GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_NO_REPLACE_OBJECTS='1')
    def git(*args):
        return subprocess.run(['git',*args],env=env,check=True,capture_output=True,timeout=180,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if branch:
        git('--no-replace-objects','clone','--config','core.longpaths=true','--single-branch','--no-tags','--branch',name,
            '--',_direct(source).as_uri(),str(target))
        git('-C',str(target),'remote','remove','origin')
    else:
        # A detached source may have no ref for HEAD. Stream only the exact
        # reachable commit graph into a new repo; never add refs to the source.
        source=_direct(source)
        fmt=git('-C',str(source),'rev-parse','--show-object-format').stdout.decode('ascii').strip()
        if fmt not in {'sha1','sha256'}:
            raise ValueError('The source Git object format is unsupported')
        git('init','--object-format='+fmt,str(target))
        git('-C',str(target),'config','--local','core.longpaths','true')
        git('--no-replace-objects','-C',str(source),'cat-file','-e',expected+'^{commit}')
        producer=subprocess.Popen(['git','--no-replace-objects','-C',str(source),'pack-objects','--revs','--stdout'],
                                  env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            producer.stdin.write((expected+'\n').encode('ascii'));producer.stdin.close()
            try:
                subprocess.run(['git','-C',str(target),'index-pack','--stdin'],env=env,stdin=producer.stdout,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=180,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            finally:
                producer.stdout.close()
            if producer.wait(timeout=180):
                raise ValueError('The exact detached product history could not be copied')
        finally:
            if producer.poll() is None:
                producer.kill();producer.wait(timeout=30)
            producer.stderr.close()
        git('-C',str(target),'checkout','-b',name,expected)
        branch='refs/heads/'+name
    git('-C',str(target),'config','--local','remote.origin.url',origin)
    if not _complete_git(target,expected):
        raise ValueError('The selected product branch clone is incomplete')
    atomic_write(marker,json.dumps({'version':1,'base':expected,'branch':branch,'origin':origin},sort_keys=True)+'\n')
    if not _isolated_product(target,expected,marker):
        raise ValueError('The session product copy has unexpected refs or remotes')


def _isolated_product(target, expected, marker, *, established=False):
    try:
        if marker.is_symlink() or not marker.is_file() or marker.resolve()!=marker:
            return False
        value=json.loads(marker.read_bytes())
        if (not isinstance(value,dict) or set(value)!={'version','base','branch','origin'} or value['version']!=1
                or value['base']!=expected or not isinstance(value['branch'],str)
                or not isinstance(expected, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', expected)
                or not value['branch'].startswith('refs/heads/') or not isinstance(value['origin'],str)):
            return False
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM='1',GIT_NO_REPLACE_OBJECTS='1')
        def git(*args, input_bytes=None):
            return subprocess.run(['git','-C',str(target),*args],env=env,input=input_bytes,
                                  capture_output=True,timeout=30,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        refs = git('for-each-ref', '--format=%(refname)%00%(objectname)%00%(objecttype)%00%(symref)')
        remotes = git('remote')
        origin = git('remote', 'get-url', '--all', 'origin')
        fetch = git('config', '--get-all', 'remote.origin.fetch')
        alternate=target/'.git/objects/info/alternates'
        if (refs.returncode or refs.stderr or remotes.returncode or remotes.stdout.splitlines() != [b'origin']
                or origin.returncode or origin.stdout.decode('utf8').splitlines() != [value['origin']]
                or fetch.returncode != 1 or alternate.exists() or alternate.is_symlink()):
            return False
        rows = [line.split('\0') for line in refs.stdout.decode('utf8').splitlines()]
        local = [row for row in rows if row[0] == value['branch']]
        if len(local) != 1 or local[0][2:] != ['commit', '']:
            return False
        tracking = [row for row in rows if row[0] != value['branch']]
        if not tracking:
            return True
        if (not established
                or any(not row[0].startswith('refs/remotes/origin/') or row[2:] != ['commit', '']
                       for row in tracking)):
            return False
        lineage_overrides = (target/'.git/info/grafts', target/'.git/shallow')
        if any(path.exists() or path.is_symlink() for path in lineage_overrides):
            return False
        # Explicit fetches may create tracking names for history already present
        # at isolation. Validate their exact tips against the recorded base.
        revisions = [row[1] for row in tracking] + ['^' + expected]
        outside = git('rev-list', '--max-count=1', '--stdin',
                      input_bytes=('\n'.join(revisions) + '\n').encode('ascii'))
        return outside.returncode == 0 and not outside.stdout and not outside.stderr
    except (OSError,ValueError,subprocess.SubprocessError):
        return False


def _copy_project_authority(source_local, target_local, project):
    """Copy only this project's enrollment and signed-mode verification key."""
    if not isinstance(project,str) or not graph.ID.fullmatch(project):
        raise ValueError('Invalid project authority identifier')
    source = _direct(Path(source_local)/'product-authority')
    target = _direct(Path(target_local)/'product-authority')
    names = {project+'.json', project+'.allowed-signers', project+'.products.allowed-signers'}
    if target.exists() and (not target.is_dir() or any(p.name not in names for p in target.iterdir())):
        raise ValueError('The session authority area contains unrelated data; preserve it')
    for name in sorted(names):
        item = source/name; destination = target/name
        if item.is_symlink() or (item.exists() and (item.resolve()!=item or not item.is_file())):
            raise ValueError('The project authority is indirect or invalid')
        if not item.exists():
            if destination.exists() or destination.is_symlink():
                raise ValueError('The session authority differs from the source')
            continue
        if item.stat().st_size > 1_048_576:
            raise ValueError('The project authority is too large')
        raw = item.read_bytes()
        if item.read_bytes()!=raw:
            raise ValueError('The project authority changed while copying')
        target.mkdir(parents=True,exist_ok=True)
        import experimental_session_checkpoint as checkpoint
        checkpoint._publish(destination, raw)


def _copy_local_product_identity(source_local, target_local, repository):
    """Publish only the selected local product's owner binding before gate installation."""
    from product_identity import LOCAL_ID
    from experimental_session_checkpoint import _publish

    match = LOCAL_ID.fullmatch(repository)
    if match is None:
        return
    relative = Path('product-identities') / (match[1] + '.json')
    source = _direct(Path(source_local) / relative)
    target = _direct(Path(target_local) / relative)
    with source.open('rb') as stream:
        data = stream.read(4097)
    if not data or len(data) > 4096:
        raise ValueError('Invalid owner local product identity size')
    target.parent.mkdir(parents=True, exist_ok=True)
    _publish(target, data)


def _copy_workstation_bindings(source_local, target_local):
    """Fill absent host bindings without replacing an existing session's configuration."""
    from experimental_session_checkpoint import _publish

    for name in ('agpk-agent-profile/host.json', 'agpk-agent-profile/recipe.json', 'product-oracle-tools.json'):
        destination = _direct(Path(target_local) / name)
        if destination.is_file():
            continue
        if destination.exists():
            raise ValueError('The session workstation binding has an unexpected file type')
        source = _direct(Path(source_local) / name)
        if source.is_file():
            data = source.read_bytes()
            destination.parent.mkdir(parents=True, exist_ok=True)
            _publish(destination, data)


def _materialize_lfs(source,journal,*,allow_partial=False):
    """Validate the exact tree and materialize only hash-verified local objects."""
    import experimental_checkpoint_lfs as lfs
    journal=_direct(journal);source_repo=_direct(source.repo)
    commit=lfs._git(journal,'rev-parse','--verify','HEAD').decode('ascii').strip()
    pointers=lfs._pointers(journal,commit,allow_crlf=allow_partial)
    if not pointers:return {'commit':commit,'pointers':[],'missing':[]}
    common=Path(lfs._git(source_repo,'rev-parse','--path-format=absolute','--git-common-dir').decode('utf8').strip())
    cache=_direct(common/'lfs/objects');chosen={};missing=[]
    for item in pointers:
        oid,size=item['oid'],item['size'];target=journal/Path(item['path'])
        if (target.is_symlink() or not target.is_file() or target.resolve()!=target
                or not target.resolve().is_relative_to(journal)):
            raise ValueError('A session LFS file is unavailable or redirected')
        if target.stat().st_size==size and lfs._digest(target)==oid:
            continue
        if lfs._digest(target)!=item['pointerSha256']:
            raise ValueError('A session LFS file differs from its exact committed pointer')
        candidates=(cache/oid[:2]/oid[2:4]/oid,source_repo/Path(item['path']))
        for candidate in candidates:
            if (candidate.is_file() and not candidate.is_symlink() and candidate.resolve()==candidate
                    and candidate.stat().st_size==size and lfs._digest(candidate)==oid):
                chosen[item['path']]=candidate;break
        else:missing.append(item)
    if missing and not allow_partial:
        raise ValueError('Session Git LFS content is unavailable in the local cache: '+', '.join(x['path'] for x in missing[:8]))
    for item in pointers:
        candidate=chosen.get(item['path'])
        if candidate is None:continue
        target=journal/Path(item['path']);temporary=target.parent/('.session-lfs-'+secrets.token_hex(8)+'.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'wb') as out,candidate.open('rb') as inp:
                shutil.copyfileobj(inp,out);out.flush();os.fsync(out.fileno())
            if temporary.stat().st_size!=item['size'] or lfs._digest(temporary)!=item['oid']:
                raise ValueError('A local LFS object changed during session preparation')
            if target.is_symlink() or lfs._digest(target)!=item['pointerSha256']:
                raise ValueError('A session LFS pointer changed during preparation')
            os.replace(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
    subprocess.run(['git','-C',str(journal),'lfs','install','--local','--skip-smudge','--skip-repo'],
                   env=lfs._env(),check=True,capture_output=True,timeout=120,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if chosen:
        # A checkout born with smudging disabled indexed pointer-sized files.
        # Refresh only the materialized entries and enforce the exact original tree.
        expected_tree = lfs._git(journal, 'rev-parse', commit + '^{tree}')
        if lfs._git(journal, 'write-tree') != expected_tree:
            raise ValueError('The isolated index changed before LFS materialization')
        names = b''.join(name.encode('utf8') + b'\0' for name in chosen)
        lfs._git(journal, '--literal-pathspecs', 'add', '--pathspec-from-file=-', '--pathspec-file-nul', data=names)
        if lfs._git(journal, 'write-tree') != expected_tree:
            raise ValueError('Git LFS could not reproduce the original pointer tree in the isolated checkout')
    return {'commit':commit,'pointers':pointers,'missing':missing}


def _complete_dolt(source,local,project,checkpoint):
    try:
        native=DoltNative(source.native.executable,local,project,contract=source.contract)
        if native.head()!=checkpoint or native._working_changes():
            return False
        native.graph_snapshot(checkpoint)
        native.snapshot(checkpoint)
        return True
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        return False


def prepare_copy(repo, project, session, *, synthetic=False, _after_stage=lambda _stage: None):
    """Restore one isolated session from host staging; the source working set is read only."""
    if synthetic is not True:
        raise ValueError('Session isolation is available only to synthetic qualification')
    return _prepare_copy(repo, project, session, retain_backup=False, _after_stage=_after_stage)


def prepare_primary_copy(repo, project, session, product, checkout, quote, *, workspace=None):
    """Prepare a private copy bound to an enrolled product and observed Codex session."""
    import experimental_chat_history as history
    import primary_model_plan
    import product_bootstrap as bootstrap

    repo = Path(supervisor._path(repo))
    checkout = Path(supervisor._path(checkout))
    if not supervisor.enabled(repo, project) or not primary_model_plan.workspace_enabled(repo, project, product):
        raise ValueError('Session isolation requires an active project route for this product')
    package_runtime.verify_projection(repo, project)
    bootstrap._product(repo, project, supervisor.protected_targets(), product, checkout)
    history.find_direct_quote(Path.home() / '.codex/sessions', session, quote)
    history.prompt_generation(repo, project, session)
    if workspace is not None:
        from experimental_session_router import workspace_token
        if workspace != workspace_token(repo, project, session, product, checkout):
            raise ValueError('Workspace identity differs from the requested product and checkout')
    return _prepare_copy(repo, project, session, retain_backup=True, _after_stage=lambda _: None,
                         workspace=workspace)


def _prepare_copy(repo, project, session, *, retain_backup, _after_stage, workspace=None):
    if not assignment_source._bounded(session, assignment_source.THREAD):
        raise ValueError('Use an exact trusted session ID')
    source = ProjectStore(_direct(repo), project)
    current_source_head = source.git('rev-parse','--verify','HEAD').stdout.strip()
    token = workspace or sha256((supervisor._path(source.repo)+'\n'+project+'\n'+session).encode('utf8')).hexdigest()
    area = _direct(source.repo.parent / 'agpk-session-workspaces')
    host = _direct(supervisor.host_state())
    if area == host or area.is_relative_to(host) or host.is_relative_to(area):
        raise ValueError('Session and host-managed staging must be separate')
    area.mkdir(parents=True,exist_ok=True)
    root = _direct(area/token);root.mkdir(exist_ok=True)
    staging = _direct(host/'session-backups');staging.mkdir(parents=True,exist_ok=True)
    backup = _direct(staging/token)
    intent_path = root/'intent.json'
    if intent_path.exists():
        if intent_path.is_symlink():
            raise ValueError('The existing session intent is indirect')
        expected=json.loads(intent_path.read_bytes())
        if (not isinstance(expected,dict) or set(expected)!={'version','session','project','source','gitHead','doltCheckpoint','backup','idPrefix'}
                or expected['version']!=1 or expected['session']!=session or expected['project']!=project
                or expected['source']!=str(source.repo) or expected['backup']!=str(backup)
                or not assignment_source._bounded(expected['gitHead'],assignment_source.COMMIT)
                or source.point_at(expected['gitHead'])!=expected['doltCheckpoint']
                or not source.native.contains(expected['doltCheckpoint'])):
            raise ValueError('The existing session intent differs; preserve it for review')
        source_head,checkpoint=expected['gitHead'],expected['doltCheckpoint']
        prefix=_prefix(source,host,token,expected=expected['idPrefix'])
    else:
        if any(root.iterdir()) or backup.exists():
            raise ValueError('Unclaimed session or host staging data already exists; preserve it')
        source.require_readable()
        source_head=current_source_head
        checkpoint=source.point_at(source_head)
        if checkpoint is None or source.native.head()!=checkpoint:
            raise ValueError('The source Git and saved Dolt checkpoint must agree')
        prefix=_prefix(source,host,token)
        _after_stage('prefix-reserved')
        expected={'version':1,'session':session,'project':project,'source':str(source.repo),
                  'gitHead':source_head,'doltCheckpoint':checkpoint,'backup':str(backup),'idPrefix':prefix}
        atomic_write(intent_path,json.dumps(expected,sort_keys=True)+'\n')
    _after_stage('intent')
    journal = _direct(root/'journal');local = _direct(root/'local'); git_marker = _direct(root/'git-isolation.json')
    ready_path=root/'ready.json'
    if ready_path.exists():
        if (ready_path.is_symlink() or json.loads(ready_path.read_bytes()) !=
                {'version':1,'gitHead':source_head,'doltCheckpoint':checkpoint}
                or not (journal/'.git').is_dir() or not _isolated_git(journal,project,source_head,git_marker)):
            raise ValueError('The prepared session is incomplete; preserve it for recovery')
        session_store=ProjectStore(journal,project);session_store.require_readable()
        settings=local/'paths.json'
        if (settings.is_symlink() or settings.resolve()!=settings
                or json.loads(settings.read_bytes()).get('idPrefix')!=prefix):
            raise ValueError('The prepared session ID range changed')
        if (session_store.git('merge-base','--is-ancestor',source_head,'HEAD',check=False).returncode
                or not session_store.native.contains(checkpoint)):
            raise ValueError('The existing session moved outside its original history')
        package_runtime.verify_projection(journal,project)
        _copy_workstation_bindings(source.local, local)
        return {'status':'ready','sessionRoot':str(root),'gitHead':source_head,'doltCheckpoint':checkpoint,
                'idPrefix':prefix,'published':False,'admission':False}
    if journal.exists() and (not _complete_git(journal,source_head)
                             or not _isolated_git(journal,project,source_head,git_marker)):
        _quarantine(journal,root)
        if git_marker.exists(): _quarantine(git_marker,root)
    if not journal.exists():
        if git_marker.exists(): _quarantine(git_marker,root)
        if current_source_head != source_head:
            raise ValueError('The source moved before the session Git copy was created; restart from the new snapshot')
        _clone_journal(source.repo,journal,project,source_head,git_marker)
    if not _complete_git(journal,source_head):
        raise ValueError('The session Git clone is incomplete; retry to quarantine it')
    _materialize_lfs(source,journal)
    _after_stage('git-clone')
    local.mkdir(exist_ok=True)
    _copy_workstation_bindings(source.local, local)
    for name in ('paths.json','architecture-lean.json'):
        src,dst=source.local/name,local/name
        if src.is_file() and not dst.exists():shutil.copy2(src,dst)
    settings=local/'paths.json'
    if not settings.is_file() or settings.is_symlink() or settings.resolve()!=settings:
        raise ValueError('The session path settings are unavailable or indirect')
    settings_data=json.loads(settings.read_bytes())
    if not isinstance(settings_data,dict):
        raise ValueError('The session path settings are invalid')
    settings_data['idPrefix']=prefix
    atomic_write(settings,json.dumps(settings_data,ensure_ascii=False,indent=2)+'\n')
    for name in ('dolt/runtime',):
        src,dst=source.local/name,local/name
        if src.is_dir() and not dst.exists():shutil.copytree(src,dst)
    _copy_project_authority(source.local,local,project)
    dolt = _direct(local/'dolt/projects'/project/'repository');dolt.parent.mkdir(parents=True,exist_ok=True)
    if dolt.exists() and not _complete_dolt(source,local,project,checkpoint):
        _quarantine(dolt,dolt.parent)
    if not dolt.exists():
        if backup.exists() and not (backup/'manifest').is_file():
            _quarantine(backup,staging)
        if not backup.exists():
            source.require_readable()
            if source.native.head() != checkpoint:
                raise ValueError('The source moved before the session snapshot was captured; restart from the new snapshot')
            backup.mkdir()
            source.native._run('backup','sync-url',backup.as_uri(),timeout=120)
        _after_stage('host-backup')
        try:
            source.native._run('clone','--branch','working','--single-branch',backup.as_uri(),str(dolt),
                               cwd=dolt.parent,timeout=120)
        except (DoltError,OSError,subprocess.SubprocessError) as error:
            if dolt.exists():_quarantine(dolt,dolt.parent)
            if backup.exists():_quarantine(backup,staging)
            raise ValueError('The incomplete session clone and host snapshot were quarantined; retry') from error
        if not _complete_dolt(source,local,project,checkpoint):
            _quarantine(dolt,dolt.parent)
            _quarantine(backup,staging)
            raise ValueError('The cloned session checkpoint is incomplete; host snapshot was quarantined for retry')
    _after_stage('dolt-clone')
    releases,_ = package_runtime.state_release_dir(source.repo)
    package_runtime.install_projection(journal,project,releases)
    package_runtime.verify_projection(journal,project)
    session_store=ProjectStore(journal,project);session_store.require_readable()
    if (session_store.point_at('HEAD') != checkpoint or session_store.native.head() != checkpoint
            or session_store.native._working_changes()):
        raise ValueError('The isolated copy does not match the clean saved checkpoint')
    _after_stage('verified')
    if not retain_backup and backup.exists():
        # Never delete any computed path without checking its final direct parent.
        if _direct(backup).parent != staging or backup.name != token:
            raise ValueError('The host backup is outside its owned staging directory')
        shutil.rmtree(backup)
    atomic_write(ready_path,json.dumps({'version':1,'gitHead':source_head,'doltCheckpoint':checkpoint})+'\n')
    return {'status':'ready','sessionRoot':str(root),'gitHead':source_head,'doltCheckpoint':checkpoint,
            'idPrefix':prefix,'published':False,'admission':False}


def recover_graph_checkpoint(repo, project, product, *, original_git, saved_dolt, edit, synthetic=False):
    """Recover only an exact additive graph checkpoint in an isolated synthetic session."""
    if synthetic is not True:
        raise ValueError('Session checkpoint recovery is available only to synthetic qualification')
    from experimental_task_graph import scoped_edit
    repo = _direct(repo)
    store = ProjectStore(repo,project)
    with SaveLock(store.local/'save.lock',report=False):
        package_runtime.verify_projection(repo,project)
        store.require_readable()
        if store.contract is not None:
            raise ValueError('Native extension recovery needs independent complete-table qualification')
        if store.point_at(original_git) != saved_dolt:
            raise ValueError('The original Git commit does not pin the expected Dolt checkpoint')
        current,working,parents = store.native.scope_position()
        if store.native._working_changes():
            raise ValueError('Preserve unexpected session working rows before recovery')
        if current == saved_dolt or parents != (saved_dolt,):
            raise ValueError('The session checkpoint is not one exact child of the saved revision')
        old_nodes,old_edges=store.native.graph_snapshot(saved_dolt)
        new_nodes,new_edges=store.native.graph_snapshot(current)
        expected_nodes,expected_edges=scoped_edit(old_nodes,old_edges,product,edit)
        compact=lambda rows:sorted(graph.compact(row) for row in rows)
        if compact(new_nodes)!=compact(expected_nodes) or compact(new_edges)!=compact(expected_edges):
            raise ValueError('The saved session graph differs from the exact reviewed draft')
        summary,=store.native._queries([f"SELECT * FROM DOLT_DIFF_SUMMARY('{saved_dolt}', '{current}')"])
        if ({row.get('to_table_name') for row in summary} != {'dependency_nodes','dependency_edges'}
                or any(row.get('schema_change') or row.get('diff_type') != 'modified' for row in summary)):
            raise ValueError('The session checkpoint contains rows outside the task graph')
        git_head=store.git('rev-parse','HEAD').stdout.strip()
        if git_head != original_git:
            parent=store.git('rev-parse',git_head+'^').stdout.strip()
            paths=store.git('diff-tree','--no-commit-id','--name-only','-r',git_head).stdout.splitlines()
            if (parent != original_git or store.point_at(git_head) != current
                    or paths != [f'projects/{project}/index/dolt-head.json']):
                raise ValueError('The session Git head differs from the recovered checkpoint')
            return {'status':'already-saved','journalCommit':git_head,'doltCommit':current,'published':False}
        store.enable_dependency_graph()
        result=scoped_save.commit(repo,project,store,{'version':1,'gitHead':git_head,'paths':[],
                    'dolt':{'base':saved_dolt,'working':working}},'Save recovered session graph',
                    store.git,lambda *_args,**_kwargs:None)
        return {'status':'saved',**result,'published':False}

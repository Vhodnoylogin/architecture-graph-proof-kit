"""Select and verify a session's private journal and product checkout."""
from hashlib import sha256
from importlib import import_module
from importlib import util
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import cycle_supervisor as supervisor
import experimental_chat_history as history
import experimental_primary_operations as operations
import experimental_session_isolation as isolation
from durable_file import durable_directory, durable_replace, flush_directory
from package_runtime import verify_projection
from save_lock import SaveLock
from storage_io import atomic_write


def _route_path(repo,project,session):
    source=Path(supervisor._path(repo))
    token=sha256((str(source)+'\n'+project+'\n'+session).encode('utf8')).hexdigest()
    return source,token,supervisor.host_state()/'session-routes'/(token+'.json')


def workspace_token(repo, project, session, product, source_checkout):
    identity = [supervisor._path(repo), project, session, product, supervisor._path(source_checkout)]
    return sha256(json.dumps(identity, ensure_ascii=True, separators=(',', ':')).encode('ascii')).hexdigest()


def _read_record(path):
    if path.resolve()!=path or path.is_symlink() or not path.is_file() or path.stat().st_size>8192:
        raise ValueError('The session route is indirect or invalid')
    record = json.loads(path.read_bytes())
    if not isinstance(record, dict):
        raise ValueError('Invalid session route record')
    return record


def _active_record(repo, project, session, *, allow_pending=False):
    if not isinstance(session, str) or not session:
        return None
    source, token, path = _route_path(repo, project, session)
    if not path.exists() and not path.is_symlink():
        if path.with_suffix('.lock').exists() and not allow_pending:
            raise ValueError('This session isolation is still being prepared; retry the isolate request')
        return None
    return source, token, _read_record(path)


def resolve(repo,project,session,*,allow_pending=False):
    """Return only a host-bound route for the exact hook session."""
    selection = _active_record(repo, project, session, allow_pending=allow_pending)
    if selection is None:
        return None
    source, token, record = selection
    import primary_model_plan
    if not (operations.enabled(source, project) or primary_model_plan.workspace_enabled(source, project, record.get('product'))):
        raise ValueError('The active session route is disabled; preserve its isolated work')
    return _verified_route(source, project, session, token, record)


def resolve_binding(repo, project, session):
    """Check workspace identity only for operations with independently checked artifacts."""
    selection = _active_record(repo, project, session)
    if selection is None:
        return None
    source, token, record = selection
    _workspace_root(source, project, session, token, record)
    return record


def _workspace_root(source, project, session, token, route):
    expected={'version','session','project','source','journal','product','checkout','sourceCheckout','productCommit'}
    if (set(route)!=expected or route['version']!=1 or not isinstance(route['product'], str)
            or not isinstance(route['sourceCheckout'], str) or route['session']!=session
            or route['project']!=project or route['source']!=str(source)):
        raise ValueError('The session route does not match its protected host binding')
    area = source.parent / 'agpk-session-workspaces'
    root = area / token
    if route['journal'] != supervisor._path(root / 'journal'):
        root = area / workspace_token(source, project, session, route['product'], route['sourceCheckout'])
    ready = root / 'ready.json'
    if (root.resolve() != root or ready.is_symlink() or not ready.is_file()
            or (root / 'journal').resolve() != root / 'journal'
            or (root / 'product').resolve() != root / 'product'
            or route['journal'] != supervisor._path(root / 'journal')
            or route['checkout'] != supervisor._path(root / 'product')):
        raise ValueError('The session route does not match its protected host binding')
    return root


def _verified_route(source, project, session, token, route):
    root = _workspace_root(source, project, session, token, route)
    session_repo=Path(route['journal']);checkout=Path(route['checkout'])
    ready=json.loads((root/'ready.json').read_bytes())
    if (not isinstance(ready, dict)
            or not isolation._isolated_git(session_repo, project, ready.get('gitHead'), root/'git-isolation.json')):
        raise ValueError('The session journal Git state does not match its isolation record; preserve it for recovery')
    if not isolation._isolated_product(checkout, route['productCommit'], root/'product-isolation.json',
                                       established=True):
        raise ValueError('The session product Git state does not match its isolation record; preserve it for recovery')
    verify_projection(session_repo, project, core_only=True)
    spec=util.spec_from_file_location('isolated_product_gate',session_repo/'infrastructure/deploy/tools/product-gate.py')
    if spec is None or spec.loader is None:raise ValueError('The isolated product gate is unavailable')
    gate=util.module_from_spec(spec);spec.loader.exec_module(gate)
    gate.require_binding(gate.Checkout(checkout),session_repo,project,route['product'])
    isolation._copy_workstation_bindings(source.parent/'local', session_repo.parent/'local')
    return route


def create(repo,project,session,product,checkout,quote, *, primary=False):
    """Bind the observed user turn to its local product and journal copy."""
    source,token,route_path=_route_path(repo,project,session)
    with SaveLock(route_path.with_suffix('.lock'),report=False):
        return _create_locked(source,token,route_path,project,session,product,checkout,quote, primary=primary)


def _create_locked(source,token,route_path,project,session,product,checkout,quote, *, primary=False):
    import primary_model_plan
    if primary and not primary_model_plan.workspace_enabled(source, project, product):
        raise ValueError('Private session isolation is disabled for this product')
    if not primary and not operations.enabled(source,project):
        raise ValueError('The non-admitting session isolation experiment is disabled')
    # The active selection is replaced only after the destination is ready. Each
    # product keeps its own private checkout, proofs, Git index and working rows.
    selected_key = workspace_token(source, project, session, product, checkout)
    saved_path = route_path.parent / token / (selected_key + '.json')
    existing = None
    if saved_path.exists() or saved_path.is_symlink():
        existing = _verified_route(source, project, session, token, _read_record(saved_path))
    elif route_path.exists() or route_path.is_symlink():
        active = _read_record(route_path)
        if active.get('product') == product and active.get('sourceCheckout') == str(checkout):
            existing = _verified_route(source, project, session, token, active)
    if existing:
        if existing['product']!=product or existing['sourceCheckout']!=str(checkout):
            raise ValueError('The stored selection belongs to a different checkout')
        if not route_path.is_file() or _read_record(route_path) != existing:
            history.find_direct_quote(Path.home()/'.codex/sessions', session, quote)
            generation = history.prompt_generation(source, project, session)
            _observe_selection(source, project, session, existing['journal'], generation)
            atomic_write(route_path, json.dumps(existing, sort_keys=True)+'\n')
        result={'status':'ready','journal':existing['journal'],'checkout':existing['checkout'],
                'published':False,'admission':False}
        import experimental_partial_lfs
        if experimental_partial_lfs.enabled(existing['journal'],project):
            result['lfs']=experimental_partial_lfs.status(existing['journal'],project,existing['checkout'])
        return result
    verify_projection(source,project)
    sessions=Path.home()/'.codex/sessions'
    history.find_direct_quote(sessions,session,quote)
    before=history.snapshot(sessions,session)
    generation=history.prompt_generation(source,project,session)
    if primary:
        prepared = isolation.prepare_primary_copy(source, project, session, product, checkout, quote,
                                                  workspace=selected_key if route_path.exists() else None)
    else:
        if route_path.exists():
            raise ValueError('Use the primary isolate operation to select another product')
        prepared = isolation.prepare_copy(source, project, session, synthetic=True)
    root=Path(prepared['sessionRoot']);journal=root/'journal';local=root/'local';target=root/'product'
    original=Path(supervisor._path(checkout))
    if os.name=='nt' and original.drive.startswith('\\\\'):
        raise ValueError('The product source must be a local checkout')
    gate=import_module('product-gate');original_checkout=gate.Checkout(original)
    base=original_checkout.head()
    origin=original_checkout.text('remote','get-url','origin')
    marker=root/'product-isolation.json'; branch=original_checkout.branch()
    if target.exists() and (not isolation._complete_git(target,base)
                            or not isolation._isolated_product(target,base,marker)):
        isolation._quarantine(target,root)
        if marker.exists(): isolation._quarantine(marker,root)
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file',GIT_TERMINAL_PROMPT='0',GIT_LFS_SKIP_SMUDGE='1',
               GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
    if not target.exists():
        if marker.exists(): isolation._quarantine(marker,root)
        isolation._clone_product(original,target,branch,base,origin,marker)
    if not isolation._complete_git(target,base):
        raise ValueError('The session product copy is incomplete; retry to quarantine it')
    import experimental_partial_lfs
    partial=experimental_partial_lfs.enabled(source,project)
    if partial:
        flag=local/'agpk-experiments/session-partial-lfs.json';flag.parent.mkdir(parents=True,exist_ok=True)
        atomic_write(flag,json.dumps({'version':1,'project':project,'mode':'synthetic-partial-lfs'})+'\n')
    inventory=isolation._materialize_lfs(SimpleNamespace(repo=original),target,allow_partial=partial)
    lfs_status=experimental_partial_lfs.record(journal,project,target,inventory) if partial else None
    if original_checkout.head()!=base:
        raise ValueError('The source product changed while making the session copy')
    flag=local/'agpk-experiments/primary-plan.json';flag.parent.mkdir(parents=True,exist_ok=True)
    if flag.resolve()!=flag or flag.is_symlink():raise ValueError('The session experiment flag is indirect')
    if operations.enabled(source, project):
        atomic_write(flag,json.dumps({'version':1,'project':project,'mode':'non-admitting-primary-plan'})+'\n')
    import experimental_session_admission
    if experimental_session_admission.enabled(source,project):
        atomic_write(local/'agpk-experiments/primary-edit.json',json.dumps(
            {'version':1,'project':project,'mode':'session-local-edit-only'})+'\n')
    if primary_model_plan.enabled(source,project):
        atomic_write(local/'agpk-experiments/primary-w4.json',json.dumps(
            {'version':1,'project':project,'mode':'verified-primary-w4'})+'\n')
    import experimental_session_checkpoint
    if experimental_session_checkpoint.enabled(source,project):
        atomic_write(local/'agpk-experiments/session-checkpoint.json',json.dumps(
            {'version':1,'project':project,'mode':'synthetic-checkpoint'})+'\n')
    if primary:
        binding = gate.require_binding(original_checkout, source, project, product)
        isolation._copy_local_product_identity(source.parent / 'local', local, binding['repository'])
    supervisor.enable(journal,project)
    subprocess.run([os.fspath(Path(os.sys.executable)),str(journal/'infrastructure/deploy/tools/product-gate.py'),
                    'install',product,'--product-checkout',str(target)],cwd=journal,env=env,
                   check=True,capture_output=True,timeout=180,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if history.prompt_generation(source,project,session)!=generation or history.snapshot(sessions,session)!=before:
        raise ValueError('The user history changed while making the isolated session')
    _observe_selection(source, project, session, journal, generation)
    route={'version':1,'session':session,'project':project,'source':str(source),'journal':supervisor._path(journal),
           'product':product,'checkout':supervisor._path(target),'sourceCheckout':supervisor._path(checkout),'productCommit':base}
    route_path.parent.mkdir(parents=True,exist_ok=True)
    if route_path.resolve()!=route_path or route_path.is_symlink():raise ValueError('The host session route is indirect')
    if primary:
        # Retain older single-product installations when first switching away.
        if route_path.exists():
            old = _read_record(route_path)
            old_key = workspace_token(source, project, session, old['product'], old['sourceCheckout'])
            _retain_selection(route_path.parent / token / (old_key + '.json'), old)
        _retain_selection(saved_path, route)
    atomic_write(route_path,json.dumps(route,sort_keys=True)+'\n')
    result={'status':'ready','journal':route['journal'],'checkout':route['checkout'],'productCommit':base,
            'sourceWorkingChangesCopied':False,'published':False,'admission':False}
    if lfs_status is not None:result['lfs']=lfs_status
    return result


def _retain_selection(path, route):
    if path.exists() or path.is_symlink():
        if _read_record(path) != route:
            raise ValueError('The retained workspace identity changed')
        return
    if path.resolve() != path:
        raise ValueError('The retained workspace identity must be direct')
    text = json.dumps(route, sort_keys=True) + '\n'
    folder = path.parent
    if folder.exists():
        atomic_write(path, text)
        return
    # Under the session lock, publish the first record together with its directory.
    # Recovery treats even an empty published directory as evidence of a lost route.
    durable_directory(folder.parent)
    with TemporaryDirectory(dir=folder.parent, prefix='.selection-') as pending:
        staged = Path(pending) / path.name
        atomic_write(staged, text)
        if _read_record(staged) != route or folder.exists() or folder.is_symlink():
            raise ValueError('The first retained selection changed during publication')
        flush_directory(staged.parent)
        durable_replace(staged.parent, folder)


def _observe_selection(source, project, session, journal, generation):
    with supervisor.database() as db:
        observed=db.execute("SELECT turn, observed FROM sessions WHERE repo=? AND project=? AND client='codex' "
                            "AND session=? AND event='UserPromptSubmit' ORDER BY rowid DESC LIMIT 1",
                            (str(source),project,supervisor._session(session))).fetchone()
        if not observed or observed['turn']!=generation['turnSha256']:
            raise ValueError('The observed user turn changed during session handoff')
        db.execute('INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (supervisor._path(journal),project,'codex',supervisor._session(session),observed['turn'],
                    'UserPromptSubmit',observed['observed']))

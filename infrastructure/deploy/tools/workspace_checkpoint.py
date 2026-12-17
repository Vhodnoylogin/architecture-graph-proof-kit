"""Publish only reviewed, create-only task files. No remote operations."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import random
import time
import json
import sys

from durable_file import durable_bytes
from federated_graph import graph_request
from graph_layout import OLD_SNAPSHOT, select
from federated_graph_sources import SNAPSHOT, MANIFEST, GitTree
from resource_manager import singleton
from workspace_layout import child, git, write
from workspace_storage import stamp, PERSISTENT
from workspace_task import fingerprint


@contextmanager
def writer(project, timeout=420):
    """Wait outside the transaction. Retrying a busy lock never repeats writes."""
    deadline = time.monotonic()+timeout
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(singleton('checkpoint-'+project))
                break
            except BlockingIOError as exc:
                if time.monotonic()>=deadline:
                    raise BlockingIOError('Journal busy. Repeat the same request to resume') from exc
                time.sleep(random.uniform(.08,.24))
        yield


def _blob(repo, path):
    return GitTree(repo,git(repo,'rev-parse','HEAD')).blob(path,optional=True)


def _apply(repo, updates, base=None):
    tree = GitTree(repo,base or git(repo,'rev-parse','HEAD'))
    if base and git(repo,'rev-parse','HEAD')!=base:
        raise ValueError('Rebuild the checkpoint on the current revision')
    for name, data in updates.items():
        path = child(repo,name)
        old = tree.blob(name,optional=True)
        if path.exists():
            if path.read_bytes()==data:
                continue
            if old is None or path.read_bytes()!=old:
                raise ValueError('Preserve unrelated draft: '+name)
        elif old is not None:
            raise ValueError('Preserve local deletion: '+name)
        durable_bytes(path,data)


def _save_local(repo, scope, message, updates):
    import save
    if save.REPO.resolve() != repo:
        raise ValueError('Run workspace.py from the installed project journal')
    original = sys.argv
    try:
        sys.argv = ['save.py','--local-only','--scope='+str(scope),message]
        def prepare(spec):
            if set(spec['paths']) - updates.keys():
                raise ValueError('Unexpected staged path in journal request')
            # Under the existing journal save lock. Never claim other writers' Dolt rows.
            from scoped_save import _retained_report
            paths = spec['paths']
            if any('/knowledge/task-results/task-' in name for name in paths):
                store = save.versioned_store()
                if store and store.direct and store.native._working_changes():
                    pair = _retained_report(save.P.project_id,paths)
                    if pair and pair[0] is None:
                        from scoped_save import _task_delta
                        _task_delta(GitTree(repo,spec['gitHead']),save.P.project_id,pair[1],pair[2],
                                    {k:updates[k] for k in paths})
                        spec.update(preserveDolt=store.native.retained_position(),
                                    reviewedFiles={k:sha256(updates[k]).hexdigest() for k in paths})
            _apply(repo,updates,spec['gitHead'])
        from contextlib import redirect_stdout
        with redirect_stdout(sys.stderr), save.journal_git_environment():
            if save._main(prepare_scope=prepare):
                raise ValueError('Inspect the journal save diagnostics and retry')
    finally:
        sys.argv = original


def _checkpoint(task,role,updates,base):
    repo = task.layout.paths[role]
    tree = GitTree(repo,base)
    paths = [name for name,data in updates.items() if tree.blob(name,optional=True)!=data]
    if paths:
        staged = git(repo,'diff','--cached','--name-only','-z').split('\0')[:-1]
        for name in staged:
            if role=='journal' and name not in updates:
                continue
            if (role=='journal' or name not in paths or
                    git(repo,'rev-parse',':'+name) != git(repo,'hash-object','--no-filters','--',name)
                    or child(repo,name).read_bytes() != updates[name]):
                raise ValueError('Leave the existing index intact')
        if any(name.startswith('-') or ':' in name for name in paths):
            raise ValueError('Use literal destination paths')
        message = 'Checkpoint workspace task '+task.id
        if role=='journal':
            scope = child(task.layout.paths['state'],'scopes/'+task.id+'.json')
            write(scope,dict(version=1,gitHead=base,paths=paths))
            _save_local(repo,scope,message,updates)
        else:
            _apply(repo,updates,base)
            git(repo,'--literal-pathspecs','add','--',*paths)
            git(repo,'--literal-pathspecs','commit','--only','-m',message,'--',*paths)
    for name,data in updates.items():
        if _blob(repo,name)!=data:
            raise ValueError('Read back the saved bytes before cleanup: '+name)
    return git(repo,'rev-parse','HEAD')


def _encode(data):
    return (json.dumps(data,ensure_ascii=True,indent=2)+'\n').encode()


def _insert(entries,row):
    if row in entries:
        return
    if 'id' in row and any(e['id']==row['id'] for e in entries):
        raise ValueError('A result with this identity has different content')
    entries.append(row)


def _verify_child(repo,parent,revision,updates):
    if git(repo,'show','-s','--format=%P',revision)!=parent:
        raise ValueError('Unexpected intervening product revision')
    changed = set(git(repo,'diff','--no-renames','--name-only','-z',parent,revision).split(chr(0))[:-1])
    records = git(repo,'diff','--no-renames','--raw','-z',parent,revision).split(chr(0))
    for record in records[:-1:2]:
        old,new = record[1:].split()[:2]
        if (old!='000000' and old!=new) or (old=='000000' and new!='100644'):
            raise ValueError('Unexpected mode change in product checkpoint')
    tree = GitTree(repo,revision)
    if not changed or not changed<=updates.keys() or any(
            tree.blob(k,optional=True)!=data for k,data in updates.items()):
        raise ValueError('Product revision differs from checkpoint intent')


def checkpoint(task,spec):
    """The model supplies the meaning, scope, exact outputs and applicable product features."""
    with task.locked(), writer(task.layout.project):
        return _record_result(task,spec)


def _record_result(task,spec):
    t = task.load()
    if t['phase'] != 'active':
        raise ValueError('Cannot change a sealed result')
    if 'request' in t and t['request'] != spec:
        old = t['request']
        if (not isinstance(spec,dict) or old.get('summary')!=spec.get('summary')
                or old.get('captures',[])!=spec.get('captures',[])
                or old.get('files',[])!=spec.get('files',[]) or old.get('checks',[])!=spec.get('checks',[])
                or any(old['features'][r]!=spec.get('features',{}).get(r) for r in t.get('applied',{}))):
            raise ValueError('Keep the committed portion and use a follow-up task for replacement')
        t['request'] = spec
    root = task.root(t)
    paths = task.layout.paths
    project = task.layout.project
    prefix = 'projects/'+project+'/'
    title = spec['summary']
    if not isinstance(title,str) or not title.strip() or len(title)>500:
        raise ValueError('Supply a concise factual summary')
    if set(spec['features']) != set(t['products']):
        raise ValueError('Every affected product needs an owned feature')
    key = 'task-'+t['instance']
    packets = {role:{} for role in ['journal',*t['products']]}
    from workspace_media import preserve
    from product_description import gate
    gate(task.layout,t,spec.get('files',[]))
    durable = preserve(task,t,spec.get('captures',[]))
    targets = set()
    for file in spec.get('files',[]):
        role,src,dst = file['role'],file['from'],file['to']
        group, = [g for g in t['groups'].values() if src in g['files']]
        if group['category'] not in PERSISTENT or role not in packets:
            raise ValueError('Classify persistent outputs first')
        allowed = task.layout.manifest['destinations'][group['category']]
        if role not in allowed or not any(dst.startswith(d+'/') for d in allowed[role]):
            raise ValueError('Destination outside storage policy')
        path = child(root,src)
        if stamp(path)!=group['files'][src]:
            raise ValueError('Source changed after classification')
        data = path.read_bytes()
        if sha256(data).hexdigest()!=group['files'][src][-1]:
            raise ValueError('Source changed during read')
        name = (prefix if role=='journal' else '')+dst
        target = child(paths[role],name)
        reserved = (SNAPSHOT,OLD_SNAPSHOT,prefix+MANIFEST,prefix+'index/journal-graph.json',
                    prefix+'knowledge/task-results/'+key+'.json')
        if (src in durable or target in targets or
                name.casefold() in {k.casefold() for k in reserved}):
            raise ValueError('Duplicate or reserved output')
        if target.exists() and target.read_bytes()!=data:
            raise ValueError('Refusing to replace existing output')
        targets.add(target)
        packets[role][name] = data
        durable[src] = dict(role=role,path=name,sha256=sha256(data).hexdigest())
    from workflow_entry import policies,validate
    from product_source_graph import _supporting_path
    from pathlib import PurePosixPath
    controls=policies(paths['journal'],project)
    for role in t['products']:
        names=[n for n in packets[role] if not _supporting_path(PurePosixPath(n))]
        if names and controls.get(role,{}).get('workflow',1)>=3:
            validate(task.layout,t,role,paths[role],names)
            raise ValueError('Use staged implementation verification for modeled source, then checkpoint evidence')
    bases = {r:git(paths[r],'rev-parse','HEAD') for r in packets}
    journal_tree = GitTree(paths['journal'],bases['journal'])
    manifest = json.loads(journal_tree.blob(prefix+MANIFEST))
    index = json.loads(journal_tree.blob(prefix+'index/journal-graph.json'))
    if spec.get('checks'):
        from journal_assignment import attach
        attach(index,t,spec['checks'],key)
    for role, feature in spec['features'].items():
        if role in t.get('applied',{}) and t['applied'][role]!=bases[role]:
            raise ValueError('Product advanced after checkpoint. Reconcile the saved result before retry')
        item, = [r for r in manifest['products'] if r['id']==role]
        if item['mode']!='snapshot' or item['commit'] not in (bases[role],t.get('base',bases)[role]):
            raise ValueError('Reconcile the graph pin for '+role)
        repo = paths[role]
        tree = GitTree(repo,bases[role])
        snapshot = select(tree.entry)[0]
        graph = json.loads(tree.blob(snapshot))
        if not any(n['id']==feature and n['kind']=='feature' for n in graph['nodes']):
            raise ValueError('Target must be a feature')
        if graph['product'] != role or not any(e['relation']=='belongs-to' and e['source_id']==feature
                and e['target_id']==role for e in graph['edges']):
            raise ValueError('Select an owned feature')
        node = key+'-'+fingerprint(role)[:8]
        _insert(graph['nodes'],dict(id=node,kind='observation',payload=dict(title=title,
            commit=t.get('base',bases)[role],artifact=fingerprint([role,feature,title,t['instance']]),locator='workspace/'+key)))
        _insert(graph['edges'],dict(relation='observed-on',source_id=node,target_id=feature))
        packets[role][snapshot]=_encode(graph)
    if 'request' not in t:
        for role in t['products']:
            if t['context']['contexts'][role]['commit'] != bases[role]:
                raise ValueError('Review intervening product commits before checkpoint')
        if any(git(paths[r],'status','--porcelain=v1') for r in packets if r!='journal'):
            raise ValueError('Save pre-existing drafts or use an isolated checkout')
        t.update(request=spec,base=bases)
        task.save(t)
    pins = {}
    for role in spec['features']:
        if t['base'][role]!=bases[role] and role not in t.get('applied',{}):
            # Recovery between Git commit and task-state persistence. Only
            # accept the exact single child with the requested writes.
            _verify_child(paths[role],t['base'][role],bases[role],packets[role])
        pins[role] = _checkpoint(task,role,packets[role],bases[role])
        if pins[role]!=bases[role]:
            _verify_child(paths[role],bases[role],pins[role],packets[role])
        t.setdefault('applied',{})[role] = pins[role]
        task.save(t)
    for role,pin in pins.items():
        item, = [r for r in manifest['products'] if r['id']==role]
        if item['mode']!='snapshot' or item['commit'] not in (pin,t['base'][role]):
            raise ValueError('Reconcile the graph pin for '+role)
        if len(packets[role])>1:
            item.pop('implementationCommit',None)
        item['commit']=pin
        _insert(index['edges'],dict(source=key,relation='references',target='@graph/'+role))
    report = 'knowledge/task-results/'+key+'.json'
    body = _encode(dict(task=task.id,summary=title,products=pins,artifacts=durable,
                        worktree=t.get('checkout',{}).get('id'),
                        reviews=t.get('reviews',{}),workflowEntry=t.get('workflowEntry',{}),
                        **{k:t[k] for k in ('testProposals','previousTestProposals') if t.get(k)},
                        **({'assignment':t['plan']} if spec.get('checks') else {}),
                        context=t['context'],features=spec['features'],checks=spec.get('checks',[])))
    _insert(index['nodes'],dict(id=key,kind='evidence',title=title,
            source=dict(path=report,sha256=sha256(body).hexdigest())))
    _insert(index['edges'],dict(source=project,relation='contains',target=key))
    packets['journal'].update({prefix+report:body,prefix+MANIFEST:_encode(manifest),
                               prefix+'index/journal-graph.json':_encode(index)})
    revision = _checkpoint(task,'journal',packets['journal'],bases['journal'])
    doc = refresh(task,revision)
    generation = doc['generation']
    from chat_activity import graph_context
    for role in pins:
        view = graph_context(paths['journal'],project,['graph-context',role,'@journal/'+key])
        if '@journal/'+key not in view.get('journalLinks',[]):
            raise ValueError('The receiving product cannot resolve this exact result')
        if view['generation']!=generation or view['pinnedProductCommit']!=pins[role]:
            raise ValueError('Reconcile the recipient graph and retry')
    from federated_graph import local_store
    published = local_store(paths['journal'],project,paths.get('graph'))
    entries = {node['id']:node for node in doc['graph']['journalGraph']['nodes']}
    if (published.current()!=generation or doc['journalCommit']!=revision
            or entries.get('@journal/'+key,{}).get('sourceStatus')!='verified'
            or git(paths['journal'],'rev-parse','HEAD')!=revision):
        raise ValueError('Read back the exact journal evidence before finalizing')
    t.update(preserved=durable,verified=dict(journal='@journal/'+key,products=spec['features']),
             savedJournal=revision)
    task.save(t)
    return t['verified']


def refresh(task,revision):
    from federated_graph import local_store
    paths,project = task.layout.paths,task.layout.project
    if 'graph' in paths:
        from federated_graph import local_store,build
        store = local_store(paths['journal'],project,paths['graph'])
        generation,serial = store.refresh_token()
        bindings = {r:str(paths[r]) for r in task.layout.manifest['products']}
        refreshed = build(paths['journal'],project,revision,bindings,store)
        store.switch(refreshed['generation'],generation,paths['journal'],refresh_serial=serial)
    else:
        refreshed = graph_request(paths['journal'],project,['graph-refresh'])
    if refreshed['journalCommit']!=revision:
        raise ValueError('Journal advanced, repeat the checkpoint for readback')
    store = local_store(paths['journal'],project,paths.get('graph'))
    if store.current()!=refreshed['generation']:
        raise ValueError('Graph advanced. Repeat the saved operation for readback')
    return dict(store.get(refreshed['generation']),generation=refreshed['generation'])

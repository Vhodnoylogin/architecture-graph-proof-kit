"""Task-owned journal intents and recoverable local publication.

Only append proposals and observations. Never grant authority or edit product files.
"""
from datetime import datetime, timezone
import os

import dependency_graph as graph
from dolt_native import literal, quote_id, revision_hash
from dolt_project import ProjectStore, POINTER
from federated_graph_sources import GitTree
from layout import project_relative
from save_lock import SaveLock
from workspace_layout import active, child, git, key, read, write


def owner(repo, project, product=None, task_id=None):
    from workspace_monitor import _owned
    from workspace_task import Task, session_id
    session = os.getenv('CODEX_THREAD_ID')
    layout = active(project) if session else None
    if not layout:
        return None
    if layout.paths['journal'] != repo:
        raise ValueError('Use the active journal')
    name = task_id or os.getenv('AGPK_TASK_ID')
    rows = [r for r in _owned(layout, session_id(session)) if r['phase']=='active'
            and (not name or name == r['id']) and (not product or product in r['products'])]
    if len(rows) != 1:
        raise ValueError('Start a task or select one owned task with AGPK_TASK_ID')
    return Task(layout, rows[0]['id'], session)


def intent(task, spec):
    state = task.load()
    product = key(spec['product'])
    if state['phase'] != 'active' or product not in state['products']:
        raise ValueError('Use an active task for the selected product')
    if set(spec) - {'product','id','proposal','observation','title'} or not ('proposal' in spec or 'observation' in spec or 'title' in spec):
        raise ValueError('Expected a proposal or an observation')
    if 'title' in spec:
        title = spec['title']
        if set(title)!= {'feature','value'} or not isinstance(title['value'],str) or not title['value'].strip():
            raise ValueError('Supply feature and replacement title')
    if 'proposal' in spec:
        item = spec['proposal']
        if set(item) != {'goal','text','source'} or not all(
                isinstance(x,str) and x.strip() and len(x)<=4000 for x in item.values()):
            raise ValueError('Supply goal, text and source. Status is always proposed')
    if 'observation' in spec:
        item = spec['observation']
        if (set(item) != {'subject','commit','summary'} or not graph.ID.fullmatch(item['subject'])
                or not graph.COMMIT.fullmatch(item['commit']) or not item['summary'].strip()
                or not item['summary'].isprintable() or len(item['summary'].encode())>1000):
            raise ValueError('Invalid observation')
    token = graph.digest(graph.compact([state['project'],state['instance'],product,key(spec['id'])]).encode())
    path = child(task.layout.paths['state'], 'transactions/'+state['instance']+'/'+token+'.json')
    record = dict(version=1,task=task.id,instance=state['instance'],owner=state['owner'],
                  project=state['project'],product=product,request=spec,token=token)
    if path.exists():
        saved = read(path)
        if any(saved[k]!=v for k,v in record.items()):
            raise ValueError('Conflicting operation ID. Keep both intents for coordinator review')
        return saved
    record.update(created=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                  base=state['context']['journal'],productCommit=state['context']['contexts'][product]['commit'])
    write(path,record)
    return record


def _insert(table, fields, values):
    return ('INSERT INTO '+quote_id(table)+' ('+', '.join(map(quote_id,fields))+') VALUES ('+
            ', '.join(map(literal,values))+')')


def _changes(store, op, head, base):
    from chat_graph_result import _checkout, _subject
    sql = []
    spec = op['request']
    product = op['product']
    tree = GitTree(store.repo,head)
    prefix = project_relative(store.pid)+'/'
    roster = graph.parse(tree.blob(prefix+'index/graph-sources.json'))
    pins = {p['id']:p['commit'] for p in roster['products']}
    if pins.get(product)!=op['productCommit']:
        raise ValueError('Product changed. Refresh the task and review its intent')
    nodes, edges = store.native.graph_snapshot(base)
    current = graph.validate(nodes,edges)
    if product not in current or current[product]['kind']!='product':
        raise ValueError('Missing enrolled product')
    result = {}
    if 'title' in spec:
        change = spec['title']
        if set(change)!= {'feature','value'} or not isinstance(change['value'],str) or not change['value'].strip():
            raise ValueError('Supply feature and replacement title')
        feature = change['feature']
        if feature.endswith('-chat-work-results'):
            raise ValueError('Preserve generated observation anchors')
        prior = store.point_at(op['base'])
        previous, previous_edges = store.native.graph_snapshot(prior)
        original = graph.validate(previous,previous_edges)[feature]
        if (original['kind']!='feature' or graph.links(previous_edges,feature,'belongs-to')!=[product]
                or graph.links(edges,feature,'belongs-to')!=[product]):
            raise ValueError('Only change a feature of this product')
        updated = dict(original,payload=dict(original['payload'],title=change['value']))
        if current.get(feature) not in (original,updated):
            raise ValueError('Conflicting feature revision. Coordinator: '+graph.compact(dict(
                feature=feature, base=original, observed=current.get(feature), proposed=updated,
                owner=op['owner'], task=op['task'], journal=head,
                dependencies=[e for e in edges if feature in (e['source_id'],e['target_id'])])))
        graph.patch(nodes,edges,dict(version=1,nodes=[updated],edges=[]))
        if current[feature]!=updated:
            sql.append('UPDATE dependency_nodes SET payload='+literal(graph.node_row(updated)['payload'])+
                       ' WHERE id='+literal(feature))
        result.update(feature=feature)
    if 'proposal' in spec:
        item = spec['proposal']
        start = int(read(store.local/'paths.json')['idPrefix'])*1000000
        at = op['created']
        ref = item['source']+'\nAGPK transaction: '+op['token']
        from retained_journal import reserved_ids
        floor = max(reserved_ids(store,start),default=start)
        ids = []
        for table in ('decisions','decision_events'):
            rows, = store.native._queries([f"SELECT MAX(id) AS n FROM {table} AS OF '{base}' "
                                          f"WHERE id > {start} AND id < {start+1000000}"])
            number = max(rows[0].get('n') or start,floor)+1
            if number >= start+1000000:
                raise ValueError('Exhausted machine ID range')
            ids.append(number)
        sql.append(_insert('decisions', ['id','at','goal','text','ref','status','scope','updatedAt'],
                           [ids[0],at,item['goal'],item['text'],ref,'proposed',product,at]))
        sql.append(_insert('decision_events',['id','decisionId','at','actor','statusFrom','statusTo','note','ref'],
                           [ids[1],ids[0],at,op['owner'],'','proposed','Proposal recorded',ref]))
        result.update(decisionId=str(ids[0]),eventId=str(ids[1]),decisionStatus='proposed')
    if 'observation' in spec:
        item = spec['observation']
        role, feature, adds, links = _subject(current,edges,item['subject'])
        if role!=product:
            raise ValueError('Foreign observation')
        _checkout(tree,store.pid,role,item['commit'],current[role]['payload']['repository'],
                  active(store.pid).paths[role])
        data = dict(version=1,kind='chat-graph-result',project=store.pid,product=role,
                    feature=feature,commit=item['commit'],summary=item['summary'])
        digest = graph.digest(graph.compact(data).encode('utf8'))
        identifier = 'chat-result-'+digest
        observation = dict(id=identifier,kind='observation',payload=dict(title=item['summary'],
            commit=item['commit'],artifact=digest,locator='chat-graph-result/1/'+identifier))
        linked = dict(relation='observed-on',source_id=identifier,target_id=feature)
        if identifier in current:
            if current[identifier]!=observation or linked not in edges:
                raise ValueError('Observation collision')
        else:
            adds.append(observation)
            links.append(linked)
        graph.patch(nodes,edges,dict(version=1,nodes=adds,edges=links))
        for node in adds:
            row = graph.node_row(node)
            sql.append(_insert('dependency_nodes',['id','kind','payload'],[row[k] for k in ('id','kind','payload')]))
        for link in links:
            sql.append(_insert('dependency_edges',['relation','source_id','target_id'],graph.edge_key(link)))
        result.update(observation=identifier,feature=feature,recordSha256=digest,product=role,
                      productCommit=item['commit'])
    return sql,result


def candidate(store, op, head, base):
    from dolt_projection import validate_changed_decisions
    db = store.native
    sql, result = _changes(store,op,head,base)
    if not sql:
        return base,result,None
    branch = 'txn-'+op['token']+'-'+base
    from uuid import uuid4
    branch += '-'+uuid4().hex[:12]
    db._run('branch',branch,base)
    def tip():
        rows, = db._queries([f"SELECT HASHOF('{branch}') AS revision"])
        return revision_hash(rows[0]['revision'])
    if tip()==base:
        commands = ['USE '+quote_id(db.repo.name+'/'+branch),'START TRANSACTION',*sql,
                    "CALL DOLT_ADD('-A')","CALL DOLT_COMMIT('-m', 'Task "+op['token']+"')"]
        db._run('sql',script=';\n'.join(commands)+';\n')
    target = tip()
    if not db.contains(base,target) or target==base:
        raise ValueError('Unexpected task ancestry')
    validate_changed_decisions(db.snapshot(base),db.snapshot(target))
    db.validate_graph_merge(target,base)
    db.validate_subject_checks(target)
    return target,result,branch

def _receipt(store, token):
    return project_relative(store.pid)+'/knowledge/transactions/'+token+'.json'


def _finish(store, path, fail):
    import save
    from scoped_save import commit
    pending = read(path)
    repo, db = store.repo, store.native
    op = pending['intent']
    name = _receipt(store,op['token'])
    base,target = pending['before'],pending['after']
    head = git(repo,'rev-parse','HEAD')
    tree = GitTree(repo,head)
    blob = tree.blob(name,optional=True)
    if blob is None:
        if git(repo,'branch','--show-current')!=project_relative(store.pid):
            raise ValueError('Recover pending transaction on its original project branch')
        if head!=pending['gitBase']:
            git(repo,'merge-base','--is-ancestor',pending['gitBase'],head)
            roster = graph.parse(tree.blob(project_relative(store.pid)+'/index/graph-sources.json'))
            if [p['commit'] for p in roster['products'] if p['id']==op['product']] != [op['productCommit']]:
                raise ValueError('Coordinator: review changed product pin before recovering '+op['token'])
        if store.point_at(head)!=base:
            raise ValueError('Reconcile pending journal transaction with the Git pointer')
        db.assert_clean()
        if db.head()==base and base!=target:
            db._run('merge','--ff-only',target)
        if db.head()!=target:
            raise ValueError('Recover pending Dolt checkpoint')
        fail('after-dolt')
        dest = child(repo,name)
        if dest.exists() and read(dest)!=pending:
            raise ValueError('Preserve conflicting receipt draft')
        write(dest,pending)
        scope = dict(version=1,gitHead=head,paths=[name],dolt=dict(base=base,working=db.scope_position()[1]))
        commit(repo,store.pid,store,scope,'Journal transaction '+op['token'],save.git,save.check_product_changes)
        fail('after-git')
        head = git(repo,'rev-parse','HEAD')
        blob = GitTree(repo,head).blob(name)
    if graph.parse(blob)!=pending or store.point_at(head)!=target or db.head()!=target:
        raise ValueError('Journal transaction readback mismatch')
    from types import SimpleNamespace
    from workspace_checkpoint import refresh
    fail('before-refresh')
    layout = active(store.pid)
    if not layout or layout.paths['journal']!=repo:
        raise ValueError('Restore the project route before recovery')
    generation = refresh(SimpleNamespace(layout=layout),head)['generation']
    path.unlink()
    if base!=target:
        db._run('branch','-d',pending['branch'],check=False)

    return generation


def marker(store):
    return child(store.local,'journal-transactions/'+store.pid+'/pending.json')


def publish(store,op,fail=lambda _:None):
    from package_runtime import verify_projection
    repo,db = store.repo,store.native
    if not store.direct or git(repo,'branch','--show-current')!=project_relative(store.pid):
        raise ValueError('Use the direct project journal')
    verify_projection(repo,store.pid)
    path = marker(store)
    store.require_checkpoint()
    if path.exists():
        _finish(store,path,fail)
    name = _receipt(store,op['token'])
    for attempt in range(3):
        head = git(repo,'rev-parse','HEAD')
        git(repo,'merge-base','--is-ancestor',op['base'],head)
        tree = GitTree(repo,head)
        blob = tree.blob(name,optional=True)
        if blob is not None:
            record = graph.parse(blob)
            if record['intent']!=op or not db.contains(record['after'],store.point_at(head)):
                raise ValueError('Conflicting saved transaction')
            return dict(record['result'],journalCommit=head,doltPin=store.point_at(head),persistence='saved')
        base = store.point_at(head)
        if db.head()!=base:
            raise ValueError('Reconcile the committed Git/Dolt pair')
        from retained_journal import retain
        retain(store)
        db.assert_clean()
        pointer = project_relative(store.pid)+'/'+POINTER
        if git(repo,'status','--porcelain','--',pointer,name):
            raise ValueError('Preserve pending receipt or checkpoint draft')
        position = db.retained_position()
        target,result,branch = candidate(store,op,head,base)
        fail('before-compare')
        if git(repo,'rev-parse','HEAD')!=head or db.retained_position()!=position:
            if branch:
                db._run('branch','-D',branch,check=False)
            continue
        db.assert_clean()
        write(path,dict(intent=op,before=base,after=target,result=result,gitBase=head,branch=branch))
        generation = _finish(store,path,fail)
        return dict(result,generation=generation,journalCommit=git(repo,'rev-parse','HEAD'),doltPin=target,persistence='saved')
    raise ValueError('Coordinator retry required after concurrent journal movement')


def transact(task,spec,apply=True,fail=lambda _:None):
    from workspace_checkpoint import writer, refresh
    with task.locked():
        op = intent(task,spec)
        if withdrawal(task,task.load(),op['token']).exists():
            raise ValueError('The operation was withdrawn. Use a new ID')
        if not apply:
            return dict(status='prepared',token=op['token'])
        with writer(task.layout.project):
            store = ProjectStore(task.layout.paths['journal'],task.layout.project)
            with SaveLock(store.local/'save.lock',report=False):
                result = publish(store,op,fail)
                if 'generation' not in result:
                    result['generation'] = refresh(task,result['journalCommit'])['generation']
                return dict(result,status='saved',token=op['token'])


def proposal(repo,project,goal,text,source,product=None,identifier=None):
    task = owner(repo,project,product)
    if task is None:
        return None
    products = task.load()['products']
    if not product and len(products)!=1:
        raise ValueError('Select the product of this proposal')
    data = dict(goal=goal or '-',text=text,source=source or 'task '+task.id)
    return transact(task,dict(product=product or products[0],proposal=data,
                               id=identifier or graph.digest(graph.compact(data).encode())))

def recover_before_start(layout):
    repo = layout.paths['journal']
    path = repo.parent/'local/journal-transactions'/layout.project/'pending.json'
    if path.exists():
        with SaveLock(repo.parent/'local/save.lock', report=False):
            store = ProjectStore(repo, layout.project)
            if marker(store).exists():
                _finish(store,marker(store),lambda _:None)


def withdrawal(task, state, token):
    if not graph.DIGEST.fullmatch(token):
        raise ValueError('Invalid operation token')
    return child(task.layout.paths['state'],'withdrawn/'+state['instance']+'/'+token+'.json')


def withdraw(task, token, reason):
    from workspace_checkpoint import writer
    if not isinstance(reason,str) or not reason.strip():
        raise ValueError('Document the coordinator resolution')
    with task.locked(), writer(task.layout.project):
        state = task.load()
        dest = withdrawal(task,state,token)
        op = read(child(task.layout.paths['state'],'transactions/'+state['instance']+'/'+token+'.json'))
        if state['phase']!='active' or op['owner']!=task.owner or op['token']!=token:
            raise ValueError('Only the owning active task may withdraw its draft')
        store = ProjectStore(task.layout.paths['journal'],task.layout.project)
        with SaveLock(store.local/'save.lock',report=False):
            pending = marker(store)
            if ((pending.exists() and read(pending)['intent']['token']==token)
                    or git(store.repo,'log','-1','--format=%H','HEAD','--',_receipt(store,token))):
                raise ValueError('Do not withdraw a published or in-flight operation')
            receipt = dict(intent=op,reason=reason)
            if dest.exists() and read(dest)!=receipt:
                raise ValueError('Preserve the original withdrawal receipt')
            write(dest,receipt)
            return dict(status='withdrawn',token=token)

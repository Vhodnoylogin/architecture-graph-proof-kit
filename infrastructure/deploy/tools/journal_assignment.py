"""Journal-native assignments. An observation records work, never release authority."""
from collections import defaultdict
from graphlib import TopologicalSorter
from hashlib import sha256
from collections import Counter
import json

from dependency_graph import ID
from workspace_layout import git


def _key(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ValueError('Invalid journal identifier')
    return value


def _title(value):
    if not isinstance(value,str) or not value.strip() or len(value)>500:
        raise ValueError('Use a concise title')
    return value


def prepare(index, plan, products, *, inherited=None, design=None):
    """Build an immutable subgraph before changing the journal or choosing products."""
    from workspace_checkpoint import _encode, _insert
    if (set(plan)-{'id','title','origin','steps','questions','sideOf','partOf','reasoning','interval'} or
            not isinstance(plan['origin'],str) or not plan['origin'].strip() or
            not isinstance(plan['steps'],list) or not plan['steps']):
        raise ValueError('Supply assignment source, purpose and steps')
    root = _key(plan['id'])
    path = 'knowledge/assignments/'+root+'.json'
    analysis = {}
    if 'interval' in plan:
        import test_interval
        if 'reasoning' in plan or design is not None:
            raise ValueError('Keep integer and Boolean contracts in distinct scopes')
        test_interval.validate(plan['interval'])
    if 'reasoning' in plan:
        import requirement_analysis
        analysis['assessment'] = requirement_analysis.replay(plan['reasoning'],inherited)
    if design is not None:
        analysis['testDesign'] = design
    raw = _encode(dict(plan,**analysis))
    if analysis and len(raw)>8*1024*1024:
        raise ValueError('Narrow the reasoning scope before saving a large assessment')
    source = dict(path=path,sha256=sha256(raw).hexdigest())
    graph = TopologicalSorter()
    steps = {}
    for item in plan['steps']:
        name = _key(item['id'])
        if (name in steps or name==root or set(item)-{'id','title','requires','products','checks'}
                or not isinstance(item['checks'],dict) or not item['checks']):
            raise ValueError('Distinct steps with explicit checks required')
        for field in ('requires','products'):
            values = item.get(field,[])
            if not isinstance(values,list) or len(set(map(_key,values)))!=len(values):
                raise ValueError('Expected distinct references')
        if not set(item.get('products',[])) <= set(products):
            raise ValueError('Unknown product reference')
        steps[name]=item
        graph.add(name,*item.get('requires',[]))
    if set(graph.static_order())!=steps.keys():
        raise ValueError('Missing prerequisite')
    def add(name,kind,title):
        _insert(index['nodes'],dict(id=_key(name),kind=kind,title=_title(title),source=source))
    def link(src,rel,dst):
        _insert(index['edges'],dict(source=src,relation=rel,target=dst))
    add(root,'assignment',plan['title'])
    link(index['project'],'contains',root)
    if 'interval' in plan:
        test_interval.project(plan['interval'],root,add,link)
    if design is not None:
        import test_design
        test_design.project(design,add,link)
    if 'reasoning' in plan:
        requirement_analysis.project(plan['reasoning'],analysis['assessment'],root,add,link)
    if 'partOf' in plan:
        parent=_key(plan['partOf'])
        if parent==root or 'sideOf' in plan or not any(
                n['id']==parent and n['kind']=='assignment' for n in index['nodes']):
            raise ValueError('Select one existing integration assignment')
        link(root,'part-of',parent)
    if 'sideOf' in plan:
        parent = _key(plan['sideOf'])
        if parent==root or not any(n['id']==parent and n['kind']=='assignment' for n in index['nodes']):
            raise ValueError('Select an existing parent assignment')
        link(root,'side-of',parent)
    checks = Counter(c for item in steps.values() for c in item['checks'])
    if any(count!=1 for count in checks.values()):
        raise ValueError('A check must belong to only one step')
    for name,item in steps.items():
        add(name,'stage',item['title'])
        link(root,'contains',name)
        for prerequisite in item.get('requires',[]):
            link(name,'requires',prerequisite)
        for product in item.get('products',[]):
            link(name,'references','@graph/'+product)
            link(root,'references','@graph/'+product)
        for check,title in item['checks'].items():
            if any(n['id']==check and n['kind']=='obligation' and n['source']==source for n in index['nodes']):
                if not any(e==dict(source=name,relation='requires',target=check) for e in index['edges']):
                    raise ValueError('A check must belong to one step')
            add(check,'obligation',title)
            link(name,'requires',check)
    return path,raw


def progress(index, subject=None):
    """Evaluate only verified journal sources, retaining independent side branches."""
    nodes = {n['id']:n for n in index['nodes']}
    links = defaultdict(list)
    designs = defaultdict(list)
    revisions = defaultdict(list)
    for e in index['edges']:
        if e['relation']=='revises-interval':
            revisions[e['target_id']].append(e['source_id'])
        if e['relation']=='tests-assignment':
            designs[e['target_id']].append(e['source_id'])
        links[e['source_id'],e['relation']].append(e['target_id'])
    def valid(k,kind):
        node = nodes.get(k,{})
        return node.get('kind')==kind and node.get('sourceStatus')=='verified'
    issues = {r.get('source',r.get('node')) for r in index.get('issues',[])}
    uncertain = {r['source'] for r in index.get('issues',[]) if r.get('code')=='interval-revision-mismatch'}
    result = []
    for root in sorted(nodes):
        if nodes[root]['kind']!='assignment':
            continue
        stages = {k for k in links[root,'contains'] if nodes.get(k,{}).get('kind')=='stage'}
        if not stages:
            continue
        ordered = TopologicalSorter({k:sorted(stages.intersection(links[k,'requires'])) for k in sorted(stages)})
        rows,done,ready = [],set(),[]
        for k in ordered.static_order():
            deps = set(links[k,'requires'])
            checks = deps-stages
            unmet = sorted(c for c in checks if not valid(c,'obligation') or c in issues or
                           not any(valid(e,'evidence') for e in links[c,'satisfied-by']))
            waiting = sorted((deps & stages)-done)
            if (not checks or not valid(root,'assignment') or not valid(k,'stage')
                    or root in issues or k in issues):
                state='unknown'
            elif waiting:
                state='waiting'
            elif unmet:
                state='ready'
                ready.append(k)
            else:
                state='recorded'
                done.add(k)
            rows.append(dict(id=k,title=nodes[k]['title'],state=state,waiting=waiting,outstanding=unmet))
        ancestors, seen = [root], set()
        sound = True
        while ancestors:
            current = ancestors.pop()
            if current in seen or current in issues or not valid(current,'assignment'):
                sound = False
                break
            seen.add(current)
            ancestors.extend(links[current,'reconsiders'])
            ancestors.extend(links[current,'tests-assignment'])
        assessment = {}
        for case in ('before','proposed','hypothetical'):
            for node in links[root,'analysis-'+case]:
                kind = nodes.get(node,{}).get('kind','')
                ok = (sound and valid(node,kind) and kind.startswith('analysis-')
                      and nodes[node].get('source')==nodes[root].get('source') and node not in issues)
                assessment[case] = kind[9:] if ok else 'unknown'
        test_info = {}
        parents = links[root,'tests-assignment']
        contracts = [(label,n) for label in ('specified','needs-analysis')
                     for n in links[root,'design-'+label]]
        if parents or contracts:
            parent = parents[0] if len(parents)==1 else None
            status = 'unknown'
            if sound and parent and len(contracts)==1:
                label,contract = contracts[0]
                cases = links[contract,'contains']
                if (valid(contract,'test-contract') and cases and contract not in issues
                        and nodes[contract].get('source')==nodes[root].get('source')
                        and all(valid(k,'test-case') and k not in issues and
                                nodes[k].get('source')==nodes[root].get('source') for k in cases)):
                    status = label
            test_info['testDesign'] = dict(parent=parent,status=status)
            if parent and revisions[parent]:
                test_info['testDesign'].update(historical=True,revisedBy=sorted(revisions[parent]))
            elif status!='specified':
                from test_design import _id
                blocked = {_id(root.removeprefix('@journal/'),step) for step in ('code','review')}
                for row in rows:
                    if row['id'].removeprefix('@journal/') in blocked:
                        row['state']='needs-analysis'
                        done.discard(row['id'])
                ready = [k for k in ready if k.removeprefix('@journal/') not in blocked]
        if revisions[root] or test_info.get('testDesign',{}).get('historical'):
            ready = []
            for row in rows:
                if row['state'] not in ('recorded','unknown'):
                    row['state']='historical'
        if root in uncertain or any(k in uncertain for k in parents):
            test_info['revisionIssue'] = 'Check the saved interval source and revision links'
            ready = []
            for row in rows:
                if row['state']!='recorded':
                    row['state']='unknown'
        if revisions[root]:
            test_info['revisedBy'] = sorted(revisions[root])
        if links[root,'revises-interval']:
            test_info['previousIntervals'] = sorted(links[root,'revises-interval'])
        if designs[root]:
            test_info['testAssignments'] = sorted(designs[root])
        result.append(dict(id=root,**test_info,**({'assessment':assessment} if assessment else {}),sideOf=links[root,'side-of'],ready=ready,stages=rows,
                           allRecorded=len(done)==len(stages)))
    by_id = {r['id']:r for r in result}
    for row in result:
        if 'testAssignments' not in row:
            continue
        testing = []
        for key in row['testAssignments']:
            child = by_id.get(key,{})
            contract = child.get('testDesign',{})
            status = contract.get('status','unknown') if contract.get('parent')==row['id'] else 'unknown'
            recorded = status=='specified' and not contract.get('historical') and child.get('allRecorded',False)
            testing.append(dict(id=key,status=status,ready=child.get('ready',[]),recorded=recorded))
        row['testing'] = testing
        row['allRecorded'] = row['allRecorded'] and all(t['recorded'] for t in testing)
    hierarchy=TopologicalSorter()
    for name,row in by_id.items():
        for parent in links[name,'part-of']:
            if parent in by_id:
                hierarchy.add(parent,name)
                by_id[parent].setdefault('children',[]).append(name)
                row['partOf']=parent
    for name in hierarchy.static_order():
        row=by_id[name]
        if 'children' in row:
            row['children'].sort()
            row['allRecorded']=row['allRecorded'] and all(
                by_id[k]['allRecorded'] and not by_id[k].get('revisedBy') for k in row['children'])
    return sorted((r for r in result if not subject or subject==r['id']
                   or subject in links[r['id'],'references']),key=lambda r:bool(r['sideOf']))


def integrated(tree, prefix, index, plan, raw, requests, pins):
    """Derive the tests from exactly the parent bytes in this same Git update."""
    import test_design
    parent = dict(id=plan['id'],sha256=sha256(raw).hexdigest())
    class Pending:
        def blob(self, name, **options):
            if name == prefix+'knowledge/assignments/'+plan['id']+'.json':
                return raw
            return tree.blob(name,**options)

    if not isinstance(requests,list) or not requests:
        raise ValueError('Describe one observable property per test contract')
    updates, designs = {}, []
    for request in requests:
        if not isinstance(request,dict) or 'parent' in request:
            raise ValueError('The current assignment supplies the test parent')
        spec = test_design.design(Pending(),prefix,index,dict(request,parent=parent),pins)
        path, data = prepare(index,test_design.assignment(spec),pins,design=spec)
        if prefix+path in updates or tree.blob(prefix+path,optional=True) not in (None,data):
            raise ValueError('Use a distinct immutable test contract ID')
        updates[prefix+path] = data
        designs.append(spec)
    return updates,designs


def record(task,plan,*,apply=False, test_request=None, expected=None):
    from workspace_checkpoint import _checkpoint, _encode, refresh
    from federated_graph_sources import GitTree
    from workspace_checkpoint import writer
    from workspace_task import scope
    with task.locked(), writer(task.layout.project):
        t = task.load()
        if t['phase']!='active' or t.get('request'):
            raise ValueError('Use an active task before checkpoint')
        project = task.layout.project
        journal = task.layout.paths['journal']
        prefix = 'projects/'+project+'/'
        name = prefix+'index/journal-graph.json'
        base = git(journal,'rev-parse','HEAD')
        tree = GitTree(journal,base)
        index = json.loads(tree.blob(name))
        design = None
        requests = None
        if plan is not None and 'tests' in plan:
            plan = dict(plan)
            requests = plan.pop('tests')
            if requests is None:
                raise ValueError('Supply a list of test contracts')
            expected = plan.pop('testsSha256',None)
        if test_request is not None:
            import test_design
            current = scope(task.layout,t['products'])
            if current['journal']!=base:
                raise ValueError('Refresh journal context before designing tests')
            pins = {p:current['contexts'][p]['commit'] for p in t['products']}
            design = test_design.design(tree,prefix,index,test_request,pins)
            if apply and expected!=design['sha256']:
                raise ValueError('Preview the current design before saving it')
            plan = test_design.assignment(design)
        import requirement_analysis
        spec = plan.get('reasoning',{})
        if not isinstance(spec,dict):
            raise ValueError('Expected a reasoning object')
        inherited = requirement_analysis.history(tree,prefix,index,spec)
        path,raw = prepare(index,plan,task.layout.manifest['products'],inherited=inherited,design=design)
        details = {}
        if 'interval' in plan:
            import test_interval
            prior = test_interval.previous(tree,prefix,index,plan)
            details.update(sourceSha256=sha256(raw).hexdigest(),
                           interval=test_interval.derive(plan['interval'],prior))
        if spec:
            details = dict(assessment=json.loads(raw)['assessment'],sourceSha256=sha256(raw).hexdigest())
        if design is not None:
            details.update(testDesign=design,sourceSha256=sha256(raw).hexdigest())
        extra = {}
        if requests is not None:
            current = scope(task.layout,t['products'])
            if current['journal']!=base:
                raise ValueError('Refresh assignment context')
            pins = {p:current['contexts'][p]['commit'] for p in t['products']}
            extra, tests = integrated(tree,prefix,index,plan,raw,requests,pins)
            preview = sha256(_encode([item['sha256'] for item in tests])).hexdigest()
            details.update(tests=tests,testsSha256=preview)
            if apply and expected!=preview:
                raise ValueError('Preview the assignment again and include its testsSha256')
        elif design is None and any(step.get('products') for step in plan['steps']):
            details['testingGuidance'] = 'Define one property per test before implementation. Reuse verified checks for observation.'
        if (spec or design is not None or 'interval' in plan) and len(_encode(index))>8*1024*1024:
            raise ValueError('Narrow the assignment to fit the portable journal index')
        if tree.blob(prefix+path,optional=True) not in (None,raw):
            raise ValueError('Preserve the original task. Create a successor with a new identifier')
        if not apply:
            return dict(base=base,assignment=plan['id'],steps=len(plan['steps']),paths=[name,prefix+path,*extra],**details)
        if extra and any(git(task.layout.paths[p],'rev-parse','HEAD')!=pin
                         for item in tests for p,pin in item['products'].items()):
            raise ValueError('Product moved. Preview the assignment again')
        revision = _checkpoint(task,'journal',{name:_encode(index),prefix+path:raw,**extra},base)
        view = refresh(task,revision)
        result, = progress(view['graph']['journalGraph'],'@journal/'+plan['id'])
        if any(r['state']=='unknown' for r in result['stages']):
            raise ValueError('Assignment contains unresolved references. Check the active graph')
        t.update(plan=plan['id'],planNeeded=False,context=scope(task.layout,t['products']))
        task.save(t)
        return dict(journal=revision,assignment=result,**details)


def attach(index, task, checks, result):
    """Attach only the lead's explicit report. This never changes formal acceptance."""
    root = task.get('plan')
    if not isinstance(root,str) or not isinstance(checks,list) or len(set(checks))!=len(checks):
        raise ValueError('Provide a saved assignment and distinct check IDs')
    roots = {root}
    for edge in index['edges']:
        if edge['relation']=='tests-assignment' and edge['target']==root:
            child = edge['source']
            if [e['target'] for e in index['edges'] if e['source']==child
                    and e['relation']=='tests-assignment']==[root]:
                roots.add(child)
    stages = {e['target'] for e in index['edges'] if e['source'] in roots and e['relation']=='contains'}
    nodes = {n['id']:n['kind'] for n in index['nodes']}
    if nodes.get(root)!='assignment':
        raise ValueError('Select a saved assignment')
    for check in checks:
        stage, = [e['source'] for e in index['edges'] if e['source'] in stages
                  and e['relation']=='requires' and e['target']==check]
        products = {e['target'][7:] for e in index['edges'] if e['source']==stage
                    and e['relation']=='references' and e['target'].startswith('@graph/')}
        if nodes.get(check)!='obligation' or not products<=set(task['products']):
            raise ValueError('Use the check and products assigned to the stage')
        edge = dict(source=check,relation='satisfied-by',target=result)
        if edge not in index['edges']:
            index['edges'].append(edge)

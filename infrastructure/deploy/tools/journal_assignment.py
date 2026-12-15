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


def prepare(index, plan, products, *, inherited=None):
    """Build an immutable subgraph before changing the journal or choosing products."""
    from workspace_checkpoint import _encode, _insert
    if (set(plan)-{'id','title','origin','steps','questions','sideOf','reasoning'} or
            not isinstance(plan['origin'],str) or not plan['origin'].strip() or
            not isinstance(plan['steps'],list) or not plan['steps']):
        raise ValueError('Supply assignment source, purpose and steps')
    root = _key(plan['id'])
    path = 'knowledge/assignments/'+root+'.json'
    analysis = {}
    if 'reasoning' in plan:
        import requirement_analysis
        analysis['assessment'] = requirement_analysis.replay(plan['reasoning'],inherited)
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
    if analysis:
        requirement_analysis.project(plan['reasoning'],analysis['assessment'],root,add,link)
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
    for e in index['edges']:
        links[e['source_id'],e['relation']].append(e['target_id'])
    def valid(k,kind):
        node = nodes.get(k,{})
        return node.get('kind')==kind and node.get('sourceStatus')=='verified'
    issues = {r.get('source',r.get('node')) for r in index.get('issues',[])}
    result = []
    for root in sorted(nodes):
        if nodes[root]['kind']!='assignment':
            continue
        if subject and subject!=root and subject not in links[root,'references']:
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
        assessment = {}
        for case in ('before','proposed','hypothetical'):
            for node in links[root,'analysis-'+case]:
                kind = nodes.get(node,{}).get('kind','')
                ok = (sound and valid(node,kind) and kind.startswith('analysis-')
                      and nodes[node].get('source')==nodes[root].get('source') and node not in issues)
                assessment[case] = kind[9:] if ok else 'unknown'
        result.append(dict(id=root,**({'assessment':assessment} if assessment else {}),sideOf=links[root,'side-of'],ready=ready,stages=rows,
                           allRecorded=len(done)==len(stages)))
    return sorted(result,key=lambda r:bool(r['sideOf']))


def record(task,plan,*,apply=False):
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
        import requirement_analysis
        spec = plan.get('reasoning',{})
        if not isinstance(spec,dict):
            raise ValueError('Expected a reasoning object')
        inherited = requirement_analysis.history(tree,prefix,index,spec)
        path,raw = prepare(index,plan,task.layout.manifest['products'],inherited=inherited)
        details = {}
        if spec:
            details = dict(assessment=json.loads(raw)['assessment'],sourceSha256=sha256(raw).hexdigest())
        if spec and len(_encode(index))>8*1024*1024:
            raise ValueError('Narrow the assignment to fit the portable journal index')
        if tree.blob(prefix+path,optional=True) not in (None,raw):
            raise ValueError('Preserve the original task. Create a successor with a new identifier')
        if not apply:
            return dict(base=base,assignment=plan['id'],steps=len(plan['steps']),paths=[name,prefix+path],**details)
        revision = _checkpoint(task,'journal',{name:_encode(index),prefix+path:raw},base)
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
    stages = {e['target'] for e in index['edges'] if e['source']==root and e['relation']=='contains'}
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

"""Advisory replay of a lead model's scoped, signed requirement rules."""
from collections import defaultdict
from hashlib import sha256
import json

from dependency_graph import ID, DIGEST


def _literal(name):
    if not isinstance(name,str) or not ID.fullmatch(name.removeprefix('!')):
        raise ValueError('Expected a literal such as ready or !ready')
    return name


def _opposite(name):
    return name[1:] if name.startswith('!') else '!'+name


def _terms(values):
    if not isinstance(values,list) or len(values)>64 or len(set(map(_literal,values)))!=len(values):
        raise ValueError('Use a short list of distinct signed literals')
    return set(values)


def _state(active, goals):
    """Least fixed point. A cycle cannot supply its own premise."""
    support = {}
    rules = defaultdict(list)
    for key,rule in active.items():
        rules[rule['then']].append(key)
    while True:
        count = len(support)
        for key,rule in active.items():
            if all(x in support for x in rule['when']):
                support.setdefault(rule['then'],key)
        if len(support)==count:
            break
    conflict = sorted(x for x in support if not x.startswith('!') and '!'+x in support)
    unresolved = sorted(goals-support.keys())
    pending, visited, needs = list(unresolved), set(), {}
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        needs[name] = {}
        for key in rules[name]:
            missing = sorted(set(active[key]['when'])-support.keys())
            needs[name][key] = missing
            pending.extend(missing)
    opposed = sorted(x for x in goals if _opposite(x) in support)
    return dict(status='conflict' if conflict or opposed else 'incomplete' if unresolved else 'supported',
                active=sorted(active),support=support,conflicts=conflict,opposed=opposed,
                unresolved=unresolved,missing=sorted(x for x in visited if not rules[x]),needs=needs)


def replay(spec, inherited=None):
    """Recheck the same goals before, after and under a proposed repair."""
    if (not isinstance(spec,dict) or set(spec)-{'goals','changes','repair','parent'}
            or not _terms(spec.get('goals')) or not isinstance(spec.get('changes'),list)
            or not isinstance(spec.get('repair',[]),list)):
        raise ValueError('Supply a goal list and a change list')
    if 'parent' in spec and (not isinstance(spec['parent'],dict) or inherited is None):
        raise ValueError('Replay only from a pinned parent assignment')
    inherited = inherited or ()
    goals = set(spec['goals'])
    contradictory = sorted(x for x in goals if _opposite(x) in goals)
    if len(inherited)+len(spec['changes'])+len(spec.get('repair',[])) > 512:
        raise ValueError('Select a smaller reasoning scope')
    seen, active = set(), {}
    def apply(rows):
        for row in rows:
            if not isinstance(row,dict) or not isinstance(row.get('id'),str) or not ID.fullmatch(row['id']):
                raise ValueError('Give each change an identifier')
            key,op = row['id'],row.get('op')
            if key in seen or op not in ('add','refine','replace','withdraw'):
                raise ValueError('Use a fresh revision and an explicit change kind')
            seen.add(key)
            fields = {'id','op','source'}
            if op!='add':
                fields.add('prior')
            if op!='withdraw':
                fields.update(('when','then'))
            if (set(row)!=fields or not isinstance(row['source'],str) or not row['source'].strip()
                    or len(row['source'])>500):
                raise ValueError('Provide the precise source and fields of this change')
            if op!='withdraw':
                _literal(row['then'])
                terms = _terms(row['when'])
            if op!='add':
                if not isinstance(row['prior'],str) or row['prior'] not in active:
                    raise ValueError('A change needs an active predecessor in this scope')
                old = active.pop(row['prior'])
                if op=='refine' and (old['then']!=row['then'] or not set(old['when']) < terms):
                    raise ValueError('A refinement restricts applicability. Use replace for other changes')
            if op!='withdraw':
                active[key]=row
        result = _state(active,goals)
        if contradictory:
            result.update(status='conflict',oppositeGoals=contradictory)
        return result
    out = dict(before=apply(inherited),proposed=apply(spec['changes']),advisory=True)
    if 'repair' in spec:
        out['hypothetical']=apply(spec['repair'])
    return out


def history(tree, prefix, index, spec):
    """Use only an explicitly selected chain of immutable journal assignments."""
    if 'parent' in spec and spec['parent'] is None:
        raise ValueError('Pin a parent or omit the reference')
    parent = spec.get('parent')
    batches, seen = [], set()
    nodes = {node['id']:node for node in index['nodes']}
    while parent is not None:
        if (not isinstance(parent,dict) or set(parent)!={'id','sha256'}
                or not isinstance(parent['id'],str) or not ID.fullmatch(parent['id'])
                or not isinstance(parent['sha256'],str) or not DIGEST.fullmatch(parent['sha256'])):
            raise ValueError('Pin an earlier assignment by ID and SHA-256')
        key = parent['id']
        if key in seen or len(seen)>=64:
            raise ValueError('Cyclic or oversized reasoning chain')
        seen.add(key)
        path = 'knowledge/assignments/'+key+'.json'
        source = dict(path=path,sha256=parent['sha256'])
        node = nodes.get(key,{})
        if node.get('kind')!='assignment' or node.get('source')!=source:
            raise ValueError('Unknown or stale assignment source')
        raw = tree.blob(prefix+path)
        if sha256(raw).hexdigest()!=source['sha256']:
            raise ValueError('Assignment source digest changed')
        plan = json.loads(raw)
        if plan.get('id')!=key or not isinstance(plan.get('reasoning'),dict):
            raise ValueError('Select an assignment with reasoning')
        previous = plan['reasoning']
        if not isinstance(previous.get('changes'),list) or len(previous['changes'])>512:
            raise ValueError('Invalid inherited requirement changes')
        batches.append(previous['changes'])
        parent = previous.get('parent')
    return [row for batch in reversed(batches) for row in batch]

def project(spec, report, root, add, link):
    """Journal-only links. Never overwrite a product requirement or a delivery."""
    if 'parent' in spec:
        link(root,'reconsiders',spec['parent']['id'])
    key = lambda s: 'reason-'+sha256((root+'@'+s).encode()).hexdigest()
    for case in ('before','proposed','hypothetical'):
        if case not in report:
            continue
        state = report[case]
        node = key(case)
        add(node,'analysis-'+state['status'],case+' • '+state['status'])
        link(root,'analysis-'+case,node)
    for branch in ('changes','repair'):
        for row in spec.get(branch,[]):
            ident = key(branch+'-'+row['id'])
            title = row['op']+' '+row['id']
            if 'prior' in row:
                title+=' from '+row['prior']
            if 'then' in row:
                title+=' → '+row['then']
            add(ident,'change-'+row['op'],title)
            link(root,'proposes' if branch=='changes' else 'considers',ident)

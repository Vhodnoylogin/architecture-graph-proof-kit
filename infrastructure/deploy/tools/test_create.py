"""Freeze a dependent test graph, delegate it and audit returned coverage."""
import ast
import json
from hashlib import sha256
from pathlib import Path

from dependency_graph import COMMIT, ID, compact, parse
import test_design
import test_interval

FACETS = ('observation', 'invalid', 'revision', 'integrity', 'concurrency')


def digest(value):
    return sha256(compact(value).encode()).hexdigest()


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Supply nonempty text')
    return value


def seal(body):
    return parse(compact(dict(body, sha256=digest(body))).encode())


def check(record):
    if record['sha256'] != digest({k:v for k,v in record.items() if k != 'sha256'}):
        raise ValueError('Read the original record')


def derive(model):
    if model['profile'] == 'integer':
        result = test_interval.derive(model['interval'])
        c = model['interval']
        mid = (c['lower'] + c['upper']) // 2
        typical = {c['input']: mid}
        if not c['lower'] <= mid <= c['upper']:
            raise ValueError('Invalid midpoint')
        reason = 'midpoint sampling assumption'
    elif model['profile'] == 'boolean':
        result = test_design.derive(model['inputs'], model['outcome'], model['rules'])
        typical = model['typical']
        reason = text(model['basis'])
        if result['status'] != 'specified' or not any(
                compact(row['inputs']) == compact(typical) for row in result['cases']):
            raise ValueError('Resolve missing, conflicting or unrepresentative conditions')
    else:
        raise ValueError('Select integer or boolean')
    return dict(cases=result['cases'], crossings=result['boundaries'],
                unvaried=result.get('unvaried', []), typical=typical, basis=reason)


def freeze(plan, previous=None, binding=None):
    prompt = text(plan['prompt'])
    roots = plan['axioms']
    if not isinstance(roots, dict) or not roots or any(
            not ID.fullmatch(key) or text(goal) not in prompt for key,goal in roots.items()):
        raise ValueError('Extract named goals verbatim from the prompt')
    if previous is not None:
        check(previous)
        if plan.get('parent') != previous['sha256']:
            raise ValueError('Pin the preceding packet')
        if previous['axioms'] != roots:
            text(plan.get('conceptChange'))
    elif 'parent' in plan or 'conceptChange' in plan:
        raise ValueError('Supply the prior packet for revision')
    roles = {k:text(plan[k]).strip() for k in ('lead','writer','critic')}
    if len(set(roles.values())) != 3:
        raise ValueError('Assign distinct principals')
    products = plan['products']
    if not products or not all(ID.fullmatch(k) and COMMIT.fullmatch(v) for k,v in products.items()):
        raise ValueError('Pin the products')
    nodes, edges, required = [], [], []
    def add(key, kind, data, parent=None):
        nodes.append(dict(id=key, kind=kind, data=data))
        if parent:
            edges.append([parent, 'requires' if kind=='obligation' else 'contains', key])
        if kind == 'obligation':
            required.append(key)
    for key,goal in roots.items():
        add('root/'+key, 'axiom', goal)
    if not plan['models']:
        raise ValueError('Supply a model')
    for key,model in sorted(plan['models'].items()):
        if not ID.fullmatch(key) or model['root'] not in roots:
            raise ValueError('Link each feature to a goal')
        result = derive(model)
        add(key, 'feature', model, 'root/'+model['root'])
        add(key+'/domain','obligation',result,key)
        for i,row in enumerate(result['cases']):
            add(f'{key}/{i}', 'condition', row, key+'/domain')
        for pair in result['crossings']:
            edges.append([key+'/'+str(pair['low']), 'boundary-with', key+'/'+str(pair['high'])])
        add(key+'/typical','obligation',dict(inputs=result['typical'],basis=result['basis']),key)
    if set(roots) != {m['root'] for m in plan['models'].values()}:
        raise ValueError('Cover each root')
    for name in FACETS:
        item = plan['facets'][name]
        if set(item) not in ({'check'}, {'exclude'}):
            raise ValueError('Supply an obligation or justify exclusion')
        text(next(iter(item.values())))
        add('scope/'+name,'obligation' if 'check' in item else 'exclusion',item)
        for key in plan['models']:
            edges.append([key,'considers','scope/'+name])
    return seal(dict(version=2, roles=roles, axioms=roots, promptHash=digest(prompt),
                     parent=plan.get('parent'), conceptChange=plan.get('conceptChange'),
                     products=products, binding=binding, api=text(plan['api']),
                     fixture=text(plan['fixture']), nodes=nodes, edges=edges,
                     required=required, acceptance=False))


def dispatch(packet, invoke):
    """Host adapter must launch a fresh writer without tools for reading prior suites."""
    check(packet)
    raw = compact(packet)
    source = invoke(packet['roles']['writer'], raw)
    return returned(parse(raw.encode()), source, packet['roles']['writer'])


def returned(packet, source, writer):
    check(packet)
    if writer != packet['roles']['writer']:
        raise ValueError('Use the assigned writer')
    ast.parse(text(source))
    return seal(dict(packet=packet['sha256'], writer=writer,
                     source=sha256(source.encode()).hexdigest()))


def review(packet, receipt, source, critic, findings):
    check(receipt)
    if receipt != returned(packet,source,receipt['writer']) or critic != packet['roles']['critic']:
        raise ValueError('Check critic and exact writer output')
    tests = {c.name+'.'+m.name for c in ast.parse(source).body if isinstance(c,ast.ClassDef)
             for m in c.body if isinstance(m,ast.FunctionDef) and m.name.startswith('test')}
    if set(findings)-set(packet['required']):
        raise ValueError('Unknown obligation')
    gaps = []
    for key in packet['required']:
        item = findings.get(key)
        if not item or item.get('status') != 'detected':
            gaps.append(key)
            continue
        if item['test'] not in tests:
            raise ValueError('Locate the test in the returned source')
        for field in ('fault','evidence','falsePass'):
            text(item[field])
    return seal(dict(receipt=receipt['sha256'], critic=critic, gaps=gaps,
                     findings=findings, acceptance=False))

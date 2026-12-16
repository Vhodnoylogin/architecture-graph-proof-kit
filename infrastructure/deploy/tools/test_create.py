"""Freeze a dependent test graph, delegate it and audit returned coverage."""
import ast
from itertools import product
from hashlib import sha256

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


def verify_rows(model, result):
    """Cross-check the oracle with a second finite interpretation."""
    rows = result['cases']
    actual = [(compact(r['inputs']), r['verdict']) for r in rows]
    expected = []
    if model['profile'] == 'integer':
        c = model['interval']
        lo, hi = c['lower'], c['upper']
        for x in sorted({v+d for v in (lo,hi) for d in (-1,0,1)}):
            expected.append((compact({c['input']:x}), 'deny' if x < lo or x > hi else 'allow'))
        edges = [(0,1,c['input']), (len(rows)-2,len(rows)-1,c['input'])]
    else:
        active = {}
        for rule in model['rules']:
            if 'prior' in rule:
                del active[rule['prior']]
            if rule['op'] != 'withdraw':
                active[rule['id']] = rule
        axes = model['inputs']
        for bits in product([False,True],repeat=len(axes)):
            facts = {a if b else '!'+a for a,b in zip(axes,bits)}
            while True:
                extra = {r['then'] for r in active.values() if set(r['when']) <= facts} - facts
                if not extra:
                    break
                facts.update(extra)
            goal = model['outcome']
            if any('!'+f in facts for f in facts) or not {goal,'!'+goal} & facts:
                raise ValueError('Inconsistent or incomplete derivation')
            expected.append((compact(dict(zip(axes,bits))), 'allow' if goal in facts else 'deny'))
        edges = []
        for i,row in enumerate(rows):
            for j in range(i+1,len(rows)):
                diff = [a for a in axes if row['inputs'][a] != rows[j]['inputs'][a]]
                if len(diff)==1 and row['verdict'] != rows[j]['verdict']:
                    edges.append((i,j,diff[0]))
    if any(type(e[k]) is not int for e in result['boundaries'] for k in ('low','high')):
        raise ValueError('Use exact case indices')
    observed = [(e['low'],e['high'],e['input']) for e in result['boundaries']]
    if model['profile'] == 'boolean':
        unused = sorted(set(axes)-{axis for _,_,axis in edges})
        if unused != result['unvaried']:
            raise ValueError('Check unchanged axes')
    elif any(r['unchangedOnRejection'] is not (r['verdict']=='deny') for r in rows):
        raise ValueError('Check rejection effects')
    if actual != expected or sorted(observed) != sorted(edges):
        raise ValueError('Oracle disagrees with independent finite model')


def derive(model):
    if model['profile'] == 'integer':
        result = test_interval.derive(model['interval'])
        c = model['interval']
        mid = (c['lower'] + c['upper']) // 2
        typical = {c['input']: mid}
        if not c['lower'] <= mid <= c['upper'] or test_interval.inside(c,mid) is not True:
            raise ValueError('Invalid midpoint')
        reason = 'midpoint sampling assumption'
    elif model['profile'] == 'boolean':
        result = test_design.derive(model['inputs'], model['outcome'], model['rules'])
        typical = model['typical']
        reason = text(model['basis'])
        if result['status'] != 'specified' or not any(
                compact(row['inputs']) == compact(typical) for row in result['cases']):
            raise ValueError('Resolve missing, conflicting or unrepresentative conditions')
    elif model['profile'] == 'machine':
        from test_campaign import derive as machine
        return machine(model)
    else:
        raise ValueError('Select integer, boolean or machine')
    verify_rows(model,result)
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
    for key,goal in (sorted(roots.items()) if plan.get('version')==3 else roots.items()):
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
    for name in FACETS + tuple(sorted(set(plan['facets'])-set(FACETS))):
        if not ID.fullmatch(name):
            raise ValueError('Name each additional concern')
        item = plan['facets'][name]
        if set(item) not in ({'check'}, {'exclude'}):
            raise ValueError('Supply an obligation or justify exclusion')
        text(next(iter(item.values())))
        add('scope/'+name,'obligation' if 'check' in item else 'exclusion',item)
        for key in (sorted(plan['models']) if plan.get('version')==3 else plan['models']):
            edges.append([key,'considers','scope/'+name])
    extra = {}
    version = plan.get('version',2)
    if type(version) is not int or version not in (2,3):
        raise ValueError('Unknown campaign version')
    if version == 3:
        from test_campaign import assess
        from dependency_graph import DIGEST
        controls = plan['controls']
        if set(controls) != set(required) or not all(DIGEST.fullmatch(c) for c in controls.values()):
            raise ValueError('Pin one control per obligation')
        extra = dict(assessment=assess(plan,plan['assessment']),controls=controls)
    elif any(m['profile']=='machine' for m in plan['models'].values()) or previous and previous['version']==3:
        raise ValueError('Use a reviewed v3 campaign')
    return seal(dict(version=version, **extra, roles=roles, axioms=roots, promptHash=digest(prompt),
                     parent=plan.get('parent'), conceptChange=plan.get('conceptChange'),
                     products=products, binding=binding, api=text(plan['api']),
                     fixture=text(plan['fixture']), nodes=nodes, edges=edges,
                     required=required, acceptance=False))


def dispatch(packet, invoke):
    """Host adapter must launch a fresh writer without tools for reading prior suites."""
    check(packet)
    writer = packet['roles']['writer']
    raw = compact(packet)
    source = invoke(writer, raw)
    return source, returned(parse(raw.encode()), source, writer)


def returned(packet, source, writer):
    check(packet)
    if writer != packet['roles']['writer']:
        raise ValueError('Use the assigned writer')
    compile(text(source), "<writer>", "exec")
    return seal(dict(packet=packet['sha256'], writer=writer,
                     source=sha256(source.encode()).hexdigest()))


def review(packet, receipt, source, critic, findings):
    if packet['version']==3:
        raise ValueError('Use test_campaign.replay with an independent host')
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


def atomicity(source):
    """Advisory review only. Counting asserts cannot certify semantic independence."""
    candidates = []
    for cls in ast.parse(source).body:
        if not isinstance(cls,ast.ClassDef):
            continue
        for method in cls.body:
            if not isinstance(method,(ast.FunctionDef,ast.AsyncFunctionDef)) or not method.name.startswith('test'):
                continue
            checks = [n for n in ast.walk(method) if isinstance(n,ast.Assert) or
                      (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                       and n.func.attr.startswith('assert'))]
            compound = any(isinstance(arg,(ast.BoolOp,ast.Tuple)) for n in checks
                           for arg in (n.args if isinstance(n,ast.Call) else [n.test]))
            if len(checks)!=1 or compound:
                candidates.append(dict(test=cls.name+'.'+method.name,lines=sorted(n.lineno for n in checks),
                                       compound=compound))
    return dict(rule=test_design.workflow()['rule'],inspect=candidates,semanticReviewRequired=True)


def follow_up(task, operation, request, *, observe=None):
    """Replay the saved graph on return. Never run submitted source here."""
    packet = request['packet']
    check(packet)
    ref = packet['binding']
    if not ref:
        raise ValueError('Use a journal-bound packet')
    current = test_design.export(task, ref['assignment'], ref['design'],
                                 creation=request['creation'])
    # Unrelated journal activity is normal. Compare contract and scoped pins.
    current['binding']['journal'] = ref['journal']
    current['sha256'] = packet['sha256']
    if compact(current) != compact(packet):
        raise ValueError('Revisit the changed packet')
    if operation == 'test-author':
        from workspace_review import profiles
        from test_campaign import local_author
        cli,recipe,host = profiles(task.layout)
        profile = cli.bindings(recipe,host)[2]['developer']
        source, evidence = local_author(packet,profile['binding'],effort=profile['effort'],
            max_tokens=profile['maxTokens'],timeout=profile['timeoutSeconds'])
        follow_up(task,'test-return',dict(request,source=source,writer=packet['roles']['writer']))
        return dict(source=source,evidence=evidence,acceptance=False,atomicity=atomicity(source))
    if operation == 'test-return':
        return returned(packet, request['source'], request['writer'])
    if operation != 'test-review':
        raise ValueError('Unknown campaign operation')
    if packet['version']==3:
        from test_campaign import replay
        if observe is None:
            raise ValueError('Re-run through the trusted host adapter with an observation function')
        report = replay(packet, request['receipt'],request['source'],request['claims'],observe)
        follow_up(task,'test-return',dict(request,writer=packet['roles']['writer']))
    else:
        report = review(packet, request['receipt'], request['source'],
                  request['critic'], request['findings'])
    return seal(dict({k:v for k,v in report.items() if k!='sha256'},
                     atomicity=atomicity(request['source'])))

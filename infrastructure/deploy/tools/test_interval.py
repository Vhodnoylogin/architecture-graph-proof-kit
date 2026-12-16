"""A scalar interval supplied by an assignment, never by the implementation under test."""
from hashlib import sha256

from dependency_graph import DIGEST, ID, compact, parse


def validate(contract):
    fields = {'input','lower','upper','rejection','source'}
    if not isinstance(contract,dict) or set(contract) not in (fields,fields|{'previous'}):
        raise ValueError('Describe one closed integer interval, rejection behavior and source')
    field = contract['input']
    if not isinstance(field,str) or not ID.fullmatch(field):
        raise ValueError('Use a portable input name')
    # The adjacent points must survive an exact JSON round trip in other clients.
    for key in ('lower','upper'):
        n = contract[key]
        if type(n) is not int or abs(n)>2**53-2:
            raise ValueError('Use integer bounds with exactly representable neighbours')
    if contract['lower']>contract['upper']:
        raise ValueError('An empty interval has no positive boundary witness')
    if contract['rejection']!='unchanged':
        raise ValueError('Specify unchanged observed state on rejection for this profile')
    if not isinstance(contract['source'],str) or not contract['source'].strip() or len(contract['source'])>500:
        raise ValueError('Identify the source of this interval')
    if 'previous' in contract:
        check_ref(contract['previous'])


def check_ref(ref):
    if (not isinstance(ref,dict) or set(ref)!={'id','sha256'}
            or not isinstance(ref['id'],str) or not ID.fullmatch(ref['id'])
            or not isinstance(ref['sha256'],str) or not DIGEST.fullmatch(ref['sha256'])):
        raise ValueError('Identify an existing interval assignment by id and SHA-256')


def read_parent(tree, prefix, index, ref):
    check_ref(ref)
    key = ref['id']
    path = 'knowledge/assignments/'+key+'.json'
    source = dict(path=path,sha256=ref['sha256'])
    if not any(n['id']==key and n['kind']=='assignment' and n['source']==source for n in index['nodes']):
        raise ValueError('Stale interval source in the journal')
    raw = tree.blob(prefix+path)
    if sha256(raw).hexdigest()!=ref['sha256']:
        raise ValueError('Interval source digest changed')
    parent = parse(raw)
    if parent.get('id')!=key or 'interval' not in parent or 'reasoning' in parent:
        raise ValueError('Select a signed interval assignment')
    validate(parent['interval'])
    contract = parent['interval']
    expected, required = [], []
    project(contract,key,
            lambda name,kind,title: expected.append(dict(id=name,kind=kind,title=title,source=source)),
            lambda src,rel,dst: required.append(dict(source=src,relation=rel,target=dst)))
    if expected[0] not in index['nodes']:
        raise ValueError('Check the interval node against its assignment')
    links = [e for e in index['edges'] if e['source']==key and e['relation'] in ('specifies','revises-interval')]
    if sorted(map(compact,links))!=sorted(map(compact,required)):
        raise ValueError('Check the interval source links')
    return parent


def _scope(plan):
    return {p for step in plan['steps'] for p in step.get('products',[])}


def previous(tree, prefix, index, plan):
    contract = plan['interval']
    validate(contract)
    if not _scope(plan):
        raise ValueError('Identify the consumer of this interval')
    if 'previous' not in contract:
        return None
    prior = read_parent(tree,prefix,index,contract['previous'])
    if (prior['id']==plan['id'] or prior['interval']['input']!=contract['input']
            or _scope(prior)!=_scope(plan)):
        raise ValueError('Revisions must describe the same input and products under distinct IDs')
    return prior['interval']


def interval_id(root):
    return 'interval-'+sha256(root.encode()).hexdigest()


def project(contract, root, add, link):
    title = f"{contract['input']} in [{contract['lower']}, {contract['upper']}]"
    add(interval_id(root),'integer-interval',title)
    link(root,'specifies',interval_id(root))
    if 'previous' in contract:
        link(root,'revises-interval',contract['previous']['id'])


def points(contract):
    lo,hi = contract['lower'],contract['upper']
    return sorted({lo-1,lo,lo+1,hi-1,hi,hi+1})


def inside(contract, value):
    return contract['lower'] <= value <= contract['upper']


def derive(contract, prior=None):
    validate(contract)
    name = contract['input']
    samples = points(contract)
    cases = []
    for x in samples:
        ok = inside(contract,x)
        cases.append(dict(inputs={name:x},verdict='allow' if ok else 'deny',
                          unchangedOnRejection=not ok))
    pairs = [dict(input=name,low=i,high=i+1) for i in (0,len(samples)-2)]
    result = dict(profile='integer',interval=contract,cases=cases,boundaries=pairs,status='specified')
    if prior is not None:
        validate(prior)
        older, newer = set(points(prior)), set(samples)
        result['revision'] = dict(previous=contract['previous'],
            staleExpectations=sorted(x for x in older if inside(prior,x)!=inside(contract,x)),
            newSamples=sorted(newer-older),retiredSamples=sorted(older-newer))
    return result


def revisions(tree,prefix,index,ref):
    # Only explicit revisions make an interval historical. Do not infer a
    # replacement from timestamps, branch position or a similar title.
    indexed = {e['source'] for e in index['edges'] if e['relation']=='revises-interval'
               and e['target']==ref['id']}
    found = set()
    # Read only the assignment blobs that declare an interval. The assignment
    # and its interval node both carry the same source path and digest.
    roots = {n['id'] for n in index['nodes'] if n['kind']=='assignment'}
    sources = {n['source']['path']:n['source'] for n in index['nodes']
               if n['kind']=='integer-interval'}
    for path,source in sources.items():
        root = path.removeprefix('knowledge/assignments/').removesuffix('.json')
        if root not in roots or path!='knowledge/assignments/'+root+'.json':
            continue
        try:
            raw = tree.blob(prefix+path)
            plan = parse(raw)
        except (KeyError,ValueError,RecursionError):
            continue
        contract = plan.get('interval') if isinstance(plan,dict) else None
        if not isinstance(contract,dict) or contract.get('previous')!=ref:
            continue
        candidate = read_parent(tree,prefix,index,dict(id=root,sha256=source['sha256']))
        previous(tree,prefix,index,candidate)
        found.add(root)
    if indexed!=found:
        raise ValueError('Check interval revision links against saved assignments')
    return sorted(found)


def compare(expected, accepted, before, after):
    """Return None when an actual observation is missing or of the wrong type."""
    if type(expected) is not bool or type(accepted) is not bool:
        return None
    if accepted is not expected:
        return False
    if accepted:
        return True
    if type(before) is not bytes or type(after) is not bytes:
        return None
    return before==after


def render(spec, proof):
    """Return a portable unittest as data. No path or source from the author is executed."""
    if (spec.get('profile')!='integer' or spec['status']!='specified'
            or proof.get('status')!='model-checked' or proof.get('design')!=spec['sha256']
            or proof.get('acceptance') is not False):
        raise ValueError('Select a verified integer test design')
    samples = [(next(iter(c['inputs'].values())),c['verdict']=='allow') for c in spec['cases']]
    # Only integers, booleans and the digest can enter executable text.
    if (not DIGEST.fullmatch(spec['sha256']) or any(type(v) is not int for v,_ in samples)
            or spec['sha256']!=sha256(compact({k:v for k,v in spec.items() if k!='sha256'}).encode()).hexdigest()):
        raise ValueError('Read the original saved specification')
    return f'''"""Independent fixture required. observe(x) returns (accepted, before, after)."""
import unittest
from interval_fixture import observe

DESIGN_SHA256 = "{spec['sha256']}"
CASES = {samples!r}


class IntervalContract(unittest.TestCase):
    def test_decision(self):
        for value, expected in CASES:
            with self.subTest(value=value):
                accepted, _, _ = observe(value)
                self.assertIs(accepted, expected)

    def test_rejection_preserves_state(self):
        for value, expected in CASES:
            if not expected:
                with self.subTest(value=value):
                    _, before, after = observe(value)
                    if type(before) is not bytes or type(after) is not bytes:
                        self.fail('Rejection requires observable byte snapshots')
                    self.assertEqual(before, after)
'''

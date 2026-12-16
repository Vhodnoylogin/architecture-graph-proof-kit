"""Derive boundary witnesses from a pinned assignment before writing tests."""
from hashlib import sha256
from itertools import product

from dependency_graph import ID, compact
from requirement_analysis import replay


def workflow():
    """Shared guidance for all products, including projects without a workspace."""
    return dict(phase='requirement-analysis', assignmentField='tests',
                rule='One test, one observable property and independently identifiable failure.',
                steps=['derive typical inputs and boundaries from requirements',
                       'specify the oracle and counterexample before code',
                       'delegate to an independent writer', 'challenge each property',
                       'review atomicity and return evidence to the main assignment'],
                inspection='Reuse applicable evidence without a change plan')


class StaleTestInputs(ValueError):
    """A scoped commit moved while exporting a saved specification."""


def verdict(yes, no):
    if yes and no:
        return 'conflict'
    if yes:
        return 'allow'
    return 'deny' if no else 'missing'


def boundary(left, right):
    return {left,right} == {'allow','deny'}


def eligible(allow, deny, complete, adjacent):
    return allow and deny and complete and adjacent


def derive(inputs, outcome, rules):
    """Enumerate a bounded Boolean scope. No closed-world assumption on conclusions."""
    if (not isinstance(inputs,list) or not 1 <= len(inputs) <= 8
            or not all(isinstance(k,str) and ID.fullmatch(k) for k in [*inputs,outcome])
            or len(set(inputs+[outcome])) != len(inputs)+1):
        raise ValueError('Select one to eight distinct input atoms and a separate outcome')
    if len(rules)+len(inputs)>512:
        raise ValueError('Narrow the inherited rule set for this experiment')
    analysis = replay(dict(changes=[],goals=[outcome]),rules)['proposed']
    active = set(analysis['active'])
    if any(r['id'] in active and r['then'].removeprefix('!') in inputs for r in rules):
        raise ValueError('Use independent inputs. A selected input is already derived in this scope')
    names = {r['id'] for r in rules}
    keys = {}
    for atom in inputs:
        key = 'given-'+sha256(atom.encode()).hexdigest()
        if key in names:
            raise ValueError('Ambiguous scenario premise')
        keys[atom] = key
    cases, pairs = [], []
    for bits in product((False,True),repeat=len(inputs)):
        facts = [dict(id=keys[k],op='add',source='Hypothetical boundary input',
                      when=[],then=k if bit else '!'+k) for k,bit in zip(inputs,bits)]
        row = replay(dict(changes=facts,goals=[outcome]),rules)['proposed']
        support = row['support']
        status = verdict(outcome in support, '!'+outcome in support)
        if row['conflicts']:
            status = 'conflict'
        cases.append(dict(inputs=dict(zip(inputs,bits)),verdict=status,conflicts=row['conflicts'],
                          derivations={k:v for k,v in support.items() if v not in keys.values()}))
    for i,left in enumerate(cases):
        for j,atom in enumerate(reversed(inputs)):
            other = i ^ (1 << j)
            if i<other and boundary(left['verdict'],cases[other]['verdict']):
                pairs.append(dict(input=atom,low=i,high=other))
    values = {case['verdict'] for case in cases}
    varied = {pair['input'] for pair in pairs}
    ready = eligible('allow' in values,'deny' in values,values <= {'allow','deny'},bool(pairs))
    return dict(cases=cases,boundaries=pairs,unvaried=sorted(set(inputs)-varied),
                status='specified' if ready else 'needs-analysis')


def design(tree, prefix, index, request, products):
    """Derive only from the saved parent's adopted rules. Never include a hypothetical repair."""
    from requirement_analysis import history
    from dependency_graph import parse
    interval = isinstance(request,dict) and request.get('profile')=='integer'
    fields = {'id','parent','observe','setup','restore'} | ({'profile'} if interval else {'inputs','outcome'})
    if not isinstance(request,dict) or set(request)!=fields:
        raise ValueError('Specify the parent, scope, fixture, observation and restoration')
    for key in ('id','observe','setup','restore'):
        if not isinstance(request[key],str) or not request[key].strip() or len(request[key])>400:
            raise ValueError('Describe the test contract concisely')
    if not ID.fullmatch(request['id']):
        raise ValueError('Use a portable assignment ID')
    parent = request['parent']
    if interval:
        import test_interval
        saved = test_interval.read_parent(tree,prefix,index,parent)
        prior = test_interval.previous(tree,prefix,index,saved)
        facts = test_interval.derive(saved['interval'],prior)
    else:
        rules = history(tree,prefix,index,dict(parent=parent))
        saved = parse(tree.blob(prefix+'knowledge/assignments/'+parent['id']+'.json'))
        facts = derive(request['inputs'],request['outcome'],rules)
    request = {k:request[k] for k in sorted(request)}
    request['parent'] = dict(id=parent['id'],sha256=parent['sha256'])
    root = request['id']
    if parent['id']==root:
        raise ValueError('Use a distinct test assignment')
    bound = {p for step in saved['steps'] for p in step.get('products',[])}
    if bound!={e['target'][7:] for e in index['edges'] if e['source']==parent['id']
               and e['relation']=='references' and e['target'].startswith('@graph/')}:
        raise ValueError('Reconcile the parent product references first')
    if not bound or not bound<=set(products):
        raise ValueError('Read the parent products in this task before designing their tests')
    pins = {k:products[k] for k in sorted(bound)}
    body = dict(version=1,contract=request,products=pins,**facts)
    return dict(body,sha256=sha256(compact(body).encode()).hexdigest())


def _id(root, suffix):
    return 'design-'+sha256((root+'/'+suffix).encode()).hexdigest()


def assignment(spec):
    req = spec['contract']
    root = req['id']
    steps = []
    domain = 'integer' if spec.get('profile')=='integer' else 'Boolean'
    for key,title,check in [
        ('boundaries',f'Review derived {domain} boundaries','Check witnesses, conflicts and missing premises'),
        ('scenarios','Select concrete scenarios','Check realizability and independence of inputs'),
        ('formal','Verify the test specification','Check the oracle and negative control against the contract'),
        ('code','Implement the specified tests','Bind test source and observations to the specification'),
        ('review','Return results to the parent','Check faults, independent critique and limitations')]:
        name = _id(root,key)
        steps.append(dict(id=name,title=title,products=sorted(spec['products']),
                          requires=[steps[-1]['id']] if steps else [],
                          checks={_id(root,key+'-check'):check}))
    return dict(id=root,title='Test design for '+req['parent']['id'],
                origin='Derived from journal assignment '+req['parent']['id'],steps=steps)


def project(spec, add, link):
    req = spec['contract']
    root = req['id']
    link(root,'tests-assignment',req['parent']['id'])
    ident = _id(root,'contract')
    add(ident,'test-contract',req['observe'])
    link(root,'design-'+spec['status'],ident)
    for i,row in enumerate(spec['cases']):
        case = _id(root,str(i))
        if spec.get('profile')=='integer':
            bits = str(row['inputs'][spec['interval']['input']])
        else:
            bits = ''.join(str(int(row['inputs'][key])) for key in req['inputs'])
        add(case,'test-case',bits+' → '+row['verdict'])
        link(ident,'contains',case)
    for pair in spec['boundaries']:
        link(_id(root,str(pair['low'])),'boundary-with',_id(root,str(pair['high'])))


def vectors(spec):
    """Return data, never executable code or acceptance. Unresolved designs have no oracle."""
    if spec['status']!='specified':
        return []
    if spec.get('profile')=='integer':
        return [dict(inputs=row['inputs'],expected=row['verdict']=='allow',
                     unchangedOnRejection=row['unchangedOnRejection']) for row in spec['cases']]
    return [dict(inputs=row['inputs'],expected=row['verdict']=='allow') for row in spec['cases']]


def verify_saved(tree, prefix, index, root, pins, expected, *, historical=False):
    """Re-derive from the authoritative parent and current product pins before export."""
    from dependency_graph import parse
    if not isinstance(root,str) or not ID.fullmatch(root):
        raise ValueError('Select a saved assignment')
    path = 'knowledge/assignments/'+root+'.json'
    raw = tree.blob(prefix+path)
    source = dict(path=path,sha256=sha256(raw).hexdigest())
    if not any(n['id']==root and n['kind']=='assignment' and n['source']==source for n in index['nodes']):
        raise ValueError('Stale test assignment')
    saved = parse(raw)
    if saved.get('id')!=root or 'testDesign' not in saved:
        raise ValueError('Select a test design')
    original = saved['testDesign']
    if historical:
        if not set(original['products'])<=pins.keys():
            raise ValueError('Read the original products before inspecting a saved test')
        pins = original['products']
    spec = design(tree,prefix,index,original['contract'],pins)
    if (compact(spec)!=compact(saved['testDesign']) or spec['sha256']!=expected or spec['contract']['id']!=root
            or spec['status']!='specified'):
        raise ValueError('Revisit the requirements and preview a current, complete design')
    # Rebuild the expected graph independently. A matching file alone cannot
    # vouch for lost cases, a changed prerequisite or a second parent.
    from journal_assignment import prepare
    expected_graph = dict(project=index['project'],nodes=[],edges=[])
    _,canonical = prepare(expected_graph,assignment(spec),pins,design=spec)
    keys = {n['id'] for n in expected_graph['nodes']}
    related = [e for e in index['edges'] if
               (e['source'] in keys and e['relation'] in
                {'requires','references','tests-assignment','contains','boundary-with',
                 'design-specified','design-needs-analysis'}) or
               (e['source']==index['project'] and e['target']==root and e['relation']=='contains')]
    nodes = [n for n in index['nodes'] if n['id'] in keys or n['source']==source]
    if (raw!=canonical or sorted(map(compact,nodes))!=sorted(map(compact,expected_graph['nodes']))
            or sorted(map(compact,related))!=sorted(map(compact,expected_graph['edges']))):
        raise ValueError('Check the saved test assignment, parent link and case graph')
    return spec


def export(task, assignment, sha256, *, code=False, history=False, creation=None):
    """Provide the verified table and optionally a checked source proposal."""
    from workspace_task import scope
    import test_interval
    from workspace_layout import git
    from federated_graph_sources import GitTree
    from dependency_graph import parse
    with task.locked():
        state = task.load()
        if state['phase']!='active' or (code and state.get('request')):
            raise ValueError('Resume the selected task')
        current = scope(task.layout,state['products'])
        pins = {p:current['contexts'][p]['commit'] for p in state['products']}
        repo = task.layout.paths['journal']
        tree = GitTree(repo,current['journal'])
        prefix = 'projects/'+task.layout.project+'/'
        index = parse(tree.blob(prefix+'index/journal-graph.json'))
        if history and code:
            raise ValueError('Historical inspection cannot generate code')
        spec = verify_saved(tree,prefix,index,assignment,pins,sha256,historical=history)
        # A sibling revision may be an alternative. Never silently follow it.
        successors = sorted(e['source'] for e in index['edges'] if
                            e['target']==spec['contract']['parent']['id'] and e['relation']=='reconsiders')
        replies = dict(reconsideredBy=successors,contract=spec['contract'],sha256=sha256,products=spec['products'],
                       vectors=vectors(spec),journal=current['journal'],acceptance=False)
        if spec.get('profile')=='integer':
            parent = spec['contract']['parent']
            if '@journal/'+parent['id'] in current.get('intervalRevisionIssues',[]):
                raise ValueError('Repair interval revision links against saved assignments')
            revisions = test_interval.revisions(tree,prefix,index,parent)
            replies.update(interval=spec['interval'],revision=spec.get('revision'),revisedBy=revisions)
            if revisions:
                replies.update(historical=True,vectors=[])
        if history:
            replies.update(historical=True,vectors=[],savedCases=spec['cases'],
                           changedProducts=sorted(p for p,v in spec['products'].items() if pins.get(p)!=v))

        def confirm_inputs():
            # Read the journal on both sides of the product observations.
            # Commits are immutable, matching tips do not promise future freshness.
            if (git(repo,'rev-parse','HEAD')!=current['journal'] or
                    any(git(task.layout.paths[k],'rev-parse','HEAD')!=pins[k] for k in spec['products']) or
                    git(repo,'rev-parse','HEAD')!=current['journal']):
                raise StaleTestInputs('Read the current journal and products before exporting')

        if creation is not None:
            from test_create import freeze
            from requirement_analysis import history as inherited
            if code or history or replies.get('historical') or successors:
                raise ValueError('Review successor assignments before delegating')
            plan = creation['plan']
            if plan.get('version') == 3:
                model = plan['models'][creation['anchor']]
            else:
                model, = plan['models'].values()
            req = spec['contract']
            if spec.get('profile') == 'integer':
                expected = dict(profile='integer', interval=spec['interval'])
            else:
                expected = dict(profile='boolean', inputs=req['inputs'], outcome=req['outcome'],
                                rules=inherited(tree,prefix,index,dict(parent=req['parent'])))
            if (plan['products'] != spec['products'] or
                    any(compact(model.get(k)) != compact(v) for k,v in expected.items())):
                raise ValueError('Match the saved parent rules and products')
            packet = freeze(plan, creation.get('previous'), dict(assignment=assignment,
                            design=sha256, journal=current['journal'], contract=req))
        if code:
            if replies.get('historical'):
                raise ValueError('Select the applicable interval revision before generating tests')
            if spec.get('profile')!='integer':
                raise ValueError('Use test-vectors for Boolean inputs')
            import interval_proof
            confirm_inputs()
            proof = interval_proof.for_task(task,state,spec)
        # Hold the project writer only for final validation and publication.
        # Model execution must not monopolize the journal while it runs.
        from workspace_checkpoint import writer
        with writer(task.layout.project):
            confirm_inputs()
            if not code:
                return packet if creation is not None else replies
            replies['python'] = test_interval.render(spec,proof)
            replies['proof'] = proof
            from hashlib import sha256 as digest
            proposals = state.setdefault('testProposals',{})
            prior = proposals.get(spec['sha256'])
            record = dict(
                assignment=assignment,products=spec['products'],journal=current['journal'],
                proof=proof,sourceSha256=digest(replies['python'].encode()).hexdigest())
            if prior and prior!=record:
                # Preserve different observations without treating log timestamps
                # or paths as additional specification coverage.
                previous = state.setdefault('previousTestProposals',[])
                if prior not in previous:
                    previous.append(prior)
            proposals[spec['sha256']] = record
            task.save(state)
        return replies

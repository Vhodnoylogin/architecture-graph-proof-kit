"""Versioned product descriptions. Pure review projection, then managed Git transitions."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re

from workspace_layout import child, direct, git, key, read, write


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                             separators=(',', ':')).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(row, names):
    for name in names.split():
        require(isinstance(row.get(name), str) and row[name].strip(), 'Missing ' + name)


def revision(value):
    require(re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', value), 'Use an exact revision')


def evaluate(document, history):
    d = document
    fields(d, 'request interpretation concept bounds author project product task base kind')
    revision(d['base'])
    require(d['kind'] in ('code', 'research', 'description'), 'Unknown activity')
    plan = d['plan']
    fields(plan, 'goal initial changes outputs criteria limits impact')
    for items in (plan['steps'], plan['paths'], d['assumptions'], d['questions']):
        require(isinstance(items, list) and all(isinstance(x, str) and x.strip() for x in items),
                'Expected text list')
    require(plan['steps'] and bool(plan['paths']) == (d['kind'] == 'code'), 'Check steps and scope')
    for name in plan['paths']:
        require(not re.search(r'(^/|\\|:|(^|/)\.\.?(/|$))', name), 'Use relative file names')
    req = d['requirements']
    for mapping in (req, d['decisions'], d['checks']):
        require(mapping and isinstance(mapping, dict), 'Empty description')
        for name, value in mapping.items():
            key(name)
            require(isinstance(value, str) and value.strip(), 'Missing statement')
    for name, value in d['dependencies'].items():
        key(name)
        revision(value)
    require(set(d.get('upgrades',{})) <= set(d['dependencies']), 'Unknown provider')
    queue = d['backlog'] + d['bugs']
    require(len(queue) == len(set(queue)) and set(queue) == set(req), 'Reconcile backlog')
    require({'critic','formal'} <= d['checks'].keys() and type(d['budget']) is int and
            d['budget'] > 0, 'Plan independent and formal checks')
    issues = list(d['questions'])
    if len({v.strip().casefold() for v in req.values()}) != len(req):
        issues.append('Duplicate requirement')
    for a, b in d.get('conflicts', []):
        require(a in req and b in req, 'Unknown conflict')
        issues.append([a, b])
    tests = {}
    for row in d['tests']:
        fields(row, 'id requirement case oracle fault')
        name = key(row['id'])
        require(name not in tests and row['requirement'] in req, 'Duplicate or orphan case')
        if d['kind']=='code' or 'expected' in row:
            fields(row, 'expected')
        tests[name] = row
    require({t['requirement'] for t in tests.values()} == set(req), 'Uncovered requirement')
    if d['kind'] == 'code':
        for case in ('typical', 'boundary', 'negative', 'error'):
            if not any(t['case'] == case for t in tests.values()):
                fields(d.get('exclusions', {}), case)
    current = digest(d)
    latest, counts = {}, {}
    for row in history:
        fields(row, 'inputs check status actor reason')
        if row['inputs'] != current:
            continue
        name = row['check']
        state = row['status']
        require(name in d['checks'] and state in
                ('passed','failed','counterexample','unknown','skipped','na'), 'Unknown review')
        require(name != 'critic' or (row['actor'].strip().casefold() != d['author'].strip().casefold()
                                     and state != 'na'), 'Independent review required')
        require(isinstance(row['questions'], list) and isinstance(row['findings'], list),
                'Include questions and findings')
        counts[name] = counts.get(name, 0) + 1
        if state in ('failed','counterexample') or counts[name] > d['budget']:
            issues.append(row)
        if name in latest and (latest[name]['questions'] or latest[name]['findings']):
            fields(row, 'resolution')
        latest[name] = row
    limits = []
    for name, purpose in d['checks'].items():
        row = latest.get(name)
        if not row or row['questions'] or row['findings'] or row['status'] == 'unknown':
            issues.append(name)
        elif row['status'] == 'skipped':
            limits.append(dict(check=name, inputs=current, purpose=purpose, reason=row['reason']))
    status = 'blocked' if issues else 'limited' if limits else 'checked'
    spec = None if issues else dict(inputs=current, checks=digest(latest), base=d['base'],
        requirements=req, decisions=d['decisions'], plan=plan, dependencies=d['dependencies'],
        tests=tests, limitations=limits)
    nodes = dict(request=d['request'], interpretation=d['interpretation'], concept=d['concept'],
                 plan=plan, criteria=plan['criteria'], spec=spec)
    edges = [['request','interpretation'], ['interpretation','concept'], ['plan','criteria'],
             ['criteria','spec']]
    for group in ('requirements','decisions','dependencies','checks'):
        for name, value in d[group].items():
            node = group + '/' + name
            nodes[node] = value
            edges.extend([['concept', node], [node, 'plan']])
    for name in queue:
        node = ('bugs/' if name in d['bugs'] else 'backlog/') + name
        nodes[node] = name
        edges.extend([['requirements/'+name, node], [node,'plan']])
    for name, test in tests.items():
        nodes['test/'+name] = test
        edges.extend([['requirements/'+test['requirement'], 'test/'+name], ['test/'+name,'spec']])
    for item in limits:
        node = 'limit/' + item['check']
        nodes[node] = item
        edges.extend([[node, target] for target in list(nodes)
                      if target.startswith(('requirements/', 'test/')) or target in ('plan','spec')])
    return dict(status=status, limitations=limits, issues=issues, spec=spec,
                graph=dict(nodes=nodes, edges=edges), inputs=current)


def root(project):
    return 'projects/' + key(project) + '/'


def policy(repo, project, head):
    path = root(project) + 'architecture/descriptions.json'
    if not git(repo, 'ls-tree', head, '--', path):
        return {}
    cfg = json.loads(git(repo, 'show', head + ':' + path))
    require(cfg['version'] == 1 and isinstance(cfg['products'], dict), 'Invalid description policy')
    for product, adapters in cfg['products'].items():
        key(product)
        require(isinstance(adapters, dict), 'Expected adapter map')
        for name, adapter in adapters.items():
            key(name)
            fields(adapter, 'interface scenario criteria limitations commandHash stdoutHash environment')
    return cfg['products']


def adoption(layout, state):
    products = policy(layout.paths['journal'], layout.project, state['context']['journal'])
    return {p: digest(products[p]) for p in state['products'] if p in products}


def read_chain(repo, path, head):
    if not git(repo, 'ls-tree', head, '--', path):
        return []
    rows = json.loads(git(repo, 'show', head + ':' + path))
    previous = None
    for row in rows:
        require(row['previous'] == previous and row['version'] == 1, 'Broken history')
        previous = digest(row)
    return rows


def inspect_state(layout, state, product):
    from workflow_entry import checkout_for
    repo = layout.paths['journal']
    head = git(repo,'rev-parse','HEAD')
    require(git(repo,'branch','--show-current') == 'projects/'+layout.project, 'Restore journal branch')
    path = root(layout.project)+'knowledge/descriptions/'+key(product)+'/'+state['instance']+'.json'
    checkout = checkout_for(layout, state, product)
    rows = read_chain(repo, path, head)
    adapters = policy(repo, layout.project, head).get(product, {})
    pinned = state.get('descriptions', {}).get(product)
    if product in state.get('requiredDescriptions', []):
        require(product in policy(repo,layout.project,head), 'Restore adopted policy')
    if pinned:
        require(pinned == digest(adapters),
                'Description policy changed')
    return repo, head, path, checkout, rows, adapters


def clean(repo):
    require(not git(repo,'status','--porcelain','--untracked-files=all'), 'Save or preserve changes')
    return git(repo, 'rev-parse', 'HEAD')


def delta(repo, base, sha):
    git(repo,'merge-base','--is-ancestor',base,sha)
    return sorted(filter(None,git(repo,'diff','--no-renames','--name-only','-z',base,sha).split('\0')))


def dependencies(layout, doc):
    for name, sha in doc['dependencies'].items():
        require(name in layout.manifest['products'] and clean(layout.paths[name]) == sha,
                'Review dependency '+name)


def run_adapter(layout, checkout, product, name, adapter, sha):
    from resource_manager import run
    binding = child(layout.paths['state'], 'interfaces/'+key(product)+'/'+key(name)+'.json')
    argv = read(binding)['argv']
    require(isinstance(argv, list) and argv and all(isinstance(x,str) for x in argv),
            'Use a reviewed native argument list')
    exe = direct(Path(argv[0]))
    for arg in argv[1:]:
        if not arg.startswith('-') and (checkout/arg).is_file():
            child(checkout,arg)
            git(checkout,'ls-files','--error-unmatch','--',arg)
    def identity():
        return digest([sha256(exe.read_bytes()).hexdigest(), argv[1:]])
    require(identity() == adapter['commandHash'] and clean(checkout) == sha, 'Adapter or source changed')
    env = {k:v for k,v in os.environ.items() if k.upper() in
           ('SYSTEMROOT','TEMP','TMP','LANG','WINDIR','SYSTEMDRIVE')}
    proc = run('workspace-task',argv,cwd=checkout,project_id=layout.project,
               env=env,timeout=90,capture_output=True)
    require(identity() == adapter['commandHash'] and clean(checkout) == sha, 'Changed during run')
    out = sha256(proc.stdout).hexdigest()
    return dict(adapter=name, definition=digest(adapter), commit=sha, platform=platform.platform(),
                stdout=out, stderr=sha256(proc.stderr).hexdigest(), exit=proc.returncode,
                observation=proc.stdout[:2048].decode('utf8','replace'),
                status='passed' if proc.returncode == 0 and out == adapter['stdoutHash'] else 'failed')


def implement(layout, checkout, product, frozen, data, adapters, apply, state):
    doc = frozen['document']
    spec = frozen['review']['spec']
    require(spec and data['spec'] == digest(spec), 'Save an agreed specification first')
    dependencies(layout, doc)
    sha = clean(checkout)
    changes = delta(checkout, spec['base'], sha)
    from federated_graph_sources import GitTree, select
    snapshot = select(GitTree(checkout,sha).entry)[0]
    if state.get('applied',{}).get(product)==sha and snapshot in changes:
        before = state['base'][product]
        if snapshot not in delta(checkout,spec['base'],before) and git(checkout,'rev-parse',sha+'^')==before:
            changes.remove(snapshot)
    require(set(changes) <= set(spec['plan']['paths']) and
            bool(changes) == (doc['kind']=='code'), 'Revise description and plan for changed scope')
    require(data['commit'] == sha and set(data['technical']) == set(changes), 'Map exact diff')
    for row in data['technical'].values():
        fields(row, 'module symbol interface requirement')
        require(row['requirement'] in spec['requirements'], 'Unknown implementation link')
    require(set(data['results']) == set(spec['tests']), 'Missing test evidence')
    limits = list(spec['limitations'])
    failures = []
    unknown = []
    for name, result in data['results'].items():
        fields(result,'reason')
        require(result['commit'] == sha and result['test'] == digest(spec['tests'][name]),
                'Stale test result')
        require(result['status'] in ('passed','failed','counterexample','unknown','skipped'),
                'Unknown test status')
        if result['status']=='skipped':
            limits.append(dict(check='test/'+name, reason=result['reason'], inputs=digest([spec,sha])))
        elif result['status']=='unknown':
            unknown.append(name)
        elif result['status']!='passed':
            failures.append(name)
        else:
            fields(result,'evidence detected')
            require(result['detected']==spec['tests'][name]['fault'], 'Wrong control')
            fields(spec['tests'][name], 'expected')
            proof = verify_blob(layout.paths['journal'], result['evidence'], result['sha256'],
                                git(layout.paths['journal'],'rev-parse','HEAD'))
            require(result['evidence'].startswith(root(layout.project)+'knowledge/'), 'Use journal evidence')
            require(proof['test']==result['test'] and proof['commit']==sha and
                    proof['fault']==result['detected'], 'Unrelated test evidence')
            control(spec['tests'][name],proof)
    field = data['field']
    name = doc.get('adapter')
    if name:
        require(name in adapters and adapters[name]['interface'] != 'unit', 'Select a product interface')
        if field.get('status') == 'skipped':
            fields(field,'reason')
            limits.append(dict(check='field',reason=field['reason'],inputs=digest([spec,sha])))
        else:
            require(apply, 'Use --apply to run the locally bound interface')
            field = run_adapter(layout,checkout,product,name,adapters[name],sha)
            if field['status'] != 'passed':
                failures.append('field')
    else:
        fields(field,'reason')
        require(field['status']=='skipped' or (doc['kind']!='code' and field['status']=='na'),
                'Missing adapter is not product acceptance')
        if field['status']=='skipped':
            limits.append(dict(check='field',reason=field['reason'],inputs=digest([spec,sha])))
    graph = json.loads(json.dumps(frozen['review']['graph']))
    for provider, pin in doc['dependencies'].items():
        node = 'provider/'+provider
        graph['nodes'][node] = dict(commit=pin,accepted=False)
        graph['edges'].extend([['dependencies/'+provider,node],[node,'field']])
        if provider in doc.get('upgrades',{}):
            candidate = doc['upgrades'][provider]
            old = candidate['previous']
            revision(old)
            require(old != pin, 'Supply previous dependency revision')
            source = root(layout.project)+'knowledge/descriptions/'+provider+'/'+key(candidate['instance'])+'.json'
            receipts = read_chain(layout.paths['journal'],source,frozen['journal'])
            require(receipts and receipts[-1].get('result',{}).get('commit') == pin and
                    receipts[-1]['result']['status']=='checked', 'Check provider before consumer')
            graph['nodes'][node].update(previous=old,receipt=digest(receipts[-1]))
            if field['status']=='na':
                raise ValueError('Check provider changes through the consumer')
            graph['nodes'][node]['eligibleForAdoption']=field['status']=='passed' and not (limits or failures or unknown)
    graph['nodes'].update(implementation=dict(commit=sha, files=data['technical']),
                          results=data['results'], field=field)
    graph['edges'].extend([['spec','implementation'],['implementation','results'],['results','field']])
    for path, row in data['technical'].items():
        graph['nodes']['file/'+path] = row
        graph['edges'].extend([['implementation','file/'+path],['file/'+path,'requirements/'+row['requirement']]])
    for case in data['results']:
        graph['edges'].append(['test/'+case,'results'])
    for item in limits:
        node = 'limit/'+item['check']
        graph['nodes'][node] = item
        graph['edges'].extend([[node,n] for n in ('spec','implementation','results','field')])
    return dict(spec=data['spec'],inputs=digest(doc),commit=sha,graph=graph,limitations=limits,failures=failures,unknown=unknown,
                status='blocked' if failures or unknown else 'limited' if limits else 'checked')


def control(case, proof):
    fields(proof,'negative actual command runner')
    require(proof['observed']==case['oracle'] and proof['actual']==case['expected']
            and proof['negative']!=proof['actual'] and proof['outcome']=='assertion-failed',
            'Check control observations')


def verify_blob(repo, path, expected, sha):
    import subprocess
    child(repo, path)
    raw = subprocess.check_output(['git','--no-replace-objects','-C',str(repo),'show',sha+':'+path])
    require(expected == sha256(raw).hexdigest(), 'Evidence hash mismatch')
    return json.loads(raw)


def operation(task, data, apply):
    with task.locked():
        state = task.load()
        product = data['product']
        require(product in state['products'], 'Start the product task')
        repo, head, path, checkout, rows, adapters = inspect_state(task.layout,state,product)
        previous = digest(rows[-1]) if rows else None
        action = data.get('action','read')
        if action == 'read':
            return dict(path=path, previous=previous, adapters=adapters, events=rows)
        require(state['phase']=='active' and previous == data['previous'], 'Refresh task history')
        require(not git(repo,'status','--porcelain','--',path), 'Save pending journal changes first')
        require(previous == state.get('descriptionHeads',{}).get(product), 'Restore recorded event head')
        prior = next((r for r in reversed(rows) if 'document' in r), None)
        row = dict(version=1, previous=previous, action=action, journal=head,
                   instance=state['instance'], product=product, policy=digest(adapters))
        if action == 'review':
            doc = data['document']
            require((doc['project'],doc['task'],doc['product']) ==
                    (task.layout.project,state['id'],product), 'Different task scope')
            require(doc['request'] == state['objective'], 'Preserve the original task request')
            require(not doc.get('adapter') or doc['adapter'] in adapters, 'Unknown adapter')
            if prior and digest(prior['document']) != digest(doc):
                fields(data,'revisionReason')
                row['revisionReason'] = data['revisionReason']
            if not prior or prior['document'] != doc:
                require(clean(checkout) == doc['base'] == state.get('descriptionBases',{}).get(
                    product,state['context']['contexts'][product]['commit']), 'Start from a clean base')
                for path_name in doc['plan']['paths']:
                    child(checkout,path_name)
            dependencies(task.layout, doc)
            history = [check for r in rows for check in r.get('reviews',[])]
            review = evaluate(doc,history + data['reviews'])
            if review['spec'] and (not prior or not prior['review']['spec'] or prior['document'] != doc):
                require(clean(checkout)==doc['base'], 'Save specification before editing')
            row.update(document=doc, reviews=data['reviews'], review=review)
            result = review
        elif action == 'finish':
            require(prior and prior['policy'] == digest(adapters), 'Review the current adapter first')
            result = implement(task.layout,checkout,product,prior,data,adapters,apply,state)
            for old in rows:
                last = old.get('result',{})
                if (last.get('commit'),last.get('inputs')) == (result['commit'],result['inputs']) and last['failures']:
                    result['status']='blocked'
                    result['failures']=sorted(set(result['failures']+last['failures']))
            if result['status']!='checked':
                for name,provider in result['graph']['nodes'].items():
                    if name.startswith('provider/'):
                        provider['eligibleForAdoption']=False
            row.update(result=result)
        else:
            raise ValueError('Unknown description operation')
        if apply:
            require(head == git(repo,'rev-parse','HEAD') and not git(repo,'status','--porcelain','--',path),
                    'Journal moved, retry')
            write(child(repo,path),rows+[row])
            state.setdefault('descriptions',{})[product]=digest(adapters)
            state.setdefault('descriptionBases',{})[product]=(row.get('document') or prior['document'])['base']
            state.setdefault('descriptionHeads',{})[product]=digest(row)
            task.save(state)
        return dict(result,path=path,previous=digest(row),savedToDisk=apply)


def gate(layout,state,files=None):
    outcomes = {}
    for product in state.get('descriptions',{}):
        repo, head, path, checkout, rows, adapters = inspect_state(layout,state,product)
        require(rows and not git(repo,'status','--porcelain','--',path)
                and digest(rows[-1]) == state.get('descriptionHeads',{}).get(product),
                'Save and review the current product specification')
        prior = next(r for r in reversed(rows) if 'document' in r)
        spec = prior['review']['spec']
        require(spec and prior['policy']==digest(adapters), 'Resolve specification review')
        dependencies(layout, prior['document'])
        if files is not None:
            require(all(f['to'] in spec['plan']['paths'] for f in files if f['role']==product),
                    'Checkpoint outside specification')
            continue
        result = rows[-1].get('result',{})
        require(result.get('status') in ('checked','limited') and result['spec']==digest(spec)
                and result['commit']==clean(checkout), 'Run description finish and save the exact result')
        outcomes[product] = dict(status=result['status'], limitations=result['limitations'],
                                 journal=head, path=path, event=digest(rows[-1]))
    return outcomes


def require_issue_result(layout, product, subject, head, sha):
    repo = layout.paths['journal']
    if product not in policy(repo, layout.project, head):
        return
    folder = root(layout.project)+'knowledge/descriptions/'+key(product)+'/'
    matched = []
    for name in git(repo,'ls-tree','-r','--name-only',head,'--',folder).splitlines():
        rows = read_chain(repo,name,head)
        prior = next((row for row in reversed(rows) if 'document' in row),None)
        if prior and prior['document'].get('subject') == subject:
            result = rows[-1].get('result',{})
            if result.get('commit') != sha:
                continue
            if result['status']=='blocked':
                raise ValueError('Resolve a conflicting observation on this revision')
            if result['status']=='checked':
                dependencies(layout,prior['document'])
                matched.append((digest(prior['document']), rows[-1]['policy']))
            elif result['status']=='limited':
                matched.append((digest(prior['document']), None))
    expected=digest(policy(repo,layout.project,head)[product])
    checked={doc for doc,policy_pin in matched if policy_pin==expected}
    require(checked and checked=={doc for doc,_ in matched}, 'Pending description acceptance')

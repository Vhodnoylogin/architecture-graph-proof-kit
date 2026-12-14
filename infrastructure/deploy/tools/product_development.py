"""Validate development records and plan from the active project's dependency graph."""
from collections import defaultdict, deque
from hashlib import file_digest
import re

import dependency_graph as graph
from layout import project_path, project_relative


CHANGE_DIRECTORY = 'knowledge/product-changes'
USES = graph.USES
ADOPTION_METHODS = {'test', 'review', 'measurement'}


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


def ids(values):
    return (isinstance(values, list) and all(isinstance(value, str) and graph.ID.fullmatch(value) for value in values)
            and len(values) == len(set(values)))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def read_json(path):
    with path.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError(f'{path.name}: development input exceeds 1 MiB')
    return raw, graph.parse(raw)


def evidence_file(journal, name):
    if not isinstance(name, str) or not graph.KNOWLEDGE.fullmatch(name):
        raise ValueError('Use a project-relative evidence path under knowledge/')
    source = journal / name
    if not source.resolve().is_relative_to(journal) or not source.is_file():
        raise ValueError(f'Missing project evidence: {name}')
    return source


def check_execution_receipts(record, load, *, local=None, project=None, checkout=None):
    """Check test execution receipts against the exact revision and recorded commands."""
    from product_acceptance import RUN_STATUSES, validate_acceptance_receipt, validate_test_receipt
    from product_test_run import verify_local_receipt

    def read(path, stage, digest):
        raw = load(path)
        if graph.digest(raw) != digest:
            raise ValueError(f'The exact managed {stage} receipt changed')
        if local is not None:
            return verify_local_receipt(local / 'product-test-logs', raw, stage=stage,
                                        project=project, product=record['product'])
        receipt = graph.parse(raw)
        if record['version'] == 4 and project is not None and receipt.get('project') != project:
            raise ValueError('The runner receipt belongs to a different project')
        return receipt

    tests = []
    for check in record['checks']:
        if check['method'] == 'test':
            path = check['execution']['receipt']
            receipt = read(path, 'test', check['evidenceSha256'][path])
            validate_test_receipt(check, receipt, record)
            tests.append(receipt)
    if record['version'] == 4:
        check_verified_tests(record, tests, load, checkout=checkout)
        from agent_review import validate_delivery

        review = record['agentReview']
        raw = load(review['path'])
        if graph.digest(raw) != review['sha256']:
            raise ValueError('The exact independent review receipt changed')
        validate_delivery(record, raw, checkout=checkout, local=local, project=project)
    acceptance = record['productAcceptance']
    if acceptance['status'] in RUN_STATUSES:
        path = acceptance.get('executionReceipt')
        if path is not None:
            validate_acceptance_receipt(record, read(path, 'acceptance', acceptance['evidence'][path]))
        elif local is not None:
            raise ValueError('Run managed product acceptance after the exact passing implementation tests')


def check_verified_tests(record, receipts, load, *, checkout=None):
    from product_source_graph import test_bindings, validate_tests
    from product_test_efficacy import validate_run

    reference = record['plan']
    plan_bytes, proof_bytes = (load(reference[field]) for field in ('path', 'receipt'))
    if any(graph.digest(raw) != reference[key] for raw, key in [
            (plan_bytes, 'sha256'), (proof_bytes, 'receiptSha256')]):
        raise ValueError('The exact test plan or Lean receipt changed')
    plan, proof = graph.parse(plan_bytes), graph.parse(proof_bytes)
    selected = validate_tests(plan)
    seen = set()
    bindings = test_bindings(checkout, record['commit'], plan) if checkout is not None else {}
    for receipt in receipts:
        evidence = receipt.get('verifiedTest')
        if (not isinstance(evidence, dict) or evidence.keys() != {'id', 'plan', 'result'}
                or not isinstance(evidence['id'], str) or evidence['id'] not in selected
                or evidence['id'] in seen or evidence['plan'] != reference or receipt['exitCode'] != 0
                or proof.get('planSha256') != reference['sha256']
                or evidence['id'] not in proof.get('testProofs', {})):
            raise ValueError('Use a passing graph-verified test for each test in this exact plan')
        identifier = evidence['id']
        result = validate_run(selected[identifier], bindings.get(identifier), proof['testProofs'][identifier],
                              record['commit'], evidence['result'])
        if any(receipt[key] != result['original'][key] for key in ('stdoutSha256', 'stderrSha256')):
            raise ValueError('The original test output differs from the graph-verified result')
        seen.add(identifier)
    if seen != selected.keys():
        raise ValueError('Run every graph-declared test and its failing control before finalizing')


def read_record(repo, pid, path):
    journal = project_path(repo, pid)
    directory = journal / CHANGE_DIRECTORY
    if path.parent != directory or path.suffix != '.json' or path.is_symlink() or path.resolve().parent != directory:
        raise ValueError(f'Development records belong in {project_relative(pid)}/{CHANGE_DIRECTORY}')
    _, record = read_json(path)
    fields = {'version', 'id', 'product', 'commit', 'summary', 'features', 'checks', 'graph'}
    versions = {1: fields, 2: fields | {'plan'}, 3: fields | {'plan', 'productAcceptance'},
                4: fields | {'plan', 'productAcceptance', 'agentReview'}}
    if (not isinstance(record, dict) or type(record.get('version')) is not int
            or record.keys() != versions.get(record['version'])
            or record['id'] != path.stem or not ids([record['id']]) or not ids([record['product']])
            or not isinstance(record['commit'], str) or not graph.COMMIT.fullmatch(record['commit'])
            or not nonempty(record['summary']) or not ids(record['features']) or not record['features']
            or not isinstance(record['checks'], list) or not record['checks']):
        raise ValueError(f'{path.name}: invalid change identity, full commit, features or checks')
    if record['version'] == 4:
        plan_files(repo, pid, record)
        review = record['agentReview']
        if (not isinstance(review, dict) or review.keys() != {'path', 'sha256'}
                or not isinstance(review['sha256'], str) or not graph.DIGEST.fullmatch(review['sha256'])):
            raise ValueError('Workflow 4 needs the hashed independent primary-model review receipt')
        evidence_file(journal, review['path'])
    for check in record['checks']:
        fields = {'method', 'outcome', 'evidence'}
        extras = {'adoptionReceipt'}
        if record['version'] >= 2:
            extras.add('evidenceSha256')
        if record['version'] >= 3 and isinstance(check, dict) and check.get('method') == 'test':
            extras.add('execution')
        if (not isinstance(check, dict) or not fields <= check.keys() <= fields | extras
                or not isinstance(check['method'], str) or check['method'] not in graph.METHODS | {'pending'}
                or not nonempty(check['outcome']) or not isinstance(check['evidence'], list)
                or (not check['evidence'] and check['method'] != 'pending')):
            raise ValueError(f'{path.name}: each performed check requires its method, outcome and evidence')
        for name in check['evidence']:
            evidence_file(journal, name)
        if record['version'] >= 2 and check['method'] != 'pending':
            hashes = check.get('evidenceSha256')
            if (not isinstance(hashes, dict) or set(check['evidence']) != hashes.keys()
                    or len(check['evidence']) != len(hashes)):
                raise ValueError('Pin the exact SHA-256 of each performed check input or result')
            for name, expected in hashes.items():
                with evidence_file(journal, name).open('rb') as source:
                    if file_digest(source, 'sha256').hexdigest() != expected:
                        raise ValueError(f'{name}: implementation check evidence SHA-256 differs')
    if record['version'] >= 3:
        import product_acceptance

        product_acceptance.validate(record)
        check_execution_receipts(record, lambda name: evidence_file(journal, name).read_bytes())
        for name, expected in product_acceptance.evidence(record).items():
            with evidence_file(journal, name).open('rb') as source:
                if file_digest(source, 'sha256').hexdigest() != expected:
                    raise ValueError(f'{name}: product acceptance evidence SHA-256 differs')
    edit = record['graph']
    if (not isinstance(edit, dict) or edit.keys() - {'version', 'nodes', 'edges', 'removeEdges'}
            or type(edit.get('version')) is not int or edit['version'] != 1
            or not all(isinstance(edit.get(key, []), list) for key in ('nodes', 'edges', 'removeEdges'))):
        raise ValueError(f'{path.name}: use a version 1 graph edit; only reviewed consumer pins may be replaced')
    return record


def plan_files(repo, pid, record):
    journal = project_path(repo, pid)
    reference = record.get('plan')
    if not isinstance(reference, dict) or reference.keys() != {'path', 'sha256', 'receipt', 'receiptSha256'}:
        raise ValueError('A controlled change needs an exact plan and its formal receipt')
    paths = []
    for path_key, hash_key in (('path', 'sha256'), ('receipt', 'receiptSha256')):
        path = evidence_file(journal, reference[path_key])
        with path.open('rb') as stream:
            if (path.is_symlink() or file_digest(stream, 'sha256').hexdigest() != reference[hash_key]):
                raise ValueError(f'{path.name}: plan or receipt SHA-256 differs')
        paths.append(path)
    return tuple(paths)


def check_policy_for_record(repo, pid, record, *, replay=False):
    from product_controls import enrolled, minimum_record_version, require_plan

    policy = enrolled(repo, pid, record['product'])
    if not replay and policy is not None and record['version'] < minimum_record_version(policy):
        raise ValueError(f'This product requires a version {minimum_record_version(policy)} change '
                         'and a proved pre-implementation plan')
    if record['version'] >= 2:
        plan_path, _ = plan_files(repo, pid, record)
        required = set(policy['requiredChecks'] if policy else ('test',))
        passed = {check['method'] for check in record['checks'] if check['outcome'] == 'passed'}
        if not required <= passed:
            raise ValueError('Required passing implementation checks: ' + ', '.join(sorted(required - passed)))
    if record['version'] >= 3:
        import product_acceptance
        import product_plan

        product_acceptance.validate(record, delivery=True)
        plan = product_plan.read_plan(repo, pid, plan_path)
        if not replay:
            require_plan(policy, plan)
        product_plan.check_record(plan, record)


def record_files(repo, pid, record):
    """Files that must accompany the change in the exact saved Git snapshot."""
    journal = project_path(repo, pid)
    paths = {evidence_file(journal, name) for check in record['checks'] for name in check['evidence']}
    if record['version'] >= 2:
        import product_plan

        plan, receipt = plan_files(repo, pid, record)
        paths.update((plan, receipt))
        paths.update(product_plan.input_files(repo, pid, product_plan.read_receipt(repo, pid, receipt)))
    if record['version'] >= 3:
        from product_acceptance import evidence

        paths.update(evidence_file(journal, name) for name in evidence(record))
    if record['version'] == 4:
        paths.add(evidence_file(journal, record['agentReview']['path']))
    return {path.relative_to(repo).as_posix() for path in paths}


def read_adoption_receipts(repo, pid, record, *, read=None):
    journal = project_path(repo, pid)
    receipts = {}
    for check in record['checks']:
        if 'adoptionReceipt' not in check:
            continue
        reference = check['adoptionReceipt']
        if (not isinstance(reference, dict) or reference.keys() != {'path', 'sha256'}
                or check['method'] not in ADOPTION_METHODS or check['outcome'] != 'passed'):
            raise ValueError('A consumer pin requires a passed test, measurement or review receipt')
        name = reference['path']
        if not isinstance(name, str) or not graph.KNOWLEDGE.fullmatch(name):
            raise ValueError('Use a project-relative evidence path under knowledge/')
        if read is None:
            raw, receipt = read_json(evidence_file(journal, name))
        else:
            raw = read(name)
            if len(raw) > 1024 * 1024:
                raise ValueError(f'{name}: development input exceeds 1 MiB')
            receipt = graph.parse(raw)
        if graph.digest(raw) != reference['sha256']:
            raise ValueError(f'{name}: adoption receipt SHA-256 differs')
        fields = {'version', 'kind', 'outcome', 'feature', 'role', 'previous', 'candidate',
                  'providerCommit', 'consumerCommit', 'evidence'}
        if (not isinstance(receipt, dict) or receipt.keys() != fields or type(receipt['version']) is not int
                or receipt['version'] != 1 or receipt['kind'] != check['method'] or receipt['outcome'] != 'passed'
                or receipt['consumerCommit'] != record['commit']
                or not isinstance(receipt['providerCommit'], str) or not graph.COMMIT.fullmatch(receipt['providerCommit'])
                or not ids([receipt['feature']]) or not ids([receipt['previous'], receipt['candidate']])
                or not isinstance(receipt['role'], str) or receipt['role'] not in USES
                or not isinstance(receipt['evidence'], dict) or not receipt['evidence']
                or reference['path'] in receipt['evidence']
                or set(check['evidence']) != {reference['path'], *receipt['evidence']}):
            raise ValueError(f'{name}: invalid passed adoption receipt or scoped evidence list')
        for name, expected in receipt['evidence'].items():
            if not graph.KNOWLEDGE.fullmatch(name):
                raise ValueError('Use a project-relative evidence path under knowledge/')
            if read is None:
                with evidence_file(journal, name).open('rb') as source:
                    actual = file_digest(source, 'sha256').hexdigest()
            else:
                actual = graph.digest(read(name))
            if actual != expected:
                raise ValueError(f'{name}: scoped adoption evidence SHA-256 differs')
        key = (receipt['role'], receipt['feature'], receipt['previous'], receipt['candidate'])
        if key in receipts:
            raise ValueError('Provide one passed receipt per consumer pin replacement')
        receipts[key] = receipt['providerCommit']
    return receipts


def edit_for(record, adoption_receipts=None):
    record_id = record['id']
    generated = 'change-' + graph.digest(record_id.encode())[:32]
    change = {'id': generated, 'kind': 'change', 'payload': {
        'title': record['summary'], 'commit': record['commit'], 'path': f'{CHANGE_DIRECTORY}/{record_id}.json',
        'record': graph.digest(graph.compact(record).encode('utf-8'))}}
    additions = []
    for node in record['graph'].get('nodes', []):
        graph.node_row(node)
        if node['kind'] in {'change', 'adoption'}:
            raise ValueError('Development change and adoption nodes are generated from their records')
        additions.append(node)
    added = set(map(graph.edge_key, record['graph'].get('edges', [])))
    removed = set(map(graph.edge_key, record['graph'].get('removeEdges', [])))
    verified = [graph.adoption_node(generated, role, feature, previous, candidate)
                for role, feature, previous, candidate in sorted(adoption_receipts or {})
                if (role, feature, previous) in removed and (role, feature, candidate) in added]
    return {'version': 1, 'nodes': [change, *additions, *verified],
            'edges': [edge('belongs-to', generated, record['product']),
                      *(edge('changed', generated, item) for item in record['features']),
                      *(edge('introduces', generated, node['id']) for node in additions if node['kind'] == 'capability'),
                      *record['graph'].get('edges', [])], 'removeEdges': record['graph'].get('removeEdges', [])}


def already_registered(edit, rows):
    expected = edit['nodes'][0]
    for row in rows:
        if row['id'] == expected['id']:
            if row['kind'] != 'change' or graph.parse(row['payload']) != expected['payload']:
                raise ValueError(f'{expected["payload"]["path"]}: this change ID already names a different record')
            return True
    return False


def validate_record_edit(record, edit, before_rows, before_edges, after_rows, after_edges, *, adoption_receipts=None):
    """Check the product scope and pins before the native graph transaction."""
    before = {row['id']: row for row in before_rows}
    after = graph.validate(after_rows, after_edges)
    product = record['product']
    commit = record['commit']
    features = set(record['features'])
    owned = set(graph.links(after_edges, product, 'belongs-to', incoming=True))
    replay = edit['nodes'][0]['id'] in before
    replacements = defaultdict(set)
    for link in edit['edges']:
        relation, source, target = graph.edge_key(link)
        if relation == 'supersedes':
            replacements[source].add(target)
    for node in edit['nodes']:
        identifier, kind = node['id'], node['kind']
        if kind == 'product' and identifier != product:
            raise ValueError(f'{identifier}: a development record may only edit its own product')
        if kind in {'feature', 'interface', 'symbol', 'capability', 'change'} and identifier not in owned:
            raise ValueError(f'{identifier}: a development record may only edit elements of its product')
        if kind == 'compatibility' and not features.intersection(graph.links(after_edges, identifier, 'allows', incoming=True)):
            raise ValueError(f'{identifier}: a version range belongs to a changed consumer feature')
        if kind == 'feature' and identifier not in features:
            raise ValueError(f'{identifier}: list the changed feature in the development record')
        if kind in {'interface', 'symbol', 'capability', 'observation'} and node['payload']['commit'] != commit:
            raise ValueError(f'{identifier}: the graph node must use the exact recorded product commit')
        if kind == 'capability' and not features.intersection(graph.links(after_edges, identifier, 'provides', incoming=True)):
            raise ValueError(f'{identifier}: link the new capability to a changed feature of its product')
        if kind == 'capability' and not replay:
            previous = {item for item in owned - {identifier} if item in before and after[item]['kind'] == 'capability'
                        and after[item]['payload']['key'] == node['payload']['key']}
            if previous and not replacements[identifier].intersection(previous):
                raise ValueError(f'{identifier}: select an explicit supersedes link for this capability key')
        if kind in {'interface', 'symbol', 'observation', 'evidence'} and identifier in before:
            if graph.parse(before[identifier]['payload']) != node['payload']:
                raise ValueError(f'{identifier}: preserve the earlier checked node and assign a new ID')
    added_capabilities = {node['id'] for node in edit['nodes'] if node['kind'] == 'capability'}
    for link in edit['edges']:
        relation, source, target = graph.edge_key(link)
        if relation == 'supersedes' and (source not in added_capabilities or target not in owned):
            raise ValueError('A replacement must name a capability of this record and a previous capability of its product')
        if relation == 'from-provider' and not features.intersection(graph.links(after_edges, source, 'allows', incoming=True)):
            raise ValueError(f'{source}: record the range for a changed consumer feature')
        if relation in USES | {'requires', 'provides', 'allows'} and source not in features:
            raise ValueError(f'{source}: record dependency edits against a changed feature of its own product')
        if relation == 'belongs-to' and target != product:
            raise ValueError(f'{source}: a development record cannot attach elements to another product')
    validate_adoption(edit, features, before_edges, after, after_edges, replay, adoption_receipts or {})
    return after[product]


def validate_adoption(edit, features, before_edges, after, after_edges, replay, receipts):
    if not edit['removeEdges'] and not receipts:
        return
    existing = {graph.edge_key(item) for item in before_edges}
    added = set(map(graph.edge_key, edit['edges']))
    expected = {}
    for relation, feature, previous in map(graph.edge_key, edit['removeEdges']):
        if (relation not in USES or feature not in features
                or (not replay and (relation, feature, previous) not in existing)):
            raise ValueError('Only an existing dependency pin of a changed consumer feature may be replaced')
        candidates = [candidate for candidate in replacement_paths(after_edges, previous)
                      if (relation, feature, candidate) in added]
        if len(candidates) != 1:
            raise ValueError('Replace the old pin with one explicit successor in the same dependency role')
        candidate = candidates[0]
        expected[relation, feature, previous, candidate] = after[candidate]['payload']['commit']
    if expected != receipts:
        raise ValueError('Changing a consumer pin requires a passed receipt for each exact consumer and provider version')


def check_pin_checkpoint(repo, pid, previous, current, paths, *, read=None):
    """Check a staged Dolt pin even if direct SQL skipped the ordinary graph editor."""
    graph.validate_history(*previous, *current)
    old_ids = {row['id'] for row in previous[0]}
    adoptions = {row['id']: row for row in current[0] if row['kind'] == 'adoption' and row['id'] not in old_ids}
    if not adoptions:
        return
    checkpoint = {row['id']: row for row in current[0]}
    prefix = project_relative(pid) + '/'

    def read_input(path):
        return read(prefix + path)

    expected = {}
    for name in paths:
        record = read_record(repo, pid, repo / name)
        if read is not None and graph.parse(read(name)) != record:
            raise ValueError(f'{name}: save the exact dependency adoption record and evidence')
        receipts = read_adoption_receipts(repo, pid, record, read=read_input if read is not None else None)
        edit = edit_for(record, receipts)
        change, *nodes = edit['nodes']
        markers = [node for node in nodes if node['kind'] == 'adoption']
        if markers and checkpoint.get(change['id']) != graph.node_row(change):
            raise ValueError(f'{name}: dependency adoption does not match its recorded consumer change')
        expected.update((node['id'], graph.node_row(node)) for node in markers)
    if adoptions != expected:
        raise ValueError('Save each new dependency adoption with its checked Git development record')


def check_records(repo, pid, rows, edges, paths):
    """Check that each new Git record has its exact corresponding native graph edit."""
    nodes = graph.validate(rows, edges)
    applied = {graph.edge_key(item) for item in edges}
    for name in paths:
        record = read_record(repo, pid, repo / name)
        check_policy_for_record(repo, pid, record)
        receipts = read_adoption_receipts(repo, pid, record)
        edit = edit_for(record, receipts)
        missing = [node['id'] for node in edit['nodes'] if nodes.get(node['id']) != node]
        missing.extend(' / '.join(key) for key in map(graph.edge_key, edit['edges']) if key not in applied)
        missing.extend('remove ' + ' / '.join(key) for key in map(graph.edge_key, edit['removeEdges']) if key in applied)
        if missing:
            raise ValueError(f'{name}: run product-development.py finish first; missing graph data: {", ".join(missing)}')
        validate_record_edit(record, edit, rows, edges, rows, edges, adoption_receipts=receipts)


def product_id(nodes, value):
    if nodes.get(value, {}).get('kind') != 'product':
        raise ValueError(f'Unknown product {value}; use product-development.py list')
    return value


def replacement_paths(edges, previous):
    newer = defaultdict(list)
    for relation, source, target in map(graph.edge_key, edges):
        if relation == 'supersedes':
            newer[target].append(source)
    paths = {previous: [previous]}
    pending = deque([previous])
    while pending:
        current = pending.popleft()
        for candidate in sorted(newer[current]):
            if candidate not in paths:
                paths[candidate] = [*paths[current], candidate]
                pending.append(candidate)
    del paths[previous]
    return paths


def obligations(nodes, edges, feature):
    result = {}
    for requirement in graph.links(edges, feature, 'specifies', incoming=True):
        for contract in graph.links(edges, requirement, 'defines'):
            for obligation in graph.links(edges, contract, 'checked-by'):
                result[(requirement, contract, obligation)] = {
                    'requirement': nodes[requirement], 'contract': nodes[contract], 'obligation': nodes[obligation],
                    'evidence': [nodes[item] for item in graph.links(edges, obligation, 'supports', incoming=True)],
                }
    return list(result.values())


def inspect(nodes, edges, product):
    product_id(nodes, product)
    owned = graph.links(edges, product, 'belongs-to', incoming=True)
    features = {item for item in owned if nodes[item]['kind'] == 'feature'}
    compatibility = graph.compatibility_report(nodes, edges, product)
    ranges = {(item['feature'], item['role'], item['provider'], item['key']): item['range']
              for item in compatibility}
    dependencies = []
    incoming = []
    issues = defaultdict(set)
    feedback_targets = set(owned)
    traces = {}
    replacements = {}
    for relation, source, target in map(graph.edge_key, edges):
        if source not in features or relation not in USES:
            continue
        feedback_targets.add(target)
        provider, = graph.links(edges, target, 'belongs-to')
        dependencies.append({'feature': nodes[source], 'role': relation, 'provider': nodes[provider],
                             'pin': nodes[target], 'meaning': 'reference'})
        if target not in replacements:
            replacements[target] = replacement_paths(edges, target)
        for candidate, lineage in replacements[target].items():
            if source not in traces:
                traces[source] = obligations(nodes, edges, source)
            feedback_targets.add(candidate)
            expression = ranges[source, relation, provider, nodes[target]['payload']['key']]
            match = graph.version_matches(nodes[candidate]['payload']['version'], expression) if expression else None
            incoming.append({'status': 'review-required', 'feature': nodes[source], 'role': relation,
                             'range': expression, 'inRange': match,
                             'provider': nodes[provider], 'previous': nodes[target], 'candidate': nodes[candidate],
                             'lineage': lineage, 'obligations': traces[source],
                             'changes': [nodes[item] for item in graph.links(edges, candidate, 'introduces', incoming=True)]})
    for relation, source, target in map(graph.edge_key, edges):
        if relation == 'affects' and target in feedback_targets:
            issues[source].add(target)
    feedback = [{'issue': nodes[item], 'affects': sorted(targets),
                 'observations': [{**nodes[observation], 'observedOn': graph.links(edges, observation, 'observed-on'),
                                   'observedWith': graph.links(edges, observation, 'observed-with')}
                                  for observation in graph.links(edges, item, 'reports', incoming=True)]}
                for item, targets in sorted(issues.items())]
    changes = [{**nodes[item], 'features': graph.links(edges, item, 'changed'),
                'capabilities': graph.links(edges, item, 'introduces')}
               for item in owned if nodes[item]['kind'] == 'change']
    return {'product': nodes[product], 'features': [nodes[item] for item in sorted(features)],
            'dependencies': dependencies, 'compatibility': compatibility,
            'incomingChanges': incoming, 'changes': changes,
            'openFeedback': [item for item in feedback if item['issue']['payload']['state'] == 'open'],
            'resolvedFeedback': [item for item in feedback if item['issue']['payload']['state'] == 'resolved']}


def impact(nodes, edges, features):
    """Trace changed features through providers, consumers and transitive feature dependencies."""
    routes = defaultdict(list)
    for role, source, target in map(graph.edge_key, edges):
        if role in {'provides', 'supersedes'}:
            routes[source].append((role, target))
        if role in USES | {'requires'}:
            routes[target].append((role, source))
    for _, feature, candidate, _ in graph.range_links(nodes, edges):
        routes[candidate].append(('range-match', feature))
    paths = {identifier: [] for identifier in sorted(features)}
    pending = deque(paths)
    while pending:
        current = pending.popleft()
        for role, affected in sorted(routes[current], key=lambda item: (item[0] == 'range-match', item)):
            if affected not in paths:
                paths[affected] = [*paths[current], {'from': current, 'relation': role, 'to': affected}]
                pending.append(affected)
    return [{'feature': identifier, 'product': graph.links(edges, identifier, 'belongs-to')[0],
             'route': paths[identifier], 'obligations': obligations(nodes, edges, identifier)}
            for identifier in sorted(paths) if nodes.get(identifier, {}).get('kind') == 'feature']


def consumers(edges, edit, nodes=None):
    uses = [(role, feature, pin) for role, feature, pin in map(graph.edge_key, edges) if role in USES]
    lineages = {pin: replacement_paths(edges, pin) for pin in {pin for _, _, pin in uses}}
    affected = set()
    for relation, candidate, previous in map(graph.edge_key, edit['edges']):
        if relation != 'supersedes':
            continue
        for role, feature, pin in uses:
            if pin == previous or previous in lineages[pin]:
                product, = graph.links(edges, feature, 'belongs-to')
                affected.add((product, feature, role, pin, candidate))
    result = [{'product': product, 'feature': feature, 'role': role, 'previous': pin, 'candidate': candidate}
              for product, feature, role, pin, candidate in sorted(affected)]
    if nodes is not None:
        published = {n['id'] for n in edit['nodes'] if n['kind'] == 'capability'}
        scoped = {(item['feature'], item['role'], item['candidate']) for item in result}
        for role, feature, candidate, expression in graph.range_links(nodes, edges):
            if candidate in published and (feature, role, candidate) not in scoped:
                product, = graph.links(edges, feature, 'belongs-to')
                result.append({'product': product, 'feature': feature, 'role': role, 'range': expression,
                               'candidate': candidate})
    return result


def repository_identity(value):
    if re.fullmatch(r'git@[a-zA-Z0-9.-]+:[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', value):
        value = 'https://' + value.removeprefix('git@').replace(':', '/', 1)
    value = value.removesuffix('.git')
    return value.lower() if value.lower().startswith('https://github.com/') else value

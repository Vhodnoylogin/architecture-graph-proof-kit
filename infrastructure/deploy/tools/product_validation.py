"""Check exact product qualification and dependency-review evidence without changing a dependency pin."""
from importlib import import_module

from save_lock import SaveLock

import dependency_graph as graph
from dolt_project import ProjectStore
from layout import project_relative
from product_acceptance import validate_test_receipt
from product_development import USES, replacement_paths


DIRECTORY = 'knowledge/product-checks'
FIELDS = {'version', 'id', 'kind', 'product', 'feature', 'commit', 'scenario',
          'scope', 'environment', 'outcome', 'title', 'evidence'}
DEPENDENCY = {'role', 'previous', 'candidate', 'providerCommit', 'runner'}
OUTCOMES = {'passed', 'failed', 'blocked'}


def record_prefix(pid):
    return f'{project_relative(pid)}/{DIRECTORY}/'


def _match(value, pattern):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def working_reader(repo, name):
    root = repo.resolve()
    path = root / name
    if path.resolve() != path or not path.is_file():
        raise ValueError(f'Missing or non-regular product check input: {name}')
    with path.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError(f'Product check input exceeds 1 MiB: {name}')
    return raw


def read_record(read, pid, name):
    prefix = record_prefix(pid)
    if not name.startswith(prefix) or not name.endswith('.json') or not graph.ID.fullmatch(name[len(prefix):-5]):
        raise ValueError('A product check must be knowledge/product-checks/<id>.json')
    raw = read(name)
    record = graph.parse(raw)
    if not isinstance(record, dict):
        raise ValueError('Expected a product check object')
    kind = record.get('kind')
    if kind not in ('qualification', 'dependency-review'):
        raise ValueError('Expected a qualification or dependency-review receipt')
    fields = FIELDS | ({'dependency'} if kind == 'dependency-review' else set())
    if (record.keys() != fields or type(record['version']) is not int or record['version'] != 1
            or not all(_match(record[k], graph.ID)
                       for k in ('id', 'product', 'feature', 'scenario', 'environment'))
            or name != f"{record_prefix(pid)}{record['id']}.json"
            or not _match(record['commit'], graph.COMMIT)
            or not isinstance(record['title'], str) or not record['title'].strip()
            or record['scope'] not in ('offline', 'live') or not isinstance(record['outcome'], str)
            or record['outcome'] not in OUTCOMES):
        raise ValueError('Invalid product check fields or file name')
    evidence = record['evidence']
    if (not isinstance(evidence, dict) or not evidence or any(
            not _match(path, graph.KNOWLEDGE) or path.startswith(DIRECTORY + '/')
            or not _match(digest, graph.DIGEST) for path, digest in evidence.items())):
        raise ValueError('Product checks need separate hashed knowledge evidence')
    prefix = project_relative(pid)
    for path, digest in evidence.items():
        if graph.digest(read(f'{prefix}/{path}')) != digest:
            raise ValueError(f'Product check evidence changed: {path}')
    if kind == 'dependency-review':
        dep = record['dependency']
        if (not isinstance(dep, dict) or dep.keys() != DEPENDENCY
                or not isinstance(dep['role'], str) or dep['role'] not in USES
                or not all(_match(dep[k], graph.ID) for k in ('previous', 'candidate'))
                or not _match(dep['providerCommit'], graph.COMMIT)
                or not isinstance(dep['runner'], str) or dep['runner'] not in evidence):
            raise ValueError('Dependency review needs both provider pins and consumer runner evidence')
        runner = graph.parse(read(f"{prefix}/{dep['runner']}"))
        if not isinstance(runner, dict) or not {'command', 'exitCode'} <= runner.keys():
            raise ValueError('Expected an exact consumer test runner receipt')
        command = runner['command']
        if not isinstance(command, list) or not command or any(not isinstance(arg, str) for arg in command):
            raise ValueError('Expected consumer test command arguments')
        validate_test_receipt({'execution': {'commit': record['commit'], 'command': command,
                                             'exitCode': runner['exitCode']}}, runner)
        if record['outcome'] == 'passed' and runner['exitCode'] != 0:
            raise ValueError('A successful dependency review needs a successful consumer test')
    return record, graph.digest(raw)


def _edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


def edit_for(record, digest):
    identifier = record['id']
    payload = {'title': record['title'], 'artifact': digest, 'commit': record['commit'],
               'locator': f'{DIRECTORY}/{identifier}.json'}
    edges = [_edge('observed-on', identifier, record['feature'])]
    if record['kind'] == 'dependency-review':
        edges.append(_edge('observed-with', identifier, record['dependency']['candidate']))
    return {'version': 1, 'nodes': [{'id': identifier, 'kind': 'observation', 'payload': payload}],
            'edges': edges}


def check_scope(record, nodes, edges, *, require_current_pin):
    feature = record['feature']
    if graph.links(edges, feature, 'belongs-to') != [record['product']] or nodes[feature]['kind'] != 'feature':
        raise ValueError('The check feature must belong to the selected consumer product')
    if record['kind'] == 'qualification':
        return None
    dep = record['dependency']
    previous, candidate = dep['previous'], dep['candidate']
    if candidate not in replacement_paths(edges, previous):
        raise ValueError('The proposed provider must supersede the reviewed dependency pin')
    provider, = graph.links(edges, candidate, 'belongs-to')
    if provider == record['product'] or nodes[candidate]['payload']['commit'] != dep['providerCommit']:
        raise ValueError('The provider identity or exact commit differs from the review')
    if require_current_pin and previous not in graph.links(edges, feature, dep['role']):
        raise ValueError('The consumer dependency pin moved before the review was recorded')
    return nodes[provider]


def _check_registered(record, digest, nodes, edges, *, require_current_pin):
    check_scope(record, nodes, edges, require_current_pin=require_current_pin)
    edit = edit_for(record, digest)
    expected, = edit['nodes']
    observation = record['id']
    expected_edges = set(map(graph.edge_key, edit['edges']))
    actual_edges = {graph.edge_key(edge) for edge in edges
                    if edge['source_id'] == observation and edge['relation'] in graph.PROVENANCE['observation']}
    if nodes.get(observation) != expected or actual_edges != expected_edges:
        raise ValueError(f'{observation}: record the exact product check in the Dolt graph before saving')


def check_records(repo, pid, rows, edges, paths, *, read=None):
    """Validate staged receipts before a scoped or ordinary save."""
    nodes = graph.validate(rows, edges)
    read = read or (lambda name: working_reader(repo, name))
    for name in paths:
        record, digest = read_record(read, pid, name)
        _check_registered(record, digest, nodes, edges, require_current_pin=True)


def summaries(read, pid, nodes, edges, product, commit, *, at_registration=None):
    """Read only typed observation entries from the selected graph and evidence snapshot."""
    features = set(graph.links(edges, product, 'belongs-to', incoming=True))
    observation_ids = {edge['source_id'] for edge in edges
                       if edge['relation'] == 'observed-on' and edge['target_id'] in features}
    result = []
    for observation in sorted(observation_ids):
        node = nodes[observation]
        locator = node['payload']['locator']
        if not locator.startswith(DIRECTORY + '/') or node['payload']['commit'] != commit:
            continue
        name = f'{project_relative(pid)}/{locator}'
        reader = read if at_registration is None else at_registration(name)
        record, digest = read_record(reader, pid, name)
        _check_registered(record, digest, nodes, edges, require_current_pin=False)
        item = {key: value for key, value in record.items() if key not in ('version', 'evidence')}
        result.append({**item, 'receipt': locator, 'sha256': digest})
    return result


def saved_checks(repo, pid, store, journal_commit, product, commit):
    cli = import_module('dependency-graph')

    def at_registration(name):
        registration = cli.git(repo, 'log', '-1', '--full-history', '--no-renames', '--diff-filter=A',
                               '--format=%H', revision, '--', name).stdout.decode('ascii').strip()
        if not graph.COMMIT.fullmatch(registration):
            raise ValueError(f'Product check not registered in journal Git: {name}')
        if cli.blob(repo, revision, name) != cli.blob(repo, registration, name):
            raise ValueError(f'Saved product check receipt changed: {name}')
        return lambda path: cli.blob(repo, registration, path)

    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        revision = cli.commit_sha(repo, journal_commit)
        pin = cli.git_pin(repo, pid, revision)
        rows, edges = store.native.graph_snapshot(pin)
        checks = summaries(None, pid, graph.validate(rows, edges), edges, product, commit,
                           at_registration=at_registration)
    return {'journal': revision, 'dolt': pin, 'product': product, 'source': commit, 'checks': checks}


def annotate_start(repo, pid, result, nodes, edges, commit):
    """Expose exact prior reviews while keeping the current dependency version visible."""
    product = result['product']['id']
    if not any(node['kind'] == 'observation' and node['payload']['commit'] == commit
               and node['payload']['locator'].startswith(DIRECTORY + '/') for node in nodes.values()):
        result['productChecks'] = []
        return
    saved = saved_checks(repo, pid, ProjectStore(repo, pid), 'HEAD', product, commit)
    checks = [{**item, 'persistence': 'saved'} for item in saved['checks']]
    known = {item['receipt']: item for item in checks}

    def reader(name):
        locator = name.removeprefix(f'{project_relative(pid)}/')
        if locator in known:
            raise ValueError(f'Product check already saved: {locator}')
        return working_reader(repo, name)

    # Read only new observations from the working graph. Saved evidence stays tied to original Git.
    fresh_nodes = {key: value for key, value in nodes.items()
                   if value['kind'] != 'observation' or value['payload']['locator'] not in known}
    fresh_edges = [edge for edge in edges if edge['source_id'] in fresh_nodes]
    checks += [{**item, 'persistence': 'working'} for item in
               summaries(reader, pid, fresh_nodes, fresh_edges, product, commit)]
    result['productChecks'] = checks
    for incoming in result['incomingChanges']:
        reviews = [item for item in checks if item['kind'] == 'dependency-review'
                   and item['feature'] == incoming['feature']['id']
                   and item['dependency']['role'] == incoming['role']
                   and item['dependency']['previous'] == incoming['previous']['id']
                   and item['dependency']['candidate'] == incoming['candidate']['id']]
        if reviews:
            incoming['reviews'] = reviews
            outcomes = {item['outcome'] for item in reviews if item['persistence'] == 'saved'}
            if outcomes:
                incoming['status'] = 'review-recorded' if outcomes == {'passed'} else 'review-open'
            else:
                incoming['status'] = 'review-pending-save'


def qualification_status(checks, feature, scenario, scope, environments):
    """Compute readiness only for the explicitly required scope and environments."""
    if not environments or not all(_match(item, graph.ID) for item in (feature, scenario, *environments)):
        raise ValueError('Select the exact feature, scenario and at least one qualification environment')
    result = {}
    for environment in environments:
        outcomes = {item['outcome'] for item in checks if item['kind'] == 'qualification'
                    and (item['feature'], item['scenario'], item['scope'], item['environment'])
                    == (feature, scenario, scope, environment)}
        result[environment] = next(iter(outcomes)) if len(outcomes) == 1 else 'mixed' if outcomes else 'pending'
    return {'feature': feature, 'scenario': scenario, 'scope': scope, 'environments': result,
            'ready': all(value == 'passed' for value in result.values())}

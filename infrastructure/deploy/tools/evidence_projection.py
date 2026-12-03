"""Project one Git/Dolt snapshot into a read-only evidence-scope comparison.

Version 2 matrices select graph obligations and Git receipts. Expected contract
and consumer pins come from the graph and its contract file. Observed pins and
outcomes come from a separate structured receipt. A route's approval describes
the review input to the comparison. Proof checking and evidence acceptance
remain the responsibility of their existing verifiers and review workflows.
"""

import dependency_graph as graph
import metta_evidence as evaluator


MAX_GIT_FILES = 128
MAX_GIT_BYTES = 4 * 1024 * 1024
MATRIX_FIELDS = {'version', 'previous', 'candidate', 'cases'}
CASE_FIELDS = {'id', 'feature', 'obligation', 'target', 'kind', 'coverage', 'routes'}
ROUTE_FIELDS = {'id', 'approved', 'providerRelevance', 'expected', 'evidenceNode', 'receipt'}
RECEIPT_FIELDS = {'version', 'obligation', 'kind', 'outcome', 'observedCapability', 'observed'}
METHOD_KIND = {'test': 'test', 'formal-proof': 'proof', 'model-check': 'proof',
               'observation': 'observation', 'measurement': 'observation', 'review': 'observation'}
DERIVED_SCOPES = evaluator.CORE_SCOPES | {'provider'}


def _node(nodes, identifier, kind):
    node = nodes.get(identifier) if isinstance(identifier, str) else None
    if not node or node['kind'] != kind:
        raise ValueError(f'Select a graph {kind} ID')
    return node


def _single(items, description):
    if len(items) != 1:
        raise ValueError(f'Expected exactly one {description}')
    return items[0]


def _parse(raw):
    try:
        return graph.parse(raw)
    except RecursionError as error:
        raise ValueError('Evidence input JSON is too deeply nested') from error


def _capability(nodes, edges, identifier):
    capability = _node(nodes, identifier, 'capability')['payload']
    if 'export' in capability:
        product = _single(graph.links(edges, identifier, 'belongs-to'), 'owning product for imported capability')
        repository = nodes[product]['payload']['repository']
        payload = {key: value for key, value in capability.items() if key != 'export'}
    else:
        value = graph.exported(nodes, edges, identifier)
        repository, payload = value['repository'], value['capability']
    key = graph.capability_key(repository, payload)
    return key, graph.digest(graph.compact(key).encode('utf-8'))


def _contract(nodes, edges, feature, obligation, read):
    obligation_node = _node(nodes, obligation, 'obligation')
    contract = _single(graph.links(edges, obligation, 'checked-by', incoming=True), 'contract for the obligation')
    requirement = _single(graph.links(edges, contract, 'defines', incoming=True), 'requirement for the contract')
    if feature not in graph.links(edges, requirement, 'specifies'):
        raise ValueError('The exact obligation must trace to the selected feature')
    path = nodes[contract]['payload']['path']
    raw = read(path)
    document = _parse(raw)
    if (not isinstance(document, dict) or document.get('requirement') != nodes[requirement]['payload']['entry']
            or document.get('obligation') != obligation_node['payload']['entry']):
        raise ValueError('The Git contract must name the exact requirement and obligation entries')
    product = _single(graph.links(edges, feature, 'belongs-to'), 'owning product for the feature')
    interfaces = graph.links(edges, contract, 'exercised-via')
    revisions = {nodes[interface]['payload']['commit'] for interface in interfaces
                 if graph.links(edges, interface, 'belongs-to') == [product]}
    commit = _single(sorted(revisions), 'Git revision for the contract on the consumer product')
    return {'node': contract, 'path': path, 'sha256': graph.digest(raw), 'consumer': commit}


def _receipt(nodes, edges, route, kind, obligation, read, data):
    evidence, path = route['evidenceNode'], route['receipt']
    if evidence is None and path is None:
        return None, None
    entry = _node(nodes, evidence, 'evidence')['payload']
    if (path != entry['path'] or path == data['path']
            or obligation not in graph.links(edges, evidence, 'supports')):
        raise ValueError('Evidence must bind its Git receipt to the exact obligation')
    if METHOD_KIND[entry['method']] != kind:
        raise ValueError('The graph evidence method must match the declared case kind')
    raw = read(path)
    receipt = _parse(raw)
    if (not isinstance(receipt, dict) or receipt.keys() != RECEIPT_FIELDS
            or type(receipt['version']) is not int or receipt['version'] != 1
            or receipt['obligation'] != obligation or receipt['kind'] != kind
            or not isinstance(receipt['observed'], dict)
            or not isinstance(receipt['outcome'], str) or receipt['outcome'] not in evaluator.OUTCOMES[kind]):
        raise ValueError('Expected a version 1 Git receipt for the exact obligation and evidence kind')
    for key, pattern in (('consumerIdentity', graph.COMMIT), ('contractDigest', graph.DIGEST)):
        value = receipt['observed'].get(key)
        if value is not None and (not isinstance(value, str) or not pattern.fullmatch(value)):
            raise ValueError(f'The Git receipt has an invalid {key} pin')
    return receipt, {'evidence': evidence, 'path': path, 'sha256': graph.digest(raw)}


def _project_route(nodes, edges, route, case, contract, selected, pins, uses, read):
    if not isinstance(route, dict) or route.keys() != ROUTE_FIELDS:
        raise ValueError('Expected a version 2 declared evidence route')
    scope = route['expected']
    if not isinstance(scope, dict) or DERIVED_SCOPES.intersection(scope):
        raise ValueError('Contract, consumer and provider pins are derived from Git and Dolt')
    expected = {**scope, 'contractDigest': contract['sha256'], 'consumerIdentity': contract['consumer']}
    kind, relevance = case['kind'], route['providerRelevance']
    receipt, source = _receipt(nodes, edges, route, kind, case['obligation'], read, contract)
    observed = receipt['observed'] if receipt else {}
    observed_capability = receipt['observedCapability'] if receipt else None
    if observed.keys() - expected.keys():
        raise ValueError('Declare all receipt scope fields in the comparison')
    observed = {key: observed.get(key) for key in expected}
    if relevance == 'required':
        if not uses:
            raise ValueError('A provider-bound route requires an explicit feature use edge')
        if observed_capability is not None and (not isinstance(observed_capability, str)
                                               or observed_capability not in pins):
            raise ValueError('The observed provider must be one of the two pinned capabilities')
        expected['provider'] = pins[selected]
        observed['provider'] = pins.get(observed_capability)
    elif observed_capability is not None:
        raise ValueError('A receipt bound to a provider requires a provider-bound route')
    return {'id': route['id'], 'kind': kind, 'approved': route['approved'], 'providerRelevance': relevance,
            'outcome': receipt['outcome'] if receipt else 'unknown', 'expected': expected,
            'observed': observed}, source


def project(nodes, edges, matrix_raw, read_blob):
    """Read through the caller's bounded Git blob reader, then return packet and provenance."""
    if len(matrix_raw) > evaluator.MAX_BYTES:
        raise ValueError('Evidence matrix exceeds the byte limit')
    matrix = _parse(matrix_raw)
    if (not isinstance(matrix, dict) or matrix.keys() != MATRIX_FIELDS
            or type(matrix['version']) is not int or matrix['version'] != 2
            or not isinstance(matrix['cases'], list) or len(matrix['cases']) > evaluator.MAX_CASES):
        raise ValueError('Expected a bounded version 2 upgrade matrix')
    previous, candidate = matrix['previous'], matrix['candidate']
    old_key, old_hash = _capability(nodes, edges, previous)
    new_key, new_hash = _capability(nodes, edges, candidate)
    if old_key[:2] != new_key[:2] or old_key == new_key:
        raise ValueError('An upgrade needs distinct versions of one provider capability')
    pins = {previous: old_hash, candidate: new_hash}
    blobs = {}
    bytes_read = 0

    def read(path):
        nonlocal bytes_read
        if path not in blobs:
            if len(blobs) >= MAX_GIT_FILES:
                raise ValueError('Evidence projection reached the Git file budget')
            raw = read_blob(path)
            bytes_read += len(raw)
            if bytes_read > MAX_GIT_BYTES:
                raise ValueError('Evidence projection exceeded the Git byte budget')
            blobs[path] = raw
        return blobs[path]

    facts, declarations = [], []
    route_count = 0
    for case in matrix['cases']:
        if (not isinstance(case, dict) or case.keys() != CASE_FIELDS
                or case['target'] not in ('previous', 'candidate') or not isinstance(case['routes'], list)
                or not isinstance(case['kind'], str) or case['kind'] not in evaluator.OUTCOMES):
            raise ValueError('Expected a scoped upgrade case with a selected target and evidence kind')
        feature, obligation = case['feature'], case['obligation']
        _node(nodes, feature, 'feature')
        route_count += len(case['routes'])
        if route_count > evaluator.MAX_ROUTES:
            raise ValueError('Evidence matrix exceeds the route limit')
        contract = _contract(nodes, edges, feature, obligation, read)
        selected = previous if case['target'] == 'previous' else candidate
        uses = sorted((edge for edge in edges if edge['source_id'] == feature
                       and edge['relation'].startswith('uses-') and edge['target_id'] in pins), key=graph.edge_key)
        scope_routes, sources = [], []
        for route in case['routes']:
            row, source = _project_route(nodes, edges, route, case, contract, selected, pins, uses, read)
            scope_routes.append(row)
            if source is not None:
                sources.append({'route': row['id'], **source})
        facts.append({'id': case['id'], 'coverage': case['coverage'], 'routes': scope_routes})
        declarations.append({'id': case['id'], 'feature': feature, 'obligation': obligation, 'target': selected,
                             'kind': case['kind'], 'contract': contract, 'declaredUses': uses, 'receipts': sources})
    metadata = {'scope': 'evidence-applicability', 'approvalSource': 'declared-route',
                'matrixSha256': graph.digest(matrix_raw), 'previous': previous, 'candidate': candidate,
                'rulesSha256': evaluator.RULES_SHA256, 'capabilityPins': pins, 'declarations': declarations}
    return {'version': 1, 'cases': facts}, metadata

"""Typed project graph and structural invariants shared by Dolt and the CLI."""
from collections import defaultdict, deque
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import re
from urllib.parse import urlsplit

import product_identity


ID = re.compile(r'[a-z0-9][a-z0-9-]{0,95}')
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
DIGEST = re.compile(r'[0-9a-f]{64}')
KNOWLEDGE = re.compile(r'knowledge/(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9_.-]*')
METHODS = {'formal-proof', 'model-check', 'test', 'review', 'measurement', 'observation'}
USES = {'uses-test', 'uses-runtime', 'uses-build', 'uses-operations'}
PROVENANCE = {'observation': {'observed-on', 'observed-with', 'reports'}, 'evidence': {'supports'}}
HISTORICAL = {**PROVENANCE, 'change': {'belongs-to', 'changed', 'introduces'}, 'adoption': set()}
FIELDS = {
    'product': 'title repository',
    'feature': 'title state',
    'change': 'title commit path record',
    'adoption': 'change role feature previous candidate',
    'requirement': 'entry',
    'contract': 'title path',
    'interface': 'title commit locator',
    'symbol': 'title commit locator',
    'obligation': 'entry',
    'evidence': 'title method path',
    'capability': 'title key version commit contract',
    'compatibility': 'role key range',
    'observation': 'title artifact locator commit',
    'issue': 'title state',
}
RELATIONS = {
    'belongs-to': ('feature change interface symbol capability', 'product'),
    'changed': ('change', 'feature'),
    'introduces': ('change', 'capability'),
    'specifies': ('requirement', 'feature'),
    'defines': ('requirement', 'contract'),
    'checked-by': ('contract', 'obligation'),
    'exercised-via': ('contract', 'interface'),
    'delegates-to': ('interface', 'symbol'),
    'calls': ('symbol', 'symbol'),
    'motivates': ('feature', 'feature'),
    'requires': ('feature', 'feature'),
    'provides': ('feature', 'capability'),
    'allows': ('feature', 'compatibility'),
    'from-provider': ('compatibility', 'product'),
    'supersedes': ('capability', 'capability'),
    'uses-test': ('feature', 'capability'),
    'uses-runtime': ('feature', 'capability'),
    'uses-build': ('feature', 'capability'),
    'uses-operations': ('feature', 'capability'),
    'supports': ('evidence', 'obligation'),
    'observed-on': ('observation', 'feature'),
    'observed-with': ('observation', 'capability'),
    'reports': ('observation', 'issue'),
    'affects': ('issue', 'feature capability'),
}


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f'Duplicate graph field: {key}')
        fields[key] = value
    return fields


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique_fields)


def compact(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _repository(value):
    if product_identity.is_local(value):
        return True
    url = urlsplit(value)
    return (url.scheme == 'https' and re.fullmatch(r'[a-z0-9.-]+', url.netloc)
            and re.fullmatch(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', url.path)
            and set(url.path.split('/')).isdisjoint({'.', '..'})
            and not url.query and not url.fragment and value == url.geturl())


def _node(node):
    if not isinstance(node, dict) or node.keys() != {'id', 'kind', 'payload'}:
        raise ValueError('Each graph node needs id, kind and payload')
    identifier, kind, payload = node['id'], node['kind'], node['payload']
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        raise ValueError('Invalid graph node ID')
    if not isinstance(kind, str) or kind not in FIELDS or not isinstance(payload, dict):
        raise ValueError(f'{identifier}: unknown graph kind or invalid payload')
    allowed = set(FIELDS[kind].split())
    extra = {'capability': {'export'}, 'obligation': {'candidate'}}.get(kind, set())
    if not allowed <= payload.keys() <= allowed | extra:
        raise ValueError(f'{identifier}: unexpected fields for {kind}')
    for field, value in payload.items():
        if (not isinstance(value, str) or not value.strip() or len(value.encode('utf-8')) > 1000
                or any(ord(char) < 32 for char in value)):
            raise ValueError(f'{identifier}: {field} must be one line of text')
        if field == 'repository' and not _repository(value):
            raise ValueError(f'{identifier}: expected a credential-free HTTPS repository or portable local product ID')
        pattern = {'entry': ID, 'key': ID, 'commit': COMMIT, 'contract': DIGEST, 'artifact': DIGEST, 'record': DIGEST,
                   'export': DIGEST, 'path': KNOWLEDGE, 'candidate': KNOWLEDGE}.get(field)
        if kind == 'adoption':
            pattern = None if field == 'role' else ID
        if field == 'role' and value not in USES:
            raise ValueError(f'{identifier}: invalid dependency role')
        if field == 'range':
            _interval(value)
        if pattern and not pattern.fullmatch(value):
            raise ValueError(f'{identifier}: invalid {field}')
        if field == 'path' and kind == 'contract' and not value.endswith('.json'):
            raise ValueError(f'{identifier}: observable contract must be JSON')
        if field == 'method' and value not in METHODS:
            raise ValueError(f'{identifier}: invalid evidence method')
        if field == 'state' and value not in ({'open', 'resolved'} if kind == 'issue' else
                                              {'idea', 'planned', 'declared', 'implemented', 'retired'}):
            raise ValueError(f'{identifier}: invalid {kind} state')
    return node


def node_row(node):
    node = _node(node)
    return {**node, 'payload': compact(node['payload'])}


def edge_key(edge):
    if not isinstance(edge, dict) or edge.keys() != {'relation', 'source_id', 'target_id'}:
        raise ValueError('Each graph edge needs relation, source_id and target_id')
    if not all(isinstance(value, str) for value in edge.values()):
        raise ValueError('Graph edge fields must be strings')
    return edge['relation'], edge['source_id'], edge['target_id']


def adoption_node(change, role, feature, previous, candidate):
    payload = dict(change=change, role=role, feature=feature, previous=previous, candidate=candidate)
    return {'id': 'adoption-' + digest(compact(payload).encode('utf-8'))[:32],
            'kind': 'adoption', 'payload': payload}


def _reachable(start, successors):
    visited = set()
    pending = deque(successors[start])
    while pending:
        current = pending.popleft()
        if current not in visited:
            visited.add(current)
            pending.extend(successors[current])
    return visited


def validate(nodes, edges):
    """Validate a working or merged Dolt graph and return decoded nodes by ID."""
    by_id = {}
    for row in nodes:
        if not isinstance(row, dict) or not isinstance(row.get('payload'), str):
            raise ValueError('Invalid graph node row')
        node = _node({**row, 'payload': parse(row['payload'])})
        if node['id'] in by_id:
            raise ValueError(f'Duplicate graph node: {node["id"]}')
        by_id[node['id']] = node
    owners = defaultdict(list)
    changes = defaultdict(set)
    seen = set()
    for edge in edges:
        relation, source, target = key = edge_key(edge)
        if key in seen:
            raise ValueError(f'Duplicate graph edge: {key}')
        seen.add(key)
        if relation not in RELATIONS or source not in by_id or target not in by_id:
            raise ValueError(f'Unknown relation or endpoint: {key}')
        source_kinds, target_kinds = RELATIONS[relation]
        if (by_id[source]['kind'] not in source_kinds.split()
                or by_id[target]['kind'] not in target_kinds.split()):
            raise ValueError(f'Invalid graph endpoint type: {key}')
        if relation == 'belongs-to':
            owners[source].append(target)
        if relation == 'changed':
            changes[source].add(target)
    for node in by_id.values():
        if node['kind'] in RELATIONS['belongs-to'][0].split() and len(owners[node['id']]) != 1:
            raise ValueError(f'{node["id"]}: expected exactly one owning product')
        if node['kind'] == 'change' and not changes[node['id']]:
            raise ValueError(f'{node["id"]}: record at least one changed feature')
    for relation, source, target in seen:
        if relation == 'provides' and (owners[source] != owners[target] or 'export' in by_id[target]['payload']):
            raise ValueError(f'{target}: only its owning product may provide a local capability')
        if relation == 'changed' and owners[source] != owners[target]:
            raise ValueError(f'{source}: record changes only to features owned by its product')
        if relation == 'introduces' and (
                owners[source] != owners[target] or by_id[source]['payload']['commit'] != by_id[target]['payload']['commit']):
            raise ValueError(f'{source}: introduced capability must use the recorded product and commit')
        if relation in {'delegates-to', 'calls'} and (
                owners[source] != owners[target] or by_id[source]['payload']['commit'] != by_id[target]['payload']['commit']):
            raise ValueError(f'{source}: code links must use one product revision')
    superseded = validate_dependencies(by_id, seen)
    for node in by_id.values():
        if node['kind'] != 'adoption':
            continue
        item = node['payload']
        change, feature, previous, candidate = (item[field] for field in ('change', 'feature', 'previous', 'candidate'))
        if (node != adoption_node(**item) or feature not in changes.get(change, ())
                or candidate not in by_id or previous not in _reachable(candidate, superseded)):
            raise ValueError(f'{node["id"]}: an adoption must reference its consumer change and capability lineage')
    return by_id


def _unique_owners(edges):
    owners = {}
    for relation, source, target in edges:
        if relation == 'belongs-to' and owners.setdefault(source, target) != target:
            raise ValueError(f'{source}: expected exactly one owning product')
    return owners


_RELEASE = re.compile(r'v?(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){0,2}')


def _release(label):
    """Compare stable numeric components only. Opaque build names have no implicit order."""
    if not isinstance(label, str) or len(label) > 1000 or not _RELEASE.fullmatch(label):
        return None
    parts = tuple(map(int, label.removeprefix('v').split('.')))
    return parts + (0,) * (3 - len(parts))


def _interval(expression):
    """Return a half-open interval in the discrete space of stable numeric triples."""
    if not isinstance(expression, str) or len(expression) > 1000:
        raise ValueError('Invalid version range')
    lower, upper = (0, 0, 0), None
    for clause in expression.split(','):
        term = clause.strip()
        if term.endswith('+'):
            op, value = '>=', _release(term[:-1])
        else:
            operator = re.match(r'>=|<=|>|<|=', term)
            op = operator[0] if operator else '='
            value = _release(term[operator.end():].strip() if operator else term)
        if value is None:
            raise ValueError('Expected a numeric release, minimum such as 2.3.7+, or numeric comparison')
        following = (*value[:2], value[2] + 1)
        if op in {'>=', '>', '='}:
            lower = max(lower, following if op == '>' else value)
        if op in {'<=', '<', '='}:
            end = value if op == '<' else following
            upper = end if upper is None else min(upper, end)
    if upper is not None and lower >= upper:
        raise ValueError('Empty version range')
    return lower, upper


def version_matches(version, expression):
    """Return numeric eligibility, or None if a version label cannot be ordered."""
    lower, upper = _interval(expression)
    version = _release(version)
    if version is None:
        return None
    return lower <= version and (upper is None or version < upper)


def _declarations(nodes, edges, owners, planned=None):
    consumers, providers = defaultdict(set), defaultdict(set)
    for relation, source, target in edges:
        if relation == 'allows':
            consumers[target].add(source)
        if relation == 'from-provider':
            providers[source].add(target)
    declarations = {}
    rules = {identifier for identifier, node in nodes.items() if node['kind'] == 'compatibility'}
    if planned:
        rules.update(identifier for identifier, kind in planned.items() if kind == 'compatibility')
    for identifier in sorted(rules):
        if len(consumers[identifier]) != 1 or len(providers[identifier]) != 1:
            raise ValueError(f'{identifier}: a compatibility range needs one consumer feature and one provider')
        feature, = consumers[identifier]
        provider, = providers[identifier]
        if feature not in owners:
            raise ValueError(f'{feature}: a compatibility range needs an owned feature')
        if identifier not in nodes:
            continue  # Plan topology precedes the materialized version expression.
        data = nodes[identifier]['payload']
        slot = data['role'], feature, owners[feature], provider, data['key']
        if slot in declarations:
            raise ValueError(f'{feature}: multiple compatibility declarations for {provider}/{data["key"]}')
        declarations[slot] = data['range']
    return declarations


def compatibility_report(nodes, edges, product):
    """Compare declarations and referenced releases without selecting an installation or awarding evidence."""
    if nodes.get(product, {}).get('kind') != 'product':
        raise ValueError('Select a registered consumer product')
    relations = set(map(edge_key, edges))
    owners = _unique_owners(relations)
    declarations = _declarations(nodes, relations, owners)
    keys = {key: n['payload']['key'] for key, n in nodes.items() if n['kind'] == 'capability'}
    slots = _dependency_slots(keys, relations)
    versions = defaultdict(list)
    for identifier in sorted(keys):
        versions[owners[identifier], keys[identifier]].append((identifier, nodes[identifier]['payload']['version']))
    result = []
    for slot in sorted(slots.keys() | declarations.keys()):
        role, feature, consumer, provider, key = slot
        if consumer != product:
            continue
        expression = declarations.get(slot)
        candidates = [{'id': identifier, 'version': version,
                       'inRange': version_matches(version, expression) if expression else None}
                      for identifier, version in versions[provider, key]]
        result.append({'role': role, 'feature': feature, 'provider': provider, 'key': key,
                       'range': expression, 'references': sorted(slots[slot]), 'candidates': candidates})
    return result


def _dependency_slots(keys, edges):
    owners = _unique_owners(edges)
    slots = defaultdict(set)
    for role, feature, capability in edges:
        if role in USES and capability in keys:
            if feature not in owners or capability not in owners:
                raise ValueError(f'{feature}: a dependency pin needs owned endpoints')
            slots[role, feature, owners[feature], owners[capability], keys[capability]].add(capability)
    return slots


def validate_dependencies(nodes, edges, *, planned=None):
    """Check typed edge keys after removals. New plan nodes have no payload until materialized."""
    owners = _unique_owners(edges)
    prerequisites = defaultdict(set)
    superseded = defaultdict(set)
    for relation, source, target in edges:
        if relation == 'requires':
            prerequisites[source].add(target)
        if relation == 'supersedes':
            superseded[source].add(target)
            if source not in owners or target not in owners or owners[source] != owners[target]:
                raise ValueError(f'{source}: a replacement must share the previous product and capability key')
            if source in nodes and target in nodes:
                newer, older = nodes[source]['payload'], nodes[target]['payload']
                if newer['key'] != older['key']:
                    raise ValueError(f'{source}: a replacement must share the previous product and capability key')
                if all(newer[field] == older[field] for field in ('version', 'commit', 'contract')):
                    raise ValueError(f'{source}: a replacement needs a distinct pin')
    try:
        TopologicalSorter(prerequisites).prepare()
    except CycleError as error:
        raise ValueError('Required feature cycle: ' + ' -> '.join(error.args[1])) from error
    try:
        TopologicalSorter(superseded).prepare()
    except CycleError as error:
        raise ValueError('Capability replacement cycle: ' + ' -> '.join(error.args[1])) from error
    keys = {key: node['payload']['key'] for key, node in nodes.items() if node['kind'] == 'capability'}
    # Several archived uses can coexist. None asserts exclusive runtime selection.
    _dependency_slots(keys, edges)
    _declarations(nodes, edges, owners, planned)
    return superseded


def _validate_pin_history(before_nodes, before_edges, after_nodes, after_edges):
    def keys(rows):
        return {row['id']: parse(row['payload'])['key'] for row in rows if row['kind'] == 'capability'}

    before = _dependency_slots(keys(before_nodes), before_edges)
    after = _dependency_slots(keys(after_nodes), after_edges)
    old_ids = {row['id'] for row in before_nodes}
    transitions = defaultdict(lambda: defaultdict(set))
    for row in after_nodes:
        if row['kind'] == 'adoption' and row['id'] not in old_ids:
            adoption = parse(row['payload'])
            transitions[adoption['role'], adoption['feature']][adoption['previous']].add(adoption['candidate'])
    for slot in before.keys() | after.keys():
        old, new = before.get(slot, set()), after.get(slot, set())
        if old <= new:
            continue
        removed = old - new
        reachable = [_reachable(previous, transitions[slot[:2]]) & new for previous in removed]
        if any(not options for options in reachable):
            raise ValueError(f'{slot[1]}: changing a dependency pin requires a passed receipt from '
                             'product-development.py finish. A current pin cannot be removed without review')

def _validate_node_identity(previous, current):
    identifier, kind = previous['id'], previous['kind']
    if kind != current['kind']:
        raise ValueError(f'{identifier}: assign a new ID when the graph node kind changes')
    if kind == 'capability':
        old, new = parse(previous['payload']), parse(current['payload'])
        if any(old.get(field) != new.get(field) for field in ('key', 'version', 'commit', 'contract', 'export')):
            raise ValueError(f'{identifier}: assign a new capability ID for this release')
    if kind == 'product' and parse(previous['payload'])['repository'] != parse(current['payload'])['repository']:
        raise ValueError(f'{identifier}: assign a new product ID for a different repository')


def validate_history(before_nodes, before_edges, after_nodes, after_edges):
    """Preserve immutable evidence, development records, and their original graph attribution."""
    before = {node['id']: node for node in before_nodes}
    after = {node['id']: node for node in after_nodes}
    prior = {identifier: node for identifier, node in before.items() if node['kind'] in HISTORICAL}
    if prior.keys() - after.keys():
        raise ValueError('Historical evidence, observations, development changes and adoptions are append-only')
    for identifier, old in prior.items():
        new = after[identifier]
        if new['kind'] != old['kind'] or parse(new['payload']) != parse(old['payload']):
            raise ValueError(f'{identifier}: preserve the historical record and assign a new node ID')
    for identifier in before.keys() & after.keys():
        _validate_node_identity(before[identifier], after[identifier])
    old_links = set(map(edge_key, before_edges))
    new_links = set(map(edge_key, after_edges))
    if any(relation == 'supersedes' for relation, _, _ in old_links - new_links):
        raise ValueError('Capability replacements are append-only')
    for relation, source, _ in old_links ^ new_links:
        if relation in HISTORICAL.get(prior.get(source, {}).get('kind'), ()):
            raise ValueError(f'{source}: preserve historical provenance; its links are append-only')
    validate(after_nodes, after_edges)
    _validate_pin_history(before_nodes, old_links, after_nodes, new_links)


def patch(nodes, edges, edit):
    fields = {'nodes', 'edges', 'removeNodes', 'removeEdges'}
    if (not isinstance(edit, dict) or type(edit.get('version')) is not int or edit['version'] != 1
            or edit.keys() - fields - {'version'} or
            any(not isinstance(edit.get(field, []), list) for field in fields)):
        raise ValueError('Expected a version 1 dependency graph edit')
    before = {row['id']: row for row in nodes}
    relations = {edge_key(edge): edge for edge in edges}
    additions = [node_row(node) for node in edit.get('nodes', [])]
    new_edges = {edge_key(edge): edge for edge in edit.get('edges', [])}
    removals = edit.get('removeNodes', [])
    removed_edges = {edge_key(edge) for edge in edit.get('removeEdges', [])}
    ids = {row['id'] for row in additions}
    if (any(not isinstance(identifier, str) or not ID.fullmatch(identifier) for identifier in removals)
            or len(ids) != len(additions) or len(new_edges) != len(edit.get('edges', []))
            or len(set(removals)) != len(removals) or len(removed_edges) != len(edit.get('removeEdges', []))
            or ids.intersection(removals) or new_edges.keys() & removed_edges):
        raise ValueError('Duplicate or contradictory graph edits')
    for identifier in removals:
        before.pop(identifier, None)
    for key in removed_edges:
        relations.pop(key, None)
    before.update((row['id'], row) for row in additions)
    relations.update(new_edges)
    after_nodes, after_edges = list(before.values()), list(relations.values())
    validate_history(nodes, edges, after_nodes, after_edges)
    return sorted(after_nodes, key=lambda row: row['id']), sorted(after_edges, key=edge_key)


def links(edges, identifier, relation, *, incoming=False):
    origin, other = ('target_id', 'source_id') if incoming else ('source_id', 'target_id')
    return sorted(edge[other] for edge in edges if edge[origin] == identifier and edge['relation'] == relation)


def range_links(nodes, edges):
    """Derive candidate routes at read time. A derived match never enters persisted uses."""
    relations = set(map(edge_key, edges))
    owners = _unique_owners(relations)
    limits = _declarations(nodes, relations, owners)
    if not limits:
        return
    by_key = defaultdict(list)
    for slot, expression in limits.items():
        role, feature, _, provider, key = slot
        by_key[provider, key].append((role, feature, expression))
    for identifier, node in sorted(nodes.items()):
        if node['kind'] == 'capability':
            payload = node['payload']
            for role, feature, expression in by_key[owners[identifier], payload['key']]:
                if version_matches(payload['version'], expression):
                    yield role, feature, identifier, expression


def impact(nodes, edges, identifier):
    if identifier not in nodes:
        raise ValueError(f'Unknown graph node: {identifier}')
    adjacent = defaultdict(list)
    for edge in edges:
        relation, source, target = edge_key(edge)
        if relation in {'specifies', 'defines', 'checked-by', 'exercised-via', 'delegates-to', 'provides'}:
            adjacent[source].append((target, edge))
        if relation in {'belongs-to', 'defines', 'exercised-via', 'delegates-to', 'calls',
                        'requires', 'uses-test', 'uses-runtime', 'uses-build', 'uses-operations'}:
            adjacent[target].append((source, edge))
        if relation == 'supports':
            adjacent[target].append((source, edge))
    for role, feature, candidate, expression in range_links(nodes, edges):
        adjacent[candidate].append((feature, {'relation': 'range-match', 'source_id': feature,
                                              'target_id': candidate, 'role': role, 'range': expression}))

    def priority(pair):
        target, link = pair
        return target, link['relation'] == 'range-match', link['relation'], link.get('role', '')

    parents = {identifier: None}
    pending = deque([identifier])
    while pending:
        source = pending.popleft()
        for target, edge in sorted(adjacent[source], key=priority):
            if target not in parents:
                parents[target] = {'via': source, 'edge': edge}
                pending.append(target)
    return [{'id': target, **parent} for target, parent in parents.items() if parent is not None]


def exported(nodes, edges, identifier):
    cap = nodes.get(identifier)
    if (not cap or cap['kind'] != 'capability' or 'export' in cap['payload']
            or not links(edges, identifier, 'provides', incoming=True)):
        raise ValueError('Export requires a capability provided by a feature of the owning product')
    product, = links(edges, identifier, 'belongs-to')
    return {'version': 1, 'repository': nodes[product]['payload']['repository'], 'capability': cap['payload']}


def imported(data, expected, product, capability):
    actual = digest(data)
    if actual != expected:
        raise ValueError('Capability export digest differs from the chosen release packet')
    packet = parse(data)
    if (not isinstance(packet, dict) or packet.keys() != {'version', 'repository', 'capability'}
            or type(packet['version']) is not int or packet['version'] != 1
            or not isinstance(packet['capability'], dict) or 'export' in packet['capability']):
        raise ValueError('Expected a version 1 capability export')
    return {
        'version': 1,
        'nodes': [
            {'id': product, 'kind': 'product',
             'payload': {'title': product, 'repository': packet['repository']}},
            {'id': capability, 'kind': 'capability', 'payload': {**packet['capability'], 'export': actual}},
        ],
        'edges': [{'relation': 'belongs-to', 'source_id': capability, 'target_id': product}],
    }


def export_uses(nodes, edges, feature):
    node = nodes.get(feature)
    if not node or node['kind'] != 'feature':
        raise ValueError('Select one feature to export its capability uses')
    product, = links(edges, feature, 'belongs-to')
    uses = []
    for edge in edges:
        role, source, target = edge_key(edge)
        if source == feature and role.startswith('uses-'):
            provider, = links(edges, target, 'belongs-to')
            pin = {key: value for key, value in nodes[target]['payload'].items() if key != 'export'}
            uses.append({'role': role, 'provider': nodes[provider]['payload']['repository'], 'capability': pin})
    packet = {'version': 1, 'consumer': nodes[product]['payload']['repository'],
              'feature': {'id': node['id'], **node['payload']}, 'uses': sorted(uses, key=compact)}
    ranges = [{'provider': nodes[item['provider']]['payload']['repository'], 'key': item['key'],
               'role': item['role'], 'range': item['range']}
              for item in compatibility_report(nodes, edges, product)
              if item['feature'] == feature and item['range'] is not None]
    if ranges:
        slots = {(r['provider'].removesuffix('.git'), r['key'], r['role']) for r in ranges}
        if len(slots) != len(ranges):
            raise ValueError('Ambiguous export. Provider IDs resolve to the same repository, key and role')
        packet.update(version=2, ranges=sorted(ranges, key=compact))
    return packet


def capability_key(repository, payload):
    node_row({'id': 'capability', 'kind': 'capability', 'payload': payload})
    if not isinstance(repository, str) or not _repository(repository) or 'export' in payload:
        raise ValueError('Invalid capability packet repository or release')
    return (repository.removesuffix('.git'), *(payload[key] for key in ('key', 'version', 'commit', 'contract')))


def portfolio_impact(provider, packets):
    capability = parse(provider)
    if (not isinstance(capability, dict) or capability.keys() != {'version', 'repository', 'capability'}
            or type(capability['version']) is not int or capability['version'] != 1):
        raise ValueError('Expected a version 1 capability export')
    selected = capability_key(capability['repository'], capability['capability'])
    matches, comparisons = [], []
    examined = set()
    for raw in packets:
        fingerprint = digest(raw)
        if fingerprint in examined:
            continue
        examined.add(fingerprint)
        packet = parse(raw)
        fields = {'version', 'consumer', 'feature', 'uses'}
        if isinstance(packet, dict) and packet.get('version') == 2:
            fields.add('ranges')
        if (not isinstance(packet, dict) or packet.keys() != fields
                or type(packet['version']) is not int or packet['version'] not in (1, 2)
                or not isinstance(packet.get('ranges', []), list)
                or not isinstance(packet['consumer'], str) or not _repository(packet['consumer'])
                or not isinstance(packet['feature'], dict) or not isinstance(packet['uses'], list)):
            raise ValueError('Expected a version 1 or 2 capability use export')
        feature = packet['feature']
        node_row({'id': feature.get('id'), 'kind': 'feature',
                  'payload': {key: value for key, value in feature.items() if key != 'id'}})
        seen = set()
        for item in packet.get('ranges', []):
            if (not isinstance(item, dict) or item.keys() != {'provider', 'role', 'key', 'range'}
                    or not isinstance(item['provider'], str) or not _repository(item['provider'])):
                raise ValueError('Invalid provider range declaration')
            data = {key: item[key] for key in ('role', 'key', 'range')}
            node_row({'id': 'range', 'kind': 'compatibility', 'payload': data})
            slot = item['provider'].removesuffix('.git'), data['key'], data['role']
            if slot in seen:
                raise ValueError('Duplicate provider range')
            seen.add(slot)
            if selected[:2] == slot[:2]:
                comparisons.append({'consumer': packet['consumer'], 'feature': feature, **data,
                                    'packetSha256': fingerprint, 'inRange': version_matches(selected[2], data['range'])})
        for use in packet['uses']:
            if (not isinstance(use, dict) or use.keys() != {'role', 'provider', 'capability'}
                    or use['role'] not in ('uses-test', 'uses-runtime', 'uses-build', 'uses-operations')):
                raise ValueError('Invalid capability use')
            if capability_key(use['provider'], use['capability']) == selected:
                matches.append({'consumer': packet['consumer'], 'feature': feature, 'role': use['role'],
                                'packetSha256': fingerprint})
    return {'capability': capability, 'capabilityPacketSha256': digest(provider),
            'consumerPackets': len(examined), 'matches': sorted(matches, key=compact),
            'comparisons': sorted(comparisons, key=compact)}

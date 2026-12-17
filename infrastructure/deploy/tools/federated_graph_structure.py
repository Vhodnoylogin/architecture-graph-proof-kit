"""Version 1 of the navigation graph derived from a pinned generation's physical sources."""
from collections import defaultdict, deque

import dependency_graph as graph
import federated_journal
from graph_layout import SNAPSHOT, OLD_SNAPSHOT


def _source_id(kind, owner):
    return '@source/' + kind + '/' + owner


def _native_id(name):
    if not isinstance(name, str) or not graph.ID.fullmatch(name):
        raise ValueError('Expected a native graph identifier')
    return name


def structure(federation):
    """Connect every original node to each pinned source that actually records it."""
    sources = federation['sources']
    journal = sources['journal']
    project = _native_id(journal['project'])
    root = '@project/' + project
    journal_id = _source_id('journal', project)
    pins = {row['id']: row for row in sources['products']}
    if len(pins) != len(sources['products']):
        raise ValueError('Duplicate product source in graph generation')
    vertices = {root: {'id': root, 'kind': 'project-root', 'project': project},
                journal_id: {'id': journal_id, 'kind': 'journal-source', **journal}}
    for owner, pin in pins.items():
        name = _source_id('product', _native_id(owner))
        vertices[name] = {'id': name, 'kind': 'product-source', 'product': owner,
                          'mode': pin['mode'], 'commit': pin['commit'], 'tree': pin['tree']}

    edges = [{'relation': 'source-of', 'source_id': name, 'target_id': root}
             for name in vertices if name != root]
    facts = {row['id']: row['kind'] for row in federation['nodes']}
    origins = federation['origins']['nodes']
    if len(facts) != len(federation['nodes']) or facts.keys() != origins.keys():
        raise ValueError('Every original graph node needs a distinct identity and recorded provenance')
    if any(facts.get(owner) != 'product' for owner in pins):
        raise ValueError('A pinned source needs its registered product node')

    # A historical fragment may also describe retired or unresolved nodes. Only
    # statements corroborating an original node appear in today's membership.
    fragments = {}
    for item in federation['origins']['fragments']:
        key = (item['owner'], item['revision'], item['path'], item['blob'])
        if key in fragments:
            raise ValueError('Duplicate physical fragment in graph generation')
        fragments[key] = {(claim['id'], claim['kind']) for claim in item['document']['graph']['nodes']}

    for name, kind in facts.items():
        _native_id(name)
        vertices[name] = {'id': name, 'kind': kind}
        by_source = defaultdict(list)
        for origin in origins[name]:
            owner, revision = origin['owner'], origin['revision']
            if origin['kind'] == 'journal':
                if owner != 'journal:' + project or revision != journal['doltRevision']:
                    raise ValueError('Unpinned journal origin for ' + name)
                source = journal_id
            else:
                pin = pins.get(owner)
                if pin is None or revision != pin['commit']:
                    raise ValueError('Unpinned product origin for ' + name)
                if origin['kind'] == 'snapshot':
                    if (pin['mode'] != 'snapshot' or origin.get('path') not in (SNAPSHOT, OLD_SNAPSHOT)
                            or not pin.get('snapshotBlob') or origin.get('blob') != pin['snapshotBlob']):
                        raise ValueError('Origin differs from the pinned snapshot for ' + name)
                elif origin['kind'] == 'fragment':
                    key = (owner, revision, origin.get('path'), origin.get('blob'))
                    if (name, kind) not in fragments.get(key, ()):
                        raise ValueError('Fragment does not record this node at the given pin: ' + name)
                else:
                    raise ValueError('Unknown physical node origin for ' + name)
                source = _source_id('product', owner)
            by_source[source].append(origin)
        if not by_source:
            raise ValueError('Missing physical origin for ' + name)
        for source, evidence in by_source.items():
            edges.append({'relation': 'recorded-in', 'source_id': name, 'target_id': source,
                          'origins': sorted(evidence, key=graph.compact)})

    counts = {}
    if 'journalGraph' in federation:
        index = federation['journalGraph']
        provenance = federated_journal.origin(federation)
        members = set()
        for row in index['nodes']:
            key = row['id']
            if (not isinstance(key, str) or not key.startswith(federated_journal.PREFIX)
                    or not graph.ID.fullmatch(key.removeprefix(federated_journal.PREFIX)) or key in vertices):
                raise ValueError('Duplicate or invalid journal graph identifier')
            members.add(key)
            vertices[key] = row
            edges.append(dict(relation='recorded-in', source_id=key, target_id=journal_id, origins=[provenance]))
        for link in index['edges']:
            relation, src, dst = graph.edge_key(link)
            if (src not in members or (dst not in members and dst not in facts)
                    or relation in ('source-of', 'recorded-in')):
                raise ValueError('Unresolved or reserved journal graph link')
            edges.append(dict(link, origins=[provenance]))
        counts = dict(journalNodeCount=len(members), journalEdgeCount=len(index['edges']),
                      journalIssueCount=len(index['issues']))

    return {'version': 1, 'root': root, 'nativeNodeCount': len(facts), 'sourceCount': len(pins) + 1, **counts,
            'structuralEdgeCount': len(edges), 'nodes': [vertices[name] for name in sorted(vertices)],
            'edges': sorted(edges, key=lambda edge: (edge['relation'], edge['source_id'], edge['target_id']))}


def _walk(edges, source, target):
    adjacent = defaultdict(list)
    for edge in edges:
        left, right = edge['source_id'], edge['target_id']
        adjacent[left].append((right, edge, 'forward'))
        adjacent[right].append((left, edge, 'reverse'))
    previous = {source: None}
    queue = deque([source])
    while queue and target not in previous:
        here = queue.popleft()
        for there, edge, direction in adjacent[here]:
            if there not in previous:
                previous[there] = here, edge, direction
                queue.append(there)
    return previous


def structure_path(topology, source, target):
    """Prefer a journal witness for journal endpoints, then shortest physical navigation."""
    nodes = {row['id']: row for row in topology['nodes']}
    if source not in nodes or target not in nodes:
        raise ValueError('A structural path requires two identifiers in this generation')
    # A shared physical source is a poor substitute for a concrete path from a
    # chat to a finding and its referenced product. Preserve legacy native paths.
    previous = {}
    if source.startswith(federated_journal.PREFIX) or target.startswith(federated_journal.PREFIX):
        links = (edge for edge in topology['edges'] if edge['relation'] not in ('recorded-in', 'source-of'))
        previous = _walk(links, source, target)
    if target not in previous:
        physical = (edge for edge in topology['edges'] if edge['relation'] in ('recorded-in', 'source-of'))
        previous = _walk(physical, source, target)
    if target not in previous:
        raise ValueError('The source membership graph is disconnected')
    route, steps = [target], []
    while route[-1] != source:
        parent, edge, direction = previous[route[-1]]
        steps.append(dict(edge, direction=direction))
        route.append(parent)
    return {'version': topology['version'], 'root': topology['root'], 'source': source, 'target': target,
            'reachable': True, 'nodes': [nodes[name] for name in reversed(route)], 'edges': list(reversed(steps))}

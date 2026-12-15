"""Index the project journal alongside native facts, using only pinned Git blobs.

Names from the journal have a separate namespace. Its links support navigation
and retain the recorded direction. They carry no product dependency authority.
"""
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from pathlib import PureWindowsPath
import re

import dependency_graph as graph
from federated_graph_sources import _match, _path, _shape
from layout import project_relative


INDEX = 'index/journal-graph.json'
PREFIX = '@journal/'
REFERENCE = '@graph/'


def _report(tree, prefix, path, intervals):
    # Never open paths on the workstation, including symlinks or other journals.
    parts = _path(path).split('/')
    if any(part.endswith((' ', '.')) or re.search(r'[<>:"|?*\x7f]', part)
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise ValueError('Invalid portable journal source path')
    try:
        raw = tree.blob(prefix + path, optional=True)
    except ValueError:
        # Non-regular, ambiguous or oversized sources cannot be corroborated.
        return None, None, 'unavailable'
    if raw is None:
        return None, None, 'missing'
    if path.startswith('knowledge/assignments/') and path.endswith('.json'):
        try:
            plan = graph.parse(raw)
            root = plan['id']
            if path=='knowledge/assignments/'+root+'.json' and 'interval' in plan:
                from test_interval import validate
                validate(plan['interval'])
                intervals[root] = plan['interval'].get('previous')
        except (KeyError,TypeError,ValueError,RecursionError):
            # Unrelated historical formats must not prevent loading a journal.
            pass
    return tree.entry(prefix + path)[2], graph.digest(raw), 'verified'


def load(tree, project, native_ids):
    """Build an optional projection for the selected journal and product generation."""
    prefix = project_relative(project) + '/'
    path = prefix + INDEX
    raw = tree.blob(path, optional=True)
    if raw is None:
        return None
    doc = graph.parse(raw)
    _shape(doc, ('version', 'project', 'nodes', 'edges'))
    if (type(doc['version']) is not int or doc['version'] != 1 or doc['project'] != project
            or not isinstance(doc['nodes'], list) or not isinstance(doc['edges'], list)):
        raise ValueError('Wrong journal graph project, schema or version')

    nodes, reports, issues = {}, {}, []
    intervals = {}
    for node in doc['nodes']:
        _shape(node, ('id', 'kind', 'title', 'source'))
        key = _match(node['id'], graph.ID, 'journal node ID')
        _match(node['kind'], graph.ID, 'journal kind')
        if (key in nodes or not isinstance(node['title'], str) or not node['title'].strip()):
            raise ValueError('Duplicate journal node or empty title: ' + key)
        ref = node['source']
        _shape(ref, ('path', 'sha256'))
        name = _path(ref['path'])
        sha = _match(ref['sha256'], re.compile('[0-9a-fA-F]{64}'), 'journal SHA-256')
        if name not in reports:
            reports[name] = _report(tree, prefix, name, intervals)
        blob, observed, status = reports[name]
        if observed is not None and observed != sha.lower():
            status = 'stale'
        if status != 'verified':
            issues.append(dict(code='journal-source-' + status, node=PREFIX + key,
                               path=name, expected=sha, actual=observed))
        nodes[key] = dict(node, id=PREFIX + key, sourceBlob=blob, sourceStatus=status)
    if project not in nodes:
        raise ValueError('Missing journal project root')

    adjacent, dependencies = defaultdict(set), TopologicalSorter()
    seen, edges = set(), []
    for row in doc['edges']:
        _shape(row, ('source', 'relation', 'target'))
        src = _match(row['source'], graph.ID, 'journal source ID')
        rel = _match(row['relation'], graph.ID, 'journal relation')
        dst = row['target']
        if (src not in nodes or rel in ('recorded-in', 'source-of')
                or not isinstance(dst, str) or (src, rel, dst) in seen):
            raise ValueError('Invalid or duplicate journal edge')
        seen.add((src, rel, dst))
        external = dst.startswith(REFERENCE)
        target = _match(dst.removeprefix(REFERENCE), graph.ID, 'journal target ID')
        if target not in (native_ids if external else nodes):
            issues.append(dict(code='journal-target-missing', source=PREFIX + src, relation=rel, target=dst))
            continue
        if not external:
            adjacent[src].add(target)
            adjacent[target].add(src)
            if rel == 'requires':
                dependencies.add(src, target)
        edges.append(dict(source_id=PREFIX + src, relation=rel,
                          target_id=target if external else PREFIX + target))
    for root,ref in intervals.items():
        if not ref:
            continue
        prior = ref['id']
        if ((root,'revises-interval',prior) not in seen or
                nodes.get(prior,{}).get('source',{}).get('sha256')!=ref['sha256']):
            for subject in (root,prior):
                issues.append(dict(code='interval-revision-mismatch',source=PREFIX+subject,
                                   previous=PREFIX+prior,replacement=PREFIX+root))
    try:
        dependencies.prepare()
    except CycleError as error:
        raise ValueError('Cyclic journal requirements: ' + repr(error.args[1])) from error
    reached, pending = {project}, [project]
    while pending:
        unseen = adjacent[pending.pop()] - reached
        reached.update(unseen)
        pending.extend(unseen)
    if reached != nodes.keys():
        raise ValueError('Disconnected journal nodes: ' + repr(sorted(nodes.keys() - reached)))
    return dict(version=1, project=project, path=path, blob=tree.entry(path)[2],
                nodes=[nodes[k] for k in sorted(nodes)], edges=sorted(edges, key=graph.edge_key),
                issues=sorted(issues, key=graph.compact))


def origin(federation):
    """Bind the optional journal index to the same checkpoint as the source roster."""
    index, journal = federation['journalGraph'], federation['sources']['journal']
    project = journal['project']
    if (index['project'] != project or index['version'] != 1
            or index['path'] != project_relative(project) + '/' + INDEX):
        raise ValueError('Journal graph belongs to a different project or version')
    return dict(kind='journal-index', owner='journal:' + project,
                revision=_match(journal['commit'], graph.COMMIT, 'journal commit'),
                path=index['path'], blob=_match(index['blob'], graph.COMMIT, 'journal index blob'))

"""Lossless display groups and original-edge paths at one federated graph snapshot."""
from collections import defaultdict, deque
from hashlib import sha256

import dependency_graph as graph
import product_acceptance
import product_development


def digest(value):
    return sha256(graph.compact(value).encode('utf8')).hexdigest()


def eligible_nodes(nodes, edges, completed=None, keep=()):
    completed = completed or {}
    accepted = {member for members in completed.values() for member in members}
    eligible = {key for key, node in nodes.items()
                if (node['kind'], node['payload'].get('state')) in {('feature','retired'),('issue','resolved')}}
    eligible.update(key for key in accepted if nodes[key]['kind'] == 'feature'
                    and nodes[key]['payload']['state'] == 'implemented')
    pinned = {edge['target_id'] for edge in edges if edge['relation'] in graph.USES}
    for _, feature, candidate, _ in graph.range_links(nodes, edges):
        pinned.add(candidate)
        eligible.discard(feature)
    prerequisites = defaultdict(list)
    needed = set(keep)
    for node in nodes.values():
        if node['kind'] == 'capability' and 'export' in node['payload']:
            pinned.add(node['id'])
        if node['kind'] == 'adoption':
            eligible.difference_update(node['payload'][field] for field in ('change','feature','previous','candidate'))
    for edge in edges:
        relation, source, target = graph.edge_key(edge)
        if relation in graph.USES | {'allows'} or relation in graph.HISTORICAL.get(nodes[source]['kind'], set()):
            if relation != 'changed' or target not in completed.get(source, ()):
                eligible.difference_update((source, target))
        if relation == 'provides' and target in pinned:
            eligible.discard(source)
        if relation == 'affects' and nodes[source]['payload']['state'] == 'open':
            needed.add(target)
        if relation == 'requires':
            prerequisites[source].append(target)
    # Protected active consumers also retain their transitive prerequisites.
    needed.update(key for key, node in nodes.items() if node['kind'] == 'feature' and key not in eligible)
    pending = list(needed)
    while pending:
        source = pending.pop()
        for target in prerequisites[source]:
            if target not in needed:
                needed.add(target)
                pending.append(target)
    return eligible - needed


def indexed_groups(review, snapshot, nodes, eligible):
    if (not isinstance(review, dict) or set(review) != {'version','snapshot','keepVisible','groups'}
            or type(review['version']) is not int or review['version'] != 1 or review['snapshot'] != snapshot):
        raise ValueError('Use a reviewed list for this exact project and Git/Dolt graph snapshot')
    keep = review['keepVisible']
    if (not isinstance(keep, list) or not all(isinstance(key,str) and key in nodes for key in keep)
            or len(set(keep)) != len(keep) or not isinstance(review['groups'], list)):
        raise ValueError('Invalid protected node list or review groups')
    available = eligible - set(keep)
    groups = {}
    placement = {}
    for entry in review['groups']:
        if not isinstance(entry, dict) or set(entry) != {'id','title','members'}:
            raise ValueError('Each reviewed group needs its ID, title and member IDs')
        key, title, members = entry['id'], entry['title'], entry['members']
        if not isinstance(key,str) or not graph.ID.fullmatch(key) or key in groups:
            raise ValueError('Use unique stable group IDs')
        if not isinstance(title,str) or not title.strip() or len(title) > 160 or not title.isprintable():
            raise ValueError('Use a bounded single-line group title')
        if (not isinstance(members,list) or len(members) < 2
                or not all(isinstance(member,str) and member in available for member in members)
                or len(set(members)) != len(members) or set(members) & placement.keys()):
            raise ValueError('Only distinct reviewed, eligible, unprotected nodes may belong to one group')
        groups[key] = {'id':'view:'+key, 'title':title, 'memberCount':len(members),
                       'memberSha256':digest(sorted(members))}
        placement.update({member:'view:'+key for member in members})
    return groups, placement



def collect_completions(federation, read_journal_blob):
    """Check recorded acceptance against blobs read exclusively from the pinned journal tree.

    Host logs and product execution are not replayed here. Only the accepted journal's
    saved records can corroborate a change. Partial or obsolete evidence keeps it visible.
    """
    journal = federation['sources']['journal']
    # load_sources verifies ancestry and compares implementation trees before retaining an implementation pin.
    pins = {row['id']: row.get('implementationCommit', row['commit'])
            for row in federation['sources']['products']}

    def journal_origin(origins):
        return any(o['kind'] == 'journal' and o['revision'] == journal['doltRevision']
                   and o['owner'] == 'journal:' + journal['project'] for o in origins)

    edge_origins = {(e['relation'], e['source_id'], e['target_id'])
                    for e in federation['origins']['edges'] if journal_origin(e['origins'])}
    completions = []
    for change in sorted(federation['nodes'], key=lambda n: n['id']):
        if change['kind'] != 'change' or not journal_origin(federation['origins']['nodes'][change['id']]):
            continue
        try:
            item = _completed_change(change, pins, edge_origins, journal, read_journal_blob)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            continue
        if item is not None:
            completions.append(item)
    return completions


def _completed_change(change, pins, edges, journal, read):
    import product_plan

    hashes = {}

    def blob(name, expected=None):
        if not isinstance(name, str) or not graph.KNOWLEDGE.fullmatch(name):
            raise ValueError('Invalid journal evidence path')
        raw = read(name)
        if not isinstance(raw, bytes) or len(raw) > 1024 * 1024:
            raise ValueError('Missing or unbounded journal evidence')
        actual = graph.digest(raw)
        if expected is not None and actual != expected:
            raise ValueError('Recorded evidence hash changed')
        hashes[name] = actual
        return raw

    record = graph.parse(blob(change['payload']['path']))
    if (record.get('version') not in (3, 4) or type(record['version']) is not int
            or record['productAcceptance']['status'] != 'passed'
            or not record['productAcceptance'].get('executionReceipt')
            or record['product'] not in pins or pins[record['product']] != record['commit']
            or not product_development.ids(record['features']) or not record['features']
            or not all(c['outcome'] == 'passed' and c['method'] in graph.METHODS for c in record['checks'])):
        return None
    expected = product_development.edit_for(record)['nodes'][0]
    changed = {t for r, s, t in edges if r == 'changed' and s == change['id']}
    if (expected != change or ('belongs-to', change['id'], record['product']) not in edges
            or changed != set(record['features'])):
        return None
    reference = record['plan']
    plan = graph.parse(blob(reference['path'], reference['sha256']))
    proof = graph.parse(blob(reference['receipt'], reference['receiptSha256']))
    product_plan.validate_plan(plan, record['id'])
    if (reference['path'] != 'knowledge/product-plans/' + record['id'] + '.json'
            or reference['receipt'] != reference['path'][:-5] + '.receipt.json'
            or not isinstance(reference['receiptSha256'], str) or not graph.DIGEST.fullmatch(reference['receiptSha256'])
            or plan['id'] != record['id'] or proof['id'] != plan['id']
            or proof['product'] != record['product'] or proof['planSha256'] != reference['sha256']
            or type(proof['version']) is not int or proof['version'] != 1
            or not graph.COMMIT.fullmatch(proof['productCommit']) or not graph.COMMIT.fullmatch(proof['journalCommit'])
            or not product_plan.HASH.fullmatch(proof['doltRevision']) or not graph.DIGEST.fullmatch(proof['impactSha256'])
            or not isinstance(proof['inputs'], dict) or 'experimentalSplit' in proof['inputs']
            or not proof['checks'] or [c['obligation'] for c in proof['checks']] !=
               [model['obligation'] for model in plan['models']]
            or any(c['candidate']['status'] != 'covers' or c['negative']['status'] != 'weaker'
                   for c in proof['checks'])):
        return None
    if 'primaryModel' in proof['inputs']:
        _check_primary_completion(proof, plan, record, journal['project'])
    product_plan.check_record(plan, record)
    product_acceptance.validate(record, delivery=True)
    for check in record['checks']:
        if set(check['evidenceSha256']) != set(check['evidence']):
            return None
        for name, checksum in check['evidenceSha256'].items():
            if not isinstance(checksum, str) or not graph.DIGEST.fullmatch(checksum):
                return None
            blob(name, checksum)
        if check['method'] == 'test':
            test = graph.parse(blob(check['execution']['receipt']))
            if test['version'] not in (2, 3) or test['project'] != journal['project']:
                return None
    for name, checksum in record['productAcceptance']['evidence'].items():
        blob(name, checksum)
    acceptance = graph.parse(blob(record['productAcceptance']['executionReceipt']))
    if acceptance['project'] != journal['project']:
        return None
    product_development.check_execution_receipts(record, blob, project=journal['project'])
    return {'change': change['id'], 'product': record['product'], 'commit': record['commit'],
            'features': sorted(changed), 'record': change['payload']['record'],
            'journalCommit': journal['commit'], 'doltRevision': journal['doltRevision'],
            'blobSha256': hashes}


def _check_primary_completion(proof, plan, record, project):
    """Validate immutable W4 bindings for the view without replaying host authority."""
    from primary_model_plan import receipt_session_hash

    receipt_session_hash(proof)
    primary = proof['inputs']['primaryModel']
    task = primary['task']
    consumer = task['binding']['consumer']
    approval = primary['authorityEvidence']['binding']['consumer']
    subject = {'project': project, 'product': record['product'], 'productCommit': proof['productCommit'],
               'session': consumer['session'], 'checkout': consumer['checkout']}
    if (plan['version'] != 4 or record['version'] != 4 or primary['technicalCommit'] != proof['journalCommit']
            or task['decisionId'] not in plan['decisions']
            or any(consumer[key] != value or approval[key] != value for key, value in subject.items())
            or approval['planSha256'] != proof['planSha256']):
        raise ValueError('The saved primary W4 provenance does not match this completed change')


def _unresolved_endpoints(federation, effective_edges):
    """A fragment-only relationship may name a dependency absent from current coverage."""
    blocked = set()
    for fragment in federation['origins']['fragments']:
        edit = fragment['document']['graph']
        for edge in edit.get('edges', []):
            key = graph.edge_key(edge)
            if key not in effective_edges:
                blocked.update(key[1:])
    # A capability provider is the public boundary of an implemented stage
    # even when no consuming product has been registered in this portfolio.
    blocked.update(source for relation, source, _ in effective_edges if relation == 'provides')
    # A direct journal reference is a public boundary of a proposed fold.
    blocked.update(e['target_id'] for e in federation.get('journalGraph', {}).get('edges', []))
    return blocked


def _indexed(federation):
    nodes = {n['id']: n for n in federation['nodes']}
    edges = sorted(federation['edges'], key=graph.edge_key)
    if (len(nodes) != len(federation['nodes']) or len({graph.edge_key(e) for e in edges}) != len(edges)
            or any(k not in nodes for e in edges for k in (e['source_id'],e['target_id']))):
        raise ValueError('The merged graph must contain distinct, resolvable native nodes and edges')
    return nodes, edges


def _snapshot(federation, nodes, edges):
    content = {**federation, 'nodes': [nodes[key] for key in sorted(nodes)], 'edges': edges}
    return {'graphSha256': digest(content)}


def _candidates(federation, nodes, edges, keep):
    completed = {c['change']: c['features'] for c in federation.get('completions', [])}
    protected = _unresolved_endpoints(federation, set(map(graph.edge_key, edges))) | set(keep)
    return completed, eligible_nodes(nodes, edges, completed, protected) - protected


def completion_review(federation):
    """Group only unambiguous internal details tied to one recorded completed delivery."""
    nodes, edges = _indexed(federation)
    completed, eligible = _candidates(federation, nodes, edges, ())
    attributions = defaultdict(set)
    for change, members in completed.items():
        for member in members:
            attributions[member].add(change)
    groups = []
    for change, members in sorted(completed.items()):
        selected = sorted(m for m in members if m in eligible and attributions[m] == {change})
        if len(selected) < 2:
            continue
        # The native change ID derives from the immutable delivery record ID.
        title = nodes[change]['payload']['title']
        if len(title) > 160 or not title.isprintable():
            title = change
        groups.append({'id': change, 'title': title, 'members': selected})
    return {'version': 1, 'snapshot': _snapshot(federation, nodes, edges), 'keepVisible': [], 'groups': groups}


def build_view(federation, review=None):
    """Build an overview of a validated source graph; groups carry zero traversal authority."""
    nodes, edges = _indexed(federation)
    snapshot = _snapshot(federation, nodes, edges)
    template = {'version': 1, 'snapshot': snapshot, 'keepVisible': [], 'groups': []}
    if review is None:
        review = template
    if not isinstance(review, dict) or not isinstance(review.get('keepVisible'), list):
        raise ValueError('Use the review template for this graph snapshot')
    if not all(isinstance(key, str) for key in review['keepVisible']):
        raise ValueError('Invalid protected node identifier')
    completed, eligible = _candidates(federation, nodes, edges, review['keepVisible'])
    groups, placement = indexed_groups(review, snapshot, nodes, eligible)
    # Bind the normalized selection. Member order never changes the displayed graph.
    reviewed = {'version': 1, 'snapshot': snapshot, 'keepVisible': sorted(review['keepVisible']),
                'groups': [{**entry, 'members': sorted(entry['members'])}
                           for entry in sorted(review['groups'], key=lambda entry: entry['id'])]}
    for group in reviewed['groups']:
        accepted_members = {m for m in group['members'] if nodes[m]['kind'] == 'feature'
                            and nodes[m]['payload']['state'] == 'implemented'}
        if accepted_members and not any(accepted_members <= set(members) for members in completed.values()):
            raise ValueError('Group completed implementation details from one accepted change')
    visible = []
    bundles = defaultdict(list)
    for edge in edges:
        relation, source, target = graph.edge_key(edge)
        if source in placement or target in placement:
            bundles[relation, placement.get(source, source), placement.get(target, target)].append(edge)
        else:
            visible.append(edge)
    return {'version': 1, 'snapshot': snapshot, 'reviewTemplate': template,
            'eligible': [nodes[k] for k in sorted(eligible) if k not in placement], 'review': reviewed,
            'reviewSha256': digest(reviewed), 'groups': [groups[k] for k in sorted(groups)],
            'nodes': [nodes[k] for k in sorted(nodes) if k not in placement], 'edges': visible,
            'edgeBundles': [{'relation': relation, 'from': source, 'to': target,
                            'count': len(items), 'edgesSha256': digest(items)}
                           for (relation,source,target), items in sorted(bundles.items())]}


def _origins(federation, nodes, edges):
    keys = set(map(graph.edge_key, edges))
    return {'nodes': {k: federation['origins']['nodes'][k] for k in sorted(nodes)},
            'edges': [e for e in federation['origins']['edges']
                      if (e['relation'], e['source_id'], e['target_id']) in keys]}


def expand(federation, view, group_id):
    if not isinstance(view, dict) or 'review' not in view:
        raise ValueError('Provide the original reviewed view')
    if build_view(federation, view['review']) != view:
        raise ValueError('The reviewed view differs from this exact graph and review')
    if not isinstance(group_id, str):
        raise ValueError('Use a reviewed display group identifier')
    identifier = group_id.removeprefix('view:')
    selected = next((g for g in view['review']['groups'] if g['id'] == identifier), None)
    if selected is None:
        raise ValueError('The selected group is absent from this review')
    members = set(selected['members'])
    nodes, all_edges = _indexed(federation)
    edges = [e for e in all_edges if e['source_id'] in members or e['target_id'] in members]
    return {'snapshot': view['snapshot'], 'group': selected, 'reviewSha256': view['reviewSha256'],
            'nodes': [nodes[k] for k in sorted(members)], 'edges': edges,
            'origins': _origins(federation, members, edges)}


def path(federation, source, target, relations=None):
    """Find a shortest directed witness in the selected edge types; tie-break by native edge key."""
    nodes, edges = _indexed(federation)
    snapshot = _snapshot(federation, nodes, edges)
    kinds = set(graph.RELATIONS)
    if 'journalGraph' in federation and any(isinstance(k, str) and k.startswith('@journal/')
                                            for k in (source, target)):
        from federated_journal import origin
        index = federation['journalGraph']
        provenance = [origin(federation)]
        nodes.update({n['id']: n for n in index['nodes']})
        edges = sorted(edges + index['edges'], key=graph.edge_key)
        kinds.update(e['relation'] for e in index['edges'])
        origins = federation['origins']
        extra = {n['id']: provenance for n in index['nodes']}
        annotated = [dict(e, origins=provenance) for e in index['edges']]
        federation = dict(federation, origins=dict(origins, nodes={**origins['nodes'], **extra},
                                                    edges=origins['edges'] + annotated))
    if not all(isinstance(k, str) and k in nodes for k in (source, target)):
        raise ValueError('A path requires two original graph node identifiers')
    if relations is not None and (not isinstance(relations, (list,tuple,set,frozenset))
                                 or any(not isinstance(r,str) or r not in kinds for r in relations)):
        raise ValueError('Specify a list of known directed relation types')
    allowed = None if relations is None else set(relations)
    adjacent = defaultdict(list)
    for edge in edges:
        if allowed is None or edge['relation'] in allowed:
            adjacent[edge['source_id']].append(edge)
    previous = {source: None}
    queue = deque([source])
    while queue and target not in previous:
        here = queue.popleft()
        for edge in adjacent[here]:
            there = edge['target_id']
            if there not in previous:
                previous[there] = edge
                queue.append(there)
    found = target in previous
    steps = []
    if found:
        current = target
        while current != source:
            edge = previous[current]
            steps.append(edge)
            current = edge['source_id']
        steps.reverse()
    visit = [source, *(e['target_id'] for e in steps)] if found else []
    return {'snapshot': snapshot, 'source': source, 'target': target,
            'relations': sorted(allowed) if allowed is not None else None, 'reachable': found,
            'nodes': [nodes[k] for k in visit], 'edges': steps, 'origins': _origins(federation, visit, steps)}

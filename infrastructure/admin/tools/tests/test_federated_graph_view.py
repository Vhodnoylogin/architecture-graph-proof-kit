"""Federated display groups and typed path witnesses on pinned source evidence."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import dependency_graph as graph
import federated_graph_view as view
import primary_model_plan
import product_development as development


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def primary_receipt(proof):
    """Build the links found in an ordinary normalized primary-model receipt."""
    consumer = {'project': 'demo', 'product': proof['product'], 'productCommit': proof['productCommit'],
                'session': 'owning-session', 'checkout': 'product-checkout'}
    proof['inputs']['experimentalSplit'] = {
        'version': 1, 'technicalCommit': proof['journalCommit'],
        'authorityEvidence': {'binding': {'consumer': {**consumer, 'planSha256': proof['planSha256']}}},
        'task': {'decisionId': 3, 'binding': {'consumer': consumer}},
        'userHistory': {}, 'promptGeneration': {},
        'semanticAuthorization': 'not-established', 'admission': False,
    }
    return primary_model_plan._normal(proof)


def completed_fixture(product='widget', commit='a' * 40, project='demo'):
    """Produce a complete accepted native record plus committed file bytes for offline tests."""
    features = ['detail-a', 'detail-b', 'public-feature', 'consuming-feature', 'still-needed']
    edit = {'version': 1, 'nodes': [], 'edges': [], 'removeEdges': []}
    files = {}
    def put(name, value):
        files[name] = (graph.compact(value) + '\n').encode()
        return graph.digest(files[name])

    identifier = 'delivery'
    scenario = {'scenario': 'Open delivered feature', 'criteria': ['Both details work']}
    plan = {'version': 2, 'id': identifier, 'product': product, 'features': features,
            'summary': 'Implement both details', 'decisions': [3], 'requirements': ['opened'],
            'models': [{'obligation': 'opens', 'contract': 'knowledge/open.json', 'candidate': 'knowledge/good.smt2',
                        'negative': 'knowledge/bad.smt2', 'evidence': []}],
            'impact': {k:v for k,v in edit.items() if k != 'version'},
            'productAcceptance': {'status': 'required', **scenario}}
    pp = 'knowledge/product-plans/' + identifier + '.json'
    ref = {'path': pp, 'sha256': put(pp, plan), 'receipt': pp[:-5] + '.receipt.json'}
    proof = {'version':1, 'id': identifier, 'product': product, 'planSha256': ref['sha256'], 'productCommit': 'b' * 40,
             'journalCommit':'9'*40, 'doltRevision':'2'*32, 'impactSha256':'3'*64, 'inputs':{},
             'checks': [{'obligation': 'opens', 'candidate': {'status': 'covers'}, 'negative': {'status': 'weaker'}}]}
    ref['receiptSha256'] = put(ref['receipt'], proof)
    run = {'version': 2, 'run': 'e' * 32, 'stage': 'test', 'project': project, 'product': product,
           'command': ['test-widget'], 'commit': commit, 'exitCode': 0, 'afterTests': {},
           'stdoutSha256': '1'*64, 'stderrSha256': '2'*64}
    test_name = 'knowledge/test-execution.json'
    test_hashes = {test_name: put(test_name, run)}
    check = {'method': 'test', 'outcome': 'passed', 'evidence': [test_name], 'evidenceSha256': test_hashes,
             'execution': {'command': run['command'], 'commit': commit, 'exitCode': 0, 'receipt': test_name}}
    acc_name = 'knowledge/acceptance-execution.json'
    acc_run = {**run, 'run': 'f'*32, 'stage': 'acceptance', 'command': ['accept-widget'], 'afterTests': test_hashes}
    acceptance = {'status': 'passed', 'reason': 'Passed on the registered bench', **scenario,
                  'environment': {'bench': 'fixture'}, 'authority': 'project owner', 'commit': commit,
                  'artifactSha256': '3'*64, 'executionReceipt': acc_name, 'evidence': {acc_name: put(acc_name, acc_run)}}
    record = {'version': 3, 'id': identifier, 'product': product, 'features': features, 'commit': commit,
              'summary': 'Completed widget stage', 'checks': [check], 'graph': edit,
              'plan': ref, 'productAcceptance': acceptance}
    put('knowledge/product-changes/delivery.json', record)
    change = development.edit_for(record)['nodes'][0]
    nodes = [node(product, 'product', title=product, repository='https://example.org/example/widget'),
             change, node('ready', 'feature', title='Ready', state='implemented'),
             node('request', 'feature', title='Request', state='planned'),
             node('symptom', 'issue', title='Symptom', state='open'),
             node('port', 'capability', title='Contract', key='key', version='1', commit=commit, contract='3'*64)]
    nodes.extend(node(f, 'feature', title=f, state='implemented') for f in features)
    edges = development.edit_for(record)['edges']
    edges.extend(edge('belongs-to', n, product) for n in [*features, 'port', 'ready', 'request'])
    edges += [edge('provides', 'public-feature','port'), edge('uses-runtime', 'consuming-feature','port'),
              edge('requires','request','still-needed'), edge('affects','symptom','ready'),
              edge('motivates','request','detail-a'), edge('motivates','detail-b','ready')]
    journal = {'commit':'9'*40, 'doltRevision':'2'*32, 'project':project}
    origin = {'owner':'journal:'+project, 'kind':'journal', 'revision':journal['doltRevision']}
    origins = {'nodes':{n['id']:[origin] for n in nodes},
               'edges':[{**e, 'origins':[origin]} for e in edges], 'fragments':[]}
    sources = {'journal':journal, 'products':[{'id':product,'commit':commit,'mode':'snapshot'}]}
    return {'nodes':nodes, 'edges':edges, 'sources':sources, 'origins':origins}, files


class FederatedViewTest(unittest.TestCase):
    def setUp(self):
        self.graph, self.files = completed_fixture()
        self.graph['completions'] = view.collect_completions(self.graph, self.files.get)
        self.review = view.build_view(self.graph)['reviewTemplate']
        self.review['groups'] = [{'id':'delivery', 'title':'Completed widget details', 'members':['detail-a','detail-b']}]

    def test_reviewed_completed_development_and_reconstruction(self):
        self.assertEqual(len(self.graph['completions']), 1)
        self.assertEqual(set(self.graph['completions'][0]['blobSha256']), set(self.files))
        shown = view.build_view(self.graph, self.review)
        detail = view.expand(self.graph, shown, 'view:delivery')
        self.assertEqual({n['id'] for n in detail['nodes']}, {'detail-a','detail-b'})
        self.assertEqual({n['id'] for n in shown['nodes']+detail['nodes']}, set(self.graph['origins']['nodes']))
        self.assertEqual(set(map(graph.edge_key,shown['edges']+detail['edges'])), set(map(graph.edge_key,self.graph['edges'])))
        self.assertEqual(set(detail['origins']['nodes']), {'detail-a','detail-b'})
        self.assertEqual(len(detail['origins']['edges']), len(detail['edges']))

    def test_upgrade_preserves_exact_completed_delivery_at_new_journal_head(self):
        from upgrade_rehearsal import _semantic_graph

        def digest_at(full, commit):
            return _semantic_graph(deepcopy(full), commit, 'demo', '2'*32)

        previous = self.graph['sources']['journal']['commit']
        current = 'a'*40
        candidate = deepcopy(self.graph)
        candidate['sources']['journal']['commit'] = current
        candidate['completions'] = view.collect_completions(candidate, self.files.get)
        self.assertEqual(candidate['completions'][0]['journalCommit'], current)
        old_digest = digest_at(self.graph, previous)
        self.assertEqual(old_digest, digest_at(candidate, current))

        # Reusing stale provenance or losing a receipt must never compare equal.
        for field, value in [('journalCommit', previous), ('doltRevision', '3'*32)]:
            wrong = deepcopy(candidate)
            wrong['completions'][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'Completion provenance'):
                digest_at(wrong, current)
        for field, value in [('blobSha256', {}), ('commit', 'b'*40), ('features', [])]:
            wrong = deepcopy(candidate)
            wrong['completions'][0][field] = value
            with self.subTest(field=field):
                self.assertNotEqual(old_digest, digest_at(wrong, current))

    def test_journal_boundary_excludes_referenced_details_from_groups(self):
        self.assertTrue(view.completion_review(self.graph)['groups'])
        self.graph['journalGraph'] = {'edges': [edge('references','@journal/task','detail-a')]}
        self.assertFalse(view.completion_review(self.graph)['groups'])

    def test_automatic_review_preserves_detailed_history_and_ambiguous_members(self):
        review = view.completion_review(self.graph)
        self.assertEqual(len(review['groups']), 1)
        group = review['groups'][0]
        self.assertEqual(group['members'], ['detail-a','detail-b'])
        shown = view.build_view(self.graph, review)
        self.assertTrue({'public-feature', 'consuming-feature', group['id']} <= {n['id'] for n in shown['nodes']})
        self.assertEqual(view.expand(self.graph, shown, group['id'])['group'], group)
        # If both accepted work packages claim a detail it has no unique display owner.
        overlap = deepcopy(self.graph['completions'][0])
        overlap['change'] = 'second-change'
        overlap['features'] = ['detail-a']
        self.graph['completions'].append(overlap)
        self.assertEqual(view.completion_review(self.graph)['groups'], [])
        self.graph['completions'] = []
        self.assertEqual(view.completion_review(self.graph)['groups'], [])

    def test_edge_witness_uses_original_ports_and_relation_filters(self):
        shown = view.build_view(self.graph, self.review)
        self.assertTrue(any(b['from']=='request' and b['to']=='view:delivery' for b in shown['edgeBundles']))
        self.assertTrue(any(b['from']=='view:delivery' and b['to']=='ready' for b in shown['edgeBundles']))
        self.assertFalse(view.path(self.graph, 'request','ready')['reachable'])
        actual = view.path(self.graph, 'request','detail-a',['motivates'])
        self.assertTrue(actual['reachable'])
        self.assertEqual(actual['edges'], [edge('motivates','request','detail-a')])
        self.assertEqual(actual['origins']['edges'], [{**actual['edges'][0],'origins':self.graph['origins']['nodes']['request']}])
        self.assertFalse(view.path(self.graph,'detail-a','request',['motivates'])['reachable'])
        self.assertFalse(view.path(self.graph,'request','detail-a',['requires'])['reachable'])
        self.assertFalse(view.path(self.graph,'request','detail-a',[])['reachable'])
        reflexive = view.path(self.graph,'request','request',[])
        self.assertTrue(reflexive['reachable'])
        self.assertEqual([n['id'] for n in reflexive['nodes']], ['request'])
        with self.assertRaises(ValueError):
            view.path(self.graph,'request','view:delivery')
        with self.assertRaises(ValueError):
            view.path(self.graph,'request','ready',['typo'])

    def test_public_open_uncovered_and_user_protected_dependencies_remain_visible(self):
        eligible = {n['id'] for n in view.build_view(self.graph)['eligible']}
        self.assertEqual(eligible, {'detail-a','detail-b'})
        for protected in ('public-feature','consuming-feature','still-needed','ready','symptom','port'):
            with self.subTest(protected=protected), self.assertRaises(ValueError):
                r = deepcopy(self.review)
                r['groups'][0]['members'][0] = protected
                view.build_view(self.graph,r)
        self.review['keepVisible'] = ['detail-a']
        with self.assertRaises(ValueError):
            view.build_view(self.graph,self.review)
        self.graph['origins']['fragments'].append({'document':{'graph':{'edges':[edge('requires','unavailable','detail-b')]}}})
        self.assertEqual([n['id'] for n in view.build_view(self.graph)['eligible']], ['detail-a'])

    def test_graph_only_descendant_uses_the_separately_checked_implementation_pin(self):
        original = view.collect_completions(self.graph, self.files.get)
        self.assertTrue(original)
        g = deepcopy(self.graph)
        pinned = g['sources']['products'][0]
        implementation = pinned['commit']
        pinned['commit'] = 'f' * 40
        self.assertEqual([], view.collect_completions(g, self.files.get))
        pinned['implementationCommit'] = implementation
        self.assertEqual(original, view.collect_completions(g, self.files.get))
        pinned['implementationCommit'] = 'd' * 40
        self.assertEqual([], view.collect_completions(g, self.files.get))

    def test_primary_completion_requires_consistent_saved_w4_binding(self):
        plan = {'version': 4, 'decisions': [3]}
        record = {'version': 4, 'product': 'widget'}
        proof = primary_receipt({'product': 'widget', 'productCommit': 'b' * 40,
                                 'journalCommit': '9' * 40, 'planSha256': '3' * 64, 'inputs': {}})
        self.assertIsNone(view._check_primary_completion(proof, plan, record, 'demo'))
        for field, value in [('project', 'foreign'), ('product', 'foreign'), ('productCommit', 'c' * 40),
                             ('session', 'foreign'), ('checkout', 'foreign'), ('planSha256', '4' * 64)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                edited = deepcopy(proof)
                edited['inputs']['primaryModel']['authorityEvidence']['binding']['consumer'][field] = value
                view._check_primary_completion(edited, plan, record, 'demo')
        with self.assertRaises(ValueError):
            view._check_primary_completion(proof, {**plan, 'decisions': [4]}, record, 'demo')
        with self.assertRaises(ValueError):
            view._check_primary_completion(proof, plan, {**record, 'version': 3}, 'demo')
        proof['journalCommit'] = '8' * 40
        with self.assertRaises(ValueError):
            view._check_primary_completion(proof, plan, record, 'demo')

    def test_consistent_change_digest_cannot_bless_unverified_primary_envelopes(self):
        for provenance in ({'experimentalSplit': {}}, {'primaryModel': {}}, 'valid-shape-foreign-workflow'):
            with self.subTest(provenance=provenance):
                state, files = completed_fixture()
                name = 'knowledge/product-changes/delivery.json'
                record = graph.parse(files[name])
                reference = record['plan']
                receipt = graph.parse(files[reference['receipt']])
                if provenance == 'valid-shape-foreign-workflow':
                    receipt = primary_receipt(receipt)
                else:
                    receipt['inputs'] = provenance
                raw = graph.compact(receipt).encode()
                files[reference['receipt']] = raw
                reference['receiptSha256'] = graph.digest(raw)
                files[name] = graph.compact(record).encode()
                node = next(node for node in state['nodes'] if node['kind'] == 'change')
                # The ID is stable across edits. Recompute the exact Dolt record digest.
                updated = development.edit_for(record)['nodes'][0]
                self.assertEqual(node['id'], updated['id'])
                node.update(updated)
                self.assertEqual([], view.collect_completions(state, files.get))

    def test_version_or_evidence_change_requires_fresh_review(self):
        original = view.build_view(self.graph,self.review)
        for mutate in (lambda g: g['sources']['products'][0].update(commit='b'*40),
                       lambda g: g['sources']['journal'].update(doltRevision='9'*32),
                       lambda g: g['origins']['nodes']['detail-a'][0].update(revision='c'*32)):
            g = deepcopy(self.graph)
            mutate(g)
            with self.assertRaises(ValueError):
                view.expand(g, original, 'delivery')
        forged = deepcopy(original)
        forged['nodes'] = []
        with self.assertRaises(ValueError):
            view.expand(self.graph,forged,'delivery')
        self.assertEqual(view.build_view(self.graph,self.review), original)

    def test_completion_requires_pinned_record_blobs_project_and_immutable_references(self):
        for name in self.files:
            with self.subTest(name=name):
                files = dict(self.files)
                del files[name]
                self.assertEqual(view.collect_completions(self.graph,files.get), [])
                files[name] = b'{}'
                self.assertEqual(view.collect_completions(self.graph,files.get), [])
        g = deepcopy(self.graph)
        g['sources']['products'][0]['commit'] = 'b' * 40
        self.assertEqual(view.collect_completions(g,self.files.get), [])
        g = deepcopy(self.graph)
        g['origins']['edges']=[e for e in g['origins']['edges'] if e['target_id']!='detail-a']
        self.assertEqual(view.collect_completions(g,self.files.get), [])
        self.graph['completions'] = []
        self.assertEqual(view.build_view(self.graph)['eligible'], [])

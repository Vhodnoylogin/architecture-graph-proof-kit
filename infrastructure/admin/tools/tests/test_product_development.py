"""A provider change reaches a separately versioned consumer without promoting its evidence."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))

import dependency_graph as graph
import product_development as development
from product_development import edge


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def capability(identifier, commit, version, key='scenario-run'):
    return node(identifier, 'capability', title='Run scenario', key=key, commit=commit * 40,
                version=version, contract='d' * 64)


class ProductDevelopmentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name).resolve()
        self.pid = 'demo'
        knowledge = self.repo / 'projects/demo/knowledge'
        self.path = knowledge / 'product-changes/provider-release.json'
        self.path.parent.mkdir(parents=True)
        (knowledge / 'provider-test.md').write_text('Independent checks at pinned source.', encoding='utf-8')
        nodes = [
            node('billing', 'product', title='Billing', repository='https://github.com/example/billing'),
            node('tool', 'product', title='Tool', repository='https://github.com/example/tool'),
            node('foreign', 'product', title='Foreign', repository='https://github.com/example/foreign'),
            node('consumer', 'feature', title='Play a scenario', state='implemented'),
            node('other-consumer', 'feature', title='Other scenario', state='implemented'),
            node('provider', 'feature', title='Execute scenario', state='implemented'),
            capability('tool-v1', '1', '1'),
            capability('foreign-v1', '1', '1'),
            node('game-requirement', 'requirement', entry='game-requirement'),
            node('game-contract', 'contract', title='Contract', path='knowledge/observable.json'),
            node('game-obligation', 'obligation', entry='game-obligation'),
            node('old-proof', 'evidence', title='Earlier scoped model', method='formal-proof', path='knowledge/proof.json'),
            node('tool-fault', 'issue', title='Tool fault', state='open'),
            node('game-run', 'observation', title='Test failed to run', commit='1' * 40,
                 artifact='a' * 64, locator='knowledge/run.json'),
        ]
        edges = [
            edge('belongs-to', 'consumer', 'billing'), edge('belongs-to', 'other-consumer', 'billing'),
            edge('belongs-to', 'provider', 'tool'), edge('belongs-to', 'tool-v1', 'tool'),
            edge('belongs-to', 'foreign-v1', 'foreign'), edge('provides', 'provider', 'tool-v1'),
            edge('uses-test', 'consumer', 'tool-v1'), edge('uses-runtime', 'other-consumer', 'foreign-v1'),
            edge('specifies', 'game-requirement', 'consumer'), edge('defines', 'game-requirement', 'game-contract'),
            edge('checked-by', 'game-contract', 'game-obligation'), edge('supports', 'old-proof', 'game-obligation'),
            edge('observed-on', 'game-run', 'consumer'), edge('observed-with', 'game-run', 'tool-v1'),
            edge('reports', 'game-run', 'tool-fault'), edge('affects', 'tool-fault', 'tool-v1'),
        ]
        self.rows, self.edges = graph.patch([], [], {'version': 1, 'nodes': nodes, 'edges': edges})
        self.record = {
            'version': 1, 'id': self.path.stem, 'product': 'tool', 'commit': '2' * 40,
            'summary': 'Update the tested provider', 'features': ['provider'],
            'checks': [{'method': 'test', 'outcome': 'Fixture passed', 'evidence': ['knowledge/provider-test.md']}],
            'graph': {'version': 1, 'nodes': [capability('tool-v2', '2', '2')], 'edges': [
                edge('belongs-to', 'tool-v2', 'tool'), edge('provides', 'provider', 'tool-v2'),
                edge('supersedes', 'tool-v2', 'tool-v1'),
            ]},
        }

    def apply(self, rows, edges, record):
        self.path.write_text(json.dumps(record), encoding='utf-8')
        loaded = development.read_record(self.repo, self.pid, self.path)
        receipts = development.read_adoption_receipts(self.repo, self.pid, loaded)
        edit = development.edit_for(loaded, receipts)
        updated = graph.patch(rows, edges, edit)
        development.validate_record_edit(loaded, edit, rows, edges, *updated, adoption_receipts=receipts)
        return edit, *updated

    def adoption(self):
        self.path = self.path.with_name('consumer-adoption.json')
        return {**self.record, 'id': self.path.stem, 'product': 'billing', 'features': ['consumer'],
                'commit': '3' * 40, 'graph': {'version': 1,
            'edges': [edge('uses-test', 'consumer', 'tool-v2')],
            'removeEdges': [edge('uses-test', 'consumer', 'tool-v1')],
        }}

    def scoped_check(self, **overrides):
        report = 'knowledge/provider-test.md'
        journal = self.repo / 'projects/demo'
        receipt = {'version': 1, 'kind': 'test', 'outcome': 'passed', 'feature': 'consumer',
                   'role': 'uses-test', 'previous': 'tool-v1', 'candidate': 'tool-v2',
                   'providerCommit': '2' * 40, 'consumerCommit': '3' * 40,
                   'evidence': {report: graph.digest((journal / report).read_bytes())}}
        path = 'knowledge/adoption-test.json'
        raw = json.dumps({**receipt, **overrides}).encode()
        (journal / path).write_bytes(raw)
        return {'method': 'test', 'outcome': 'passed', 'evidence': [path, report],
                'adoptionReceipt': {'path': path, 'sha256': graph.digest(raw)}}

    def test_release_surfaces_only_affected_pin_and_saves_provenance(self):
        name = self.path.relative_to(self.repo).as_posix()
        edit, rows, edges = self.apply(self.rows, self.edges, self.record)
        self.assertEqual((rows, edges), self.apply(rows, edges, self.record)[1:])
        with self.assertRaisesRegex(ValueError, 'run product-development.py finish'):
            development.check_records(self.repo, self.pid, self.rows, self.edges, [name])
        development.check_records(self.repo, self.pid, rows, edges, [name])
        self.assertEqual(development.consumers(edges, edit), [{'product': 'billing', 'feature': 'consumer',
            'role': 'uses-test', 'previous': 'tool-v1', 'candidate': 'tool-v2'}])
        result = development.inspect(graph.validate(rows, edges), edges, 'billing')
        incoming, = result['incomingChanges']
        self.assertEqual(incoming['previous']['id'], 'tool-v1')
        self.assertEqual(incoming['candidate']['id'], 'tool-v2')
        self.assertEqual(incoming['changes'][0]['payload']['path'], 'knowledge/product-changes/provider-release.json')
        self.assertEqual(incoming['status'], 'review-required')
        self.assertEqual(incoming['obligations'][0]['evidence'][0]['id'], 'old-proof')
        self.assertEqual(result['openFeedback'][0]['observations'][0]['id'], 'game-run')
        self.assertIn(edge('uses-test', 'consumer', 'tool-v1'), edges)
        self.assertNotIn(edge('uses-test', 'consumer', 'tool-v2'), edges)
        amended = {**self.record, 'checks': [{**self.record['checks'][0], 'outcome': 'Amended result'}]}
        self.path.write_text(json.dumps(amended), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing graph data'):
            development.check_records(self.repo, self.pid, rows, edges, [name])

    def test_lineage_and_explicit_adoption_preserve_historical_evidence(self):
        _, rows, edges = self.apply(self.rows, self.edges, self.record)
        rows, edges = graph.patch(rows, edges, {'version': 1, 'nodes': [capability('tool-v3', '3', '3')], 'edges': [
            edge('belongs-to', 'tool-v3', 'tool'), edge('supersedes', 'tool-v3', 'tool-v2'),
        ]})
        incoming = development.inspect(graph.validate(rows, edges), edges, 'billing')['incomingChanges']
        self.assertEqual({entry['candidate']['id']: entry['lineage'] for entry in incoming},
                         {'tool-v2': ['tool-v1', 'tool-v2'], 'tool-v3': ['tool-v1', 'tool-v2', 'tool-v3']})
        self.assertEqual(development.consumers(edges, {'edges': [edge('supersedes', 'tool-v3', 'tool-v2')]}), [
            {'product': 'billing', 'feature': 'consumer', 'role': 'uses-test', 'previous': 'tool-v1',
             'candidate': 'tool-v3'},
        ])
        with self.assertRaisesRegex(ValueError, 'requires a passed receipt'):
            graph.patch(rows, edges, {'version': 1, 'removeEdges': [edge('uses-test', 'consumer', 'tool-v1')],
                      'edges': [edge('uses-test', 'consumer', 'tool-v3')]})
        self.assertIn(edge('supports', 'old-proof', 'game-obligation'), edges)
        self.assertIn(edge('observed-with', 'game-run', 'tool-v1'), edges)

    def test_replacement_and_change_history_cannot_be_rewritten(self):
        edit, rows, edges = self.apply(self.rows, self.edges, self.record)
        change = edit['nodes'][0]['id']
        for patch in ({'removeNodes': [change]}, {'removeEdges': [edge('changed', change, 'provider')]},
                      {'removeEdges': [edge('supersedes', 'tool-v2', 'tool-v1')]}):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, 'append-only'):
                graph.patch(rows, edges, {'version': 1, **patch})
        with self.assertRaisesRegex(ValueError, 'same|share'):
            graph.patch(rows, edges, {'version': 1, 'edges': [edge('supersedes', 'tool-v2', 'foreign-v1')]})
        with self.assertRaisesRegex(ValueError, 'cycle'):
            graph.patch(rows, edges, {'version': 1, 'edges': [edge('supersedes', 'tool-v1', 'tool-v2')]})

    def test_rejects_unscoped_release_or_performed_check_without_evidence(self):
        self.record['graph']['edges'].pop()
        with self.assertRaisesRegex(ValueError, 'explicit supersedes'):
            self.apply(self.rows, self.edges, self.record)
        self.record['checks'][0]['evidence'].clear()
        with self.assertRaisesRegex(ValueError, 'requires its method, outcome and evidence'):
            self.apply(self.rows, self.edges, self.record)

    def test_consumer_can_record_deliberate_adoption_with_review(self):
        original, rows, edges = self.apply(self.rows, self.edges, self.record)
        adoption = self.adoption()
        adoption['checks'] = [self.scoped_check()]
        receipt, updated_rows, updated_edges = self.apply(rows, edges, adoption)
        development.check_records(self.repo, self.pid, updated_rows, updated_edges,
                                  [self.path.relative_to(self.repo).as_posix()])
        self.assertTrue(development.already_registered(original, updated_rows))
        self.assertTrue(development.already_registered(receipt, updated_rows))
        self.assertEqual(development.inspect(graph.validate(updated_rows, updated_edges), updated_edges,
                                             'billing')['incomingChanges'], [])
        path = self.path.relative_to(self.repo).as_posix()
        development.check_pin_checkpoint(self.repo, self.pid, (rows, edges), (updated_rows, updated_edges), [path])
        with self.assertRaisesRegex(ValueError, 'with its checked Git development record'):
            development.check_pin_checkpoint(self.repo, self.pid, (rows, edges), (updated_rows, updated_edges), [])
        with self.assertRaisesRegex(ValueError, 'scoped adoption evidence SHA-256 differs'):
            development.check_pin_checkpoint(self.repo, self.pid, (rows, edges), (updated_rows, updated_edges), [path],
                read=lambda name: (b'different staged evidence' if name.endswith('provider-test.md')
                                   else (self.repo / name).read_bytes()))
        change = receipt['nodes'][0]['id']
        altered = [{**node, 'payload': graph.compact({**graph.parse(node['payload']), 'record': '5' * 64})}
                   if node['id'] == change else node for node in updated_rows]
        with self.assertRaisesRegex(ValueError, 'does not match its recorded consumer change'):
            development.check_pin_checkpoint(self.repo, self.pid, (rows, edges), (altered, updated_edges), [path])
        marker, = [node for node in updated_rows if node['kind'] == 'adoption']
        with self.assertRaisesRegex(ValueError, 'append-only'):
            graph.patch(updated_rows, updated_edges, {'version': 1, 'removeNodes': [marker['id']]})

    def test_adding_a_reference_cannot_retire_an_existing_reference(self):
        _, rows, edges = self.apply(self.rows, self.edges, self.record)
        old = edge('uses-test', 'consumer', 'tool-v1')
        new = edge('uses-test', 'consumer', 'tool-v2')
        both = [*edges, new]
        graph.validate_history(rows, edges, rows, both)
        graph.patch(rows, edges, {'version': 1, 'edges': [new]})
        for edit in ({'removeEdges': [old]}, {'removeEdges': [old], 'edges': [new]}):
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, 'current pin cannot be removed'):
                graph.patch(rows, edges, {'version': 1, **edit})
        with self.assertRaisesRegex(ValueError, 'current pin cannot be removed'):
            graph.validate_history(rows, both, rows, [item for item in both if item != old])

    def test_ranges_reach_provider_updates_without_changing_exact_evidence(self):
        limits = [node(name, 'compatibility', key='scenario-run', range='1+', role='uses-test')
                  for name in ('runner-range', 'other-range')]
        links = [edge('allows', 'consumer', 'runner-range'), edge('allows', 'other-consumer', 'other-range'),
                 *(edge('from-provider', n['id'], 'tool') for n in limits)]
        rows, edges = graph.patch(self.rows, self.edges, {'version': 1, 'nodes': limits, 'edges': links})
        edit, rows, edges = self.apply(rows, edges, self.record)
        nodes = graph.validate(rows, edges)
        result = development.inspect(nodes, edges, 'billing')
        update, = result['incomingChanges']
        self.assertEqual(update['status'], 'review-required')
        self.assertIs(update['inRange'], True)
        self.assertEqual(update['range'], '1+')
        self.assertEqual(graph.links(edges, 'game-run', 'observed-with'), ['tool-v1'])
        self.assertEqual(graph.links(edges, 'other-consumer', 'uses-test'), [])
        affected = development.consumers(edges, edit, nodes)
        self.assertEqual({c['feature'] for c in affected}, {'consumer', 'other-consumer'})
        routes = {r['feature']: r['route'] for r in development.impact(nodes, edges, ['provider'])}
        self.assertEqual(routes['other-consumer'][-1]['relation'], 'range-match')
        self.assertEqual(routes['consumer'][-1]['relation'], 'uses-test')

    def test_adoption_rejects_failed_unscoped_or_changed_evidence(self):
        _, rows, edges = self.apply(self.rows, self.edges, self.record)
        adoption = self.adoption()
        for changes, detail in [
            ({'outcome': 'failed'}, 'invalid passed adoption receipt'),
            ({'providerCommit': '1' * 40}, 'requires a passed receipt'),
            ({'consumerCommit': '1' * 40}, 'invalid passed adoption receipt'),
            ({'feature': 'other-consumer'}, 'requires a passed receipt'),
            ({'role': 'uses-runtime'}, 'requires a passed receipt'),
        ]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, detail):
                adoption['checks'] = [self.scoped_check(**changes)]
                self.apply(rows, edges, adoption)
        adoption['checks'] = [{'method': 'test', 'outcome': 'FAILED', 'evidence': ['knowledge/provider-test.md']}]
        with self.assertRaisesRegex(ValueError, 'requires a passed receipt'):
            self.apply(rows, edges, adoption)
        adoption['checks'] = [self.scoped_check()]
        (self.repo / 'projects/demo/knowledge/provider-test.md').write_text('Unrelated newer data', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'evidence SHA-256 differs'):
            self.apply(rows, edges, adoption)

    def test_existing_evidence_links_cannot_be_reattributed_by_an_edit_or_merge(self):
        _, rows, edges = self.apply(self.rows, self.edges, self.record)
        observation = edge('observed-with', 'game-run', 'tool-v1')
        attempted = edge('observed-with', 'game-run', 'tool-v2')
        self.assertEqual((rows, edges), graph.patch(rows, edges, {'version': 1, 'edges': [observation]}))
        for patch in ({'edges': [attempted]}, {'removeEdges': [observation]},
                      {'removeEdges': [edge('supports', 'old-proof', 'game-obligation')]}):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, 'historical provenance'):
                graph.patch(rows, edges, {'version': 1, **patch})
        with self.assertRaisesRegex(ValueError, 'historical provenance'):
            graph.validate_history(rows, edges, rows, [*edges, attempted])


if __name__ == '__main__':
    unittest.main()

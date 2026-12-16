"""Structural navigation over physically pinned sources, including legacy generation readback."""
from copy import deepcopy
from itertools import product
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from dependency_graph import RELATIONS
from federated_graph import graph_request, query
from federated_graph_sources import SNAPSHOT
from federated_graph_store import Store
from federated_graph_structure import structure, structure_path
from federated_graph_view import path


def fixture():
    journal = {'project': 'test', 'commit': 'a' * 40, 'doltRevision': 'b' * 32,
               'manifestPath': 'projects/test/index/graph-sources.json', 'manifestBlob': 'c' * 40}
    pins = [{'id': 'app', 'commit': 'd' * 40, 'tree': 'e' * 40, 'mode': 'snapshot', 'snapshotBlob': 'f' * 40},
            {'id': 'empty', 'commit': '0' * 40, 'tree': '1' * 40, 'mode': 'fragments'}]
    dolt = {'kind': 'journal', 'owner': 'journal:test', 'revision': journal['doltRevision']}
    snapshot = {'kind': 'snapshot', 'owner': 'app', 'revision': pins[0]['commit'],
                'path': SNAPSHOT, 'blob': pins[0]['snapshotBlob']}
    fragment = {**snapshot, 'kind': 'fragment', 'path': 'docs/development/graph/first.json', 'blob': '2' * 40}
    claims = [{'id': 'cap', 'kind': 'capability'}, {'id': 'archived', 'kind': 'feature'}]
    origins = {'use': [dolt], 'cap': [snapshot, fragment], 'app': [dolt, snapshot], 'empty': [dolt]}
    node_types = {'use': 'feature', 'cap': 'capability', 'app': 'product', 'empty': 'product'}
    nodes = [{'id': key, 'kind': kind, 'payload': {}} for key, kind in node_types.items()]
    edge = {'relation': 'uses-operations', 'source_id': 'use', 'target_id': 'cap'}
    return {'sources': {'journal': journal, 'products': pins}, 'nodes': nodes, 'edges': [edge],
            'origins': {'nodes': origins, 'edges': [dict(edge, origins=[dolt])],
                        'fragments': [dict(fragment, document={'graph': {'nodes': claims}})]}}


class GraphStructureTest(unittest.TestCase):
    def test_structural_counts_and_namespace(self):
        federation = fixture()
        topology = structure(federation)
        self.assertEqual((4, 3, 8), tuple(topology[k] for k in ('nativeNodeCount', 'sourceCount', 'structuralEdgeCount')))
        keys = {(e['relation'], e['source_id'], e['target_id']): e for e in topology['edges']}
        self.assertFalse(set(RELATIONS) & {key[0] for key in keys})
        nodes = {n['id'] for n in topology['nodes']}
        self.assertNotIn('archived', nodes)

    def test_every_path_has_bounded_concrete_witness(self):
        federation = fixture()
        topology = structure(federation)
        keys = {(e['relation'], e['source_id'], e['target_id']): e for e in topology['edges']}
        nodes = {n['id'] for n in topology['nodes']}
        for source, target in product(nodes, repeat=2):
            witness = structure_path(topology, source, target)
            visits = [node['id'] for node in witness['nodes']]
            self.assertEqual((source, target), (visits[0], visits[-1]))
            self.assertTrue(witness['reachable'])
            self.assertEqual(len(witness['edges']), len(visits) - 1)
            self.assertLessEqual(len(witness['edges']), 4)
            for left, step, right in zip(visits, witness['edges'], visits[1:]):
                self.assertIn(step['direction'], ('forward', 'reverse'))
                edge = keys[step['relation'], step['source_id'], step['target_id']]
                self.assertEqual((left, right) if step['direction'] == 'forward' else (right, left),
                                 (edge['source_id'], edge['target_id']))

    def test_membership_requires_evidence(self):
        federation = fixture()
        topology = structure(federation)
        keys = {(e['relation'], e['source_id'], e['target_id']): e for e in topology['edges']}
        evidence = keys[('recorded-in', 'cap', '@source/product/app')]['origins']
        self.assertEqual({item['kind'] for item in evidence}, {'snapshot', 'fragment'})
        self.assertNotIn(('recorded-in', 'empty', '@source/product/empty'), keys)

    def test_build_preserves_input(self):
        federation = fixture()
        original = deepcopy(federation)
        topology = structure(federation)
        self.assertEqual(federation, original)

    def test_structure_is_deterministic_under_reordering(self):
        federation = fixture()
        topology = structure(federation)
        self.assertEqual(topology, structure(federation))
        federation['nodes'].reverse()
        federation['sources']['products'].reverse()
        federation['origins']['nodes']['cap'].reverse()
        self.assertEqual(topology, structure(federation))

    def test_runtime_path_is_directed(self):
        federation = fixture()
        topology = structure(federation)
        self.assertTrue(path(federation, 'use', 'cap', ['uses-operations'])['reachable'])
        self.assertFalse(path(federation, 'cap', 'use')['reachable'])

    def test_reject_structural_relations_in_runtime_path(self):
        federation = fixture()
        topology = structure(federation)
        with self.assertRaisesRegex(ValueError, 'relation types'):
            path(federation, 'cap', 'use', ['recorded-in'])

    def test_reject_structural_root_in_runtime_path(self):
        federation = fixture()
        topology = structure(federation)
        with self.assertRaisesRegex(ValueError, 'original graph node'):
            path(federation, 'use', topology['root'])

    def test_reject_archived_identifier(self):
        federation = fixture()
        topology = structure(federation)
        with self.assertRaisesRegex(ValueError, 'two identifiers'):
            structure_path(topology, 'use', 'archived')

    def test_every_membership_requires_physical_provenance_and_coverage(self):
        def missing(g):
            g['origins']['nodes']['empty'].clear()

        def no_row(g):
            del g['origins']['nodes']['use']

        def stale_dolt(g):
            g['sources']['journal']['doltRevision'] = 'c' * 32

        def foreign_source(g):
            g['origins']['nodes']['cap'][0]['owner'] = 'another'

        def stale_product(g):
            g['sources']['products'][0]['commit'] = 'c' * 40

        def false_snapshot(g):
            g['sources']['products'][0]['snapshotBlob'] = 'c' * 40

        def historical_only(g):
            g['origins']['fragments'][0]['document']['graph']['nodes'].pop(0)

        def foreign_fragment(g):
            g['origins']['nodes']['cap'][1]['blob'] = '3' * 40

        def collision(g):
            g['nodes'][0]['id'] = '@project/test'
            g['origins']['nodes']['@project/test'] = g['origins']['nodes'].pop('use')

        for mutate in (missing, no_row, stale_dolt, foreign_source, stale_product,
                       false_snapshot, historical_only, foreign_fragment, collision):
            with self.subTest(mutation=mutate.__name__):
                federation = fixture()
                mutate(federation)
                with self.assertRaises(ValueError):
                    structure(federation)

    def test_queries_on_existing_immutable_generations_and_empty_src(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        journal = root / 'journal'
        journal.mkdir()
        store = Store(root / 'local/federated-graphs/test', 'test')
        full = fixture()
        old = {'version': 1, 'project': 'test', 'journalCommit': full['sources']['journal']['commit'],
               'graph': full, 'view': {'previouslySaved': True}}
        gen = store.put(old)
        file = store.root / 'generations' / (gen + '.json')
        before = file.read_bytes()
        projected = query(store, 'structure', gen)
        summary = query(store, 'show', gen)
        self.assertEqual(summary['view'], old['view'])
        self.assertEqual(summary['structure']['structuralEdgeCount'], len(projected['edges']))
        direct = query(store, 'structure-path', gen, node='use', target='cap')
        self.assertEqual(direct['generation'], gen)
        self.assertEqual(direct['nodes'][0]['id'], 'use')
        self.assertEqual(file.read_bytes(), before)
        self.assertIsNone(store.current())
        from unittest.mock import patch
        with patch.object(Store, 'current', return_value=gen):
            self.assertEqual(graph_request(journal, 'test', ['graph-structure-path', 'use', 'cap']), direct)
            self.assertEqual(graph_request(journal, 'test', ['graph-structure']), projected)
            with self.assertRaisesRegex(ValueError, 'Invalid graph operation'):
                graph_request(journal, 'test', ['graph-structure-path', 'use', 'cap', 'calls'])
        moved = deepcopy(old)
        moved['graph']['sources']['journal']['project'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'different journal'):
            query(store, 'structure', store.put(moved))
        empty = {'sources': {'journal': full['sources']['journal'], 'products': []},
                 'nodes': [], 'origins': {'nodes': {}, 'fragments': []}}
        self.assertEqual(len(structure(empty)['edges']), 1)


if __name__ == '__main__':
    unittest.main()

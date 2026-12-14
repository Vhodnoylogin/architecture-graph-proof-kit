"""Targeted behavior and regression checks for typed dependencies and source proof."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))

from contract_correspondence import compare
import dependency_graph as graph
import formal_runtime
import python_contract


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


class DependencyGraphTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [
            node('billing', 'product', title='Billing', repository='https://github.com/example/billing'),
            node('ledger', 'product', title='Ledger', repository='https://github.com/example/ledger'),
            node('offline-check', 'feature', title='Offline check', state='implemented'),
            node('morph-engine', 'feature', title='Morph engine', state='implemented'),
            node('bench-v1', 'capability', title='Morph run', key='morph-run', version='1',
                 commit='1' * 40, contract='c' * 64),
            node('bench-v2', 'capability', title='Morph run', key='morph-run', version='2',
                 commit='2' * 40, contract='d' * 64),
        ]
        self.edges = [
            edge('belongs-to', 'offline-check', 'billing'),
            edge('belongs-to', 'morph-engine', 'ledger'),
            edge('belongs-to', 'bench-v1', 'ledger'),
            edge('belongs-to', 'bench-v2', 'ledger'),
            edge('provides', 'morph-engine', 'bench-v1'),
            edge('provides', 'morph-engine', 'bench-v2'),
            edge('uses-test', 'offline-check', 'bench-v1'),
        ]

    def test_impact_and_federated_uses_preserve_exact_version_and_role(self):
        rows, edges = graph.patch([], [], {'version': 1, 'nodes': self.nodes, 'edges': self.edges})
        nodes = graph.validate(rows, edges)
        self.assertIn('offline-check', [match['id'] for match in graph.impact(nodes, edges, 'bench-v1')])
        self.assertNotIn('offline-check', [match['id'] for match in graph.impact(nodes, edges, 'bench-v2')])
        packet = graph.compact(graph.export_uses(nodes, edges, 'offline-check')).encode()
        provider = graph.compact(graph.exported(nodes, edges, 'bench-v1')).encode()
        newer = graph.compact(graph.exported(nodes, edges, 'bench-v2')).encode()
        found = graph.portfolio_impact(provider, [packet, packet])
        self.assertEqual(found['consumerPackets'], 1)
        self.assertEqual([(row['feature']['id'], row['role']) for row in found['matches']],
                         [('offline-check', 'uses-test')])
        self.assertEqual(graph.portfolio_impact(newer, [packet])['matches'], [])
        with self.assertRaisesRegex(ValueError, 'differs'):
            graph.imported(provider, graph.digest(newer), 'ledger', 'external')
        edit = graph.imported(provider, graph.digest(provider), 'provider', 'external')
        self.assertEqual(graph.patch([], [], edit), graph.patch(*graph.patch([], [], edit), edit))

    def test_aliases_do_not_create_ambiguous_external_ranges(self):
        rules = [node('range-' + name, 'compatibility', key='api', role='uses-test', range=value)
                 for name, value in [('ledger', '1+'), ('alias', '3+')]]
        links = [edge('allows', 'offline-check', item['id']) for item in rules]
        links.extend(edge('from-provider', 'range-' + name, name) for name in ('ledger', 'alias'))
        alias = node('alias', 'product', title='Alias', repository='https://github.com/example/ledger.git')
        rows, edges = graph.patch([], [], {'version': 1, 'nodes': [*self.nodes, alias, *rules],
                                          'edges': [*self.edges, *links]})
        with self.assertRaisesRegex(ValueError, 'Ambiguous export'):
            graph.export_uses(graph.validate(rows, edges), edges, 'offline-check')

    def test_pin_change_fails_and_lifecycle_links_may_cycle(self):
        rows, edges = graph.patch([], [], {'version': 1, 'nodes': self.nodes, 'edges': self.edges})
        altered = {**self.nodes[4], 'payload': {**self.nodes[4]['payload'], 'commit': '0' * 40}}
        with self.assertRaisesRegex(ValueError, 'new capability ID'):
            graph.patch(rows, edges, {'version': 1, 'nodes': [altered]})
        for relation in ('motivates', 'requires'):
            change = {'version': 1, 'edges': [edge(relation, 'offline-check', 'morph-engine'),
                                               edge(relation, 'morph-engine', 'offline-check')]}
            if relation == 'requires':
                with self.assertRaisesRegex(ValueError, 'Required feature cycle'):
                    graph.patch(rows, edges, change)
            else:
                graph.patch(rows, edges, change)


class PythonContractTests(unittest.TestCase):
    domain = '(declare-const x Int)\n(declare-const result Int)\n(assert (>= x 0))'
    correct = b'def clamp(x):\n    return x if x < 3 else 3\n'
    regressed = b'def clamp(x):\n    return x if x < 4 else 4\n'

    def test_encoding_cookie_cannot_hide_an_extra_definition(self):
        deceptive = b'# coding: unicode_escape\ndef clamp(x): return 3\n# \\u000adef clamp(x): return 4\n'
        with self.assertRaisesRegex(ValueError, 'standalone'):
            python_contract.output_relation(deceptive, 'clamp', self.domain)

    def test_refuses_output_premise_hidden_declaration_and_dynamic_call(self):
        for condition in ('(assert (<= |result| 3))', '(assert true) (declare-const hidden Int)'):
            with self.subTest(condition=condition), self.assertRaises(ValueError):
                python_contract.output_relation(self.correct, 'clamp', self.domain + '\n' + condition)
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            python_contract.output_relation(b'def clamp(x): return min(x, 3)\n', 'clamp', self.domain)

    @unittest.skipUnless(formal_runtime.installed(REPO) or importlib.util.find_spec('z3'),
                         'pinned Z3 runtime required')
    def test_exact_source_proof_and_mutation(self):
        approved = '(= result (ite (< x 3) x 3))'
        for source, status in ((self.correct, 'covers'), (self.regressed, 'weaker')):
            with self.subTest(status=status):
                translated = python_contract.output_relation(source, 'clamp', self.domain)
                interpreter = formal_runtime.installed(REPO) or sys.executable
                with patch.object(formal_runtime, 'installed', return_value=interpreter):
                    result = compare(REPO, self.domain, approved, translated, '(= x 2)')
                self.assertEqual(result['status'], status)
                if status == 'weaker':
                    self.assertIn('result = 4', result['checks']['weakness']['counterexample'])


if __name__ == '__main__':
    unittest.main()

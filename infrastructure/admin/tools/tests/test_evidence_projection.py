"""Obligation, contract and receipt binding before optional graph reasoning."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'infrastructure/deploy/tools'))
import dependency_graph as graph
import evidence_projection as projection
import metta_evidence as evaluator


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


def json_bytes(data):
    return graph.compact(data).encode('utf-8')


class EvidenceProjectionTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [
            node('consumer', 'product', title='Consumer', repository='https://github.com/example/claw'),
            node('provider', 'product', title='Provider', repository='https://github.com/example/morphbench'),
            node('feature', 'feature', title='Use Morphbench', state='implemented'),
            node('provider-feature', 'feature', title='Morph engine', state='implemented'),
            node('old', 'capability', title='Run', key='run', version='1', commit='1' * 40, contract='c' * 64),
            node('new', 'capability', title='Run', key='run', version='2', commit='2' * 40,
                 contract='d' * 64, export='e' * 64),
            node('requirement', 'requirement', entry='requirement-entry'),
            node('contract', 'contract', title='Observable', path='knowledge/contract.json'),
            node('obligation', 'obligation', entry='obligation-entry', candidate='knowledge/candidate.smt2'),
            node('sibling', 'obligation', entry='sibling-entry', candidate='knowledge/sibling.smt2'),
            node('interface', 'interface', title='Library call', commit='3' * 40, locator='src/main/entry.py:run'),
            node('test-evidence', 'evidence', title='Recorded output', method='test', path='knowledge/test.json'),
        ]
        self.edges = [
            edge('belongs-to', 'feature', 'consumer'), edge('belongs-to', 'interface', 'consumer'),
            edge('belongs-to', 'provider-feature', 'provider'),
            edge('belongs-to', 'old', 'provider'), edge('belongs-to', 'new', 'provider'),
            edge('provides', 'provider-feature', 'old'), edge('uses-test', 'feature', 'old'),
            edge('specifies', 'requirement', 'feature'), edge('defines', 'requirement', 'contract'),
            edge('checked-by', 'contract', 'obligation'), edge('checked-by', 'contract', 'sibling'),
            edge('exercised-via', 'contract', 'interface'), edge('supports', 'test-evidence', 'obligation'),
        ]
        self.contract = {'version': 1, 'requirement': 'requirement-entry', 'obligation': 'obligation-entry',
                         'observable': 'The response is available.'}
        self.receipt = {'version': 1, 'obligation': 'obligation', 'kind': 'test', 'outcome': 'passed',
                        'observedCapability': 'old', 'observed': {'consumerIdentity': '3' * 40,
                        'contractDigest': graph.digest(json_bytes(self.contract)), 'scenario': 'known inputs'}}
        self.route = {'id': 'run', 'approved': True, 'providerRelevance': 'required',
                      'expected': {'scenario': 'known inputs'}, 'evidenceNode': 'test-evidence',
                      'receipt': 'knowledge/test.json'}
        self.case = {'id': 'replay', 'feature': 'feature', 'obligation': 'obligation', 'target': 'candidate',
                     'kind': 'test', 'coverage': 'complete', 'routes': [self.route]}
        self.matrix = {'version': 2, 'previous': 'old', 'candidate': 'new', 'cases': [self.case]}

    def project(self):
        rows = [graph.node_row(value) for value in self.nodes]
        nodes = graph.validate(rows, self.edges)
        files = {'knowledge/contract.json': self.contract, 'knowledge/test.json': self.receipt}
        return projection.project(nodes, self.edges, json_bytes(self.matrix), lambda path: json_bytes(files[path]))

    def test_pinned_old_evidence_matches_previous_and_is_stale_for_candidate(self):
        self.matrix['cases'].append({**deepcopy(self.case), 'target': 'previous', 'id': 'previous'})
        packet, meta = self.project()
        candidate, previous = evaluator.evaluate(packet)['cases']
        self.assertEqual(candidate['status'], 'stale')
        self.assertEqual(candidate['routes'][0]['mismatches'], ['provider'])
        self.assertEqual(previous['status'], 'applicable')
        self.assertEqual(meta['scope'], 'evidence-applicability')
        self.assertEqual(meta['approvalSource'], 'declared-route')
        declared = meta['declarations'][0]
        self.assertEqual(declared['receipts'][0]['sha256'], graph.digest(json_bytes(self.receipt)))
        self.assertEqual(declared['contract']['sha256'], graph.digest(json_bytes(self.contract)))
        self.assertEqual(previous['routes'][0]['scopes']['consumerIdentity']['expected'], '3' * 40)

    def test_sibling_obligation_and_unlinked_receipt_are_rejected(self):
        self.edges[-1] = edge('supports', 'test-evidence', 'sibling')
        with self.assertRaisesRegex(ValueError, 'exact obligation'):
            self.project()
        self.edges[-1] = edge('supports', 'test-evidence', 'obligation')
        self.route['receipt'] = 'knowledge/sibling.json'
        with self.assertRaisesRegex(ValueError, 'exact obligation'):
            self.project()

    def test_expected_contract_pin_cannot_be_supplied_by_the_matrix(self):
        stale = 'a' * 64
        self.receipt['observed']['contractDigest'] = stale
        self.case['target'] = 'previous'
        packet, _ = self.project()
        first = evaluator.evaluate(packet)['cases'][0]
        self.assertEqual(first['routes'][0]['mismatches'], ['contractDigest'])
        self.route['expected']['contractDigest'] = stale
        with self.assertRaisesRegex(ValueError, 'derived'):
            self.project()

    def test_receipt_cannot_turn_test_into_proof_or_change_its_obligation(self):
        self.case['kind'] = 'proof'
        with self.assertRaisesRegex(ValueError, 'method'):
            self.project()
        self.case['kind'] = 'test'
        self.receipt['obligation'] = 'sibling'
        with self.assertRaisesRegex(ValueError, 'exact obligation'):
            self.project()

    def test_absent_receipt_preserves_unknown_even_if_the_route_was_declared_approved(self):
        self.route['evidenceNode'] = None
        self.route['receipt'] = None
        packet, _ = self.project()
        result = evaluator.evaluate(packet)['cases'][0]
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['routes'][0]['outcome'], 'unknown')

    def test_untested_scope_cannot_be_silently_narrowed_and_v1_is_explicitly_rejected(self):
        self.route['expected'].clear()
        with self.assertRaisesRegex(ValueError, 'all receipt scope fields'):
            self.project()
        self.matrix['version'] = 1
        with self.assertRaisesRegex(ValueError, 'version 2'):
            self.project()


if __name__ == '__main__':
    unittest.main()

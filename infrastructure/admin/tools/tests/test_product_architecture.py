"""Keep architecture structure, Lean composition and operational evidence distinct."""
import copy
import json
from pathlib import Path
import sys
import unittest


DEPLOY = Path(__file__).resolve().parents[3] / 'deploy'
sys.path.insert(0, str(DEPLOY / 'tools'))

import product_architecture as architecture
import product_controls
import product_plan


def fixture(filename):
    return json.loads((DEPLOY / 'examples/product-architecture' / filename).read_bytes())


class ProductArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.model = fixture('gateway-model.json')
        self.proofs = fixture('gateway-proofs.json')

    def judgment(self, identifier):
        return next(item for item in self.model['judgments'] if item['id'] == identifier)

    def test_topology_is_public_and_trace_exposes_actual_proof_premises(self):
        topology = architecture.validate(self.model, self.proofs, product='protected-gateway',
                                         requirements=['authorized-response'],
                                         obligations=['authorized-response-obligation'])
        self.assertEqual(topology['product'], 'protected-gateway')
        self.assertNotIn('assumptions', topology)
        self.assertCountEqual([j['id'] for j in topology['judgments']], [j['id'] for j in self.model['judgments']])
        self.assertTrue(all('claim' not in item for item in topology['judgments']))
        result = architecture.trace(self.model, 'authorized-response')
        self.assertEqual({item['id'] for item in result['assumptions']},
                         {'model-policy-step', 'model-transport-step'})
        self.assertEqual({item['id'] for item in result['judgments']},
                         {item['id'] for item in self.model['judgments']})
        self.assertNotIn('protected-gateway', {item['node'] for item in result['impact']})
        issues = architecture.trace(self.model, 'send-response')['impact']
        self.assertIn('cover-policy-bypass', {item['node'] for item in issues})
        root = architecture.trace(self.model, 'protected-gateway')
        self.assertEqual({item['node'] for item in root['structure']},
                         {item['id'] for item in self.model['nodes']} - {'protected-gateway'})
        self.assertEqual(root['impact'], [])

    def test_containment_does_not_supply_logical_premises(self):
        self.judgment('authorized-response-proof')['premises'].append('policy-step-law')
        with self.assertRaisesRegex(ValueError, 'not supported by a typed architecture edge'):
            architecture.validate(self.model)

    def test_module_contract_must_have_implementing_function_judgment(self):
        self.judgment('policy-guarantee')['premises'] = ['model-policy-step']
        with self.assertRaisesRegex(ValueError, 'modeled implementing function'):
            architecture.validate(self.model)

    def test_missing_module_dependency_is_rejected(self):
        self.model['edges'] = [edge for edge in self.model['edges'] if edge['relation'] != 'uses-module']
        with self.assertRaisesRegex(ValueError, 'cross-module dependency'):
            architecture.validate(self.model)

    def test_recursive_calls_and_mutual_runtime_dependencies_are_traversed_once(self):
        self.model['edges'].extend([
            {'relation': 'calls', 'source_id': 'send-response', 'target_id': 'send-response'},
            {'relation': 'calls', 'source_id': 'evaluate-policy', 'target_id': 'send-response'},
            {'relation': 'uses-module', 'source_id': 'policy-module', 'target_id': 'transport-module'},
        ])
        architecture.validate(self.model, self.proofs)
        impact = architecture.trace(self.model, 'send-response')['impact']
        affected = [item['node'] for item in impact]
        self.assertIn('evaluate-policy', affected)
        self.assertNotIn('send-response', affected)
        self.assertEqual(len(set(affected)), len(affected))

    def test_tautological_restatement_is_rejected(self):
        item = self.judgment('authorized-response-proof')
        self.judgment('policy-guarantee')['claim'] = item['claim']
        with self.assertRaisesRegex(ValueError, 'cannot simply be assumed'):
            architecture.validate(self.model)

    def test_self_referential_control_does_not_have_a_valid_weakening(self):
        self.judgment('authorized-response-proof')['control']['drop'] = 'authorized-response-proof'
        with self.assertRaisesRegex(ValueError, 'remove a contributing module contract'):
            architecture.validate(self.model)

    def test_complete_domain_proofs_and_input_only_predicates_are_required(self):
        key = 'authorized-response-proof'
        with self.assertRaisesRegex(ValueError, 'prove every mandatory input class'):
            bad = copy.deepcopy(self.proofs)
            del bad['domains'][key]['total']['permitted']
            architecture.validate(self.model, bad)
        self.judgment(key)['domain']['classes'][0]['condition'] = 'responseSent = Bool.false'
        with self.assertRaisesRegex(ValueError, 'cannot depend on modeled outputs'):
            architecture.validate(self.model)

    def test_negative_control_keeps_global_and_transitive_remaining_assumptions(self):
        self.model['assumptions'].append({'id': 'model-global', 'scope': 'environment', 'claim': 'True',
                                          'rationale': 'Applies without relying on a component.'})
        source, named = architecture._source(self.model, self.proofs)
        text = source.decode()
        names = {key: symbol for symbol, key in named.items()}
        negative = text.split(f"theorem {names['negative:authorized-response-proof']} : (\n")[1].split('\n) :=')[0]
        # Sorted claim IDs place the global condition at 1, policy at 2 and transport at 3.
        for symbol in ('agpkClaim1', 'agpkClaim3', 'agpkClaim6', 'agpkClaim7'):
            self.assertIn(symbol + ' ', negative)
        self.assertNotIn('agpkClaim2 ', negative)

    def test_coverage_reports_declared_requirement_without_model(self):
        self.model['nodes'].append({'id': 'retry-attempt', 'kind': 'requirement', 'title': 'Retry',
                                    'entry': 'retry-attempt'})
        self.model['edges'].extend([
            {'relation': 'declares', 'source_id': 'protected-gateway', 'target_id': 'retry-attempt'},
            {'relation': 'allocates', 'source_id': 'retry-attempt', 'target_id': 'gateway-architecture'},
        ])
        architecture.validate(self.model)
        coverage = {item['id']: item for item in architecture.coverage(self.model)}
        self.assertEqual(coverage['retry-attempt']['status'], 'not-modeled')
        self.assertEqual(coverage['authorized-response']['obligations'][0]['status'], 'modeled-unverified')

    def test_admission_derivations_and_counterexample_cannot_be_faked_by_unsafe_term(self):
        for field in ('admission', 'derivations', 'counterexamples'):
            with self.subTest(field=field):
                proofs = copy.deepcopy(self.proofs)
                if field == 'admission':
                    proofs[field] = 'sorry'
                else:
                    proofs[field][next(iter(proofs[field]))] = 'sorry'
                with self.assertRaisesRegex(ValueError, 'unapproved'):
                    architecture.validate(self.model, proofs)

    def test_generated_composition_and_receipt_are_both_bound_to_exact_models(self):
        source, named = architecture._source(self.model, self.proofs)
        self.assertIn(b'have agpkderived', source)
        self.assertIn('composed:authorized-response-proof', named.values())
        self.assertIn('negative:authorized-response-proof', named.values())
        self.assertIn('total:authorized-response-proof:permitted', named.values())
        certificate = architecture.certificate(self.model, self.proofs)
        receipt = {**certificate, 'leanExecutableSha256': 'a' * 64,
                   'axioms': {key: [] for key in named.values()}}
        architecture.validate_receipt(self.model, self.proofs, receipt)
        receipt['axioms']['composed:authorized-response-proof'] = ['sorryAx']
        with self.assertRaisesRegex(ValueError, 'invalid axiom audit'):
            architecture.validate_receipt(self.model, self.proofs, receipt)
        receipt['axioms']['composed:authorized-response-proof'] = []
        self.model['assumptions'][0]['rationale'] += ' Clarified after issuance.'
        with self.assertRaisesRegex(ValueError, 'does not match the pinned model'):
            architecture.validate_receipt(self.model, self.proofs, receipt)

    def test_plan_cannot_relabel_a_lean_obligation(self):
        path, proof_path = ('knowledge/product-architecture/gateway-model.json',
                            'knowledge/product-architecture/gateway-proofs.json')
        indexed = {path: self.model, proof_path: self.proofs}
        checked = []

        def load(name, *, approved):
            checked.append((name, approved))
            return json.dumps(indexed[name]).encode()

        plan = {
            'product': 'protected-gateway', 'requirements': ['authorized-response'],
            'models': [{'obligation': 'authorized-response-obligation'}],
            'architecture': {'model': path, 'proofs': proof_path, 'topology': architecture.topology(self.model)},
        }
        product_plan._architecture_inputs(plan, load, {'authorized-response-obligation': 'authorized-response'})
        self.assertEqual(checked, [(path, True), (proof_path, False)])
        with self.assertRaisesRegex(ValueError, 'different approved requirement'):
            product_plan._architecture_inputs(plan, load, {'authorized-response-obligation': 'other-req'})

    def test_workflow_three_requires_a_version_three_plan(self):
        policy = {'workflow': 3, 'requiredChecks': ['test']}
        product_controls.check_policy({'version': 1, 'products': {'gateway': policy}})
        self.assertEqual(product_controls.minimum_record_version(policy), 3)
        product_controls.require_plan(policy, {'version': 3})
        with self.assertRaisesRegex(ValueError, 'Workflow 3'):
            product_controls.require_plan(policy, {'version': 2})

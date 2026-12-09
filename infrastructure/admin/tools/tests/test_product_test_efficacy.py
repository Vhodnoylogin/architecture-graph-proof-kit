"""Bind the executable test and its failing control to the approved Lean observation."""
from copy import deepcopy
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

TOOLS = Path(__file__).resolve()
sys.path[:0] = [str(TOOLS.parents[1]), str(TOOLS.parents[3] / 'deploy/tools')]
from product_workflow_selftest import counter_architecture
from product_test_run import execute_snapshot
import product_test_efficacy as efficacy


class TestEfficacy(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='agpk-test-efficacy-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.product = self.root / 'product'
        self.product.mkdir()
        self.fixture = SimpleNamespace(lean_binding=self.root / 'lean.json',
                                       env={'AGPK_HOST_STATE': str(self.root / 'host')},
                                       checked=lambda *args: 'Lean (version 4.29.1,')
        self.fixture.lean_binding.write_text(json.dumps({'path': 'fixture-lean', 'sha256': '0' * 64}),
                                                encoding='utf-8')
        previous = os.environ.get('AGPK_HOST_STATE')
        os.environ.update(self.fixture.env)
        if previous is None:
            self.addCleanup(os.environ.pop, 'AGPK_HOST_STATE', None)
        else:
            self.addCleanup(os.environ.__setitem__, 'AGPK_HOST_STATE', previous)
        reference = counter_architecture(self.fixture, self.root, self.root)
        self.topology = reference['topology']
        self.model = json.loads((self.root / reference['model']).read_bytes())
        self.spec = {
            'id': 'test-increment', 'locator': {'path': 'tests/test_counter.py', 'symbol': 'test_increment'},
            'functions': ['increment-function'], 'target': 'increment-req', 'obligation': 'increment-obligation',
            'efficacy': {'cases': [{'args': [0], 'expected': 1, 'violating': 0},
                                   {'args': [5], 'expected': 6, 'violating': 5}]},
        }
        source = self.product / 'counter.py'
        source.write_text('def increment(value):\n    return value + 1\n', encoding='utf-8')
        self.test = self.product / self.spec['locator']['path']
        self.test.parent.mkdir()
        self.test.write_text('from counter import increment\n\n'
                             'def test_increment():\n'
                             '    observed = increment(0)\n'
                             '    assert type(observed) is int and observed == 1\n'
                             '    observed = increment(5)\n'
                             '    assert type(observed) is int\n'
                             '    assert observed == 6\n', encoding='utf-8')
        self.git('init', '-q', '-b', 'main')
        self.git('add', '.')
        self.git('commit', '-qm', 'Record the efficacy fixture')
        self.checkout = import_module('product-gate').Checkout(self.product)
        self.commit = self.checkout.head()

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Efficacy Test',
                        '-c', 'user.email=efficacy@example.invalid', '-c', 'commit.gpgsign=false', *args],
                       check=True, capture_output=True, timeout=20)

    def proof_fixture(self):
        _, _, basis = efficacy._proof_basis(self.spec, self.topology, self.model)
        return {**basis, 'leanExecutableSha256': 'a' * 64}

    def test_runtime_faults_are_observed_at_each_exact_assertion_in_a_private_snapshot(self):
        proof = self.proof_fixture()
        execution, result = efficacy.run(self.checkout, self.commit, self.spec, self.topology, proof,
                                         self.root / 'runs', execute_snapshot=execute_snapshot)
        self.assertEqual(execution['exitCode'], 0)
        self.assertEqual(result['original']['exitCode'], 0)
        self.assertIs(result['original']['completed'], True)
        self.assertEqual([item['exitCode'] for item in result['controls']], [86, 86])
        binding = efficacy.bind(self.checkout, self.commit, self.spec, self.topology)
        self.assertEqual(binding['assertionLines'], [5, 8])
        self.assertEqual(efficacy.validate_run(self.spec, binding, proof, self.commit, result), result)
        self.assertEqual(efficacy.validate_run(self.spec, None, proof, self.commit, result), result)
        self.assertTrue(self.checkout.clean())
        self.assertFalse(list((self.root / 'runs').glob('*/source')))
        forged = deepcopy(result)
        forged['binding']['testSource']['sha256'] = 'b' * 64
        with self.assertRaisesRegex(ValueError, 'exact source binding'):
            efficacy.validate_run(self.spec, binding, proof, self.commit, forged)
        forged = deepcopy(result)
        forged['controls'][0]['assertionLine'] += 1
        with self.assertRaisesRegex(ValueError, 'exact committed test assertion'):
            efficacy.validate_run(self.spec, binding, proof, self.commit, forged)

    def test_green_but_vacuous_executable_is_rejected_by_the_exact_ast_gate(self):
        content = self.test.read_text(encoding='utf-8')
        self.test.write_text(content.replace('observed == 6', 'observed == observed'), encoding='utf-8')
        self.git('add', '.')
        staged = self.checkout.text('write-tree')
        with self.assertRaisesRegex(ValueError, 'exact test AST'):
            efficacy.bind(self.checkout, staged, self.spec, self.topology)
        efficacy.bind(self.checkout, self.commit, self.spec, self.topology)

    def test_equal_fault_and_stale_proof_are_rejected(self):
        proof = self.proof_fixture()
        efficacy.validate_proof(self.spec, self.topology, self.model, proof)
        modified = deepcopy(self.spec)
        modified['efficacy']['cases'][0]['violating'] = 1
        with self.assertRaisesRegex(ValueError, 'distinct compliant and faulty'):
            efficacy.validate(modified, self.topology)
        modified['efficacy']['cases'][0]['violating'] = 2
        with self.assertRaisesRegex(ValueError, 'pinned test and approved architecture model'):
            efficacy.validate_proof(modified, self.topology, self.model, proof)

    def test_other_failure_does_not_satisfy_a_negative_control(self):
        def wrong_exit(*args, **kwargs):
            result = execute_snapshot(*args, **kwargs)
            if kwargs.get('transform') is not None:
                path = Path(result['stdout'])
                path.write_bytes(b'Different failure\n')
            return result

        proof = self.proof_fixture()
        execution, result = efficacy.run(self.checkout, self.commit, self.spec, self.topology, proof,
                                         self.root / 'bad-controls', execute_snapshot=wrong_exit)
        self.assertEqual(result['original']['exitCode'], 0)
        self.assertEqual(execution['exitCode'], 1)
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(all(not item['assertionObserved'] for item in result['controls']))

    def test_process_exit_zero_before_the_final_assertion_is_not_a_pass(self):
        for expression in ('import sys; sys.exit(0)', 'import os; os._exit(0)'):
            with self.subTest(early_exit=expression):
                (self.product / 'counter.py').write_text(
                    'def increment(value):\n'
                    f'    if value == 5:\n        {expression}\n'
                    '    return value + 1\n', encoding='utf-8')
                self.git('add', 'counter.py')
                self.git('commit', '-qm', 'Interrupt the test before the second comparison')
                self.commit = self.checkout.head()
                execution, result = efficacy.run(
                    self.checkout, self.commit, self.spec, self.topology, self.proof_fixture(),
                    self.root / self.commit, execute_snapshot=execute_snapshot)
                self.assertNotEqual(execution['exitCode'], 0)
                self.assertIs(result['original']['completed'], False)
                self.assertEqual(result['status'], 'failed')
                self.assertTrue(all(item['assertionObserved'] for item in result['controls']))

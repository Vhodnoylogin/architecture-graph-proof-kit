"""Isolated W2 standard-runner guard tests; no live capability is enabled."""
from importlib.util import spec_from_file_location, module_from_spec
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextlib import ExitStack, nullcontext
from importlib import import_module

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import cycle_supervisor as supervisor
import experimental_w2_standard as route


class StandardFixtureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.journal = self.root / 'journal'; self.journal.mkdir()
        self.product = self.root / 'product'; self.product.mkdir()
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')}))

    def test_default_off_and_outside_fixture_refused(self):
        with patch.dict(os.environ, {'AGPK_W2_DISPOSABLE_FIXTURE': ''}):
            with self.assertRaisesRegex(ValueError, 'disabled'):
                route.require_fixture(self.journal, self.product)
        other = self.root / 'other'; other.mkdir()
        with patch.dict(os.environ, {'AGPK_W2_DISPOSABLE_FIXTURE': str(other)}):
            with self.assertRaisesRegex(ValueError, 'isolated temporary'):
                route.require_fixture(self.journal, self.product)

    def test_direct_cli_route_is_off_before_any_store_access(self):
        spec = spec_from_file_location('w2_standard_development', TOOLS / 'product-development.py')
        command = module_from_spec(spec); spec.loader.exec_module(command)
        args = SimpleNamespace(fixture_w2_plan='plan', product_checkout=self.product)
        with patch.dict(os.environ, {'AGPK_W2_DISPOSABLE_FIXTURE': ''}):
            with self.assertRaisesRegex(ValueError, 'disabled'):
                command.run_test(self.journal, 'demo', None, args)

    def test_acceptance_requires_own_session_test_event(self):
        supervisor.enable(self.journal, 'demo')
        supervisor.register(self.journal, 'demo', 'counter', self.product, 'a' * 40, True)
        target = supervisor._target(self.journal, 'demo', 'counter', self.product)
        with supervisor.database() as db:
            supervisor._record(db, target, 'coordinator', 'test', 'passed', 'a' * 40, 'b' * 64, None,
                               session_id='own')
        route.require_own_test(self.journal, 'demo', self.product, 'counter', 'own', 'a' * 40, 'b' * 64)
        for session, commit, evidence in [('other', 'a' * 40, 'b' * 64),
                                          ('own', 'c' * 40, 'b' * 64), ('own', 'a' * 40, 'd' * 64)]:
            with self.assertRaisesRegex(ValueError, 'exact passing test receipt'):
                route.require_own_test(self.journal, 'demo', self.product, 'counter', session, commit, evidence)

    def test_w4_and_arbitrary_argv_are_rejected_before_fixture_execution(self):
        spec = spec_from_file_location('w2_standard_development_negative', TOOLS / 'product-development.py')
        command = module_from_spec(spec); spec.loader.exec_module(command)
        gate = import_module('product-gate')
        store = SimpleNamespace(local=self.root / 'local', require_readable=lambda: None,
                                native=SimpleNamespace(graph_snapshot=lambda: ([], [])))
        args = SimpleNamespace(fixture_w2_plan='plan', product_checkout=self.product, argv=[],
                               evidence='knowledge/product-evidence/result.json', command='test',
                               product='counter', verified_plan=None, test_id=None)
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'AGPK_W2_DISPOSABLE_FIXTURE': str(self.root)}))
            stack.enter_context(patch.object(command, 'SaveLock', return_value=nullcontext()))
            stack.enter_context(patch.object(command.graph, 'validate', return_value={'counter': {}}))
            stack.enter_context(patch.object(command.development, 'product_id', return_value='counter'))
            stack.enter_context(patch.object(command, 'checkout_info', return_value={'commit': 'a' * 40}))
            stack.enter_context(patch.object(command.graph_cli, 'commit_sha', return_value='b' * 40))
            stack.enter_context(patch.object(gate, 'Checkout', return_value=SimpleNamespace(path=self.product)))
            policy = stack.enter_context(patch.object(gate, 'policy_at', return_value={'counter': {'workflow': 4}}))
            run = stack.enter_context(patch.object(route, 'prepare'))
            with self.assertRaisesRegex(ValueError, 'requires Workflow 2'):
                command.run_test(self.journal, 'demo', store, args)
            policy.return_value = {'counter': {'workflow': 2}}
            args.argv = ['python', '-c', 'print(1)']
            with self.assertRaisesRegex(ValueError, 'no supplied command'):
                command.run_test(self.journal, 'demo', store, args)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()

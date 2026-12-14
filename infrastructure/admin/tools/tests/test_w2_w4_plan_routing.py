"""A project-level W4 flag must not redirect other products' W2 plans."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import primary_model_plan
import experimental_session_admission as admission
import product_bootstrap as bootstrap


class PlanRoutingTests(unittest.TestCase):
    def test_enabled_primary_uses_only_the_addressed_saved_policy(self):
        gate = SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=Mock(return_value='a' * 40)),
                               policy_at=Mock(return_value={'w2': {'workflow': 2}, 'w4': {'workflow': 4}}),
                               required_checks=Mock())
        route = {'product': 'w4', 'checkout': bootstrap.supervisor._path('checkout')}
        with patch.object(primary_model_plan, 'enabled', return_value=True), patch.object(bootstrap, '_gate_for', return_value=gate), \
                patch.object(primary_model_plan, '_trusted_route', return_value=route), \
                patch.object(admission, 'enabled', side_effect=AssertionError('experimental edit must not be consulted')), \
                patch.object(primary_model_plan, '_task_path', return_value=SimpleNamespace(exists=lambda: True)), \
                patch.object(primary_model_plan, 'task') as task:
            self.assertFalse(bootstrap._primary_plan_applies('repo', 'project', 'w2', 'checkout', 'session', 'plan'))
            self.assertTrue(bootstrap._primary_plan_applies('repo', 'project', 'w4', 'checkout', 'session', 'plan'))
            gate.policy_at.assert_called_with('repo', 'project', 'a' * 40)
            task.assert_called_once_with('repo', 'project', 'session', 'w4', 'checkout', 'plan')

    def test_disabled_w4_does_not_read_policy(self):
        with patch.object(primary_model_plan, 'enabled', return_value=False), patch.object(bootstrap, '_gate_for') as gate:
            self.assertFalse(bootstrap._primary_plan_applies('repo', 'project', 'w2', 'checkout', 'session', 'plan'))
            gate.assert_not_called()

    def test_unknown_product_is_rejected(self):
        gate = SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=lambda *_: 'a' * 40), policy_at=lambda *_: {},
                               required_checks=Mock(side_effect=ValueError('unknown product')))
        with patch.object(primary_model_plan, 'enabled', return_value=True), patch.object(bootstrap, '_gate_for', return_value=gate):
            with self.assertRaisesRegex(ValueError, 'unknown product'):
                bootstrap._primary_plan_applies('repo', 'project', 'unknown', 'checkout', 'session', 'plan')

    def test_signed_w4_uses_normal_path_without_isolated_route(self):
        gate = SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=lambda *_: 'a' * 40),
                               policy_at=lambda *_: {'w4': {'workflow': 4}}, required_checks=Mock())
        with patch.object(primary_model_plan, 'enabled', return_value=True), patch.object(bootstrap, '_gate_for', return_value=gate), \
                patch.object(primary_model_plan, '_task_path', return_value=SimpleNamespace(exists=lambda: False, is_symlink=lambda: False)), \
                patch.object(primary_model_plan, 'task') as task:
            self.assertFalse(bootstrap._primary_plan_applies('repo', 'project', 'w4', 'checkout', 'session', 'plan'))
            task.assert_not_called()

    def test_mismatched_isolated_task_never_silently_falls_back(self):
        gate = SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=lambda *_: 'a' * 40),
                               policy_at=lambda *_: {'w4': {'workflow': 4}}, required_checks=Mock())
        route = {'product': 'w4', 'checkout': bootstrap.supervisor._path('checkout')}
        with patch.object(primary_model_plan, 'enabled', return_value=True), patch.object(bootstrap, '_gate_for', return_value=gate), \
                patch.object(primary_model_plan, '_trusted_route', return_value=route), \
                patch.object(primary_model_plan, '_task_path', return_value=SimpleNamespace(exists=lambda: True)), \
                patch.object(primary_model_plan, 'task', side_effect=ValueError('wrong task')):
            with self.assertRaisesRegex(ValueError, 'wrong task'):
                bootstrap._primary_plan_applies('repo', 'project', 'w4', 'checkout', 'session', 'plan')

    def test_signed_w4_in_isolation_without_primary_task_uses_normal_path(self):
        gate = SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=lambda *_: 'a' * 40),
                               policy_at=lambda *_: {'w4': {'workflow': 4}}, required_checks=Mock())
        route = {'product': 'w4', 'checkout': bootstrap.supervisor._path('checkout')}
        absent = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False)
        with patch.object(primary_model_plan, 'enabled', return_value=True), patch.object(bootstrap, '_gate_for', return_value=gate), \
                patch.object(primary_model_plan, '_trusted_route', return_value=route), \
                patch.object(primary_model_plan, '_task_path', return_value=absent), patch.object(primary_model_plan, 'task') as task:
            self.assertFalse(bootstrap._primary_plan_applies('repo', 'project', 'w4', 'checkout', 'session', 'plan'))
            task.assert_not_called()


if __name__ == '__main__':
    unittest.main()

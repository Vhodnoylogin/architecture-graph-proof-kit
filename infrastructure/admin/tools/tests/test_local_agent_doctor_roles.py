"""A resource shortage in one role must not hide the other role diagnostics."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / 'infrastructure/deploy/tools'
sys.path.insert(0, str(TOOLS))
import agent_runtime

spec = spec_from_file_location('local_agents_doctor_fixture', TOOLS / 'local-agents.py')
local_agents = module_from_spec(spec)
spec.loader.exec_module(local_agents)


class LocalAgentDoctorRolesTest(unittest.TestCase):
    def diagnose(self, unavailable=None):
        recipe = {'lean': {'version': '4.29.1'}}
        host = {'version': 1, 'bindings': {}}
        def binding(_recipe, _host, role):
            if unavailable == 'missing-' + role:
                raise ValueError('Missing machine binding for ' + role)
            return {'binding': role}
        def doctor(role):
            if unavailable == role:
                raise agent_runtime.RuntimeFailure('vramMiB requires 17500 MiB; 15250 MiB available',
                                                   code='insufficient-resources')
            return {'profile': role, 'resources': {'vramMiB': 20000}}
        lean = SimpleNamespace(stdout='Lean (version 4.29.1, fixture)')
        with patch.object(local_agents, 'read_object', side_effect=[recipe, host]), \
             patch.object(local_agents, 'portable_recipe', side_effect=lambda value: value), \
             patch.object(local_agents, 'role_binding', side_effect=binding), \
             patch.object(local_agents, 'checked_file', return_value=Path('lean')), \
             patch.object(local_agents, 'managed_run', return_value=lean), \
             patch.object(agent_runtime, 'doctor', side_effect=doctor):
            # Add the LEAN shape without touching any real local binding.
            host['lean'] = {'path': 'unused', 'sha256': 'unused'}
            return local_agents.doctor_report(Path('recipe'), Path('host'))

    def test_insufficient_critic_does_not_hide_ready_roles(self):
        result = self.diagnose('critic')
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['roles']['researcher']['profile'], 'researcher')
        self.assertEqual(result['roles']['developer']['profile'], 'developer')
        self.assertEqual(result['roles']['critic']['code'], 'insufficient-resources')
        self.assertIn('17500', result['roles']['critic']['detail'])

    def test_missing_binding_does_not_hide_other_roles(self):
        result = self.diagnose('missing-researcher')
        self.assertEqual(result['roles']['researcher']['status'], 'unavailable')
        self.assertEqual(result['roles']['developer']['profile'], 'developer')
        self.assertEqual(result['roles']['critic']['profile'], 'critic')

    def test_all_ready_preserves_success_format(self):
        result = self.diagnose()
        self.assertEqual(set(result), {'lean', 'roles'})
        self.assertEqual(set(result['roles']), set(local_agents.ROLES))

    def test_incomplete_cli_prints_report_and_exits_nonzero(self):
        out = io.StringIO()
        report = {'lean': 'fixture', 'roles': {'critic': {'status': 'unavailable'}}, 'status': 'incomplete'}
        with patch.object(local_agents, 'require_local_execution'), \
             patch.object(local_agents, 'doctor_report', return_value=report), redirect_stdout(out):
            result = local_agents.main(['doctor', '--host', 'fixture.json'])
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(out.getvalue()), report)


if __name__ == '__main__':
    unittest.main()

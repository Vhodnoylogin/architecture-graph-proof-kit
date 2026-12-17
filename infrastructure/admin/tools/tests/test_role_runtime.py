"""Independent dispatch checks. The callback records actual launch attempts."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from role_profiles import proposal
from role_runtime import execute, select


class RoleRuntime(unittest.TestCase):
    def setUp(self):
        self.doc = proposal('demo', ['indie'])
        self.doc['state'] = 'adopted'
        self.policy = self.doc['policy']
        self.pool = []
        for role, rule in self.policy['roles'].items():
            self.pool.append(dict(id=role, identity='instance-' + role, fits=True, cost=2,
                                  position=rule['positions'][0],
                                  capabilities=list(rule['capabilities'])))
        self.launch = Mock(return_value='observed')
        self.jobs = {'utility': 'run regression'}

    def candidate(self, role):
        return next(c for c in self.pool if c['id'] == role)

    def dispatch(self):
        return execute(self.doc, self.pool, self.jobs, self.launch)

    def test_small_host_prefers_cheaper_peer_even_when_listed_last(self):
        self.pool.append(dict(self.candidate('utility'), id='cheap', identity='other', cost=1))
        self.assertEqual(select(self.policy, self.pool)['allocation']['utility'], ['cheap'])

    def test_cheaper_peer_exceeding_capacity_is_skipped(self):
        self.pool.insert(0, dict(self.candidate('utility'), id='large', identity='other',
                                 cost=1, fits=False))
        self.assertEqual(select(self.policy, self.pool)['allocation']['utility'], ['utility'])

    def test_alias_cannot_supply_another_identity(self):
        self.pool.append(dict(self.candidate('critic'), id='alias'))
        with self.assertRaises(ValueError):
            select(self.policy, self.pool)

    def test_missing_profile_specific_capability(self):
        self.candidate('utility')['capabilities'].remove('regression-test')
        self.assertEqual(select(self.policy, self.pool)['missing'], {'utility': 1})

    def test_free_requires_explicit_delegation(self):
        with self.assertRaises(ValueError):
            select(self.policy, self.pool, required=['free'])

    def test_delegated_free_role_selected(self):
        result = select(self.policy, self.pool, required=['free'], delegate=True)
        self.assertEqual(result['allocation']['free'], ['free'])

    def test_delegation_without_request_leaves_free_idle(self):
        self.assertEqual(select(self.policy, self.pool, delegate=True)['allocation']['free'], [])

    def test_proposal_has_no_execution_authority(self):
        self.doc['state'] = 'proposed'
        with self.assertRaises(ValueError):
            self.dispatch()

    def test_stale_policy_digest_rejected(self):
        self.policy['roles']['critic']['minimum'] = 0
        with self.assertRaises(ValueError):
            self.dispatch()

    def test_unavailable_mandatory_role_blocks_other_jobs(self):
        self.candidate('critic')['fits'] = False
        self.dispatch()
        self.launch.assert_not_called()

    def test_requested_optional_role_becomes_required(self):
        self.jobs['verifier'] = 'check'
        self.candidate('verifier')['fits'] = False
        self.assertEqual(self.dispatch()['status'], 'blocked')

    def test_only_requested_job_launches(self):
        self.dispatch()
        self.launch.assert_called_once_with(self.candidate('utility'), 'utility', 'run regression')

    def test_successful_launch_completes(self):
        self.assertEqual(self.dispatch()['status'], 'complete')

    def test_failure_is_not_completion(self):
        self.launch.side_effect = OSError('interrupted')
        self.assertEqual(self.dispatch()['status'], 'failed')

    def test_each_position_can_receive_a_job(self):
        for role in self.policy['roles']:
            with self.subTest(role=role):
                self.launch.reset_mock()
                execute(self.doc, self.pool, {role: 'inspect'}, self.launch, delegate=True)
                self.launch.assert_called_once_with(self.candidate(role), role, 'inspect')

    def test_unfit_duplicate_cannot_redirect_job(self):
        self.pool.append(dict(self.candidate('utility'), identity='wrong', fits=False))
        with self.assertRaises(ValueError):
            self.dispatch()

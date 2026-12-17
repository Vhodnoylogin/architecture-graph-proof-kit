"""Independent controls for role requirements and capability-based assignments."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from role_profiles import assign, plan


PROFILES = ('everyday', 'indie', 'enterprise', 'shrapnel', 'creative', 'writer', 'management')
ROLES = {'brain', 'critic', 'routine', 'free', 'verifier', 'utility', 'graph', 'history'}


def candidate(policy, name, position, *roles):
    capabilities = {cap for role in roles for cap in policy['roles'][role]['capabilities']}
    return dict(id=name, position=position, capabilities=sorted(capabilities))


class RolePlans(unittest.TestCase):
    def test_catalog_profiles_resolve_the_role_vocabulary(self):
        for name in PROFILES:
            with self.subTest(name=name):
                self.assertEqual(set(plan([name])['roles']), ROLES)

    def test_writer_inherits_creative(self):
        self.assertIn('creative', plan(['writer'])['profiles'])

    def test_inherited_profile_occurs_once_in_sorted_output(self):
        chosen = plan(['writer', 'creative', 'enterprise'])['profiles']
        self.assertEqual(chosen, sorted(set(chosen)))

    def test_mandatory_singletons(self):
        for name in PROFILES:
            for role in ('brain', 'graph', 'history'):
                with self.subTest(name=name, role=role):
                    self.assertEqual(plan([name])['roles'][role]['minimum'], 1)

    def test_no_profile_requires_free_agents(self):
        for name in PROFILES:
            with self.subTest(name=name):
                self.assertEqual(plan([name])['roles']['free']['minimum'], 0)

    def test_enterprise_needs_two_critics(self):
        self.assertEqual(plan(['enterprise'])['roles']['critic']['minimum'], 2)

    def test_order_does_not_change_composition(self):
        self.assertEqual(plan(list(PROFILES)), plan(list(reversed(PROFILES))))

    def test_joint_minima_are_maxima_of_individual_minima(self):
        singles = [plan([name])['roles'] for name in PROFILES]
        combined = plan(list(PROFILES))['roles']
        for role in ROLES:
            with self.subTest(role=role):
                self.assertEqual(combined[role]['minimum'], max(s[role]['minimum'] for s in singles))

    def test_joint_capabilities_are_sorted_union(self):
        singles = [plan([name])['roles'] for name in PROFILES]
        combined = plan(list(PROFILES))['roles']
        for role in ROLES:
            with self.subTest(role=role):
                expected = sorted({cap for s in singles for cap in s[role]['capabilities']})
                self.assertEqual(combined[role]['capabilities'], expected)


class RoleAssignments(unittest.TestCase):
    def setUp(self):
        self.policy = plan(['enterprise'])

    def test_lead_can_fill_brain_in_partial_plan(self):
        lead = candidate(self.policy, 'lead', 'lead-model', 'brain')
        self.assertEqual(assign(self.policy, [lead])['brain'], ['lead'])

    def test_local_agent_can_fill_brain(self):
        local = candidate(self.policy, 'local', 'local-agent', 'brain')
        self.assertEqual(assign(self.policy, [local])['brain'], ['local'])

    def test_provider_cannot_be_brain_even_with_capabilities(self):
        agent = candidate(self.policy, 'provider', 'provider-agent', 'brain')
        self.assertFalse(assign(self.policy, [agent]).get('brain'))

    def test_missing_capability_excludes_candidate(self):
        lead = candidate(self.policy, 'lead', 'lead-model', 'brain')
        lead['capabilities'].pop()
        self.assertFalse(assign(self.policy, [lead]).get('brain'))

    def test_two_eligible_critics_fill_both_seats(self):
        lead = candidate(self.policy, 'lead', 'lead-model', 'brain')
        provider = candidate(self.policy, 'reviewer', 'provider-agent', 'critic')
        local = candidate(self.policy, 'other', 'local-agent', 'critic')
        result = assign(self.policy, [lead, provider, local])
        self.assertCountEqual(result['critic'], ['reviewer', 'other'])

    def test_dual_qualified_agent_cannot_review_own_work(self):
        local = candidate(self.policy, 'local', 'local-agent', 'brain', 'critic')
        result = assign(self.policy, [local])
        self.assertTrue(set(result.get('brain', [])).isdisjoint(result.get('critic', [])))

    def test_one_critic_cannot_count_twice(self):
        provider = candidate(self.policy, 'reviewer', 'provider-agent', 'critic')
        self.assertEqual(assign(self.policy, [provider])['critic'], ['reviewer'])

    def test_duplicate_id_at_distinct_positions_rejected(self):
        lead = candidate(self.policy, 'same', 'lead-model', 'brain')
        reviewer = candidate(self.policy, 'same', 'provider-agent', 'critic')
        with self.assertRaises(ValueError):
            assign(self.policy, [lead, reviewer])

    def test_eligible_free_agent_is_not_automatically_assigned(self):
        for position in ('local-agent', 'provider-agent'):
            with self.subTest(position=position):
                available = candidate(self.policy, 'unused', position, 'free')
                self.assertFalse(assign(self.policy, [available]).get('free'))

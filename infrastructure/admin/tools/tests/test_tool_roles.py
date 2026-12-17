"""Independent selection contracts for tool roles. No tools are launched here."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import tool_roles


class ToolSelection(unittest.TestCase):
    def setUp(self):
        self.role = dict(id='proof', capabilities=['logic'], formats=['lean4'])
        self.candidate = dict(profile='lean', capabilities=['logic'], formats=['lean4'],
                              source='https://example.org/tool', version='4.0',
                              reason='review', sha256='a' * 64)
        self.profile = dict(fits=True, sha256='a' * 64, passed=True)
        self.profiles = {'lean': self.profile}

    def choose(self):
        return tool_roles.choose(self.role, [self.candidate], self.profiles)

    def test_matching_probe_accepted(self):
        self.assertEqual(self.choose(), self.candidate)

    def test_candidates_follow_model_order(self):
        preferred = dict(self.candidate, profile='zeta', version='3.9', sha256='b' * 64)
        self.profiles['zeta'] = dict(self.profile, sha256='b' * 64)
        self.assertEqual(tool_roles.choose(self.role, [preferred, self.candidate], self.profiles),
                         preferred)

    def test_rejected_first_choice_does_not_hide_second(self):
        rejected = dict(self.candidate, profile='other')
        self.profiles['other'] = dict(self.profile, fits=False)
        self.assertEqual(tool_roles.choose(self.role, [rejected, self.candidate], self.profiles),
                         self.candidate)

    def test_no_candidates(self):
        self.assertIsNone(tool_roles.choose(self.role, [], self.profiles))

    def test_missing_machine_profile(self):
        self.profiles.clear()
        self.assertIsNone(self.choose())

    def test_wrong_format(self):
        self.candidate['formats'] = ['smt2']
        self.assertIsNone(self.choose())

    def test_partial_capability_coverage(self):
        self.role['capabilities'].append('induction')
        self.assertIsNone(self.choose())

    def test_stale_probe_digest(self):
        self.profile['sha256'] = 'b' * 64
        self.assertIsNone(self.choose())

    def test_failed_probe(self):
        self.profile['passed'] = False
        self.assertIsNone(self.choose())

    def test_insufficient_resources(self):
        self.profile['fits'] = False
        self.assertIsNone(self.choose())

    def test_missing_source(self):
        del self.candidate['source']
        self.assertIsNone(self.choose())

    def test_missing_reason(self):
        del self.candidate['reason']
        self.assertIsNone(self.choose())

    def test_whitespace_reason(self):
        self.candidate['reason'] = '   '
        self.assertIsNone(self.choose())

    def test_missing_profile_key_does_not_hide_valid_fallback(self):
        incomplete = self.candidate.copy()
        del incomplete['profile']
        self.assertEqual(tool_roles.choose(self.role, [incomplete, self.candidate], self.profiles),
                         self.candidate)

"""The monitor reports incomplete work without granting execution or approval."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import cycle_supervisor as monitor


class ObservedOrderTests(unittest.TestCase):
    def setUp(self):
        self.base, self.head, self.tree = 'a' * 40, 'b' * 40, 'c' * 40
        self.events = []
        for step in ('start', 'plan', 'commit-gate', 'test', 'graph', 'saved'):
            self.record(step)

    def record(self, step, outcome='passed'):
        revision = self.base if step in ('start', 'plan', 'commit-gate') else self.head
        self.events.append({'step': step, 'outcome': outcome, 'revision': revision,
                            'actor': 'coordinator', 'run': None,
                            'evidence': self.tree if step == 'commit-gate' else None})

    def findings(self, required=1):
        target = {'initial': self.base, 'required_test': required}
        snapshot = {'head': self.head, 'hooksPresent': True, 'dirty': False,
                    'commits': [[self.head, self.tree, self.base]]}
        return {item['code'] for item in monitor.evaluate(target, snapshot, self.events)}

    def test_unordered_or_incomplete_observations_cannot_confirm_work(self):
        self.assertFalse(self.findings())
        self.events.reverse()
        self.assertEqual(self.findings(), {'commit-without-observed-gate', 'graph-not-confirmed-saved',
                                          'graph-before-test'})
        for step in ('plan', 'commit-gate', 'graph', 'saved'):
            self.record(step)
        self.assertFalse(self.findings())

    def test_reruns_have_current_status_without_invalidating_an_observed_sequence(self):
        self.record('test', 'failed')
        self.assertEqual(self.findings(), {'implementation-test-pending'})
        self.record('test')
        self.assertFalse(self.findings())
        self.record('test-efficacy')
        self.record('primary-critic')
        self.assertFalse(self.findings(2))
        for step, finding in (('test-efficacy', 'test-efficacy-pending'),
                              ('primary-critic', 'primary-review-pending')):
            self.record(step, 'failed')
            self.assertEqual(self.findings(2), {finding})
            self.record(step)
            self.assertFalse(self.findings(2))

    def test_optional_steps_and_pending_acceptance(self):
        del self.events[3]
        self.assertFalse(self.findings(0))
        for outcome in ('blocked', 'running', 'pending', 'failed'):
            self.record('acceptance', outcome)
            self.assertEqual(self.findings(0), {'product-acceptance-incomplete'})
        self.record('acceptance', 'not-applicable')
        self.assertFalse(self.findings(0))
        self.record('acceptance')
        self.assertFalse(self.findings(0))

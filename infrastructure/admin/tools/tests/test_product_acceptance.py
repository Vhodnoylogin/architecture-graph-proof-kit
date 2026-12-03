"""Verify that exact implementation tests and application scenarios stay distinct."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))

import product_acceptance as acceptance


COMMIT = '1' * 40
DIGEST = '2' * 64
RECEIPT_PATH = 'knowledge/test-execution.json'


class ProductAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.execution = {'commit': COMMIT, 'command': ['python', '-m', 'unittest'],
                          'exitCode': 0, 'receipt': RECEIPT_PATH}
        self.check = {'method': 'test', 'outcome': 'passed', 'execution': self.execution,
                      'evidence': [RECEIPT_PATH], 'evidenceSha256': {RECEIPT_PATH: DIGEST}}
        self.performed = {'status': 'passed', 'reason': 'All observed values met the expected conditions.',
                          'commit': COMMIT, 'scenario': 'Default installation and clean startup',
                          'criteria': ['Readiness is reported and the default fixture can be opened.'],
                          'artifactSha256': DIGEST,
                          'environment': {'profile': 'dedicated development profile', 'engine': '2.0.0'},
                          'authority': 'Owner-approved isolated startup, example 42',
                          'evidence': {'knowledge/startup-report.json': DIGEST}}
        self.record = {'version': 3, 'commit': COMMIT, 'checks': [self.check],
                       'productAcceptance': self.performed}

    def test_passed_implementation_and_application(self):
        acceptance.validate(self.record, delivery=True)
        self.assertEqual(acceptance.evidence(self.record), self.performed['evidence'])

    def test_unrun_dispositions_need_a_reason_and_no_execution_data(self):
        for status in ('not-applicable', 'pending'):
            with self.subTest(status=status):
                self.record['productAcceptance'] = {'status': status, 'reason': 'Launch is currently unavailable.'}
                acceptance.validate(self.record)
                self.assertEqual(acceptance.evidence(self.record), {})
                self.record['productAcceptance']['commit'] = COMMIT
                with self.assertRaisesRegex(ValueError, 'only its status and reason'):
                    acceptance.validate(self.record)
                self.record['productAcceptance'] = {'status': status, 'reason': ' '}
                with self.assertRaisesRegex(ValueError, 'status and its reason'):
                    acceptance.validate(self.record)

    def test_failed_or_pending_acceptance_does_not_qualify_delivery(self):
        for scenario in ({**self.performed, 'status': 'failed'},
                         {'status': 'pending', 'reason': 'Waiting for the test installation.'}):
            with self.subTest(status=scenario['status']):
                self.record['productAcceptance'] = scenario
                acceptance.validate(self.record)
                with self.assertRaisesRegex(ValueError, 'before finalizing or delivering'):
                    acceptance.validate(self.record, delivery=True)
        self.record['productAcceptance'] = {'status': 'not-applicable', 'reason': 'Gameplay is outside this change.'}
        acceptance.validate(self.record, delivery=True)
        self.record['productAcceptance'] = {'status': 'blocked', 'reason': 'The owner prohibited gameplay.'}
        with self.assertRaisesRegex(ValueError, 'hashed restriction evidence'):
            acceptance.validate(self.record, delivery=True)
        self.record['productAcceptance'].update(authority=self.performed['authority'],
                                                evidence=self.performed['evidence'])
        acceptance.validate(self.record, delivery=True)

    def test_actual_acceptance_has_exact_pins_criteria_and_authority(self):
        changes = {'commit': '9' * 40, 'criteria': [' '], 'artifactSha256': '9' * 40,
                   'authority': '', 'evidence': {'knowledge/../report.txt': DIGEST}, 'environment': {}}
        for field, value in changes.items():
            with self.subTest(field=field):
                self.record['productAcceptance'] = {**self.performed, field: value}
                with self.assertRaises(ValueError):
                    acceptance.validate(self.record)

    def test_numeric_process_result_exact_source_and_receipt_are_mandatory(self):
        changes = {'commit': '9' * 40, 'command': 'python -m unittest', 'exitCode': True,
                   'receipt': 'knowledge/wrong-run.json'}
        for field, value in changes.items():
            with self.subTest(field=field):
                record = deepcopy(self.record)
                record['checks'][0]['execution'][field] = value
                with self.assertRaises(ValueError):
                    acceptance.validate(record)
        self.execution['exitCode'] = 1
        with self.assertRaisesRegex(ValueError, 'outcome differs'):
            acceptance.validate(self.record)
        self.check['outcome'] = 'failed'
        with self.assertRaisesRegex(ValueError, 'requires a passing implementation test'):
            acceptance.validate(self.record)

    def test_hashing_an_unrelated_runner_result_cannot_bind_it(self):
        receipt = {'version': 1, 'commit': COMMIT, 'command': self.execution['command'], 'exitCode': 0,
                   'stdoutSha256': DIGEST, 'stderrSha256': DIGEST}
        acceptance.validate_test_receipt(self.check, receipt)
        corruptions = {'version': True, 'commit': '9' * 40, 'command': ['python', '-V'], 'exitCode': False,
                       'stdoutSha256': '', 'stderrSha256': '9' * 40}
        for field, value in corruptions.items():
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'runner receipt differs'):
                    acceptance.validate_test_receipt(self.check, {**receipt, field: value})

    def test_plan_declares_scenario_or_explains_inapplicability(self):
        required = {'status': 'required', 'scenario': 'Startup', 'criteria': ['Readiness is reported.']}
        irrelevant = {'status': 'not-applicable', 'reason': 'Update internal contributor notes.'}
        acceptance.validate_plan(required)
        acceptance.validate_plan(irrelevant)
        for invalid in ({**required, 'criteria': []}, {'status': 'not-applicable'},
                        {**required, 'status': 'blocked'}, {**irrelevant, 'scenario': 'Startup'}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    acceptance.validate_plan(invalid)

    def test_required_scenario_accepts_distinct_results_but_cannot_disappear(self):
        planned = {'status': 'required', 'scenario': self.performed['scenario'],
                   'criteria': self.performed['criteria']}
        plan = {'productAcceptance': planned}
        acceptance.check_plan(plan, self.record)
        self.record['productAcceptance'] = {**self.performed, 'status': 'failed'}
        acceptance.check_plan(plan, self.record)
        for status in ('blocked', 'pending'):
            with self.subTest(status=status):
                self.record['productAcceptance'] = {'status': status, 'reason': 'Dedicated profile unavailable.'}
                acceptance.check_plan(plan, self.record)
        self.record['productAcceptance'] = {'status': 'not-applicable', 'reason': 'Dedicated profile unavailable.'}
        with self.assertRaisesRegex(ValueError, 'required product acceptance'):
            acceptance.check_plan(plan, self.record)
        for field, value in (('scenario', 'Open preferences'), ('criteria', ['Process started.'])):
            with self.subTest(field=field):
                self.record['productAcceptance'] = {**self.performed, field: value}
                with self.assertRaisesRegex(ValueError, 'planned scenario and criteria'):
                    acceptance.check_plan(plan, self.record)

    def test_planned_inapplicability_keeps_its_original_reason(self):
        disposition = {'status': 'not-applicable', 'reason': 'Update contributor notes.'}
        plan = {'productAcceptance': disposition}
        self.record['productAcceptance'] = disposition.copy()
        acceptance.check_plan(plan, self.record)
        for outcome in (self.performed, {**disposition, 'reason': 'The test environment was busy.'}):
            with self.subTest(outcome=outcome):
                self.record['productAcceptance'] = outcome
                with self.assertRaisesRegex(ValueError, 'planned not-applicable disposition and reason'):
                    acceptance.check_plan(plan, self.record)


if __name__ == '__main__':
    unittest.main()

"""Contract tests for request -> review -> implementation specification."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from product_description import digest, evaluate


def document():
    cases = [
        ('typical', '3 seats cost 30', 'total ignores quantity'),
        ('boundary', '1 seat costs 10', 'minimum excluded'),
        ('error', 'reject noninteger without billing', 'truncate fractional input'),
        ('negative', 'reject zero without billing', 'allow empty order'),
    ]
    return dict(
        project='sample', product='billing', task='seats', base='a' * 40,
        request='Bill ten units per seat for a positive integer seat count.',
        interpretation='Reject invalid counts before billing.',
        concept='Seat pricing', bounds='Single order without discounts',
        kind='code', author='planner', assumptions=['No taxes'], questions=[],
        requirements={'price': 'Bill 10 per seat only for positive integer counts.'},
        decisions={'validation': 'Validate before charging.'},
        dependencies={'ledger': 'b' * 40}, backlog=['price'], bugs=[],
        plan=dict(goal='Charge per seat', initial='Flat fee', changes='Add seat pricing',
                  steps=['Validate count', 'Compute amount'], outputs='Invoice',
                  criteria='Exact integer amount or no charge', limits='One currency',
                  paths=['src/billing.py'], impact='Link pricing function to price'),
        tests=[dict(id='price-' + case, requirement='price', case=case,
                    oracle=oracle, fault=fault, expected={'typical':'30','boundary':'10','negative':'reject','error':'reject'}[case]) for case, oracle, fault in cases],
        checks={'critic': 'Check interpretation and oracle against the request',
                'formal': 'Show nonpositive inputs cannot be billed'},
        budget=4)


def reviews(doc):
    return [dict(check=name, inputs=digest(doc), status='passed', actor=actor,
                 reason=reason, findings=[], questions=[])
            for name, actor, reason in [
                ('critic', 'reviewer', 'The cases reflect the pricing rule.'),
                ('formal', 'solver', 'No nonpositive charge input is reachable.')]]


class Specification(unittest.TestCase):
    def setUp(self):
        self.doc = document()
        self.good = reviews(self.doc)

    def test_complete_review(self):
        self.assertEqual(evaluate(self.doc, self.good)['status'], 'checked')

    def test_generates_specification(self):
        self.assertTrue(evaluate(self.doc, self.good)['spec'])

    def test_publishes_graph(self):
        self.assertTrue(evaluate(self.doc, self.good)['graph'])

    def test_order_of_object_keys_irrelevant(self):
        self.assertEqual(digest(self.doc), digest(dict(reversed(list(self.doc.items())))))

    def test_recorded_skip_permits_limited_work(self):
        self.good[1].update(status='skipped', reason='Solver unavailable')
        self.assertEqual(evaluate(self.doc, self.good)['status'], 'limited')

    def test_limited_work_has_specification(self):
        self.good[0].update(status='skipped', reason='Reviewer offline')
        self.assertTrue(evaluate(self.doc, self.good)['spec'])

    def both_missing(self):
        return [dict(row, status='skipped', reason='Unavailable on this host')
                for row in self.good]

    def test_partial_recovery_retains_other_check(self):
        result = evaluate(self.doc, self.both_missing() + self.good[:1])
        self.assertEqual([item['check'] for item in result['limitations']], ['formal'])

    def test_full_recovery_after_serialization(self):
        import json
        old = json.loads(json.dumps(self.both_missing()))
        self.assertEqual(evaluate(self.doc, old + self.good)['status'], 'checked')

    def test_counterexample_cannot_be_downgraded_to_absence(self):
        bad = dict(self.good[1], status='counterexample', reason='Zero seats billed')
        history = [self.good[0], bad, self.both_missing()[1]]
        self.assertEqual(evaluate(self.doc, history)['status'], 'blocked')

    def test_vote_cannot_override_failure(self):
        self.good[1].update(status='failed', reason='Negative price reachable')
        self.assertIsNone(evaluate(self.doc, self.good)['spec'])

    def test_changed_dependency_invalidates_reviews(self):
        self.doc['dependencies']['ledger'] = 'c' * 40
        self.reject(self.good)

    def test_changed_oracle_invalidates_reviews(self):
        self.doc['tests'][0]['oracle'] = '3 seats cost 3'
        self.reject(self.good)

    def reject(self, history=None):
        try:
            result = evaluate(self.doc, reviews(self.doc) if history is None else history)
        except ValueError:
            return
        self.assertEqual(result['status'], 'blocked')

    def test_self_critique_is_not_independent(self):
        self.good[0]['actor'] = self.doc['author']
        self.reject(self.good)

    def test_dangling_requirement(self):
        self.doc['tests'][0]['requirement'] = 'unknown'
        self.reject()

    def test_duplicate_test_identity(self):
        self.doc['tests'].append(deepcopy(self.doc['tests'][0]))
        self.reject()

    def test_empty_oracle(self):
        self.doc['tests'][0]['oracle'] = '  '
        self.reject()

    def test_unresolved_request(self):
        self.doc['questions'].append('Should zero seats still incur a fee?')
        self.reject()

    def test_budget_exhaustion_does_not_resolve_dispute(self):
        self.doc['budget'] = 1
        history = reviews(self.doc)
        history[0].update(status='unknown', questions=['Is the charge per month?'])
        self.reject(history)

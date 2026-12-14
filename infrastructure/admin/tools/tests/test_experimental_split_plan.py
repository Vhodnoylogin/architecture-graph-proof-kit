"""Disabled split replay must recheck state after a potentially slow proof."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import experimental_split_plan as split


class SplitReplayTests(unittest.TestCase):
    def test_changed_inputs_during_proof_fail_after_the_solver(self):
        fields = {'version': 1, 'inputs': {'experimentalSplit': {'promptGeneration': {'rowid': 1}}}}
        changed = {'version': 1, 'inputs': {'experimentalSplit': {'promptGeneration': {'rowid': 2}}}}
        prepared = (fields, [], ({}, {}), None, [])
        later = (changed, [], ({}, {}), None, [])
        receipt = {**fields, 'checks': [], 'architecture': {}, 'testProofs': {}}
        plan = {'tests': [], 'architecture': {'topology': {}}}
        with (patch.object(split, 'prepare', side_effect=[prepared, later]) as prepare,
              patch.object(split.product_architecture, 'validate_receipt'),
              patch.object(split.product_plan, 'read_plan', return_value=plan),
              patch.object(split.product_plan, 'verify_test_proofs'),
              patch.object(split.product_plan, '_prove', return_value=[]) as proof):
            with self.assertRaisesRegex(ValueError, 'changed during proof replay'):
                split.check(REPO, 'demo', receipt, plan_id='example')
        self.assertEqual(prepare.call_count, 2)
        proof.assert_called_once()


if __name__ == '__main__':
    unittest.main()

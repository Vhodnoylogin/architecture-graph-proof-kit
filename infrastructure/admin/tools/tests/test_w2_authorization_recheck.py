"""Focused checks for a disabled fixture's authorization revalidation."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import product_test_run as runner


class AuthorizationRecheckTests(unittest.TestCase):
    def exercise(self, fail_at=None):
        calls = []

        def check():
            calls.append('authorization')
            if calls.count('authorization') == fail_at:
                raise ValueError('plan changed')

        def managed(*args, prelaunch, **kwargs):
            prelaunch()
            calls.append('effect')
            return SimpleNamespace(returncode=0, resource_ticket='fixture')

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = SimpleNamespace(path=root / 'product', text=lambda *args: '')
            checkout.path.mkdir()
            receipt = root / 'receipt.json'
            with patch.object(runner, '_stable', return_value=True), \
                    patch.object(runner, '_snapshot', return_value={}), \
                    patch.object(runner, 'managed_run', side_effect=managed):
                kwargs = dict(checkout=checkout, command=['fixture'], receipt_path=receipt,
                              logs_root=root / 'logs', project_id='demo', product='demo',
                              expected_commit='a' * 40, verify_authorization=check)
                if fail_at:
                    with self.assertRaisesRegex(ValueError, 'plan changed'):
                        runner.run(**kwargs)
                    self.assertFalse(receipt.exists())
                    self.assertFalse(any((root / 'logs').glob('*/runner.json')))
                else:
                    result = runner.run(**kwargs)
                    self.assertEqual(result['receipt']['exitCode'], 0)
                    self.assertTrue(receipt.is_file())
        return calls

    def test_validated_before_effect_and_before_receipt(self):
        self.assertEqual(self.exercise(), ['authorization', 'effect', 'authorization'])

    def test_changed_plan_while_queued_never_runs(self):
        self.assertEqual(self.exercise(fail_at=1), ['authorization'])

    def test_changed_plan_after_effect_never_issues_success_receipt(self):
        self.assertEqual(self.exercise(fail_at=2), ['authorization', 'effect', 'authorization'])


if __name__ == '__main__':
    unittest.main()

"""Product test receipts identify the exact clean source and raw outputs."""
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
from product_test_run import run


class ProductTestRunTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.product = self.root / 'product with spaces'
        self.product.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.source = self.product / 'src.txt'
        self.source.write_bytes(b'baseline\n')
        self.git('add', 'src.txt')
        self.git('commit', '-qm', 'baseline')
        self.checkout = import_module('product-gate').Checkout(self.product)
        self.receipt = self.root / 'journal' / 'knowledge' / 'test.json'
        self.logs = self.root / 'local' / 'logs'

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Runner Test',
                        '-c', 'user.email=runner@example.invalid', '-c', 'commit.gpgsign=false',
                        '-c', 'core.autocrlf=false', *args], capture_output=True, check=True, timeout=20)

    def test_records_exact_source_exit_code_and_raw_byte_digests(self):
        for exit_code in (0, 9):
            receipt = self.receipt.with_name(f'run-{exit_code}.json')
            command = [sys.executable, '-c',
                       'import sys; sys.stdout.buffer.write(b"out\\n"); '
                       'sys.stderr.buffer.write(b"err\\n"); sys.exit(int(sys.argv[1]))', str(exit_code)]
            result = run(self.checkout, command, receipt, self.logs)
            expected = {'version': 1, 'commit': self.checkout.head(), 'command': command,
                        'exitCode': exit_code, 'stdoutSha256': sha256(b'out\n').hexdigest(),
                        'stderrSha256': sha256(b'err\n').hexdigest()}
            self.assertEqual(result['receipt'], expected)
            self.assertEqual(json.loads(receipt.read_bytes()), expected)
            self.assertEqual(Path(result['stdout']).read_bytes(), b'out\n')
            self.assertEqual(Path(result['stderr']).read_bytes(), b'err\n')
            self.assertTrue(Path(result['stdout']).is_relative_to(self.logs))
        self.assertEqual(len(list(self.logs.iterdir())), 2)

    def test_refuses_dirty_source_and_preserves_existing_receipt(self):
        self.source.write_bytes(b'dirty\n')
        command = [sys.executable, '-c', 'raise AssertionError("must not run")']
        with self.assertRaisesRegex(ValueError, 'exact clean'):
            run(self.checkout, command, self.receipt, self.logs)
        self.assertFalse(self.logs.exists())
        self.source.write_bytes(b'baseline\n')
        self.receipt.parent.mkdir(parents=True)
        self.receipt.write_bytes(b'earlier evidence')
        with self.assertRaises(FileExistsError):
            run(self.checkout, command, self.receipt, self.logs)
        self.assertEqual(self.receipt.read_bytes(), b'earlier evidence')
        self.assertFalse(self.logs.exists())

    def test_preserves_logs_but_refuses_receipt_if_command_changes_checkout(self):
        command = [sys.executable, '-c',
                   'from pathlib import Path; Path("src.txt").write_bytes(b"different\\n"); print("ran")']
        with self.assertRaisesRegex(ValueError, 'changed during the test'):
            run(self.checkout, command, self.receipt, self.logs)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(next(self.logs.glob('*/stdout.log')).read_bytes().strip(), b'ran')

    def test_refuses_dirty_tracked_paths_hidden_from_git_status(self):
        command = [sys.executable, '-c', 'raise AssertionError("must not run")']
        for flag in ('assume-unchanged', 'skip-worktree'):
            with self.subTest(flag=flag):
                self.git('update-index', f'--{flag}', 'src.txt')
                self.source.write_bytes(b'hidden edits\n')
                self.assertTrue(self.checkout.clean())
                with self.assertRaisesRegex(ValueError, 'without hidden tracked paths'):
                    run(self.checkout, command, self.receipt, self.logs)
                self.source.write_bytes(b'baseline\n')
                self.git('update-index', f'--no-{flag}', 'src.txt')
        self.assertFalse(self.logs.exists())

    def test_expired_test_preserves_logs_without_a_receipt(self):
        command = [sys.executable, '-c', 'import time; print("started", flush=True); time.sleep(30)']
        with self.assertRaisesRegex(ValueError, 'exceeded 1 seconds'):
            run(self.checkout, command, self.receipt, self.logs, timeout=1)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(next(self.logs.glob('*/stdout.log')).read_bytes().strip(), b'started')

    def test_refuses_to_launch_tests_in_a_hosted_session(self):
        for flag in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
            with self.subTest(flag=flag), patch.dict(os.environ, {flag: 'true'}):
                with self.assertRaisesRegex(ValueError, 'Hosted environment'):
                    run(self.checkout, [sys.executable, '-c', 'print("must not run")'], self.receipt, self.logs)
        self.assertFalse(self.logs.exists())


if __name__ == '__main__':
    unittest.main()

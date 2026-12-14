"""Product test receipts identify the exact clean source and raw outputs."""
from contextlib import ExitStack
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
from product_test_run import managed_run, run, verify_local_receipt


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
        result = subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Runner Test',
                        '-c', 'user.email=runner@example.invalid', '-c', 'commit.gpgsign=false',
                        '-c', 'core.autocrlf=false', *args], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

    def test_records_exact_source_exit_code_and_raw_byte_digests(self):
        for exit_code in (0, 9):
            receipt = self.receipt.with_name(f'run-{exit_code}.json')
            command = [sys.executable, '-c',
                       'import sys; sys.stdout.buffer.write(b"out\\n"); '
                       'sys.stderr.buffer.write(b"err\\n"); sys.exit(int(sys.argv[1]))', str(exit_code)]
            result = run(self.checkout, command, receipt, self.logs)
            expected = {'version': 2, 'commit': self.checkout.head(), 'command': command,
                        'exitCode': exit_code, 'stdoutSha256': sha256(b'out\n').hexdigest(),
                        'stderrSha256': sha256(b'err\n').hexdigest(), 'project': None, 'product': None,
                        'run': result['receipt']['run'], 'stage': 'test', 'afterTests': {}}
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

    def test_deep_log_directory_does_not_lengthen_the_transient_test_tree(self):
        relative = Path('src/test/resources') / ('product-data-' + 'a' * 124 + '.yaml')
        source = self.product / relative
        source.parent.mkdir(parents=True)
        source.write_bytes(b'content from the long committed path\n')
        self.git('add', relative.as_posix())
        self.git('commit', '-qm', 'Record the long test input path')
        logs = self.logs / ('project-journal-' + 'x' * 65) / 'product-test-logs'
        old_source = logs / ('0' * 32) / 'source' / relative
        self.assertGreater(len(str(old_source)), 259)
        command = [sys.executable, '-c',
                   'from pathlib import Path; import os, sys; '
                   'sys.stdout.buffer.write(os.fsencode(Path.cwd()) + b"\\n" + Path(sys.argv[1]).read_bytes())',
                   relative.as_posix()]

        deep_temp = self.root / ('configured-temp-' + 't' * 100)
        deep_temp.mkdir()
        with ExitStack() as mocks:
            if os.name == 'nt':
                short_profile = self.root / 'short-profile'
                (short_profile / 'Temp').mkdir(parents=True)
                get_environment = os.environ.get

                def profile_environment(key, default=None):
                    return str(short_profile) if key == 'LOCALAPPDATA' else get_environment(key, default)

                mocks.enter_context(patch.object(os.environ, 'get', side_effect=profile_environment))
                mocks.enter_context(patch('product_test_run.tempfile.gettempdir', return_value=str(deep_temp)))
            result = run(self.checkout, command, self.receipt, logs)

        self.assertEqual(result['receipt']['exitCode'], 0)
        lines = Path(result['stdout']).read_bytes().splitlines()
        self.assertEqual(lines[1], b'content from the long committed path')
        snapshot = Path(os.fsdecode(lines[0]))
        self.assertFalse(snapshot.is_relative_to(logs))
        self.assertFalse(snapshot.is_relative_to(deep_temp))
        self.assertFalse(snapshot.exists())
        self.assertTrue(Path(result['stdout']).is_relative_to(logs))
        self.assertEqual(verify_local_receipt(logs, self.receipt.read_bytes(), stage='test', project=None, product=None),
                         result['receipt'])

    def test_preserves_logs_but_refuses_receipt_if_command_changes_checkout(self):
        command = [sys.executable, '-c',
                   'from pathlib import Path; Path("src.txt").write_bytes(b"different\\n"); print("ran")']
        with self.assertRaisesRegex(ValueError, 'changed during the test'):
            run(self.checkout, command, self.receipt, self.logs)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(next(self.logs.glob('*/stdout.log')).read_bytes().strip(), b'ran')

    def test_transient_edit_in_the_working_checkout_is_not_a_test_input(self):
        def race(*args, prelaunch, **options):
            def mutate_after_check():
                prelaunch()
                self.source.write_bytes(b'transient\n')

            try:
                return managed_run(*args, prelaunch=mutate_after_check, **options)
            finally:
                self.source.write_bytes(b'baseline\n')

        command = [sys.executable, '-c', 'from pathlib import Path; print(Path("src.txt").read_text().strip())']
        with patch('product_test_run.managed_run', side_effect=race):
            result = run(self.checkout, command, self.receipt, self.logs, project_id='fixture', product='counter')
        self.assertEqual(Path(result['stdout']).read_bytes().strip(), b'baseline')
        raw = self.receipt.read_bytes()
        self.assertEqual(verify_local_receipt(self.logs, raw, stage='test', project='fixture', product='counter'),
                         result['receipt'])
        with self.assertRaisesRegex(ValueError, 'not issued'):
            verify_local_receipt(self.logs, raw + b'\n', stage='test', project='fixture', product='counter')
        with self.assertRaisesRegex(ValueError, 'managed acceptance'):
            verify_local_receipt(self.logs, raw, stage='acceptance', project='fixture', product='counter')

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
        command = [sys.executable, '-c',
                   'from pathlib import Path; import time; print(Path.cwd(), flush=True); time.sleep(30)']
        with self.assertRaisesRegex(ValueError, 'exceeded 1 seconds'):
            run(self.checkout, command, self.receipt, self.logs, timeout=1)
        self.assertFalse(self.receipt.exists())
        snapshot = Path(os.fsdecode(next(self.logs.glob('*/stdout.log')).read_bytes().strip()))
        self.assertTrue(snapshot.is_absolute())
        self.assertFalse(snapshot.exists())

    def test_refuses_to_launch_tests_in_a_hosted_session(self):
        for flag in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
            old = os.environ.get(flag)
            try:
                os.environ[flag] = 'true'
                with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, 'Hosted environment'):
                    run(self.checkout, [sys.executable, '-c', 'print("must not run")'], self.receipt, self.logs)
            finally:
                if old is None:
                    os.environ.pop(flag, None)
                else:
                    os.environ[flag] = old
        self.assertFalse(self.logs.exists())


if __name__ == '__main__':
    unittest.main()

"""No external tools, process execution, transport, or live route."""
from hashlib import sha256
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import experimental_w2_procedures as procedures


class Checkout:
    def __init__(self):
        self.blobs = {'test_alpha.py': b'first', 'test_beta.py': b'second'}

    def run(self, *args):
        from types import SimpleNamespace
        assert args[:2] == ('cat-file', 'blob')
        commit, path = args[2].split(':', 1)
        assert commit == 'a' * 40
        return SimpleNamespace(stdout=self.blobs[path])


class ProceduresTests(unittest.TestCase):
    def setUp(self):
        self.checkout = Checkout()
        self.spec = {'version': 1, 'kind': 'python-unittest', 'modules': ['test_alpha', 'test_beta'],
                     'product': 'demo', 'stage': 'test',
                     'runnerPins': {name: sha256(blob).hexdigest() for name, blob in self.checkout.blobs.items()}}

    def procedure(self, spec, checkout=None, commit='a' * 40):
        return procedures.python_unittest(spec, checkout or self.checkout, commit, product='demo', stage='test')

    def test_owner_describes_tests_without_registry_changes(self):
        command = self.procedure(self.spec)
        self.assertEqual(command[-2:], ['test_alpha', 'test_beta'])
        self.assertEqual(command[:4], [sys.executable, '-I', '-B', '-c'])

    def test_fixed_runner_executes_selected_module(self):
        with tempfile.TemporaryDirectory() as temp:
            content = b'import unittest\nclass T(unittest.TestCase):\n def test_it(self): self.assertEqual(2, 2)\n'
            Path(temp, 'test_alpha.py').write_bytes(content)
            self.checkout.blobs['test_alpha.py'] = content
            spec = {'version': 1, 'kind': 'python-unittest', 'product': 'demo', 'stage': 'test', 'modules': ['test_alpha'],
                    'runnerPins': {'test_alpha.py': sha256(content).hexdigest()}}
            result = subprocess.run(self.procedure(spec),
                                    cwd=temp, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_changed_runner_rejected(self):
        self.checkout.blobs['test_alpha.py'] = b'changed'
        with self.assertRaisesRegex(ValueError, 'differs'):
            self.procedure(self.spec)

    def test_rejects_non_exact_revision(self):
        with self.assertRaisesRegex(ValueError, 'exact product commit'):
            self.procedure(self.spec, commit='HEAD')

    def test_no_shell_paths_options_duplicates_or_unpinned_tests(self):
        for names in (['../test_alpha'], ['test_alpha;cmd'], ['-h'], ['test_alpha', 'test_alpha'], [],
                      ['test_alpha.test_case'], ['test_alpha'], ['test_alpha\x00']):
            with self.subTest(names=names):
                with self.assertRaises(ValueError):
                    self.procedure({**self.spec, 'modules': names})

    def test_no_arbitrary_executable_or_extra_arguments(self):
        for field in ('command', 'argv', 'executable'):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.procedure({**self.spec, field: ['cmd']})

    def test_nested_test_directory_is_explicit_and_pinned(self):
        self.checkout.blobs['src/test/python/test_alpha.py'] = b'first'
        spec = {**self.spec, 'directory': 'src/test/python', 'modules': ['test_alpha'],
                'runnerPins': {'src/test/python/test_alpha.py': sha256(b'first').hexdigest()}}
        self.assertEqual(self.procedure(spec)[-2:], ['src/test/python', 'test_alpha'])
        for name in ('../tests', 'src/../tests', '/tmp', 'src\\test', 'src//test'):
            with self.subTest(directory=name), self.assertRaises(ValueError):
                self.procedure({**spec, 'directory': name})

    def test_product_and_stage_are_bound(self):
        for changed in ({'product': 'other'}, {'stage': 'acceptance'}):
            with self.assertRaisesRegex(ValueError, 'another product or stage'):
                self.procedure({**self.spec, **changed})

    def test_unrelated_acceptance_cannot_claim_plan_criteria(self):
        acceptance = {'status': 'required', 'scenario': 'real-user-action', 'criteria': ['expected effect']}
        unrelated = {'status': 'required', 'scenario': 'other-action', 'criteria': ['unrelated effect']}
        spec = {**self.spec, 'stage': 'acceptance', 'acceptance': unrelated}
        with self.assertRaisesRegex(ValueError, 'scenario and criteria'):
            procedures.python_unittest(spec, self.checkout, 'a' * 40, product='demo',
                                       stage='acceptance', acceptance=acceptance)


if __name__ == '__main__':
    unittest.main()

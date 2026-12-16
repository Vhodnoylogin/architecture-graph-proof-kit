"""Negative controls for the trusted audit runner. Run in a fresh interpreter."""
import io
import subprocess
import trace_receipt
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest
import atomic_probe
from atomic_report import valid_control, verify_source, require


class Checks(unittest.TestCase):
    def test_controls(self):
        self.assertEqual(1, 2)
        self.assertEqual(1, 1)
        with self.assertRaisesRegex(ValueError, 'missing'):
            pass
        self.assertFalse(True)


if __name__ == '__main__':
    require(not valid_control('assertEqual', 'missing-exception'), 'unrelated challenge')
    require(not valid_control('assertRaises', 'relation'), 'missing exception challenge')
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(root), '-c', 'user.name=Fixture',
                                            '-c', 'user.email=fixture@example.invalid',
                                            '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false',
                                            '-c', 'core.hooksPath='+str(root/'empty'), *args])
        git('init', '-q')
        item = root/'infrastructure/probe'
        item.parent.mkdir()
        item.write_bytes(b'baseline')
        git('add', 'infrastructure/probe')
        git('commit', '-qm', 'Baseline')
        head = git('rev-parse','HEAD').decode().strip()
        with patch.object(trace_receipt,'ROOT',root):
            verify_source(head)
            item.write_bytes(b'changed')
            with unittest.TestCase().assertRaisesRegex(ValueError,'predates'):
                verify_source(head)
            with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess(['git'],128)):
                with unittest.TestCase().assertRaises(subprocess.CalledProcessError):
                    verify_source(head)
    with tempfile.TemporaryDirectory() as folder:
        atomic_probe.TESTS = Path(__file__).resolve().parent
        atomic_probe.install(Path(folder)/'actual.jsonl')
        result = unittest.TextTestRunner(stream=io.StringIO()).run(Checks('test_controls'))
        failed = [test.params['oracle'][-2] for test, _ in result.failures]
        if failed != ['assertEqual', 'assertRaisesRegex', 'assertFalse'] or result.errors:
            raise RuntimeError((failed, result.errors))
        print('Three independent failures including missing exception')

"""Negative controls for the trusted audit runner. Run in a fresh interpreter."""
import io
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
    try:
        verify_source('80ef6ce002e7b49c0204697a698cb81e490309b7')
    except ValueError:
        pass
    else:
        raise RuntimeError('Stale run accepted')
    with tempfile.TemporaryDirectory() as folder:
        atomic_probe.TESTS = Path(__file__).resolve().parent
        atomic_probe.install(Path(folder)/'actual.jsonl')
        result = unittest.TextTestRunner(stream=io.StringIO()).run(Checks('test_controls'))
        failed = [test.params['oracle'][-2] for test, _ in result.failures]
        if failed != ['assertEqual', 'assertRaisesRegex', 'assertFalse'] or result.errors:
            raise RuntimeError((failed, result.errors))
        print('Three independent failures including missing exception')

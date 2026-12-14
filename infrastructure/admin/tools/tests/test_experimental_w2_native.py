"""Fixed native fixture selection; check pin coverage and descriptor schema."""
from hashlib import sha256
from pathlib import Path
import sys
from unittest.mock import patch
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import experimental_w2_native as native


class FakeCheckout:
    def run(self, *args):
        assert args[:2] == ('cat-file', 'blob')
        return SimpleNamespace(stdout=args[2].split(':', 1)[1].encode())


class NativeDescriptorTests(unittest.TestCase):
    def test_fixed_types_and_pins(self):
        profiles = {'native-counter': ['tests/runner.py', 'tests/counter.c']}
        bundle = {'sha256': 'b' * 64}, {'procedures': profiles}, {'procedure.py': b'pass'}
        self.enterContext(patch.object(native.project_adapter, 'read', return_value=bundle))
        self.enterContext(patch.object(native.packages, 'read_git_pin', return_value=bundle[0]))
        for kind, paths in profiles.items():
            spec = {'version': 1, 'kind': kind, 'product': 'product', 'stage': 'test',
                    'runnerPins': {path: sha256(path.encode()).hexdigest() for path in paths}}
            result = native.command(spec, FakeCheckout(), 'a' * 40, repo=Path.cwd(), project='demo',
                                    journal_commit='c' * 40, product='product', stage='test')
            self.assertEqual(result[-3:-1], ['b' * 64, kind])
            for invalid in ({**spec, 'argv': ['anything']}, {**spec, 'stage': 'acceptance'},
                            {**spec, 'runnerPins': {}}, {**spec, 'product': 'other'}):
                with self.assertRaises(ValueError):
                    native.command(invalid, FakeCheckout(), 'a' * 40, repo=Path.cwd(), project='demo',
                                   journal_commit='c' * 40, product='product', stage='test')

"""Fixture-only checks; no claim about backup or host compromise."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import experimental_host_witness as witness


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_shared_key_domain_and_payload_are_bound(self):
        a = witness.sign('w2-review', 'session-one', b'abc', self.root)
        b = witness.sign('w4-primary', 'session-one', b'abc', self.root)
        self.assertEqual(a['keyId'], b['keyId'])
        self.assertEqual(witness.verify('w2-review', 'session-one', b'abc', a, self.root), 'verified')
        for domain, payload in [('w4-primary', b'abc'), ('w2-review', b'changed')]:
            with self.assertRaisesRegex(ValueError, 'authentication failed'):
                witness.verify(domain, 'session-one', payload, a, self.root)
        self.assertEqual(witness.verify('w2-review', 'session-two', b'abc', a, self.root), 'unavailable-anchor')

    def test_loss_isolated_and_key_rotation_preserves_unavailable_history(self):
        old = witness.sign('w2-review', 'one', b'old', self.root)
        other = witness.sign('w2-review', 'two', b'other', self.root)
        directory = witness._directory(self.root, 'one', False)
        (directory / (old['keyId'] + '.key')).unlink()
        self.assertEqual(witness.verify('w2-review', 'one', b'old', old, self.root), 'unavailable-anchor')
        new = witness.sign('w2-review', 'one', b'new', self.root)
        self.assertNotEqual(old['keyId'], new['keyId'])
        self.assertEqual(witness.verify('w2-review', 'one', b'new', new, self.root), 'verified')
        self.assertEqual(witness.verify('w2-review', 'two', b'other', other, self.root), 'verified')

    def test_concurrent_creation_uses_one_key(self):
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(lambda _: witness.sign('w2-review', 'same', b'payload', self.root), range(6)))
        self.assertEqual(len({item['keyId'] for item in results}), 1)
        self.assertTrue(all(witness.verify('w2-review', 'same', b'payload', item, self.root) == 'verified'
                            for item in results))

    def test_invalid_envelope_is_not_missing_key(self):
        with self.assertRaisesRegex(ValueError, 'malformed'):
            witness.verify('w2-review', 'one', b'abc', {'version': 2}, self.root)

    def test_failed_pointer_publication_does_not_block_retry_or_other_session(self):
        with patch.object(witness, 'atomic_write', side_effect=OSError('fixture disk failure')):
            with self.assertRaisesRegex(OSError, 'disk failure'):
                witness.sign('w2-review', 'one', b'payload', self.root)
        recovered = witness.sign('w2-review', 'one', b'payload', self.root)
        other = witness.sign('w2-review', 'two', b'other', self.root)
        self.assertEqual(witness.verify('w2-review', 'one', b'payload', recovered, self.root), 'verified')
        self.assertEqual(witness.verify('w2-review', 'two', b'other', other, self.root), 'verified')


if __name__ == '__main__':
    unittest.main()

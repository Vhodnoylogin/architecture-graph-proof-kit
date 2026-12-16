"""Only disposable user-DPAPI key stores; no live integration or network."""
import json
import os
from pathlib import Path
import sys
import tempfile, shutil
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import experimental_host_witness as witness
import experimental_host_witness_backup as backup


@unittest.skipUnless(os.name == 'nt', 'Windows user DPAPI only')
class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.old = self.root / 'host-old'; self.old.mkdir()
        self.new = self.root / 'host-new'; self.new.mkdir()
        self.archive = self.root / 'witness-backup.json'
        self.envelope = witness.sign('w2-review', 'own-session', b'claim', self.old)

    def test_restore_validates_old_claim_without_exporting_plain_key(self):
        result = backup.create('own-session', self.old, self.archive, required_key_ids=[self.envelope['keyId']])
        key = (witness._directory(self.old, 'own-session', False) / (self.envelope['keyId'] + '.key')).read_bytes()
        self.assertNotIn(key, self.archive.read_bytes())
        self.assertNotIn(key.hex().encode(), self.archive.read_bytes())
        self.assertEqual(result['keyCount'], 1)
        self.assertEqual(result['keyIds'], [self.envelope['keyId']])
        self.assertEqual(result['coverage'], 'snapshot-at-inventory')
        self.assertEqual(witness.verify('w2-review', 'own-session', b'claim', self.envelope, self.new), 'unavailable-anchor')
        self.assertEqual(backup.restore('own-session', self.new, self.archive)['status'], 'restored')
        self.assertEqual(witness.verify('w2-review', 'own-session', b'claim', self.envelope, self.new), 'verified')
        self.assertEqual(backup.restore('own-session', self.new, self.archive)['status'], 'restored')

    def test_no_overwrite_wrong_session_or_tampering(self):
        with self.assertRaisesRegex(ValueError, 'required witness key'):
            backup.create('own-session', self.old, self.archive, required_key_ids=['a' * 64])
        backup.create('own-session', self.old, self.archive)
        with self.assertRaises(ValueError):
            backup.create('own-session', self.old, self.archive)
        with self.assertRaises((ValueError, OSError)):
            backup.restore('other-session', self.new, self.archive)
        envelope = json.loads(self.archive.read_bytes()); text = envelope['ciphertext']
        envelope['ciphertext'] = ('A' if text[0] != 'A' else 'B') + text[1:]
        self.archive.write_text(json.dumps(envelope))
        with self.assertRaises((ValueError, OSError)):
            backup.restore('own-session', self.new, self.archive)
        own = witness.sign('w4-primary', 'other-session', b'new claim', self.new)
        self.assertEqual(witness.verify('w4-primary', 'other-session', b'new claim', own, self.new), 'verified')

    def test_interrupted_restore_can_retry_without_replacing_keys(self):
        backup.create('own-session', self.old, self.archive)
        with patch.object(witness, '_publish_key', side_effect=OSError('fixture failure')):
            with self.assertRaisesRegex(OSError, 'fixture failure'):
                backup.restore('own-session', self.new, self.archive)
        self.assertEqual(backup.restore('own-session', self.new, self.archive)['status'], 'restored')
        self.assertEqual(witness.verify('w2-review', 'own-session', b'claim', self.envelope, self.new), 'verified')

    def test_restore_works_with_deep_host_path(self):
        backup.create('own-session', self.old, self.archive)
        parent = self.root / ('a' * 50); parent.mkdir()
        deep = parent / 'host'; deep.mkdir()
        self.addCleanup(shutil.rmtree, witness._native(deep))
        self.assertEqual(backup.restore('own-session', deep, self.archive)['status'], 'restored')
        self.assertEqual(witness.verify('w2-review', 'own-session', b'claim', self.envelope, deep), 'verified')


if __name__ == '__main__':
    unittest.main()

"""Host observations are historical evidence, never standalone edit permission."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import primary_w4_observation as observed
import experimental_primary_w4_key_backup as key_backup


class HostObservationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='agpk-observation-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.session = '01a260fa-e115-73d2-8391-a22c7f23d831'
        self.source = {'thread': self.session, 'message': 'msg_01a260fa-e115-73d2-8391-a22c7f23d832', 'quote': 'direct task'}
        self.user_history = {'session': self.session, 'userMessages': 1, 'userMessagesSha256': 'a' * 64}
        self.generation = {'turnSha256': 'b' * 64}
        self.checkout = str(self.root / 'product')
        self.binding = {'consumer': {'session': self.session, 'checkout': self.checkout},
                        'source': {'quoteSha256': sha256(self.source['quote'].encode()).hexdigest()}}
        self.item = {'session': self.session, 'product': 'counter', 'checkout': self.checkout,
                     'planId': 'plan', 'task': 'local task', 'quote': self.source['quote'], 'binding': self.binding}
        self.receipt = {'id': 'plan', 'product': 'counter', 'productCommit': 'c' * 40, 'planSha256': 'd' * 64,
                        'inputs': {'primaryModel': {'task': {'binding': self.binding},
                            'authorityEvidence': {'binding': {}, 'ownerBaseline': {'commit': 'e' * 40}},
                            'userHistory': self.user_history, 'promptGeneration': self.generation}}}
        self.raw = (json.dumps(self.receipt, sort_keys=True, separators=(',', ':')) + '\n').encode()
        self.patches = [patch.object(observed.history, 'find_direct_quote', return_value=self.source),
                        patch.object(observed.history, 'snapshot', return_value=self.user_history),
                        patch.object(observed.history, 'prompt_generation', return_value=self.generation),
                        patch.object(observed.assignment_source, 'verify'),
                        patch.object(observed.assignment_source, 'bind_task', return_value=self.binding)]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)

    def attest(self):
        return observed.attest(self.root, 'demo', self.receipt, self.raw, self.item, self.source,
                               root=self.root, sessions=self.root)

    def test_host_observation_survives_absent_source_without_granting_edit(self):
        self.attest()
        with patch.object(observed.history, 'find_direct_quote', side_effect=ValueError('source removed')):
            result = observed.verify('demo', self.receipt, self.raw, root=self.root)
        self.assertEqual(result['status'], 'verified-host-observation')
        self.assertNotIn('admission', result)
        self.assertEqual(result['source'], self.source)

    def test_tampered_observation_and_wrong_project_fail(self):
        self.attest()
        folder = observed._session_dir(observed._root(self.root), self.session)
        path = folder / (sha256(self.raw).hexdigest() + '.json')
        document = json.loads(path.read_bytes()); document['task'] = 'other'; path.write_text(json.dumps(document), encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'authentication failed'):
            observed.verify('demo', self.receipt, self.raw, root=self.root)

    def test_missing_anchor_is_honest_and_new_independent_key_can_be_created(self):
        result = self.attest()
        folder = observed._session_dir(observed._root(self.root), self.session)
        (folder / (result['keyId'] + '.key')).unlink()
        self.assertEqual(observed.verify('demo', self.receipt, self.raw, root=self.root)['status'], 'unavailable-anchor')
        other = '01a260fa-e115-73d2-8391-a22c7f23d833'
        key_id, secret = observed._key(observed._session_dir(observed._root(self.root), other))
        self.assertEqual(sha256(secret).hexdigest(), key_id)
        self.assertEqual(observed.verify('demo', self.receipt, self.raw, root=self.root)['status'], 'unavailable-anchor')

    def test_changed_live_user_history_refuses_observation(self):
        observed.history.snapshot.return_value = {'changed': True}
        with self.assertRaisesRegex(ValueError, 'history changed'):
            self.attest()

    @unittest.skipUnless(os.name == 'nt', 'same-user Windows DPAPI fixture')
    def test_exact_backup_restores_v1_after_partial_key_write(self):
        self.attest(); folder = self.root/'archives'; folder.mkdir(); archive = folder/'witness.json'
        created = key_backup.create('demo', self.receipt, self.raw, archive, root=self.root)
        self.assertEqual(created['status'], 'backed-up')
        target = self.root/'recovery'; target.mkdir()
        target_directory = observed._session_dir(observed._root(target), self.session)
        future_key, _ = observed._key(target_directory)
        def crash(stage):
            if stage == 'key': raise RuntimeError('injected crash')
        with self.assertRaisesRegex(RuntimeError, 'injected crash'):
            key_backup.restore('demo', self.receipt, self.raw, archive, root=target, _after_stage=crash)
        self.assertEqual(observed.verify('demo', self.receipt, self.raw, root=target)['status'], 'unavailable-observation')
        result = key_backup.restore('demo', self.receipt, self.raw, archive, root=target)
        self.assertEqual(result['status'], 'restored-v1-observation')
        self.assertEqual(json.loads((target_directory/'current-key.json').read_bytes())['keyId'], future_key)
        self.assertEqual(observed.verify('demo', self.receipt, self.raw, root=target)['status'], 'verified-host-observation')
        with self.assertRaises(ValueError):
            key_backup.restore('different-project', self.receipt, self.raw, archive, root=target)

    @unittest.skipUnless(os.name == 'nt', 'same-user Windows DPAPI fixture')
    def test_backup_rejects_observation_changed_after_verification(self):
        self.attest(); folder = self.root/'archives'; folder.mkdir(); archive = folder/'witness.json'
        path = observed._session_dir(observed._root(self.root), self.session)/(sha256(self.raw).hexdigest()+'.json')
        verify = observed.verify
        def racing(*args, **kwargs):
            result = verify(*args, **kwargs)
            value = json.loads(path.read_bytes()); value['task'] = 'changed'; path.write_text(json.dumps(value))
            return result
        with patch.object(observed, 'verify', side_effect=racing), self.assertRaises(ValueError):
            key_backup.create('demo', self.receipt, self.raw, archive, root=self.root)
        self.assertFalse(archive.exists())


if __name__ == '__main__':
    unittest.main()

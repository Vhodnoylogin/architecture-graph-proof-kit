"""Session and exact-input binding of fixture-only primary judgments."""
import os
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import cycle_supervisor as supervisor
import experimental_w2_review as review


class PrimaryReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / 'repo'; self.repo.mkdir()
        self.checkout = self.root / 'product'; self.checkout.mkdir()
        self.local = self.root / 'local'; self.local.mkdir()
        self.journal = self.root / 'journal'; (self.journal / 'knowledge/product-evidence').mkdir(parents=True)
        self.host = self.root / 'host'
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')}))
        supervisor.enable(self.repo, 'demo')
        supervisor.register(self.repo, 'demo', 'product', self.checkout, 'a' * 40, True)
        self.target = supervisor._target(self.repo, 'demo', 'product', self.checkout)
        self.subject = review.binding(self.target, 'one', 'product', 'b' * 40,
                                      {'receiptSha256': 'c' * 64}, 'acceptance', {'test.json': 'd' * 64})
        self.rationale = 'I compared the test with each criterion and checked the exact implementation.'

    def record(self, rationale=None):
        return review.record(self.local, self.target, 'one', self.subject, rationale or self.rationale,
                             journal=self.journal, evidence_id='review-one', host_root=self.host)

    def require(self, session, subject):
        return review.require(self.local, self.target, session, subject, journal=self.journal, host_root=self.host)

    def test_own_explicit_review_is_bound_to_exact_inputs(self):
        with self.assertRaisesRegex(ValueError, 'record its assessment'):
            self.require('one', self.subject)
        recorded = self.record()
        self.assertEqual(self.require('one', self.subject)['sha256'], recorded['sha256'])
        raw = (self.journal / recorded['evidence']).read_bytes()
        self.assertEqual(review.verify_portable(raw, self.host)['status'], 'verified')
        for field, value in [('commit', 'e' * 40), ('procedure', 'other'),
                             ('afterTests', {'test.json': 'f' * 64}),
                             ('plan', {'receiptSha256': '0' * 64})]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'record its assessment'):
                self.require('one', {**self.subject, field: value})
        with self.assertRaisesRegex(ValueError, 'record its assessment'):
            self.require('other', self.subject)

    def test_missing_short_and_tampered_review_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'explicit assessment'):
            self.record('yes')
        recorded = self.record()
        (self.local / 'w2-acceptance-reviews' / (recorded['review'] + '.json')).write_text('{}')
        with self.assertRaisesRegex(ValueError, 'record its assessment'):
            self.require('one', self.subject)

    def test_retry_after_each_crash_uses_one_exact_event(self):
        for stage in ('evidence', 'host-file', 'event'):
            with self.subTest(stage=stage):
                ident = 'crash-' + stage
                def fail(current):
                    if current == stage:
                        raise RuntimeError('synthetic interruption')
                kwargs = dict(journal=self.journal, evidence_id=ident, host_root=self.host)
                with self.assertRaisesRegex(RuntimeError, 'synthetic interruption'):
                    review.record(self.local, self.target, 'one', self.subject, self.rationale,
                                  _after_stage=fail, **kwargs)
                evidence = self.journal / 'knowledge/product-evidence' / ('w2-review-' + ident + '.json')
                raw = evidence.read_bytes()
                if stage != 'event':
                    with supervisor.database() as db:
                        self.assertFalse(db.execute("SELECT 1 FROM events WHERE step='w2-acceptance-review' AND evidence=?",
                                                    (hashlib.sha256(raw).hexdigest(),)).fetchone())
                result = review.record(self.local, self.target, 'one', self.subject, self.rationale, **kwargs)
                self.assertEqual(evidence.read_bytes(), raw)
                self.assertEqual(review.require(self.local, self.target, 'one', self.subject,
                                                journal=self.journal, host_root=self.host)['sha256'], result['sha256'])
                again = review.record(self.local, self.target, 'one', self.subject, self.rationale, **kwargs)
                self.assertEqual(result, again)
                with supervisor.database() as db:
                    count = db.execute("SELECT COUNT(*) FROM events WHERE step='w2-acceptance-review' AND evidence=?",
                                       (result['sha256'],)).fetchone()[0]
                self.assertEqual(count, 1)

    def test_concurrent_retry_and_foreign_bytes_do_not_replace_evidence(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.record) for _ in range(2)]
            first, second = (job.result() for job in jobs)
        self.assertEqual(first, second)
        path = self.journal / first['evidence']; before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'different or unverifiable'):
            self.record('A different assessment explicitly describes a different test scenario and criteria.')
        self.assertEqual(path.read_bytes(), before)
        local = self.local / 'w2-acceptance-reviews' / (first['review'] + '.json')
        local.write_bytes(b'foreign bytes')
        with self.assertRaisesRegex(ValueError, 'different bytes'):
            self.record()
        self.assertEqual(local.read_bytes(), b'foreign bytes')

    def test_two_local_roots_share_one_evidence_lock_and_event(self):
        other_local = self.root / 'other-local'; other_local.mkdir()
        def record_at(local):
            return review.record(local, self.target, 'one', self.subject, self.rationale,
                                 journal=self.journal, evidence_id='shared', host_root=self.host)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(record_at, local) for local in (self.local, other_local)]
            first, second = (job.result() for job in jobs)
        self.assertEqual(first, second)
        for local in (self.local, other_local):
            self.assertEqual(review.require(local, self.target, 'one', self.subject,
                                            journal=self.journal, host_root=self.host)['sha256'], first['sha256'])
        with supervisor.database() as db:
            count = db.execute("SELECT COUNT(*) FROM events WHERE step='w2-acceptance-review' AND evidence=?",
                               (first['sha256'],)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_completed_legacy_random_token_is_reused(self):
        recorded = self.record()
        folder = self.local / 'w2-acceptance-reviews'
        old_token = 'a' * 32
        (folder / (old_token + '.json')).write_bytes((folder / (recorded['review'] + '.json')).read_bytes())
        with supervisor.database() as db:
            db.execute("UPDATE events SET run=? WHERE step='w2-acceptance-review' AND evidence=?",
                       (old_token, recorded['sha256']))
        (folder / (recorded['review'] + '.json')).unlink()
        repeated = self.record()
        self.assertEqual(repeated['review'], old_token)
        other_local = self.root / 'legacy-other-local'; other_local.mkdir()
        recovered = review.record(other_local, self.target, 'one', self.subject, self.rationale,
                                  journal=self.journal, evidence_id='review-one', host_root=self.host)
        self.assertEqual(recovered['review'], old_token)
        self.assertEqual((other_local / 'w2-acceptance-reviews' / (old_token + '.json')).read_bytes(),
                         (self.journal / recorded['evidence']).read_bytes())
        with supervisor.database() as db:
            count = db.execute("SELECT COUNT(*) FROM events WHERE step='w2-acceptance-review' AND evidence=?",
                               (recorded['sha256'],)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_missing_key_and_other_session_do_not_claim_original_evidence(self):
        import experimental_host_witness as witness
        def fail(stage):
            if stage == 'evidence':
                raise RuntimeError('interrupted')
        kwargs = dict(journal=self.journal, evidence_id='lost-key', host_root=self.host)
        with self.assertRaises(RuntimeError):
            review.record(self.local, self.target, 'one', self.subject, self.rationale,
                          _after_stage=fail, **kwargs)
        evidence = self.journal / 'knowledge/product-evidence/w2-review-lost-key.json'
        before = evidence.read_bytes(); key_id = json.loads(before)['witness']['keyId']
        (witness._directory(self.host, 'one', False) / (key_id + '.key')).unlink()
        with self.assertRaisesRegex(ValueError, 'unverifiable'):
            review.record(self.local, self.target, 'one', self.subject, self.rationale, **kwargs)
        other = review.binding(self.target, 'other', 'product', 'b' * 40,
                               {'receiptSha256': 'c' * 64}, 'acceptance', {'test.json': 'd' * 64})
        with self.assertRaisesRegex(ValueError, 'unverifiable'):
            review.record(self.local, self.target, 'other', other, self.rationale, **kwargs)
        self.assertEqual(evidence.read_bytes(), before)
        fresh = review.record(self.local, self.target, 'one', self.subject, self.rationale,
                              journal=self.journal, evidence_id='new-assessment', host_root=self.host)
        self.assertEqual(fresh['status'], 'recorded')

    def test_process_exit_and_key_rotation_retry_preserve_original_witness(self):
        import experimental_host_witness as witness
        from storage_io import atomic_write
        tools = str(Path(__file__).resolve().parents[3] / 'deploy/tools')
        code = '''import json, os, sys
sys.path.insert(0, sys.argv[1])
import experimental_w2_review as r
local, target, subject, rationale, journal, ident, host, stage = json.loads(sys.argv[2])
def fault(point):
    if point == stage: os._exit(33)
r.record(local, target, 'one', subject, rationale, journal=journal, evidence_id=ident,
         host_root=host, _after_stage=fault)
'''
        for stage in ('evidence', 'host-file', 'event'):
            with self.subTest(stage=stage):
                ident = 'exit-' + stage
                args = [str(self.local), self.target, self.subject, self.rationale,
                        str(self.journal), ident, str(self.host), stage]
                result = subprocess.run([sys.executable, '-I', '-B', '-c', code, tools, json.dumps(args)],
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 33, result.stderr.decode('utf8', 'replace'))
                path = self.journal / 'knowledge/product-evidence' / ('w2-review-' + ident + '.json')
                raw = path.read_bytes()
                old_key_id = json.loads(raw)['witness']['keyId']
                directory = witness._directory(self.host, 'one', False)
                new_key = os.urandom(32); new_id = hashlib.sha256(new_key).hexdigest()
                witness._publish_key(directory / (new_id + '.key'), new_key)
                atomic_write(directory / 'current-key.json', json.dumps({'version': 1, 'keyId': new_id}) + '\n')
                recorded = review.record(self.local, self.target, 'one', self.subject, self.rationale,
                                         journal=self.journal, evidence_id=ident, host_root=self.host)
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(json.loads(raw)['witness']['keyId'], old_key_id)
                self.assertEqual(review.verify_portable(raw, self.host)['status'], 'verified')
                with supervisor.database() as db:
                    count = db.execute("SELECT COUNT(*) FROM events WHERE step='w2-acceptance-review' AND evidence=?",
                                       (recorded['sha256'],)).fetchone()[0]
                self.assertEqual(count, 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows user DPAPI only')
    def test_saved_review_and_key_backup_recover_historical_attribution(self):
        import experimental_host_witness_backup as backup
        import experimental_host_witness as witness
        recorded = self.record()
        raw = (self.journal / recorded['evidence']).read_bytes()
        archive = self.root / 'keys.backup'
        backup.create('one', self.host, archive)
        envelope = __import__('json').loads(raw)['witness']
        (witness._directory(self.host, 'one', False) / (envelope['keyId'] + '.key')).unlink()
        self.assertEqual(review.verify_portable(raw, self.host)['status'], 'unavailable-anchor')
        with self.assertRaisesRegex(ValueError, 'record its assessment'):
            self.require('one', self.subject)
        backup.restore('one', self.host, archive)
        self.assertEqual(review.verify_portable(raw, self.host)['status'], 'verified')
        self.assertEqual(self.require('one', self.subject)['sha256'], recorded['sha256'])


if __name__ == '__main__':
    unittest.main()

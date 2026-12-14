"""Security checks for the explicitly disabled isolated-editor experiment."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import cycle_supervisor as supervisor
import experimental_session_admission as admission
import context_delivery


class SessionAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.checkout = supervisor._path(self.root / 'product')
        Path(self.checkout).mkdir()
        self.local = self.root / 'local/agpk-experiments'
        self.local.mkdir(parents=True)
        self.flag = self.local / 'primary-edit.json'
        self.flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'session-local-edit-only'}), encoding='utf8')
        self.session = 'session-a'
        self.target = {'repo': supervisor._path(self.repo), 'project': 'demo', 'product': 'counter',
                       'checkout': self.checkout, 'id': 'target-a'}
        self.route = {'session': self.session, 'product': 'counter', 'checkout': self.checkout}
        self.history = {'session': self.session, 'userMessages': 1, 'userMessagesSha256': 'h'}
        self.generation = {'turnSha256': 't'}
        self.receipt = {'productCommit': 'baseline', 'inputs': {'experimentalSplit': {'userHistory': self.history,
                        'promptGeneration': self.generation}}, 'architecture': {}, 'testProofs': {},
                        'checks': [{'candidate': {'status': 'covers'}, 'negative': {'status': 'weaker'}}]}
        self.raw = json.dumps(self.receipt, sort_keys=True).encode()
        self.digest = hashlib.sha256(self.raw).hexdigest()
        self.context = {'session': self.session, 'product': 'counter', 'checkout': self.checkout,
                        'plan_id': 'plan', 'task_text': 'task', 'source': {'quote': 'quote'}}
        admission.remember(self.repo, 'demo', self.context, self.digest)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE events (seq INT, outcome TEXT, revision TEXT, evidence TEXT, target TEXT, actor TEXT, step TEXT, session TEXT)')
        session_hash = supervisor._session(self.session)
        self.db.execute('INSERT INTO events VALUES (1, ?, ?, NULL, ?, ?, ?, ?)', ('passed', 'baseline', 'target-a', 'coordinator', 'start', session_hash))
        self.db.execute('INSERT INTO events VALUES (2, ?, ?, ?, ?, ?, ?, ?)', ('passed', 'baseline', self.digest, 'target-a', 'experimental-primary-model', 'plan', session_hash))
        self.patches = [patch.object(context_delivery, 'require_confirmed', return_value='start-token'),
            patch.object(admission.supervisor, 'database', return_value=self.db),
            patch.object(admission.supervisor, '_git', return_value=b'baseline\n'),
            patch.object(admission.product_plan, '_document', return_value=(self.raw, None)),
            patch.object(admission.product_plan, 'read_plan', return_value={'tests': [], 'architecture': {'topology': {}}, 'models': [{}]}),
            patch.object(admission.product_plan, 'verify_test_proofs'),
            patch.object(admission.product_architecture, 'validate_receipt'),
            patch.object(admission.history, 'find_direct_quote', return_value={'thread': self.session, 'quote': 'quote'}),
            patch.object(admission.history, 'prompt_generation', return_value=self.generation),
            patch.object(admission.history, 'snapshot', return_value=self.history),
            patch.object(admission.split, 'prepare', return_value=({'productCommit': 'baseline', 'inputs': self.receipt['inputs']}, None, ({}, {})))]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def run_check(self, session='session-a', target=None):
        return admission.admission(self.repo, 'demo', self.route, session, target or self.target, supervisor._session(session))

    def test_exact_receipt_and_dirty_copy_recheck(self):
        self.assertEqual(self.run_check(), '')
        self.assertTrue(admission.split.prepare.call_args.kwargs['_allow_dirty'])
        self.assertEqual(self.run_check(), '')

    def test_receipt_substitution_denied(self):
        admission.product_plan._document.return_value = (self.raw + b' ', None)
        with self.assertRaisesRegex(ValueError, 'receipt changed'):
            self.run_check()

    def test_other_session_or_checkout_denied(self):
        with self.assertRaisesRegex(ValueError, 'isolated session'):
            self.run_check(session='session-b')
        with self.assertRaisesRegex(ValueError, 'isolated session'):
            self.run_check(target={**self.target, 'checkout': supervisor._path(self.root / 'other')})

    def test_missing_or_stale_plan_denied(self):
        self.db.execute("DELETE FROM events WHERE step='plan'")
        with self.assertRaisesRegex(ValueError, 'no current verified'):
            self.run_check()

    def test_changed_history_denied(self):
        admission.history.snapshot.return_value = {'session': self.session, 'userMessages': 2}
        with self.assertRaisesRegex(ValueError, 'history changed'):
            self.run_check()

    def test_same_task_rebinding_and_later_change(self):
        binding = {'previousReceiptSha256': self.digest, 'userHistory': self.history,
                   'promptGeneration': self.generation, 'assessment': 'coordinator-same-task',
                   'formalProofRerun': False, 'admission': False}
        admission.remember_rebinding(self.repo, 'demo', self.context, binding)
        with patch.object(admission.split, 'rebind_same_task', return_value=binding) as reassess:
            self.assertEqual(self.run_check(), '')
            self.assertTrue(reassess.call_args.kwargs['_allow_dirty'])
            reassess.return_value = {**binding, 'userHistory': {'changed': True}}
            with self.assertRaisesRegex(ValueError, 'history changed again'):
                self.run_check()

    def test_rebinding_cannot_change_task_or_receipt(self):
        binding = {'previousReceiptSha256': self.digest}
        with self.assertRaisesRegex(ValueError, 'task differs'):
            admission.remember_rebinding(self.repo, 'demo', {**self.context, 'task_text': 'other'}, binding)
        with self.assertRaisesRegex(ValueError, 'task differs'):
            admission.remember_rebinding(self.repo, 'demo', self.context, {'previousReceiptSha256': '0' * 64})

    def test_committed_rebinding_requires_exact_seal_and_parent(self):
        import product_bootstrap
        from unittest.mock import Mock
        gate = Mock()
        checkout = gate.Checkout.return_value
        checkout.head.return_value = 'implementation'
        gate.plan_reference.return_value = {'receiptSha256': self.digest}
        gate.selected_documents.return_value = ({'id': 'plan'}, self.receipt)
        gate.commit_parent_and_tree.return_value = ('baseline', 'tree')
        binding = {'implementationCommit': 'implementation', 'formalProofRerun': False}
        context = {**self.context, 'source': self.context['source']}
        with patch.object(admission, 'trusted_route', return_value=self.route), \
             patch.object(product_bootstrap, '_product', return_value=self.target), \
             patch.object(product_bootstrap, '_gate_for', return_value=gate), \
             patch.object(admission.supervisor, 'protected_targets', return_value=[self.target]), \
             patch.object(admission, 'validate_committed', return_value=binding) as validate:
            self.assertEqual(admission.rebind_committed(self.repo, 'demo', context, self.receipt), binding)
            gate.check_commit_plan.assert_called_once()
            self.assertTrue(validate.call_args.kwargs['coordinator_same_task'])
            gate.commit_parent_and_tree.return_value = ('other-baseline', 'tree')
            with self.assertRaisesRegex(ValueError, 'baseline as parent'):
                admission.rebind_committed(self.repo, 'demo', context, self.receipt)

    def test_missing_or_replaced_context_cannot_be_bypassed_by_split_receipt(self):
        context_delivery.require_confirmed.side_effect = ValueError('Read and confirm every start context page')
        with self.assertRaisesRegex(ValueError, 'confirm every start context'):
            self.run_check()
        context_delivery.require_confirmed.side_effect = ['old-start', 'new-start']
        with self.assertRaisesRegex(ValueError, 'start context changed'):
            self.run_check()

    def test_flag_disabled_by_default(self):
        self.flag.unlink()
        self.assertFalse(admission.enabled(self.repo, 'demo'))
        with self.assertRaisesRegex(ValueError, 'isolated session'):
            self.run_check()


if __name__ == '__main__':
    unittest.main()

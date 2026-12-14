"""The W4 worker must retain its plan binding and exactly one journal lock owner."""
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))

import agent_review as review
import experimental_split_plan as split
import primary_model_plan as primary
import product_plan
from save_lock import SaveLock


class WorkerPlanAdmission(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.repo = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve() / 'journal'
        self.repo.mkdir()
        self.lock = self.repo.parent / 'local' / 'save.lock'
        self.task = {
            'plan': {'sha256': 'a' * 64}, 'baseline': 'b' * 40, 'product': 'counter',
            'journal': {'gitCommit': 'c' * 40, 'doltRevision': 'd' * 32},
        }
        self.plan = {'version': 4, 'product': 'counter', 'id': 'change', 'models': [], 'tests': [],
                     'architecture': {'topology': {}}}
        self.proof = {'journalCommit': 'c' * 40, 'doltRevision': 'd' * 32, 'productCommit': self.task['baseline'],
                      'inputs': {}, 'checks': []}
        gate = import_module('product-gate')
        self.selector = {'plan': self.task['plan'], 'baseline': self.task['baseline']}
        binding = {'journal': str(self.repo), 'project': 'demo'}
        self.read_selector = stack.enter_context(patch.object(gate, 'read_selector', return_value=self.selector))
        stack.enter_context(patch.object(gate, 'Checkout'))
        stack.enter_context(patch.object(gate, 'binding', return_value=binding))
        stack.enter_context(patch.object(gate, 'require_binding', return_value=binding))
        stack.enter_context(patch.object(gate, 'selected_documents', return_value=(self.plan, self.proof)))
        stack.enter_context(patch.object(review.workflow, '_read_task', return_value=(self.task,)))
        self.store = Mock(local=self.lock.parent)
        self.store.native.graph_snapshot.return_value = ([], [])
        stack.enter_context(patch.object(review, 'ProjectStore', return_value=self.store))
        stack.enter_context(patch.object(split, 'ProjectStore', return_value=self.store))
        stack.enter_context(patch.object(SaveLock, 'WAIT_SEC', 0))
        self.stack = stack

    def run_worker_gate(self):
        review.verify_plan_before_run(self.repo.parent / 'product', self.repo.parent / 'task.json')

    def check_other_writer(self):
        process = subprocess.run(
            [sys.executable, '-B', '-c',
             "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
             "from save_lock import SaveLock; SaveLock.WAIT_SEC=0; "
             "exec('with SaveLock(Path(sys.argv[2])): pass')", str(TOOLS), str(self.lock)],
            capture_output=True, timeout=10)
        self.assertNotEqual(process.returncode, 0, 'a second journal writer entered during verification')
        self.assertIn(str(self.lock).encode('utf8'), process.stderr)

    def prepare_primary(self):
        self.proof['inputs']['primaryModel'] = {}
        context = dict(session='chat', product='counter', checkout=str(self.repo.parent / 'product'),
                       plan_id='change', sessions=self.repo.parent, source={'thread': 'chat', 'quote': 'change'},
                       task_id='change', task_text='change')
        self.stack.enter_context(patch.dict('os.environ', {'AGPK_CHAT_ID': 'chat', 'PYTHONIOENCODING': 'utf-8'}))
        self.stack.enter_context(patch.object(primary, '_context', return_value=context))
        self.stack.enter_context(patch.object(primary, '_split', return_value=self.proof))
        self.stack.enter_context(patch.object(primary.supervisor, '_git', return_value=self.task['baseline'].encode()))

    def test_primary_worker_accepts_matching_inputs_and_releases_the_lock(self):
        self.prepare_primary()
        def collect(*args, **kwargs):
            with SaveLock(self.lock):
                self.check_other_writer()
                frozen = {k: v for k, v in self.proof.items() if k != 'checks'}
                return frozen, [], ({}, {})
        self.stack.enter_context(patch.object(split, 'prepare', side_effect=collect))
        self.stack.enter_context(patch.object(primary.product_architecture, 'validate_receipt'))
        self.stack.enter_context(patch.object(product_plan, 'verify_test_proofs'))
        self.run_worker_gate()
        with SaveLock(self.lock):
            pass

    def test_primary_worker_reaches_real_live_collection_and_rejects_changed_inputs(self):
        self.prepare_primary()
        self.stack.enter_context(patch.object(split.history, 'prompt_generation'))
        self.stack.enter_context(patch.object(split.history, 'snapshot'))
        def reject_changed_inputs(*args, **kwargs):
            self.assertTrue(kwargs['under_save_lock'])
            self.check_other_writer()
            raise ValueError('technical inputs changed')
        self.stack.enter_context(patch.object(split.collector, 'collect', side_effect=reject_changed_inputs))
        with self.assertRaisesRegex(ValueError, 'technical inputs changed'):
            self.run_worker_gate()
        with SaveLock(self.lock):
            pass

    def test_classic_worker_keeps_snapshot_and_check_under_lock(self):
        def check_snapshot(*args, **kwargs):
            self.assertEqual(args[5:8], ([], [], self.task['baseline']))
            self.check_other_writer()
        self.stack.enter_context(patch.object(product_plan, 'check_scope', side_effect=check_snapshot))
        self.stack.enter_context(patch.dict('os.environ', {'PYTHONIOENCODING': 'utf-8'}))
        self.run_worker_gate()
        self.store.require_readable.assert_called_once()
        with SaveLock(self.lock):
            pass

    def test_changed_selection_cannot_start_a_worker(self):
        self.proof['inputs']['primaryModel'] = {}
        self.stack.enter_context(patch.object(product_plan, 'check_scope'))
        self.read_selector.side_effect = [self.selector, {**self.selector, 'baseline': 'e' * 40}]
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.run_worker_gate()


if __name__ == '__main__':
    unittest.main()

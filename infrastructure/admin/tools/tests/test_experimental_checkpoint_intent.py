"""Synthetic pre-save intents never infer an unmatched commit as completed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

TOOLS = Path(__file__).resolve().parents[3]/'deploy/tools';sys.path.insert(0,str(TOOLS))
import experimental_checkpoint_intent as pre


class PreSaveIntentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agpk-intent-');self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve();self.repo=self.root/'journal';self.repo.mkdir();self.product=self.root/'product';self.product.mkdir()
        self.git(self.repo,'init','-q','-b','projects/demo');self.git(self.product,'init','-q','-b','main')
        for path in (self.repo,self.product):
            self.git(path,'config','user.name','Synthetic');self.git(path,'config','user.email','fixture@example.invalid')
        self.file=self.repo/'projects/demo/knowledge/note[1].txt';self.file.parent.mkdir(parents=True);self.file.write_bytes(b'old\n')
        (self.product/'file.txt').write_bytes(b'product\n')
        self.git(self.repo,'add','--','projects');self.git(self.repo,'commit','-qm','base')
        self.git(self.product,'add','--','file.txt');self.git(self.product,'commit','-qm','product')
        self.base=self.git(self.repo,'rev-parse','HEAD');self.file.write_bytes(b'new\n')
        self.scope=self.root/'local/agpk-requests/demo/scope.json';self.scope.parent.mkdir(parents=True)
        self.scope.write_text(json.dumps({'version':1,'gitHead':self.base,'paths':['projects/demo/knowledge/note[1].txt']}))
        self.session='01a260fa-e115-73d2-8391-a22c7f23d831'
        self.patches=[patch.object(pre.supervisor,'host_state',return_value=self.root/'host'),
                      patch.object(pre.checkpoint,'enabled',return_value=True),
                      patch.object(pre.primary_model_plan,'_trusted_route',return_value={'journal':pre.supervisor._path(self.repo),'checkout':pre.supervisor._path(self.product),'product':'counter'})]
        for p in self.patches:p.start();self.addCleanup(p.stop)

    def git(self, repo, *args):
        return subprocess.run(['git','--literal-pathspecs','-C',str(repo),*args],check=True,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout.decode().strip()

    def intent(self):return Path(pre.begin(self.repo,'demo',self.session,self.scope)['directory'])

    def test_exact_saved_child_is_reconciled_without_repeating_save(self):
        folder=self.intent();self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','save')
        head=self.git(self.repo,'rev-parse','HEAD')
        with patch.object(pre.checkpoint,'enqueue',return_value={'job':'f'*32}) as enqueue:
            result=pre.reconcile(folder)
        self.assertEqual(result['status'],'job-recorded');self.assertEqual(result['journalCommit'],head)
        self.assertEqual(enqueue.call_args.kwargs['scope_paths'],['projects/demo/knowledge/note[1].txt'])
        self.assertTrue((folder/'resolved.json').is_file())

    def test_no_save_different_bytes_or_extra_paths_remain_pending(self):
        folder=self.intent();self.assertEqual(pre.reconcile(folder)['status'],'pending-no-distinct-commit')
        self.file.write_bytes(b'different\n');extra=self.repo/'projects/demo/knowledge/other.txt';extra.write_bytes(b'other')
        self.git(self.repo,'add','--','projects');self.git(self.repo,'commit','-qm','different')
        with patch.object(pre.checkpoint,'enqueue') as enqueue:
            self.assertEqual(pre.reconcile(folder)['status'],'pending-save-not-uniquely-identified')
        enqueue.assert_not_called();self.assertFalse((folder/'resolved.json').exists())

    def test_dolt_changing_scope_is_not_falsely_reconciled(self):
        data=json.loads(self.scope.read_text());data['dolt']={'base':'a'*32,'working':'b'*32};self.scope.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'Dolt-changing'):
            self.intent()

    def test_changed_file_mode_is_not_treated_as_same_snapshot(self):
        folder=self.intent();self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt')
        self.git(self.repo,'update-index','--chmod=+x','--','projects/demo/knowledge/note[1].txt')
        self.git(self.repo,'commit','-qm','different mode')
        with patch.object(pre.checkpoint,'enqueue') as enqueue:
            self.assertEqual(pre.reconcile(folder)['status'],'pending-save-not-uniquely-identified')
        enqueue.assert_not_called()

    def test_product_moving_after_scope_is_never_silently_rebound(self):
        folder=self.intent();self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','save')
        (self.product/'file.txt').write_bytes(b'new product\n');self.git(self.product,'add','--','file.txt');self.git(self.product,'commit','-qm','new product')
        with patch.object(pre.checkpoint,'enqueue') as enqueue:
            self.assertEqual(pre.reconcile(folder)['status'],'pending-exact-head-no-longer-current')
        enqueue.assert_not_called()

    def test_product_moving_between_reconcile_and_enqueue_is_rejected(self):
        folder=self.intent();self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','save')
        original=pre.checkpoint.enqueue
        def move_then_enqueue(*args, **kwargs):
            (self.product/'file.txt').write_bytes(b'concurrent product\n')
            self.git(self.product,'add','--','file.txt');self.git(self.product,'commit','-qm','concurrent product')
            return original(*args, **kwargs)
        with patch.object(pre.checkpoint,'enqueue',side_effect=move_then_enqueue):
            with self.assertRaisesRegex(ValueError,'product moved'):
                pre.reconcile(folder)
        self.assertFalse((folder/'resolved.json').exists())

    def test_retry_after_failed_save_uses_distinct_intent(self):
        first=self.intent();pre.checkpoint._publish(first/'save-failed.json',pre.checkpoint._bytes({'status':'save-failed'}))
        second=self.intent();self.assertNotEqual(first,second)
        self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','save')
        with patch.object(pre.checkpoint,'enqueue',return_value={'job':'f'*32}):
            self.assertEqual(pre.reconcile(second)['status'],'job-recorded')
        self.assertTrue((first/'save-failed.json').is_file());self.assertTrue((second/'resolved.json').is_file())

    def test_next_request_schedules_only_unresolved_same_session_intent(self):
        import experimental_checkpoint_scheduler as scheduler
        failed=self.intent();pre.checkpoint._publish(failed/'save-failed.json',pre.checkpoint._bytes({'status':'save-failed'}))
        pending=self.intent()
        self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','save')
        journal_head=self.git(self.repo,'rev-parse','HEAD');product_head=self.git(self.product,'rev-parse','HEAD')
        def head(repo,*_args): return journal_head if Path(repo)==self.repo else product_head
        with patch.object(pre.checkpoint,'_git',side_effect=head), patch.object(scheduler,'spawn',return_value=True) as spawn:
            count=pre.schedule_pending(self.repo,'demo',self.session,TOOLS/'experimental_checkpoint_intent.py',dict(os.environ))
        self.assertEqual(count,1);spawn.assert_called_once()
        self.assertEqual(Path(spawn.call_args.args[0]),pending)

    def test_corrupt_waiting_metadata_does_not_break_scheduling(self):
        import experimental_checkpoint_scheduler as scheduler
        pending=self.intent();(pending/'waiting.json').write_text('[]')
        with patch.object(scheduler,'spawn',return_value=True) as spawn:
            count=pre.schedule_pending(self.repo,'demo',self.session,TOOLS/'experimental_checkpoint_intent.py',dict(os.environ))
        self.assertEqual(count,1);spawn.assert_called_once()
        self.assertEqual(pre.statuses(self.repo,'demo',self.session)['intents'][0]['status'],'pending')

    def test_proven_noop_is_terminal_and_not_retried(self):
        import experimental_checkpoint_scheduler as scheduler
        self.file.write_bytes(b'old\n'); folder=self.intent();dolt='a'*32
        fake=SimpleNamespace(point_at=lambda _rev:dolt,native=SimpleNamespace(head=lambda:dolt))
        with patch.object(pre.checkpoint,'ProjectStore',return_value=fake):
            result=pre.mark_noop(folder,{'paths':[],'journalCommit':self.base,'doltCommit':dolt})
        self.assertEqual(result['status'],'noop-confirmed')
        self.assertEqual(pre.statuses(self.repo,'demo',self.session)['intents'][0]['status'],'noop-confirmed')
        self.file.write_bytes(b'new\n');self.git(self.repo,'add','--','projects/demo/knowledge/note[1].txt');self.git(self.repo,'commit','-qm','later')
        with patch.object(scheduler,'spawn',return_value=True) as spawn:
            self.assertEqual(pre.schedule_pending(self.repo,'demo',self.session,TOOLS/'experimental_checkpoint_intent.py',dict(os.environ)),0)
        spawn.assert_not_called()

    def test_unproven_noop_is_not_confirmed(self):
        folder=self.intent()
        with self.assertRaisesRegex(ValueError,'does not prove'):
            pre.mark_noop(folder,{'paths':[],'journalCommit':self.base,'doltCommit':'a'*32})
        self.assertFalse((folder/'noop.json').exists())


if __name__=='__main__':unittest.main()

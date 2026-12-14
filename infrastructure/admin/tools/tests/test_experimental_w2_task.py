"""W2 task turn binding; source, history and supervisor event are real fixture data."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import cycle_supervisor as supervisor
import experimental_w2_task as task

SESSION = '00000000-0000-0000-0000-000000000001'
OTHER = '00000000-0000-0000-0000-000000000002'


class W2TaskTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='agpk-w2-task-'))).resolve()
        self.repo = self.root / 'repo'; self.repo.mkdir()
        self.checkout = self.root / 'checkout'; self.checkout.mkdir()
        self.host = self.root / 'host'; self.host.mkdir()
        self.sessions = self.root / 'sessions'; self.sessions.mkdir()
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.host),
                                                   'AGPK_W2_DISPOSABLE_FIXTURE': str(self.root)}))
        def git(*args):
            env={k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
            return subprocess.run(['git', '-C', str(self.checkout), *args], check=True,
                                  capture_output=True, text=True, env=env).stdout.strip()
        git('init', '-q');git('config','user.name','Fixture');git('config','user.email','fixture@local')
        git('commit','--allow-empty','-qm','Synthetic baseline')
        self.head = git('rev-parse','HEAD')
        supervisor.enable(self.repo,'demo')
        supervisor.register(self.repo,'demo','counter',self.checkout,self.head,True)
        self.target={'id':supervisor._target(self.repo,'demo','counter',self.checkout)}
        folder=self.sessions/'2026/12/11';folder.mkdir(parents=True)
        self.history=folder/('rollout-test-'+SESSION+'.jsonl')
        self.history.write_text(json.dumps({'type':'session_meta','payload':{'id':SESSION,'session_id':SESSION}})+'\n',encoding='utf8')
        self.turn('First direct task from the user.', 1)
        self.enterContext(patch.object(task.context_delivery,'schedule_sweep'))
        session_hash=supervisor._session(SESSION)
        token=task.context_delivery.begin(self.target['id'],session_hash)
        page=task.context_delivery.store(self.target['id'],session_hash,token,self.head,{'context':{'complete':True}})
        task.context_delivery.confirm(self.target['id'],session_hash,token,page['pageSha256'])
        attempt=task.context_delivery.begin_plan(self.target['id'],session_hash,token,self.head)
        self.delivery=(token,self.head,attempt)
        self.enterContext(patch.object(task.context_delivery,'require_confirmed'))
        self.enterContext(patch.object(task.decisions,'record',return_value={'decisionId':17,'reused':False,
                                                                            'journalCommit':'a'*40,
                                                                            'taskBinding':{'bindingSha256':'b'*64},
                                                                            'baselineKind':'current-journal-not-owner-approval'}))

    def turn(self, text, number):
        message={'type':'response_item','payload':{'type':'message','id':f'msg_00000000-0000-0000-0000-{number:012x}',
            'role':'user','content':[{'type':'input_text','text':text}],
            'internal_chat_message_metadata_passthrough':{'content_item_kinds':['user.text'],
                'content_item_metadata':[{'provenance':{'type':'user'}}]}}}
        with self.history.open('a',encoding='utf8',newline='\n') as out:out.write(json.dumps(message)+'\n')
        with supervisor.database() as db:
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',
                (supervisor._path(self.repo),'demo','codex',supervisor._session(SESSION),
                 str(number),'UserPromptSubmit',float(number)))

    def arguments(self):
        return (self.repo,'demo',self.target,SESSION,'counter',self.checkout,'plan-one')

    def prepare(self):
        return task.preplan(*self.arguments(),'Implement the direct task.','First direct task from the user.',
                            sessions=self.sessions)

    @unittest.skipUnless(os.name=='nt','Windows long-path regression')
    def test_task_intent_is_idempotent_on_long_windows_paths(self):
        directory=self.root/('a'*70)/('b'*70)/('c'*50)
        binding={'bindingSha256':'a'*64,'task':'synthetic'}
        self.assertGreater(len(str(directory/(binding['bindingSha256']+'.json'))),260)
        native=Path('\\\\?\\'+str(directory/(binding['bindingSha256']+'.json')))
        self.addCleanup(native.unlink,missing_ok=True)
        task.decisions._store_task_intent(directory,binding)
        task.decisions._store_task_intent(directory,binding)
        with self.assertRaisesRegex(ValueError,'immutable task binding changed'):
            task.decisions._store_task_intent(directory,{**binding,'task':'different'})

    def bind_receipt(self,*args,**kwargs):
        return task.bind_receipt(*args,delivery=self.delivery,**kwargs)

    def test_binding_and_changed_turn_requires_coordinator_reassessment(self):
        prepared=self.prepare();self.assertEqual(prepared['decisionId'],17)
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        self.assertEqual(task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)['assessment'],
                         'coordinator-initial')
        self.turn('Please keep the same task and clarify the output.',2)
        with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
            task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)
        with patch.object(task,'_check_plan'):
            result=task.reassess(*self.arguments(),'a'*64,
                'I reviewed the new clarification and the existing task and proof remain applicable.',sessions=self.sessions)
        self.assertEqual(result['classification'],'coordinator-same-task')
        self.assertEqual(task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)['assessment'],
                         'coordinator-same-task')
        archives=list((self.host/'w2-task-bindings'/supervisor._session(SESSION)[:24]).glob('*.history'))
        self.assertTrue(archives)

    def test_turn_during_proof_binding_or_reassessment_is_rejected(self):
        self.prepare()
        with patch.object(task,'_check_plan',side_effect=lambda *a,**k:self.turn('A newer task arrives.',2)):
            with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
                self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        path,_=task._where(self.repo,'demo',self.target,SESSION,'plan-one')
        self.assertIsNone(task._read(path,SESSION)['receiptSha256'])

    def test_turn_during_reassessment_preserves_previous_binding(self):
        self.prepare()
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        path,_=task._where(self.repo,'demo',self.target,SESSION,'plan-one')
        original=path.read_bytes()
        self.turn('Clarification to review.',2)
        with patch.object(task,'_check_plan',side_effect=lambda *a,**k:self.turn('Cancel the task.',3)):
            with self.assertRaisesRegex(ValueError,'task changed while reassessing'):
                task.reassess(*self.arguments(),'a'*64,
                    'I assessed the clarification and the original task is still applicable.',sessions=self.sessions)
        self.assertEqual(path.read_bytes(),original)
        with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
            task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)

    def test_reassessment_before_plan_receipt_and_before_delivery_confirmation(self):
        self.prepare()
        self.turn('Clarify the original task before its plan.',2)
        task.reassess(*self.arguments(),None,
            'I reviewed the clarification and the same original task remains applicable.',sessions=self.sessions)
        self.assertIsNone(task.require(*self.arguments(),sessions=self.sessions)['receiptSha256'])
        with patch.object(task,'_check_plan') as check:
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
            self.turn('Clarify while plan pages are being delivered.',3)
            task.reassess(*self.arguments(),None,
                'I reviewed the clarification and the existing task and plan remain applicable.',sessions=self.sessions)
            self.assertFalse(check.call_args.kwargs['confirmed'])
        self.assertEqual(task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)['assessment'],
                         'coordinator-same-task')

    def test_turn_during_preplan_leaves_no_task_admission(self):
        result={'decisionId':17,'reused':False,'journalCommit':'a'*40,
                'taskBinding':{'bindingSha256':'b'*64},
                'baselineKind':'current-journal-not-owner-approval'}
        def concurrent_turn(*args,**kwargs):
            self.turn('Cancel before the decision is bound.',2)
            return result
        with patch.object(task.decisions,'record',side_effect=concurrent_turn):
            with self.assertRaisesRegex(ValueError,'prepare the current task again'):
                self.prepare()
        path,_=task._where(self.repo,'demo',self.target,SESSION,'plan-one')
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(ValueError,'before the plan'):
            task.require(*self.arguments(),sessions=self.sessions)

    def test_later_plan_attempt_wins_in_both_completion_orders(self):
        self.prepare()
        target=self.target['id'];session=supervisor._session(SESSION)
        token,revision,attempt_a=self.delivery
        def begin(delivery):
            task.begin_proof(*self.arguments(),delivery=delivery,sessions=self.sessions)
        def bind(receipt,delivery):
            return task.bind_receipt(*self.arguments(),receipt,delivery=delivery,sessions=self.sessions)
        begin(self.delivery)
        attempt_b=task.context_delivery.begin_plan(target,session,token,revision)
        later=(token,revision,attempt_b)
        begin(later)
        with patch.object(task,'_check_plan'):
            bind('b'*64,later)
            with self.assertRaisesRegex(ValueError,'another receipt|plan attempt changed'):
                bind('a'*64,self.delivery)
            self.assertEqual(task.require(*self.arguments(),receipt='b'*64,sessions=self.sessions)['receiptSha256'],'b'*64)
            attempt_c=task.context_delivery.begin_plan(target,session,token,revision)
            newest=(token,revision,attempt_c)
            begin(newest)
            with self.assertRaisesRegex(ValueError,'plan attempt changed'):
                bind('b'*64,later)
            bind('c'*64,newest)
            self.assertEqual(task.require(*self.arguments(),receipt='c'*64,sessions=self.sessions)['receiptSha256'],'c'*64)

    def test_fixture_marker_does_not_claim_an_unrelated_checkout(self):
        self.assertTrue(task.standard.applies_to(self.repo,self.checkout))
        with tempfile.TemporaryDirectory(prefix='agpk-other-chat-') as other:
            self.assertFalse(task.standard.applies_to(self.repo,Path(other)))
            self.assertFalse(task.standard.applies_to(Path(other),Path(other)))
        with patch.dict(os.environ, {'AGPK_W2_DISPOSABLE_FIXTURE':str(Path(tempfile.gettempdir()).resolve())}):
            self.assertTrue(task.standard.applies_to(self.repo,self.checkout))
            with self.assertRaisesRegex(ValueError,'requires isolated'):
                task.standard.require_fixture(self.repo,self.checkout)

    def test_receipt_and_session_are_exact(self):
        self.prepare()
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        with self.assertRaisesRegex(ValueError,'exact proved receipt'):
            task.require(*self.arguments(),receipt='b'*64,sessions=self.sessions)
        args=(self.repo,'demo',self.target,OTHER,'counter',self.checkout,'plan-one')
        with self.assertRaises(ValueError):task.require(*args,receipt='a'*64,sessions=self.sessions)

    def test_accepted_decision_with_changed_meaning_or_history_is_refused(self):
        self.prepare()
        path,_=task._where(self.repo,'demo',self.target,SESSION,'plan-one')
        value=task._read(path,SESSION)
        source=value['source']
        reference='codex:'+source['thread']+':'+source['message']+'\nAGPK task binding: '+'b'*64
        row={'id':17,'goal':'plan-one','scope':'counter','text':source['quote'],'status':'accepted','ref':reference}
        event={'decisionId':17,'statusFrom':'','statusTo':'accepted','actor':'primary-model','ref':reference}
        snapshot={'decisions':[row], 'decision_events':[event]}
        self.assertEqual(task._decision_rows(snapshot,value),([row],[event]))
        task._require_decision_versions(snapshot,snapshot,snapshot,value)
        rewritten={'decisions':[{**row,'updatedAt':'new'}], 'decision_events':[event]}
        with self.assertRaisesRegex(ValueError,'saved or working task decision'):
            task._require_decision_versions(snapshot,rewritten,rewritten,value)
        for changed in ({**row,'text':'A different accepted task.'}, {**row,'scope':'other'},
                        {**row,'goal':'other-plan'}, {**row,'ref':reference+'changed'}):
            with self.subTest(row=changed), self.assertRaisesRegex(ValueError,'differs from the user source'):
                task._decision_rows({'decisions':[changed],'decision_events':[event]},value)
        for changed in ({**event,'actor':'other'}, {**event,'ref':reference+'changed'},
                        {**event,'statusFrom':'proposed'}):
            with self.subTest(event=changed), self.assertRaisesRegex(ValueError,'differs from the user source'):
                task._decision_rows({'decisions':[row],'decision_events':[changed]},value)

    def test_user_turn_during_test_and_acceptance_prevents_receipt(self):
        import product_test_run as runner
        self.prepare()
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        checkout=SimpleNamespace(path=self.checkout,text=lambda *a:'')
        for number, stage in enumerate(('test','acceptance'),2):
            with self.subTest(stage=stage):
                receipt=self.root/(stage+'-receipt.json'); effects=[]
                def check():
                    task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)
                def managed(*args,prelaunch,**kwargs):
                    prelaunch();effects.append('executed')
                    self.turn('A new user instruction arrived while the check ran.',number)
                    return SimpleNamespace(returncode=0,resource_ticket='fixture')
                with patch.object(runner,'_stable',return_value=True), \
                        patch.object(runner,'_snapshot',return_value={}), \
                        patch.object(runner,'managed_run',side_effect=managed):
                    with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
                        runner.run(checkout,['fixture'],receipt,self.root/(stage+'-logs'),project_id='demo',
                                   product='counter',stage=stage,expected_commit=self.head,
                                   after_tests={'test.json':'a'*64} if stage=='acceptance' else None,
                                   verify_authorization=check)
                self.assertEqual(effects,['executed'])
                self.assertFalse(receipt.exists())
                self.assertFalse(any((self.root/(stage+'-logs')).glob('*/runner.json')))
                with patch.object(task,'_check_plan'):
                    task.reassess(*self.arguments(),'a'*64,
                        'I reviewed this clarification and the original proof is still applicable.',sessions=self.sessions)

    def test_user_turn_before_test_and_acceptance_prevents_effect(self):
        import product_test_run as runner
        self.prepare()
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        checkout=SimpleNamespace(path=self.checkout,text=lambda *a:'')
        for number,stage in enumerate(('test','acceptance'),2):
            with self.subTest(stage=stage):
                self.turn('A user instruction arrived while waiting for resources.',number)
                receipt=self.root/(stage+'-before.json');effects=[]
                def check():task.require(*self.arguments(),receipt='a'*64,sessions=self.sessions)
                def managed(*args,prelaunch,**kwargs):
                    prelaunch();effects.append('executed')
                    return SimpleNamespace(returncode=0,resource_ticket='fixture')
                with patch.object(runner,'_stable',return_value=True), \
                        patch.object(runner,'_snapshot',return_value={}), \
                        patch.object(runner,'managed_run',side_effect=managed):
                    with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
                        runner.run(checkout,['fixture'],receipt,self.root/(stage+'-before-logs'),project_id='demo',
                                   product='counter',stage=stage,expected_commit=self.head,
                                   after_tests={'test.json':'a'*64} if stage=='acceptance' else None,
                                   verify_authorization=check)
                self.assertFalse(effects);self.assertFalse(receipt.exists())
                with patch.object(task,'_check_plan'):
                    task.reassess(*self.arguments(),'a'*64,
                        'I reviewed the new instruction and the existing task remains the same.',sessions=self.sessions)

    def test_changed_turn_rejects_edit_stage_and_commit_admission(self):
        import product_bootstrap
        self.prepare()
        with patch.object(task,'_check_plan'):
            self.bind_receipt(*self.arguments(),'a'*64,sessions=self.sessions)
        target=next(x for x in supervisor.protected_targets() if x['id']==self.target['id'])
        with supervisor.database() as db:
            supervisor._record(db,target['id'],'coordinator','start','passed',self.head,None,None,session_id=SESSION)
            supervisor._record(db,target['id'],'coordinator','plan','passed',self.head,'a'*64,None,session_id=SESSION)
        gate=SimpleNamespace(graph_cli=SimpleNamespace(commit_sha=lambda *a:self.head),
            policy_at=lambda *a:{'counter':{'workflow':2}},required_checks=lambda *a:[],
            Checkout=lambda *a:object(),require_binding=lambda *a:{},
            read_selector=lambda *a:{'plan':{}},selected_documents=lambda *a:({'id':'plan-one'},{}))
        actual=task.require
        def read(*args,**kwargs):return actual(*args,**kwargs,sessions=self.sessions)
        def confirmed(*args,**kwargs):return 'a'*64 if kwargs.get('return_evidence') else 'token'
        with patch.object(task,'require',side_effect=read), patch.object(product_bootstrap,'_gate_for',return_value=gate), \
                patch.object(supervisor,'_live_plan'), \
                patch.object(task.context_delivery,'require_confirmed',side_effect=confirmed):
            self.assertEqual(supervisor.plan_admission(self.repo,'demo',target,supervisor._session(SESSION),session_id=SESSION),'')
            self.turn('The user has revised or cancelled the task.',2)
            reason=supervisor.plan_admission(self.repo,'demo',target,supervisor._session(SESSION),session_id=SESSION)
            self.assertIn('coordinator must reassess',reason)
            with self.assertRaisesRegex(ValueError,'coordinator must reassess'):
                product_bootstrap._live(self.repo,'demo',SESSION,target)



if __name__ == '__main__':unittest.main()

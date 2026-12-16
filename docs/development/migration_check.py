"""Local, synthetic migration controls. Never select a real project or session."""
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from uuid import uuid4
from importlib import import_module

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
import workspace_layout as w
import workspace_clients as clients
import cycle_supervisor as sup
import workspace_isolation as links
import chat_activity as activity


class Migration(unittest.TestCase):
    def setUp(self):
        self.box=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(self.box/'host')))
        self.product='body-slots'
        self.chat='@journal/skyrim-foundation'
        policy=dict(version=1,project='demo',products=[self.product],cacheBytes=0,
                    paths={k:k for k in ('state','journal','tmp','cache','recovery',self.product)})
        self.old,self.new=[w.Layout(policy,dict(version=1,root=str(self.box/n),checks={},entrypoints=[]))
                           for n in ('old','new')]
        self.repo=self.new.paths['journal']
        self.repo.mkdir(parents=True)
        self.old.root.mkdir()
        state=dict(project='demo',root=str(self.new.root),package=None,pins={})
        w.write(self.new.paths['state']/'activation.json',state)
        self.registry=self.box/'host/workspaces/demo.json'
        w.write(self.registry,dict(state,manifest=policy,machine=self.new.machine,journal=str(self.repo),
                activationId=str(uuid4()),expectedClients=clients.expected(self.new,{'one':self.product,'two':self.chat})))
        self.store=Mock()
        self.store.current.return_value='a'*64
        self.store.get.return_value=dict(journalCommit='b'*40,graph=dict(
            nodes=[dict(id=self.product,kind='product')],edges=[],
            sources=dict(products=[dict(id=self.product,commit='b'*40)]),
            journalGraph=dict(nodes=[dict(id=self.chat,title='fixture',kind='chat',
                sourceStatus='verified',source=dict(path='demo'))],edges=[])))
        for name,value in [('federated_graph.local_store',self.store),('workspace_layout.git','b'*40),
                           ('workspace_clients.git','b'*40),('session_drafts.context_route',None),
                           ('session_drafts.is_paused',False),('chat_activity.observe',None),
                           ('cycle_supervisor.client_event','')]:
            self.enterContext(patch(name,return_value=value))
        sys.path.insert(0,str(Path(activity.__file__).parent/'hooks'))
        self.addCleanup(sys.path.pop,0)
        self.hook=import_module('cycle-client-hook')

    def prompt(self,session='one',cwd=True):
        d=dict(session_id=session,turn_id=str(uuid4()),hook_event_name='UserPromptSubmit',prompt='help')
        if cwd:
            d['cwd']=str(self.new.root if cwd is True else cwd)
        return self.hook.handle(self.repo,'demo','codex',d)['hookSpecificOutput']['additionalContext']

    def row(self,**args):
        return next(r for r in clients.status(self.new,**args)['clients'] if r['subject']==self.product)

    def test_per_event_receipts(self):
        cfg=self.new.root/'.codex/hooks.json'
        w.write(cfg,{'hooks':{}})
        def send(event,output=None):
            data=dict(session_id='one',turn_id='turn',hook_event_name=event,cwd=str(self.new.root))
            clients.hook_event(self.repo,'demo',data,output or {})
        send('SessionStart')
        send('UserPromptSubmit',dict(hookSpecificOutput=dict(additionalContext=self.prompt())))
        self.assertEqual(self.row()['hookCycle'],'pending')
        import json
        send('PreToolUse',self.hook.deny(json.dumps(dict(product=self.product,generation='a'*64))))
        self.assertIn('Stop',self.row()['awaiting'])
        send('Stop')
        self.assertEqual(self.row()['hookCycle'],'observed')
        self.assertEqual(self.row(trusted=False)['hookCycle'],'pending')
        w.write(cfg,{'hooks':{'Stop':[]}})
        self.assertEqual(self.row()['hookCycle'],'pending')

    def cycle_event(self,event,*,generation=None,turn='turn'):
        import json
        data=dict(session_id='one',turn_id=turn,hook_event_name=event,cwd=str(self.new.root))
        output={}
        if event=='UserPromptSubmit':
            data['prompt']='help'
            output=self.hook.handle(self.repo,'demo','codex',data)
        elif generation is not None:
            output=self.hook.deny(json.dumps(dict(product=self.product,generation=generation)))
        clients.hook_event(self.repo,'demo',data,output)

    def start_cycle(self):
        w.write(self.new.root/'.codex/hooks.json',{'hooks':{}})
        self.cycle_event('SessionStart')
        self.cycle_event('UserPromptSubmit')

    def test_wrong_query_generation(self):
        self.start_cycle()
        self.cycle_event('PreToolUse',generation='c'*64)
        self.cycle_event('Stop')
        self.assertEqual(self.row()['hookCycle'],'pending')

    def test_new_prompt_cannot_update_first_tool_generation(self):
        self.start_cycle()
        self.cycle_event('PreToolUse')
        self.store.current.return_value='c'*64
        self.cycle_event('UserPromptSubmit')
        self.cycle_event('PreToolUse',generation='c'*64)
        self.cycle_event('Stop')
        self.assertEqual(self.row()['hookCycle'],'pending')

    def test_late_query_cannot_complete_stopped_cycle(self):
        self.start_cycle()
        self.cycle_event('PreToolUse')
        self.cycle_event('Stop')
        self.cycle_event('PreToolUse',generation='a'*64)
        self.assertEqual(self.row()['hookCycle'],'pending')

    def test_repeat_same_generation_keeps_intercept(self):
        self.start_cycle()
        self.cycle_event('PreToolUse',generation='a'*64)
        self.cycle_event('UserPromptSubmit')
        self.cycle_event('Stop')
        self.assertEqual(self.row()['hookCycle'],'observed')

    def test_foreign_turn_query_cannot_complete_cycle(self):
        self.start_cycle()
        self.cycle_event('PreToolUse')
        self.cycle_event('PreToolUse',generation='a'*64,turn='foreign')
        self.cycle_event('Stop')
        self.assertEqual(self.row()['hookCycle'],'pending')

    def test_both_subjects(self):
        self.assertIn(self.product,self.prompt())
        self.assertIn(self.chat,self.prompt('two'))
        self.assertEqual(clients.status(self.new)['status'],'observed')

    def test_first_tool_fallback_is_separate(self):
        context=activity.prompt_context(self.repo,'demo',dict(session_id='two',cwd=str(self.new.root)),
                                       None,event='pre-tool')
        self.assertIn(self.chat,context)
        self.assertTrue(all(r['state']=='pending' for r in clients.status(self.new)['clients']))

    def test_missing_graph_after_success(self):
        self.prompt()
        self.store.current.return_value=None
        self.prompt()
        self.store.current.return_value='a'*64
        self.assertIn('context-unavailable',self.row()['reasons'])

    def test_restart_after_wrong_directory(self):
        self.prompt()
        self.prompt(cwd=self.old.root)
        self.assertIn('outside',self.row()['reasons'][0])
        self.prompt()
        self.assertEqual(self.row()['state'],'observed')

    def test_missing_cwd(self):
        self.assertIn('Missing client cwd',self.prompt(cwd=None))

    def test_interrupted(self):
        self.prompt()
        clients.attempt('demo',dict(session_id='one'),None)
        self.assertEqual(self.row()['reasons'],['prompt-started-no-output'])

    def test_replacement(self):
        status=clients.status(self.new)
        spec=dict(previous=clients.identity('one'),replacement='three',activation=status['activation'])
        clients.replace_client(self.new,**spec)
        self.assertIn(clients.identity('one'),w.read(self.registry)['expectedClients'])
        clients.replace_client(self.new,apply=True,**spec)
        self.prompt('three')
        self.assertEqual(self.row()['state'],'observed')
        self.assertEqual(w.read(self.registry)['expectedClients'][clients.identity('two')],self.chat)

    def test_generation(self):
        self.prompt()
        self.store.current.return_value='c'*64
        self.assertEqual(self.row()['state'],'stale')

    def test_legacy_router(self):
        self.assertIn('different-handler',self.row(handler=str(self.old.root/'router'))['reasons'])

    def test_trust_unknown(self):
        self.assertEqual(self.row()['reasons'],['no-prompt-evidence'])

    def test_explicit_trust_loss(self):
        self.assertIn('client-reports-untrusted',self.row(trusted=False)['reasons'])

    def test_project(self):
        self.assertIn('project-mismatch',self.row(clientProject='other')['reasons'])

    def test_sha(self):
        self.store.get.return_value['graph']['sources']['products'][0]['commit']='0'*40
        self.assertIn('product-sha-mismatch',self.row()['reasons'])

    def test_unavailable(self):
        self.store.current.return_value=None
        self.assertIn('graph-unavailable',self.row()['reasons'])

    def test_administration(self):
        import_module('graph-chat').execute(self.repo,'demo',['admin-context',self.chat],None)
        self.assertEqual(self.row()['state'],'pending')

    def test_old_write(self):
        with patch.object(Path,'cwd',return_value=self.old.root),self.assertRaisesRegex(ValueError,'outside'):
            import_module('graph-chat').execute(self.repo,'demo',['graph-result','demo'],'one')

    def git_fixture(self):
        import subprocess
        from hashlib import sha256
        env={k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.enterContext(patch.dict(os.environ,env,clear=True))
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.repo),'-c','core.hooksPath='+str(self.box/'unused'),
                '-c','commit.gpgsign=false',*args],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        git('init','-q')
        git('config','core.autocrlf','true')
        git('config','filter.lfs.clean','git-lfs clean -- %f')
        raw=b'x'*4096
        pointer=('version https://git-lfs.github.com/spec/v1\noid sha256:'+sha256(raw).hexdigest()+'\nsize 4096\n').encode()
        (self.repo/'sample.bin').write_bytes(pointer)
        (self.repo/'note').write_bytes(b'line\r\n')

        (self.repo/'.gitattributes').write_bytes(b'*.bin filter=lfs -text\r\n')
        git('add','.gitattributes','sample.bin','note')
        git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        (self.repo/'sample.bin').write_bytes(raw)
        return git

    def test_normalized(self):
        from workspace_upgrade import _offline,_drafts
        self.git_fixture()
        with _offline():
            self.assertEqual(_drafts(self.repo)['changes'],[])

    def test_changed_lfs_bytes(self):
        from workspace_upgrade import _offline,_drafts
        self.git_fixture()
        (self.repo/'sample.bin').write_bytes(b'y'*4096)
        with _offline():
            state=_drafts(self.repo)
        self.assertEqual([(r['path'],r['xy']) for r in state['changes']],[('sample.bin',' M')])

    def test_two_layers(self):
        from workspace_upgrade import _offline,_drafts
        git=self.git_fixture()
        f=self.repo/'note'
        f.write_bytes(b'staged')
        git('add','note')
        f.write_bytes(b'working')
        with _offline():
            state=_drafts(self.repo)
        self.assertEqual([(r['path'],r['xy']) for r in state['changes']],[('note','MM')])

    def test_unapproved_filter(self):
        from workspace_upgrade import _offline,_drafts
        self.git_fixture()('config','filter.untrusted.clean','false')
        with _offline(),self.assertRaisesRegex(ValueError,'filter.untrusted.clean'):
            _drafts(self.repo)

    def test_long_link(self):
        src=self.old.paths['journal']/('long'*41)/('long'*41)
        links._extended(src).mkdir(parents=True)
        import shutil
        self.addCleanup(shutil.rmtree,links._extended(src))
        link=links._extended(src/'file')
        link.write_bytes(b'bytes')
        os.link(link,links._extended(src/'alias'))
        os.link(link,self.repo/'renamed')
        self.assertEqual(len(links.inspect_links(self.old,self.new)['paths'][0]['sources']),2)

    def test_external_and_missing(self):
        for name in ['outside','broken']:
            dst=self.box/name
            dst.mkdir()
            if os.name=='nt':
                import _winapi
                _winapi.CreateJunction(str(dst),str(self.repo/name))
            else:
                (self.repo/name).symlink_to(dst,target_is_directory=True)
            if name=='broken':
                dst.rmdir()
        result=links.inspect_links(self.old,self.new,report=True)
        self.assertEqual(len(result['coverage']['destination']['skipped']),2)
        with self.assertRaises(ValueError):
            links.require_separate(self.old,self.new)

    def test_mutation(self):
        f=self.repo/'file'
        f.write_bytes(b'v')
        saved=links._extended
        def change(p):
            if p==f:
                p.write_bytes(p.read_bytes()+b'x')
            return saved(p)
        with patch.object(links,'_extended',change),self.assertRaisesRegex(ValueError,'changed'):
            links.require_separate(self.old,self.new)

    def target(self):
        sup.enable(self.repo,'demo')
        sup.register(self.repo,'demo','app',self.old.root,'a'*40,False)
        return sup.observations(self.repo,'demo')[0]['id']

    def test_reversible(self):
        target=self.target()
        def run(action,token=None):
            return sup.observations(self.repo,'demo',target=target,action=action,preview=token)
        token=run('suspend')['preview']
        run('suspend',token)
        self.assertEqual(run('suspend',token)['status'],'unchanged')
        self.assertEqual(sup.status(self.repo,'demo')['products'],[])
        run('resume',run('resume')['preview'])
        self.assertEqual(len(sup.status(self.repo,'demo')['products']),1)

    def test_open_job(self):
        target=self.target()
        with sup.database() as db:
            sup._record(db,target,'local-agent','developer','running',None,None,'test')
        with self.assertRaisesRegex(ValueError,'Open job'):
            sup.observations(self.repo,'demo',target=target,action='suspend')

    def test_retained_history(self):
        target=self.target()
        with sup.database() as db:
            sup._record(db,target,'local-agent','developer','passed',None,None,'test')
        def act(action):
            spec=dict(target=target,action=action)
            token=sup.observations(self.repo,'demo',**spec)['preview']
            sup.observations(self.repo,'demo',**spec,preview=token)
        act('suspend')
        act('resume')
        self.assertEqual(sup.status(self.repo,'demo')['products'][0]['events'][0]['run'],'test')

    def test_competing_session(self):
        target=self.target()
        token=sup.observations(self.repo,'demo',target=target,action='suspend')['preview']
        with sup.database() as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?)",(sup._path(self.repo),'demo','codex','s','t','UserPromptSubmit',1))
        with self.assertRaisesRegex(ValueError,'Open client'):
            sup.observations(self.repo,'demo',target=target,action='suspend',preview=token)


if __name__=='__main__':
    unittest.main(verbosity=2)

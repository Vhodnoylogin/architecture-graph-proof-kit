"""Exercise real route records, real draft bytes and failure at both publication boundaries."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3]/'deploy/tools'
sys.path.insert(0,str(TOOLS))
import workspace_upgrade as upgrade
from workspace_layout import Layout, active, git, read, write


class PackageSwitchTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.host = self.base/'host'
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(self.host)))
        self.enterContext(upgrade._offline())
        self.registry = self.host/'workspaces/demo.json'
        self.record = self.host/'workspaces/switches/attempt.json'
        self.old,self.new = [self.layout(name) for name in ['before','candidate']]
        self.snapshot = dict(project='demo',root=str(self.new.root),package=None,pins={})
        self.route = dict(upgrade._route(self.new,self.snapshot),switch='attempt',
                          direction='upgrade',rehearsal='pinned')
        before = dict(self.snapshot,root=str(self.old.root),package='old',pins={'client':'old'})
        write(self.old.paths['state']/'activation.json',before)
        write(self.registry,upgrade._route(self.old,before))

    def test_context_rejects_unregistered_session(self):
        from workspace_clients import registered_context
        with self.assertRaisesRegex(ValueError,'Register this client'):
            registered_context(self.old,'unknown')

    def layout(self,name):
        return Layout(dict(project='demo',version=1,products=[],cacheBytes=0,
                           paths=dict(journal='book',state='state',tmp='tmp',cache='cache',recovery='backup')),
                      dict(version=1,root=str(self.base/name),checks={},entrypoints=[]))

    def publish(self,verify=lambda:None):
        upgrade._publish(self.registry,self.new,self.snapshot,self.route,self.record,verify)

    def test_real_process_exit_during_publication(self):
        def crash(after):
            args = [sys.executable,'-B','-c',"""
import json,sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import workspace_upgrade as u
state=json.loads(sys.argv[2])
layout=u.Layout(state['manifest'],state['machine'])
registry,record=map(Path,sys.argv[3:5])
def write(p,x):
    if p==record: os._exit(32)
    original(p,x)
def check():
    if sys.argv[5]=='before': os._exit(31)
original=u.write
u.write=write
u._publish(registry,layout,state,state,record,check)
""",str(TOOLS),upgrade.trial.graph.compact(self.route),str(self.registry),str(self.record),after]
            return subprocess.run(args,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).returncode
        self.assertEqual(crash('before'),31)
        self.assertEqual(active('demo').root,self.old.root)
        self.assertEqual(crash('after'),32)
        self.assertEqual(active('demo').root,self.new.root)
        self.assertFalse(self.record.exists())
        args = dict(originalMachine=self.old.machine,receipt='unused',sha256='pinned',
                    direction='upgrade',apply=True,preview='attempt')
        self.assertTrue(upgrade.switch(self.new,**args)['recovered'])
        self.assertEqual(read(self.record)['route'],self.route)
        self.assertTrue(upgrade.switch(self.new,**args)['recovered'])

    def test_late_write_before_publication_keeps_original(self):
        def changed():
            raise ValueError('Source advanced')
        with self.assertRaisesRegex(ValueError,'advanced'):
            self.publish(changed)
        self.assertEqual(active('demo').root,self.old.root)
        self.assertFalse(self.record.exists())

    def test_pending_task_does_not_change_route(self):
        for phase in ['starting','active','cleaning','interrupted']:
            write(self.old.paths['state']/'tasks/task.json',dict(phase=phase))
            with self.assertRaisesRegex(ValueError,'open tasks'):
                upgrade._idle(self.old)
        write(self.old.paths['state']/'tasks/task.json',dict(phase='done'))
        upgrade._idle(self.old)
        self.assertEqual(active('demo').root,self.old.root)

    def test_nested_or_different_project_does_not_replace_route(self):
        nested = Layout(self.new.manifest,dict(self.new.machine,root=str(self.old.root/'inside')))
        with self.assertRaisesRegex(ValueError,'non-nested'):
            upgrade._independent(self.old,nested)
        other = Layout(dict(self.new.manifest,project='other'),self.new.machine)
        with self.assertRaisesRegex(ValueError,'same project'):
            upgrade._independent(self.old,other)

    def test_containment_is_rejected_in_both_directions_and_on_equal_roots(self):
        outer = Layout(self.old.manifest,dict(self.old.machine,root=str(self.base/'outer')))
        inner = Layout(self.new.manifest,dict(self.new.machine,root=str(outer.root/'inner')))
        for a,b in ((outer,inner),(inner,outer),(outer,outer)):
            with self.assertRaises(ValueError):
                upgrade._independent(a,b)

    def test_same_status_cannot_mask_same_size_draft_or_index_change(self):
        repo = self.old.paths['journal']
        repo.mkdir(parents=True)
        git(repo,'init','-b','projects/demo')
        git(repo,'-c','user.name=Test','-c','user.email=fixture@example.invalid',
            'commit','--allow-empty','-m','initial')
        (repo/'file').write_bytes(b'aa')
        git(repo,'add','file')
        (repo/'file').write_bytes(b'bb')
        original = upgrade._drafts(repo)
        (repo/'file').write_bytes(b'cc')
        self.assertNotEqual(original,upgrade._drafts(repo))
        git(repo,'add','file')
        (repo/'file').write_bytes(b'bb')
        other = upgrade._drafts(repo)
        self.assertNotEqual(original['index'],other['index'])
        self.assertEqual(original['changes'][0]['xy'],other['changes'][0]['xy'])
        self.assertEqual(git(repo,'show',':file'),'cc')
        self.assertEqual((repo/'file').read_bytes(),b'bb')

    def test_stale_or_duplicate_client_entrypoint_is_reported(self):
        repo = self.new.paths['journal']
        write(repo.parent/'local/paths.json',dict(projectId='demo',aiAdapter='codex'))
        repo.mkdir()
        (repo.parent/'AGENTS.md').write_text((repo/'AI.md').as_posix(),encoding='utf8')
        path = repo.parent/'.codex/hooks.json'
        def hooks(source):
            h = {}
            upgrade.cycle_supervisor.add_client_hooks(h,source,'demo','codex',sys.executable)
            write(path,dict(hooks=h))
            return h
        hooks(self.old.paths['journal'])
        with self.assertRaisesRegex(ValueError,'stale client'):
            upgrade._client_files(repo,'demo')
        h = hooks(repo)
        self.assertTrue(upgrade._client_files(repo,'demo')['supervised'])
        h['SessionStart'] *= 2
        write(path,dict(hooks=h))
        with self.assertRaisesRegex(ValueError,'duplicate'):
            upgrade._client_files(repo,'demo')
        h = hooks(repo)
        del h['UserPromptSubmit']
        write(path,dict(hooks=h))
        with self.assertRaisesRegex(ValueError,'incomplete'):
            upgrade._client_files(repo,'demo')
        for flag in ('--journal','--project','--client'):
            h = hooks(repo)
            handler = h['PreToolUse'][0]['hooks'][0]
            handler['command'] = handler['command'].replace(flag+' ',flag+' old-')
            write(path,dict(hooks=h))
            with self.assertRaisesRegex(ValueError,'stale client'):
                upgrade._client_files(repo,'demo')

    def test_ack_preserves_previous_route_and_detects_edited_client(self):
        from workspace_layout import session_issue
        prev = read(self.registry)
        write(self.record,dict(status='prepared',previous=prev,route=self.route))
        prior = self.old.paths['state']/'activation.json'
        old_map = self.old.root/'AGENTS.md'
        draft = self.old.paths['journal']/'note'
        draft.parent.mkdir()
        draft.write_bytes(b'uncommitted')
        old_map.write_bytes(b'old client')
        self.new.root.mkdir()
        (self.new.root/'AGENTS.md').write_bytes(b'new client')
        self.snapshot['clientFiles'] = upgrade._client_files(self.new.paths['journal'],'demo')
        self.assertIn('AGENTS.md', self.snapshot['clientFiles'])
        files = [prior,old_map,draft]
        before = [p.read_bytes() for p in files]
        for operation in (self.publish, lambda: upgrade._ack(self.record,self.route)):
            operation()
            self.assertEqual(read(self.record).get('previous'),prev)
            self.assertEqual([p.read_bytes() for p in files],before)
            self.assertEqual(active('demo').root,self.new.root)
        self.assertIsNone(session_issue(self.new.paths['journal'],'demo'))
        (self.new.root/'AGENTS.md').write_text('late',encoding='utf8')
        self.assertIn('bindings changed',session_issue(self.new.paths['journal'],'demo'))

    def test_graph_destination_is_separate_from_live_files(self):
        other = Layout(self.new.manifest,dict(self.new.machine,external={'graph':str(self.old.root/'graph')}))
        with self.assertRaisesRegex(ValueError,'independent candidate'):
            upgrade._independent(self.old,other)

    def test_graph_cannot_be_staged_in_an_unrelated_third_root(self):
        other = Layout(self.new.manifest,dict(self.new.machine,external={'graph':str(self.base/'elsewhere')}))
        with self.assertRaises(ValueError):
            upgrade._independent(self.old,other)

    def test_foreign_or_modified_receipt_is_not_authority(self):
        path = self.base/'trial.json'
        write(path,dict(version=1,status='rehearsed',project='foreign'))
        with self.assertRaisesRegex(ValueError,'exact upgrade'):
            upgrade._receipt(path,'0'*64,'demo')
        with self.assertRaisesRegex(ValueError,'recovery'):
            upgrade._receipt(path,upgrade.digest(path),'demo')

"""Run standalone with Python 3.12. No host registry or project installation required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import itertools
import os
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
import workflow_entry as w
import workflow_client as client


class Controls(unittest.TestCase):
    def test_decision_table(self):
        outcomes='absent inaccessible broken pending failed counterexample passed stale'.split()
        for current,a,b in itertools.product((False,True),outcomes,outcomes):
            expected='prepare'
            if current and (a,b)==('passed','passed'):
                expected='model-checked'
            elif current and (a,b) in [('absent','passed'),('passed','absent'),('absent','absent')]:
                expected='unverified'
            with self.subTest(current=current,a=a,b=b):
                self.assertEqual(w.decide(current,a,b),expected)

    def test_unusable_lean(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ,AGPK_HOST_STATE=folder):
            repo=Path(folder).resolve()/'repo'
            w.write(repo.parent/'local/architecture-lean.json',dict(path=str(repo/'missing'),sha256='0'*64))
            self.assertEqual(w.probe(repo,'4.29.1')['lean'][0],'inaccessible')

    def test_missing_configured_python(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ,AGPK_HOST_STATE=folder):
            repo=Path(folder).resolve()/'repo'
            config=repo.parent/'config.json'
            w.write(config,dict(version=1,z3=dict(python=str(repo/'missing'))))
            with patch.dict(os.environ,AI_TOOL_RUNTIME_CONFIG=str(config)):
                self.assertEqual(w.probe(repo,'4.29.1')['z3'][0],'inaccessible')

    def test_lean_error_is_not_absence(self):
        binding={'lean':('available',{}),'z3':('absent',None)}
        with patch.object(w.architecture,'verify',side_effect=ValueError('proof failed')):
            states,_,_=w.run_checks(None,'demo',{},({},[],({},{})),binding)
            self.assertEqual(states['lean'],'failed')

    def test_lean_crash(self):
        binding={'lean':('available',{}),'z3':('absent',None)}
        with patch.object(w.architecture,'verify',side_effect=OSError('broken')):
            states,_,_=w.run_checks(None,'demo',{},({},[],({},{})),binding)
            self.assertEqual(states['lean'],'broken')

    def test_lean_permission(self):
        binding={'lean':('available',{}),'z3':('absent',None)}
        with patch.object(w.architecture,'verify',side_effect=PermissionError()):
            states,_,_=w.run_checks(None,'demo',{},({},[],({},{})),binding)
            self.assertEqual(states['lean'],'inaccessible')

    def test_move(self):
        self.assertEqual(client.targets(dict(tool_name='apply_patch',tool_input=dict(
            input='*** Update File: tests/a.py\n*** Move to: src/a.py'))),['tests/a.py','src/a.py'])

    def test_ordinary_checkpoint(self):
        self.assertEqual(client.targets(dict(tool_name='Bash',tool_input=dict(command='git commit -m patch'))),[])

    def test_w2(self):
        self.assertNotIn('formal',w.guidance(dict(workflow=2,requiredChecks=['test']),'app'))

    def test_retention_never_supplies_a_plan(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/admin/tools/tests'))
        from test_workspace_lifecycle import WorkspaceTest
        fixture=WorkspaceTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.layout.machine['acceptedPolicy']='test'
        fixture.layout.paths['operations']=fixture.dir/'operations'
        fixture.layout.paths['operations'].mkdir()
        with patch('workspace_operations.review',return_value={'objects':[]}):
            state=fixture.task.start(['app'],'inspect')
        self.assertTrue(state['planNeeded'])

    def managed(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/admin/tools/tests'))
        from test_workspace_lifecycle import WorkspaceTest
        fixture=WorkspaceTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        repo=fixture.paths['journal']
        w.write(repo/'projects/demo/knowledge/product-controls.json',
                dict(version=1,products={'app':dict(workflow=4,requiredChecks=['test'])}))
        w.git(repo,'add','projects')
        w.git(repo,'commit','-m','Enroll app')
        fixture.publish()
        fixture.start()
        return fixture

    def test_external_write_is_visible(self):
        from workspace_monitor import report
        f=self.managed()
        (f.paths['app']/'f').write_bytes(b'changed outside hook')
        self.assertIn('source-before-model',[r['code'] for r in report(f.layout,'s')])

    def test_checkpoint_without_preflight_cannot_complete(self):
        f=self.managed()
        (f.paths['app']/'f').write_bytes(b'draft')
        w.git(f.paths['app'],'commit','-am','Save draft')
        f.publish()
        with self.assertRaisesRegex(ValueError,'without preflight'):
            f.task.end(f.results,apply=True)

    def test_debt_descendant_stays_unverified(self):
        f=self.managed()
        repo=f.paths['journal']
        state=f.task.load()
        base=state['context']['contexts']['app']['commit']
        debt=dict(status='unverified',baseline=base,fields=dict(product='app'),plan='demo',
                  missing=['lean'],requirements=['r'],obligations=['o'],tests=['t'])
        dest=w.record_path(repo,'demo','app',w.fingerprint(debt))
        w.write(dest,debt)
        w.git(repo,'add','projects')
        w.git(repo,'commit','-m','Save debt')
        state['workflowEntry']={'app':dict(debt,sha256=w.digest(dest),debt=dest.relative_to(repo).as_posix())}
        f.task.save(state)
        (f.paths['app']/'f').write_bytes(b'draft')
        w.git(f.paths['app'],'commit','-am','Save draft')
        w.retain_revision(f.task,'app')
        w.git(repo,'add','projects')
        w.git(repo,'commit','-m','Save debt revision')
        f.publish()
        self.assertEqual(f.task.end(f.results,apply=True)['workflow']['app'],'unverified')

    def test_assignment(self):
        class Layout:
            paths={'journal':None}
            project='demo'
        with self.assertRaisesRegex(ValueError,'preflight'):
            w.validate(Layout(),dict(plan='assignment',phase='active'),'app',None,['app.py'])


if __name__=='__main__':
    unittest.main()

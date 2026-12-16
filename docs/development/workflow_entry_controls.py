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

    def test_assignment(self):
        class Layout:
            paths={'journal':None}
            project='demo'
        with self.assertRaisesRegex(ValueError,'preflight'):
            w.validate(Layout(),dict(plan='assignment',phase='active'),'app',None,['app.py'])


if __name__=='__main__':
    unittest.main()

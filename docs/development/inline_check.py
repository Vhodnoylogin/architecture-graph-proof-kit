"""Exercise the main assignment command with a real disposable Git journal."""
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
import workspace
import journal_assignment as assignments
from federated_graph_sources import GitTree
from federated_journal import load
from test_design import verify_saved


class Inline(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = root/'journal'
        self.app = root/'app'
        for repo in (self.repo,self.app):
            repo.mkdir()
            self.git(repo,'init','-q','-b','projects/demo')
            for key,val in [('user.name','Demo'),('user.email','demo@example.invalid'),
                            ('commit.gpgsign','false'),('core.autocrlf','false'),
                            ('core.hooksPath',str(root/'empty'))]:
                self.git(repo,'config',key,val)
        self.prefix = 'projects/demo/'
        self.index = self.prefix+'index/journal-graph.json'
        path = self.repo/self.index
        path.parent.mkdir(parents=True)
        from hashlib import sha256
        source = dict(path='report.md',sha256=sha256(b'Report').hexdigest())
        (self.repo/self.prefix/'report.md').write_bytes(b'Report')
        path.write_text(json.dumps(dict(project='demo',version=1,edges=[],nodes=[
            dict(id='demo',kind='project',title='Demo',source=source)])))
        for repo in (self.repo,self.app):
            self.git(repo,'add','.')
            self.git(repo,'commit','-qm','base','--allow-empty')
        self.state = dict(phase='active', products=['app'])
        (root/'state').mkdir()
        self.task = SimpleNamespace(id='trial',layout=SimpleNamespace(project='demo',
            manifest={'products':['app']},paths={'state':root/'state','journal':self.repo,'app':self.app}),
            locked=nullcontext, load=lambda:self.state, save=self.state.update)
        def save(repo,scope,message,updates):
            for name,data in updates.items():
                (repo/name).parent.mkdir(parents=True,exist_ok=True)
                (repo/name).write_bytes(data)
            self.git(repo,'add','.')
            self.git(repo,'commit','-qm',message)
        self.enterContext(patch('workspace_checkpoint._save_local',side_effect=save))
        self.enterContext(patch('workspace_checkpoint.writer',return_value=nullcontext()))
        self.enterContext(patch('workspace_task.scope',side_effect=lambda *_:dict(
            journal=self.head(),contexts={'app':{'commit':self.pin()}})))
        self.enterContext(patch('workspace_checkpoint.refresh',side_effect=lambda *_:
            dict(graph=dict(journalGraph=self.graph()))))
        self.plan = dict(id='limit',title='Limit',origin='One to three',
            steps=[dict(id='implement',title='Implement',products=['app'],checks={'verify':'Check'})],
            interval=dict(input='x',lower=1,upper=3,rejection='unchanged',source='goal'),
            tests=[dict(id='limit-test',profile='integer',setup='New counter',
                        observe='Read decision',restore='Discard')])

    @staticmethod
    def git(repo,*args):
        return subprocess.check_output(['git','-C',str(repo),*args]).decode().strip()

    def pin(self):
        return self.git(self.app,'rev-parse','HEAD')

    def head(self):
        return self.git(self.repo,'rev-parse','HEAD')

    def graph(self):
        return load(GitTree(self.repo,self.head()),'demo',{'app':self.pin()})

    def command(self,**opts):
        return workspace.task_command(self.task,'assignment',dict(self.plan,**opts),
                                      SimpleNamespace(apply='testsSha256' in opts))

    def apply(self):
        return self.command(testsSha256=self.command()['testsSha256'])

    def test_preview_does_not_write(self):
        base = self.head()
        self.command()
        self.assertEqual(base,self.head())

    def test_one_commit(self):
        base = self.head()
        self.apply()
        self.assertEqual(self.git(self.repo,'rev-parse','HEAD^'),base)

    def test_main_stays_active(self):
        self.apply()
        self.assertEqual(self.state['plan'],'limit')

    def test_replay(self):
        spec, = self.apply()['tests']
        tree = GitTree(self.repo,self.head())
        self.assertEqual(verify_saved(tree,self.prefix,json.loads(tree.blob(self.index)),
                        'limit-test',{'app':self.pin()},spec['sha256']),spec)

    def test_changed_product(self):
        preview = self.command()
        self.git(self.app,'commit','-qm','advance','--allow-empty')
        with self.assertRaisesRegex(ValueError,'Preview'):
            self.command(testsSha256=preview['testsSha256'])

    def test_missing_rule(self):
        del self.plan['interval']
        self.plan['reasoning'] = dict(goals=['allow'],changes=[
            dict(id='r',op='add',when=['ready'],then='allow',source='goal')])
        req, = self.plan['tests']
        del req['profile']
        req.update(inputs=['ready'],outcome='allow')
        self.assertEqual(self.apply()['assignment']['testing'][0]['status'],'needs-analysis')

    def test_attach_to_parent(self):
        spec, = self.apply()['tests']
        child = __import__('test_design').assignment(spec)
        check, = child['steps'][0]['checks']
        index = json.loads((self.repo/self.index).read_bytes())
        assignments.attach(index,self.state,[check],'result')
        self.assertIn(dict(source=check,relation='satisfied-by',target='result'),index['edges'])


if __name__=='__main__':
    unittest.main()

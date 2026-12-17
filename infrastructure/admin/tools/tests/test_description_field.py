"""Run the public workspace CLI against local product and journal repositories."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

from test_product_description import document, reviews
import product_description as api
from workspace_layout import Layout, write
from workspace_task import Task, fingerprint


def commit(repo):
    subprocess.run(['git','-C',str(repo),'add','.'],check=True)
    subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                    'commit','-qm','snapshot'],check=True)
    return api.clean(repo)


class Field(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base
        self.env = dict(os.environ, AGPK_HOST_STATE=str(base/'host'), PYTHONDONTWRITEBYTECODE='1')
        roles = 'state tmp cache recovery journal billing'.split()
        manifest = dict(project='sample',version=1,paths={r:r for r in roles},products=['billing'],cacheBytes=0)
        machine = dict(version=1,root=str(base))
        self.layout = Layout(manifest,machine)
        write(base/'m.json',manifest)
        write(base/'b.json',machine)
        self.repo = base/'billing'
        self.j = base/'journal'
        for repo in (self.repo,self.j):
            subprocess.run(['git','init','-q','-b','projects/sample',str(repo)],check=True)
        (self.repo/'src').mkdir()
        (self.repo/'src/billing.py').write_bytes(b'print(10)\n')
        sha = commit(self.repo)
        doc = document()
        doc.update(base=sha,dependencies={},adapter='console')
        self.doc = doc
        exe = Path(sys.executable).resolve()
        argv = [str(exe),'-I','src/billing.py']
        write(base/'state/interfaces/billing/console.json',dict(argv=argv))
        adapter = dict(commandHash=api.digest([hashlib.sha256(exe.read_bytes()).hexdigest(),argv[1:]]),
                       stdoutHash=hashlib.sha256(('30'+os.linesep).encode()).hexdigest(),
                       interface='CLI',scenario='Bill three seats',criteria='Print 30',
                       limitations='Only three seats',environment='Local Python')
        write(self.j/'projects/sample/architecture/descriptions.json',
              dict(version=1,products=dict(billing=dict(console=adapter))))
        self.state = dict(id='seats',project='sample',phase='active',instance='a'*32,
                          products=['billing'],objective=doc['request'],binding=fingerprint([manifest,machine]),
                          context=dict(journal=commit(self.j),contexts=dict(billing=dict(commit=sha))))
        self.state['descriptions']=api.adoption(self.layout,self.state)
        self.task = Task(self.layout,'seats','owner')
        self.state['owner']=self.task.owner
        self.task.save(self.state)
        self.previous = None

    def cli(self, **data):
        write(self.root/'data.json',dict(data,product='billing',previous=self.previous))
        result = subprocess.run([sys.executable,str(Path(api.__file__).with_name('workspace.py')),
            '--manifest',str(self.root/'m.json'),'--machine',str(self.root/'b.json'),
            '--session','owner','--task','seats','--apply','--input',str(self.root/'data.json'),
            'description'],env=self.env,capture_output=True,text=True)
        if result.returncode:
            raise ValueError(result.stderr+result.stdout)
        out = json.loads(result.stdout)
        self.previous = out['previous']
        return out

    def prepare(self, skipped=False):
        rows = reviews(self.doc)
        if skipped:
            rows[1].update(status='skipped',reason='Offline')
        out = self.cli(action='review',document=self.doc,reviews=rows)
        commit(self.j)
        return out

    def test_recovery(self):
        self.prepare(True)
        self.assertEqual(self.cli()['events'][0]['review']['limitations'][0]['check'],'formal')

    def test_replay(self):
        self.prepare(True)
        self.assertEqual(self.prepare()['status'],'checked')

    def test_dirty(self):
        (self.repo/'draft').write_bytes(b'x')
        with self.assertRaisesRegex(ValueError,'preserve'):
            self.prepare()

    def test_field(self):
        out = self.prepare()
        code = self.repo/'src/billing.py'
        code.write_bytes(b'print(3*10)\n')
        sha = commit(self.repo)
        results = {t['id']:dict(test=api.digest(t),status='skipped',reason='No test runner',
                               commit=sha) for t in self.doc['tests']}
        self.cli(action='finish',spec=api.digest(out['spec']),commit=sha,results=results,field={},
                 technical={'src/billing.py':dict(module='pricing',symbol='print',interface='cli',
                                                  requirement='price')})
        commit(self.j)
        api.gate(self.layout,self.task.load())
        graph = self.cli()['events'][-1]['result']['graph']
        self.assertEqual(graph['nodes']['field']['status'],'passed')

    def test_previous_revision_cannot_block_new_subject(self):
        self.doc['subject']='pricing'
        self.prepare()
        path = next(self.j.rglob('a'*32+'.json'))
        rows = json.loads(path.read_bytes())
        def put_result(path, sha, status):
            result = dict(commit=sha,status=status)
            write(path, rows+[dict(version=1,previous=api.digest(rows[-1]),
                                   policy=rows[-1]['policy'],result=result)])
        put_result(path, 'c'*40, 'limited')
        put_result(path.with_name('b'*32+'.json'), 'd'*40, 'checked')
        api.require_issue_result(self.layout,'billing','pricing',commit(self.j),'d'*40)

    def test_matching_actual_and_fault_rejected(self):
        case = dict(expected='30',oracle='Three seats cost thirty')
        proof = dict(observed=case['oracle'],actual='30',negative='30',
                     command='run',runner='example',outcome='assertion-failed')
        with self.assertRaisesRegex(ValueError,'control'):
            api.control(case,proof)

"""Check the journal plan independently of product registration or release controls."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
from journal_assignment import prepare,progress,attach


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.index = dict(project='demo',nodes=[],edges=[])
        self.plan = dict(id='main-task',title='Investigate',origin='owner message',
            steps=[dict(id='read',title='Study',checks={'report':'Find inputs'}),
                   dict(id='change',title='Implement',checks={'test':'Run tests'},
                        requires=['read'],products=['lib'])])
        self.task = dict(plan='main-task',products=[])

    def view(self, stale=None):
        nodes = [dict(n,id='@journal/'+n['id'],sourceStatus='stale' if n['id']==stale else 'verified')
                 for n in self.index['nodes']]
        edges = [dict(source_id='@journal/'+e['source'],relation=e['relation'],
                      target_id=e['target'][7:] if e['target'].startswith('@graph/') else '@journal/'+e['target'])
                 for e in self.index['edges']]
        return progress(dict(nodes=nodes,edges=edges))

    def test_preserve_original_after_side_work(self):
        prepare(self.index,self.plan,['lib'])
        prepare(self.index,dict(id='backup',sideOf='main-task',title='Backup',origin='second message',
            steps=[dict(id='export',title='Export',checks={'copy':'Copy'})]),['lib'])
        self.index['nodes'].append(dict(id='result',kind='evidence'))
        attach(self.index,dict(plan='backup',products=[]),['copy'],'result')
        main,side = self.view()
        self.assertEqual(main['ready'],['@journal/read'])
        self.assertTrue(side['allRecorded'])
        self.assertFalse(main['allRecorded'])

    def test_restore_first_missing_evidence(self):
        for _ in range(2):
            prepare(self.index,self.plan,['lib'])
        self.index['nodes'].append(dict(id='finding',kind='evidence'))
        attach(self.index,self.task,['report'],'finding')
        self.assertEqual(self.view()[0]['ready'],['@journal/change'])
        with self.assertRaises(ValueError):
            attach(self.index,self.task,['test'],'finding')
        self.assertEqual(self.view('finding')[0]['ready'],['@journal/read'])
        self.assertEqual(self.view('report')[0]['stages'][0]['state'],'ready')
        self.assertFalse(self.view('read')[0]['allRecorded'])

    def test_reject_cycle_and_missing_prerequisite(self):
        for name in ('change','absent'):
            self.plan['steps'][0]['requires']=[name]
            with self.assertRaises(ValueError):
                prepare(self.index,self.plan,['lib'])

    def test_reject_duplicate_identity(self):
        self.plan['steps'][0]['checks'] = {'test':'Reused'}
        with self.assertRaises(ValueError):
            prepare(self.index,self.plan,['lib'])

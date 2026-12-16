"""Fault controls for one task report over preserved native drafts."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
from dependency_graph import compact, digest
from scoped_save import _task_delta, _retained_report


def encode(data):
    return compact(data).encode()


class Retained(unittest.TestCase):
    def setUp(self):
        prefix = 'projects/demo/'
        self.key = 'task-'+'a'*32
        self.report = prefix+'knowledge/task-results/'+self.key+'.json'
        self.graph = prefix+'index/journal-graph.json'
        self.path = prefix+'index/graph-sources.json'
        self.old = dict(version=1,project='demo',nodes=[dict(kind='project',id='demo')],edges=[])
        self.manifest = dict(version=1,project='demo',products=[
            dict(id=p,mode='snapshot',commit='a'*40,implementationCommit='c'*40)
            for p in ('app','other')])
        self.tree = Mock()
        self.tree.entry.return_value = None
        self.tree.blob.side_effect = lambda k:encode({self.graph:self.old,self.path:self.manifest}[k])
        self.body = dict(task='case',summary='Observation',products=dict(app='b'*40),
                         features=dict(app='feature'),artifacts={},checks=[],
                         context=dict(contexts=dict(app=dict(commit='a'*40))))
        self.next = copy.deepcopy(self.manifest)
        self.next['products'][0]['commit']='b'*40
        self.doc = copy.deepcopy(self.old)
        self.doc['edges'] = [dict(source=self.key,relation='references',target='@graph/app'),
                             dict(source='demo',relation='contains',target=self.key)]

    def check(self):
        raw = encode(self.body)
        self.doc['nodes'].append(dict(id=self.key,kind='evidence',title='Observation',
            source=dict(path=self.report[len('projects/demo/'):],sha256=digest(raw))))
        _task_delta(self.tree,'demo',self.report,self.graph,
                    {self.report:raw,self.graph:encode(self.doc),self.path:encode(self.next)})

    def test_exact_delta(self):
        self.check()

    def test_foreign_pin(self):
        self.next['products'][1]['commit']='d'*40
        with self.assertRaisesRegex(ValueError,'manifest change'):
            self.check()

    def test_existing_result(self):
        self.tree.entry.return_value=('100644','blob')
        with self.assertRaisesRegex(ValueError,'create-only'):
            self.check()

    def test_other_graph_edit(self):
        self.doc['nodes'][0]['title']='changed'
        with self.assertRaisesRegex(ValueError,'Unrelated changes'):
            self.check()

    def test_stale_baseline(self):
        self.body['context']['contexts']['app']['commit']='d'*40
        with self.assertRaisesRegex(ValueError,'revision'):
            self.check()

    def test_no_assignment(self):
        self.body['checks']=['foreign']
        with self.assertRaisesRegex(ValueError,'assignment'):
            self.check()

    def test_extra_path(self):
        with self.assertRaisesRegex(ValueError,'restricted'):
            _retained_report('demo',[self.report,self.graph,self.path,'projects/demo/other'])

    def test_keep_implementation(self):
        del self.next['products'][0]['implementationCommit']
        with self.assertRaisesRegex(ValueError,'manifest change'):
            self.check()

    def test_bad_features_shape(self):
        self.body['features']=['app']
        with self.assertRaisesRegex(ValueError,'Invalid task report'):
            self.check()


if __name__=='__main__':
    unittest.main()

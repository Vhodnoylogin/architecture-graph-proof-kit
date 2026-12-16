"""Projection checks on typed, historical graph rows. No database is modified."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import graph_view_preview as view
import dependency_graph as graph


def node(identifier, kind, **payload):
    return graph.node_row({'id':identifier, 'kind':kind, 'payload':payload})


def edge(relation, source, target):
    return {'relation':relation,'source_id':source,'target_id':target}


class GraphViewTest(unittest.TestCase):
    def setUp(self):
        self.revision = 'a'*40
        self.pin = 'b'*32
        self.rows = [node('product','product',title='Example',repository='https://example.org/org/product')]
        states = {'old-a':'retired','old-b':'retired','observed':'retired','pinned':'retired',
                  'needed':'retired','upstream':'retired','affected':'retired','provider':'retired','live':'implemented','next':'planned'}
        self.rows += [node(k,'feature',title=k,state=v) for k,v in states.items()]
        self.rows += [node('open','issue',title='Open',state='open'),node('closed','issue',title='Closed',state='resolved'),
                      node('obs','observation',title='Recorded result',artifact='e'*64,locator='output.json',commit='c'*40),
                      node('cap','capability',title='Library',key='lib',version='1',commit='c'*40,contract='d'*64),
                      node('evidence','evidence',title='Proof',method='test',path='knowledge/proof.json'),
                      node('obligation','obligation',entry='result')]
        self.edges = [edge('belongs-to',k,'product') for k in [*states,'cap']]
        self.edges += [edge('motivates','live','old-a'),edge('motivates','old-a','old-b'),
                       edge('requires','old-b','live'),edge('requires','next','needed'),
                       edge('requires','needed','upstream'),edge('provides','provider','cap'),edge('observed-on','obs','observed'),edge('uses-test','pinned','cap'),
                       edge('affects','open','affected'),edge('supports','evidence','obligation')]
        initial = self.render()
        self.review = initial['reviewTemplate']
        self.review['groups'] = [{'id':'archive','title':'Old variants','members':['old-a','old-b']}]

    def render(self, review=None, expand=None):
        return view.preview('example',self.revision,self.pin,self.rows,self.edges,review,expand)

    def test_lossless_boundaries_and_original_ids(self):
        before = copy.deepcopy((self.rows,self.edges,self.review))
        summary = self.render(self.review)
        detail = self.render(self.review,'archive')
        self.assertEqual([n['id'] for n in detail['nodes']],['old-a','old-b'])
        self.assertEqual({e['relation'] for e in detail['edges']},{'motivates','requires','belongs-to'})
        rebuilt = {graph.edge_key(e) for e in summary['edges']+detail['edges']}
        self.assertEqual(rebuilt,set(map(graph.edge_key,self.edges)))
        indexed = {n['id']:n for n in summary['nodes']+detail['nodes']}
        self.assertEqual(indexed,graph.validate(self.rows,self.edges))
        for bundle in summary['edgeBundles']:
            members = {'old-a','old-b'}
            exact = [e for e in detail['edges'] if (e['relation'],*[
                'view:archive' if e[k] in members else e[k] for k in ('source_id','target_id')])
                == (bundle['relation'],bundle['from'],bundle['to'])]
            self.assertTrue(exact)
            self.assertEqual(len(exact), bundle['count'])
            self.assertEqual(view.digest(exact), bundle['edgesSha256'])
        self.assertEqual(before,(self.rows,self.edges,self.review))
        self.rows.reverse();self.edges.reverse();self.review['groups'][0]['members'].reverse()
        self.assertEqual(self.render(self.review),summary)
        self.assertEqual(self.render(self.review,'archive'),detail)

    def test_protected_open_evidence_pin_and_adjacency(self):
        for key in ('live','next','open','evidence','obs','obligation','cap','observed','pinned','needed','upstream','affected','provider'):
            with self.subTest(key=key):
                review=copy.deepcopy(self.review)
                review['groups'][0]['members'][0]=key
                with self.assertRaises(ValueError):self.render(review)
        self.review['keepVisible']=['old-a']
        with self.assertRaises(ValueError):self.render(self.review)

    def test_stale_checkpoint_and_graph(self):
        for field in ('project','journalCommit','doltCommit','graphSha256'):
            with self.subTest(field=field):
                altered=copy.deepcopy(self.review);altered['snapshot'][field]='changed'
                with self.assertRaises(ValueError):self.render(altered)
        self.edges.append(edge('motivates','next','old-b'))
        with self.assertRaises(ValueError):self.render(self.review)

    def test_review_does_not_guess_or_reuse_members(self):
        eligible=self.render()
        self.assertEqual([item['id'] for item in eligible['eligible']],['closed','old-a','old-b'])
        empty=self.render(eligible['reviewTemplate'])
        self.assertEqual(len(empty['nodes']),len(self.rows));self.assertEqual(empty['edgeBundles'],[])
        for members in (['old-a'],['old-a','missing'],['old-a','old-a']):
            r=copy.deepcopy(self.review);r['groups'][0]['members']=members
            with self.assertRaises(ValueError):self.render(r)
        self.review['groups'].append({'id':'second','title':'Second','members':['closed','old-b']})
        with self.assertRaises(ValueError):self.render(self.review)

    def test_group_to_group_and_disconnected_ports_are_exact(self):
        self.rows.append(node('closed-other','issue',title='Closed',state='resolved'))
        self.edges.append(edge('affects','closed','old-a'))
        self.review['snapshot']=self.render()['snapshot']
        self.review['groups'].append({'id':'issues','title':'Archived issues','members':['closed','closed-other']})
        summary=self.render(self.review)
        boundary=next(b for b in summary['edgeBundles'] if b['from']=='view:issues' and b['to']=='view:archive')
        self.assertEqual(boundary['count'],1)
        for group in ('archive','issues'):
            self.assertIn(edge('affects','closed','old-a'), self.render(self.review,group)['edges'])
        self.assertNotIn(edge('affects','closed-other','old-b'),self.render(self.review,'issues')['edges'])

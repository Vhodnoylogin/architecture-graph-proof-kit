"""Contract first. Make unverifiable data visible, never turn it into a test oracle."""
from hashlib import sha256
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
from federated_journal import load
from journal_assignment import prepare, progress
import test_design as design


def rules(*pairs):
    return [dict(id='rule-'+str(i),op='add',source='signed contract',when=needs,then=fact)
            for i,(needs,fact) in enumerate(pairs)]


class BooleanDesign(unittest.TestCase):
    def setUp(self):
        self.fields = ['address','receipt','bindings','draft']
        self.rules = rules((self.fields,'intact'),*[(['!'+f],'!intact') for f in self.fields])
        self.pins = {'tool':'a'*40}
        self.files = {'report.md':b'Root'}
        source = dict(path='report.md',sha256=sha256(b'Root').hexdigest())
        self.graph = dict(version=1,project='demo',nodes=[
            dict(id='demo',title='Demo',kind='project',source=source)],edges=[])

    def blob(self,path,optional=False):
        key = path.removeprefix('projects/demo/')
        return self.files.get(key) if optional else self.files[key]

    def entry(self,path):
        return (None,None,'b'*40)

    def child(self,repair=None):
        reasoning = dict(goals=['intact'],changes=self.rules)
        if repair:
            reasoning.update(repair=repair)
        plan = dict(id='retain',title='Retain content',origin='Review source before switching',
                    steps=[dict(id='switch',title='Recover',products=['tool'],checks={'read':'Read'})],
                    reasoning=reasoning)
        path,raw = prepare(self.graph,plan,self.pins)
        self.files[path] = raw
        request = dict(id='verify',parent=dict(id='retain',sha256=sha256(raw).hexdigest()),
                       inputs=self.fields,outcome='intact',observe='Compare bytes',
                       setup='Create independent roots',restore='Return to previous source')
        spec = design.design(self,'',self.graph,request,self.pins)
        path,raw = prepare(self.graph,design.assignment(spec),self.pins,design=spec)
        self.files[path] = raw
        return spec

    def view(self):
        self.files['index/journal-graph.json'] = json.dumps(self.graph).encode()
        return {row['id']:row for row in progress(load(self,'demo',self.pins),'tool')}

    def export(self,spec):
        return design.verify_saved(self,'',self.graph,'verify',self.pins,spec['sha256'])

    def test_every_loss_changes_one_observation(self):
        spec = self.child()
        self.assertEqual(self.export(spec),spec)
        table = design.vectors(spec)
        self.assertEqual(len(table),16)
        self.assertEqual(len({tuple(r['inputs'].values()) for r in table}),16)
        self.assertEqual([r['inputs'] for r in table if r['expected']],[dict.fromkeys(self.fields,True)])
        self.assertCountEqual([p['input'] for p in spec['boundaries']],self.fields)
        for pair in spec['boundaries']:
            low,high = (table[pair[k]] for k in ('low','high'))
            self.assertFalse(low['expected'])
            self.assertTrue(high['expected'])
            self.assertEqual([k for k in self.fields if low['inputs'][k]!=high['inputs'][k]],[pair['input']])
        view = self.view()
        self.assertEqual(view['@journal/retain']['testAssignments'],['@journal/verify'])
        child = view['@journal/verify']
        self.assertEqual(child['testDesign'],dict(parent='@journal/retain',status='specified'))
        self.assertEqual([s['state'] for s in child['stages']],['ready']+['waiting']*4)

    def test_hypothetical_repair_cannot_supply_a_missing_expectation(self):
        spec = self.child([self.rules.pop()])
        self.assertIn('missing',[r['verdict'] for r in spec['cases']])
        self.assertEqual(design.vectors(spec),[])
        self.assertEqual(self.view()['@journal/verify']['stages'][3]['state'],'needs-analysis')
        with self.assertRaisesRegex(ValueError,'complete design'):
            self.export(spec)

    def test_conflicts_in_other_facts_invalidate_an_apparently_total_rule(self):
        pairs = [(['x'],'ok'),(['!x'],'!ok'),(['x'],'flag'),(['x'],'!flag')]
        spec = design.derive(['x'],'ok',rules(*pairs))
        self.assertEqual(spec['cases'][1]['conflicts'],['flag'])
        self.assertEqual(spec['boundaries'],[])
        self.assertEqual(design.vectors(spec),[])

    def test_unknown_cycle_and_constant_do_not_generate_oracles(self):
        for rows in (rules((['ok'],'ok')),rules(([],'ok'))):
            spec = design.derive(['x'],'ok',rows)
            self.assertEqual(spec['status'],'needs-analysis')
            self.assertEqual(spec['unvaried'],['x'])

    def test_derived_or_malformed_inputs_are_not_scenarios(self):
        for inputs in (['x'],['ok'],[],['p','p'],['!p'],['p'+str(i) for i in range(9)]):
            with self.assertRaises(ValueError):
                design.derive(inputs,'ok',rules(([],'!x')))

    def test_a_new_revision_or_altered_parent_is_not_the_saved_specification(self):
        spec = self.child()
        with self.assertRaises(ValueError):
            self.export(dict(spec,sha256='f'*64))
        self.pins['tool']='b'*40
        with self.assertRaises(ValueError):
            self.export(spec)
        self.pins['tool']='a'*40
        self.files['knowledge/assignments/retain.json']+=b' '
        with self.assertRaisesRegex(ValueError,'digest'):
            self.export(spec)
        self.assertEqual(self.view()['@journal/verify']['testDesign']['status'],'unknown')

    def test_misleading_graph_links_do_not_survive_replay(self):
        spec = self.child()
        for rel in ('boundary-with','tests-assignment','design-specified','requires'):
            edge = next(e for e in self.graph['edges'] if e['relation']==rel and e['source']!='switch')
            self.graph['edges'].remove(edge)
            with self.assertRaisesRegex(ValueError,'case graph'):
                self.export(spec)
            self.graph['edges'].append(edge)
        self.graph['edges'].append(dict(source='verify',relation='tests-assignment',target='verify'))
        self.assertEqual(self.view()['@journal/verify']['testDesign']['status'],'unknown')
        with self.assertRaisesRegex(ValueError,'case graph'):
            self.export(spec)

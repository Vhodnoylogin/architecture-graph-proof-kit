"""Check each transition against signed findings, independent of code delivery."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
from journal_assignment import prepare, progress
from requirement_analysis import replay, history


def change(key, fact, *needs, op='add', prior=None):
    row = dict(id=key,op=op,source='lead: '+key,then=fact,when=list(needs))
    return dict(row,prior=prior) if prior else row


class RequirementReview(unittest.TestCase):
    def setUp(self):
        self.rules = [change('client','opened'),change('automatic','watch','opened'),
                      change('owner','!watch','no-request'),change('initial','no-request')]
        self.fix = [change('explicit','watch','opened','request',op='refine',prior='automatic')]
        self.spec = dict(changes=self.rules,goals=['!watch'],repair=self.fix)

    def test_repair_is_separate_and_never_acceptance(self):
        report = replay(self.spec)
        self.assertTrue(report['advisory'])
        self.assertEqual(report['before']['missing'],['!watch'])
        self.assertEqual(report['proposed']['conflicts'],['watch'])
        self.assertEqual(report['hypothetical']['status'],'supported')
        self.assertIn('automatic',report['proposed']['active'])
        self.assertNotIn('automatic',report['hypothetical']['active'])
        self.assertNotIn('watch',report['hypothetical']['support'])
        self.assertEqual(report,replay(self.spec))
        self.assertNotIn('acceptance', report)

    def test_withdraw_and_replace_and_contrary_goal(self):
        old = self.rules+self.fix
        withdraw = dict(id='remove',op='withdraw',source='later message',prior='initial')
        plan = dict(goals=['watch'],changes=[withdraw])
        result = replay(plan,old)
        self.assertEqual(result['before']['opposed'],['watch'])
        self.assertEqual(result['proposed']['missing'],['request'])
        self.assertNotIn('no-request',result['proposed']['support'])
        plan['changes']=[change('direct','request',op='replace',prior='initial')]
        result=replay(plan,old)
        self.assertEqual(result['proposed']['status'],'supported')
        self.assertEqual(result['proposed']['support']['watch'],'explicit')
        self.assertNotIn('!watch',result['proposed']['support'])

    def test_unfounded_cycle_and_alternative_derivation(self):
        rules = [change('a','a','b'),change('b','b','a'),change('c','b','input')]
        result = replay(dict(goals=['a'],changes=rules,repair=[change('provide','input')]))
        self.assertEqual(result['proposed']['status'],'incomplete')
        self.assertEqual(result['proposed']['missing'],['input'])
        self.assertEqual(result['proposed']['needs']['b'],{'b':['a'],'c':['input']})
        self.assertEqual(result['hypothetical']['status'],'supported')
        self.assertEqual(replay(dict(goals=['a','!a'],changes=[]))['proposed']['status'],'conflict')

    def test_new_goal_is_recomputed_after_withdrawal_of_its_only_input(self):
        old = [change('signal','input'),change('chain','result','input')]
        spec = dict(goals=['result'],changes=[dict(id='stop',op='withdraw',prior='signal',source='new')])
        result = replay(spec,old)
        self.assertEqual(result['before']['status'],'supported')
        self.assertEqual(result['proposed']['missing'],['input'])
        self.assertNotIn('result',result['proposed']['support'])

    def test_identity_and_refinement(self):
        for row in [self.rules[0],change('x','watch',op='refine',prior='automatic'),
                    change('y','!watch','opened','request',op='refine',prior='automatic'),
                    change('z','watch',op='replace',prior='absent')]:
            with self.assertRaises(ValueError):
                replay(dict(goals=['watch'],changes=[row]),self.rules)

    def test_only_the_pinned_parent_changes_flow_into_a_successor(self):
        index = dict(project='demo',nodes=[],edges=[])
        plan = dict(id='monitor',origin='owner request',title='Monitor',reasoning=self.spec,
                    steps=[dict(id='test',title='Observe',checks={'notice':'Confirm'})])
        path,raw = prepare(index,plan,[])
        pin = dict(id='monitor',sha256=sha256(raw).hexdigest())
        spec = dict(parent=pin,changes=self.fix,goals=['!watch'])
        class Tree:
            def blob(self, key):
                return {path:raw}[key]
        inherited = history(Tree(),'',index,spec)
        self.assertEqual(inherited,self.rules)
        report = replay(spec,inherited)
        self.assertEqual(report['before']['conflicts'],['watch'])
        self.assertEqual(report['proposed']['status'],'supported')
        raw += b' '
        with self.assertRaisesRegex(ValueError,'digest'):
            history(Tree(),'',index,spec)
        with self.assertRaises(ValueError):
            replay(spec)

    def test_conflicting_plan_is_visible_and_does_not_block_research(self):
        index = dict(project='demo',nodes=[],edges=[])
        plan = dict(id='monitor',origin='owner request',title='Monitor',reasoning=self.spec,
                    steps=[dict(id='test',title='Observe',checks={'notice':'Confirm'})])
        path,raw = prepare(index,plan,[])
        self.assertEqual(json.loads(raw)['assessment'],replay(self.spec))
        edges = [dict(source_id=e['source'],relation=e['relation'],target_id=e['target']) for e in index['edges']]
        nodes = [dict(n,sourceStatus='verified') for n in index['nodes']]
        view = dict(nodes=nodes,edges=edges)
        row, = progress(view)
        self.assertEqual(row['ready'],['test'])
        self.assertEqual(row['assessment']['proposed'],'conflict')
        self.assertEqual(row['assessment']['hypothetical'],'supported')
        nodes[0]['sourceStatus']='stale'
        self.assertEqual(progress(view)[0]['assessment']['proposed'],'unknown')

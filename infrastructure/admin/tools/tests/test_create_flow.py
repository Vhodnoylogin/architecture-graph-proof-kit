from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
import test_create as tc


def plan():
    return dict(prompt='Preserve count', axioms={'goal':'Preserve count'},
                lead='a',writer='b',critic='c',products={'app':'a'*40},
                models={'range':dict(root='goal',profile='integer',interval=dict(
                    input='n',lower=-7,upper=4,rejection='unchanged',source='owner'))},
                facets={k:dict(check='Check '+k) for k in tc.FACETS},
                api='counter',fixture='fresh count')


class Creation(unittest.TestCase):
    def test_root_change_requires_explicit_successor(self):
        p = plan()
        old = tc.freeze(p)
        p.update(axioms={'new':'count'},parent=old['sha256'])
        p['models']['range']['root']='new'
        with self.assertRaises(ValueError):
            tc.freeze(p,old)
        new = tc.freeze(dict(p,conceptChange='new concept'),old)
        self.assertEqual(new['parent'],old['sha256'])
        self.assertEqual(old['axioms'],{'goal':'Preserve count'})
        old['axioms'].clear()
        with self.assertRaises(ValueError):
            tc.freeze(p,old)

    def test_negative_midpoint_and_broken_oracle(self):
        packet=tc.freeze(plan())
        nodes={n['id']:n for n in packet['nodes']}
        self.assertEqual(nodes['range/typical']['data']['inputs'],{'n':-2})
        with patch('test_interval.inside',return_value=True):
            with self.assertRaises(ValueError):
                tc.freeze(plan())

    def test_handoff_and_incomplete_findings(self):
        with self.assertRaises(ValueError):
            tc.freeze(dict(plan(),writer='a'))
        packet=tc.freeze(plan())
        def writer(name, raw):
            self.assertEqual(name,'b')
            self.assertEqual(tc.parse(raw),packet)
            return 'class Check:\n    def test_range(self): self.assertTrue(counter(1))'
        source,receipt=tc.dispatch(packet,writer)
        finding=dict(status='detected',test='Check.test_range',fault='deny',
                     evidence='fixture',falsePass='constant acceptance')
        result=tc.review(packet,receipt,source,'c',{'range/domain':finding})
        self.assertEqual(set(result['gaps']),set(packet['required'])-{'range/domain'})
        self.assertFalse(result['acceptance'])
        for who,code in [('b',source),('c',source+'\n')]:
            with self.assertRaises(ValueError):
                tc.review(packet,receipt,code,who,{})
        with self.assertRaises(ValueError):
            tc.review(packet,receipt,source,'c',{'range/domain':dict(finding,test='other')})

    def test_real_child_export(self):
        import test_interval_design as fixtures
        f=fixtures.IntervalDesign()
        f.setUp()
        spec=f.child(fixtures.contract())
        p=plan()
        model=p['models']['range']
        model['interval']=spec['interval']
        original=tc.test_design.export
        def invoke(*args,**kwargs):
            return original(*args,**kwargs,creation={'plan':p})
        with patch.object(tc.test_design,'export',side_effect=invoke):
            packet=f.export(spec)
            self.assertEqual(packet['binding']['design'],spec['sha256'])
            model['interval']=dict(spec['interval'],lower=0)
            with self.assertRaises(ValueError):
                f.export(spec)

    def test_boolean_replay_and_return_after_unrelated_change(self):
        p=plan()
        rules=[dict(id='a',op='add',source='goal',when=['x'],then='ok'),
               dict(id='b',op='add',source='goal',when=['!x'],then='!ok')]
        p['models']={'permit':dict(root='goal',profile='boolean',inputs=['x'],outcome='ok',
                                rules=rules,typical={'x':True},basis='sample')}
        ref=dict(assignment='child',design='c'*64,journal='d'*40)
        old=tc.freeze(p,binding=ref)
        now=tc.freeze(p,binding=dict(ref,journal='e'*40))
        req=dict(packet=old,creation={'plan':p},writer='b',source='class T: pass')
        with patch.object(tc.test_design,'export',return_value=now):
            receipt=tc.follow_up(None,'test-return',req)
            self.assertEqual(receipt['packet'],old['sha256'])
            now['fixture']='other'
            with self.assertRaises(ValueError):
                tc.follow_up(None,'test-return',req)
        rules.pop()
        with self.assertRaises(ValueError):
            tc.freeze(p)

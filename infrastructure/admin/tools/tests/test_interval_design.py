"""Closed integer rules have two crossings even when the interval is a singleton."""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
import test_design as designs
import test_interval as intervals
from federated_journal import load
from journal_assignment import prepare, progress


def contract(lo=1,hi=3,**extra):
    return dict(input='attempts',lower=lo,upper=hi,rejection='unchanged',source='attempt limit',**extra)


class IntervalDesign(unittest.TestCase):
    def setUp(self):
        self.pins = {'app':'a'*40}
        self.files = {'report.md':b'Root'}
        source = dict(path='report.md',sha256=sha256(b'Root').hexdigest())
        self.graph = dict(version=1,project='demo',nodes=[
            dict(id='demo',title='Demo',kind='project',source=source)],edges=[])

    def blob(self,path,optional=False):
        key = path.removeprefix('projects/demo/')
        return self.files.get(key) if optional else self.files[key]

    def entry(self,path):
        return (None,None,'b'*40)

    def save(self,plan,**extra):
        path,raw = prepare(self.graph,plan,self.pins,**extra)
        self.files[path] = raw
        return dict(id=plan['id'],sha256=sha256(raw).hexdigest())

    def child(self,rule,root='attempts'):
        plan = dict(id=root,title='Attempts',origin='Definition',interval=rule,
                    steps=[dict(id=root+'-plan',title='Implement',products=['app'],
                                checks={root+'-check':'Rejected attempts preserve state'})])
        parent = self.save(plan)
        req = dict(id=root+'-tests',parent=parent,profile='integer',observe='Exact bool and bytes',
                   setup='New counter per case',restore='Drop the fixture')
        spec = designs.design(self,'',self.graph,req,self.pins)
        self.save(designs.assignment(spec),design=spec)
        return spec

    def export(self,spec,*,code=False,history=False,advance=None):
        self.files['index/journal-graph.json'] = json.dumps(self.graph).encode()
        view = dict(journal='b'*40,contexts={k:dict(commit=v) for k,v in self.pins.items()})
        layout = SimpleNamespace(project='demo',machine={},paths=dict(journal='book',app='app'))
        task = SimpleNamespace(layout=layout,locked=nullcontext,save=lambda state:None,
                               load=lambda:dict(products=['app'],phase='active'))
        tips = dict(self.pins,book=view['journal'])
        def tip(name,*args):
            if advance:
                advance(name,tips)
            return tips[name]
        # Eager import: workspace_review does `from workspace_layout import git`,
        # so importing it inside the mock context would capture `tip` instead of
        # the real git module (lazy import leak).
        import workspace_review
        with (patch('workspace_task.scope',return_value=view),
              patch('workspace_layout.git',side_effect=tip),
              patch('federated_graph_sources.GitTree',return_value=self)):
            return designs.export(task,spec['contract']['id'],spec['sha256'],code=code,history=history)

    def test_derive_exactly_the_two_crossings(self):
        for lo in range(-4,4):
            for hi in range(lo,7):
                spec = intervals.derive(contract(lo,hi))
                nums = [r['inputs']['attempts'] for r in spec['cases']]
                self.assertEqual(nums,sorted(set(nums)))
                self.assertLessEqual(len(nums),6)
                edges = [(nums[b['low']],nums[b['high']]) for b in spec['boundaries']]
                self.assertEqual(edges,[(lo-1,lo),(hi,hi+1)])
                for v in designs.vectors(spec):
                    accepted = v['inputs']['attempts'] in range(lo,hi+1)
                    self.assertIs(v['expected'],accepted)
                    self.assertIs(v['unchangedOnRejection'],not accepted)

    def test_unchanged_rejected_state(self):
        self.assertIs(intervals.compare(False,False,b'x',b'x'),True)

    def test_changed_rejected_state(self):
        self.assertIs(intervals.compare(False,False,b'x',b'y'),False)

    def test_missing_rejected_state(self):
        self.assertIs(intervals.compare(False,False,b'x',None),None)

    def test_nonboolean_observation(self):
        self.assertIs(intervals.compare(True,1,b'',b''),None)

    def test_wrong_decision_without_state(self):
        self.assertIs(intervals.compare(True,False,None,None),False)

    def test_original_vectors(self):
        old = self.child(contract())
        data = self.export(old)
        self.assertEqual([v['expected'] for v in data['vectors']],[False,True,True,True,False])

    def amended_interval(self):
        old = self.child(contract())
        old_source = self.files['knowledge/assignments/attempts-tests.json']
        new = self.child(contract(hi=4,previous=old['contract']['parent']),'amendment')
        return old, old_source, new

    def test_amendment_preserves_old_assignment(self):
        _, old_source, _ = self.amended_interval()
        self.assertEqual(self.files['knowledge/assignments/attempts-tests.json'],old_source)

    def test_superseded_assignment_is_read_only(self):
        old, _, _ = self.amended_interval()
        historical = self.export(old)
        self.assertTrue(historical['historical'])
        self.assertEqual(historical['vectors'],[])
        with self.assertRaisesRegex(ValueError,'applicable interval'):
            self.export(old,code=True)

    def test_export_recomputes_amendment_delta(self):
        _, _, new = self.amended_interval()
        replay = self.export(new)
        self.assertFalse(replay['acceptance'])
        self.assertEqual(replay['revision']['staleExpectations'],[4])
        self.assertEqual(replay['revision']['newSamples'],[5])
        self.assertEqual(replay['revision']['retiredSamples'],[])
        self.assertEqual([v['expected'] for v in replay['vectors']],[False,True,True,True,True,False])

    def test_amendment_replaces_old_progress(self):
        self.amended_interval()
        self.files["index/journal-graph.json"] = json.dumps(self.graph).encode()
        view = {row['id']:row for row in progress(load(self,'demo',self.pins),'app')}
        self.assertEqual(view['@journal/attempts']['ready'],[])
        self.assertEqual(view['@journal/attempts-tests']['ready'],[])
        self.assertEqual(view['@journal/attempts-tests']['testDesign']['revisedBy'],['@journal/amendment'])
        self.assertEqual(view['@journal/amendment']['previousIntervals'],['@journal/attempts'])
        self.assertEqual(len(view['@journal/amendment-tests']['ready']),1)

    def test_lost_replacement_edge_cannot_resurrect_old_expectations(self):
        old = self.child(contract())
        new = self.child(contract(hi=4,previous=old['contract']['parent']),'replacement')
        self.graph['edges']=[e for e in self.graph['edges'] if e['relation']!='revises-interval']
        for spec in old,new:
            with self.assertRaisesRegex(ValueError,'source links'):
                self.export(spec)

        view = progress(load(self,'demo',self.pins),'app')
        self.assertEqual(len(view),4)
        self.assertTrue(all(row['ready']==[] and row['revisionIssue'] for row in view))

    def test_missing_or_corrupt_replacement_cannot_reactivate_an_old_case(self):
        old = self.child(contract())
        self.child(contract(hi=4,previous=old['contract']['parent']),'next')
        path = 'knowledge/assignments/next.json'
        del self.files[path]
        for raw in (None,b'{',b'{}'):
            if raw is not None:
                self.files[path] = raw
            with self.assertRaisesRegex(ValueError,'revision links'):
                self.export(old,code=True)

    def test_change_between_journal_and_product_reads_invalidates_export(self):
        spec = self.child(contract())
        def advance(role,tips):
            if role=='app':
                tips['book']='c'*40
        for code in (False,True):
            with self.assertRaises(designs.StaleTestInputs):
                self.export(spec,advance=advance,code=code)

        self.assertEqual(len(self.export(spec)['vectors']),5)

    def test_product_moves_during_final_read(self):
        spec = self.child(contract())
        def advance(role,tips):
            if role=='app':
                tips['app']='c'*40
        with self.assertRaises(designs.StaleTestInputs):
            self.export(spec,advance=advance)
        self.assertEqual(len(self.export(spec)['vectors']),5)

    def test_error_code_does_not_depend_on_wording(self):
        from workspace import error_report
        for text in ('Re-read', 'A different message'):
            error = error_report(designs.StaleTestInputs(text))
            self.assertEqual(error['status'], 'stale')
            self.assertEqual(error['code'], 'test-inputs-changed')
            self.assertEqual(error['detail'],text)
            self.assertTrue(error['repair'])
            self.assertEqual(error_report(ValueError(text)),dict(status='pending',detail=text))

    def test_product_changes_after_proof_before_code_is_released(self):
        spec = self.child(contract())
        calls = []
        def advance(role,tips):
            if role=='app':
                calls.append(role)
                if calls.count('app')==2:
                    tips['app']='c'*40
        def proof(*args):
            calls.append('proof')
            return dict(status='model-checked',design=spec['sha256'],acceptance=False)
        with (patch('interval_proof.for_task',side_effect=proof),
              patch('test_interval.render',wraps=intervals.render) as render):
            with self.assertRaises(designs.StaleTestInputs):
                self.export(spec,advance=advance,code=True)
            self.assertEqual(calls,['app','proof','app'])
            render.assert_not_called()
            proposal=self.export(spec,code=True)
            self.assertIn(spec['sha256'],proposal['python'])
            self.assertFalse(proposal['acceptance'])

    def test_earlier_product_revisions_remain_readable_only_as_history(self):
        old = self.child(contract())
        self.pins['app']='b'*40
        with self.assertRaisesRegex(ValueError,'complete design'):
            self.export(old)
        history = self.export(old,history=True)
        self.assertEqual(history['vectors'],[])
        self.assertEqual(history['changedProducts'],['app'])
        self.assertEqual(history['savedCases'],old['cases'])
        self.assertEqual(history['products'],{'app':'a'*40})
        self.assertFalse(history['acceptance'])
        with self.assertRaisesRegex(ValueError,'Historical'):
            self.export(old,history=True,code=True)

    def test_no_change_to_common_samples_is_inferred_from_position(self):
        old = self.child(contract(0,100))
        new = self.child(contract(98,101,previous=old['contract']['parent']),'move')
        result = self.export(new)['revision']
        self.assertEqual(result['staleExpectations'],[0,1,101])
        self.assertEqual(result['retiredSamples'],[-1,0,1])
        self.assertEqual(result['newSamples'],[97,98,102])

    def test_unsafe_bounds_and_ambiguous_rejection_are_not_an_oracle(self):
        for bad in [dict(lower=True),dict(lower=3.0),dict(upper='3'),dict(upper=0),
                    dict(lower=-(2**53-1)),dict(upper=2**53-1),dict(input='x()'),
                    dict(source=' '),dict(rejection='unknown'),dict(previous={})]:
            with self.assertRaises(ValueError):
                intervals.derive({**contract(),**bad})
        self.assertEqual(intervals.points(contract(-(2**53-2),2**53-2))[-1],2**53-1)

    def test_missing_interval_edge_or_forged_parent_cannot_emit_code(self):
        spec = self.child(contract())
        link = next(e for e in self.graph['edges'] if e['relation']=='specifies')
        self.graph['edges'].remove(link)
        with self.assertRaisesRegex(ValueError,'source links'):
            self.export(spec,code=True)
        self.graph['edges'].append(link)
        path='knowledge/assignments/attempts.json'
        self.files[path]=self.files[path].replace(b'"upper": 3',b'"upper": 4')
        with self.assertRaisesRegex(ValueError,'digest'):
            self.export(spec,code=True)

    def test_missing_proof_keeps_scenario_access_without_claiming_code(self):
        spec = self.child(contract())
        with self.assertRaisesRegex(ValueError,'local Lean'):
            self.export(spec,code=True)
        self.assertEqual(len(self.export(spec)['vectors']),5)
        for proof in ({},dict(status='model-checked',design='f'*64,acceptance=False)):
            with self.assertRaises(ValueError):
                intervals.render(spec,proof)

    def test_generated_code_catches_strict_upper_bound_and_mutating_rejection(self):
        spec = self.child(contract())
        # This test exercises the pure renderer. Package acceptance and the
        # native proof check use the actual executable on the saved cases.
        proof = dict(status='model-checked',design=spec['sha256'],acceptance=False)
        code = intervals.render(spec,proof)
        self.assertIn(spec['sha256'],code)
        source = """def observe(x):
    valid = x in {1,2,3}
    message = 'ok' if valid else 'invalid'
    return valid, b'initial', b'updated' if valid else b'initial'
"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'test_cases.py').write_bytes(code.encode())
            for variant,failed in [(source,[]),(source.replace('invalid','rejected'),[]),
                    (source.replace("b'","'"),[0,4]),
                    (source.replace("else b'initial'","else None"),[0,4]),
                    (source.replace('1,2,3','1,2'),[3]),
                    (source.replace("else b'initial'","else b'changed'"),[0,4]),
                    (source.replace('return valid,','return int(valid),'),[0,1,2,3,4])]:
                (folder/'interval_fixture.py').write_bytes(variant.encode())
                run = subprocess.run([sys.executable,'-I','-B','-m','unittest','discover','-s',tmp],
                                     cwd=tmp,capture_output=True,timeout=30)
                log = run.stderr.decode('utf8','replace')
                self.assertEqual(run.returncode,int(bool(failed)),log)
                self.assertIn('Ran 2 tests',log)
                self.assertNotIn('ERROR:',log)
                self.assertEqual([x for x in range(5) if f'(value={x})' in log],failed,log)

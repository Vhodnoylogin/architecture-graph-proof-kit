"""Trusted AGPK-only adapter. Never execute source supplied by a receipt."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from campaign import ROOT, HERE, PIN, FAULTS, packet, digest
from test_create import returned
from test_campaign import replay

TESTS = ROOT/'infrastructure/admin/tools/tests'
NEW = 'test_campaign_blind'
OLD = ['test_dependency_graph.DependencyGraphTests',
       *['test_dependency_compatibility.CompatibilityTests.test_'+method for method in (
           'numeric_ranges_are_inclusive_at_the_floor_and_keep_unknown_versions_unknown',
           'invalid_ranges_are_rejected_even_before_a_provider_offers_a_version',
           'range_links_only_reach_matching_candidates_without_creating_uses')],
       'test_workspace_lifecycle.WorkspaceTest.test_media_retention_shared_release_and_diagnostic']


def run(key, variant, suite):
    sys.path.insert(0,str(TESTS))
    name,before,after = FAULTS[key]
    module = __import__(name)
    path = Path(module.__file__)
    raw = path.read_bytes()
    pinned = subprocess.check_output(['git','show',PIN+':'+path.relative_to(ROOT).as_posix()],cwd=ROOT)
    if raw != pinned or raw.decode().count(before)!=1:
        raise ValueError('Review the source revision and control')
    code = raw.decode()
    line = code[:code.index(before)].count('\n')+1
    if key=='impact/domain':
        line += 1  # executable body of multiline condition
    if variant=='fault':
        code = code.replace(before,after)
        exec(compile(code,str(path),'exec'),vars(module))
    tests = unittest.defaultTestLoader.loadTestsFromNames([NEW] if suite=='new' else OLD)
    results = {}
    class Result(unittest.TestResult):
        def startTest(self,test):
            super().startTest(test)
            self.hit = False
            def trace(frame,event,arg):
                if event=='line' and frame.f_lineno==line:
                    self.hit = True
                return trace
            sys.settrace(lambda f,e,a: trace if f.f_code.co_filename==str(path) else None)

        def stopTest(self,test):
            sys.settrace(None)
            def matches(t):
                return t is test or getattr(t,'test_case',None) is test
            failures = [msg for t,msg in self.failures if matches(t)]
            error = any(matches(t) for t,_ in self.errors+self.skipped+self.expectedFailures)
            results[test.id()] = dict(reached=self.hit, status='error' if error else
                'assertion' if failures else 'pass', count=len(failures))
            super().stopTest(test)
    result = Result()
    tests.run(result)
    clean = bool(results) and not (result.errors or result.skipped or result.expectedFailures
                                   or result.unexpectedSuccesses)
    if variant=='baseline' and (not result.wasSuccessful() or not clean):
        raise RuntimeError(str(result.errors+result.failures)[:1800])
    print(json.dumps(dict(clean=clean,tests=results)))


def execute(key, variant, suite):
    return json.loads(subprocess.check_output(
        [sys.executable,'-B',__file__,key,variant,suite],cwd=ROOT).splitlines()[-1])


def main():
    # Historical writer evidence must use the original cohort, never a new digest.
    rel = (TESTS/(NEW+'.py')).relative_to(ROOT).as_posix()
    if (ROOT/rel).read_bytes() != subprocess.check_output(['git','show',PIN+':'+rel],cwd=ROOT):
        raise ValueError('Replay from the frozen checkout at 80ef6ce, before test consolidation')
    p = packet()
    if p != json.loads((HERE/'campaign-packet.json').read_bytes()):
        raise ValueError('Changed packet')
    source = (TESTS/(NEW+'.py')).read_bytes().decode()
    receipt = returned(p,source,p['roles']['writer'])
    comparisons = {}
    findings = {}
    def observation(key,variant,data,test):
        return dict(packet=p['sha256'],source=receipt['source'],control=p['controls'][key],
                    variant=variant,obligation=key,test=test,log=digest(data),
                    cleanRun=data['clean'],**data['tests'][test])
    for key in FAULTS:
        comparisons[key] = {}
        for suite in ('old','new'):
            pair = [execute(key,v,suite) for v in ('baseline','fault')]
            good,bad = pair
            hits = sorted(k for k,v in bad['tests'].items() if v['status']=='assertion'
                          and v['reached'] and good['tests'][k]['reached'])
            status = 'inconclusive' if not bad['clean'] else 'detected' if hits else 'unresolved'
            comparisons[key][suite] = dict(status=status,methods=hits,total=len(good['tests']))
            if suite=='new' and hits and bad['clean']:
                test = NEW+'.CampaignBlind.test_'+key.replace('/','_')
                if test not in hits:
                    print('Other method only',key,hits)
                    continue
                obs = [observation(key,v,data,test) for v,data in zip(('baseline','fault'),pair)]
                findings[key] = dict(test=test,control=p['controls'][key],evidence=digest(obs),
                    falsePass='Other paths and equivalent outputs remain outside this paired probe')
        print(key,*(r['status'] for r in comparisons[key].values()),flush=True)
    claims = dict(receipt=receipt['sha256'],critic=p['roles']['critic'],findings=findings)
    def observe(key,control,variant,submitted):
        if submitted != (TESTS/(NEW+'.py')).read_bytes().decode():
            raise ValueError('Unreviewed source')
        return observation(key,variant,execute(key,variant,'new'),findings[key]['test'])
    report = replay(p,receipt,source,claims,observe)
    snapshot = json.loads((ROOT/'Graph/graph-snapshot.json').read_bytes())
    for rel in ('docs/development/graph-snapshot.json','infrastructure/admin/tools/tests/test_campaign_blind.py'):
        if (ROOT/rel).read_bytes()!=subprocess.check_output(['git','show',PIN+':'+rel],cwd=ROOT):
            raise ValueError('Use the reviewed test and snapshot bytes')
    features = {n['id']:n['payload']['state'] for n in snapshot['nodes'] if n['kind']=='feature'}
    direct = {e['target_id'] for e in snapshot['edges'] if e['relation']=='specifies'}
    payload = dict(snapshot=digest(snapshot),features=features,missingDirect=sorted(features.keys()-direct),
                   comparison=comparisons,receipt=receipt,replay=report)
    print('Replayed',len(report['verified']),report['gaps'])
    print(json.dumps(payload,sort_keys=True))


if __name__=='__main__':
    if len(sys.argv)>1:
        run(*sys.argv[1:])
    else:
        main()

"""Measure scoped unittest assertions against reviewed single-file fault controls."""
import argparse
import ast
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys

import dependency_graph as graph
from local_execution import require_local_execution
import product_test_run as runner
from unittest_probe import assertion, relax
from workspace_layout import child, direct, digest


def classify(baseline, control, normalized_base, normalized_control):
    if baseline != 'passed' or normalized_base != 'passed':
        return 'inconclusive'
    if control == 'targeted':
        if normalized_control == 'targeted':
            return 'detected'
        if normalized_control == 'passed':
            return 'diagnostic'
    if control == normalized_control == 'passed':
        return 'survived'
    return 'inconclusive'


def prepare(raw, substitutions):
    """Each literal identifies one complete executable line in the base blob."""
    original = raw.decode('utf-8').splitlines(keepends=True)
    lines = original.copy()
    anchors = []
    if not substitutions:
        raise ValueError('Provide a reviewed mutation')
    for old, new in substitutions:
        if (old!=old.strip() or new!=new.strip() or not old.strip() or not new.strip() or old.strip() == new.strip()
                or any(c in old+new for c in '\r\n')):
            raise ValueError('Expected distinct single-line substitutions')
        index, = [n for n, line in enumerate(original) if line.strip() == old]
        if index+1 in anchors:
            raise ValueError('Overlapping mutation')
        anchors.append(index+1)
        lines[index] = lines[index].replace(old, new, 1)
    variant = ''.join(lines).encode()
    compile(variant, '<control>', 'exec')
    if ast.dump(ast.parse(raw)) == ast.dump(ast.parse(variant)):
        raise ValueError('Mutation leaves the AST unchanged')
    return variant, sorted(anchors)


def _snapshot(checkout,revision):
    from federated_graph_sources import GitTree, select
    tree=GitTree(checkout.path,revision)
    return tree.blob(select(tree.entry)[0])


def _blob(checkout, revision, name):
    child(checkout.path, name)
    return checkout.run('cat-file', 'blob', revision+':'+name).stdout


def _observation(run):
    lines = []
    for stream in ('stdout','stderr'):
        raw = Path(run[stream]).read_bytes()
        if sha256(raw).hexdigest() != run[stream+'Sha256']:
            raise ValueError('Test output changed')
        if stream == 'stdout':
            lines = [s for s in raw.splitlines() if s.startswith(b'AGPK_OBSERVATION=')]
    if run['exitCode'] != 0 or len(lines) != 1:
        return dict(status='unresolved')
    return graph.parse(lines[0].split(b'=',1)[1])


def _exercise(checkout, revision, folder, case, imports, project):
    source, test = case['source'], case['test']
    if source.casefold() == test.casefold() or not all(p.endswith('.py') for p in (source,test)):
        raise ValueError('Use a separate Python implementation and unittest')
    base = _blob(checkout, revision, source)
    test_blob = _blob(checkout, revision, test)
    variant, lines = prepare(base, case['edits'])
    node = assertion(ast.parse(test_blob), *case['method'].split('.'), case['assertion'])
    normalized = relax(node)
    spec = dict(source=source, lines=lines, test=test, method=case['method'],
                assertion=case['assertion'], imports=imports)
    pins = {k:sha256(v).hexdigest() for k,v in
            [('source',base), ('test',test_blob), ('control',variant)]}

    def transform(snapshot):
        file = snapshot/source
        if file.read_bytes() != base:
            raise ValueError('Control source differs from the original blob')
        file.write_bytes(variant)
        return source

    records = {}
    statuses = []
    for phase, altered, soften in [('original',False,False), ('control',True,False),
                                   ('normalized',False,True), ('normalized-control',True,True)]:
        if soften and not normalized:
            statuses.append(statuses[-2])
            continue
        cmd = [sys.executable,'-I','-B',str(Path(__file__).with_name('unittest_probe.py').resolve()),
               json.dumps(dict(spec, relax=soften, mutated=altered), ensure_ascii=True)]
        run = runner.execute_snapshot(checkout,revision,folder/phase,cmd,timeout=120,
                                      project_id=project,resources=None,stage='unittest',
                                      transform=transform if altered else None,
                                      reject_python_bytecode=True)
        result = _observation(run)
        if result.get('status') in ('passed','targeted'):
            if (result.get('test') != Path(test).stem+'.'+case['method']
                    or result.get('assertion') != node.lineno or result.get('testsRun') != 1
                    or result.get('assertionReached') is not True or result.get('errors') != 0
                    or result.get('skipped') != 0 or not set(lines if altered else lines[:1]).issubset(result['lines'])
                    or result.get('failures') != ([node.lineno] if result['status']=='targeted' else [])):
                raise ValueError('Observation does not match its source, test or assertion')
        records[phase] = dict(run=run,observation=result)
        statuses.append(result['status'])
    return dict(case=case, pins=pins, records=records, normalized=normalized,
                observations=statuses, finding=classify(*statuses))


def _validate(plan, topology):
    if (plan['version'] != 1 or plan['product'] != topology['product']
            or not graph.ID.fullmatch(plan['product']) or not plan['cases']):
        raise ValueError('Select the matching product graph and nonempty controls')
    kinds = {item['id']:item['kind'] for item in topology['nodes']}
    links = {(e['source_id'],e['target_id']) for e in topology['edges'] if e['relation']=='specifies'}
    ids = {'lean'}
    for case in plan['cases']:
        req, feature = case['requirement'],case['feature']
        if (not graph.ID.fullmatch(case['id']) or case['id'] in ids or not case['fault'].strip()
                or kinds.get(req)!='requirement' or kinds.get(feature)!='feature' or (req,feature) not in links):
            raise ValueError('Use distinct controls with a specified feature in the product graph')
        ids.add(case['id'])


def check_model(binding, folder):
    """Replay every implementation decision as an independently checked Lean example."""
    from itertools import product
    import agent_lean
    spec = graph.parse(binding.read_bytes())
    lean = direct(Path(spec['path']))
    if digest(lean) != spec['sha256']:
        raise ValueError('Verify the local Lean binding')
    model = Path(__file__).resolve().parents[1]/'knowledge/AssertionEvidence.lean'
    source = model.read_text(encoding='utf8')
    examples = []
    for values in product(('passed','targeted','unresolved'), repeat=4):
        outcome = classify(*values)
        examples.append('example : classify '+' '.join(values)+' = '+outcome+' := rfl')
    checks = '\nopen AssertionEvidence AssertionEvidence.Observation AssertionEvidence.Finding\n'
    checks += '\n'.join(examples)+'\n'
    negative = 'example : classify passed targeted passed passed = detected := rfl'
    import test_design as design
    test_model = model.with_name('TestDesign.lean')
    truth = ('false','true')
    decisions = []
    for a,b in product(range(2), repeat=2):
        actual = design.verdict(bool(a),bool(b))
        decisions.append(f'example : verdict {truth[a]} {truth[b]} = {actual} := rfl')
    for a,b in product(('allow','deny','missing','conflict'),repeat=2):
        decisions.append(f'example : boundary {a} {b} = {truth[design.boundary(a,b)]} := rfl')
    for bits in product((False,True),repeat=4):
        args = ' '.join(truth[b] for b in bits)
        decisions.append(f'example : eligible {args} = {truth[design.eligible(*bits)]} := rfl')
    checks += '\n'+test_model.read_text(encoding='utf8')+'\nopen TestDesign TestDesign.Verdict\n'
    checks += '\n'.join(decisions)+'\n'
    import test_interval as intervals
    interval_model = model.with_name('TestInterval.lean')
    concrete = []
    for lo,hi in ((1,3),(1,4),(-3,-3),(-4,-3),(-100,200)):
        contract = dict(lower=lo,upper=hi,input='x',source='model',rejection='unchanged')
        table = intervals.derive(contract)
        for case in table['cases']:
            x = case['inputs']['x']
            args = f'({lo}) ({hi}) ({x})'
            expected = case['verdict']=='allow'
            concrete.append(f'example : inside {args} = {truth[expected]} := rfl')
            for yes,same in product((False,True),repeat=2):
                result = intervals.compare(expected,yes,b'a',b'a' if same else b'b')
                concrete.append(f'example : agrees {args} {truth[yes]} {truth[same]} = {truth[result]} := rfl')
    checks += '\n'+interval_model.read_text(encoding='utf8')+'\nopen TestInterval\n'
    checks += '\n'.join(concrete)+'\n'
    folder.mkdir()
    runs = []
    for name,code in [('Model',source+checks),('Negative',source+checks+negative+'\n')]:
        path = folder/(name+'.lean')
        path.write_bytes(code.encode())
        output,record = agent_lean._invoke(lean,['--json',path.name],folder,name+'.log',60)
        errors = agent_lean._diagnostics(output,'error')
        if (record['status']!='completed' or digest(lean)!=spec['sha256']
                or record['sourceSha256']!=sha256(code.encode()).hexdigest()
                or (name=='Model' and (record['exitCode']!=0 or errors or 'sorry' in output))
                or (name=='Negative' and (record['exitCode']!=1 or len(errors)!=1
                                         or 'detected' not in errors[0] or 'targeted' not in errors[0]))):
            raise ValueError('Review Lean output for '+name+' in '+str(folder))
        runs.append(record)
    return dict(status='classification-only', combinations=len(examples),
                executable=spec['sha256'], model=digest(model), runs=runs,
                designModel=digest(test_model),designCombinations=len(decisions),
                intervalModel=digest(interval_model),intervalExamples=len(concrete))


def summarize(cases):
    summary = {}
    for row in cases:
        counts = summary.setdefault(row['requirement'], {})
        counts[row['finding']] = 1 + counts.get(row['finding'],0)
    return summary


def verify_report(checkout, revision, plan_path, output, sha):
    """Replay the classification against retained raw observations and Git blobs."""
    report = graph.parse((output/'report.json').read_bytes())
    raw = _blob(checkout, revision, plan_path)
    plan = graph.parse(raw)
    topology = _snapshot(checkout, revision)
    _validate(plan,graph.parse(topology))
    if (report['revision'] != revision or digest(output/'report.json') != sha
            or report['product'] != plan['product'] or report['plan'] != plan_path
            or report['planSha256'] != sha256(raw).hexdigest()
            or report['graphSha256'] != sha256(topology).hexdigest()
            or report['runnerSha256'] != digest(Path(__file__).resolve())
            or report['probeSha256'] != digest(Path(__file__).with_name('unittest_probe.py').resolve())
            or report['semanticReview'] != 'pending' or report['acceptance'] is not False):
        raise ValueError('Review identity, evidence or claim changed')
    for item,case in zip(report['cases'],plan['cases'],strict=True):
        folder = child(output,case['id'])
        file = child(folder,'result.json')
        result = graph.parse(file.read_bytes())
        if (item['resultSha256'] != digest(file) or result['case'] != case
                or item['finding']!=result['finding']
                or any(item[k]!=case[k] for k in ('id','feature','requirement'))):
            raise ValueError('Check the individual test record against the plan')
        if 'reason' in result:
            if result['finding']!='inconclusive':
                raise ValueError('An unavailable observation cannot establish a detection')
            continue
        actual = []
        for name,record in result['records'].items():
            if name not in ('original','control','normalized','normalized-control'):
                raise ValueError('Unknown observation')
            run = record['run']
            for stream in ('stdout','stderr'):
                if Path(run[stream]) != child(folder,name+'/'+stream+'.log'):
                    raise ValueError('Unexpected test output path')
            if record['observation'] != _observation(run):
                raise ValueError('Missing raw observation')
        for name in ['original','control','normalized','normalized-control']:
            if not result['normalized'] and name.startswith('normalized'):
                actual.append(actual[-2])
            else:
                actual.append(result['records'][name]['observation']['status'])
        if actual!=result['observations'] or classify(*actual)!=item['finding']:
            raise ValueError('Inconsistent classification')
    if report['byRequirement']!=summarize(report['cases']):
        raise ValueError('Inconsistent requirement summary')
    for run in report['model'].get('runs',[]):
        for kind in ('log','source'):
            if digest(child(output,run[kind+'Path']))!=run[kind+'Sha256']:
                raise ValueError('Lean input or log differs from the receipt')
    return report


def measure(checkout, revision, plan_path, output, *, lean_binding=None):
    require_local_execution()
    if not graph.COMMIT.fullmatch(revision) or not runner._stable(checkout, revision):
        raise ValueError('Choose a clean exact revision for the experiment')
    plan_blob = _blob(checkout, revision, plan_path)
    topology_blob = _snapshot(checkout, revision)
    plan = graph.parse(plan_blob)
    _validate(plan, graph.parse(topology_blob))
    for directory in plan['imports']:
        child(checkout.path,directory)
    direct(output)
    if output.is_relative_to(checkout.path):
        raise ValueError('Keep test logs outside the source checkout')
    output.mkdir(parents=True,exist_ok=False)
    model = check_model(lean_binding,output/'lean') if lean_binding else dict(status='not-run')
    rows = []
    for case in plan['cases']:
        folder = child(output,case['id'])
        try:
            row = _exercise(checkout, revision, folder, case, plan['imports'], plan['product'])
        except (ValueError, SyntaxError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
            row = dict(case=case, finding='inconclusive', reason=str(exc))
        runner._write_new(folder/'result.json',row)
        rows.append(row)
        print(case['id'],row['finding'],row.get('reason',''),file=sys.stderr,flush=True)
    report = dict(version=1, revision=revision, product=plan['product'],
                  plan=plan_path, planSha256=sha256(plan_blob).hexdigest(),
                  graphSha256=sha256(topology_blob).hexdigest(),
                  runnerSha256=digest(Path(__file__).resolve()),
                  probeSha256=digest(Path(__file__).with_name('unittest_probe.py').resolve()),
                  model=model, semanticReview='pending', acceptance=False,
                  cases=[dict(id=r['case']['id'], requirement=r['case']['requirement'],
                              feature=r['case']['feature'], finding=r['finding'],
                              resultSha256=digest(output/r['case']['id']/'result.json')) for r in rows])
    if not runner._stable(checkout, revision):
        raise ValueError('Source moved before collection. Retain individual records')
    report['byRequirement'] = summarize(report['cases'])
    runner._write_new(output/'report.json',report)
    return verify_report(checkout,revision,plan_path,output,digest(output/'report.json'))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--repo', required=True, type=Path)
    cli.add_argument('--commit', required=True)
    cli.add_argument('--plan', required=True)
    cli.add_argument('--output', required=True, type=Path)
    cli.add_argument('--lean-binding', type=Path)
    args = cli.parse_args()
    for name in list(os.environ):
        if name.startswith('GIT_'):
            del os.environ[name]
    os.environ.update(GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_GLOBAL=os.devnull,
                      GIT_CONFIG_NOSYSTEM='1', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
    checkout = import_module('product-gate').Checkout(args.repo)
    report = measure(checkout,args.commit,args.plan,args.output.absolute(),lean_binding=args.lean_binding)
    print(json.dumps(dict(revision=args.commit,byRequirement=report['byRequirement'],
                          reportSha256=digest(args.output.absolute()/'report.json'))))
    return 2 if any(r['finding']=='inconclusive' for r in report['cases']) else 0


if __name__ == '__main__':
    raise SystemExit(main())

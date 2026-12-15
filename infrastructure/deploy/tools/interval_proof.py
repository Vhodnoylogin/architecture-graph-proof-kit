"""Check a saved integer scenario table in Lean before emitting executable tests."""
from hashlib import sha256
from pathlib import Path
import tempfile

from dependency_graph import compact
from workspace_layout import digest, read


def model_inputs(spec):
    """Use only integer literals and predefined Lean names. Exclude all free text."""
    from test_interval import derive
    contract = spec['interval']
    cases = derive(contract)['cases']
    if compact(spec['cases'])!=compact(cases):
        raise ValueError('Re-derive the case table before formal verification')
    lo,hi = contract['lower'],contract['upper']
    values = [row['inputs'][contract['input']] for row in cases]
    rows = []
    for case,value in zip(cases,values):
        allowed = case['verdict']=='allow'
        args = f'({lo}) ({hi}) ({value})'
        outcome = str(allowed).lower()
        rows.append(f'example : inside {args} = {outcome} := rfl')
        rows.append(f'example : agrees {args} {outcome} true = true := rfl')
        rows.append(f'example : agrees {args} {outcome} false = {outcome} := rfl')
    # A discarded inclusive endpoint must be contradicted, not just ill-typed.
    negative = f'example : inside ({lo}) ({hi}) ({hi}) = false := rfl'
    return rows,negative


def check(spec, executable, expected, folder):
    import agent_lean
    rows,negative = model_inputs(spec)
    model = Path(__file__).resolve().parents[1]/'knowledge/TestInterval.lean'
    raw = model.read_bytes()
    positive = raw+b'\nopen TestInterval\n'+('\n'.join(rows)+'\n').encode()
    runs = []
    for name,code in [('Cases',positive),('Counterexample',positive+(negative+'\n').encode())]:
        if digest(executable)!=expected:
            raise ValueError('Check the local Lean executable binding')
        path = folder/(name+'.lean')
        path.write_bytes(code)
        text,run = agent_lean._invoke(executable,['--json',path.name],folder,name+'.log',60)
        errors = agent_lean._diagnostics(text,'error')
        if (run['status']!='completed' or digest(executable)!=expected
                or run['sourceSha256']!=sha256(code).hexdigest()
                or digest(folder/(name+'.log'))!=run['logSha256'] or 'sorry' in text
                or (name=='Cases' and (errors or run['exitCode']!=0))
                or (name=='Counterexample' and (run['exitCode']!=1 or len(errors)!=1
                    or 'type mismatch' not in errors[0].lower()
                    or 'inside' not in errors[0] or 'false' not in errors[0]))):
            raise ValueError('Review the integer contract, Lean binding or negative control')
        runs.append(dict(source=run['sourceSha256'],log=run['logSha256'],exitCode=run['exitCode']))
    return dict(status='model-checked',design=spec['sha256'],model=sha256(raw).hexdigest(),
                executable=expected,examples=len(rows),runs=runs,acceptance=False)


def for_task(task, state, spec):
    from workspace_review import profiles
    if 'agents' not in task.layout.machine:
        raise ValueError('Configure local Lean for test-code. Scenario data remain available via test-vectors')
    cli,_,host = profiles(task.layout)
    pin = read(host)['lean']
    executable = cli.checked_file(pin['path'],pin['sha256'])
    with tempfile.TemporaryDirectory(dir=task.root(state),prefix='verify-integer-') as tmp:
        return check(spec,executable,pin['sha256'],Path(tmp))

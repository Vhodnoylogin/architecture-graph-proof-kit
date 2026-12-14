"""Session-bound Workflow 2 task and proved procedure verification."""
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import context_delivery
import cycle_supervisor as supervisor
from layout import project_path, project_relative
from resource_manager import host_state


def applies_to(repo, checkout):
    """Identify the opted-in fixture without affecting unrelated workspaces."""
    name = os.environ.get('AGPK_W2_DISPOSABLE_FIXTURE')
    if not name:
        return False
    root = Path(name)
    if not root.is_absolute():
        return False
    root = root.resolve()
    return all(Path(path).resolve().is_relative_to(root) for path in (repo, checkout))


def require_fixture(repo, checkout):
    name = os.environ.get('AGPK_W2_DISPOSABLE_FIXTURE')
    if not name:
        raise ValueError('W2 standard fixture is disabled')
    root = Path(name)
    temp = Path(tempfile.gettempdir()).resolve()
    if (not root.is_absolute() or root.resolve() != root or root == temp or not root.is_relative_to(temp)
            or not root.is_dir() or not all(Path(path).resolve().is_relative_to(root)
                                            for path in (repo, checkout, host_state()))):
        raise ValueError('W2 standard fixture requires isolated temporary journal, product and host state')
    return root


def session_workspace(repo):
    """Identify an isolated workspace for routing. Verify its host record before use."""
    path = Path(repo).parent / 'intent.json'
    return path.exists() or path.is_symlink()


def require_registered(repo, project, product, checkout, session):
    """Resolve the addressed W2 product through the actual session route and saved policy."""
    import experimental_session_router as router
    import product_bootstrap as bootstrap
    repo = Path(supervisor._path(repo))
    checkout = Path(supervisor._path(checkout))
    intent_path = repo.parent / 'intent.json'
    if (not session or not intent_path.is_file() or intent_path.resolve() != intent_path
            or intent_path.stat().st_size > 65536):
        raise ValueError('Run AGPK isolate on the enrolled checkout, then start on its returned session checkout')
    intent = json.loads(intent_path.read_bytes())
    if (not isinstance(intent, dict) or intent.get('session') != session or intent.get('project') != project
            or not isinstance(intent.get('source'), str) or not Path(intent['source']).is_absolute()):
        raise ValueError('The W2 workspace belongs to a different session or project')
    source = Path(supervisor._path(intent['source']))
    route = router.resolve(source, project, session)
    if not route or (route['journal'], route['product'], route['checkout']) != (str(repo), product, str(checkout)):
        raise ValueError('The W2 operation requires the registered journal and product of this session')
    bootstrap._product(repo, project, supervisor.protected_targets(), product, checkout)
    gate = bootstrap._gate_for(repo, project)
    revision = gate.graph_cli.commit_sha(repo, 'HEAD')
    policy = gate.policy_at(repo, project, revision)
    gate.required_checks(policy, product)
    if policy[product].get('workflow') != 2:
        raise ValueError('This product is not enrolled in Workflow 2')


def require_task_scope(repo, project, product, checkout, session):
    if applies_to(repo, checkout):
        require_fixture(repo, checkout)
    else:
        require_registered(repo, project, product, checkout, session)


TEST_COMMAND = [sys.executable, '-I', '-B', '-c',
    "import sys,unittest;sys.path.insert(0,'.');s=unittest.defaultTestLoader.loadTestsFromName('test_counter');"
    "n=s.countTestCases();r=unittest.TextTestRunner(verbosity=2).run(s);sys.exit(0 if n and r.wasSuccessful() else 1)"]
ACCEPT_COMMAND = [sys.executable, '-I', '-B', '-c',
    "import subprocess,sys;p=subprocess.run([sys.executable,'-I','-B','counter.py','0'],capture_output=True);"
    "sys.stdout.buffer.write(p.stdout);sys.stderr.buffer.write(p.stderr);"
    "sys.exit(0 if p.returncode==0 and p.stdout.strip()==b'1' else 1)"]


def prepare(repo, project, store, checkout, product, plan_id, rows, edges, stage, session, procedure_id=None, *, registered=False):
    from product_development import ids
    import product_plan
    gate = import_module('product-gate')
    if (stage not in ('test', 'acceptance') or not ids([plan_id]) or not session
            or (procedure_id is None and product != 'counter')
            or (procedure_id is not None and not ids([procedure_id]))):
        raise ValueError('Use a Workflow 2 plan, registered procedure, stage and session identifier')
    if registered:
        if procedure_id is None:
            raise ValueError('Select a project procedure from the proved plan')
        require_registered(repo, project, product, checkout.path, session)
    else:
        require_fixture(repo, checkout.path)
    gate.require_binding(checkout, repo, project, product)
    path = project_path(repo, project) / product_plan.DIRECTORY / (plan_id + '.json')
    reference = gate.plan_reference(repo, project, path, path.with_suffix('.receipt.json'))
    plan, proof = gate.selected_documents(repo, project, reference)
    if plan['version'] != 2 or plan['product'] != product:
        raise ValueError('The selected Workflow 2 plan must identify this product')
    commit = checkout.head()
    parent, _ = gate.commit_parent_and_tree(checkout, commit)
    target = supervisor._target(repo, project, product, checkout.path)
    session_key = supervisor._session(session)
    import experimental_w2_task
    task = experimental_w2_task.require(repo, project, {'id': target}, session, product, checkout.path,
                                         plan_id, receipt=reference['receiptSha256'])
    if task['baseline'] != parent or task['decisionId'] not in plan['decisions']:
        raise ValueError('The W2 proof does not match this session task decision and baseline')
    context_delivery.require_confirmed(target, session_key, parent, require_plan=True,
                                       expected_evidence=reference['receiptSha256'])
    with supervisor.database() as db:
        start = db.execute("SELECT seq,outcome,revision FROM events WHERE target=? AND session=? AND step='start' "
                           'ORDER BY seq DESC LIMIT 1', (target, session_key)).fetchone()
        plan_event = db.execute("SELECT seq,outcome,revision FROM events WHERE target=? AND session=? AND step='plan' "
                                "AND evidence=? AND outcome='passed' ORDER BY seq DESC LIMIT 1",
                                (target, session_key, reference['receiptSha256'])).fetchone()
    if (not start or not plan_event or start['outcome'] != 'passed' or start['revision'] != parent
            or plan_event['revision'] != parent or plan_event['seq'] <= start['seq']):
        raise ValueError('The confirmed plan belongs to another session or baseline')
    gate.check_commit_plan(repo, project, checkout.path, commit, reference, source_graph_plan=plan)
    product_plan.check_scope(repo, project, store, plan, proof, rows, edges, parent, check_impact=False)
    profile = procedure_id or ('counter-fixture-unittest' if stage == 'test' else 'counter-fixture-acceptance')
    relative = f'knowledge/product-procedures/{profile}.json'
    if not any(relative in model['evidence'] for model in plan['models']):
        raise ValueError('The proved plan does not include the selected project procedure')
    file = project_path(repo, project) / relative
    if file.resolve() != file or not file.is_file():
        raise ValueError('The project procedure evidence is unavailable')
    raw = file.read_bytes()
    if proof['inputs']['files'].get(project_relative(project) + '/' + relative) != sha256(raw).hexdigest():
        raise ValueError('The project procedure evidence changed')
    spec = json.loads(raw)
    if procedure_id is not None:
        if not isinstance(spec, dict):
            raise ValueError('The W2 procedure descriptor must be an object')
        import experimental_w2_procedures
        if spec.get('kind') == 'python-unittest':
            command = experimental_w2_procedures.python_unittest(spec, checkout, commit, product=product, stage=stage,
                                                                 acceptance=plan.get('productAcceptance'))
        else:
            import experimental_w2_native
            command = experimental_w2_native.command(
                spec, checkout, commit, repo=repo, project=project, product=product, stage=stage,
                journal_commit=proof['journalCommit'], registered=registered, acceptance=plan.get('productAcceptance'))
        context_delivery.require_confirmed(target, session_key, parent, require_plan=True,
                                           expected_evidence=reference['receiptSha256'])
        experimental_w2_task.require(repo, project, {'id': target}, session, product, checkout.path,
                                     plan_id, receipt=reference['receiptSha256'])
        return reference, commit, parent, command
    name, args = ('test_counter.py', ['unittest', 'test_counter']) if stage == 'test' else ('counter.py', ['counter-cli-zero-input'])
    if (not isinstance(spec, dict) or set(spec) != {'version', 'product', 'procedure', 'arguments', 'runnerPins'}
            or type(spec['version']) is not int or spec['version'] != 1
            or spec['product'] != product or spec['procedure'] != profile or spec['arguments'] != args
            or not isinstance(spec['runnerPins'], dict) or set(spec['runnerPins']) != {name}
            or not isinstance(spec['runnerPins'][name], str) or not re.fullmatch(r'[a-f0-9]{64}', spec['runnerPins'][name])):
        raise ValueError('The fixture procedure is not the fixed profile')
    blob = checkout.run('cat-file', 'blob', commit + ':' + name).stdout
    if sha256(blob).hexdigest() != spec['runnerPins'][name]:
        raise ValueError('The fixture runner differs from its proved plan')
    if stage == 'acceptance' and plan['productAcceptance'] != {'status': 'required',
            'scenario': 'counter-cli-zero-input', 'criteria': ['The command prints 1 for input 0']}:
        raise ValueError('The fixture acceptance scenario differs from its plan')
    context_delivery.require_confirmed(target, session_key, parent, require_plan=True,
                                       expected_evidence=reference['receiptSha256'])
    experimental_w2_task.require(repo, project, {'id': target}, session, product, checkout.path,
                                 plan_id, receipt=reference['receiptSha256'])
    return reference, commit, parent


def require_own_test(repo, project, checkout, product, session, commit, evidence):
    target = supervisor._target(repo, project, product, checkout)
    with supervisor.database() as db:
        row = db.execute("SELECT 1 FROM events WHERE target=? AND session=? AND step='test' AND outcome='passed' "
                         'AND revision=? AND evidence=?', (target, supervisor._session(session), commit, evidence)).fetchone()
    if not row:
        raise ValueError('Acceptance requires this session’s exact passing test receipt')

"""Explicitly enabled, session-local *experimental* native-editor admission only.

This is not production admission or publication. The coordinator is responsible
for the meaning of the full user history; this code checks identity and integrity.
"""
from hashlib import sha256
import json
from pathlib import Path

import cycle_supervisor as supervisor
import experimental_chat_history as history
import experimental_split_plan as split
from layout import project_relative
import product_architecture
import product_plan
from storage_io import atomic_write


def enabled(repo, project):
    repo = Path(supervisor._path(repo))
    flag = repo.parent / 'local/agpk-experiments/primary-edit.json'
    if not flag.exists():
        return False
    if flag.resolve() != flag or flag.is_symlink() or not flag.is_file() or flag.stat().st_size > 4096:
        raise ValueError('The experimental edit flag must be a direct protected file')
    return json.loads(flag.read_bytes()) == {'version': 1, 'project': project, 'mode': 'session-local-edit-only'}


def trusted_route(repo, project, session):
    """Reopen the protected route from its own bound session workspace."""
    repo = Path(supervisor._path(repo))
    intent = repo.parent / 'intent.json'
    if (not enabled(repo, project) or intent.resolve() != intent or intent.is_symlink()
            or not intent.is_file() or intent.stat().st_size > 65536):
        raise ValueError('This isolated session has no enabled edit route')
    value = json.loads(intent.read_bytes())
    if value.get('session') != session or value.get('project') != project:
        raise ValueError('This isolated route belongs to another chat')
    source = Path(supervisor._path(value['source']))
    if not enabled(source, project):
        raise ValueError('Session-local editing is disabled at the source journal')
    import experimental_session_router
    route = experimental_session_router.resolve(source, project, session)
    if not route or route['journal'] != str(repo):
        raise ValueError('This isolated journal is not bound to the trusted chat')
    return route


def require_admission(repo, project, target, session, *, require_plan=True):
    route = trusted_route(repo, project, session)
    return admission(repo, project, route, session, target, supervisor._session(session), require_plan=require_plan)


def remember(repo, project, context, digest):
    """Record enough protected context to replay the exact receipt, never grant admission here."""
    if not enabled(repo, project):
        return
    path = Path(supervisor._path(repo)).parent / 'local/agpk-experiments/edit-context.json'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The edit context path must be direct')
    value = {'version': 1, 'session': context['session'], 'product': context['product'],
             'checkout': supervisor._path(context['checkout']), 'plan_id': context['plan_id'],
             'task_text': context['task_text'], 'quote': context['source']['quote'], 'receiptSha256': digest}
    atomic_write(path, json.dumps(value, sort_keys=True, ensure_ascii=False) + '\n')


def remember_rebinding(repo, project, context, binding):
    """Save only the coordinator's reassessment of this same exact proved plan."""
    if not enabled(repo, project):
        return
    path = Path(supervisor._path(repo)).parent / 'local/agpk-experiments/edit-context.json'
    if path.resolve() != path or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('Prepare the experimental plan before reassessing this session')
    value = json.loads(path.read_bytes())
    if (value.get('session') != context['session'] or value.get('product') != context['product']
            or value.get('checkout') != supervisor._path(context['checkout'])
            or value.get('plan_id') != context['plan_id'] or value.get('task_text') != context['task_text']
            or value.get('quote') != context['source']['quote']
            or value.get('receiptSha256') != binding.get('previousReceiptSha256')):
        raise ValueError('The reassessed task differs from this session plan; prepare a new plan')
    value['rebinding'] = binding
    atomic_write(path, json.dumps(value, sort_keys=True, ensure_ascii=False) + '\n')


def admission(repo, project, route, trusted_session, target, hashed_session, *, require_plan=True):
    """Empty string permits the native patch; all validation failures stay closed."""
    repo = Path(supervisor._path(repo))
    if (not enabled(repo, project) or route['session'] != trusted_session
            or supervisor._session(trusted_session) != hashed_session
            or target['repo'] != str(repo) or target['project'] != project
            or target['product'] != route['product'] or target['checkout'] != route['checkout']):
        raise ValueError('The experimental edit does not belong to this isolated session')
    path = repo.parent / 'local/agpk-experiments/edit-context.json'
    if path.resolve() != path or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('No protected experimental edit context exists for this session')
    context = json.loads(path.read_bytes())
    if (not isinstance(context, dict) or set(context) not in ({'version', 'session', 'product', 'checkout',
            'plan_id', 'task_text', 'quote', 'receiptSha256'}, {'version', 'session', 'product', 'checkout',
            'plan_id', 'task_text', 'quote', 'receiptSha256', 'rebinding'}) or context['version'] != 1
            or context['session'] != trusted_session or context['product'] != target['product']
            or context['checkout'] != target['checkout']):
        raise ValueError('The experimental edit context does not match this session')
    plan_id = context['plan_id']
    if not isinstance(plan_id, str) or not supervisor.ID.fullmatch(plan_id) or ':' in plan_id:
        raise ValueError('The experimental plan ID is invalid')
    receipt_path = repo / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.experimental-receipt.json')
    raw, _ = product_plan._document(repo, project, receipt_path, '.experimental-receipt.json')
    if sha256(raw).hexdigest() != context['receiptSha256']:
        raise ValueError('The experimental receipt changed')
    receipt = json.loads(raw)
    revision = supervisor._git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    import context_delivery
    start_token = context_delivery.require_confirmed(target['id'], hashed_session, revision, require_plan=require_plan,
                                                     expected_evidence=context['receiptSha256'] if require_plan else None)
    def events():
        with supervisor.database() as db:
            start = db.execute("SELECT seq, outcome, revision FROM events WHERE target=? AND actor='coordinator' "
                               "AND step='start' AND session=? ORDER BY seq DESC LIMIT 1",
                               (target['id'], hashed_session)).fetchone()
            plan = db.execute("SELECT seq, outcome, revision, evidence FROM events WHERE target=? "
                              "AND actor='experimental-primary-model' AND step='plan' AND session=? ORDER BY seq DESC LIMIT 1",
                              (target['id'], hashed_session)).fetchone()
            return tuple(tuple(row) if row else None for row in (start, plan))
    start, plan = events()
    if (not start or not plan or start[1:] != ('passed', revision) or plan[1:] != ('passed', revision, context['receiptSha256'])
            or plan[0] <= start[0] or receipt['productCommit'] != revision):
        raise ValueError('This session has no current verified experimental plan for the checkout baseline')
    sessions = Path.home() / '.codex/sessions'
    source = history.find_direct_quote(sessions, trusted_session, context['quote'])
    kwargs = dict(session=trusted_session, product=target['product'], checkout=target['checkout'],
                  plan_id=plan_id, sessions=sessions, source=source, task_id=plan_id,
                  task_text=context['task_text'], _allow_dirty=True)
    prepared = split.prepare(repo, project, **kwargs)
    expected = {k: v for k, v in receipt.items() if k not in {'checks', 'architecture', 'testProofs'}}
    binding = context.get('rebinding')
    if binding is None:
        if prepared[0] != expected:
            raise ValueError('The task or user history changed; reassess this task with experimental-rebind')
        assessed = receipt['inputs']['experimentalSplit']
    else:
        reassessed = split.rebind_same_task(repo, project, receipt, coordinator_assessment='same-task', **kwargs)
        if reassessed != binding:
            raise ValueError('The task or user history changed again; reassess this task with experimental-rebind')
        assessed = binding
    product_architecture.validate_receipt(*prepared[2], receipt.get('architecture'))
    plan_doc = product_plan.read_plan(repo, project, repo / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json'))
    product_plan.verify_test_proofs(plan_doc['tests'], plan_doc['architecture']['topology'], prepared[2][0], receipt)
    checks = receipt.get('checks')
    if (not isinstance(checks, list) or len(checks) != len(plan_doc['models'])
            or any(c.get('candidate', {}).get('status') != 'covers' or c.get('negative', {}).get('status') != 'weaker' for c in checks)):
        raise ValueError('The experimental formal proof is incomplete')
    if events() != (start, plan) or path.read_bytes() != (json.dumps(context, sort_keys=True, ensure_ascii=False) + '\n').encode('utf8'):
        raise ValueError('The experimental session proof changed during admission')
    if (history.prompt_generation(repo, project, trusted_session) != assessed['promptGeneration']
            or history.snapshot(sessions, trusted_session) != assessed['userHistory']):
        raise ValueError('The user history changed during admission')
    if context_delivery.require_confirmed(target['id'], hashed_session, revision, require_plan=require_plan,
            expected_evidence=context['receiptSha256'] if require_plan else None) != start_token:
        raise ValueError('The start context changed during admission')
    return ''


def validate_committed(repo, project, target, session, commit, reference, plan, receipt, *, coordinator_same_task=False):
    """Recheck an exact sealed implementation and saved split evidence for a local test."""
    route = trusted_route(repo, project, session)
    if (target['checkout'] != route['checkout'] or target['repo'] != route['journal']
            or target['product'] != route['product']):
        raise ValueError('The implementation belongs to a different isolated session')
    context_path = Path(supervisor._path(repo)).parent / 'local/agpk-experiments/edit-context.json'
    if (context_path.resolve() != context_path or context_path.is_symlink() or not context_path.is_file()
            or context_path.stat().st_size > 65536):
        raise ValueError('The isolated task context is unavailable')
    context = json.loads(context_path.read_bytes())
    if (context.get('session') != session or context.get('product') != target['product']
            or context.get('checkout') != target['checkout'] or context.get('plan_id') != plan['id']
            or context.get('receiptSha256') != reference['receiptSha256']):
        raise ValueError('The implementation or plan belongs to a different isolated task')
    if supervisor._git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip() != commit:
        raise ValueError('Test the exact current isolated implementation commit')
    with supervisor.database() as db:
        hashed = supervisor._session(session)
        start = db.execute("SELECT seq,outcome,revision FROM events WHERE target=? AND actor='coordinator' "
                           "AND step='start' AND session=? ORDER BY seq DESC LIMIT 1", (target['id'], hashed)).fetchone()
        event = db.execute("SELECT seq,outcome,revision,evidence FROM events WHERE target=? "
                           "AND actor='experimental-primary-model' AND step='plan' AND session=? ORDER BY seq DESC LIMIT 1",
                           (target['id'], hashed)).fetchone()
    if (not start or not event or start['outcome'] != 'passed' or event['outcome'] != 'passed'
            or start['revision'] != receipt['productCommit'] or event['revision'] != start['revision']
            or event['seq'] <= start['seq'] or event['evidence'] != reference['receiptSha256']):
        raise ValueError('This chat has no proved plan for the implementation baseline')
    import context_delivery
    start_token = context_delivery.require_confirmed(target['id'], supervisor._session(session), receipt['productCommit'],
                                                     require_plan=True, expected_evidence=reference['receiptSha256'])
    sessions = Path.home() / '.codex/sessions'
    source = history.find_direct_quote(sessions, session, context['quote'])
    assessed = context.get('rebinding') or receipt['inputs']['experimentalSplit']
    if context.get('rebinding') and (assessed.get('previousReceiptSha256') != reference['receiptSha256']
            or assessed.get('assessment') != 'coordinator-same-task' or assessed.get('admission') is not False
            or assessed.get('implementationCommit', commit) != commit):
        raise ValueError('The task reassessment is invalid for this exact implementation')
    generation = history.prompt_generation(repo, project, session)
    user_history = history.snapshot(sessions, session)
    if not coordinator_same_task and (generation != assessed['promptGeneration'] or user_history != assessed['userHistory']):
        raise ValueError('Reassess the same task after the latest user message before running its test')
    registration = supervisor._git(str(repo), 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    split.verify_saved_for_gate(repo, project, registration, plan, receipt, sessions=sessions, source=source,
                                task_id=plan['id'], task_text=context['task_text'])
    if (history.prompt_generation(repo, project, session) != generation
            or history.snapshot(sessions, session) != user_history
            or supervisor._git(target['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip() != commit
            or context_delivery.require_confirmed(target['id'], supervisor._session(session), receipt['productCommit'],
               require_plan=True, expected_evidence=reference['receiptSha256']) != start_token):
        raise ValueError('The task or implementation changed while preparing the test')
    if coordinator_same_task:
        return {'version': 1, 'previousReceiptSha256': reference['receiptSha256'], 'userHistory': user_history,
                'promptGeneration': generation, 'assessment': 'coordinator-same-task',
                'formalProofRerun': False, 'admission': False, 'implementationCommit': commit}
    return {'status': 'experimental-committed-plan-verified', 'admission': False}


def rebind_committed(repo, project, context, receipt):
    """The coordinator reassesses one already sealed commit; no solver is rerun."""
    import product_bootstrap
    from layout import project_path
    session = context['session']
    route = trusted_route(repo, project, session)
    checkout = Path(supervisor._path(context['checkout']))
    target = product_bootstrap._product(repo, project, supervisor.protected_targets(), context['product'], checkout)
    if route['checkout'] != str(checkout):
        raise ValueError('The implementation belongs to another session')
    gate = product_bootstrap._gate_for(repo, project)
    product = gate.Checkout(checkout)
    plan_path = project_path(repo, project) / product_plan.DIRECTORY / (context['plan_id'] + '.json')
    proof_path = plan_path.with_suffix('.experimental-receipt.json')
    reference = gate.plan_reference(repo, project, plan_path, proof_path)
    plan, actual = gate.selected_documents(repo, project, reference)
    if actual != receipt:
        raise ValueError('The experimental receipt changed')
    commit = product.head()
    gate.check_commit_plan(repo, project, checkout, commit, reference, source_graph_plan=plan)
    parent, _ = gate.commit_parent_and_tree(product, commit)
    if parent != receipt['productCommit']:
        raise ValueError('The sealed implementation does not have this plan baseline as parent')
    return validate_committed(repo, project, target, session, commit, reference, plan, receipt,
                              coordinator_same_task=True)

"""Workflow 2 task provenance and coordinator reassessment.

This records what the coordinator assessed against direct user history. It is
not an owner signature, a semantic proof, an OS sandbox or a live admission.
"""
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re

import context_delivery
import cycle_supervisor as supervisor
import experimental_chat_history as history
import experimental_decision_task as decisions
import experimental_host_witness as witness
import experimental_w2_standard as standard
from save_lock import SaveLock
from storage_io import atomic_write


def _bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')


def _where(repo, project, target, session, plan):
    if (not isinstance(session, str) or not session or not isinstance(plan, str)
            or not supervisor.ID.fullmatch(plan) or ':' in plan):
        raise ValueError('Use this session and an exact W2 plan identifier')
    root = Path(supervisor.host_state()) / 'w2-task-bindings' / supervisor._session(session)[:24]
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink() or root.resolve() != root:
        raise ValueError('W2 task storage is redirected')
    name = sha256(_bytes([supervisor._path(repo), project, target['id'], session, plan])).hexdigest()[:24]
    return root / (name + '.json'), root / (name + '.lock')


def _observe(repo, project, session, sessions):
    generation = history.prompt_generation(repo, project, session)
    snapshot = history.snapshot(sessions, session)
    if (history.prompt_generation(repo, project, session) != generation
            or history.snapshot(sessions, session) != snapshot):
        raise ValueError('The current user history changed; retry the W2 task operation')
    return {'generation': generation, 'history': snapshot}


def _read(path, session):
    if path.is_symlink() or not path.is_file() or path.resolve() != path or path.stat().st_size > 65536:
        raise ValueError('Prepare this W2 task from the current user instruction before the plan')
    envelope = json.loads(path.read_bytes())
    if (not isinstance(envelope, dict) or set(envelope) != {'payload', 'witness'}
            or witness.verify('w2-task-binding', session, _bytes(envelope['payload']), envelope['witness'],
                              supervisor.host_state()) != 'verified'):
        raise ValueError('The W2 task binding is unavailable or unverifiable')
    return envelope['payload']


def _write(path, session, payload):
    envelope = {'payload': payload, 'witness': witness.sign('w2-task-binding', session, _bytes(payload),
                                                             supervisor.host_state())}
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError('The previous W2 task binding is unavailable')
        previous = path.read_bytes()
        archive = path.with_name(path.stem + '-' + sha256(previous).hexdigest()[:24] + '.history')
        from experimental_w2_review import _publish_exact
        _publish_exact(archive, previous)
    atomic_write(path, _bytes(envelope).decode('utf8') + '\n')


def _identity(repo, project, target, session, product, checkout, plan):
    return {'repo': supervisor._path(repo), 'project': project, 'target': target['id'],
            'session': session, 'product': product, 'checkout': supervisor._path(checkout), 'planId': plan}


def _valid(payload, identity):
    if (not isinstance(payload, dict) or set(payload) != {'version', 'identity', 'task', 'source', 'decisionId', 'decisionJournalCommit', 'decisionBindingSha256',
            'baseline', 'initial', 'current', 'receiptSha256', 'assessment', 'assessmentRationale'}
            or payload['version'] != 1 or payload['identity'] != identity
            or not isinstance(payload['decisionId'], int) or payload['decisionId'] <= 0
            or not isinstance(payload['decisionJournalCommit'], str)
            or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', payload['decisionJournalCommit'])
            or not isinstance(payload['decisionBindingSha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', payload['decisionBindingSha256'])
            or not isinstance(payload['task'], str) or not payload['task'].strip()
            or not isinstance(payload['source'], dict) or not isinstance(payload['initial'], dict)
            or not isinstance(payload['current'], dict)
            or payload['assessment'] not in ('coordinator-initial', 'coordinator-same-task')
            or (payload['assessment'] == 'coordinator-initial' and payload['assessmentRationale'] is not None)
            or (payload['assessment'] == 'coordinator-same-task'
                and (not isinstance(payload['assessmentRationale'], str)
                     or not 40 <= len(payload['assessmentRationale']) <= 2000))):
        raise ValueError('The W2 task binding does not match this session or task')
    return payload


def preplan(repo, project, target, session, product, checkout, plan, task, quote, *, sessions=None):
    standard.require_task_scope(repo, project, product, checkout, session)
    if (not isinstance(task, str) or not task.strip() or len(task) > 4000
            or not isinstance(quote, str) or not quote.strip() or len(quote) > 4000):
        raise ValueError('Provide the coordinator task description and an exact direct user quote')
    sessions = Path(sessions) if sessions is not None else Path.home() / '.codex' / 'sessions'
    identity = _identity(repo, project, target, session, product, checkout, plan)
    path, lock = _where(repo, project, target, session, plan)
    with SaveLock(lock, report=False):
        before = _observe(repo, project, session, sessions)
        source = history.find_direct_quote(sessions, session, quote)
        baseline = supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
        context_delivery.require_confirmed(target['id'], supervisor._session(session), baseline)
        if path.exists() or path.is_symlink():
            old = _valid(_read(path, session), identity)
            if (old['task'] != task.strip() or old['source'] != source or old['baseline'] != baseline
                    or old['current'] != before or old['receiptSha256'] is not None):
                raise ValueError('This plan identifier already belongs to another or changed task')
            return {'status': 'prepared', 'decisionId': old['decisionId'], 'reused': True,
                    'journalCommit': old['decisionJournalCommit'],
                    'classification': 'coordinator-assessed'}
        fixture = standard.applies_to(repo, checkout)
        result = decisions.record(repo, project, session=session, product=product, checkout=checkout,
                                  sessions=sessions, source=source, task_id=plan, task_text=task.strip(),
                                  w2_fixture=fixture, w2_registered=not fixture)
        if _observe(repo, project, session, sessions) != before:
            raise ValueError('The task changed while its decision was saved; prepare the current task again')
        payload = {'version': 1, 'identity': identity, 'task': task.strip(), 'source': source,
                   'decisionId': result['decisionId'], 'decisionJournalCommit': result['journalCommit'],
                   'decisionBindingSha256': result['taskBinding']['bindingSha256'],
                   'baseline': baseline, 'initial': before,
                   'current': before, 'receiptSha256': None, 'assessment': 'coordinator-initial',
                   'assessmentRationale': None}
        _write(path, session, payload)
        return {'status': 'prepared', 'decisionId': result['decisionId'], 'reused': result['reused'],
                'journalCommit': result['journalCommit'],
                'classification': 'coordinator-assessed', 'baselineKind': result['baselineKind']}


def require(repo, project, target, session, product, checkout, plan, *, receipt=None, sessions=None):
    standard.require_task_scope(repo, project, product, checkout, session)
    sessions = Path(sessions) if sessions is not None else Path.home() / '.codex' / 'sessions'
    path, _ = _where(repo, project, target, session, plan)
    identity = _identity(repo, project, target, session, product, checkout, plan)
    value = _valid(_read(path, session), identity)
    if receipt is not None and value['receiptSha256'] != receipt:
        raise ValueError('The W2 task is not bound to this exact proved receipt')
    if value['current'] != _observe(repo, project, session, sessions):
        operation = 'reassess-w2-fixture' if standard.applies_to(repo, checkout) else 'reassess-w2'
        request = [operation, product, str(checkout), plan,
                   '<coordinator explains why this is the same task and proof>']
        raise ValueError('The user task changed; the coordinator must reassess with AGPK '
                         + json.dumps(request, ensure_ascii=False)
                         + ' if the task is unchanged, or prepare a new task and plan')
    if history.snapshot(sessions, session, prefix_count=value['initial']['history']['userMessages']) != value['initial']['history']:
        raise ValueError('The original user history changed; prepare a new plan')
    return value


def _check_plan(repo, project, target, session, product, checkout, plan_id, receipt, value, *, confirmed, sessions=None):
    from dolt_project import ProjectStore
    from layout import project_path
    import product_bootstrap
    import product_controls
    import product_plan
    import assignment_source

    gate = product_bootstrap._gate_for(repo, project)
    checkout_obj = gate.Checkout(checkout)
    gate.require_binding(checkout_obj, repo, project, product)
    path = project_path(repo, project) / product_plan.DIRECTORY / (plan_id + '.json')
    reference = gate.plan_reference(repo, project, path, path.with_suffix('.receipt.json'))
    if reference['receiptSha256'] != receipt:
        raise ValueError('The exact W2 plan receipt changed')
    plan, proof = gate.selected_documents(repo, project, reference)
    if (plan['version'] != 2 or plan['product'] != product or value['decisionId'] not in plan['decisions']
            or proof['productCommit'] != value['baseline']):
        raise ValueError('The plan does not include this coordinator task decision and baseline')
    if confirmed:
        context_delivery.require_confirmed(target['id'], supervisor._session(session), value['baseline'],
                                           require_plan=True, expected_evidence=receipt)
    head = checkout_obj.head()
    if head != value['baseline']:
        parent, _ = gate.commit_parent_and_tree(checkout_obj, head)
        if parent != value['baseline']:
            raise ValueError('The product implementation does not descend from this W2 task baseline')
        gate.check_commit_plan(repo, project, checkout, head, reference, source_graph_plan=plan)
    store = ProjectStore(repo, project)
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        revision = gate.graph_cli.commit_sha(repo, 'HEAD')
        source = value['source']
        session_root = Path(sessions) if sessions is not None else Path.home() / '.codex' / 'sessions'
        binding = assignment_source.bind_task(session_root,
            thread=source['thread'], message=source['message'], quote=source['quote'], session=session,
            project=project, product=product, checkout=supervisor._path(checkout),
            task_id=plan_id, task_text=value['task'], product_commit=value['baseline'])
        if binding['bindingSha256'] != value['decisionBindingSha256']:
            raise ValueError('The task source and decision binding no longer match')
        if store.git('merge-base', '--is-ancestor', value['decisionJournalCommit'], revision, check=False).returncode:
            raise ValueError('The original task decision is absent from the current journal history')
        original_point = store.point_at(value['decisionJournalCommit'])
        current_point = store.point_at(revision)
        if not original_point or not current_point:
            raise ValueError('The saved task decision checkpoint is unavailable')
        _require_decision_versions(store.native.snapshot(original_point),
            store.native.snapshot(current_point), store.native.working_snapshot(), value)
        policy = gate.policy_at(repo, project, revision)
        gate.required_checks(policy, product)
        if policy[product].get('workflow', 1) != 2:
            raise ValueError('The task is no longer enrolled in Workflow 2')
        product_controls.require_plan(policy[product], plan)
        rows, edges = store.native.graph_snapshot()
        product_plan.check_scope(repo, project, store, plan, proof, rows, edges, value['baseline'],
                                 check_impact=head == value['baseline'])
    if checkout_obj.head() != head:
        raise ValueError('The product changed while checking the W2 task')
    return reference


def _decision_rows(snapshot, value):
    """Extract and validate exact coordinator decision and its original event."""
    identity, source = value['identity'], value['source']
    reference = ('codex:' + source['thread'] + ':' + source['message']
                 + '\nAGPK task binding: ' + value['decisionBindingSha256'])
    rows = [row for row in snapshot['decisions'] if row['id'] == value['decisionId']]
    events = [row for row in snapshot['decision_events'] if row['decisionId'] == value['decisionId']]
    if (len(rows) != 1 or len(events) != 1 or rows[0].get('goal') != identity['planId']
            or rows[0].get('scope') != identity['product'] or rows[0].get('text') != source['quote']
            or rows[0].get('status') != 'accepted' or rows[0].get('ref') != reference
            or events[0].get('statusFrom') != '' or events[0].get('statusTo') != 'accepted'
            or events[0].get('actor') != 'primary-model' or events[0].get('ref') != reference):
        raise ValueError('The task decision or its attributed event differs from the user source')
    return rows, events


def _require_decision_versions(original, saved, working, value):
    expected = _decision_rows(original, value)
    if _decision_rows(saved, value) != expected or _decision_rows(working, value) != expected:
        raise ValueError('The saved or working task decision and its events changed')


def begin_proof(repo, project, target, session, product, checkout, plan, *, delivery, sessions=None):
    """Revoke the old binding only for the latest session-local plan attempt."""
    if not isinstance(delivery, tuple) or len(delivery) != 3:
        raise ValueError('The exact start and plan attempt are required')
    token, revision, attempt = delivery
    path, lock = _where(repo, project, target, session, plan)
    with SaveLock(lock, report=False):
        value = require(repo, project, target, session, product, checkout, plan, sessions=sessions)
        with context_delivery.plan_guard(target['id'], supervisor._session(session), token, revision, attempt):
            value['receiptSha256'] = None
            _write(path, session, value)


def bind_receipt(repo, project, target, session, product, checkout, plan, receipt, *, delivery, sessions=None):
    if not isinstance(receipt, str) or not re.fullmatch(r'[a-f0-9]{64}', receipt):
        raise ValueError('An exact proved W2 receipt is required')
    if not isinstance(delivery, tuple) or len(delivery) != 3:
        raise ValueError('The exact start and plan attempt are required')
    token, revision, attempt = delivery
    path, lock = _where(repo, project, target, session, plan)
    with SaveLock(lock, report=False):
        value = require(repo, project, target, session, product, checkout, plan, sessions=sessions)
        if value['receiptSha256'] not in (None, receipt):
            raise ValueError('This W2 task already belongs to another receipt')
        _check_plan(repo, project, target, session, product, checkout, plan, receipt, value,
                    confirmed=False, sessions=sessions)
        require(repo, project, target, session, product, checkout, plan, sessions=sessions)
        with context_delivery.plan_guard(target['id'], supervisor._session(session), token, revision, attempt):
            value['receiptSha256'] = receipt
            _write(path, session, value)
        return value


def reassess(repo, project, target, session, product, checkout, plan, receipt, rationale, *, sessions=None):
    if not isinstance(rationale, str) or not 40 <= len(rationale.strip()) <= 2000:
        raise ValueError('The coordinator must describe why the current task and proof remain applicable')
    standard.require_task_scope(repo, project, product, checkout, session)
    sessions = Path(sessions) if sessions is not None else Path.home() / '.codex' / 'sessions'
    path, lock = _where(repo, project, target, session, plan)
    identity = _identity(repo, project, target, session, product, checkout, plan)
    with SaveLock(lock, report=False):
        value = _valid(_read(path, session), identity)
        if receipt is not None and value['receiptSha256'] != receipt:
            raise ValueError('Reassessment requires the exact prior W2 proof')
        receipt = value['receiptSha256']
        current = _observe(repo, project, session, sessions)
        if receipt is None:
            head = supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
            if head != value['baseline']:
                raise ValueError('The W2 product baseline changed; prepare a new task and plan')
            context_delivery.require_confirmed(target['id'], supervisor._session(session), head)
        else:
            # Delivery may not yet be confirmed. Reassessing cannot grant admission:
            # the ordinary complete-page confirmation is still required separately.
            _check_plan(repo, project, target, session, product, checkout, plan, receipt, value,
                        confirmed=False, sessions=sessions)
        if history.snapshot(sessions, session, prefix_count=value['initial']['history']['userMessages']) != value['initial']['history']:
            raise ValueError('The original user history changed; prepare a new plan')
        source = history.find_direct_quote(sessions, session, value['source']['quote'])
        if source != value['source']:
            raise ValueError('The original direct user instruction changed')
        # This is the coordinator's explicit assessment, never a user approval.
        value['current'] = current
        value['assessment'] = 'coordinator-same-task'
        value['assessmentRationale'] = rationale.strip()
        if _observe(repo, project, session, sessions) != current:
            raise ValueError('The task changed while reassessing; try again')
        _write(path, session, value)
        return {'status': 'reassessed', 'classification': 'coordinator-same-task', 'receiptSha256': receipt}

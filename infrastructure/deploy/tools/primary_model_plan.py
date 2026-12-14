"""Primary-model W4 provenance for a locally bound synthetic session.

A real direct user message is mechanically identified; the coordinator, not
this module, assesses its meaning and the current task. The existing owner Git
baseline remains an independent input. Local activation is explicit and this
implementation is not deployment-qualified.
"""
from hashlib import sha256
import json
import os
import tempfile
from pathlib import Path

import cycle_supervisor as supervisor
import experimental_chat_history as history
import experimental_split_plan as split
from layout import project_relative
from package_runtime import verify_projection
import product_architecture
import product_plan
from storage_io import atomic_write


def enabled(repo, project):
    path = Path(supervisor._path(repo)).parent / 'local/agpk-experiments/primary-w4.json'
    if not path.exists():
        return False
    if path.resolve() != path or path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError('The primary W4 configuration must be a direct protected file')
    value = json.loads(path.read_bytes())
    return (isinstance(value, dict) and type(value.get('version')) is int
            and value == {'version': 1, 'project': project, 'mode': 'verified-primary-w4'})


def workspace_enabled(repo, project, product):
    """Selecting a private W2 checkout uses the project's saved product policy."""
    if enabled(repo, project):
        return True
    from product_bootstrap import _gate_for
    gate = _gate_for(repo, project)
    revision = gate.graph_cli.commit_sha(repo, 'HEAD')
    policy = gate.policy_at(repo, project, revision)
    gate.required_checks(policy, product)
    return policy[product].get('workflow') == 2


def _task_path(repo):
    return Path(supervisor._path(repo)).parent / 'local/agpk-experiments/primary-w4-task.json'


def remember(repo, project, context, decision):
    if not enabled(repo, project):
        return
    path = _task_path(repo)
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The primary task record must be direct')
    value = {'version': 1, 'session': context['session'], 'product': context['product'],
             'checkout': supervisor._path(context['checkout']), 'planId': context['task_id'],
             'task': context['task_text'], 'quote': context['source']['quote'],
             'decisionId': decision['decisionId'], 'binding': decision['taskBinding']}
    atomic_write(path, json.dumps(value, ensure_ascii=False, sort_keys=True) + '\n')


def task(repo, project, session, product, checkout, plan_id):
    if not enabled(repo, project):
        raise ValueError('The primary W4 route is disabled')
    path = _task_path(repo)
    if path.resolve() != path or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('Record the task decision from the current user instruction before preparing the plan')
    value = json.loads(path.read_bytes())
    if (not isinstance(value, dict) or set(value) != {'version', 'session', 'product', 'checkout', 'planId',
            'task', 'quote', 'decisionId', 'binding'} or value['version'] != 1
            or value['session'] != session or value['product'] != product
            or value['checkout'] != supervisor._path(checkout) or value['planId'] != plan_id):
        raise ValueError('The primary task record belongs to a different session, product or plan')
    return value


def _normal(receipt):
    result = dict(receipt)
    inputs = dict(result['inputs'])
    evidence = dict(inputs.pop('experimentalSplit'))
    if evidence.pop('admission', None) is not False or evidence.pop('semanticAuthorization', None) != 'not-established':
        raise ValueError('Invalid primary task evidence')
    evidence['interpretation'] = 'coordinator-assessed'
    inputs['primaryModel'] = evidence
    result['inputs'] = inputs
    return result


def _split(receipt):
    result = dict(receipt)
    inputs = dict(result['inputs'])
    value = inputs.pop('primaryModel', None)
    if (not isinstance(value, dict) or set(value) != {'version', 'technicalCommit', 'authorityEvidence', 'task',
            'userHistory', 'promptGeneration', 'interpretation'} or value['version'] != 1
            or value['interpretation'] != 'coordinator-assessed'):
        raise ValueError('Invalid primary-model provenance in the W4 receipt')
    inputs['experimentalSplit'] = {**value, 'semanticAuthorization': 'not-established', 'admission': False}
    del inputs['experimentalSplit']['interpretation']
    result['inputs'] = inputs
    return result


def receipt_session_hash(receipt):
    _split(receipt)  # Validate the full provenance envelope before reading it.
    try:
        session = receipt['inputs']['primaryModel']['task']['binding']['consumer']['session']
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('The primary-model W4 session binding is incomplete') from error
    if not isinstance(session, str) or not session:
        raise ValueError('The primary-model W4 session binding is invalid')
    return supervisor._session(session)


def _trusted_route(repo, project, session):
    """Verify the ordinary primary route without enabling experimental edits."""
    repo = Path(supervisor._path(repo))
    path = repo.parent / 'intent.json'
    if (not enabled(repo, project) or path.resolve() != path or path.is_symlink()
            or not path.is_file() or path.stat().st_size > 65536):
        raise ValueError('This chat has no enabled primary W4 session route')
    intent = json.loads(path.read_bytes())
    if (not isinstance(intent, dict) or intent.get('session') != session or intent.get('project') != project
            or not isinstance(intent.get('source'), str)):
        raise ValueError('The primary W4 route belongs to another chat')
    source = Path(supervisor._path(intent['source']))
    if not enabled(source, project):
        raise ValueError('The primary W4 route is disabled at its source journal')
    import experimental_session_router
    route = experimental_session_router.resolve(source, project, session)
    if not route or route['journal'] != str(repo):
        raise ValueError('The primary journal is not bound to this trusted chat')
    return route


def require_workspace(repo, project, session, product, checkout):
    if not (Path(repo).parent / 'intent.json').is_file():
        raise ValueError('Run AGPK isolate on the enrolled checkout, then start and confirm context '
                         'using the returned session checkout before recording the task decision')
    route = _trusted_route(repo, project, session)
    if route['product'] != product or route['checkout'] != supervisor._path(checkout):
        raise ValueError('Use the product and checkout returned by isolate for this chat')


def _context(repo, project, receipt, session_hash):
    try:
        evidence = receipt['inputs']['primaryModel']
        consumer = evidence['task']['binding']['consumer']
        session = consumer['session']
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('The primary-model W4 session binding is incomplete') from error
    if not isinstance(session, str) or not isinstance(consumer, dict):
        raise ValueError('The primary-model W4 session binding is invalid')
    if supervisor._session(session) != session_hash:
        raise ValueError('This W4 plan belongs to another chat')
    try:
        product, checkout, plan_id = receipt['product'], consumer['checkout'], receipt['id']
    except (KeyError, TypeError) as error:
        raise ValueError('The primary-model W4 product binding is incomplete') from error
    item = task(repo, project, session, product, checkout, plan_id)
    route = _trusted_route(repo, project, session)
    if route['checkout'] != checkout or route['product'] != product:
        raise ValueError('The primary W4 plan belongs to another product copy')
    sessions = Path.home() / '.codex/sessions'
    source = history.find_direct_quote(sessions, session, item['quote'])
    return dict(session=session, product=product, checkout=checkout, plan_id=plan_id,
                sessions=sessions, source=source, task_id=plan_id, task_text=item['task'])


def prove(repo, project, session, product, checkout, plan_id, *, token, attempt, target):
    """Prepare a normal W4 receipt from this chat's recorded task, without new owner approval."""
    import context_delivery
    item = task(repo, project, session, product, checkout, plan_id)
    sessions = Path.home() / '.codex/sessions'
    source = history.find_direct_quote(sessions, session, item['quote'])
    context = dict(session=session, product=product, checkout=checkout, plan_id=plan_id, sessions=sessions,
                   source=source, task_id=plan_id, task_text=item['task'])
    prepared = split.prepare(repo, project, **context)
    from importlib import import_module
    import product_bootstrap
    import product_controls
    gate = product_bootstrap._gate_for(repo, project)
    plan_path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json')
    plan_doc = product_plan.read_plan(repo, project, plan_path)
    policy = gate.policy_at(repo, project, import_module('dependency-graph').commit_sha(repo, 'HEAD'))
    gate.required_checks(policy, product)
    product_controls.require_plan(policy.get(product), plan_doc)
    product_controls.require_start(repo, project, product, checkout, prepared[0]['productCommit'])
    proof = product_plan.prove_prepared(repo, project, prepared)
    split.check(repo, project, proof, **context)
    normal = _normal(proof)
    verify_projection(repo, project)
    path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.receipt.json')
    if path.parent.resolve() != path.parent or path.is_symlink():
        raise ValueError('The W4 receipt path must be direct')
    raw = (json.dumps(normal, sort_keys=True, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf8')
    revision = normal['productCommit']
    with context_delivery.plan_guard(target['id'], supervisor._session(session), token, revision, attempt):
        current = import_module('dependency-graph').commit_sha(repo, 'HEAD')
        if current != normal['journalCommit'] or gate.policy_at(repo, project, current) != policy:
            raise ValueError('The saved journal policy changed while proving the W4 plan')
        product_controls.require_start(repo, project, product, checkout, revision)
        import primary_w4_observation
        primary_w4_observation.attest(repo, project, normal, raw, item, source)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.primary-w4-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.is_symlink() or not path.is_file() or path.read_bytes() != raw:
                    raise ValueError('This W4 plan already has a different receipt')
        finally:
            temporary.unlink(missing_ok=True)
        digest = sha256(raw).hexdigest()
        with supervisor.database() as db:
            supervisor._record(db, target['id'], 'coordinator', 'plan', 'passed', revision, digest, None,
                               session_id=session)
    reference = gate.plan_reference(repo, project,
        Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json'), path)
    return {'status': 'proved', 'plan': reference, 'checks': normal['checks'],
            'primaryPlan': True, 'planId': plan_id}


def _rebind_path(repo):
    return Path(supervisor._path(repo)).parent / 'local/agpk-experiments/primary-w4-rebinding.json'


def _assessed(repo, project, receipt, context, digest, *, commit=None):
    """Accept only an exact prior coordinator reassessment of these proof bytes."""
    import primary_w4_package_replay as replay
    protected = replay.observed(repo, project, receipt, context, digest)
    if protected is not None:
        if protected['implementationCommit'] not in (None, commit):
            raise ValueError('The reassessed W4 task belongs to a different implementation')
        return protected
    path = _rebind_path(repo)
    original = receipt['inputs']['primaryModel']
    if not path.exists():
        return original
    if path.is_symlink() or path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('The primary W4 reassessment record is unavailable')
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or value.get('version') != 1:
        raise ValueError('The primary W4 reassessment record is invalid')
    if (value.get('session') != context['session'] or value.get('product') != context['product']
            or value.get('checkout') != context['checkout'] or value.get('planId') != context['plan_id']):
        return original  # A previous task cannot authorize or block this one.
    if (value.get('assessment') != 'coordinator-same-task' or value.get('formalProofRerun') is not False
            or (value.get('implementationCommit') is not None and value['implementationCommit'] != commit)):
        raise ValueError('The reassessed W4 task belongs to a different implementation')
    return value


def reassess(repo, project, session, product, checkout, plan_id):
    """The coordinator re-evaluates the current history and retains the exact prior proof."""
    from importlib import import_module
    import product_bootstrap
    import context_delivery
    import primary_w4_package_replay as replay
    task(repo, project, session, product, checkout, plan_id)
    path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.receipt.json')
    receipt = product_plan.read_receipt(repo, project, path)
    digest = sha256(path.read_bytes()).hexdigest()
    context = _context(repo, project, receipt, supervisor._session(session))
    previous = replay.observed(repo, project, receipt, context, digest)
    witness = None
    target = product_bootstrap._product(Path(repo), project, supervisor.protected_targets(), product,
                                       Path(supervisor._path(checkout)))
    baseline = receipt['productCommit']
    context_delivery.require_confirmed(target['id'], supervisor._session(session), baseline,
                                       require_plan=True, expected_evidence=digest)
    with supervisor.database() as db:
        event = db.execute("SELECT outcome,revision,evidence FROM events WHERE target=? AND actor='coordinator' "
                           "AND step='plan' AND session=? ORDER BY seq DESC LIMIT 1",
                           (target['id'], supervisor._session(session))).fetchone()
    if not event or tuple(event) != ('passed', baseline, digest):
        raise ValueError('This chat has no matching verified W4 plan to reassess')
    original = receipt['inputs']['primaryModel']['userHistory']
    if history.snapshot(context['sessions'], session, prefix_count=original['userMessages']) != original:
        raise ValueError('The original user history changed')
    generation = history.prompt_generation(repo, project, session)
    user_history = history.snapshot(context['sessions'], session)
    internal = _split(receipt)
    context['_allow_dirty'] = True
    head = supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    plan = product_plan.read_plan(repo, project, Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json'))
    if head == baseline:
        prepared = split.prepare(repo, project, **context)
        if split._stable_proof_inputs(internal) != split._stable_proof_inputs(prepared[0]):
            witness = replay.rerun(repo, project, plan, receipt, internal, prepared, context, digest, previous)
        product_architecture.validate_receipt(*prepared[2], receipt.get('architecture'))
        product_plan.verify_test_proofs(plan['tests'], plan['architecture']['topology'], prepared[2][0], receipt)
    else:
        gate = product_bootstrap._gate_for(repo, project)
        product_checkout = gate.Checkout(checkout)
        reference = gate.plan_reference(repo, project, Path(repo) / project_relative(project) /
                                        product_plan.DIRECTORY / (plan_id + '.json'), path)
        gate.check_commit_plan(repo, project, checkout, head, reference, source_graph_plan=plan)
        parent, _ = gate.commit_parent_and_tree(product_checkout, head)
        if parent != baseline:
            raise ValueError('The sealed implementation does not descend from this plan baseline')
        revision = import_module('dependency-graph').commit_sha(repo, 'HEAD')
        replay.require_sealed_witness(repo, project, receipt, previous or {})
        if previous is not None:
            witness = previous['packageReplay']
            replay.verify_sealed(repo, project, plan, receipt, context, revision, digest, head, witness)
        verify_saved(repo, project, revision, plan, receipt, session_hash=supervisor._session(session))
    if (history.prompt_generation(repo, project, session) != generation
            or history.snapshot(context['sessions'], session) != user_history
            or supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip() != head):
        raise ValueError('The user history or product changed during reassessment')
    value = {'version': 1, 'session': session, 'product': product, 'checkout': supervisor._path(checkout),
             'planId': plan_id, 'receiptSha256': digest, 'userHistory': user_history,
             'promptGeneration': generation, 'assessment': 'coordinator-same-task',
             'formalProofRerun': False, 'implementationCommit': None if head == baseline else head}
    if witness is not None:
        value.update(version=2, formalProofRerun=True, packageReplay=witness)
        replay.publish(repo, project, receipt, context, value, previous)
        return value
    destination = _rebind_path(repo)
    if destination.resolve() != destination or destination.is_symlink():
        raise ValueError('The reassessment record must be direct')
    atomic_write(destination, json.dumps(value, ensure_ascii=False, sort_keys=True) + '\n')
    return value


def check_scope(repo, project, plan, receipt, product_commit, *, session_hash):
    """Validate the primary provenance for this chat and exact product baseline."""
    context = _context(repo, project, receipt, session_hash)
    if receipt['productCommit'] != product_commit:
        raise ValueError('The plan baseline changed')
    internal = _split(receipt)
    context['_allow_dirty'] = True
    prepared = split.prepare(repo, project, **context)
    expected = {key: value for key, value in internal.items() if key not in {'checks', 'architecture', 'testProofs'}}
    if prepared[0] != expected:
        import primary_w4_package_replay as replay
        proof_path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan['id'] + '.receipt.json')
        digest = sha256(proof_path.read_bytes()).hexdigest()
        assessed = _assessed(repo, project, receipt, context, digest)
        if (assessed is receipt['inputs']['primaryModel'] or assessed.get('receiptSha256') != digest
                or history.prompt_generation(repo, project, context['session']) != assessed['promptGeneration']
                or history.snapshot(context['sessions'], context['session']) != assessed['userHistory']):
            raise ValueError('The user history or primary W4 inputs changed; reassess or prepare a new plan')
        if assessed.get('version') == 2:
            if (prepared[3]['sha256'] != receipt['architecture']['leanExecutableSha256']
                    or replay.basis(repo, project, plan, receipt, internal, prepared[0], context, digest) != assessed['packageReplay']):
                raise ValueError('The current W4 inputs differ from their protected package replay')
        elif split._stable_proof_inputs(internal) != split._stable_proof_inputs(prepared[0]):
            raise ValueError('The W4 verifier inputs changed; reassess or prepare a new plan')
    product_architecture.validate_receipt(*prepared[2], receipt.get('architecture'))
    product_plan.verify_test_proofs(plan['tests'], plan['architecture']['topology'], prepared[2][0], receipt)
    checks = receipt.get('checks')
    if (not isinstance(checks, list) or len(checks) != len(plan['models'])
            or any(row.get('candidate', {}).get('status') != 'covers'
                   or row.get('negative', {}).get('status') != 'weaker' for row in checks)):
        raise ValueError('The W4 proof is incomplete')
    return prepared[1]


def verify_saved(repo, project, revision, plan, receipt, *, session_hash):
    # Historical verification may outlive the session workspace. This path
    # never authorizes an edit; live admission still requires _context above.
    if receipt_session_hash(receipt) != session_hash:
        raise ValueError('This historical W4 plan belongs to another chat')
    try:
        context = _context(repo, project, receipt, session_hash)
    except (ValueError, OSError):
        from importlib import import_module
        import primary_w4_observation
        cli = import_module('dependency-graph')
        name = project_relative(project) + '/' + product_plan.DIRECTORY + '/' + receipt['id'] + '.receipt.json'
        raw = cli.blob(repo, revision, name)
        if json.loads(raw) != receipt:
            raise ValueError('The saved W4 receipt bytes changed')
        observed = primary_w4_observation.verify(project, receipt, raw)
        if observed['status'] != 'verified-host-observation':
            raise ValueError('The historical source observation or its host anchor is unavailable')
        return split.verify_saved_for_gate(repo, project, revision, plan, _split(receipt),
            sessions=None, source=observed['source'], task_id=receipt['id'], task_text=observed['task'],
            host_observation=observed)
    return split.verify_saved_for_gate(repo, project, revision, plan, _split(receipt),
        sessions=context['sessions'], source=context['source'], task_id=context['task_id'], task_text=context['task_text'])


def check_historical(repo, project, store, plan, receipt, product_commit, *, session_hash):
    """Recheck exact saved provenance and return the pinned solver inputs."""
    from importlib import import_module
    from package_runtime import snapshot_members
    import product_identity
    if product_commit != receipt['productCommit']:
        raise ValueError('The product baseline changed')
    context = _context(repo, project, receipt, session_hash)
    head = supervisor._git(context['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
    proof_path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (plan['id'] + '.receipt.json')
    digest = sha256(proof_path.read_bytes()).hexdigest()
    assessed = _assessed(repo, project, receipt, context, digest, commit=head)
    if (assessed is not receipt['inputs']['primaryModel'] and assessed.get('receiptSha256') != digest):
        raise ValueError('The reassessed W4 receipt changed')
    if (history.prompt_generation(repo, project, context['session']) != assessed['promptGeneration']
            or history.snapshot(context['sessions'], context['session']) != assessed['userHistory']):
        raise ValueError('The user history changed; reassess the same task before continuing')
    cli = import_module('dependency-graph')
    revision = cli.commit_sha(repo, 'HEAD')
    import primary_w4_package_replay as replay
    replay.require_sealed_witness(repo, project, receipt, assessed)
    if assessed.get('version') == 2:
        replay.verify_sealed(repo, project, plan, receipt, context, revision, digest, head, assessed['packageReplay'])
    verify_saved(repo, project, revision, plan, receipt, session_hash=session_hash)
    pointer = cli.git_pin(repo, project, receipt['journalCommit'])
    _, repository = product_plan._scope(plan, *store.native.graph_snapshot(pointer))
    with snapshot_members(repo, receipt['journalCommit'], project) as saved:
        _, source, _ = product_plan._file_inputs(repo, project, plan, receipt['journalCommit'], saved,
             minimum_architecture_version=2, pin_requirements=True, local_product=product_identity.is_local(repository),
             historical_verifiers=True)
    return source

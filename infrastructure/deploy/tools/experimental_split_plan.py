"""Disconnected split-provenance W4 experiment. Never grants product admission.

The caller must supply the actual hook session, source history and task. A verified
quote is not proof of applicability, current intent or a trusted session lineage.
Production plan and saved-product gates reject these receipts explicitly.
"""
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path

import assignment_source
import cycle_supervisor as supervisor
import dependency_graph as graph
from dolt_project import ProjectStore
import experimental_authority_collector as collector
import experimental_chat_history as history
from layout import project_relative
import owner_baseline_preserve
from package_runtime import snapshot_members
import product_architecture
import product_identity
import product_plan
from product_authority import REQUIREMENTS, configured
from save_lock import SaveLock


def _decision(plan, saved, working, *, sessions, source, session, project, product, checkout, base, task_id, task_text):
    if task_id != plan['id'] or not isinstance(source, dict):
        raise ValueError('The experimental decision must bind this exact plan task')
    binding = assignment_source.bind_task(sessions, thread=source['thread'], message=source['message'],
        quote=source['quote'], session=session, project=project, product=product, checkout=str(checkout),
        task_id=task_id, task_text=task_text, product_commit=base)
    marker = 'codex:' + source['thread'] + ':' + source['message'] + '\nAGPK task binding: ' + binding['bindingSha256']
    matches = [row for row in saved['decisions'] if row['id'] in plan['decisions'] and row.get('ref') == marker]
    if (len(matches) != 1 or matches[0]['scope'] != product or matches[0]['goal'] != task_id
            or matches[0]['text'] != source['quote'] or matches[0]['status'] != 'accepted'):
        raise ValueError('The plan lacks the exact saved task-bound owner quotation')
    events = [row for row in saved['decision_events'] if row['decisionId'] == matches[0]['id']]
    if len(events) != 1 or events[0]['actor'] != 'primary-model' or events[0]['ref'] != marker:
        raise ValueError('The task decision history is not bound to the primary model')
    product_plan._decision_inputs(plan, saved, working)
    return {'binding': binding, 'decisionId': matches[0]['id']}


def prepare(repo, project, *, session, product, checkout, plan_id, sessions, source, task_id, task_text, _allow_dirty=False):
    """Freeze both independently sourced snapshots; caller owns no save lock."""
    repo, checkout = Path(supervisor._path(repo)), Path(supervisor._path(checkout))
    store = ProjectStore(repo, project)
    cli = import_module('dependency-graph')
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        if not isinstance(source, dict) or source.get('thread') != session:
            raise ValueError('The source must belong to the trusted current Codex session')
        generation = history.prompt_generation(repo, project, session)
        user_history = history.snapshot(sessions, session)
        evidence = collector.collect(repo, project, session=session, product=product, checkout=checkout,
            plan_id=plan_id, sessions=sessions, source=source,
            decision={'origin': 'owner', 'text': source['quote']}, under_save_lock=True, allow_dirty=_allow_dirty)
        if configured(repo, project).get('mode') == 'signed':
            raise ValueError('Signed authority is not part of this experiment')
        revision = cli.commit_sha(repo, 'HEAD')
        pointer = cli.git_pin(repo, project, revision)
        plan_path = repo / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json')
        raw, _ = product_plan._document(repo, project, plan_path, '.json')
        plan = product_plan.read_plan(repo, project, plan_path)
        if plan['version'] != 4 or plan['product'] != product:
            raise ValueError('This experiment requires the exact Workflow 4 product plan')
        from product_baselines import AREA
        from workspace_layout import git
        if git(repo,'ls-tree',revision,'--',project_relative(project)+'/'+AREA+product+'.json'):
            raise ValueError('Use the signed product baseline through workspace preflight')
        base = evidence['binding']['consumer']['productCommit']
        scope, repository = product_plan._scope(plan, *store.native.graph_snapshot(pointer))
        if product_plan._scope(plan, *store.native.graph_snapshot()) != (scope, repository):
            raise ValueError('The relevant graph changed after the saved snapshot')
        with snapshot_members(repo, revision, project) as saved:
            hashes, prepared, architecture = product_plan._file_inputs(repo, project, plan, revision, saved,
                minimum_architecture_version=2, pin_requirements=True,
                local_product=product_identity.is_local(repository))
            # Every technical input, including candidates, proofs and the plan itself,
            # is actually saved at this Git revision and unchanged in the index.
            names = {name for name in hashes if '#' not in name}
            names.add(plan_path.relative_to(repo).as_posix())
            for name in sorted(names):
                expected = sha256(raw).hexdigest() if name == plan_path.relative_to(repo).as_posix() else hashes[name]
                committed = cli.snapshot_input(repo, revision, name, saved)
                indexed = collector._index_blob(repo, name, package=saved(name, cli.MAX_FILE))
                path = repo / name
                if (sha256(committed).hexdigest() != expected or indexed != committed
                        or not path.is_file() or path.is_symlink() or path.read_bytes() != committed):
                    raise ValueError(f'The technical snapshot is not saved and unchanged: {name}')
        product_plan._verify_pinned_inputs(repo, project, revision, revision, plan, hashes,
                                          current=revision, primary=True)
        saved_decisions = store.native.snapshot(pointer)
        working_decisions = store.native.working_snapshot()
        task = _decision(plan, saved_decisions, working_decisions, sessions=sessions, source=source,
                         session=session, project=project, product=product, checkout=checkout,
                         base=base, task_id=task_id, task_text=task_text)
        decisions = product_plan._decision_inputs(plan, saved_decisions, working_decisions)
        split = {'version': 1, 'technicalCommit': revision, 'authorityEvidence': evidence, 'task': task,
                 'userHistory': user_history, 'promptGeneration': generation,
                 'semanticAuthorization': 'not-established', 'admission': False}
        receipt = {'version': 1, 'id': plan_id, 'product': product, 'productCommit': base,
                   'journalCommit': revision, 'doltRevision': pointer, 'planSha256': graph.digest(raw),
                   'impactSha256': scope, 'inputs': {'files': hashes, 'decisions': decisions,
                                                    'experimentalSplit': split}}
        binding = product_architecture.load_binding(store.local, architecture[0]['lean']['version'])
        if history.prompt_generation(repo, project, session) != generation or history.snapshot(sessions, session) != user_history:
            raise ValueError('The user history changed while preparing the plan')
        return receipt, prepared, architecture, binding, plan.get('tests', [])


def check(repo, project, receipt, **context):
    """Recollect all live inputs under lock and compare before/after proof execution."""
    prepared = prepare(repo, project, **context)
    expected = {key: value for key, value in receipt.items() if key not in {'checks', 'architecture', 'testProofs'}}
    if prepared[0] != expected:
        raise ValueError('The split owner or technical plan inputs changed')
    product_architecture.validate_receipt(*prepared[2], receipt.get('architecture'))
    plan_path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (context['plan_id'] + '.json')
    plan = product_plan.read_plan(repo, project, plan_path)
    product_plan.verify_test_proofs(plan['tests'], plan['architecture']['topology'], prepared[2][0], receipt)
    if product_plan._prove(repo, prepared[1]) != receipt.get('checks'):
        raise ValueError('The split plan proof no longer replays')
    if prepare(repo, project, **context)[0] != expected:
        raise ValueError('The split plan inputs changed during proof replay')
    return {'status': 'integrity-checked', 'admission': False}


def _stable_proof_inputs(receipt):
    """Proof inputs may survive a later journal commit and a new user turn."""
    result = {key: value for key, value in receipt.items()
              if key not in {'checks', 'architecture', 'testProofs', 'journalCommit', 'doltRevision'}}
    inputs = dict(result['inputs'])
    inputs['experimentalSplit'] = {key: value for key, value in inputs['experimentalSplit'].items()
                                   if key not in {'technicalCommit', 'userHistory', 'promptGeneration'}}
    result['inputs'] = inputs
    return result


def rebind_same_task(repo, project, receipt, *, coordinator_assessment, **context):
    """Reassess a prior passed proof without running Lean/Z3; still never admits edits.

    The trusted coordinator must actually assess the full history and choose same-task.
    This function mechanically checks the inputs; it cannot verify that assessment.
    """
    if coordinator_assessment != 'same-task':
        raise ValueError('A changed or uncertain task requires a new plan')
    plan_path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (context['plan_id'] + '.experimental-receipt.json')
    raw, _ = product_plan._document(repo, project, plan_path, '.experimental-receipt.json')
    if graph.parse(raw) != receipt:
        raise ValueError('The previously proved receipt changed')
    digest = graph.digest(raw)
    target = supervisor._target(repo, project, context['product'], context['checkout'])
    with supervisor.database() as db:
        event = db.execute("SELECT outcome, revision, evidence FROM events WHERE target=? AND actor='experimental-primary-model' "
                           "AND step='plan' AND session=? ORDER BY seq DESC LIMIT 1",
                           (target, supervisor._session(context['session']))).fetchone()
    if (not event or event['outcome'] != 'passed' or event['revision'] != receipt['productCommit']
            or event['evidence'] != digest):
        raise ValueError('A prior passed plan receipt from this session is required')
    old = receipt['inputs']['experimentalSplit']['userHistory']
    if history.snapshot(context['sessions'], context['session'], prefix_count=old['userMessages']) != old:
        raise ValueError('The previously assessed user history changed')
    prepared = prepare(repo, project, **context)
    if _stable_proof_inputs(receipt) != _stable_proof_inputs(prepared[0]):
        raise ValueError('The task or its proof inputs changed; prepare a new plan')
    product_architecture.validate_receipt(*prepared[2], receipt.get('architecture'))
    plan = product_plan.read_plan(repo, project, Path(repo) / project_relative(project) /
                                  product_plan.DIRECTORY / (context['plan_id'] + '.json'))
    product_plan.verify_test_proofs(plan['tests'], plan['architecture']['topology'], prepared[2][0], receipt)
    checks = receipt.get('checks')
    if (not isinstance(checks, list) or len(checks) != len(plan['models'])
            or any(item.get('candidate', {}).get('status') != 'covers'
                   or item.get('negative', {}).get('status') != 'weaker' for item in checks)):
        raise ValueError('The saved proof result is incomplete')
    current = prepared[0]['inputs']['experimentalSplit']
    if (history.prompt_generation(repo, project, context['session']) != current['promptGeneration']
            or history.snapshot(context['sessions'], context['session']) != current['userHistory']):
        raise ValueError('The user history changed during reassessment')
    return {'version': 1, 'previousReceiptSha256': digest, 'userHistory': current['userHistory'],
            'promptGeneration': current['promptGeneration'], 'assessment': 'coordinator-same-task',
            'formalProofRerun': False, 'admission': False}


def check_rebinding(repo, project, receipt, binding, **context):
    if rebind_same_task(repo, project, receipt, coordinator_assessment='same-task', **context) != binding:
        raise ValueError('The reassessed task or user history changed again')
    return {'status': 'integrity-checked', 'admission': False}


def _attested_decision(plan, saved, task, *, source, project, product, checkout, base, task_id, task_text, session):
    """Recheck saved rows against a separately authenticated host observation."""
    binding = task.get('binding') if isinstance(task, dict) else None
    if not isinstance(binding, dict) or set(binding) != {'version', 'source', 'consumer', 'bindingSha256'}:
        raise ValueError('The observed task binding is invalid')
    consumer = binding['consumer']
    expected_task = sha256(json.dumps({'id': task_id, 'text': task_text}, ensure_ascii=False,
                                      sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest()
    if (binding['version'] != 1 or not isinstance(consumer, dict) or consumer != {
            'session': session, 'project': project, 'product': product, 'checkout': checkout,
            'taskSha256': expected_task, 'productCommit': base}
            or binding['source'].get('thread') != source['thread']
            or binding['source'].get('message') != source['message']
            or binding['source'].get('quoteSha256') != sha256(source['quote'].encode('utf8')).hexdigest()):
        raise ValueError('The observed task is not bound to these saved inputs')
    unsigned = {key: value for key, value in binding.items() if key != 'bindingSha256'}
    if sha256(json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest() != binding['bindingSha256']:
        raise ValueError('The observed task binding digest changed')
    marker = 'codex:' + source['thread'] + ':' + source['message'] + '\nAGPK task binding: ' + binding['bindingSha256']
    matches = [row for row in saved['decisions'] if row['id'] in plan['decisions'] and row.get('ref') == marker]
    if (len(matches) != 1 or matches[0]['scope'] != product or matches[0]['goal'] != task_id
            or matches[0]['text'] != source['quote'] or matches[0]['status'] != 'accepted'):
        raise ValueError('The saved task decision differs from the host observation')
    events = [row for row in saved['decision_events'] if row['decisionId'] == matches[0]['id']]
    if len(events) != 1 or events[0]['actor'] != 'primary-model' or events[0]['ref'] != marker:
        raise ValueError('The saved task decision event differs from the host observation')
    product_plan._decision_inputs(plan, saved, saved)
    return {'binding': binding, 'decisionId': matches[0]['id']}


def verify_saved_for_gate(repo, project, registration, plan, receipt, *, sessions, source, task_id, task_text, host_observation=None):
    """Experimental historical replay only: it must never be installed as product-gate admission."""
    cli = import_module('dependency-graph')
    repo = Path(repo).resolve()
    split = receipt['inputs'].get('experimentalSplit')
    if (not isinstance(split, dict) or set(split) != {'version', 'technicalCommit', 'authorityEvidence', 'task',
                                                       'userHistory', 'promptGeneration', 'semanticAuthorization', 'admission'}
            or split['version'] != 1 or split['admission'] is not False
            or split['semanticAuthorization'] != 'not-established'):
        raise ValueError('Invalid experimental split receipt')
    technical = split['technicalCommit']
    if technical != receipt['journalCommit'] or cli.git(
            repo, 'merge-base', '--is-ancestor', technical, registration, check=False).returncode:
        raise ValueError('Technical snapshot is outside the saved product history')
    evidence = split['authorityEvidence']
    if (not isinstance(evidence, dict)
            or set(evidence) != {'version', 'binding', 'supportingBindings', 'ownerBaseline',
                                 'technicalInputs', 'decision', 'evidenceSha256'} or evidence['version'] != 1):
        raise ValueError('Invalid authority evidence')
    raw = json.dumps({k: v for k, v in evidence.items() if k != 'evidenceSha256'}, sort_keys=True,
                     ensure_ascii=False, separators=(',', ':')).encode('utf8')
    if sha256(raw).hexdigest() != evidence['evidenceSha256']:
        raise ValueError('Authority evidence changed')
    owner = evidence['ownerBaseline']['commit']
    owner_config = configured(repo, project)
    if (owner_config.get('mode') == 'signed'
            or owner_config.get('commit') != owner and not (host_observation and owner_config.get('commit') is None)
            or cli.git(repo, 'merge-base', '--is-ancestor', owner, technical, check=False).returncode):
        raise ValueError('The original owner baseline is not configured in this history')
    consumer = evidence['binding']['consumer']
    if source['thread'] != consumer['session']:
        raise ValueError('The task source is not the consumer session')
    user_history = split['userHistory']
    if host_observation:
        if (host_observation.get('status') != 'verified-host-observation'
                or host_observation.get('session') != consumer['session']
                or host_observation.get('source') != source or host_observation.get('task') != task_text):
            raise ValueError('The host observation does not match this historical task')
        binding = evidence['binding']
        unsigned = {key: value for key, value in binding.items() if key != 'bindingSha256'}
        if (sha256(json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest() != binding.get('bindingSha256')
                or binding['source']['thread'] != source['thread'] or binding['source']['message'] != source['message']
                or binding['source']['quoteSha256'] != sha256(source['quote'].encode('utf8')).hexdigest()
                or binding['consumer'] != {'session': consumer['session'], 'project': project,
                    'product': receipt['product'], 'checkout': consumer['checkout'],
                    'planSha256': receipt['planSha256'], 'productCommit': receipt['productCommit']}):
            raise ValueError('The host-observed plan binding changed')
    else:
        if history.snapshot(sessions, consumer['session'], prefix_count=user_history['userMessages']) != user_history:
            raise ValueError('The historical user-message sequence changed')
        assignment_source.verify(evidence['binding'], sessions, thread=source['thread'], message=source['message'],
            quote=source['quote'], session=consumer['session'], project=project, product=receipt['product'],
            checkout=consumer['checkout'], plan_sha256=receipt['planSha256'], product_commit=receipt['productCommit'])
    if evidence['supportingBindings']:
        raise ValueError('This experiment accepts exactly one task source')
    if evidence['decision'] != {'origin': 'owner', 'textSha256': sha256(source['quote'].encode('utf8')).hexdigest(),
                                'status': 'accepted', 'classification': 'coordinator-interpretation'}:
        raise ValueError('The source quotation attribution changed')
    prefix = project_relative(project) + '/'
    requirements = product_plan.tools()[1]
    manifest = prefix + REQUIREMENTS
    with snapshot_members(repo, owner, project) as baseline:
        old_manifest = cli.snapshot_input(repo, owner, manifest, baseline)
        old = requirements.load_entries(repo, project, old_manifest)
        names = {name for entry in old.values() for name in [entry['document'], *entry['sources']]}
        old_files = {name: cli.snapshot_input(repo, owner, name, baseline) for name in names}
    for revision in (technical, registration):
        with snapshot_members(repo, revision, project) as saved:
            plan_name = prefix + product_plan.DIRECTORY + '/' + plan['id'] + '.json'
            plan_raw = cli.snapshot_input(repo, revision, plan_name, saved)
            if graph.digest(plan_raw) != receipt['planSha256'] or graph.parse(plan_raw) != plan:
                raise ValueError('The exact saved plan changed')
            for name, expected_hash in evidence['technicalInputs'].items():
                if (not name.startswith(prefix + 'knowledge/')
                        or graph.digest(cli.snapshot_input(repo, revision, name, saved)) != expected_hash):
                    raise ValueError('A saved technical input changed')
            new_manifest = cli.snapshot_input(repo, revision, manifest, saved)
            entries = requirements.load_entries(repo, project, new_manifest)
            paths = {name for entry in entries.values() for name in [entry['document'], *entry['sources']]}
            view = {'manifest': new_manifest,
                    'files': {name: cli.snapshot_input(repo, revision, name, saved) for name in paths}}
            preservation = owner_baseline_preserve.verify(repo, project, old_manifest, old_files,
                                                          {key: view for key in ('commit', 'index', 'working')})
            expected = evidence['ownerBaseline']['preservation']
            for key in ('ownerBaselineSha256', 'ownerEntries', 'ownerFiles'):
                if preservation[key] != expected[key]:
                    raise ValueError('The owner baseline differs from the plan evidence')
            if revision == technical and preservation['newInputsSha256ByView']['commit'] != expected['newInputsSha256ByView']['commit']:
                raise ValueError('The saved technical requirement inputs differ')
    store = ProjectStore(repo, project)
    saved = store.native.snapshot(cli.git_pin(repo, project, registration))
    if host_observation:
        task = _attested_decision(plan, saved, split['task'], source=source, session=consumer['session'],
             project=project, product=receipt['product'], checkout=consumer['checkout'],
             base=receipt['productCommit'], task_id=task_id, task_text=task_text)
    else:
        task = _decision(plan, saved, saved, sessions=sessions, source=source, session=consumer['session'],
                         project=project, product=receipt['product'], checkout=consumer['checkout'],
                         base=receipt['productCommit'], task_id=task_id, task_text=task_text)
    if task != split['task'] or product_plan._decision_inputs(plan, saved, saved) != receipt['inputs']['decisions']:
        raise ValueError('The saved task decision changed')
    plain = {**receipt, 'inputs': {k: v for k, v in receipt['inputs'].items() if k != 'experimentalSplit'}}
    product_plan.verify_saved_inputs(repo, project, registration, plain)
    # This local copy means technical snapshot, not owner approval. No receipt is rewritten.
    with_technical_pin = {**plain, 'inputs': {**plain['inputs'], 'requirementsCommit': technical}}
    product_plan.verify_saved_architecture(repo, project, registration, plan, with_technical_pin)
    return {'status': 'integrity-checked', 'admission': False}

"""Read product context or register a versioned product change in the active project."""
import argparse
from contextlib import nullcontext
from functools import partial
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys

import cycle_supervisor as supervisor
import dependency_graph as graph
from dolt_project import ProjectStore
import product_development as development
import product_controls
import product_identity
from save_lock import SaveLock
from storage_io import atomic_write


graph_cli = import_module('dependency-graph')
REPO = graph_cli.REPO


def checkout_info(path, product, commit=None, *, journal=None):
    root = path.resolve()
    git = partial(graph_cli.git, root)
    top = Path(git('rev-parse', '--show-toplevel').stdout.decode('utf-8').strip()).resolve()
    repository = product['payload']['repository']
    if root != top:
        raise ValueError('The product checkout root or origin differs from the selected graph product')
    if product_identity.is_local(repository):
        product_identity.verify_local_origin(repository, journal or REPO, root, git)
    else:
        origin = git('remote', 'get-url', 'origin').stdout.decode('utf-8').strip()
        identity = development.repository_identity
        if identity(origin) != identity(repository):
            raise ValueError('The product checkout root or origin differs from the selected graph product')
    head = graph_cli.commit_sha(root, 'HEAD')
    if commit is not None and graph_cli.commit_sha(root, commit) != commit:
        raise ValueError('The development record must pin the exact product commit')
    return {'commit': head, 'dirty': bool(git('status', '--porcelain').stdout)}


def context(args):
    # Starting a product must not hold the journal lock while scanning optional
    # discovery inputs belonging to other concurrent sessions.
    command = [sys.executable, str(REPO / 'infrastructure/admin/tools/context.py'), 'pack', '--mandatory-only']
    if args.goal:
        command += ['--goal', args.goal]
    if args.max_chars is not None:
        command += ['--max-chars', str(args.max_chars)]
    command += ['--', args.question]
    run = subprocess.run(command, cwd=REPO, capture_output=True, timeout=120,
                         env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if not run.stdout:
        raise ValueError('Project context failed to produce a packet')
    return graph.parse(run.stdout), run.returncode


def validate_plan(repo, pid, store, checkout, record, rows, edges, *, replay=False):
    development.check_policy_for_record(repo, pid, record, replay=replay)
    if record['version'] == 1:
        return
    import product_plan

    plan_path, receipt_path = development.plan_files(repo, pid, record)
    plan = product_plan.read_plan(repo, pid, plan_path)
    receipt = product_plan.read_receipt(repo, pid, receipt_path)
    commit = record['commit']
    parents = graph_cli.git(checkout, 'rev-list', '--parents', '-n', '1', commit).stdout.decode('ascii').split()
    if parents != [commit, receipt['productCommit']]:
        raise ValueError('The implementation commit must have the single Git parent checked by the plan')
    if not replay:
        gate = import_module('product-gate')
        if record['version'] >= 3:
            gate.check_commit_plan(repo, pid, checkout, commit, record['plan'], source_graph_plan=plan)
        else:
            gate.check_commit_plan(repo, pid, checkout, commit, record['plan'])
    prepared = product_plan.prepare_replay(repo, pid, store, plan, receipt, rows, edges, parents[1], record=record,
                                           check_impact=not replay)
    return prepared, receipt['checks']


def approve_plan(repo, pid, store, args):
    import product_plan

    plan_path = Path(os.path.abspath(args.plan))
    plan = product_plan.read_plan(repo, pid, plan_path)
    checkout = args.product_checkout.resolve()
    gate = import_module('product-gate')
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        nodes = graph.validate(rows, edges)
        product = nodes[development.product_id(nodes, plan['product'])]
        base = checkout_info(checkout, product, journal=repo)
        policy = gate.policy_at(repo, pid, graph_cli.commit_sha(repo, 'HEAD'))
        product_controls.require_plan(policy.get(plan['product']), plan)
        gate.require_binding(gate.Checkout(checkout), repo, pid, plan['product'])
        product_controls.require_start(repo, pid, plan['product'], checkout, base['commit'])
        if base['dirty']:
            raise ValueError('The product checkout must be clean for pre-implementation verification')
        try:
            inputs = product_plan.prepare_verification(repo, pid, store, plan, rows, edges, base['commit'])
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            supervisor.record(repo, pid, plan['product'], checkout, 'plan', 'failed', revision=base['commit'])
            raise
    supervisor.record(repo, pid, plan['product'], checkout, 'plan', 'running', revision=base['commit'])
    try:
        receipt = product_plan.prove_prepared(repo, pid, inputs)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        supervisor.record(repo, pid, plan['product'], checkout, 'plan', 'failed', revision=base['commit'])
        raise
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        nodes = graph.validate(rows, edges)
        product = nodes[development.product_id(nodes, plan['product'])]
        policy = gate.policy_at(repo, pid, graph_cli.commit_sha(repo, 'HEAD'))
        product_controls.require_plan(policy.get(plan['product']), plan)
        gate.require_binding(gate.Checkout(checkout), repo, pid, plan['product'])
        product_controls.require_start(repo, pid, plan['product'], checkout, base['commit'])
        if base != checkout_info(checkout, product, journal=repo):
            raise ValueError('The product changed during pre-implementation verification')
        try:
            if product_plan.read_plan(repo, pid, plan_path) != plan:
                raise ValueError('The plan changed while waiting for proofs; retry the updated plan')
            product_plan.check_scope(repo, pid, store, plan, receipt, rows, edges, base['commit'])
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            supervisor.record(repo, pid, plan['product'], checkout, 'plan', 'failed', revision=base['commit'])
            raise
        attempt = os.environ.get('AGPK_PLAN_ATTEMPT')
        guard = nullcontext()
        if attempt:
            import context_delivery
            target = supervisor._target(repo, pid, plan['product'], checkout)
            session = supervisor._session(os.environ.get('AGPK_CHAT_ID'))
            guard = context_delivery.plan_guard(target, session, os.environ.get('AGPK_DELIVERY_TOKEN'),
                                                base['commit'], attempt)
        with guard:
            receipt_path = plan_path.with_suffix('.receipt.json')
            receipt_text = graph.compact(receipt) + '\n'
            if receipt_path.is_symlink():
                raise ValueError('The formal receipt must be a regular journal file')
            if receipt_path.exists():
                if receipt_path.read_bytes() != receipt_text.encode('utf-8'):
                    raise ValueError('This plan ID already has a different receipt; use a new plan ID')
            else:
                atomic_write(receipt_path, receipt_text)
            reference = gate.prepare_plan(repo, pid, checkout, plan_path, receipt_path)
            supervisor.record(repo, pid, plan['product'], checkout, 'plan', 'passed',
                              revision=base['commit'], evidence=reference['receiptSha256'])
    return {'status': 'proved', 'plan': reference, 'checks': receipt['checks'],
            'impact': {'plannedEdit': plan['impact'], 'affected': development.impact(nodes, edges, plan['features'])},
            'checkout': base}


def prepared_test(repo, pid, store, checkout, product, plan_id, test_id, rows, edges):
    from layout import project_path
    import product_plan
    import product_test_efficacy
    from product_source_graph import validate_tests

    if not development.ids([plan_id]) or not development.ids([test_id]):
        raise ValueError('Provide the exact --verified-plan and --test-id from the proved graph plan')
    gate = import_module('product-gate')
    gate.require_binding(checkout, repo, pid, product)
    plan_path = project_path(repo, pid) / product_plan.DIRECTORY / f'{plan_id}.json'
    proof_path = plan_path.with_suffix('.receipt.json')
    experimental_path = plan_path.with_suffix('.experimental-receipt.json')
    import experimental_session_admission as session_admission
    experimental = session_admission.enabled(repo, pid) and experimental_path.is_file()
    if experimental:
        proof_path = experimental_path
    reference = gate.plan_reference(repo, pid, plan_path, proof_path)
    plan, proof = gate.selected_documents(repo, pid, reference)
    commit = checkout.head()
    if plan['version'] != 4 or plan['product'] != product:
        raise ValueError('The selected graph-verified plan must be Workflow 4 for this product')
    spec = validate_tests(plan).get(test_id)
    if spec is None:
        raise ValueError('The selected test is absent from the proved graph plan')
    gate.check_commit_plan(repo, pid, checkout.path, commit, reference, source_graph_plan=plan)
    parent, _ = gate.commit_parent_and_tree(checkout, commit)
    if experimental:
        import product_bootstrap
        session = os.environ.get('AGPK_CHAT_ID')
        if not session:
            raise ValueError('Use this chat’s typed AGPK test operation')
        target = product_bootstrap._product(repo, pid, supervisor.protected_targets(), product, Path(supervisor._path(checkout.path)))
        session_admission.validate_committed(repo, pid, target, session, commit, reference, plan, proof)
    else:
        product_plan.check_scope(repo, pid, store, plan, proof, rows, edges, parent, check_impact=False)
    topology = plan['architecture']['topology']
    pinned = proof['testProofs'][test_id]
    compiler = product_test_efficacy.compiler_binding(store.local, spec)

    def execute(source, revision, folder, **options):
        if revision != commit:
            raise ValueError('The graph-verified test candidate changed before execution')
        if experimental:
            session_admission.validate_committed(repo, pid, target, session, commit, reference, plan, proof)
        execution, evidence = product_test_efficacy.run(source, revision, spec, topology, pinned, folder,
                                                        compiler=compiler, **options)
        return execution, {'id': test_id, 'plan': reference, 'result': evidence}

    return execute


def review_w2_procedure(repo, pid, store, args):
    import experimental_w2_review as review
    import experimental_w2_standard as route
    from layout import project_path
    from product_test_run import verify_local_receipt

    registered = args.command == 'review-procedure'
    if registered:
        route.require_registered(repo, pid, args.product, args.product_checkout, os.environ.get('AGPK_CHAT_ID'))
    else:
        route.require_fixture(repo, args.product_checkout)
    if not development.ids([args.plan, args.procedure, args.test_id, args.review_id]):
        raise ValueError('Use exact plan, procedure and test identifiers')
    session = os.environ.get('AGPK_CHAT_ID')
    checkout = import_module('product-gate').Checkout(args.product_checkout)
    target = supervisor._target(repo, pid, args.product, checkout.path)
    evidence_name = 'knowledge/product-evidence/' + args.test_id + '.json'
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        gate = import_module('product-gate')
        policy = gate.policy_at(repo, pid, graph_cli.commit_sha(repo, 'HEAD')).get(args.product, {})
        if policy.get('workflow', 1) != 2:
            raise ValueError('The procedure review requires Workflow 2')
        prepared = route.prepare(repo, pid, store, checkout, args.product, args.plan, rows, edges,
                                 'acceptance', session, procedure_id=args.procedure, registered=registered)
        raw = development.evidence_file(project_path(repo, pid), evidence_name).read_bytes()
        receipt = verify_local_receipt(store.local / 'product-test-logs', raw, stage='test',
                                       project=pid, product=args.product)
        if receipt['commit'] != prepared[1] or receipt['exitCode'] != 0:
            raise ValueError('Review requires a passing test for the exact commit')
        digest = graph.digest(raw)
        route.require_own_test(repo, pid, checkout.path, args.product, session, prepared[1], digest)
        subject = review.binding(target, session, args.product, prepared[1], prepared[0], args.procedure,
                                 {evidence_name: digest})
        return review.record(store.local, target, session, subject, args.rationale,
                             journal=project_path(repo, pid), evidence_id=args.review_id,
                             host_root=supervisor.host_state())


def run_test(repo, pid, store, args):
    from layout import project_path
    from product_test_run import run, verify_local_receipt
    from resource_manager import Resources

    registered = bool(getattr(args, 'w2_plan', None) or getattr(args, 'w2_procedure', None))
    if registered and (not args.w2_plan or not args.w2_procedure
                       or getattr(args, 'fixture_w2_plan', None) or getattr(args, 'fixture_w2_procedure', None)):
        raise ValueError('Select one exact W2 plan and project procedure')
    w2_plan = args.w2_plan if registered else getattr(args, 'fixture_w2_plan', None)
    w2_procedure = args.w2_procedure if registered else getattr(args, 'fixture_w2_procedure', None)
    if w2_procedure and not w2_plan:
        raise ValueError('A W2 procedure requires its proved plan')
    if w2_plan:
        import experimental_w2_standard
        if registered:
            experimental_w2_standard.require_registered(repo, pid, args.product, args.product_checkout,
                                                        os.environ.get('AGPK_CHAT_ID'))
        else:
            experimental_w2_standard.require_fixture(repo, args.product_checkout)

    argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
    if not graph.KNOWLEDGE.fullmatch(args.evidence) or not args.evidence.endswith('.json'):
        raise ValueError('Give a project-relative knowledge/*.json evidence path')
    journal = project_path(repo, pid)
    receipt = journal / args.evidence
    if receipt.is_symlink() or not receipt.parent.resolve().is_relative_to(journal):
        raise ValueError('The test receipt must be inside the active journal')
    logs = store.local / 'product-test-logs'
    stage = 'acceptance' if args.command == 'acceptance' else 'test'
    if w2_plan and stage == 'acceptance' and not w2_procedure:
        raise ValueError('Fixture acceptance requires the reviewed plan-defined procedure')
    after_tests = {}
    verified = None
    verify_authorization = None
    gate = import_module('product-gate')
    checkout = gate.Checkout(args.product_checkout)
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        nodes = graph.validate(rows, edges)
        product = nodes[development.product_id(nodes, args.product)]
        check = checkout_info(args.product_checkout, product)
        policy = gate.policy_at(repo, pid, graph_cli.commit_sha(repo, 'HEAD')).get(args.product, {})
        workflow = policy.get('workflow', 1)
        if w2_plan:
            if workflow != 2 or argv or getattr(args, 'verified_plan', None) or getattr(args, 'test_id', None):
                raise ValueError('The selected procedure requires Workflow 2 and no supplied command')
            w2_session = os.environ.get('AGPK_CHAT_ID')
            prepare_args = {} if w2_procedure is None else {'procedure_id': w2_procedure}
            if registered:
                prepare_args['registered'] = True
            w2_binding = experimental_w2_standard.prepare(repo, pid, store, checkout, args.product, w2_plan,
                                                               rows, edges, stage, w2_session, **prepare_args)
            argv = (w2_binding[3] if w2_procedure else
                    experimental_w2_standard.TEST_COMMAND if stage == 'test'
                    else experimental_w2_standard.ACCEPT_COMMAND)
        if stage == 'test' and (workflow >= 4 or args.verified_plan or args.test_id):
            if argv:
                raise ValueError('Workflow 4 runs the graph-declared test without a supplied command')
            verified = prepared_test(repo, pid, store, checkout, args.product, args.verified_plan, args.test_id,
                                     rows, edges)
        elif not argv:
            raise ValueError('Provide the explicit local execution command')
        if stage == 'acceptance':
            for name in args.after_test:
                raw = development.evidence_file(journal, name).read_bytes()
                earlier = verify_local_receipt(logs, raw, stage='test', project=pid, product=args.product)
                if (earlier['commit'] != check['commit'] or earlier['exitCode'] != 0
                        or (workflow >= 4 and earlier['version'] != 3)):
                    raise ValueError('Product acceptance requires passing tests on this exact implementation commit')
                if w2_plan:
                    experimental_w2_standard.require_own_test(repo, pid, checkout.path, args.product,
                        w2_session, check['commit'], graph.digest(raw))
                after_tests[name] = graph.digest(raw)
        if w2_procedure and stage == 'acceptance':
            import experimental_w2_review as review
            target = supervisor._target(repo, pid, args.product, checkout.path)
            review_subject = review.binding(target, w2_session, args.product, check['commit'],
                                            w2_binding[0], w2_procedure, after_tests)
            review.require(store.local, target, w2_session, review_subject, journal=journal,
                           host_root=supervisor.host_state())
        if w2_plan:
            def verify_authorization():
                # Recheck after resource waiting and before issuing a receipt. The
                # runner is tied to the same exact W2 task and procedure. This is
                # not an atomic transaction with non-cooperating file writers.
                with SaveLock(store.local / 'save.lock', report=False):
                    store.require_readable()
                    current_rows, current_edges = store.native.graph_snapshot()
                    current = experimental_w2_standard.prepare(repo, pid, store, checkout, args.product,
                        w2_plan, current_rows, current_edges, stage, w2_session, **prepare_args)
                    if current != w2_binding:
                        raise ValueError('The W2 plan or revision changed while the check was running')
                    for name, digest in after_tests.items():
                        raw = development.evidence_file(journal, name).read_bytes()
                        verify_local_receipt(logs, raw, stage='test', project=pid, product=args.product)
                        if graph.digest(raw) != digest:
                            raise ValueError('The W2 test receipt changed while acceptance was running')
                        experimental_w2_standard.require_own_test(repo, pid, checkout.path, args.product,
                                                                 w2_session, check['commit'], digest)
                    if w2_procedure and stage == 'acceptance':
                        review.require(store.local, target, w2_session, review_subject, journal=journal,
                                       host_root=supervisor.host_state())
    if checkout.head() != check['commit']:
        raise ValueError('The product revision moved before the test started')
    supervisor.record(repo, pid, args.product, checkout.path, stage, 'running', revision=check['commit'])
    try:
        result = run(checkout, argv, receipt, logs, timeout=args.timeout, project_id=pid,
                     product=args.product, stage=stage, after_tests=after_tests, verified=verified,
                     expected_commit=check['commit'],
                     verify_authorization=verify_authorization,
                     reject_python_bytecode=bool(w2_plan),
                     reject_lfs_pointers=bool(w2_plan), materialize_local_lfs=registered,
                     resources=Resources(ram_mib=args.ram_mib, cpu_slots=args.cpu_slots, vram_mib=args.vram_mib,
                                         gpu=args.gpu))
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        supervisor.record(repo, pid, args.product, checkout.path, stage, 'failed', revision=check['commit'])
        raise
    execution = {key: result['receipt'][key] for key in ('commit', 'command', 'exitCode')}
    execution['receipt'] = args.evidence
    evidence = graph.digest(receipt.read_bytes())
    supervisor.record(repo, pid, args.product, checkout.path, stage,
                      'passed' if execution['exitCode'] == 0 else 'failed', revision=execution['commit'],
                      evidence=evidence, ticket=result.get('resourceTicket'))
    if verified is not None:
        supervisor.record(repo, pid, args.product, checkout.path, 'test-efficacy',
                          'passed' if execution['exitCode'] == 0 else 'failed', revision=execution['commit'],
                          evidence=evidence, ticket=result.get('resourceTicket'))
    return {**result, 'execution': execution, 'evidenceSha256': {args.evidence: evidence},
            'status': 'passed' if execution['exitCode'] == 0 else 'failed'}


def start(repo, pid, nodes, edges, args):
    from test_design import workflow as testing_workflow
    result = development.inspect(nodes, edges, args.product)
    result['testing'] = testing_workflow()
    gate = import_module('product-gate')
    revision = graph_cli.commit_sha(repo, 'HEAD')
    result['controls'] = gate.policy_at(repo, pid, revision).get(args.product)
    if product_controls.minimum_record_version(result['controls']) >= 3:
        from product_source_graph import DIRECTORY

        result['sourceGraph'] = DIRECTORY
        if args.product_checkout:
            from graph_layout import ensure
            result['sourceGraph'] = ensure(Path(args.product_checkout).resolve(), create=False)[1]
        workflow = result['controls'].get('workflow', 1)
        if workflow >= 3:
            result['architectureModel'] = 'required'
        if workflow >= 4:
            result['requiredDeliveryEvidence'] = ['graph-verified-tests', 'local-developer', 'local-critic',
                                                  'independent-primary-review']
    enrolled_checkout = args.product_checkout and result['controls'] is not None
    if args.product_checkout:
        part = checkout_info(args.product_checkout, result['product'])
        part['registeredAtHead'] = any(item['payload']['commit'] == part['commit'] for item in result['changes'])
        result['checkout'] = part
    if enrolled_checkout:
        checkout = gate.Checkout(args.product_checkout)
        gate.require_binding(checkout, repo, pid, args.product)
    if args.product_checkout:
        from product_validation import annotate_start

        annotate_start(repo, pid, result, nodes, edges, part['commit'])
    result['context'], code = context(args)
    if code == 0 and enrolled_checkout:
        if checkout.head() != part['commit']:
            raise ValueError('The product revision changed while preparing the start context; retry start')
        gate.require_binding(checkout, repo, pid, args.product)
        start_guard = nullcontext()
        if token := os.environ.get('AGPK_START_DELIVERY'):
            import context_delivery
            target = supervisor._target(repo, pid, args.product, checkout.path)
            session = supervisor._session(os.environ.get('AGPK_CHAT_ID'))
            start_guard = context_delivery.start_guard(target, session, token)
        with start_guard:
            product_controls.remember_start(repo, pid, args.product, args.product_checkout, part['commit'])
            registered = supervisor.register(repo, pid, args.product, checkout.path, part['commit'],
                                             'test' in result['controls']['requiredChecks'],
                                             verified_tests=result['controls'].get('workflow', 1) >= 4)
            if registered:
                supervisor.record(repo, pid, args.product, checkout.path, 'start', 'passed', revision=part['commit'])
        if registered:
            oversight = supervisor.status(repo, pid, target=supervisor._target(repo, pid, args.product, checkout.path))
            result['supervisor'] = oversight['supervisor']
            targets = oversight['products']
            observation = (targets[0]['observation'] or {}) if targets else {}
            result['checkoutDiagnostics'] = observation.get('findings', [])
    return result, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('list', help='list the existing product graph IDs')
    plan = commands.add_parser('start', help='read project context, exact pins, and pending dependency impacts')
    plan.add_argument('product')
    plan.add_argument('question')
    plan.add_argument('--goal')
    plan.add_argument('--max-chars', type=int)
    plan.add_argument('--product-checkout', type=Path)
    approval = commands.add_parser('plan', help='prove a scoped design before implementation')
    approval.add_argument('plan', type=Path)
    approval.add_argument('--product-checkout', type=Path, required=True)
    source_graph = commands.add_parser('graph', help='write the product graph fragment for the staged source changes')
    source_graph.add_argument('--product-checkout', type=Path, required=True)
    test = commands.add_parser('test', help='test an isolated tree of the exact product commit')
    test.add_argument('--verified-plan', help='ID of the exact proved Workflow 4 plan')
    test.add_argument('--test-id', help='ID of the test in the proved product graph')
    acceptance = commands.add_parser('acceptance', help='run product acceptance after exact passing tests')
    acceptance.add_argument('--after-test', action='append', required=True)
    registered_review = commands.add_parser('review-procedure', help='assess the proved W2 acceptance procedure')
    fixture_review = commands.add_parser('review-w2-fixture', help=argparse.SUPPRESS)
    for w2_review in (registered_review, fixture_review):
        w2_review.add_argument('--product', required=True)
        w2_review.add_argument('--product-checkout', type=Path, required=True)
        w2_review.add_argument('--plan', required=True)
        w2_review.add_argument('--procedure', required=True)
        w2_review.add_argument('--test-id', required=True)
        w2_review.add_argument('--review-id', required=True)
        w2_review.add_argument('--rationale', required=True)
    for command in (test, acceptance):
        command.add_argument('--w2-plan', help='Exact proved Workflow 2 plan')
        command.add_argument('--w2-procedure', help='Project procedure bound by that plan')
        command.add_argument('--fixture-w2-plan', help=argparse.SUPPRESS)
        command.add_argument('--fixture-w2-procedure', help=argparse.SUPPRESS)
        command.add_argument('--product', required=True)
        command.add_argument('--product-checkout', type=Path, required=True)
        command.add_argument('--evidence', required=True)
        command.add_argument('--timeout', type=int, default=600)
        command.add_argument('--cpu-slots', type=int, default=1)
        command.add_argument('--ram-mib', type=int, default=1024)
        command.add_argument('--vram-mib', type=int, default=0)
        command.add_argument('--gpu')
        command.add_argument('argv', nargs=argparse.REMAINDER)
    finish = commands.add_parser('finish', help='validate and apply a development record')
    finish.add_argument('record', type=Path)
    finish.add_argument('--product-checkout', type=Path, required=True)
    finish.add_argument('--check', action='store_true', help='validate without changing the native graph')
    args = parser.parse_args(argv)
    try:
        pid, settings = graph_cli.active_project(REPO)
        if args.command == 'plan' and settings.get('formalVerification') == 'off':
            raise ValueError('Formal verification is off in this workspace; enable it to prove a plan')
        store = ProjectStore(REPO, pid)
        code = 0
        if args.command == 'plan':
            result = approve_plan(REPO, pid, store, args)
        elif args.command == 'graph':
            gate = import_module('product-gate')
            path = gate.write_source_graph(gate.Checkout(args.product_checkout), REPO, pid)
            result = {'status': 'written', 'sourceGraph': path}
        elif args.command in {'test', 'acceptance'}:
            result = run_test(REPO, pid, store, args)
            code = 1 if result['status'] == 'failed' else 0
        elif args.command in {'review-w2-fixture', 'review-procedure'}:
            result = review_w2_procedure(REPO, pid, store, args)
        elif args.command == 'finish':
            import product_plan

            record_path = Path(os.path.abspath(args.record))
            record = development.read_record(REPO, pid, record_path)
            if record['version'] >= 2 and settings.get('formalVerification') == 'off':
                raise ValueError('Formal verification is off in this workspace; enable it to replay the plan')
            edit = development.edit_for(record, development.read_adoption_receipts(REPO, pid, record))
            with SaveLock(store.local / 'save.lock', report=False):
                store.require_readable()
                rows, edges = store.native.graph_snapshot()
                current = development.already_registered(edit, rows)
                prepared = validate_plan(REPO, pid, store, args.product_checkout, record, rows, edges, replay=current)
            if prepared is not None:
                product_plan.prove_replay(REPO, *prepared)

            def require_checked(rows, edges, *, existing=False):
                current_inputs = validate_plan(REPO, pid, store, args.product_checkout, record, rows, edges,
                                               replay=existing)
                if current_inputs != prepared:
                    raise ValueError('Product proof inputs changed during registration; retry finish')

            def validate(*snapshots):
                receipts = development.read_adoption_receipts(REPO, pid, record)
                product = development.validate_record_edit(record, edit, *snapshots, adoption_receipts=receipts)
                checkout_info(args.product_checkout, product, record['commit'])
                require_checked(*snapshots[:2])
                if record['version'] >= 3:
                    from layout import project_path

                    journal = project_path(REPO, pid)
                    development.check_execution_receipts(
                        record, lambda name: development.evidence_file(journal, name).read_bytes(),
                        local=store.local, project=pid,
                        checkout=import_module('product-gate').Checkout(args.product_checkout))

            def replay(rows, edges):
                if not development.already_registered(edit, rows):
                    return False
                product = graph.validate(rows, edges)[record['product']]
                checkout_info(args.product_checkout, product, record['commit'])
                # Existing v1 records remain readable after their product is enrolled.
                if record['version'] >= 2:
                    require_checked(rows, edges, existing=True)
                return True

            if args.check:
                with SaveLock(store.local / 'save.lock', report=False):
                    store.require_readable()
                    rows, edges = store.native.graph_snapshot()
                    current = replay(rows, edges)
                    if not current:
                        after = graph.patch(rows, edges, edit)
                        validate(rows, edges, *after)
                        rows, edges = after
                result = {'status': 'unchanged' if current else 'ready'}
            else:
                result = graph_cli.apply(store, edit, validate_edit=validate, already_applied=replay)
                with SaveLock(store.local / 'save.lock', report=False):
                    store.require_readable()
                    rows, edges = store.native.graph_snapshot()
                from layout import project_path

                saved = record_path.relative_to(project_path(REPO, pid)).as_posix()
                if (record['version'] >= 3
                        and record['productAcceptance']['status'] in {'blocked', 'not-applicable'}):
                    supervisor.record(REPO, pid, record['product'], args.product_checkout, 'acceptance',
                                      record['productAcceptance']['status'], revision=record['commit'])
                supervisor.record(REPO, pid, record['product'], args.product_checkout, 'graph', 'passed',
                                  revision=record['commit'], evidence=graph.digest(graph.compact(record).encode()),
                                  artifact=saved)
            nodes = graph.validate(rows, edges)
            result.update({'record': record['id'], 'changeNode': edit['nodes'][0]['id'], 'commit': record['commit'],
                           'consumers': development.consumers(edges, edit, nodes),
                           'impact': development.impact(nodes, edges, record['features'])})
        else:
            with SaveLock(store.local / 'save.lock', report=False):
                store.require_readable()
                rows, edges = store.native.graph_snapshot()
            nodes = graph.validate(rows, edges)
            if args.command == 'list':
                result = {'products': [nodes[item] for item in sorted(nodes) if nodes[item]['kind'] == 'product']}
            else:
                result, code = start(REPO, pid, nodes, edges, args)
        print(json.dumps({'project': pid, **result}, ensure_ascii=True, separators=(',', ':')))
        return code
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        message = 'Required Git repository or commit is unavailable in the selected checkout' if isinstance(
            error, subprocess.CalledProcessError) else str(error)
        print(json.dumps({'status': 'error', 'detail': message}, ensure_ascii=True))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

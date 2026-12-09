"""Replay a product plan against immutable requirements and a pre-change graph."""
from functools import lru_cache
from importlib import import_module
from pathlib import Path
import re
import sys

from contract_correspondence import compare
import dependency_graph as graph
import product_architecture
from dolt_project import HASH
from layout import project_path, project_relative
from package_runtime import snapshot_members
from product_development import USES, ids, impact as affected_features, nonempty


DIRECTORY = 'knowledge/product-plans'
PLAN_KEYS = {'version', 'id', 'product', 'summary', 'features', 'decisions', 'requirements', 'impact', 'models'}
RECEIPT_KEYS = {'version', 'id', 'product', 'productCommit', 'journalCommit', 'doltRevision',
                'planSha256', 'impactSha256', 'inputs', 'checks'}
ARCHITECTURE_FIELDS = {'model', 'proofs', 'topology'}
ARCHITECTURE_VERIFIERS = ('product_architecture.py', 'agent_lean.py', 'local-agents.py',
                          'agent_runtime.py', 'resource_manager.py', 'host_resources.py')
MODEL_KEYS = {'obligation', 'contract', 'candidate', 'negative', 'evidence'}
SHA256 = re.compile(r'[a-f0-9]{64}')
MAX_MODELS = 4
AUTHORITY = {'requirement', 'derived-requirement', 'invariant'}
VERIFIER_FILES = ('product_plan.py', 'contract_correspondence.py', 'formal_solver.py',
                  'formal_runtime.py', 'formal-requirements.txt', 'optional_runtime.py',
                  'dependency_graph.py', 'dependency-graph.py', 'product_development.py',
                  'package_runtime.py')


@lru_cache(maxsize=1)
def tools():
    admin = Path(__file__).resolve().parents[2] / 'admin/tools'
    sys.path.insert(0, str(admin))
    return import_module('dependency-graph'), import_module('requirements_graph'), import_module('decision_store')


def sha(value):
    return graph.digest(graph.compact(value).encode('utf-8'))


def scoped_file(journal, name):
    if not isinstance(name, str) or not graph.KNOWLEDGE.fullmatch(name):
        raise ValueError('Use a canonical path under the owning project knowledge directory')
    path = journal / name
    if path.resolve() != path or not path.is_file():
        raise ValueError(f'Missing or indirect product plan input: {name}')
    return path


def impact(edit):
    nodes = [(item['id'], item['kind']) for item in edit.get('nodes', [])]
    return {'nodes': sorted(nodes), 'edges': sorted(map(graph.edge_key, edit.get('edges', []))),
            'removeEdges': sorted(map(graph.edge_key, edit.get('removeEdges', [])))}


def validate_impact(edit):
    if (not isinstance(edit, dict) or edit.keys() != {'nodes', 'edges', 'removeEdges'}
            or any(not isinstance(items, list) for items in edit.values())):
        raise ValueError('The plan impact needs nodes, edges and removeEdges lists')
    for node in edit['nodes']:
        if (not isinstance(node, dict) or node.keys() != {'id', 'kind'} or not ids([node['id']])
                or not isinstance(node['kind'], str) or node['kind'] not in graph.FIELDS.keys() - {'change'}):
            raise ValueError('Use one {id, kind} entry per planned graph node')
    changes = impact(edit)
    if (not ids([identifier for identifier, _ in changes['nodes']])
            or any(len(set(changes[key])) != len(changes[key]) for key in ('edges', 'removeEdges'))
            or set(changes['edges']) & set(changes['removeEdges'])):
        raise ValueError('The plan has duplicate or contradictory graph edits')
    for relation, source, target in [*changes['edges'], *changes['removeEdges']]:
        if relation not in graph.RELATIONS or not all(graph.ID.fullmatch(item) for item in (source, target)):
            raise ValueError('A planned graph edge needs a valid relation and endpoint IDs')


def validate_plan(plan, identifier):
    versions = {1: PLAN_KEYS, 2: PLAN_KEYS | {'productAcceptance'},
                3: PLAN_KEYS | {'productAcceptance', 'architecture'},
                4: PLAN_KEYS | {'productAcceptance', 'architecture', 'tests'}}
    if (not isinstance(plan, dict) or type(plan.get('version')) is not int
            or plan.keys() != versions.get(plan['version']) or plan['id'] != identifier or not ids([identifier])
            or not ids([plan['product']]) or not nonempty(plan['summary'])
            or not ids(plan['features']) or not plan['features']
            or not ids(plan['requirements']) or not plan['requirements']
            or not isinstance(plan['decisions'], list) or not plan['decisions']
            or any(type(item) is not int or item <= 0 for item in plan['decisions'])
            or len(set(plan['decisions'])) != len(plan['decisions'])
            or not isinstance(plan['models'], list) or not 1 <= len(plan['models']) <= MAX_MODELS):
        raise ValueError('A plan needs an ID, product, summary, features, accepted decision IDs, requirements and models')
    validate_impact(plan['impact'])
    if plan['version'] >= 2:
        from product_acceptance import validate_plan as validate_acceptance_plan

        validate_acceptance_plan(plan['productAcceptance'])
    if plan['version'] >= 3:
        architecture = plan['architecture']
        if (not isinstance(architecture, dict) or architecture.keys() != ARCHITECTURE_FIELDS or
                not isinstance(architecture['topology'], dict) or
                any(not isinstance(architecture[key], str) or not graph.KNOWLEDGE.fullmatch(architecture[key])
                    or not architecture[key].startswith('knowledge/product-architecture/')
                    or not architecture[key].endswith('.json') for key in ('model', 'proofs')) or
                architecture['model'] == architecture['proofs']):
            raise ValueError('A workflow 3 plan needs a separate approved architecture model and proof submission')
    obligations = set()
    for model in plan['models']:
        if (not isinstance(model, dict) or model.keys() != MODEL_KEYS or not ids([model['obligation']])
                or model['obligation'] in obligations or not isinstance(model['evidence'], list)
                or any(not isinstance(path, str) or not graph.KNOWLEDGE.fullmatch(path)
                       for path in [model['contract'], model['candidate'], model['negative'], *model['evidence']])
                or not model['contract'].endswith('.json')
                or not all(model[key].endswith('.smt2') for key in ('candidate', 'negative'))
                or len({model['contract'], model['candidate'], model['negative'], *model['evidence']})
                != len(model['evidence']) + 3):
            raise ValueError('Each obligation needs a separate approved contract, candidate, negative model and evidence list')
        obligations.add(model['obligation'])
    if plan['version'] == 4:
        from product_source_graph import validate_tests

        validate_tests(plan)


def _document(repo, pid, path, suffix):
    journal = project_path(repo, pid)
    given = Path(path).absolute()
    if given.parent != journal / DIRECTORY or not given.name.endswith(suffix):
        raise ValueError(f'Product plan files belong in {project_relative(pid)}/{DIRECTORY}')
    identifier = given.name.removesuffix(suffix)
    if not ids([identifier]):
        raise ValueError('Use a plan filename matching a valid graph identifier')
    source = scoped_file(journal, f'{DIRECTORY}/{given.name}')
    return tools()[0].bounded_file(source), identifier


def read_plan(repo, pid, path):
    raw, identifier = _document(repo, pid, path, '.json')
    result = graph.parse(raw)
    validate_plan(result, identifier)
    return result


def read_receipt(repo, pid, path):
    raw, identifier = _document(repo, pid, path, '.receipt.json')
    receipt = graph.parse(raw)
    fields = (RECEIPT_KEYS, RECEIPT_KEYS | {'architecture'}, RECEIPT_KEYS | {'architecture', 'testProofs'})
    if (not isinstance(receipt, dict) or receipt.keys() not in fields
            or receipt['id'] != identifier or type(receipt['version']) is not int or receipt['version'] != 1
            or not ids([receipt['product']])
            or not all(isinstance(receipt[key], str) and graph.COMMIT.fullmatch(receipt[key])
                       for key in ('journalCommit', 'productCommit'))
            or not isinstance(receipt['doltRevision'], str) or not HASH.fullmatch(receipt['doltRevision'])
            or not all(isinstance(receipt[key], str) and SHA256.fullmatch(receipt[key])
                       for key in ('planSha256', 'impactSha256'))
            or not isinstance(receipt['inputs'], dict) or not isinstance(receipt['checks'], list)):
        raise ValueError('Invalid product plan receipt')
    return receipt


def receipt_inputs(repo, pid, receipt):
    _, requirements, _ = tools()
    inputs = receipt.get('inputs')
    files = inputs.get('files') if isinstance(inputs, dict) else None
    if not isinstance(files, dict) or not files:
        raise ValueError('Invalid product plan input map')
    manifest = project_relative(pid) + '/knowledge/requirements.json'
    for key, digest in files.items():
        name, marker, closure = key.partition('#')
        if (not isinstance(digest, str) or not SHA256.fullmatch(digest)
                or marker and (name != manifest or not graph.ID.fullmatch(closure))):
            raise ValueError('Invalid product plan file fingerprint')
        yield requirements.scoped_path(repo, pid, name), closure, digest


def input_files(repo, pid, receipt):
    """Validate the working inputs, then list the files that must be saved in Git."""
    cli, _, _ = tools()
    with snapshot_members(repo, 'HEAD', pid) as read_package:
        for path, closure, expected in receipt_inputs(repo, pid, receipt):
            name = path.relative_to(repo).as_posix()
            if not path.is_file():
                raise ValueError(f'Missing product plan input: {name}')
            if not closure and graph.digest(cli.bounded_file(path)) != expected:
                raise ValueError(f'The checked product plan input changed: {name}')
            packaged = read_package(name, cli.MAX_FILE)
            if packaged is None:
                yield path
            elif closure or graph.digest(packaged) != expected:
                raise ValueError(f'The checked product plan package input changed: {name}')


def requirement_closure(entries, obligation):
    if entries.get(obligation, {}).get('kind') != 'obligation':
        raise ValueError(f'Unknown approved requirement obligation: {obligation}')
    closure = {}
    pending = [obligation]
    while pending:
        key = pending.pop()
        if key not in closure:
            closure[key] = entries[key]
            pending.extend(closure[key]['dependsOn'])
    return closure


def verify_saved_inputs(repo, pid, revision, receipt):
    """Read the original verifier and the saved project inputs from immutable Git blobs."""
    cli, requirements, _ = tools()
    original = receipt.get('journalCommit')
    if (not isinstance(original, str) or not graph.COMMIT.fullmatch(original)
            or cli.git(repo, 'merge-base', '--is-ancestor', original, revision, check=False).returncode):
        raise ValueError('Saved plan does not refer to inputs in the journal history')
    journal = project_relative(pid) + '/'
    with (snapshot_members(repo, original, pid) as read_original,
          snapshot_members(repo, revision, pid) as read_saved):
        for path, obligation, expected in receipt_inputs(repo, pid, receipt):
            name = path.relative_to(repo).as_posix()
            if name.startswith(journal):
                raw = cli.snapshot_input(repo, revision, name, read_saved)
            else:
                raw = cli.snapshot_input(repo, original, name, read_original)
            if obligation:
                actual = sha(requirement_closure(requirements.load_entries(repo, pid, raw), obligation))
            else:
                actual = graph.digest(raw)
            if actual != expected:
                raise ValueError(f'Saved product plan input differs: {name}')


def _architecture_inputs(plan, load, require_pairs=None, *, minimum_version=1):
    reference = plan.get('architecture')
    if reference is None:
        return None
    model, proofs = (graph.parse(load(reference[key], approved=(key == 'model'))) for key in ('model', 'proofs'))
    topology = product_architecture.validate(model, proofs, product=plan['product'], requirements=plan['requirements'],
                                             obligations=[item['obligation'] for item in plan['models']],
                                             minimum_version=minimum_version)
    if topology != reference['topology']:
        raise ValueError('The shareable product topology differs from the approved architecture model')
    if require_pairs is not None:
        entries = {node['id']: node['entry'] for node in topology['nodes'] if node['kind'] == 'requirement'}
        if {item['obligation']: entries[item['node']] for item in topology['judgments'] if 'obligation' in item} != require_pairs:
            raise ValueError('The Lean architecture maps an obligation to a different approved requirement')
    return model, proofs


def verify_saved_architecture(repo, pid, revision, plan, receipt):
    if 'architecture' not in plan:
        if 'architecture' in receipt:
            raise ValueError('An unexpected Lean architecture receipt was supplied')
        return
    cli, _, _ = tools()
    prefix = project_relative(pid) + '/'
    with snapshot_members(repo, revision, pid) as read_package:
        def read(name, *, approved):
            path = prefix + name
            working = cli.snapshot_input(repo, revision, path, read_package)
            if receipt['inputs']['files'].get(path) != graph.digest(working):
                raise ValueError('The saved Lean proof input is not pinned by the product receipt')
            if approved and working != cli.blob(repo, receipt['journalCommit'], path):
                raise ValueError('The Lean model changed after independent approval')
            return working

        model, proofs = _architecture_inputs(plan, read)
    product_architecture.validate_receipt(model, proofs, receipt.get('architecture'))
    verify_test_proofs(plan.get('tests', []), plan['architecture']['topology'], model, receipt)


def verify_test_proofs(tests, topology, model, receipt):
    entries = receipt.get('testProofs', {})
    if not isinstance(entries, dict) or set(entries) != {test['id'] for test in tests}:
        raise ValueError('The plan needs one Lean efficacy proof for each graph-declared test')
    if tests:
        from product_test_efficacy import validate_proof

        for test in tests:
            validate_proof(test, topology, model, entries[test['id']])


def _file_inputs(repo, pid, plan, revision, read_package, *, minimum_architecture_version):
    cli, requirements, _ = tools()
    journal = project_path(repo, pid)
    prefix = project_relative(pid) + '/'
    manifest = prefix + 'knowledge/requirements.json'
    saved = requirements.load_entries(repo, pid, cli.blob(repo, revision, manifest))
    current = requirements.load_entries(repo, pid, cli.bounded_file(scoped_file(journal, 'knowledge/requirements.json')))
    hashes = {}
    selected = set(plan['requirements'])
    covered = set()
    prepared = []
    authority = {}

    def bind(name, *, approved=False):
        source = requirements.scoped_path(repo, pid, name)
        if not source.is_file():
            raise ValueError(f'Missing or indirect evidence input: {name}')
        raw = cli.bounded_file(source)
        if approved and raw != cli.snapshot_input(repo, revision, name, read_package):
            raise ValueError(f'The approved requirement or contract changed: {name}')
        hashes[name] = graph.digest(raw)
        return raw

    for model in plan['models']:
        obligation = model['obligation']
        closure = requirement_closure(saved, obligation)
        for key, entry in closure.items():
            if entry != current.get(key):
                raise ValueError(f'The approved requirements entry changed: {key}')
            for name in [entry['document'], *entry['sources']]:
                bind(name, approved=True)
        available = {key for key in selected & closure.keys() if saved[key]['kind'] in AUTHORITY}
        source_name = prefix + model['contract']
        approved = graph.parse(bind(source_name, approved=True))
        if (not isinstance(approved, dict) or type(approved.get('version')) is not int or approved['version'] != 1
                or not isinstance(approved.get('requirement'), str) or approved['requirement'] not in available
                or approved.get('obligation') != obligation
                or not nonempty(approved.get('observable')) or not nonempty(approved.get('approved'))
                or not nonempty(approved.get('witness')) or not isinstance(approved.get('assumptions'), str)):
            raise ValueError(f'{source_name}: expected an independently saved observable for a planned requirement and obligation')
        covered.update(available)
        authority[obligation] = approved['requirement']
        for name in model['evidence']:
            bind(prefix + name)
        sides = {key: bind(prefix + model[key]).decode('utf-8') for key in ('candidate', 'negative')}
        prepared.append((obligation, approved, sides))
        hashes[manifest + '#' + obligation] = sha(closure)
    if covered != selected:
        raise ValueError('Every planned requirement must trace to a modeled approved obligation')
    architecture = _architecture_inputs(
        plan, lambda name, *, approved: bind(prefix + name, approved=approved), authority,
        minimum_version=minimum_architecture_version)
    verifiers = VERIFIER_FILES
    if architecture:
        verifiers += ARCHITECTURE_VERIFIERS
        if architecture[0]['version'] == 2:
            verifiers += ('product_authority.py',)
    if 'tests' in plan:
        verifiers += ('product_test_efficacy.py', 'product_source_graph.py', 'product_test_run.py',
                      'agent_review.py', 'agent_workflow.py', 'agent_capture.py')
    for filename in verifiers:
        path = 'infrastructure/deploy/tools/' + filename
        bind(path, approved=True)
    for filename in ('requirements_graph.py', 'knowledge_freshness.py', 'decision_store.py'):
        bind('infrastructure/admin/tools/' + filename, approved=True)
    return hashes, prepared, architecture


def _decision_inputs(plan, saved, working):
    identifier_set = set(plan['decisions'])
    result = {}
    _, _, decision_store = tools()
    for snapshot in (saved, working):
        selected = {entry['id']: entry for entry in snapshot['decisions'] if entry['id'] in identifier_set}
        if selected.keys() != identifier_set:
            raise ValueError('Save the selected accepted decisions before issuing the plan')
        entries = {}
        for key, row in selected.items():
            events = sorted((entry for entry in snapshot['decision_events'] if entry['decisionId'] == key),
                            key=lambda entry: entry['id'])
            states = [(item['statusFrom'], item['statusTo'], item['replacementId']) for item in events]
            if row['status'] != 'accepted' or decision_store.audit_rows(row['status'], row['supersededBy'], states):
                raise ValueError(f'Decision {key} is not currently accepted with valid history')
            entries[str(key)] = sha({'decision': row, 'events': events})
        if result and entries != result:
            raise ValueError('A selected accepted decision changed after the plan snapshot')
        result = entries
    return result


def _scope(plan, rows, edges):
    nodes = graph.validate(rows, edges)
    existing = set(map(graph.edge_key, edges))
    declared = impact(plan['impact'])
    changes = set(declared['edges']) | set(declared['removeEdges'])
    if nodes.get(plan['product'], {}).get('kind') != 'product':
        raise ValueError('The planned product is absent from the owning graph')
    kinds = {key: node['kind'] for key, node in nodes.items()}
    for key, kind in declared['nodes']:
        if kinds.get(key, kind) != kind:
            raise ValueError(f'The planned graph node changes kind: {key}')
        kinds[key] = kind
    for relation, source, target in changes:
        source_kinds, target_kinds = graph.RELATIONS[relation]
        if kinds.get(source) not in source_kinds.split() or kinds.get(target) not in target_kinds.split():
            raise ValueError('A planned graph edit has a missing or invalid endpoint')
    if set(declared['removeEdges']) - existing:
        raise ValueError('A planned edge removal is absent in the selected snapshot')
    projected = existing - set(declared['removeEdges']) | set(declared['edges'])
    features = set(plan['features'])
    approved = set()
    for feature in features:
        owners = {target for relation, source, target in projected if relation == 'belongs-to' and source == feature}
        if kinds.get(feature) != 'feature' or owners != {plan['product']}:
            raise ValueError(f'{feature}: a planned feature must belong to this product')
        requirements = {nodes[source]['payload']['entry'] for relation, source, target in projected
                        if relation == 'specifies' and target == feature and source in nodes}
        if not requirements.intersection(plan['requirements']):
            raise ValueError(f'{feature}: link an approved planned requirement to each changed feature')
        approved.update(requirements)
    if set(plan['requirements']) - approved:
        raise ValueError('Link each planned requirement through specifies to a planned feature')
    for model in plan['models']:
        linked = {
            contract for relation, requirement, contract in projected
            if relation == 'defines' and requirement in nodes and contract in nodes
            and nodes[requirement]['payload'].get('entry') in approved
            and nodes[contract]['payload'].get('path') == model['contract']
        }
        if not any(relation == 'checked-by' and contract in linked and obligation in nodes
                   and nodes[obligation]['payload'].get('entry') == model['obligation']
                   for relation, contract, obligation in projected):
            raise ValueError(f'{model["obligation"]}: link the approved observable and obligation to a planned feature')

    # Include the changed endpoints and the affected consumers from the
    # architecture's transitive impact traversal. Product siblings are independent.
    downstream = affected_features(nodes, edges, features)
    identifiers = features | {key for key, _ in declared['nodes']}
    identifiers.update(item for _, source, target in changes for item in (source, target))
    identifiers.update(item['feature'] for item in downstream)
    identifiers.discard(plan['product'])
    for relation, source, target in sorted(existing):
        if (source in features and relation in USES | {'provides', 'requires'}
                or target in features and relation == 'specifies'):
            identifiers.update((source, target))
    traced = identifiers.copy()
    for relation in ('defines', 'checked-by', 'exercised-via', 'delegates-to', 'supersedes'):
        traced.update(target for rel, source, target in existing if rel == relation and source in traced)
    relevant = {key for key in existing if (key[1] in traced or key[2] in traced)
                and key[0] not in {'changed', 'introduces'}}
    traced.update(item for _, source, target in relevant for item in (source, target))
    traced.add(plan['product'])
    return sha({'nodes': {key: nodes.get(key) for key in traced}, 'edges': sorted(relevant),
                'routes': downstream})


def _fingerprint(repo, pid, store, plan, rows, edges, revision, product_commit, *, check_impact):
    cli, _, _ = tools()
    if not isinstance(product_commit, str) or not graph.COMMIT.fullmatch(product_commit):
        raise ValueError('Pin the exact pre-change product commit')
    current = cli.commit_sha(repo, 'HEAD')
    if cli.git(repo, 'merge-base', '--is-ancestor', revision, current, check=False).returncode:
        raise ValueError('The selected plan journal revision is outside current history')
    pointer = cli.git_pin(repo, pid, revision)
    path = project_path(repo, pid) / f'{DIRECTORY}/{plan["id"]}.json'
    raw, _ = _document(repo, pid, path, '.json')
    if graph.parse(raw) != plan:
        raise ValueError('The input plan changed during verification')
    validate_plan(plan, plan['id'])
    historical_scope = _scope(plan, *store.native.graph_snapshot(pointer))
    if check_impact and _scope(plan, rows, edges) != historical_scope:
        raise ValueError('The scoped dependency graph changed after the plan snapshot; save and replan')
    with snapshot_members(repo, revision, pid) as read_package:
        hashes, prepared, architecture = _file_inputs(
            repo, pid, plan, revision, read_package, minimum_architecture_version=2 if check_impact else 1)
    if check_impact and architecture is not None and architecture[0]['version'] >= 2:
        from product_authority import REQUIREMENTS, verify

        prefix = project_relative(pid) + '/'
        requirements = tools()[1].load_entries(repo, pid, cli.blob(repo, revision, prefix + REQUIREMENTS))
        keys = set(plan['requirements']) | {item['obligation'] for item in plan['models']}
        approved = {item['contract'] for item in plan['models']} | {plan['architecture']['model']}
        while keys:
            key = keys.pop()
            entry = requirements.pop(key, None)
            if entry:
                approved.update(name.removeprefix(prefix) for name in [entry['document'], *entry['sources']]
                                if name.startswith(prefix + 'knowledge/'))
                keys.update(entry['dependsOn'])
        verify(repo, pid, revision, required=approved)
    decisions = _decision_inputs(plan, store.native.snapshot(pointer), store.native.working_snapshot())
    return {
        'version': 1, 'id': plan['id'], 'product': plan['product'], 'productCommit': product_commit,
        'journalCommit': revision, 'doltRevision': pointer, 'planSha256': graph.digest(raw),
        'impactSha256': historical_scope, 'inputs': {'files': hashes, 'decisions': decisions},
    }, prepared, architecture


def _prove(repo, source):
    checks = []
    for obligation, approved, sides in source:
        results = {}
        for variant, expected in (('candidate', 'covers'), ('negative', 'weaker')):
            report = compare(repo, approved['assumptions'], approved['approved'], sides[variant],
                             approved['witness'], mode='auto')
            if report['status'] != expected:
                raise ValueError(f'{obligation} {variant}: expected {expected}, got {report["status"]}; '
                                 f'{report.get("detail", "review the contract and reachable witness")}')
            # Runtime location can differ across PCs; the solver version and checked
            # host source hashes bind the result independently of its placement.
            results[variant] = {key: report[key] for key in ('status', 'solverVersion', 'inputs', 'checks', 'tools')}
        checks.append({'obligation': obligation, **results})
    return checks


def prepare_verification(repo, pid, store, plan, rows, edges, product_commit):
    """Freeze approved inputs under the journal lock before tools enter the host queue."""
    revision = tools()[0].commit_sha(repo, 'HEAD')
    receipt, source, architecture = _fingerprint(repo, pid, store, plan, rows, edges, revision, product_commit,
                                                 check_impact=True)
    binding = (product_architecture.load_binding(store.local, architecture[0]['lean']['version'])
               if architecture is not None else None)
    return receipt, source, architecture, binding, plan.get('tests', [])


def prove_prepared(repo, pid, prepared):
    """Run local proof tools without holding a journal lease."""
    receipt, source, architecture, binding, tests = prepared
    result = dict(receipt)
    if architecture is not None:
        result['architecture'] = product_architecture.verify(*architecture, binding, project_id=pid)
    if tests:
        from product_test_efficacy import verify

        model, _ = architecture
        topology = product_architecture.topology(model)
        result['testProofs'] = {
            test['id']: verify(test, topology, model, binding, project_id=pid) for test in tests
        }
    return {**result, 'checks': _prove(repo, source)}


def verify(repo, pid, store, plan, rows, edges, product_commit):
    return prove_prepared(repo, pid, prepare_verification(repo, pid, store, plan, rows, edges, product_commit))


def check_record(plan, record):
    if (record['product'] != plan['product'] or set(record['features']) != set(plan['features'])
            or impact(record['graph']) != impact(plan['impact'])):
        raise ValueError('The change exceeds or omits planned features or graph operations; revise the plan')
    if record.get('version', 1) >= 3:
        from product_acceptance import check_plan as check_acceptance_plan

        check_acceptance_plan(plan, record)
    if (plan.get('version') == 4) != (record.get('version') == 4):
        raise ValueError('A graph-verified test plan requires a Workflow 4 change record')


def _check(repo, pid, store, plan, receipt, rows, edges, product_commit, *, check_impact):
    fields, source, architecture = _fingerprint(repo, pid, store, plan, rows, edges, receipt['journalCommit'],
                                                product_commit, check_impact=check_impact)
    if architecture is not None:
        product_architecture.validate_receipt(*architecture, receipt.get('architecture'))
        verify_test_proofs(plan.get('tests', []), plan['architecture']['topology'], architecture[0], receipt)
    elif 'architecture' in receipt:
        raise ValueError('An unexpected Lean architecture receipt was supplied')
    if fields != {key: value for key, value in receipt.items() if key not in {'checks', 'architecture', 'testProofs'}}:
        raise ValueError('Product plan receipt does not match its checked inputs and Git/Dolt snapshot')
    return source


def check_scope(repo, pid, store, plan, receipt, rows, edges, product_commit, *, check_impact=True):
    """Check an already sealed receipt's scoped inputs without invoking the solver."""
    _check(repo, pid, store, plan, receipt, rows, edges, product_commit, check_impact=check_impact)
    return receipt


def prepare_replay(repo, pid, store, plan, receipt, rows, edges, product_commit, *, record=None, check_impact=True):
    """Freeze previously verified inputs before the consistency check enters the host queue."""
    source = _check(repo, pid, store, plan, receipt, rows, edges, product_commit, check_impact=check_impact)
    if record is not None:
        check_record(plan, record)
    return source


def prove_replay(repo, prepared, checks):
    if _prove(repo, prepared) != checks:
        raise ValueError('The pinned product plan proof or counterexample did not replay')


def check_plan(repo, pid, store, plan, receipt, rows, edges, product_commit, *, record=None, check_impact=True,
               replay_proof=True):
    """Revalidate pinned evidence and optionally replay the SMT proof and counterexample."""
    source = prepare_replay(repo, pid, store, plan, receipt, rows, edges, product_commit,
                            record=record, check_impact=check_impact)
    if replay_proof:
        prove_replay(repo, source, receipt['checks'])
    return receipt

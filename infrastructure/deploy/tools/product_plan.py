"""Replay a product plan against immutable requirements and a pre-change graph."""
from functools import lru_cache
from importlib import import_module
from pathlib import Path, PurePosixPath
import re
import sys

from contract_correspondence import compare
import dependency_graph as graph
import product_architecture
from dolt_project import HASH
from layout import project_path, project_relative
from package_runtime import snapshot_members
from product_authority import REQUIREMENTS, configured, verify_signed
from product_development import USES, ids, impact as affected_features, nonempty
import product_identity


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
ADMIN_VERIFIERS = ('requirements_graph.py', 'knowledge_freshness.py', 'decision_store.py')
TEST_VERIFIERS = ('product_test_efficacy.py', 'product_source_graph.py', 'product_test_run.py',
                  'agent_review.py', 'agent_workflow.py', 'agent_capture.py')
VERIFIER_PATHS = {'infrastructure/deploy/tools/' + name for name in
                  (*VERIFIER_FILES, *ARCHITECTURE_VERIFIERS, *TEST_VERIFIERS,
                   'product_documentation.py', 'product_knowledge_record.py', 'product_identity.py',
                   'product_verifier.py', 'trusted_checker_errors.py',
                   'product_authority.py', 'product_baselines.py', 'product_cpp_oracle.py', 'product_structured_oracle.py', 'agent_composition.py')}
VERIFIER_PATHS.update('infrastructure/admin/tools/' + name for name in ADMIN_VERIFIERS)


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


def decision_ids(values):
    result = set()
    for value in values:
        if isinstance(value,str) and re.fullmatch('[1-9][0-9]{0,18}',value):
            value=int(value)
        if type(value) is not int or not 0 < value < 2**63 or value in result:
            raise ValueError('Use distinct exact decimal decision IDs. Send large IDs as JSON strings')
        result.add(value)
    return result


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
            or not decision_ids(plan['decisions'])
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
    return _read_receipt(repo, pid, path, '.receipt.json')


def read_experimental_receipt(repo, pid, path):
    """Parse a split receipt without granting the ordinary saved-product gate."""
    receipt = _read_receipt(repo, pid, path, '.experimental-receipt.json')
    split = receipt['inputs'].get('experimentalSplit')
    if not isinstance(split, dict) or split.get('admission') is not False:
        raise ValueError('Invalid non-admitting experimental receipt')
    return receipt


def _read_receipt(repo, pid, path, suffix):
    raw, identifier = _document(repo, pid, path, suffix)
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
    cli, requirements, _ = tools()
    original = receipt.get('journalCommit')
    current = cli.commit_sha(repo, 'HEAD')
    if (not isinstance(original, str) or not graph.COMMIT.fullmatch(original)
            or cli.git(repo, 'merge-base', '--is-ancestor', original, current, check=False).returncode):
        raise ValueError('The product plan inputs are outside current journal history')
    manifest = project_relative(pid) + '/' + REQUIREMENTS
    with (snapshot_members(repo, original, pid) as read_original,
          snapshot_members(repo, current, pid) as read_package):
        for path, closure, expected in receipt_inputs(repo, pid, receipt):
            name = path.relative_to(repo).as_posix()
            verifier = name in VERIFIER_PATHS
            if verifier or name == manifest and not closure:
                original_raw = cli.snapshot_input(repo, original, name, read_original)
                if graph.digest(original_raw) != expected:
                    raise ValueError(f'The original checked product plan input differs: {name}')
                if verifier:
                    continue
            if not path.is_file():
                raise ValueError(f'Missing product plan input: {name}')
            current_raw = cli.bounded_file(path)
            if closure:
                actual = sha(requirement_closure(requirements.load_entries(repo, pid, current_raw), closure))
            elif name == manifest:
                actual = expected  # Its historical bytes and current selected closures are checked independently.
            else:
                actual = graph.digest(current_raw)
            if actual != expected:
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


def _approval_paths(prefix, plan, entries):
    names = {REQUIREMENTS, plan['architecture']['model'], *(item['contract'] for item in plan['models'])}
    paths = {prefix + name for name in names}
    for item in plan['models']:
        for entry in requirement_closure(entries, item['obligation']).values():
            paths.update([entry['document'], *entry['sources']])
    return paths


def _verify_pinned_inputs(repo, pid, revision, pin, plan, hashes, *, current=None, scoped_manifest=False,
                          ancestor_of=None, primary=False):
    cli, requirements, _ = tools()
    if (not isinstance(pin, str) or not graph.COMMIT.fullmatch(pin)
            or cli.git(repo, 'cat-file', '-t', pin, check=False).stdout.strip() != b'commit'
            or cli.git(repo, 'merge-base', '--is-ancestor', pin, ancestor_of or revision, check=False).returncode):
        raise ValueError('The owner requirements pin must be an exact Git commit in the selected journal history')
    prefix = project_relative(pid) + '/'
    manifest = prefix + REQUIREMENTS
    entries = requirements.load_entries(repo, pid, cli.blob(repo, revision, manifest))
    paths = sorted(_approval_paths(prefix, plan, entries))

    def matches(name, raw):
        if name != manifest or not scoped_manifest:
            return hashes.get(name) == graph.digest(raw)
        approved_entries = requirements.load_entries(repo, pid, raw)
        obligations = [model['obligation'] for model in plan['models']]
        return all(item in approved_entries and requirement_closure(entries, item) == requirement_closure(approved_entries, item)
                   for item in obligations)

    label = 'Primary-model prepared' if primary else 'Owner-approved'
    with snapshot_members(repo, pin, pid) as pinned:
        for name in paths:
            if not matches(name, cli.snapshot_input(repo, pin, name, pinned)):
                raise ValueError(f'{label} Git baseline input changed: {name} (approved {pin}, selected {revision})')
    if current is not None:
        if current != revision:
            with snapshot_members(repo, current, pid) as saved:
                for name in paths:
                    if not matches(name, cli.snapshot_input(repo, current, name, saved)):
                        raise ValueError(f'{label} Git baseline input changed in journal HEAD: {name} (approved {pin}, current {current})')
        staged = cli.git(repo, 'diff', '--cached', '--no-ext-diff', '--name-only', '-z', current, '--', *paths)
        for raw_name in staged.stdout.split(b'\0')[:-1]:
            name = raw_name.decode('utf-8')
            if scoped_manifest and name==manifest:
                staged_manifest=cli.git(repo,'show',':'+manifest,check=False)
                if not staged_manifest.returncode and matches(name,staged_manifest.stdout):
                    continue
            raise ValueError(f'{label} Git baseline input changed in the index: {name}')


def verify_saved_inputs(repo, pid, revision, receipt):
    """Read the original verifier and the saved project inputs from immutable Git blobs."""
    if isinstance(receipt.get('inputs'), dict) and 'primaryModel' in receipt['inputs']:
        import primary_model_plan
        session_hash = primary_model_plan.receipt_session_hash(receipt)
        plan_path = project_path(repo, pid) / DIRECTORY / (receipt['id'] + '.json')
        primary_model_plan.verify_saved(repo, pid, revision, read_plan(repo, pid, plan_path), receipt,
                                        session_hash=session_hash)
        return
    if isinstance(receipt.get('inputs'), dict) and 'experimentalSplit' in receipt['inputs']:
        raise ValueError('Experimental split authority cannot admit a saved product')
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
            if name.startswith(journal) and (name != journal + REQUIREMENTS or obligation):
                raw = cli.snapshot_input(repo, revision, name, read_saved)
            else:
                raw = cli.snapshot_input(repo, original, name, read_original)
            if obligation:
                actual = sha(requirement_closure(requirements.load_entries(repo, pid, raw), obligation))
            else:
                actual = graph.digest(raw)
            if actual != expected:
                raise ValueError(f'Saved product plan input differs: {name}')


def _architecture_pairs(topology):
    try:
        entries = {node['id']: node['entry'] for node in topology['nodes'] if node['kind'] == 'requirement'}
        return {item['obligation']: entries[item['node']] for item in topology['judgments'] if 'obligation' in item}
    except (KeyError, TypeError) as error:
        raise ValueError('Expected architecture obligations linked to requirement entries') from error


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
    if require_pairs is not None and _architecture_pairs(topology) != require_pairs:
        raise ValueError('The Lean architecture maps an obligation to a different approved requirement')
    return model, proofs


def verify_saved_architecture(repo, pid, revision, plan, receipt):
    if isinstance(receipt.get('inputs'), dict) and 'primaryModel' in receipt['inputs']:
        import primary_model_plan
        session_hash = primary_model_plan.receipt_session_hash(receipt)
        primary_model_plan.verify_saved(repo, pid, revision, plan, receipt, session_hash=session_hash)
        return
    if isinstance(receipt.get('inputs'), dict) and 'experimentalSplit' in receipt['inputs']:
        raise ValueError('Experimental split authority cannot admit a saved architecture')
    if 'architecture' not in plan:
        if 'architecture' in receipt:
            raise ValueError('An unexpected Lean architecture receipt was supplied')
        return
    cli, _, _ = tools()
    prefix = project_relative(pid) + '/'
    provenance = receipt['inputs'].get('authority')
    if provenance is not None:
        raise ValueError('Unverified primary-model authority cannot establish a saved plan')
    if 'requirementsCommit' in receipt['inputs']:
        _verify_pinned_inputs(repo, pid, receipt['journalCommit'], receipt['inputs']['requirementsCommit'],
                              plan, receipt['inputs']['files'],
                              scoped_manifest=True, primary=provenance is not None and provenance.get('mode') == 'primary-model')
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


def _file_inputs(repo, pid, plan, revision, read_package, *, minimum_architecture_version, pin_requirements=False,
                 local_product=False, historical_verifiers=False, scoped_manifest=False):
    cli, requirements, _ = tools()
    journal = project_path(repo, pid)
    prefix = project_relative(pid) + '/'
    manifest = prefix + REQUIREMENTS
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
        if approved:
            saved_bytes = cli.snapshot_input(repo, revision, name, read_package)
            if raw != saved_bytes:
                if (b'\0' not in raw and b'\r\n' in raw and raw.replace(b'\r\n', b'\n')==saved_bytes
                        and cli.git(repo,'hash-object','--path='+name,'--',name).stdout.strip()
                        ==cli.git(repo,'rev-parse',revision+':'+name).stdout.strip()):
                    raw = saved_bytes
                else:
                    raise ValueError(f'The approved requirement or contract changed: {name} '
                                     f'(working {graph.digest(raw)}, Git {revision} {graph.digest(saved_bytes)})')
        hashes[name] = graph.digest(raw)
        return raw

    def bind_verifier(name):
        if historical_verifiers:
            hashes[name] = graph.digest(cli.snapshot_input(repo, revision, name, read_package))
        else:
            bind(name, approved=True)

    if pin_requirements:
        if historical_verifiers or scoped_manifest:
            hashes[manifest] = graph.digest(cli.snapshot_input(repo, revision, manifest, read_package))
        else:
            bind(manifest, approved=True)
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
    if local_product:
        verifiers += ('product_identity.py',)
    if architecture:
        verifiers += ARCHITECTURE_VERIFIERS
        baseline_tool = 'infrastructure/deploy/tools/product_baselines.py'
        if (not historical_verifiers or read_package(baseline_tool,cli.MAX_FILE) is not None
                or not cli.git(repo,'cat-file','-e',revision+':'+baseline_tool,check=False).returncode):
            verifiers += ('product_baselines.py',)
        if architecture[0]['version'] == 2:
            verifiers += ('product_authority.py',)
        from product_cpp_oracle import SUFFIXES
        if any(node['kind'] == 'function' and node['locator']['path'] ==
               'infrastructure/admin/knowledge/knowledge-checks.json' for node in architecture[0]['nodes']):
            verifiers += ('product_knowledge_record.py',)
        if any(node['kind'] == 'function' and node['locator']['path'].lower().endswith('.md')
               for node in architecture[0]['nodes']):
            verifiers += ('product_documentation.py',)
        if any(PurePosixPath(node['locator']['path']).suffix.lower() in SUFFIXES
               for node in architecture[0]['nodes'] if node['kind'] == 'function'):
            verifiers += ('product_cpp_oracle.py',)
    if 'tests' in plan:
        from product_structured_oracle import PROFILE as STRUCTURED
        verifiers += TEST_VERIFIERS
        if plan.get('version') == 4:
            # Legacy packages predate both modules. A partial pair is never valid.
            helpers = ('product_verifier.py', 'trusted_checker_errors.py')
            if historical_verifiers:
                paths = ['infrastructure/deploy/tools/' + name for name in helpers]
                from package_runtime import read_pin
                if read_pin(repo, revision) is not None:
                    def member(path):
                        return read_package(path, cli.MAX_FILE)
                else:
                    def member(path):
                        result = cli.git(repo, 'show', revision + ':' + path, check=False)
                        return None if result.returncode else result.stdout
                reader = member('infrastructure/deploy/tools/product_plan.py')
                present = [member(path) is not None for path in paths]
                if not reader or any(present) != all(present) or (
                        b'product_verifier.py' in reader) != all(present):
                    raise ValueError('Inconsistent successor checker inventory')
                if not all(present):
                    helpers = ()
            verifiers += helpers
        composition = 'infrastructure/deploy/tools/agent_composition.py'
        # The historical package or tracked Git snapshot selects its verifier set.
        if (not historical_verifiers or read_package(composition, cli.MAX_FILE) is not None
                or not cli.git(repo, 'cat-file', '-e', revision + ':' + composition, check=False).returncode):
            verifiers += ('agent_composition.py',)
        if any(test['efficacy'].get('profile') == STRUCTURED for test in plan['tests']):
            verifiers += ('product_structured_oracle.py',)
    for filename in verifiers:
        path = 'infrastructure/deploy/tools/' + filename
        bind_verifier(path)
    for filename in ADMIN_VERIFIERS:
        bind_verifier('infrastructure/admin/tools/' + filename)
    return hashes, prepared, architecture


def _decision_inputs(plan, saved, working):
    identifier_set = decision_ids(plan['decisions'])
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
    scope, _ = _inspect_scope(plan, rows, edges)
    return scope


def _inspect_scope(plan, rows, edges):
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
    graph.validate_dependencies(nodes, projected, planned=kinds)
    features = set(plan['features'])
    # Preserve the actual graph IDs along each path. Two nodes can cite the
    # same journal entry yet only one may specify a feature in this plan.
    approved = {}
    for feature in features:
        owners = {target for relation, source, target in projected if relation == 'belongs-to' and source == feature}
        if kinds.get(feature) != 'feature' or owners != {plan['product']}:
            raise ValueError(f'{feature}: a planned feature must belong to this product')
        requirements = {source: nodes[source]['payload']['entry'] for relation, source, target in projected
                        if relation == 'specifies' and target == feature and source in nodes
                        and nodes[source]['payload']['entry'] in plan['requirements']}
        if not requirements:
            raise ValueError(f'{feature}: link an approved planned requirement to each changed feature')
        approved.update(requirements)
    if set(plan['requirements']) - set(approved.values()):
        raise ValueError('Link each planned requirement through specifies to a planned feature')
    # A split W4 plan uses _scope directly. Its topology is also compared to
    # the approved model and exact contract pairs by _architecture_inputs.
    pairs = _architecture_pairs(plan['architecture']['topology']) if 'architecture' in plan else None
    linked_entries = {}
    for model in plan['models']:
        key = model['obligation']
        checked = {contract for relation, contract, obligation in projected
                   if relation == 'checked-by' and obligation in nodes
                   and nodes[obligation]['payload']['entry'] == key}
        linked = {approved[requirement] for relation, requirement, contract in projected
                  if relation == 'defines' and requirement in approved and contract in checked
                  and contract in nodes and nodes[contract]['payload']['path'] == model['contract']}
        if not linked or pairs is not None and pairs.get(key) not in linked:
            raise ValueError(f'{key}: link the approved observable and obligation to a planned feature')
        linked_entries[key] = linked

    # Include the changed endpoints and the affected consumers from the
    # architecture's transitive impact traversal. Product siblings are independent.
    downstream = affected_features(nodes, edges, features)
    identifiers = features | {key for key, _ in declared['nodes']}
    identifiers.update(item for _, source, target in changes for item in (source, target))
    identifiers.update(item['feature'] for item in downstream)
    identifiers.discard(plan['product'])
    # A new release can be the first one inside a declared consumer range.
    # Include nonmatching declarations too, even when no uses edge exists yet.
    published = {target for rel, source, target in declared['edges']
                 if rel == 'provides' and source in features}
    if published:
        predecessors = {source: nodes[target]['payload']['key']
                        for rel, source, target in projected
                        if rel == 'supersedes' and source in published and target in nodes}
        keys = {nodes[n]['payload']['key'] if n in nodes else predecessors.get(n) for n in published}
        identifiers.update(source for rel, source, target in existing
                           if rel == 'from-provider' and target == plan['product']
                           and (None in keys or nodes[source]['payload']['key'] in keys))
    for relation, source, target in sorted(existing):
        if (source in features and relation in USES | {'provides', 'requires', 'allows'}
                or target in features and relation == 'specifies'):
            identifiers.update((source, target))
    traced = identifiers.copy()
    for relation in ('defines', 'checked-by', 'exercised-via', 'delegates-to', 'supersedes'):
        traced.update(target for rel, source, target in existing if rel == relation and source in traced)
    relevant = {key for key in existing if (key[1] in traced or key[2] in traced)
                and key[0] not in {'changed', 'introduces'}}
    traced.update(item for _, source, target in relevant for item in (source, target))
    traced.add(plan['product'])
    digest = sha({'nodes': {key: nodes.get(key) for key in traced}, 'edges': sorted(relevant),
                  'routes': downstream})
    return (digest, nodes[plan['product']]['payload']['repository']), linked_entries


def _fingerprint(repo, pid, store, plan, rows, edges, revision, product_commit, *, check_impact,
                 historical_requirements_commit=None, historical_verifiers=False, historical_authority=None,
                 scoped_manifest=False):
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
    historical = store.native.graph_snapshot(pointer)
    if plan['version'] >= 3:
        from federated_graph_sources import workflow_rows
        historical = workflow_rows(repo,pid,revision,pointer,*historical)
        if check_impact:
            rows,edges = workflow_rows(repo,pid,current,cli.git_pin(repo,pid,current),rows,edges)
    (historical_scope, repository), linked = _inspect_scope(plan, *historical)
    if check_impact and _scope(plan, rows, edges) != (historical_scope, repository):
        raise ValueError('The scoped dependency graph changed after the plan snapshot; save and replan')
    approval = {}
    pin = historical_requirements_commit
    active_pin = None
    provenance = historical_authority
    primary_selected = False
    if provenance is not None:
        raise ValueError('Unverified primary-model authority cannot establish a plan')
    if check_impact and plan['version'] >= 3:
        from product_baselines import resolve
        approval = resolve(repo,pid,plan,current,store,rows,edges)
        scoped_manifest = True
        active_pin = approval.get('commit')
        assignment = approval.get('primaryAssignments', {}).get(plan['product'])
        if assignment is not None:
            raise ValueError('Primary-model authority is unavailable until its user message and task scope '
                             'are verified without overriding existing owner constraints')
        elif provenance is not None:
            raise ValueError('The plan primary-model authority is no longer configured')
        if active_pin is None and approval.get('mode') != 'signed':
            raise ValueError(f'Run workspace.py --project {pid} workflow-readiness and request signed owner review')
        if not historical_verifiers:
            # v3 receipts bind the consent-bearing revision; the rest of this
            # function still verifies active_pin independently.
            pin = revision if primary_selected or approval.get('version') == 3 else active_pin
    if provenance is not None:
        from product_authority import ASSIGNMENT
        if (not isinstance(provenance, dict) or provenance.keys() != {'mode', 'assignment'}
                or provenance['mode'] != 'primary-model' or not isinstance(provenance['assignment'], str)
                or not ASSIGNMENT.fullmatch(provenance['assignment']) or pin is None):
            raise ValueError('Invalid primary-model authority in product plan receipt')
    with snapshot_members(repo, revision, pid) as read_package:
        hashes, prepared, architecture = _file_inputs(
            repo, pid, plan, revision, read_package, minimum_architecture_version=2 if check_impact else 1,
            pin_requirements=pin is not None, local_product=product_identity.is_local(repository),
            historical_verifiers=historical_verifiers, scoped_manifest=scoped_manifest)
    for obligation, approved, _ in prepared:
        if approved['requirement'] not in linked[obligation]:
            raise ValueError(f'{obligation}: the graph does not link the approved contract requirement')
    if pin is not None:
        _verify_pinned_inputs(repo, pid, revision, pin, plan, hashes, current=current if check_impact else None,
                              scoped_manifest=historical_verifiers or scoped_manifest, primary=provenance is not None)
    if active_pin is not None and active_pin != pin:
        _verify_pinned_inputs(repo, pid, revision, active_pin, plan, hashes, current=current, scoped_manifest=True,
                              ancestor_of=current, primary=primary_selected)
    if approval.get('mode') == 'signed':
        prefix = project_relative(pid) + '/'
        entries = tools()[1].load_entries(repo, pid, cli.blob(repo, revision, prefix + REQUIREMENTS))
        approved = {name.removeprefix(prefix) for name in _approval_paths(prefix, plan, entries)
                    if name.startswith(prefix + 'knowledge/')}
        verify_signed(repo, pid, revision, required=approved)
    decisions = _decision_inputs(plan, store.native.snapshot(pointer), store.native.working_snapshot())
    inputs = {'files': hashes, 'decisions': decisions}
    if pin is not None:
        inputs['requirementsCommit'] = pin
    if provenance is not None:
        inputs['authority'] = provenance
    # Only the validated stable consent fields (level/floor/epoch/stable grant)
    # enter the receipt; unrelated journal saves leave this map unchanged.
    if approval.get('version') == 3:
        inputs['consent'] = approval['consent']
    # Historical replay only: equality of a saved receipt is checked against the
    # committed journal head, never against live admission (check_impact=True).
    if historical_verifiers and not check_impact and plan['version'] == 4 and pin == revision:
        name = project_relative(pid) + '/' + DIRECTORY + '/' + plan['id'] + '.receipt.json'
        if cli.git(repo, 'ls-tree', '-z', current, '--', name).stdout:
            saved = graph.parse(cli.blob(repo, current, name))
            if 'consent' in saved['inputs']:
                if (saved['version'] != 1 or saved['product'] != plan['product']
                        or saved['id'] != plan['id']
                        or saved['productCommit'] != product_commit
                        or saved['journalCommit'] != revision
                        or saved['planSha256'] != graph.digest(raw)
                        or saved['inputs']['requirementsCommit'] != revision):
                    raise ValueError('historical consent receipt does not match the replayed plan')
                consent = saved['inputs']['consent']
                if not isinstance(consent, dict) or set(consent) != {'level', 'floor', 'epoch', 'grant'}:
                    raise ValueError('malformed historical consent')
                level, floor, epoch, grant = consent['level'], consent['floor'], consent['epoch'], consent['grant']
                for value in (level, floor, epoch):
                    if not isinstance(value, int) or isinstance(value, bool):
                        raise ValueError('malformed historical consent')
                if not 1 <= floor <= level <= 3 or epoch < 1:
                    raise ValueError('malformed historical consent')
                if not isinstance(grant, str) or not SHA256.fullmatch(grant):
                    raise ValueError('malformed historical consent')
                inputs['consent'] = {'level': level, 'floor': floor, 'epoch': epoch, 'grant': grant}
    return {
        'version': 1, 'id': plan['id'], 'product': plan['product'], 'productCommit': product_commit,
        'journalCommit': revision, 'doltRevision': pointer, 'planSha256': graph.digest(raw),
        'impactSha256': historical_scope, 'inputs': inputs,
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


def _check(repo, pid, store, plan, receipt, rows, edges, product_commit, *, check_impact, session_hash=None):
    if isinstance(receipt.get('inputs'), dict) and 'primaryModel' in receipt['inputs']:
        import os
        import cycle_supervisor
        import primary_model_plan
        session_hash = session_hash or cycle_supervisor._session(os.environ.get('AGPK_CHAT_ID'))
        if not session_hash:
            raise ValueError('Use the current chat to check its primary-model W4 plan')
        context = primary_model_plan._context(repo, pid, receipt, session_hash)
        head = cycle_supervisor._git(context['checkout'], 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
        if head == product_commit:
            return primary_model_plan.check_scope(repo, pid, plan, receipt, product_commit, session_hash=session_hash)
        return primary_model_plan.check_historical(repo, pid, store, plan, receipt, product_commit, session_hash=session_hash)
    fields, source, architecture = _fingerprint(repo, pid, store, plan, rows, edges, receipt['journalCommit'],
                                                product_commit, check_impact=check_impact,
                                                historical_requirements_commit=receipt['inputs'].get('requirementsCommit'),
                                                historical_verifiers=True,
                                                historical_authority=receipt['inputs'].get('authority'))
    if architecture is not None:
        product_architecture.validate_receipt(*architecture, receipt.get('architecture'))
        verify_test_proofs(plan.get('tests', []), plan['architecture']['topology'], architecture[0], receipt)
    elif 'architecture' in receipt:
        raise ValueError('An unexpected Lean architecture receipt was supplied')
    if fields != {key: value for key, value in receipt.items() if key not in {'checks', 'architecture', 'testProofs'}}:
        raise ValueError('Product plan receipt does not match its checked inputs and Git/Dolt snapshot')
    return source


def check_scope(repo, pid, store, plan, receipt, rows, edges, product_commit, *, check_impact=True, session_hash=None):
    """Check an already sealed receipt's scoped inputs without invoking the solver."""
    # Consent-bearing receipts always re-run impact checks, even post-commit.
    if 'consent' in receipt.get('inputs', {}):
        check_impact = True
    _check(repo, pid, store, plan, receipt, rows, edges, product_commit, check_impact=check_impact, session_hash=session_hash)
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
               replay_proof=True, successor=None):
    """Revalidate pinned evidence and optionally replay the SMT proof and counterexample."""
    if successor is not None and (record is None or not replay_proof or not check_impact):
        raise ValueError('Successor comparison requires complete W4 replay')
    source = prepare_replay(repo, pid, store, plan, receipt, rows, edges, product_commit,
                            record=record, check_impact=check_impact)
    if replay_proof:
        prove_replay(repo, source, receipt['checks'])
    if successor is not None:
        # A certificate is inert unless selected by the protected operator.
        # The comparison never grants admission or modifies the original receipt.
        from product_verifier import qualified_successor
        qualified_successor(repo, pid, plan, receipt, record, successor)
    return receipt

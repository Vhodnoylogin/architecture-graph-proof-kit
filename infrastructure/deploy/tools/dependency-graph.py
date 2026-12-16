"""Edit, inspect and check the active project's versioned dependency graph."""
import argparse
from contextlib import closing
from functools import partial
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import dependency_graph as graph
import product_identity
from dolt_project import POINTER, ProjectStore, checkpoint, direct
from dolt_session import DoltSession
from layout import project_path, project_relative
from package_runtime import snapshot_members
from save_lock import SaveLock

REPO = Path(__file__).resolve().parents[3]
MAX_FILE = 1024 * 1024
NODE_SQL = 'INSERT INTO dependency_nodes (id, kind, payload) VALUES (?, ?, ?)'
EDGE_SQL = 'INSERT INTO dependency_edges (relation, source_id, target_id) VALUES (?, ?, ?)'
VERIFIER_FILES = (
    'deploy/tools/dependency-graph.py', 'deploy/tools/dependency_graph.py', 'deploy/tools/contract_correspondence.py',
    'deploy/tools/formal_runtime.py', 'deploy/tools/formal_solver.py', 'deploy/tools/formal-requirements.txt',
    'deploy/tools/optional_runtime.py',
    'deploy/tools/python_contract.py', 'deploy/tools/dolt_native.py', 'deploy/tools/dolt_project.py',
    'deploy/tools/dolt_runtime.py', 'deploy/tools/dolt-lock.json', 'deploy/tools/layout.py',
    'deploy/tools/dolt_projection.py', 'deploy/tools/storage_io.py', 'deploy/tools/save_lock.py',
    'deploy/tools/package_runtime.py', 'admin/tools/requirements_graph.py', 'admin/tools/knowledge_freshness.py',
)


def git(repo, *args, check=True):
    return subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo), *args],
                          capture_output=True, check=check, timeout=15,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def active_project(repo):
    branch = git(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD').stdout.decode('utf-8').strip()
    if not branch.startswith('projects/'):
        raise ValueError('Open the active projects/<id> branch')
    identifier = branch.split('/', 1)[1]
    config = repo.parent / 'local/paths.json'
    settings = graph.parse(config.read_text(encoding='utf-8-sig')) if config.is_file() else {}
    if not isinstance(settings, dict) or settings.get('projectId') not in (None, '', identifier):
        raise ValueError('Active branch and local project settings disagree')
    if not direct(project_path(repo, identifier)):
        raise ValueError('This graph requires the active project to use direct Dolt')
    return identifier, settings


def bounded_file(path):
    with path.open('rb') as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError('Dependency graph input exceeds 1 MiB')
    return data


def edit_rows(con, before_nodes, before_edges, after_nodes, after_edges):
    old_edges = {graph.edge_key(edge) for edge in before_edges}
    new_edges = {graph.edge_key(edge) for edge in after_edges}
    old_nodes = {row['id']: row for row in before_nodes}
    new_nodes = {row['id']: row for row in after_nodes}
    for key in sorted(old_edges - new_edges):
        con.execute('DELETE FROM dependency_edges WHERE relation=? AND source_id=? AND target_id=?', key)
    for identifier in sorted(old_nodes.keys() - new_nodes.keys()):
        con.execute('DELETE FROM dependency_nodes WHERE id=?', (identifier,))
    for identifier, row in new_nodes.items():
        if identifier not in old_nodes:
            con.execute(NODE_SQL, (identifier, row['kind'], row['payload']))
        elif row != old_nodes[identifier]:
            con.execute('UPDATE dependency_nodes SET kind=?, payload=? WHERE id=?',
                        (row['kind'], row['payload'], identifier))
    for key in sorted(new_edges - old_edges):
        con.execute(EDGE_SQL, key)


def apply(store, edit, *, imported=False, validate_edit=None, already_applied=None):
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        nodes, edges = store.native.graph_snapshot()
        if already_applied and already_applied(nodes, edges):
            return {'status': 'unchanged'}
        if imported:
            seen = graph.validate(nodes, edges)
            product, capability = edit['nodes']
            existing = seen.get(product['id'])
            if existing:
                if (existing['kind'] != 'product'
                        or existing['payload']['repository'] != product['payload']['repository']):
                    raise ValueError(f'{product["id"]}: existing product belongs to a different repository')
                edit = {**edit, 'nodes': [capability]}
        after_nodes, after_edges = graph.patch(nodes, edges, edit)
        if validate_edit:
            validate_edit(nodes, edges, after_nodes, after_edges)
        if {(row['id'], row['kind'], row['payload']) for row in nodes} == {
                (row['id'], row['kind'], row['payload']) for row in after_nodes
        } and {graph.edge_key(edge) for edge in edges} == {graph.edge_key(edge) for edge in after_edges}:
            return {'status': 'unchanged'}
        store.enable_dependency_graph()
        with closing(DoltSession(store, under_save_lock=True)) as con, con:
            edit_rows(con, nodes, edges, after_nodes, after_edges)
    return {'status': 'working', 'nodes': len(after_nodes), 'edges': len(after_edges)}


def commit_sha(repo, name):
    if name != 'HEAD' and not graph.COMMIT.fullmatch(name):
        raise ValueError('Use HEAD or a full Git commit SHA')
    return git(repo, 'rev-parse', '--verify', name + '^{commit}').stdout.decode('ascii').strip()


def git_pin(repo, pid, sha):
    return checkpoint(blob(repo, sha, f'{project_relative(pid)}/{POINTER}').decode('utf-8'))


def blob(repo, revision, name):
    entry = git(repo, 'ls-tree', '-z', revision, '--', name).stdout
    match = re.fullmatch(rb'100(?:644|755) blob ([a-f0-9]+)\t' + re.escape(name.encode()) + rb'\0', entry)
    if not match:
        raise ValueError(f'Missing or non-regular Git input: {name} (Git snapshot {revision})')
    oid = match[1].decode('ascii')
    if int(git(repo, 'cat-file', '-s', oid).stdout) > MAX_FILE:
        raise ValueError(f'Git input exceeds 1 MiB: {name}')
    return git(repo, 'cat-file', 'blob', oid).stdout


def snapshot_input(repo, revision, name, read_package):
    """Resolve a package member or a regular Git file from the same snapshot."""
    packaged = read_package(name, MAX_FILE)
    return blob(repo, revision, name) if packaged is None else packaged


def check_working_input(repo, name, approved):
    path = repo.resolve() / name
    if path.resolve() != path or not path.is_file() or bounded_file(path) != approved:
        raise ValueError(f'Check out the requested verifier version before replaying: {name}')


def one(items, description):
    if len(items) != 1:
        raise ValueError(f'Expected exactly one {description} in the selected verification path')
    return items[0]


def trace(nodes, edges, identifier):
    obligation = nodes.get(identifier)
    if not obligation or obligation['kind'] != 'obligation':
        raise ValueError('Select a graph obligation ID')
    contract = one(graph.links(edges, identifier, 'checked-by', incoming=True), 'observable contract')
    requirement = one(graph.links(edges, contract, 'defines', incoming=True), 'owning requirement')
    features = graph.links(edges, requirement, 'specifies')
    interfaces = graph.links(edges, contract, 'exercised-via')
    locations = []
    for interface in interfaces:
        product = one(graph.links(edges, interface, 'belongs-to'), 'product for interface')
        symbols = graph.links(edges, interface, 'delegates-to')
        locations.append({'id': interface, 'repository': nodes[product]['payload']['repository'],
                          **nodes[interface]['payload'],
                          'symbols': [{'id': symbol, **nodes[symbol]['payload']} for symbol in symbols]})
    return {'requirement': nodes[requirement], 'contract': nodes[contract], 'obligation': obligation,
            'features': features, 'interfaces': locations,
            'capabilities': [nodes[key] for key in sorted({
                target for feature in features for role in ('test', 'runtime', 'build', 'operations')
                for target in graph.links(edges, feature, 'uses-' + role)
            })],
            'evidence': [nodes[key] for key in graph.links(edges, identifier, 'supports', incoming=True)]}


def reviewed_inputs(repo, pid, current, approval, mapped):
    if not graph.COMMIT.fullmatch(approval) or approval == current:
        raise ValueError('Select a separate, previously reviewed Git commit for --approval')
    if git(repo, 'merge-base', '--is-ancestor', approval, current, check=False).returncode:
        raise ValueError('The selected approval must be in the history of the candidate')
    if not mapped['features'] or not mapped['interfaces'] or any(not row['symbols'] for row in mapped['interfaces']):
        raise ValueError('Trace the requirement to a feature and the observable contract to public interfaces and source symbols')
    project = project_relative(pid)
    admin = repo / 'infrastructure/admin/tools'
    sys.path.insert(0, str(admin))
    import requirements_graph

    manifest = project + '/knowledge/requirements.json'
    requirement_id = mapped['requirement']['payload']['entry']
    obligation_id = mapped['obligation']['payload']['entry']
    approved_entries = requirements_graph.load_entries(repo, pid, blob(repo, approval, manifest))
    current_entries = requirements_graph.load_entries(repo, pid, blob(repo, current, manifest))
    closures = []
    for entries in (approved_entries, current_entries):
        if (entries.get(requirement_id, {}).get('kind') != 'requirement'
                or entries.get(obligation_id, {}).get('kind') != 'obligation'):
            raise ValueError('Graph must bind to a requirement and obligation in the owning manifest')
        frontier, reached = [obligation_id], set()
        while frontier:
            key = frontier.pop()
            if key not in reached:
                reached.add(key)
                frontier.extend(entries[key]['dependsOn'])
        if requirement_id not in reached:
            raise ValueError('The manifest obligation does not trace to the graph requirement')
        closures.append(reached)
    if closures[0] != closures[1]:
        raise ValueError('The obligation premises changed since approval')
    inputs = {}
    paths = set()
    for key in closures[0]:
        if approved_entries[key] != current_entries[key]:
            raise ValueError(f'{key}: the current manifest entry needs renewed approval')
        paths.add(approved_entries[key]['document'])
        paths.update(approved_entries[key]['sources'])
    with (snapshot_members(repo, approval, pid) as read_approval,
          snapshot_members(repo, current, pid) as read_current):
        for name in sorted(paths):
            raw = snapshot_input(repo, approval, name, read_approval)
            if raw != snapshot_input(repo, current, name, read_current):
                raise ValueError(f'The approved statement changed: {name}')
            inputs[name] = graph.digest(raw)
    inputs[manifest + '#closure'] = graph.digest(graph.compact(
        {key: approved_entries[key] for key in closures[0]}).encode('utf-8'))
    contract = project + '/' + mapped['contract']['payload']['path']
    approved = blob(repo, approval, contract)
    if approved != blob(repo, current, contract):
        raise ValueError('The observable contract changed since the chosen approval')
    inputs[contract] = graph.digest(approved)
    data = graph.parse(approved)
    fields = {'version', 'requirement', 'obligation', 'observable', 'entrypoints',
              'assumptions', 'approved', 'witness'}
    entrypoints = [{'repository': row['repository'], 'locator': row['locator']} for row in mapped['interfaces']]
    if (not isinstance(data, dict) or data.keys() != fields or type(data.get('version')) is not int
            or data['version'] != 1 or data['requirement'] != requirement_id or data['obligation'] != obligation_id
            or any(not isinstance(data[key], str) or not data[key].strip() for key in
                   ('observable', 'approved', 'witness')) or not isinstance(data['assumptions'], str)
            or not isinstance(data['entrypoints'], list)
            or sorted(map(graph.compact, data['entrypoints'])) != sorted(map(graph.compact, entrypoints))):
        raise ValueError('Approved observable contract differs from the requirement, obligation or public entrypoints')
    return data, inputs


def verify_implementation(repo, product_checkout, mapped, approved, candidate, mode):
    from contract_correspondence import compare
    import python_contract

    interface = one(mapped['interfaces'], 'public interface for Python refinement')
    match = re.fullmatch(
        r'(src/main/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.py):([A-Za-z_][A-Za-z0-9_]*)', interface['locator'])
    if not match or not any(symbol['locator'] == interface['locator'] for symbol in interface['symbols']):
        raise ValueError('Python refinement needs a src/main/<file>.py:function locator and its exact source symbol')
    root = product_checkout.resolve()
    top = Path(git(root, 'rev-parse', '--show-toplevel').stdout.decode('utf-8').strip()).resolve()
    if root != top:
        raise ValueError('The selected product checkout or origin differs from the approved entrypoint')
    if product_identity.is_local(interface['repository']):
        product_identity.verify_local_origin(interface['repository'], repo, root, partial(git, root))
    else:
        origin = git(root, 'remote', 'get-url', 'origin').stdout.decode('utf-8').strip()
        if origin.removesuffix('.git') != interface['repository'].removesuffix('.git'):
            raise ValueError('The selected product checkout or origin differs from the approved entrypoint')
    source = blob(root, commit_sha(root, interface['commit']), match[1])
    implemented = python_contract.output_relation(source, match[2], approved['assumptions'])
    result = compare(repo, approved['assumptions'], candidate, implemented, approved['witness'], mode=mode)
    status = {'covers': 'proved', 'weaker': 'counterexample'}.get(result['status'], result['status'])
    return {'status': status, 'scope': 'standalone Python function with built-in integer inputs',
            'sourceSha256': graph.digest(source),
            'translatorSha256': graph.digest(Path(python_contract.__file__).read_bytes()), 'entailment': result}


def verify(repo, store, settings, identifier, revision, approval, product_checkout=None, local_dolt=None):
    from contract_correspondence import compare

    current = commit_sha(repo, revision)
    if local_dolt is None:
        pin = git_pin(repo, store.pid, current)
    else:
        pin = store.native.head() if local_dolt == 'local' else local_dolt
        if not store.native.contains(pin):
            raise ValueError('The local verification revision must belong to the active project history')
    rows, edges = store.native.graph_snapshot(pin)
    mapped = trace(graph.validate(rows, edges), edges, identifier)
    verifiers = VERIFIER_FILES
    if any(product_identity.is_local(interface['repository']) for interface in mapped['interfaces']):
        verifiers += ('deploy/tools/product_identity.py',)
    tool_hashes = {}
    with snapshot_members(repo, current, store.pid) as read_package:
        for path in verifiers:
            path = f'infrastructure/{path}'
            approved_tool = snapshot_input(repo, current, path, read_package)
            check_working_input(repo, path, approved_tool)
            tool_hashes[path] = graph.digest(approved_tool)
    candidate_name = mapped['obligation']['payload'].get('candidate')
    if candidate_name is None:
        raise ValueError('This obligation has no formal candidate; use its recorded test or observation evidence')
    approved, input_hashes = reviewed_inputs(repo, store.pid, current, approval, mapped)
    candidate = project_relative(store.pid) + '/' + candidate_name
    source = blob(repo, current, candidate)
    input_hashes[candidate] = graph.digest(source)
    mode = os.environ.get('AI_FORMAL_VERIFICATION', settings.get('formalVerification', 'auto'))
    statement = source.decode('utf-8')
    result = compare(repo, approved['assumptions'], approved['approved'], statement, approved['witness'], mode=mode)
    implementation = {'status': 'not-checked'}
    if result['status'] == 'covers' and product_checkout is not None:
        implementation = verify_implementation(repo, product_checkout, mapped, approved, statement, mode)
    return {'version': 1, 'project': store.pid, 'git': current, 'dolt': pin, 'approval': approval,
            'snapshotSource': 'git-pin' if local_dolt is None else 'explicit-local',
            'obligation': identifier, 'approvedObservable': approved['observable'],
            'verifierInputDigests': tool_hashes,
            'trace': mapped, 'gitInputDigests': input_hashes, 'goalCoverage': result,
            'implementationCorrespondence': implementation}


def review_evidence(repo, store, matrix, revision, backend):
    from evidence_projection import project
    from metta_evidence import BackendUnavailable, evaluate
    from optional_runtime import configured, run_worker

    if not graph.KNOWLEDGE.fullmatch(matrix) or not matrix.endswith('.json'):
        raise ValueError('Select a committed JSON matrix under the active project knowledge directory')
    current = commit_sha(repo, revision)
    prefix = project_relative(store.pid) + '/'

    def read_blob(name):
        return blob(repo, current, prefix + name)

    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        pin = git_pin(repo, store.pid, current)
        rows, edges = store.native.graph_snapshot(pin)
    packet, projection = project(graph.validate(rows, edges), edges, read_blob(matrix), read_blob)
    canonical = evaluate(packet)
    tool_dir = Path(__file__).resolve().parent
    tools = ('dependency-graph.py', 'dependency_graph.py', 'evidence_projection.py', 'metta_evidence.py',
             'optional_runtime.py', 'hyperon-requirements.txt')
    report = {'version': 1, 'purpose': 'triage-only', 'project': store.pid, 'git': current, 'dolt': pin,
              'matrix': matrix, 'projection': projection, 'result': canonical,
              'tools': {name: graph.digest((tool_dir / name).read_bytes()) for name in tools}}
    if backend == 'python':
        return {**report, 'metta': {'status': 'not-requested'}}, 0
    binding = configured('hyperon')
    if binding is None:
        detail = 'Configure the pinned Hyperon runtime to compare this result'
    else:
        try:
            evaluate(packet, backend='metta', runner=partial(run_worker, runtime=binding))
        except BackendUnavailable as error:
            detail = str(error)
        else:
            return {**report, 'metta': {'status': 'agrees', 'runtime': binding.platform}}, 0
    return {**report, 'metta': {'status': 'unavailable', 'detail': detail}}, 3 if backend == 'compare' else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('show')
    commands.add_parser('apply').add_argument('file', type=Path)
    commands.add_parser('impact').add_argument('id')
    commands.add_parser('trace').add_argument('id')
    for name in ('export-capability', 'export-uses'):
        export = commands.add_parser(name)
        export.add_argument('id')
        export.add_argument('--commit', default='HEAD')
    portfolio = commands.add_parser('portfolio-impact')
    portfolio.add_argument('provider', type=Path)
    portfolio.add_argument('consumers', type=Path, nargs='+')
    selected = commands.add_parser('import-capability')
    selected.add_argument('file', type=Path)
    selected.add_argument('--sha256', required=True)
    selected.add_argument('--product', required=True)
    selected.add_argument('--capability', required=True)
    selected = commands.add_parser('verify')
    selected.add_argument('id')
    selected.add_argument('--commit', default='HEAD')
    selected.add_argument('--approval', required=True)
    scope = selected.add_mutually_exclusive_group(required=True)
    scope.add_argument('--product-checkout', type=Path)
    scope.add_argument('--goal-only', action='store_true')
    selected.add_argument('--dolt', help='explicit local Dolt revision, or local for the current Dolt head')
    review = commands.add_parser('review-evidence')
    review.add_argument('matrix', help='project-relative committed knowledge/*.json file')
    review.add_argument('--commit', default='HEAD')
    review.add_argument('--backend', choices=('python', 'auto', 'compare'), default='auto')
    args = parser.parse_args(argv)
    try:
        if args.command == 'portfolio-impact':
            result = graph.portfolio_impact(bounded_file(args.provider), map(bounded_file, args.consumers))
            print(json.dumps(result, ensure_ascii=True, sort_keys=True))
            return 0
        pid, settings = active_project(REPO)
        store = ProjectStore(REPO, pid)
        if args.command == 'review-evidence':
            result, code = review_evidence(REPO, store, args.matrix, args.commit, args.backend)
            print(json.dumps(result, ensure_ascii=True, sort_keys=True))
            return code
        if args.command == 'apply':
            edit = graph.parse(bounded_file(args.file))
            if isinstance(edit, dict) and isinstance(edit.get('nodes'), list) and any(
                    isinstance(node, dict) and node.get('kind') in ('change', 'adoption') for node in edit['nodes']):
                raise ValueError('Register development changes and adoptions with product-development.py finish')
            result = apply(store, edit)
        elif args.command == 'import-capability':
            edit = graph.imported(bounded_file(args.file), args.sha256, args.product, args.capability)
            result = apply(store, edit, imported=True)
        elif args.command == 'verify':
            with SaveLock(store.local / 'save.lock', report=False):
                store.require_readable()
                result = verify(REPO, store, settings, args.id, args.commit, args.approval,
                                args.product_checkout, args.dolt)
            print(json.dumps(result, ensure_ascii=True, sort_keys=True))
            passed = result['goalCoverage']['status'] == 'covers' and (
                args.product_checkout is None or result['implementationCorrespondence']['status'] == 'proved')
            return 0 if passed else 3
        else:
            with SaveLock(store.local / 'save.lock', report=False):
                store.require_readable()
                pin = None
                if args.command in ('export-capability', 'export-uses'):
                    pin = git_pin(REPO, pid, commit_sha(REPO, args.commit))
                rows, edges = store.native.graph_snapshot(pin)
            nodes = graph.validate(rows, edges)
            if args.command == 'export-capability':
                result = graph.exported(nodes, edges, args.id)
            elif args.command == 'export-uses':
                result = graph.export_uses(nodes, edges, args.id)
            elif args.command == 'impact':
                result = graph.impact(nodes, edges, args.id)
            elif args.command == 'trace':
                result = trace(nodes, edges, args.id)
            else:
                result = {'project': pid, 'nodes': list(nodes.values()), 'edges': edges}
        # ASCII makes an exported JSON packet portable through default Windows pipes.
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(',', ':')))
        return 0
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        message = 'The requested Git input is not available in this checkout' if isinstance(
            error, subprocess.CalledProcessError) else str(error)
        print(json.dumps({'status': 'error', 'detail': message}, ensure_ascii=True))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

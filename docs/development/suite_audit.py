"""Audit AGPK unittest IDs from a trusted release inventory and suite_probe traces."""
import ast
import collections
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TESTS = ROOT / 'infrastructure/admin/tools/tests'

# Review routing only. Coverage of an entire requirement does not follow.
ROUTES = {
    'remote-checkpoints': 'dolt_publication first_selection_publication package_save product_identity promote_base save_acknowledgement',
    'dependency-compatibility': 'dependency_compatibility projected_dependencies',
    'advisory-client-policy': 'adapters experimental_session_router language_policy product_bootstrap product_development product_local_git session_control supervisor_recovery',
    'chat-graph-observation': 'chat_activity chat_graph_result context context_delivery context_relevance cycle_supervisor discovery_recovery experimental_chat_history journal_assignment passive_telemetry search semantic_tags',
    'lead-model-ownership': 'agent_composition agent_plan_admission agent_review agent_workflow campaign_protocol decisions experimental_primary_operations experimental_split_plan experimental_task_graph experimental_w2_review local_agent_doctor_roles local_agents primary_model_plan product_plan requirement_analysis w2_w4_plan_routing',
    'project-scope': 'agent_runtime capabilities experimental_session_admission experimental_session_id_scope host_toolchains layout optional_runtime private_verifier_dispatch project_adapter project_adapter_response resource_manager session_copy_privacy',
    'recoverable-working-state': 'agent_jobs db_recovery dolt_attachment dolt_native dolt_subject experimental_checkpoint_intent experimental_checkpoint_lfs experimental_checkpoint_scheduler experimental_host_witness_backup experimental_row_merge_preview experimental_session_isolation_lfs experimental_session_merge federated_graph_store resume_after_fault save_recovery save_session_cleanup scoped_save session_drafts storage update_atomic upgrade_references upgrade_rehearsal workspace_lifecycle workspace_upgrade',
    'snapshot-provenance': 'dependency_graph dolt_dependency_graph dolt_projection experimental_source_view federated_graph_sources federated_graph_structure federated_graph_view graph_view_preview origin_handoff_contract origin_handoff_w4 product_source_graph publish_graph_metadata requirements_graph',
    'exact-verification-evidence': 'agent_lean attested_w4_decision blind_design boolean_design campaign_blind contract_correspondence contracts create_blind create_flow evidence_projection experimental_authority_collector experimental_host_witness experimental_w2_native experimental_w2_procedures experimental_w2_standard experimental_w2_task formal_bootstrap formal_solver formal_verify interval_design metta_evidence observed_order primary_w4_observation primary_w4_package_replay product_acceptance product_architecture product_authority product_candidate product_gate product_test_efficacy product_test_run product_validation release_verify unittest_evidence w2_authorization_recheck w2_native_pin w2_no_bytecode w2_registered_procedures',
}


def read(path):
    return json.loads(path.read_bytes())


def require(value, message):
    if not value:
        raise ValueError(message)


def methods(ids):
    nodes = {}
    for module in sorted({k.split('.')[0] for k in ids}):
        source = ast.parse((TESTS / (module + '.py')).read_bytes())
        for cls in source.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = '.'.join([module, cls.name, node.name])
                    if name in ids:
                        require(name not in nodes, name)
                        if ast.get_docstring(node) is not None:
                            node.body.pop(0)
                        nodes[name] = node
    require(nodes.keys() == ids, 'Missing or extra AST methods')
    return nodes


def collect(folder):
    manifest = read(folder / 'manifest.json')
    inventory = read(folder / 'discovery.json')
    require(manifest['passed'] and manifest['coverageExact'] and not manifest['skipped']
            and inventory['commit'] == manifest['commit'], 'Incomplete or mixed run')
    require(hashlib.sha256((folder / 'discovery.json').read_bytes()).hexdigest()
            == manifest['discoverySha256'], 'Inventory digest mismatch')
    rows = {}
    for run in manifest['runs']:
        shard = folder / Path(run['actual']).parent.name
        require(hashlib.sha256((shard / 'actual.json').read_bytes()).hexdigest()
                == run['actualSha256'], 'Result digest mismatch')
        success = read(shard / 'actual.json')['success']
        pairs = [json.loads(line) for line in (shard / 'actual.jsonl').read_bytes().splitlines()]
        require(collections.Counter(k for k, _ in pairs) == collections.Counter(success), shard)
        for key, row in pairs:
            require(key not in rows and row['lines'], key)
            rows[key] = row
    require(collections.Counter(rows.keys()) == collections.Counter(inventory['ids']), 'ID mismatch')
    require(len(rows) == len(inventory['ids']) == manifest['actualCount'], 'Unexpected ID count')
    return rows, inventory['commit']


def analyze(rows):
    ids = set(rows)
    nodes = methods(ids)
    routes = {'test_' + mod: 'agpk-' + req for req, names in ROUTES.items() for mod in names.split()}
    requirements = {n['id'] for n in read(ROOT / 'Graph/graph-snapshot.json')['nodes'] if n['kind'] == 'requirement'}
    require(set(routes.values()) <= requirements, 'Unknown review requirement')
    groups = collections.defaultdict(list)
    usage = collections.Counter()
    bodies = collections.defaultdict(list)
    masked = collections.defaultdict(list)
    output = {}
    links = collections.defaultdict(list)
    for case in read(ROOT / 'infrastructure/admin/knowledge/assertion-cases.json')['cases']:
        name = Path(case['test']).stem + '.' + case['method']
        require(name in ids and case['requirement'] in requirements, name)
        links[name].append([case['requirement'], case['feature'], case['id']])
    for key in sorted(ids):
        record = rows[key]
        mod = key.split('.')[0]
        lines = record['lines']
        node = nodes[key]
        inline = lines.get('admin/tools/tests/' + mod + '.py', [])
        require(any(node.lineno <= line <= node.end_lineno for line in inline), key)
        footprint = tuple(sorted((p, n) for p, numbers in lines.items()
                                 if not p.startswith('admin/tools/tests/') for n in numbers))
        if footprint:
            groups[footprint].append(key)
        usage.update(footprint)
        checks = sorted({n.func.attr for n in ast.walk(node) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Attribute) and n.func.attr.startswith('assert')})
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
        flags = []
        if any(isinstance(n.func, ast.Name) and n.func.id == 'all' for n in calls):
            flags.append('review-all')
        if not checks:
            flags.append('indirect')
        if not record['checks']:
            flags.append('outside-unittest-case')
        if not footprint:
            flags.append('no-in-process-target')
        for call in calls:
            fn = call.func
            if isinstance(fn, ast.Attribute) and fn.attr in ('assertTrue', 'assertFalse', 'assertEqual', 'assertIs'):
                args = call.args
                if args and (isinstance(args[0], ast.Constant) and fn.attr in ('assertTrue', 'assertFalse')
                             or len(args) >= 2 and fn.attr in ('assertEqual', 'assertIs')
                             and ast.dump(args[0]) == ast.dump(args[1])):
                    flags.append('inspect-constant-or-self')
        body = ast.Module(body=node.body, type_ignores=[])
        bodies[ast.dump(body)].append(key)
        for constant in ast.walk(body):
            if isinstance(constant, ast.Constant):
                constant.value = type(constant.value).__name__
        masked[ast.dump(body)].append(key)
        output[key] = dict(route=routes[mod], controls=links[key], line=node.lineno, direct=checks,
                           observed=sorted(record['checks']), flags=flags, lines=len(footprint),
                           exclusive=0, targets=sorted({p for p, _ in footprint}))
    overlaps = []
    for footprint, names in sorted(groups.items(), key=lambda e: e[1]):
        if len(names) > 1:
            overlaps.append(names)
        for name in names:
            output[name]['exclusive'] = sum(usage[line] == 1 for line in footprint)
    return dict(methods=output, sameLines=overlaps,
                sameBody=[g for g in bodies.values() if len(g) > 1],
                sameShape=[g for g in masked.values() if len(g) > 1])


def current(folder):
    """Review the measured cohort without altering the historical 1,245-case inventory."""
    rows, commit = collect(folder)
    for run in read(folder/'manifest.json')['runs']:
        shard = folder / Path(run['actual']).parent.name
        sealed = read(shard/'actual.json').get('traceReceipt')
        require(sealed == dict(commit=commit, digest=hashlib.sha256(
            (shard/'actual.jsonl').read_bytes()).hexdigest()), 'Changed line trace')
    subprocess.run(['git','diff','--quiet',commit,'--','infrastructure',
                    'docs/development/suite_probe.py'], cwd=ROOT, check=True)
    registry = [json.loads(line) for line in (HERE/'oracle-links.jsonl').read_bytes().splitlines()[:-1]]
    require(collections.Counter(r['test'] for r in registry) == collections.Counter(rows.keys()),
            'Line traces and assertion registry must cover the same test IDs')
    report = analyze(rows)
    summary = dict(commit=commit, methods=len(rows), sameLines=report['sameLines'],
                   exclusive=sum(bool(v['exclusive']) for v in report['methods'].values()),
                   outside=sorted(k for k,v in report['methods'].items() if not v['lines']))
    return summary


def main(folder, reference):
    rows, commit = collect(folder)
    require(len(rows) == 1245, 'Unexpected frozen population')
    require(sorted(rows) == sorted(read(reference)['ids']), 'Changed baseline inventory')
    subprocess.run(['git', 'diff', '--exit-code', commit, '--', 'infrastructure/admin/tools/tests'], cwd=ROOT, check=True)
    report = dict(commit=commit, baseline=read(reference)['commit'], **analyze(rows))
    for key, row in report.pop('methods').items():
        print(json.dumps(dict(id=key, **row), sort_keys=True, separators=(',', ':')))
    print(json.dumps(report, sort_keys=True, separators=(',', ':')))


if __name__ == '__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--current':
        print(json.dumps(current(Path(sys.argv[2])), indent=2))
    else:
        main(*map(Path, sys.argv[1:]))

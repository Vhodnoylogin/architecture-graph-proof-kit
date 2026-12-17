"""Run the local architecture release checks and qualify the exact tested package."""
import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import mkdtemp, NamedTemporaryFile
from time import monotonic
from zipfile import BadZipFile


REPO = Path(__file__).resolve().parents[3]
DEPLOY = Path('infrastructure/deploy/tools')
ADMIN = Path('infrastructure/admin/tools')
MODELS = Path('infrastructure/admin/knowledge/formal/unified-architecture')
DEFAULT_CHECKS = ('unit', 'selftest', 'formal', 'dolt', 'smt', 'tlc', 'package')
CHECK_NAMES = {'unit': 'unit', 'selftest': 'selftest', 'formal': 'formal', 'dolt': 'dolt-selftest',
               'smt': 'architecture-smt', 'tlc': 'architecture-tlc', 'package': 'package'}
TLC_SHA256 = '936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88'
# These are the independent acceptance obligations, not an inventory inferred
# from whichever steps a particular fixture happened to record.
CONTROL_COUNTS = {'suites': {'isolation_check': 10, 'inline_check': 7,
                              'session_route_check': 13, 'trace_check': 6, 'retained_check': 9},
                  'keyFaults': 2, 'runnerFailures': 3}
PACKAGE_CHECKS = {
    'reviewed-controls',
    'unittest-assertion-controls', 'package-update', 'packaged-genesis', 'recovery-off', 'recovery-auto', 'recovery-rollback',
    'installed-component-modules', 'identical-core-across-projects', 'enrolled-product-workflow',
    'workflow-3-native-lean', 'evidence-bound-cycle-native-lean', 'graph-view-native-lean',
    'advisory-workflow-native-lean', 'chat-graph-observation-native-lean', 'project-adapter-native-lean',
}
RELEASE_CHECKS = PACKAGE_CHECKS | {
    'candidate-build', 'embedded-save', 'journal-conversion', 'installed-package-metadata',
    'local-save', 'read-only-source',
}
UPGRADE_CHECKS = PACKAGE_CHECKS | {'rejected-package-provenance', 'local-save-and-original-draft'}
LOCAL_UPGRADE_TESTS = (
    'test_formal_bootstrap', 'test_projected_dependencies',
    'test_resume_after_fault', 'test_first_selection_publication', 'test_context_relevance',
    'test_passive_telemetry',
    'test_observed_order',
    'test_experimental_chat_history', 'test_experimental_session_router', 'test_primary_model_plan',
    'test_product_bootstrap', 'test_primary_w4_observation', 'test_w2_w4_plan_routing', 'test_agent_plan_admission',
    'test_product_gate', 'test_product_local_git',
    'test_experimental_w2_task', 'test_experimental_w2_review', 'test_w2_registered_procedures',
    'test_w2_authorization_recheck', 'test_supervisor_recovery', 'test_session_copy_privacy',
    'test_release_verify', 'test_host_toolchains', 'test_project_adapter', 'test_experimental_w2_native',
    'test_project_adapter_response', 'test_w2_native_pin', 'test_update_atomic',
    'test_upgrade_rehearsal', 'test_upgrade_references', 'test_workspace_upgrade', 'test_unittest_evidence', 'test_boolean_design', 'test_interval_design',
    'test_product_candidate', 'test_formal_verify', 'test_package_save', 'test_layout',
    'test_dependency_graph', 'test_product_development', 'test_evidence_projection', 'test_product_validation',
    'test_experimental_authority_collector',
    'test_federated_graph_sources', 'test_federated_graph_store', 'test_federated_graph_view',
    'test_federated_graph_structure',
    'test_chat_activity', 'test_chat_graph_result',
    'test_session_drafts', 'test_session_control', 'test_agent_workflow', 'test_local_agents',
    'test_agent_composition', 'test_agent_review', 'test_primary_w4_package_replay', 'test_private_verifier_dispatch',
    'test_agent_jobs',
    'test_product_source_graph', 'test_product_test_efficacy',
    'test_scoped_save', 'test_publish_graph_metadata', 'test_product_identity', 'test_graph_view_preview',
)

sys.path[:0] = [str(REPO / DEPLOY), str(REPO / ADMIN)]
from temporary_directory import TemporaryDirectory
import knowledge_freshness
from local_execution import require_local_execution as require_workstation
from package_runtime import package, require_license, validate_pin


def environment():
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('GIT_') and name not in {'DOLT_TEST_BINARY', 'METTA_PYTHON', 'PYTHONPATH'}}
    return dict(env, GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1', DOLT_DISABLE_EVENT_FLUSH='1',
                DOLT_DISABLE_VERSION_CHECKS='true', PIP_NO_INDEX='1', PYTHONIOENCODING='utf-8')


def prepare_git_config(env, logs):
    if os.name == 'nt':
        # Git opens the repository config before it sees core.longpaths passed in -c.
        config = logs / 'git.config'
        config.write_text('[core]\n\tlongpaths = true\n', encoding='ascii')
        env['GIT_CONFIG_GLOBAL'] = str(config)


def git(repo, env, *args, check=True):
    return subprocess.run(['git', '--no-replace-objects', '-C', str(repo), *args], env=env,
                          capture_output=True, check=check, timeout=30)


def snapshot(repo, commit, env):
    if not re.fullmatch(r'[a-f0-9]{40}', commit):
        raise ValueError('Provide the full lowercase SHA of the local verification commit')
    head = git(repo, env, 'rev-parse', '--verify', 'HEAD^{commit}').stdout.decode('ascii').strip()
    if head != commit:
        raise ValueError(f'Checkout HEAD is {head}, expected {commit}')
    entries = git(repo, env, 'ls-files', '-v', '-z').stdout.split(b'\0')
    if any(item[:1] == b'S' or item[:1].islower() for item in entries):
        raise ValueError('Use a checkout without skip-worktree or assume-unchanged paths')
    if git(repo, env, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none').stdout:
        raise ValueError('Use a clean checkout of the requested verification commit')
    # The existing selftests can choose this cached base when constructing a local release fixture.
    base = git(repo, env, 'rev-parse', '--verify', 'refs/remotes/origin/main^{commit}', check=False)
    return base.stdout.decode('ascii').strip() if base.returncode == 0 else None


def require_current_knowledge(repo):
    records = knowledge_freshness.read_manifest(
        knowledge_freshness.manifest_path(repo, 'architecture', common=True))['records']
    results = [knowledge_freshness.check(repo, 'architecture', name, records)
               for name in ('AI.md', 'infrastructure/admin/knowledge/architecture.md')]
    issues = [f'{item["path"]} ({item["status"]}): {", ".join(item["changed"])}'.rstrip(': ')
              for item in results if item['status'] != 'current']
    if issues:
        raise ValueError('Review required shared knowledge before qualification. ' + ' | '.join(issues))
    return results


def make_checks(args, logs):
    python = sys.executable
    discover = [str(args.smt_python or python), '-m', 'unittest', 'discover', '-s', str(ADMIN / 'tests'), '-v']
    commands = {
        'unit': discover,
        'selftest': [python, '-u', str(ADMIN / 'selftest.py')],
        'formal': [python, str(DEPLOY / 'formal-verify.py'), '--shared', '--commit', args.commit,
                   '--strict', '--mode', 'auto'],
        'dolt': [python, '-u', str(ADMIN / 'dolt_selftest.py')],
        'smt': None,
        'tlc': None,
        'package': None,
    }
    if args.smt_python:
        z3 = str(args.smt_python)
        commands['smt'] = [z3, str(MODELS / 'run-smt.py'), str(logs / 'smt')]
        commands['package'] = [python, '-u', str(ADMIN / 'package_selftest.py'), '--commit', args.commit,
                               '--z3-python', z3, '--result', str(logs / 'package.json')]
        if lean := getattr(args, 'lean_binding', None):
            commands['package'] += ['--lean-binding', str(lean)]
    if args.tlc_jar:
        with args.tlc_jar.open('rb') as jar:
            if file_digest(jar, 'sha256').hexdigest() != TLC_SHA256:
                raise ValueError('Use the exact local TLC 1.7.4 jar matching the pinned SHA-256')
        commands['tlc'] = [python, str(MODELS / 'run-tlc.py'), str(args.tlc_jar), str(logs / 'tlc')]
    steps = []
    for kind in args.checks:
        if kind == 'dolt' and 'unit' not in args.checks:
            steps.append(('dolt-unit', [*discover, '-p', 'test_dolt*.py']))
        steps.append((CHECK_NAMES[kind], commands[kind]))
    if previous := getattr(args, 'local_upgrade_from', None):
        # These suites operate on files and local Git/Dolt checkpoints. The legacy
        # two-machine transport fixture publishes refs even to a filesystem remote.
        load_tests = ("import sys, unittest; sys.path.insert(0, sys.argv.pop(1)); "
                      "unittest.main(module=None, verbosity=2)")
        local_unit = [str(args.smt_python), '-B', '-c', load_tests, str(ADMIN / 'tests'), *LOCAL_UPGRADE_TESTS]
        package = commands['package'] + ['--local-only', '--previous-commit', previous]
        return [('upgrade-unit', local_unit), *steps, ('local-package-upgrade', package)]
    if args.metta_python:
        steps.append(('hyperon', [python, *discover[1:], '-p', 'test_metta_evidence.py']))
    return steps


def planned_checks(args):
    if args.checks is None:
        return DEFAULT_CHECKS
    names = list(dict.fromkeys(args.checks))
    for name, runtime in (('smt', args.smt_python), ('tlc', args.tlc_jar)):
        if runtime and name not in names:
            names.append(name)
    return tuple(names)


def annotate_log(result, output):
    with output.open('rb') as stream:
        result['logSha256'] = file_digest(stream, 'sha256').hexdigest()
    if result['check'] not in {'unit', 'dolt-unit', 'hyperon', 'upgrade-unit'}:
        return
    summary = output.read_text(encoding='utf-8', errors='replace')
    if count := re.search(r'^Ran (\d+) tests? in ', summary, re.MULTILINE):
        result['testCount'] = int(count[1])
        skipped = re.search(r'^(?:OK|FAILED) \([^\n]*\bskipped=(\d+)', summary, re.MULTILINE)
        result['skippedTests'] = int(skipped[1]) if skipped else 0


def verify(repo, commit, steps, logs, env, *, metta=None, scratch_root=None):
    destination = (scratch_root or logs).resolve(strict=True)
    if not destination.is_dir() or destination.is_relative_to(repo.resolve()):
        raise ValueError('Use a local scratch directory outside the checkout')
    with TemporaryDirectory(prefix='rv-', dir=destination) as scratch:
        report = verify_in_scratch(repo, commit, steps, logs, env, Path(scratch), metta=metta)
    report['scratchRemoved'] = True
    return report


def verify_in_scratch(repo, commit, steps, logs, env, staging, *, metta=None):
    baseline = snapshot(repo, commit, env)
    results = []
    report = {'version': 2, 'commit': commit, 'cachedMain': baseline, 'python': sys.version.split()[0],
              'platform': platform.platform(), 'scratch': str(staging), 'results': results, 'status': 'passed'}
    for name, command in steps:
        result = {'check': name, 'command': command, 'status': 'not-run'}
        results.append(result)
        if report['status'] == 'invalidated':
            result['detail'] = 'The exact checkout changed during an earlier stage'
            continue
        if command is None:
            runtime = '--tlc-jar' if name == 'architecture-tlc' else '--smt-python'
            result.update(status='blocked', detail=f'Provide the local runtime with {runtime}')
            print(f'Blocked {name}: {result["detail"]}', file=sys.stderr, flush=True)
            if report['status'] == 'passed':
                report['status'] = 'blocked'
            continue
        print(f'Running {name} locally', file=sys.stderr, flush=True)
        output = logs / f'{name}.log'
        child_env = dict(env, PYTHONPYCACHEPREFIX=str(staging / 'pycache'),
                         TMP=str(staging), TEMP=str(staging), TMPDIR=str(staging))
        if name not in {'formal', 'package', 'local-package-upgrade'}:
            child_env['AI_TOOL_RUNTIME_CONFIG'] = 'off'
        if name in {'unit', 'hyperon'} and metta is not None:
            child_env['METTA_PYTHON'] = str(metta)
        result.update(log=output.name, status='failed')
        started = monotonic()
        try:
            with output.open('xb') as stream:
                run = subprocess.run(command, cwd=repo, env=child_env, stdin=subprocess.DEVNULL,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=1800, check=False)
            result.update(exitCode=run.returncode, status='failed' if run.returncode else 'passed')
            annotate_log(result, output)
        except (OSError, subprocess.SubprocessError) as error:
            result.update(status='failed', detail=str(error))
        result['seconds'] = round(monotonic() - started, 3)
        try:
            if snapshot(repo, commit, env) != baseline:
                raise ValueError('The cached common base moved during verification')
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            result.update(status='invalidated', detail=str(error))
            report['status'] = 'invalidated'
            continue
        if result['status'] == 'failed':
            report['status'] = 'failed'
    return report


def checked_tests(row, *, allow_skips):
    count, skipped = row.get('testCount'), row.get('skippedTests')
    return (type(count) is int and type(skipped) is int and 0 <= skipped < count
            and (allow_skips or skipped == 0))


def checked_package(logs, receipt, pin, *, previous=None):
    """Verify the evidence roster and the exact archive before retaining it."""
    steps = receipt.get('steps')
    if not isinstance(steps, list) or any(
            not isinstance(row, dict) or not isinstance(row.get('check'), str)
            or row.get('status') != 'passed' for row in steps):
        raise ValueError('Missing or failed package evidence')
    required = UPGRADE_CHECKS if previous else RELEASE_CHECKS
    indexed = {row['check']: row for row in steps}
    # The local upgrade creates two distinct journals, one for each version.
    genesis = [row.get('architecture') for row in steps if row['check'] == 'packaged-genesis']
    if (not required <= indexed.keys() or len(steps) != len(indexed) + int(previous is not None)
            or genesis != ([previous, pin] if previous else [pin])
            or (not previous and indexed['candidate-build'].get('architecture') != pin)):
        raise ValueError('Missing required package evidence or inconsistent release identity')
    reviewed = indexed['reviewed-controls']
    if (reviewed.get('architecture') != pin or
            json.dumps(reviewed.get('observations'), sort_keys=True) != json.dumps(CONTROL_COUNTS, sort_keys=True)):
        raise ValueError('Incomplete reviewed controls or wrong tested package')
    controls = indexed['unittest-assertion-controls']
    raw = (logs/'assertions'/'report.json').read_bytes()
    evidence = json.loads(raw)
    if (sha256(raw).hexdigest()!=controls.get('reportSha256')
            or controls.get('revision')!=pin['sourceCommit'] or evidence.get('revision')!=pin['sourceCommit']
            or evidence.get('acceptance') is not False or evidence.get('semanticReview')!='pending'
            or not controls.get('byRequirement') or evidence.get('byRequirement')!=controls['byRequirement']):
        raise ValueError('Unittest control evidence differs from the package revision or observation summary')
    common = indexed['identical-core-across-projects']
    try:
        with package(pin, logs / 'candidate') as (archive, files):
            require_license(archive)
            hashes = {path: item['sha256'] for path, item in files.items()}
    except (BadZipFile, KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f'Package archive differs from the verified manifest: {error}') from error
    if (common.get('archiveSha256') != pin['sha256'] or common.get('files') != len(hashes)
            or common.get('contentSha256') != sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()):
        raise ValueError('Installed core differs from the package manifest')


def qualify(report, logs, *, full, release_dir=None):
    report['profile'] = 'release' if full else 'targeted'
    report['qualified'] = False
    results = report['results']
    present = {row['check'] for row in results}
    for name in (*CHECK_NAMES.values(), 'hyperon'):
        if name not in present:
            results.append({'check': name, 'status': 'not-selected',
                            'detail': 'Optional; use --metta-python' if name == 'hyperon' else 'Targeted run'})
    if report['status'] != 'passed':
        return
    if not full:
        report['status'] = 'partial'
        return
    stages = {row['check']: row for row in results}
    if (len(stages) != len(results) or any(stages[name]['status'] != 'passed' for name in CHECK_NAMES.values())):
        raise ValueError('The full release requires every mandatory stage to pass exactly once')
    if not checked_tests(stages['unit'], allow_skips=True):
        raise ValueError('Full release needs executed unit tests and recorded skip counts')
    optional = stages['hyperon']
    if optional['status'] != 'not-selected' and (
            optional['status'] != 'passed' or not checked_tests(optional, allow_skips=False)):
        raise ValueError('The selected Hyperon comparison did not run successfully')
    receipt_bytes = (logs / 'package.json').read_bytes()
    receipt = json.loads(receipt_bytes)
    pin = validate_pin(receipt.get('architecture'), 'architecture')
    if receipt.get('status') != 'passed' or pin['sourceCommit'] != report['commit']:
        raise ValueError('Package acceptance did not verify this source commit')
    checked_package(logs, receipt, pin)
    name = pin['sha256'] + '.zip'
    payload = (logs / 'candidate' / name).read_bytes()
    if sha256(payload).hexdigest() != pin['sha256']:
        raise ValueError('The tested archive differs from the package receipt')
    report['package'] = pin
    report['packageEvidenceSha256'] = sha256(receipt_bytes).hexdigest()
    if release_dir is not None:
        release_dir.mkdir(parents=True, exist_ok=True)
        destination = release_dir / name
        if destination.exists():
            with destination.open('rb') as stream:
                if file_digest(stream, 'sha256').hexdigest() != pin['sha256']:
                    raise ValueError(f'Existing release is corrupt: {destination}')
        else:
            pending = None
            try:
                with NamedTemporaryFile(dir=release_dir, delete=False) as temporary:
                    pending = Path(temporary.name)
                    temporary.write(payload)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                os.replace(pending, destination)
            finally:
                if pending is not None:
                    pending.unlink(missing_ok=True)
        report['releasedTo'] = str(destination)
    report['qualified'] = True


def verify_local_upgrade(report, logs, previous):
    """Accept a local update of an already packaged journal between two exact versions."""
    report.update(profile='local-journal-upgrade', qualified=False, localUpgradeVerified=False)
    if report['status'] != 'passed':
        return
    stages = {r['check']: r for r in report['results']}
    required = {'upgrade-unit', 'formal', 'architecture-smt', 'architecture-tlc', 'local-package-upgrade'}
    if (set(stages) != required or len(stages) != len(report['results'])
            or any(s['status'] != 'passed' for s in stages.values())
            or not checked_tests(stages['upgrade-unit'], allow_skips=False)):
        raise ValueError('The local upgrade needs every listed stage and all targeted unit tests')
    raw = (logs / 'package.json').read_bytes()
    receipt = json.loads(raw)
    prior = validate_pin(receipt.get('previousArchitecture'), 'architecture')
    pin = validate_pin(receipt.get('architecture'), 'architecture')
    if (prior['sourceCommit'] != previous or pin['sourceCommit'] != report['commit']
            or prior == pin or receipt.get('status') != 'rehearsed'
            or receipt.get('profile') != 'local-package-rehearsal'):
        raise ValueError('The local upgrade rehearsal does not match the selected package pair')
    checked_package(logs, receipt, pin, previous=prior)
    for item in (prior, pin):
        archive = logs / 'candidate' / (item['sha256'] + '.zip')
        with archive.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != item['sha256']:
                raise ValueError('The retained local upgrade archive differs from the tested bytes')
    report.update(localUpgradeVerified=True, previousPackage=prior, package=pin,
                  packageEvidenceSha256=sha256(raw).hexdigest(), excluded=receipt['excluded'])


def local_file(value):
    path = Path(value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f'Expected an existing local runtime file: {path}')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True, help='Full SHA of the exact clean local checkout')
    parser.add_argument('--checks', choices=DEFAULT_CHECKS, nargs='+',
                        help='Targeted diagnostic run. Omit for full package qualification.')
    parser.add_argument('--local-upgrade-from', metavar='COMMIT',
                        help='Verify a local-only upgrade from this installed package; no publication stages')
    parser.add_argument('--metta-python', help='Installed local Hyperon Python interpreter')
    parser.add_argument('--smt-python', help='Pinned local Z3 interpreter for formal, SMT and package acceptance')
    parser.add_argument('--lean-binding', help='Local Lean path and executable SHA-256 JSON binding')
    parser.add_argument('--tlc-jar', help='Installed local pinned TLC 1.7.4 jar')
    parser.add_argument('--scratch-root', type=Path, help='Existing short local directory for temporary test files')
    parser.add_argument('--release-dir', type=Path, help='Optional local destination for the exact qualified ZIP')
    args = parser.parse_args(argv)
    try:
        require_workstation()
        full = args.checks is None and args.local_upgrade_from is None
        for field in ('metta_python', 'smt_python', 'tlc_jar', 'lean_binding'):
            if value := getattr(args, field):
                setattr(args, field, local_file(value))
        if args.local_upgrade_from:
            if (args.checks or args.release_dir or args.metta_python or not args.smt_python or not args.tlc_jar
                    or not re.fullmatch('[a-f0-9]{40}', args.local_upgrade_from)
                    or args.local_upgrade_from == args.commit):
                raise ValueError('A local upgrade needs a distinct installed SHA, pinned SMT/TLC and the fixed local profile')
            args.checks = ('formal', 'smt', 'tlc')
        if (full or args.local_upgrade_from) and args.lean_binding is None:
            raise ValueError('Provide --lean-binding for native Workflow 3 release acceptance')
        args.checks = planned_checks(args)
        release_dir = args.release_dir.resolve() if args.release_dir else None
        if release_dir and (not full or release_dir.is_relative_to(REPO)):
            raise ValueError('Release output requires a full run and a directory outside the checkout')
        env = environment()
        snapshot(REPO, args.commit, env)
        preflight = require_current_knowledge(REPO) if full or args.local_upgrade_from else None
        directory = REPO.parent / 'local/release-verification'
        if directory.resolve() != directory:
            raise ValueError('Keep release verification logs in ordinary local directories beside the checkout')
        directory.mkdir(parents=True, exist_ok=True)
        logs = Path(mkdtemp(prefix=f'{args.commit[:12]}-', dir=directory))
        prepare_git_config(env, logs)
        if args.smt_python:
            configuration = logs / 'formal-runtime.json'
            configuration.write_text(json.dumps({'version': 1, 'z3': {'python': str(args.smt_python)}}),
                                     encoding='utf-8')
            env['AI_TOOL_RUNTIME_CONFIG'] = str(configuration)
        report = verify(REPO, args.commit, make_checks(args, logs), logs, env, metta=args.metta_python,
                        scratch_root=args.scratch_root)
        if preflight is not None:
            report['requiredKnowledge'] = preflight
        try:
            if args.local_upgrade_from:
                verify_local_upgrade(report, logs, args.local_upgrade_from)
            else:
                qualify(report, logs, full=full, release_dir=release_dir)
        except (ValueError, OSError, AttributeError) as error:
            report.update(status='failed', qualificationError=str(error))
        report['logs'] = str(logs)
        text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        (logs / 'result.json').write_text(text, encoding='utf-8', newline='\n')
        print(text, end='')
        return int(report['status'] not in {'passed', 'partial'})
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'Local verification could not start: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

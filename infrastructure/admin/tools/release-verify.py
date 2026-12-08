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
from tempfile import mkdtemp, NamedTemporaryFile, TemporaryDirectory
from time import monotonic


REPO = Path(__file__).resolve().parents[3]
DEPLOY = Path('infrastructure/deploy/tools')
ADMIN = Path('infrastructure/admin/tools')
MODELS = Path('infrastructure/admin/knowledge/formal/unified-architecture')
DEFAULT_CHECKS = ('unit', 'selftest', 'formal', 'dolt', 'smt', 'tlc', 'package')
CHECK_NAMES = {'unit': 'unit', 'selftest': 'selftest', 'formal': 'formal', 'dolt': 'dolt-selftest',
               'smt': 'architecture-smt', 'tlc': 'architecture-tlc', 'package': 'package'}
TLC_SHA256 = '936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88'

sys.path[:0] = [str(REPO / DEPLOY), str(REPO / ADMIN)]
import knowledge_freshness
from local_execution import require_local_execution as require_workstation
from package_runtime import validate_pin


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
    if result['check'] not in {'unit', 'dolt-unit', 'hyperon'}:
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
        if name not in {'formal', 'package'}:
            child_env['AI_TOOL_RUNTIME_CONFIG'] = 'off'
        if name == 'hyperon' and metta is not None:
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
    if not set(CHECK_NAMES.values()) <= {row['check'] for row in results if row['status'] == 'passed'}:
        raise ValueError('The full release requires every mandatory stage to pass')
    receipt_bytes = (logs / 'package.json').read_bytes()
    receipt = json.loads(receipt_bytes)
    pin = validate_pin(receipt.get('architecture'), 'architecture')
    if receipt.get('status') != 'passed' or pin['sourceCommit'] != report['commit']:
        raise ValueError('Package acceptance did not verify this source commit')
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
    parser.add_argument('--metta-python', help='Installed local Hyperon Python interpreter')
    parser.add_argument('--smt-python', help='Pinned local Z3 interpreter for formal, SMT and package acceptance')
    parser.add_argument('--lean-binding', help='Local Lean path and executable SHA-256 JSON binding')
    parser.add_argument('--tlc-jar', help='Installed local pinned TLC 1.7.4 jar')
    parser.add_argument('--scratch-root', type=Path, help='Existing short local directory for temporary test files')
    parser.add_argument('--release-dir', type=Path, help='Optional local destination for the exact qualified ZIP')
    args = parser.parse_args(argv)
    try:
        require_workstation()
        full = args.checks is None
        for field in ('metta_python', 'smt_python', 'tlc_jar', 'lean_binding'):
            if value := getattr(args, field):
                setattr(args, field, local_file(value))
        if full and args.lean_binding is None:
            raise ValueError('Provide --lean-binding for native Workflow 3 release acceptance')
        args.checks = planned_checks(args)
        release_dir = args.release_dir.resolve() if args.release_dir else None
        if release_dir and (not full or release_dir.is_relative_to(REPO)):
            raise ValueError('Release output requires a full run and a directory outside the checkout')
        env = environment()
        snapshot(REPO, args.commit, env)
        preflight = require_current_knowledge(REPO) if full else None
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

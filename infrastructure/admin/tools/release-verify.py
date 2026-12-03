"""Verify an exact common-architecture commit on this machine and retain local evidence."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import mkdtemp


REPO = Path(__file__).resolve().parents[3]
DEPLOY = Path('infrastructure/deploy/tools')
ADMIN = Path('infrastructure/admin/tools')
MODELS = Path('infrastructure/admin/knowledge/formal/unified-architecture')
DEFAULT_CHECKS = ('unit', 'selftest', 'formal', 'dolt')
TLC_SHA256 = '936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88'


def require_workstation():
    for marker in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
        if os.environ.get(marker, '').strip().lower() == 'true':
            raise ValueError(f'{marker} is active. Run verification on the working machine')


def environment():
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('GIT_') and name not in {'DOLT_TEST_BINARY', 'METTA_PYTHON', 'PYTHONPATH'}}
    return dict(env, GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1', DOLT_DISABLE_EVENT_FLUSH='1',
                DOLT_DISABLE_VERSION_CHECKS='true', PYTHONIOENCODING='utf-8')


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


def make_checks(args, logs):
    python = sys.executable
    discover = [python, '-m', 'unittest', 'discover', '-s', str(ADMIN / 'tests'), '-v']
    commands = {
        'unit': [('unit', discover)],
        'selftest': [('selftest', [python, '-u', str(ADMIN / 'selftest.py')])],
        'formal': [('formal', [python, str(DEPLOY / 'formal-verify.py'), '--shared', '--commit', args.commit,
                               '--strict', '--mode', 'auto'])],
        'dolt': [('dolt-selftest', [python, '-u', str(ADMIN / 'dolt_selftest.py')])],
    }
    if 'unit' not in args.checks:
        commands['dolt'].insert(0, ('dolt-unit', [*discover, '-p', 'test_dolt*.py']))
    steps = [step for kind in args.checks for step in commands[kind]]
    if args.metta_python:
        steps.append(('hyperon', [*discover, '-p', 'test_metta_evidence.py']))
    if args.smt_python:
        steps.append(('architecture-smt', [str(args.smt_python), str(MODELS / 'run-smt.py'), str(logs / 'smt')]))
    if args.tlc_jar:
        with args.tlc_jar.open('rb') as jar:
            if file_digest(jar, 'sha256').hexdigest() != TLC_SHA256:
                raise ValueError('Use the exact local TLC 1.7.4 jar matching the pinned SHA-256')
        steps.append(('architecture-tlc', [python, str(MODELS / 'run-tlc.py'), str(args.tlc_jar), str(logs / 'tlc')]))
    return steps


def verify(repo, commit, steps, logs, env, *, metta=None, scratch_root=None):
    baseline = snapshot(repo, commit, env)
    destination = (scratch_root or logs).resolve(strict=True)
    if not destination.is_dir() or destination.is_relative_to(repo.resolve()):
        raise ValueError('Use a local scratch directory outside the checkout')
    staging = Path(mkdtemp(prefix='rv-', dir=destination))
    results = []
    report = {'version': 1, 'commit': commit, 'cachedMain': baseline, 'python': sys.version.split()[0],
              'platform': platform.platform(), 'scratch': str(staging), 'results': results, 'status': 'passed'}
    for name, command in steps:
        print(f'Running {name} locally', file=sys.stderr, flush=True)
        output = logs / f'{name}.log'
        child_env = dict(env, PYTHONPYCACHEPREFIX=str(staging / 'pycache'),
                         TMP=str(staging), TEMP=str(staging), TMPDIR=str(staging))
        if name != 'formal':
            child_env['AI_TOOL_RUNTIME_CONFIG'] = 'off'
        if name == 'hyperon' and metta is not None:
            child_env['METTA_PYTHON'] = str(metta)
        result = {'check': name, 'command': command, 'log': output.name, 'status': 'failed'}
        results.append(result)
        try:
            with output.open('xb') as stream:
                run = subprocess.run(command, cwd=repo, env=child_env, stdin=subprocess.DEVNULL,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=1800, check=False)
            result.update(exitCode=run.returncode, status='failed' if run.returncode else 'passed')
        except (OSError, subprocess.SubprocessError) as error:
            result['detail'] = str(error)
        try:
            if snapshot(repo, commit, env) != baseline:
                raise ValueError('The cached common base moved during verification')
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            result.update(status='invalidated', detail=str(error))
            report['status'] = 'invalidated'
            break
        if result['status'] == 'failed':
            report['status'] = 'failed'
    return report


def local_file(value):
    path = Path(value).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f'Expected an existing local runtime file: {path}')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True, help='Full SHA of the exact clean local checkout')
    parser.add_argument('--checks', choices=DEFAULT_CHECKS, nargs='+', default=DEFAULT_CHECKS,
                        help='Select checks for a targeted run. The default runs all four listed checks.')
    parser.add_argument('--metta-python', help='Installed local Hyperon Python interpreter')
    parser.add_argument('--smt-python', help='Installed local Z3 Python interpreter for standalone architecture models')
    parser.add_argument('--tlc-jar', help='Installed local pinned TLC 1.7.4 jar')
    parser.add_argument('--scratch-root', type=Path, help='Existing short local directory for temporary test files')
    args = parser.parse_args(argv)
    try:
        require_workstation()
        args.checks = tuple(dict.fromkeys(args.checks))
        for field in ('metta_python', 'smt_python', 'tlc_jar'):
            if value := getattr(args, field):
                setattr(args, field, local_file(value))
        env = environment()
        snapshot(REPO, args.commit, env)
        directory = REPO.parent / 'local/release-verification'
        if directory.resolve() != directory:
            raise ValueError('Keep release verification logs in ordinary local directories beside the checkout')
        directory.mkdir(parents=True, exist_ok=True)
        logs = Path(mkdtemp(prefix=f'{args.commit[:12]}-', dir=directory))
        report = verify(REPO, args.commit, make_checks(args, logs), logs, env, metta=args.metta_python,
                        scratch_root=args.scratch_root)
        report['logs'] = str(logs)
        text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        (logs / 'result.json').write_text(text, encoding='utf-8', newline='\n')
        print(text, end='')
        return int(report['status'] != 'passed')
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'Local verification could not start: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

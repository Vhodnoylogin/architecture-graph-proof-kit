"""Diagnose one checked-out project journal. No remote operations or Dolt writes.

The default only reports. --apply performs a clean Git switch or fast-forward.
Use an idle checkout. A local Git commit ID is not proof of a published Git/Dolt
pair. For database synchronization use the installed AGPK save.py --pull after
preserving drafts; use package rehearsal for lock changes. Never redirect a
running client's database or copy its pending changes to a different worktree.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


class Review(ValueError):
    """A Git-only operation cannot safely handle the observed state."""


def run(repo, *args, allowed=(0,), data=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0',
               GIT_LFS_SKIP_SMUDGE='1', GIT_OPTIONAL_LOCKS='0')
    command = ['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo),
               '-c', 'core.fsmonitor=false', '-c', 'submodule.recurse=false',
               '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', *args]
    proc = subprocess.run(command, input=data or b'', capture_output=True, env=env,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if proc.returncode not in allowed:
        raise Review(f'git {args[0]} failed. Inspect this checkout and local objects before retrying.')
    return proc


def text(repo, *args):
    return run(repo, *args).stdout.decode('utf-8').rstrip('\r\n')


def state(repo):
    ref = run(repo, 'symbolic-ref', '--quiet', '--no-recurse', 'HEAD', allowed=(0, 1))
    branch = ref.stdout.decode().rstrip('\r\n') or None
    return branch, text(repo, 'rev-parse', '--verify', 'HEAD^{commit}')


def locations(repo, expected):
    paths = []
    for record in text(repo, 'worktree', 'list', '--porcelain', '-z').split('\0\0'):
        fields = record.split('\0')
        if 'branch ' + expected in fields:
            path = Path(fields[0].removeprefix('worktree '))
            if path.resolve() != repo:
                paths.append(str(path))
    return paths


def ancestry(repo, current, incoming):
    if current == incoming:
        return 'equal'
    for a, b, name in [(current, incoming, 'fast-forward'), (incoming, current, 'behind')]:
        if run(repo, 'merge-base', '--is-ancestor', a, b, allowed=(0, 1)).returncode == 0:
            return name
    if run(repo, 'merge-base', current, incoming, allowed=(0, 1)).returncode:
        return 'unrelated-or-shallow'
    return 'diverged'


def check_filters(repo, paths, *options):
    if paths:
        fields = run(repo, 'check-attr', *options, '--stdin', '-z', 'filter', data=paths).stdout
        if any(value not in (b'unspecified', b'unset') for value in fields.split(b'\0')[2::3]):
            raise Review('External file filter. Review this checkout with its owning tools.')


def pins(repo, revision, project, *, storage_main=False):
    prefix = 'projects/' + project + '/'
    index = prefix + 'index/'
    paths = ['architecture-lock.json', prefix+'AI.md', prefix+'CLAUDE.md',
             *(index + name + '.json' for name in ('db-storage', 'dolt-head', 'extension-lock'))]
    blobs = {}
    for row in text(repo, 'ls-tree', '-z', revision, '--', *paths).split('\0'):
        if row:
            metadata, name = row.split('\t', 1)
            mode, kind, oid = metadata.split()
            if mode not in ('100644', '100755') or kind != 'blob':
                raise Review('A journal marker is not a regular Git file.')
            blobs[name] = oid

    def document(name):
        if name not in blobs:
            raise Review(f'Missing {name}. Confirm the repository and restore the packaged journal.')
        return json.loads(text(repo, 'cat-file', 'blob', blobs[name]))

    def package(kind, name):
        value = document(name)
        expected = {'version', 'kind', 'sourceCommit', 'sha256'}
        if kind == 'extension':
            expected.add('projectId')
        if (not isinstance(value, dict) or value.keys() != expected or value['kind'] != kind
                or type(value['version']) is not int or value['version'] != 1
                or value.get('projectId', project) != project
                or not isinstance(value['sourceCommit'], str) or not isinstance(value['sha256'], str)
                or not re.fullmatch('[0-9a-f]{40}', value['sourceCommit'])
                or not re.fullmatch('[0-9a-f]{64}', value['sha256'])):
            raise Review('Invalid package lock. Check the journal with the package installer.')
        return value

    packages = [package('architecture', paths[0])]
    if storage_main and not (set(paths[1:]) & blobs.keys()):
        return packages, None
    if paths[1] not in blobs and paths[2] not in blobs:
        raise Review('This revision has no project journal map.')
    if paths[5] in blobs:
        packages.append(package('extension', paths[5]))
    descriptor, pointer = document(paths[3]), document(paths[4])
    if (descriptor != {'version': 1, 'backend': 'dolt', 'workingStore': 'dolt'}
            or type(descriptor['version']) is not int or not isinstance(pointer, dict)
            or set(pointer) != {'version', 'commit'} or type(pointer['version']) is not int
            or pointer['version'] != 1 or not isinstance(pointer['commit'], str)
            or not re.fullmatch('[0-9a-v]{32}', pointer['commit'])):
        raise Review('Check the direct Dolt storage descriptor and checkpoint with AGPK.')
    return packages, pointer['commit']


def check_change(repo, before, after, project, source, target):
    if source[0] != target[0]:
        raise Review('Package locks differ. Rehearse the AGPK package update in a separate copy.')
    if source[1] is not None and source[1] != target[1]:
        raise Review('Dolt checkpoint changed. Preserve drafts and use AGPK Git/Dolt synchronization.')
    raw = run(repo, 'diff', '--no-ext-diff', '--no-renames', '--raw', '-z', before, after, '--').stdout
    records = raw.split(b'\0')[:-1]
    for meta in records[::2]:
        if meta.split()[1] not in (b'100644', b'100755', b'000000'):
            raise Review('A symlink or submodule would be installed. Check this revision with AGPK.')
    changes = b''.join(name + b'\0' for name in records[1::2])
    check_filters(repo, changes, '--source=' + after)
    prefix = 'projects/' + project + '/'
    for name in changes.decode().split('\0'):
        if not name:
            continue
        rel = name.removeprefix(prefix)
        if (rel == name or rel.startswith(('tools/', '.agents/', '.claude/'))
                or Path(rel).name in {'.gitattributes', '.gitmodules'}
                or rel.startswith('index/') and Path(rel).suffix.lower() in
                {'.bat', '.cmd', '.cpp', '.cs', '.h', '.js', '.ps1', '.psm1', '.py', '.sh'}
                or source[1] is not None and rel.startswith(('index/db-', 'index/dolt-'))):
            raise Review('Storage, package or out-of-project paths changed. Use the AGPK migration procedure.')


def session(repo, project, incoming=None, apply=False):
    if (not re.fullmatch('[a-z0-9][a-z0-9-]*', project)
            or project in {'admin', 'deploy', 'infrastructure', 'projects', 'local', 'dev', 'store'}):
        raise ValueError('Invalid project ID.')
    repo = Path(repo).resolve(strict=True)
    if Path(text(repo, 'rev-parse', '--show-toplevel')).resolve() != repo:
        raise ValueError('Use the root of a non-bare journal checkout.')
    name = 'projects/' + project
    expected = 'refs/heads/' + name
    current, head = state(repo)
    report = dict(project=project, expectedBranch=name, branch=current, head=head,
                  applied=[], dolt='not-verified', incoming=incoming, incomingRelation=None)

    def finish(status, hint):
        return dict(report, status=status, next=hint)

    if incoming is not None:
        if not re.fullmatch('[0-9a-f]{%d}' % len(head), incoming):
            raise ValueError('Use the full lowercase SHA of a local commit.')
        if text(repo, 'cat-file', '-t', incoming) != 'commit':
            raise ValueError('Incoming object must itself be a commit.')

    ref = run(repo, 'show-ref', '--verify', '--hash', expected, allowed=(0, 1, 128))
    if ref.returncode:
        return finish('missing-branch', 'Locate the registered journal. No branch was created.')
    tip = report['expectedHead'] = ref.stdout.decode().strip()
    if incoming:
        report['incomingRelation'] = ancestry(repo, tip, incoming)
    others = report['otherWorktrees'] = locations(repo, expected)
    if others:
        return finish('already-open', 'Check the listed worktree and its AGPK bindings. Keep drafts here.')

    local = repo.parent / 'local'
    paths = local / 'paths.json'
    bound = json.loads(paths.read_text(encoding='utf-8-sig')).get('projectId') if paths.exists() else None
    if (bound and bound != project) or (current and current.startswith('refs/heads/projects/') and current != expected):
        return finish('different-project', 'Open the matching project session. Leave this checkout intact.')

    try:
        target = pins(repo, tip, project)
        report['expectedDoltPin'] = target[1]
        if incoming:
            theirs = pins(repo, incoming, project)
            report['incomingDoltPin'] = theirs[1]
        tracked = run(repo, 'ls-files', '-v', '-z').stdout.split(b'\0')[:-1]
        filenames = b''.join(row[2:] + b'\0' for row in tracked)
        check_filters(repo, filenames, '--cached')
        check_filters(repo, filenames)
        dirty = bool(run(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all',
                         '--ignore-submodules=untracked').stdout)
        report['dirty'] = dirty
        if current == expected and (not incoming or report['incomingRelation'] in ('equal', 'behind')):
            return finish('draft' if dirty else 'current', 'Continue on the current branch. Preserve the worktree and index.')
        if dirty:
            return finish('preserve-draft', 'Keep this worktree and index. Save in their owning session before retrying.')
        if any(row[:1].islower() for row in tracked):
            raise Review('Some index entries assume unchanged content. Verify hidden edits first.')
        if not run(repo, 'symbolic-ref', '--quiet', expected, allowed=(0, 1)).returncode:
            raise Review('The expected branch redirects to another ref. Inspect it before switching.')
        if current is None and ancestry(repo, head, tip) not in ('equal', 'fast-forward'):
            return finish('detached-commit', 'Preserve the detached commit on a named branch before switching.')
        if current != expected:
            storage = current == 'refs/heads/main' and bound == project
            source = pins(repo, head, project, storage_main=storage)
            check_change(repo, head, tip, project, source, target)
            action, dest = 'return-branch', tip
        else:
            if report['incomingRelation'] != 'fast-forward':
                return finish('reconcile', 'Review both Git and Dolt histories with AGPK. Preserve both tips.')
            check_change(repo, tip, incoming, project, target, theirs)
            action, dest = 'fast-forward', incoming
        projection = local / 'package-runtime.json'
        if projection.exists() and json.loads(projection.read_text(encoding='utf-8'))['pins'] != target[0]:
            raise Review('Installed package pins differ. Check the session with the AGPK installer.')
        gitdir = Path(text(repo, 'rev-parse', '--absolute-git-dir'))
        if any((gitdir / marker).exists() for marker in
               ('index.lock', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'BISECT_LOG',
                'rebase-apply', 'rebase-merge', 'sequencer')):
            raise Review('A Git operation is pending. Resume it in its original worktree.')
        if (local / 'save.lock').exists() or (local / 'dolt/projects' / project / 'activation-pending.json').exists():
            raise Review('A journal save or activation is pending. Check the existing AGPK session.')
        if not apply:
            return finish(action, 'Run with --apply on an idle checkout for this Git step only.')
        for hook in ('post-checkout' if action == 'return-branch' else 'post-merge',
                     'reference-transaction', 'post-index-change'):
            path = text(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks/' + hook)
            if Path(path).exists():
                raise Review('A Git hook may run external operations. Inspect the journal manually.')
        if (state(repo) != (current, head) or text(repo, 'rev-parse', '--verify', expected) != tip
                or run(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all').stdout):
            raise Review('The checkout changed. Inspect again before applying.')
        if action == 'return-branch':
            run(repo, 'switch', '--no-guess', '--no-overwrite-ignore', '--', name)
        else:
            run(repo, 'merge', '--ff-only', '--no-squash', '--no-autostash', '--no-overwrite-ignore', dest)
        report['applied'].append(action)
        final = state(repo)
        report['branch'], report['head'] = final
        if final != (expected, dest):
            raise Review('Git changed during the operation. Verify both tips without resetting.')
        report['expectedHead'] = dest
        if incoming:
            report['incomingRelation'] = ancestry(repo, dest, incoming)
        return finish('git-updated', 'Recheck incoming commits, installed package, graph and Dolt with AGPK.')
    except Review as exc:
        return finish('review', str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--project', required=True)
    parser.add_argument('--incoming')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        result = session(**vars(args))
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        result = {'status': 'error', 'detail': str(exc)}
    print(json.dumps(result, sort_keys=True))
    return 0 if result['status'] in ('draft', 'current', 'return-branch', 'fast-forward', 'git-updated') else 1


if __name__ == '__main__':
    sys.exit(main())

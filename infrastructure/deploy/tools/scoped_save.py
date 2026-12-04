"""Save a reviewed subset of an active journal without staging its other drafts."""
import json
from pathlib import PurePosixPath
import re

from dolt_project import HASH as DOLT_HASH, POINTER, checkpoint
from layout import project_relative


GIT_HASH = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def is_hash(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def read_scope(path, repo):
    if path.is_symlink() or path.resolve().is_relative_to(repo.resolve()):
        raise ValueError('Keep the scoped save manifest outside the journal checkout')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if (not isinstance(data, dict) or set(data) not in ({'version', 'gitHead', 'paths'},
                                                       {'version', 'gitHead', 'paths', 'dolt'})
            or type(data['version']) is not int or data['version'] != 1
            or not is_hash(data['gitHead'], GIT_HASH) or not isinstance(data['paths'], list)
            or not all(isinstance(item, str) for item in data['paths'])
            or len(set(data['paths'])) != len(data['paths'])):
        raise ValueError('Invalid scope manifest: require version 1, exact gitHead and distinct paths')
    if 'dolt' in data:
        dolt = data['dolt']
        if (not isinstance(dolt, dict) or dolt.keys() != {'base', 'working'}
                or not all(is_hash(value, DOLT_HASH) for value in dolt.values())):
            raise ValueError('Invalid scoped Dolt declaration: require exact base and working hashes')
    if not data['paths'] and 'dolt' not in data:
        raise ValueError('Select at least one journal file or an explicit reviewed Dolt root')
    return data


def literal(path):
    return ':(literal)' + path


def selected_paths(repo, pid, paths, pointer, git):
    journal = tuple(project_relative(pid).split('/'))
    index = set()
    if paths:
        index = set(filter(None, git('ls-files', '-z', '--', *map(literal, paths)).stdout.split('\0')))
    for relative in paths:
        parsed = PurePosixPath(relative)
        if (relative != parsed.as_posix() or not relative.isascii() or any(ord(c) < 32 for c in relative)
                or parsed.parts[:len(journal)] != journal or len(parsed.parts) <= len(journal)
                or set(parsed.parts) & {'.', '..', '.git'} or '\\' in relative or ':' in relative
                or relative == pointer):
            raise ValueError(f'Select an exact journal data file, not a pointer or directory: {relative}')
        file = repo / relative
        if file.resolve() != file or file.is_symlink() or file.is_dir() or (not file.is_file() and relative not in index):
            raise ValueError(f'Scoped path must be a regular file or tracked deletion: {relative}')
        if any(name.startswith(relative + '/') for name in index):
            raise ValueError(f'Scoped path is a tracked directory: {relative}')
    return [relative for relative in paths if relative not in index]


def reviewed_dolt(store, git_base, declared):
    if store is None or not store.direct:
        raise ValueError('Scoped saves require a direct Dolt journal')
    store.require_readable()
    saved = store.point_at(git_base)
    head, working, parents = store.native.scope_position()
    if declared is None:
        store.native.assert_clean()
        if head != saved:
            raise ValueError('Scoped save needs a reviewed Dolt root because the local history differs from Git')
    elif (declared['base'] != saved or declared['working'] != working
          or (head != saved and parents != (saved,))):
        raise ValueError('The Dolt head or working root differs from the reviewed scope')
    return head, working


def commit(repo, pid, store, scope, message, git, check_files):
    base = scope['gitHead']
    if git('rev-parse', 'HEAD').stdout.strip() != base:
        raise ValueError('The Git head differs from the reviewed scope')
    for state in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply'):
        path = git('rev-parse', '--path-format=absolute', '--git-path', state).stdout.strip()
        if (repo / path).exists():
            raise ValueError('Finish the current Git operation before a scoped save')

    pointer = f'{project_relative(pid)}/{POINTER}'
    paths = scope['paths']
    untracked = selected_paths(repo, pid, paths, pointer, git)
    all_paths = [*paths, pointer]
    staged = git('diff', '--cached', '--name-only', '-z', '--', *map(literal, all_paths)).stdout
    if staged:
        raise ValueError('A selected path already contains staged changes; review its index state before saving')
    native_head, reviewed_root = reviewed_dolt(store, base, scope.get('dolt'))
    pointer_file = repo / pointer
    if (pointer_file.resolve() != pointer_file or not pointer_file.is_file()
            or checkpoint(pointer_file.read_text(encoding='utf-8')) not in {store.point_at(base), native_head}):
        raise ValueError('The working Dolt pointer differs from the reviewed checkpoint')

    check_files(store, paths=paths)
    try:
        if untracked:
            git('add', '--intent-to-add', '--', *map(literal, untracked))
        head = store.stage(message) if 'dolt' in scope else native_head
        saved_head, saved_root, parents = store.native.scope_position()
        if (saved_head, saved_root) != (head, reviewed_root) or (head != native_head and parents != (native_head,)):
            raise ValueError('Dolt changed during scoped save; the Git pointer was kept unchanged')
        store.write_pointer(head)
        if git('rev-parse', 'HEAD').stdout.strip() != base:
            raise ValueError('Git changed during scoped save; retry after reviewing the new checkpoint')
        names = git('diff', 'HEAD', '--name-only', '-z', '--', *map(literal, all_paths)).stdout.split('\0')
        changed = sorted(set(filter(None, names)))
        if not set(changed) <= set(all_paths):
            raise ValueError('Git expanded the scope beyond the selected files')
        if changed:
            # Git builds a separate checkout index for --only and preserves unrelated staged entries.
            git('commit', '--only', '-qm', message, '--', *map(literal, changed))
    finally:
        if untracked and git('rev-parse', 'HEAD').stdout.strip() == base:
            git('reset', '-q', base, '--', *map(literal, untracked))
    return {'journalCommit': git('rev-parse', 'HEAD').stdout.strip(), 'doltCommit': head, 'paths': changed}

"""Read-only synthetic reconciliation preview; never publishes or switches a shared HEAD.

The full source working set is sensitive. This helper returns hashes and counts,
not neighboring row contents. A later publisher still needs a durable protocol,
physical checkpoints, exclusive cooperative locks and independent qualification.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import stat

import cycle_supervisor as supervisor
from dolt_native import IDENTITY
from dolt_project import ProjectStore
from dolt_projection import TABLES, normalize, validate_changed_decisions
import dependency_graph as graph
import experimental_row_merge_preview as rows
import experimental_session_router as router


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest()


def _schema():
    result = {name: {'fields': spec.fields, 'keys': (spec.key, *spec.unique)} for name, spec in TABLES.items()}
    result.update({'dependency_nodes': {'fields': ('id', 'kind', 'payload'), 'keys': (('id',),)},
                   'dependency_edges': {'fields': ('relation', 'source_id', 'target_id'),
                                        'keys': (('relation', 'source_id', 'target_id'),)},
                   IDENTITY: {'fields': ('project_id', 'schema_sha256', 'definitions_sha256'),
                              'keys': (('project_id',),)}})
    return result


def _snapshot(store, revision=None, *, working=False):
    if store.contract is not None:
        raise ValueError('Extension tables need a separately qualified complete-schema mapping')
    native = store.native
    if not native._validate(None if working else revision):
        raise ValueError('The synthetic reconciliation requires the complete graph schema')
    administrative = native.working_snapshot() if working else native.snapshot(revision)
    nodes, edges = native.graph_snapshot(None if working else revision)
    clause = '' if working else " AS OF '" + revision + "'"
    identity, = native._queries(['SELECT project_id,schema_sha256,definitions_sha256 FROM `' + IDENTITY + '`' + clause])
    return {**administrative, 'dependency_nodes': nodes, 'dependency_edges': edges, IDENTITY: identity}


def _git(repo, *args, check=True):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM='1', GIT_LFS_SKIP_SMUDGE='1')
    result = subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo),
                             '-c', 'core.fsmonitor=false', *args], env=env, capture_output=True, timeout=30)
    if check and result.returncode:
        raise ValueError('Cannot inspect the exact local Git snapshot')
    return result


def _head(repo):
    return _git(repo, 'rev-parse', '--verify', 'HEAD').stdout.decode('ascii').strip()


def _git_tree_entry(repo, revision, path):
    entries = _git(repo, 'ls-tree', '-z', revision, '--', path).stdout.split(b'\0')
    if entries == [b'']:
        return None
    if len(entries) != 2 or not entries[0]:
        raise ValueError('An exact Git path is ambiguous')
    header, name = entries[0].split(b'\t', 1)
    if name.decode('utf8') != path:
        raise ValueError('An exact Git path changed identity')
    mode, kind, oid = header.decode('ascii').split()
    if mode not in ('100644', '100755') or kind != 'blob':
        raise ValueError('Only ordinary Git files are supported by this preview')
    return (mode, oid)


def _git_index_entry(repo, path):
    records = _git(repo, 'ls-files', '--stage', '-z', '--', path).stdout.split(b'\0')
    if records == [b'']:
        return None
    if len(records) != 2 or not records[0]:
        raise ValueError('A shared Git index path is unmerged or ambiguous')
    header, name = records[0].split(b'\t', 1)
    mode, oid, stage = header.decode('ascii').split()
    if name.decode('utf8') != path or mode not in ('100644', '100755') or stage != '0':
        raise ValueError('A shared Git index path has an unsupported identity')
    return (mode, oid)


def _working_entry(repo, name, saved):
    """Conservatively require exact source bytes, including ignored paths and aliases."""
    folder = Path(repo)
    parts = name.split('/')
    for index, part in enumerate(parts):
        if folder.is_dir():
            matches = [item.name for item in folder.iterdir() if item.name.casefold() == part.casefold()]
            if any(item != part for item in matches):
                raise ValueError('A shared Git path has a case-insensitive alias')
        folder = folder / part
        try:
            info = folder.lstat()
        except FileNotFoundError:
            if saved is not None:
                raise ValueError('A saved shared Git path is missing in the working copy')
            return None
        if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
                or (index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode))):
            raise ValueError('A shared Git path traverses an indirect or non-directory entry')
    if saved is None:
        raise ValueError('A session Git path collides with an existing shared working entry')
    if not stat.S_ISREG(info.st_mode) or info.st_size > 16 * 1024 * 1024:
        raise ValueError('A shared Git path is not a bounded ordinary file')
    blob = _git(repo, 'cat-file', 'blob', saved[1]).stdout
    if len(blob) > 16 * 1024 * 1024 or folder.read_bytes() != blob:
        raise ValueError('A shared Git path has unsaved bytes or requires a conversion filter')
    return sha256(blob).hexdigest()


def _dirty_names(repo):
    result = set()
    for args in (('diff', '--name-only', '-z', '--no-renames', 'HEAD', '--'),
                 ('diff', '--cached', '--name-only', '-z', '--no-renames', 'HEAD', '--'),
                 ('ls-files', '--others', '--exclude-standard', '-z')):
        result.update(name.decode('utf8') for name in _git(repo, *args).stdout.split(b'\0') if name)
    return result


def _git_preview(source, session, project, base, source_head, incoming_head):
    if (_git(source, 'merge-base', '--is-ancestor', base, source_head, check=False).returncode
            or _git(session, 'merge-base', '--is-ancestor', base, incoming_head, check=False).returncode):
        raise ValueError('The source and session do not share the pinned Git ancestor')
    raw = _git(session, 'diff', '--name-status', '-z', '--no-renames', base, incoming_head, '--').stdout.split(b'\0')
    if raw[-1:] != [b''] or (len(raw) - 1) % 2:
        raise ValueError('Cannot inspect the session Git changes')
    changes = [(raw[i].decode('ascii'), raw[i + 1].decode('utf8')) for i in range(0, len(raw) - 1, 2)]
    prefix = 'projects/' + project + '/knowledge/'
    pointer = 'projects/' + project + '/index/dolt-head.json'
    dirty = _dirty_names(source)
    accepted = []
    for status, name in changes:
        if status not in ('A', 'M', 'D') or (name != pointer and not name.startswith(prefix)):
            raise ValueError('The session contains a Git path outside the supported project scope')
        parts = Path(name).parts
        if any(part in ('', '.', '..') or part.startswith('.') for part in parts):
            raise ValueError('The session contains an unsupported Git path')
        if any(existing.casefold() == name.casefold() for existing in dirty):
            raise ValueError('A session Git path overlaps an unsaved shared path')
        old = _git_tree_entry(source, base, name)
        new = _git_tree_entry(session, incoming_head, name)
        saved = _git_tree_entry(source, source_head, name)
        if _git_index_entry(source, name) != saved:
            raise ValueError('A session Git path overlaps a staged shared change')
        working_hash = _working_entry(source, name, saved)
        if name != pointer and saved not in (old, new):
            raise ValueError('A session Git path conflicts with a saved shared path')
        if (status == 'A' and (old is not None or new is None)
                or status == 'M' and (old is None or new is None)
                or status == 'D' and (old is None or new is not None)):
            raise ValueError('The session Git diff does not match its exact trees')
        accepted.append({'path': name, 'base': old, 'incoming': new, 'shared': saved, 'sharedWorkingSha256': working_hash})
    return accepted


def preview(source_repo, project, session, *, synthetic=False):
    """Check one saved session without mutating shared Git or Dolt working data."""
    if synthetic is not True:
        raise ValueError('Session reconciliation is available only to synthetic qualification')
    source_repo = Path(supervisor._path(source_repo))
    route = router.resolve(source_repo, project, session)
    if not route:
        raise ValueError('The isolated session is not bound to this chat')
    session_repo = Path(route['journal'])
    intent_path = session_repo.parent / 'intent.json'
    if intent_path.is_symlink() or intent_path.resolve() != intent_path or not intent_path.is_file():
        raise ValueError('The isolated source checkpoint is unavailable')
    intent = json.loads(intent_path.read_bytes())
    if (intent.get('session') != session or intent.get('project') != project
            or supervisor._path(intent.get('source', '')) != str(source_repo)):
        raise ValueError('The isolated checkpoint belongs to a different session')
    source, incoming = ProjectStore(source_repo, project), ProjectStore(session_repo, project)
    base_git, base_dolt = intent['gitHead'], intent['doltCheckpoint']
    source_head, incoming_head = _head(source_repo), _head(session_repo)
    source_position, incoming_position = source.native.scope_position(), incoming.native.scope_position()
    source_dirty = _dirty_names(source_repo)
    if (source.point_at(base_git) != base_dolt or source.point_at(source_head) != source_position[0]
            or incoming.point_at(incoming_head) != incoming_position[0] or incoming.native._working_changes()):
        raise ValueError('Save this session and use matching Git/Dolt checkpoints before preview')
    git_changes = _git_preview(source_repo, session_repo, project, base_git, source_head, incoming_head)
    base = _snapshot(incoming, base_dolt)
    proposed = _snapshot(incoming, incoming_position[0])
    committed = _snapshot(source, source_position[0])
    working = _snapshot(source, working=True)
    merged = rows.reconcile(base, proposed, committed, working, _schema())
    def administrative(snapshot):
        return normalize({name: snapshot[name] for name in TABLES})
    for key in ('saved', 'working'):
        result = merged[key]
        graph.validate(result['dependency_nodes'], result['dependency_edges'])
        graph.validate_history(committed['dependency_nodes'], committed['dependency_edges'],
                               result['dependency_nodes'], result['dependency_edges'])
        graph.validate_history(proposed['dependency_nodes'], proposed['dependency_edges'],
                               result['dependency_nodes'], result['dependency_edges'])
        validate_changed_decisions(administrative(committed), administrative(result))
    if (_head(source_repo) != source_head or _head(session_repo) != incoming_head
            or source.native.scope_position() != source_position or incoming.native.scope_position() != incoming_position
            or _dirty_names(source_repo) != source_dirty
            or _git_preview(source_repo, session_repo, project, base_git, source_head, incoming_head) != git_changes):
        raise ValueError('A source or session snapshot changed during preview; retry in the background')
    return {'status': 'pending', 'reason': 'conflict-checked preview only; publication is not implemented',
            'published': False, 'sourceGit': source_head, 'sessionGit': incoming_head,
            'baseGit': base_git, 'baseDolt': base_dolt, 'sourceDolt': source_position[0],
            'sourceWorking': source_position[1], 'sessionDolt': incoming_position[0],
            'gitPaths': [item['path'] for item in git_changes],
            'savedSnapshotSha256': _digest(merged['saved']), 'workingSnapshotSha256': _digest(merged['working'])}

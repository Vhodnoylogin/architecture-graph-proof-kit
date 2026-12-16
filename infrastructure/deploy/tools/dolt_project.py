"""Version a project's author rows with native or legacy projected working storage."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

import dolt_projection as projection
import dolt_runtime
from dolt_contract import CONTRACT, parse_contract
from dolt_native import DoltNative
from layout import project_path
from storage_io import atomic_write

STORAGE = 'index/db-storage.json'
POINTER = 'index/dolt-head.json'
HASH = re.compile(r'[0-9a-v]{32}')
DESCRIPTOR = {'version': 1, 'backend': 'dolt'}
DIRECT_DESCRIPTOR = {**DESCRIPTOR, 'workingStore': 'dolt'}


def activation_marker(local, pid):
    return local / 'dolt/projects' / pid / 'activation-pending.json'


def _descriptor(project):
    path = project / STORAGE
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    if data not in (DESCRIPTOR, DIRECT_DESCRIPTOR):
        raise ValueError(f'Unsupported database storage descriptor: {path}')
    return data


def descriptor(project):
    return _descriptor(project) is not None


def direct(project):
    return _descriptor(project) == DIRECT_DESCRIPTOR


def mark(project, *, direct=False):
    data = DIRECT_DESCRIPTOR if direct else DESCRIPTOR
    atomic_write(project / STORAGE, json.dumps(data, indent=2) + '\n')


def require_supported_sets(project, local, contract=None):
    definition = project / 'index/db-sets.json'
    if definition.exists():
        sets = json.loads(definition.read_text(encoding='utf-8-sig'))
        names = {name for name in sets if not name.startswith('_')} if isinstance(sets, dict) else None
        if names is None or names != set(contract.legacy_sets if contract else ()):
            raise ValueError('Custom SQLite datasets require an explicit Dolt mapping')
    elif contract and contract.legacy_sets:
        raise ValueError('The native mapping refers to missing legacy datasets')
    from extensions import enabled
    if enabled(project, local, 'data-set'):
        raise ValueError('Enabled data-set extensions require an explicit Dolt mapping')


def checkpoint(text):
    if not text:
        return None
    data = json.loads(text)
    if (not isinstance(data, dict) or data.keys() != {'version', 'commit'}
            or type(data['version']) is not int or data['version'] != 1
            or not isinstance(data['commit'], str) or not HASH.fullmatch(data['commit'])):
        raise ValueError('Invalid Dolt checkpoint in the project journal')
    return data['commit']


def _pending_parents(path):
    pending = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(pending, dict) or pending.keys() != {'before', 'target'}
            or not all(isinstance(value, str) and HASH.fullmatch(value) for value in pending.values())):
        raise ValueError(f'Invalid pending Dolt merge: {path}')
    return pending['before'], pending['target']


def authored_changes(base, projected, live):
    """Replay writes made during fetch/merge only when the incoming version left those rows alone."""
    merged = {}
    for table, spec in projection.TABLES.items():
        def by_key(snapshot):
            return {tuple(row[column] for column in spec.key): row for row in snapshot[table]}
        old, new, current = map(by_key, (base, projected, live))
        for key in old.keys() | current.keys():
            local = current.get(key)
            previous = old.get(key)
            if local == previous:
                continue
            if new.get(key) not in (previous, local):
                raise projection.ProjectionConflict(f'{table}: a row changed locally during Dolt merge')
            if local is None:
                new.pop(key, None)
            else:
                new[key] = local
        merged[table] = list(new.values())
    return projection.normalize(merged)


class ProjectStore:
    def __init__(self, repo, pid, *, provision=False):
        self.repo = Path(repo).resolve()
        self.project = project_path(self.repo, pid)
        self.pid = pid
        self.local = self.repo.parent / 'local'
        self.sqlite = self.local / 'index/index.db'
        self.pending = self.local / 'dolt/projects' / pid / 'projection-pending.json'
        self.native_pending = self.pending.with_name('native-merge-pending.json')
        self.direct = direct(self.project)
        self.contract_revision = None
        self.contract = self._pinned_contract()
        self.origin = self.git('remote', 'get-url', 'origin', check=False).stdout.strip()
        executable = dolt_runtime.binary(self.local)
        if executable is None:
            if not provision:
                raise ValueError('Pinned Dolt is unavailable. Run dolt-install.py and retry.')
            executable = dolt_runtime.install(self.local)
        self.native = DoltNative(executable, self.local, self.pid, contract=self.contract,
                                 allow_dependency_graph=self.direct)

    def git(self, *args, check=True):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=check,
                              capture_output=True, text=True, encoding='utf-8', timeout=15,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _pinned_contract(self):
        path = self.project / CONTRACT
        if path.is_symlink() or path.resolve() != path:
            raise ValueError('Native dataset contract must be a regular project file')
        head = self.git('rev-parse', '--verify', 'HEAD', check=False)
        if not path.exists() and head.returncode:
            return None
        if head.returncode:
            raise ValueError('The native dataset contract must be pinned in Git')
        revision = head.stdout.strip()
        relative = path.relative_to(self.repo).as_posix()
        entry = self.git('ls-tree', '-z', revision, '--', relative).stdout
        if not path.is_file():
            if entry or path.exists():
                raise ValueError('The Git-pinned native dataset contract is missing from the checkout')
            return None
        match = re.fullmatch(r'100(?:644|755) blob ([0-9a-f]+)\t' + re.escape(relative) + r'\0', entry)
        if match is None:
            raise ValueError('The native dataset contract with a schema fingerprint must be pinned in Git')
        storage = (self.project / STORAGE).relative_to(self.repo).as_posix()
        pinned_storage = self.git('show', f'{revision}:{storage}', check=False)
        if not self.direct or pinned_storage.returncode or json.loads(pinned_storage.stdout) != DIRECT_DESCRIPTOR:
            raise ValueError('A Git-pinned native dataset requires a direct Dolt storage descriptor')
        blob = subprocess.check_output(['git', '-C', str(self.repo), 'cat-file', 'blob', match[1]],
                                       timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        # Git may translate LF to CRLF on checkout without changing the declaration.
        if blob.replace(b'\r\n', b'\n') != path.read_bytes().replace(b'\r\n', b'\n'):
            raise ValueError('The native dataset contract differs from the Git snapshot')
        contract = parse_contract(blob)
        if contract.expected_definitions is None:
            raise ValueError('The native dataset contract requires a Git-pinned schema fingerprint')
        self.contract_revision = revision
        return contract

    def point_at(self, rev):
        relative = (self.project / POINTER).relative_to(self.repo).as_posix()
        entry = self.git('ls-tree', '-z', rev, '--', relative).stdout
        if not entry:
            return None
        match = re.fullmatch(r'100(?:644|755) blob ([0-9a-f]+)\t' + re.escape(relative) + r'\0', entry)
        if not match:
            raise ValueError('Dolt checkpoint must be a regular Git file')
        return checkpoint(self.git('cat-file', 'blob', match[1]).stdout)

    def remote_point(self):
        if not self.origin:
            return None
        ref = f'origin/projects/{self.pid}'
        remote = self.git('rev-parse', '--verify', ref, check=False)
        if remote.returncode:
            return None
        return self.point_at(remote.stdout.strip())

    def require_unpublished(self):
        if not self.origin:
            return
        relative = (self.project / STORAGE).relative_to(self.repo).as_posix()
        refs = {f'refs/remotes/origin/projects/{self.pid}'}
        branch = self.git('branch', '--show-current').stdout.strip()
        if branch:
            refs.add(f'refs/remotes/origin/{branch}')
        for ref in sorted(refs):
            if self.git('cat-file', '-e', f'{ref}:{relative}', check=False).returncode == 0:
                raise ValueError('The published Dolt project has no checkpoint in this checkout. '
                                 'Restore the project Git commit with its Dolt checkpoint before deploying.')

    def bootstrap(self):
        if self.direct:
            self._require_retired_projection()
        target = None
        if self.contract:
            if self.git('rev-parse', 'HEAD').stdout.strip() != self.contract_revision:
                raise ValueError('The project checkout advanced during native database attachment')
            require_supported_sets(self.project, self.local, self.contract)
            target = self.point_at(self.contract_revision)
            if target is None:
                raise ValueError('The project snapshot declares a native dataset but has no Dolt checkpoint')
        if not (self.native.repo / '.dolt').exists():
            target = target or self.point_at('HEAD')
            if target:
                if not self.origin:
                    raise ValueError('Dolt clone is missing. Restore pinned data from the project origin.')
                self.native.clone_checkpoint(self.origin, target)
            else:
                self.require_unpublished()
                self.native.initialize()
        else:
            self.native.initialize()
            if target:
                if not self.native.contains(target):
                    raise ValueError('The local Dolt history is missing the pinned checkpoint; synchronize before attaching')
                self.native.graph_snapshot(target)
                self.native.validate_subject_checks(target)
        if self.origin:
            self.native.configure_remote(self.origin)
        if self.direct:
            return
        if not self.sqlite.exists():
            if self.pending.exists():
                raise ValueError('Restore the missing SQLite working copy from backup before completing the pending merge.')
            projection.apply(self.sqlite, projection.empty(), self.native.snapshot())
            projection.bind(self.sqlite, self.pid)
        elif projection.binding(self.sqlite) is None:
            if projection.snapshot(self.sqlite) != self.native.snapshot():
                raise projection.ProjectionConflict('Unbound SQLite contains different author rows. Preserve it before recovering.')
            projection.bind(self.sqlite, self.pid)
        else:
            self.require_bound()

    def _require_retired_projection(self):
        if self.pending.with_name('direct-cutover-pending.json').exists():
            raise ValueError('Dolt cutover is incomplete. Rerun dolt-migrate.py --activate-direct before opening the project.')
        if self.pending.exists():
            raise ValueError('A SQLite projection merge is pending. Complete projection sync before retiring it.')
        for database in (self.sqlite, self.sqlite.with_name('search.db')):
            for suffix in ('', '-wal', '-shm', '-journal'):
                path = database.with_name(database.name + suffix)
                if path.exists() or path.is_symlink():
                    raise ValueError('A previous SQLite database is still present. Run dolt-migrate.py --retire-projection before '
                                     f'opening the direct Dolt project: {path}')

    def require_bound(self):
        if self.direct:
            self._require_retired_projection()
            if not (self.native.repo / '.dolt').is_dir():
                raise ValueError('The local Dolt repository is missing. Restore it using init-project.py before opening it.')
            self.native.initialize()
            return
        if projection.binding(self.sqlite) != self.pid:
            raise projection.ProjectionConflict('SQLite is missing or is not bound to this Dolt project')
        if (self.native.repo / '.dolt').is_dir():
            self.native.graph_snapshot(self.native.head())

    def recover(self, *, allow_merge):
        if self.direct:
            return self._recover_native(allow_merge=allow_merge)
        if not self.pending.exists():
            return
        self.require_bound()
        before, target = _pending_parents(self.pending)
        head = self.native.head()
        if head == before:
            if not allow_merge:
                raise ValueError('Dolt sync is pending. Resume it with save.py --push before saving again.')
            head = self.native.merge_checkpoint(target)
        if not self.native.contains(before, head) or not self.native.contains(target, head):
            raise ValueError('Dolt history no longer matches the pending merge. Preserve both versions before recovery.')
        base = self.native.snapshot(before)
        incoming = self.native.snapshot(head)
        live = projection.snapshot(self.sqlite)
        target_snapshot = authored_changes(base, incoming, live)
        projection.apply(self.sqlite, live, target_snapshot)
        self.pending.unlink()

    def _recover_native(self, *, allow_merge):
        if not self.native_pending.exists():
            return
        self.require_bound()
        before, target = _pending_parents(self.native_pending)
        head = self.native.head()
        if head == before:
            if not allow_merge:
                raise ValueError('A Dolt merge is pending. Resume it with save.py --pull before saving.')
            head = self.native.merge_author_checkpoint(target, before)
        if not self.native.contains(before, head) or not self.native.contains(target, head):
            raise ValueError('Dolt history no longer matches the pending merge. Preserve both revisions before recovery.')
        self.native.assert_clean()
        projection.validate_changed_decisions(self.native.snapshot(before), self.native.snapshot(head))
        self.native.validate_subject_checks(head)
        self.native.validate_graph_merge(head, before, target)
        self.native_pending.unlink()

    def enable_dependency_graph(self):
        """Prepare the optional native graph schema under the project's SaveLock."""
        if not self.direct:
            raise ValueError('Dependency graph writes require the direct Dolt working store')
        self.require_readable()
        require_supported_sets(self.project, self.local, self.contract)
        return self.native.enable_dependency_graph()

    def stage(self, message):
        self.recover(allow_merge=False)
        self.require_bound()
        require_supported_sets(self.project, self.local, self.contract)
        if self.direct:
            return self.native.commit_working(message)
        return self.native.stage(projection.snapshot(self.sqlite), message)

    def receive(self, *, anchor=None):
        self.require_bound()
        self.recover(allow_merge=True)
        target = self.remote_point()
        if target is None:
            return
        stored = self.native.head()
        if self.native.contains(target, stored):
            if anchor and not self.native.contains(anchor, target):
                raise ValueError('The remote Dolt checkpoint is outside the reserved project history')
            return
        if self.direct and self.native.has_author_changes():
            raise ValueError('Incoming Dolt data is newer and local author edits are unpublished. Save them with a message, then synchronize.')
        # A fresh save process needs the same Git URL aliases as bootstrap and publication.
        self.native.configure_remote(self.origin)
        self.native.fetch_checkpoint(target)
        if anchor and not self.native.contains(anchor, target):
            raise ValueError('The remote Dolt checkpoint is outside the reserved project history')
        pending = self.native_pending if self.direct else self.pending
        atomic_write(pending, json.dumps({'before': stored, 'target': target}) + '\n')
        self.recover(allow_merge=True)

    def prepare_publication(self, *, anchor=None):
        require_supported_sets(self.project, self.local, self.contract)
        if self.origin:
            self.native.configure_remote(self.origin)
        self.receive(anchor=anchor)
        head = self.native.head()
        if self.origin and head != self.remote_point():
            self.native.publish_checkpoint(head)
        return self.write_pointer(head)

    def write_pointer(self, head):
        self.native.graph_snapshot(head)
        self.native.validate_subject_checks(head)
        path = self.project / POINTER
        old = checkpoint(path.read_text(encoding='utf-8')) if path.exists() else None
        if old != head:
            atomic_write(path, json.dumps({'version': 1, 'commit': head}, indent=2) + '\n')
        return path

    def check(self, pointer=None):
        if self.direct:
            self.require_bound()
            if self.native_pending.exists():
                raise ValueError('Dolt synchronization is pending')
            if pointer is None:
                self.native.assert_clean()
            else:
                self.native.has_author_changes()
                revision = checkpoint(pointer)
                if revision != self.native.head():
                    raise ValueError('The staged pointer differs from the local Dolt commit')
                self.native.graph_snapshot(revision)
                self.native.validate_subject_checks(revision)
            return
        if self.pending.exists():
            raise ValueError('Dolt projection synchronization is pending')
        self.native.assert_clean()
        self.require_bound()
        if pointer is not None:
            if checkpoint(pointer) != self.native.head():
                raise ValueError('The staged pointer differs from the local Dolt commit')
            return
        if projection.snapshot(self.sqlite) != self.native.snapshot():
            raise ValueError('Local author rows have not been checkpointed in Dolt. Run save.py with a message.')

    def require_checkpoint(self):
        """Only for consumers of immutable pins. Never opens author rows for writing."""
        if not self.direct:
            return self.require_readable()
        if self.native_pending.exists():
            raise ValueError('Recover the pending Dolt merge before reading the checkpoint')
        self.require_bound()
        self.native._working_changes()  # reject unresolved merges, leave both draft layers alone

    def require_readable(self):
        if self.direct:
            if self.native_pending.exists():
                raise ValueError('A Dolt merge is pending. Complete project recovery before opening author data.')
        elif not self.sqlite.is_file() or self.pending.exists():
            raise ValueError('SQLite projection is missing or has a pending Dolt merge. Complete project recovery.')
        self.require_bound()
        if self.direct:
            self.native.has_author_changes()
        published = self.point_at('HEAD')
        if published is not None and not self.native.contains(published):
            raise ValueError('The Git checkout points to newer Dolt data. Synchronize the project before reading.')

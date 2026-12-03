"""Verify and activate Dolt history, or retire one project's SQLite working projection."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

import dolt_projection as projection
import dolt_runtime
from dolt_native import DoltNative
from dolt_project import ProjectStore, activation_marker, checkpoint, descriptor, direct, mark, require_supported_sets
from layout import project_path
from save_lock import SaveLock
from storage_io import atomic_write


def verify_import(source, work, native):
    work.mkdir(parents=True, exist_ok=False)
    backup = work / 'sqlite-backup.db'
    projection.backup(source, backup)
    original = projection.snapshot(backup)
    native.initialize()
    commit = native.stage(original, 'Import existing SQLite author data')
    received = native.snapshot(commit)
    if original != received:
        raise ValueError('Dolt import did not return the exact SQLite author rows')
    rebuilt = work / 'restored.db'
    projection.apply(rebuilt, projection.empty(), received)
    with sqlite3.connect(rebuilt) as database:
        if database.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            raise ValueError('Rebuilt SQLite projection failed integrity_check')
    if projection.snapshot(rebuilt) != original:
        raise ValueError('Dolt checkpoint did not restore the exact author rows')
    report = {'project': native.project_id, 'doltCommit': commit,
              'rowCounts': {name: len(rows) for name, rows in original.items()}}
    atomic_write(work / 'verification.json', json.dumps(report, indent=2) + '\n')
    return report


def preview(repo, project_id, source):
    root = repo.parent / 'local'
    executable = dolt_runtime.binary(root) or dolt_runtime.install(root)
    preview_root = root / 'dolt' / 'migration-previews' / uuid4().hex
    preview_root.mkdir(parents=True)
    native = DoltNative(executable, preview_root, project_id)
    return preview_root, verify_import(source, preview_root / 'verification', native)


def activate(repo, project_id):
    project = project_path(repo, project_id)
    store = ProjectStore(repo, project_id, provision=True)
    with SaveLock(store.local / 'save.lock', report=False):
        pending = activation_marker(store.local, project_id)
        if descriptor(project) and not pending.exists():
            raise ValueError('The project already uses Dolt. Save or synchronize with save.py.')
        cfg = json.loads((store.local / 'paths.json').read_text(encoding='utf-8-sig'))
        if cfg.get('projectId') != project_id or store.git('branch', '--show-current').stdout.strip() != f'projects/{project_id}':
            raise ValueError('Activate the matching current-layout project checkout before migration')
        head = store.git('rev-parse', 'HEAD').stdout.strip()
        if store.origin:
            store.git('fetch', 'origin', f'projects/{project_id}')
            if head != store.git('rev-parse', f'origin/projects/{project_id}').stdout.strip():
                raise ValueError('The local Git branch must match the published project branch before migration')
        export = project / 'index/db-text'
        migration_root = store.local / 'dolt/migrations'
        if pending.exists():
            state = json.loads(pending.read_text(encoding='utf-8'))
            name = state.get('bundle') if isinstance(state, dict) else None
            if (not isinstance(name, str) or not name.startswith(project_id + '-')
                    or Path(name).name != name or state.get('gitHead') != head):
                raise ValueError('The pending activation belongs to a different Git checkout')
            bundle = migration_root / name
            if bundle.resolve() != bundle:
                raise ValueError('Activation backup directory must remain in project-local storage')
            report = json.loads((bundle / 'verification.json').read_text(encoding='utf-8'))
            revision = checkpoint(json.dumps({'version': 1, 'commit': report['doltCommit']}))
            if report['project'] != project_id or store.native.head() != revision:
                raise ValueError('The verified activation and local Dolt checkpoint no longer match')
        else:
            if store.git('status', '--porcelain').stdout.strip():
                raise ValueError('Save or remove working-tree changes before migrating the database')
            if export.resolve() != export or not export.is_dir():
                raise ValueError('A regular legacy database export directory is required')
            require_supported_sets(project, store.local)
            subprocess.run([sys.executable, str(repo / 'infrastructure/deploy/tools/db-export.py'), '--check'],
                           cwd=repo, check=True, timeout=180)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            bundle = migration_root / f'{project_id}-{stamp}-{uuid4().hex}'
            report = verify_import(store.sqlite, bundle, store.native)
            if projection.snapshot(store.sqlite) != store.native.snapshot(report['doltCommit']):
                raise ValueError('SQLite changed during the import. Preserve the backup and retry with writers paused.')
            atomic_write(pending, json.dumps({'gitHead': head, 'bundle': bundle.name}) + '\n')
        if projection.snapshot(store.sqlite) != store.native.snapshot(report['doltCommit']):
            raise ValueError('SQLite changed during the import. Preserve the backup and retry with writers paused.')
        if store.origin:
            store.native.configure_remote(store.origin)
        projection.bind(store.sqlite, project_id)
        if export.exists():
            if export.resolve() != export or (bundle / 'legacy-db-text').exists():
                raise ValueError('Legacy export and migration backup need review before activation')
            export.rename(bundle / 'legacy-db-text')
        elif not (bundle / 'legacy-db-text').is_dir():
            raise ValueError('Cannot find the saved legacy export in the migration bundle')
        mark(project)
        pending.unlink()
    return bundle, report


def local_chat_activity(database):
    known = {*projection.TABLES, 'tools', 'docs', 'tags', 'tag_vocab', '_catalog_meta',
             projection.IDENTITY, '_project_meta_schema', 'sqlite_sequence'}
    unsupported = [name for kind, name in database.execute(
        "SELECT type,name FROM sqlite_schema WHERE type IN ('table','view','trigger')"
    ) if kind != 'table' or name not in known]
    for name, spec in projection.TABLES.items():
        extra = {column[1] for column in database.execute(f'PRAGMA table_info("{name}")')} - set(spec.fields)
        if name == 'chats':
            extra.discard('lastSeen')
        unsupported.extend(f'{name}.{column}' for column in sorted(extra))
    if unsupported:
        raise ValueError('Map custom SQLite data before retiring the projection: ' + ', '.join(unsupported))
    return dict(database.execute('SELECT name, lastSeen FROM chats WHERE lastSeen IS NOT NULL'))


def archive_projection(repo, project_id):
    """Retire a verified projection after writers have stopped, retaining a consistent backup."""
    store = ProjectStore(repo, project_id)
    cfg = json.loads((store.local / 'paths.json').read_text(encoding='utf-8-sig'))
    if (cfg.get('projectId') != project_id
            or store.git('branch', '--show-current').stdout.strip() != f'projects/{project_id}'):
        raise ValueError('Open the owning current-layout project checkout before retiring SQLite')
    if not descriptor(store.project):
        raise ValueError('Activate and verify the Dolt history before retiring the working projection')
    with SaveLock(store.local / 'save.lock', report=False):
        require_supported_sets(store.project, store.local)
        pending = store.local / 'dolt/projects' / project_id / 'direct-cutover-pending.json'
        if store.pending.exists():
            raise ValueError('Finish the pending database merge before retiring SQLite')
        head = store.git('rev-parse', 'HEAD').stdout.strip()
        if not pending.exists():
            if store.git('status', '--porcelain').stdout.strip():
                raise ValueError('Save working-tree changes before retiring SQLite')
            if store.origin:
                store.git('fetch', 'origin', f'projects/{project_id}')
                remote = f'origin/projects/{project_id}'
                if store.git('merge-base', '--is-ancestor', remote, head, check=False).returncode:
                    raise ValueError('Synchronize the project Git branch before retiring SQLite')
        native_head = store.native.head()
        published = store.point_at(head)
        if not published:
            raise ValueError('Restore the Dolt checkpoint named by Git before retiring SQLite')
        if not store.native.contains(published, native_head):
            if not direct(store.project) or not store.origin:
                raise ValueError('Restore the Dolt checkpoint named by Git before retiring SQLite')
            store.native.configure_remote(store.origin)
            store.native.fetch_checkpoint(published)
            if not store.native.contains(native_head, published):
                raise ValueError('The local and published Dolt histories diverged. Reconcile them before retiring SQLite.')
        store.native.assert_clean()
        native_rows = store.native.snapshot(native_head)
        digest = sha256(json.dumps(native_rows, ensure_ascii=False, sort_keys=True,
                                   separators=(',', ':')).encode()).hexdigest()
        roots = store.local / 'dolt/migrations'
        if roots.resolve() != roots:
            raise ValueError('Retirement backup must remain within project-local storage')
        active = [store.sqlite.with_name(name + suffix) for name in ('index.db', 'search.db')
                  for suffix in ('', '-wal', '-shm', '-journal')]
        if any(path.is_symlink() for path in active):
            raise ValueError('Move linked SQLite files into verified project-local storage before retirement')
        if pending.exists():
            state = json.loads(pending.read_text(encoding='utf-8'))
            bundle_name = state.get('bundle') if isinstance(state, dict) else None
            if (not isinstance(bundle_name, str) or Path(bundle_name).name != bundle_name
                    or not bundle_name.startswith(f'{project_id}-direct-')
                    or state.get('gitCommit') != head or state.get('doltCommit') != native_head
                    or state.get('sha256') != digest):
                raise ValueError('Pending retirement belongs to different inputs; preserve both states')
            bundle = roots / bundle_name
        else:
            if direct(store.project) and not any(path.exists() for path in active):
                return None, {'project': project_id, 'doltCommit': native_head, 'alreadyDirect': True}
            if store.sqlite.resolve() != store.sqlite or projection.binding(store.sqlite) != project_id:
                raise ValueError('Require the SQLite projection bound to this project before retiring it')
            if projection.snapshot(store.sqlite) != native_rows:
                raise ValueError('SQLite contains different author rows. Save or reconcile them before retrying.')
            bundle = roots / f'{project_id}-direct-{uuid4().hex}'
            bundle.mkdir(parents=True)
            projection.backup(store.sqlite, bundle / 'sqlite-backup.db')
            state = {'project': project_id, 'bundle': bundle.name, 'gitCommit': head,
                     'doltCommit': native_head, 'sha256': digest,
                     'rowCounts': {name: len(rows) for name, rows in native_rows.items()}}
        backup = bundle / 'sqlite-backup.db'
        if bundle.resolve() != bundle or backup.resolve() != backup or projection.snapshot(backup) != native_rows:
            raise ValueError('The retirement backup does not match the verified native rows')
        with closing(sqlite3.connect(backup.as_uri() + '?mode=ro', uri=True)) as database:
            if database.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise ValueError('The retirement backup failed SQLite integrity check')
            activity = local_chat_activity(database)
        activity_path = pending.with_name('chat-activity.json')
        if activity_path.exists() and json.loads(activity_path.read_text(encoding='utf-8')) != activity:
            raise ValueError('Existing Dolt chat activity differs from the backup; reconcile it before retrying')
        if store.sqlite.exists() and projection.snapshot(store.sqlite) != native_rows:
            raise ValueError('SQLite changed during backup. Pause writers and reconcile before retrying.')
        if not pending.exists():
            atomic_write(pending, json.dumps(state, indent=2) + '\n')
        for path in active:
            if path.exists():
                destination = bundle / ('retired-' + path.name)
                if path.resolve() != path or destination.exists():
                    raise ValueError(f'Unsafe or repeated retirement of {path}; preserve both copies for review')
                path.rename(destination)
        if any(path.exists() for path in active):
            raise ValueError('An older writer recreated a SQLite file. Pause it before completing the cutover.')
        if activity and not activity_path.exists():
            atomic_write(activity_path, json.dumps(activity, ensure_ascii=False, indent=2) + '\n')
        mark(store.project, direct=True)
        atomic_write(bundle / 'verification.json', json.dumps(state, indent=2) + '\n')
        pending.unlink()
    return bundle, state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-id', required=True, help='ID of the owning project')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--preview', type=Path, metavar='SQLITE', help='Verify a source file without switching a project')
    mode.add_argument('--activate', action='store_true', help='Prepare one checked-out project for the next save')
    mode.add_argument('--activate-direct', '--retire-projection', action='store_true',
                      help='Retire a checked-out Dolt project’s working SQLite projection after verification')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    try:
        if args.activate_direct:
            bundle, report = archive_projection(repo, args.project_id)
        elif args.activate:
            bundle, report = activate(repo, args.project_id)
        else:
            bundle, report = preview(repo, args.project_id, args.preview.resolve())
        print(json.dumps({**report, 'bundle': str(bundle) if bundle else None,
                          'activationPrepared': args.activate}, indent=2))
        if args.activate:
            print('Save and synchronize the prepared migration with save.py. The original SQLite remains in place.')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, sqlite3.Error) as error:
        print(f'Migration stopped: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Disabled experiment: gather task and owner inputs from the live local journal.

This is not wired into a hook or admission. A future caller must supply `session` from
the trusted hook event, not from model input. The coordinator still decides meaning.
"""
from importlib import import_module
from contextlib import nullcontext
from pathlib import Path

import cycle_supervisor as supervisor
from dolt_project import ProjectStore
import experimental_primary_authority as authority
from layout import project_relative
from package_runtime import snapshot_members
import product_bootstrap as bootstrap
import product_plan
from product_authority import REQUIREMENTS, configured
from save_lock import SaveLock


def _index_blob(repo, path, *, package, allow_new=False):
    cli = import_module('dependency-graph')
    result = cli.git(repo, 'ls-files', '--stage', '-z', '--', path).stdout
    tracked = cli.git(repo, 'ls-tree', '-z', 'HEAD', '--', path).stdout
    if not result:
        if tracked:
            raise ValueError(f'Owner baseline file was deleted from the Git index: {path}')
        if package is not None:
            return package
        raise ValueError(f'Owner baseline file is missing from the Git index: {path}')
    records = result.split(b'\0')
    if len(records) != 2 or records[-1] != b'':
        raise ValueError(f'Owner baseline file has unmerged index entries: {path}')
    header, name = records[0].split(b'\t', 1)
    mode, oid, stage = header.split()
    if mode not in (b'100644', b'100755') or stage != b'0' or name.decode('utf8') != path:
        raise ValueError(f'Owner baseline file is not regular in the Git index: {path}')
    if (not tracked and not allow_new) or (tracked and tracked.split(b' ', 1)[0] != mode):
        raise ValueError(f'Owner baseline Git index mode or tracked identity changed: {path}')
    if int(cli.git(repo, 'cat-file', '-s', oid.decode('ascii')).stdout) > cli.MAX_FILE:
        raise ValueError(f'Owner baseline index input exceeds 1 MiB: {path}')
    return cli.git(repo, 'cat-file', 'blob', oid.decode('ascii')).stdout


def _working_file(repo, project, name):
    requirements = product_plan.tools()[1]
    path = requirements.scoped_path(repo, project, name)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise ValueError(f'Owner or technical input is unavailable or indirect: {name}')
    return path.read_bytes()


def collect(repo, project, *, session, product, checkout, plan_id, sessions, source, decision,
            under_save_lock=False, allow_dirty=False):
    """Collect direct evidence; only internal callers holding the save lock may set under_save_lock."""
    repo = Path(supervisor._path(repo))
    checkout = Path(supervisor._path(checkout))
    targets = supervisor.protected_targets()
    if not supervisor.enabled(repo, project):
        raise ValueError('The journal is not enrolled in the supervisor')
    target = bootstrap._product(repo, project, targets, product, checkout)
    bootstrap._started(session, target)
    gate = import_module('product-gate')
    product_checkout = gate.Checkout(checkout)
    base = product_checkout.head()
    if not allow_dirty and not product_checkout.clean():
        raise ValueError('Use the exact clean product checkout')
    if not isinstance(plan_id, str) or not supervisor.ID.fullmatch(plan_id) or ':' in plan_id:
        raise ValueError('Use a valid plan identifier')
    cli = import_module('dependency-graph')
    active, _ = cli.active_project(repo)
    if active != project:
        raise ValueError('Use the active project journal branch')
    store = ProjectStore(repo, project)
    with (nullcontext() if under_save_lock else SaveLock(store.local / 'save.lock', report=False)):
        store.require_readable()
        head = cli.commit_sha(repo, 'HEAD')
        owner = configured(repo, project)
        pin = owner.get('commit')
        if not pin or cli.git(repo, 'merge-base', '--is-ancestor', pin, head, check=False).returncode:
            raise ValueError('Use the exact enrolled owner commit in the current journal history')
        plan_path = repo / project_relative(project) / product_plan.DIRECTORY / (plan_id + '.json')
        plan = product_plan.read_plan(repo, project, plan_path)
        if plan['product'] != product:
            raise ValueError('The plan belongs to a different product')
        raw, _ = product_plan._document(repo, project, plan_path, '.json')
        manifest = project_relative(project) + '/' + REQUIREMENTS
        locks = ['architecture-lock.json', project_relative(project) + '/index/extension-lock.json']
        if cli.git(repo, 'diff', '--cached', '--name-only', '-z', head, '--', *locks).stdout:
            raise ValueError('Package pins changed in the index; finish the package operation first')
        requirements = product_plan.tools()[1]
        def referenced(raw):
            entries = requirements.load_entries(repo, project, raw)
            return {name for entry in entries.values() for name in [entry['document'], *entry['sources']]}
        with snapshot_members(repo, pin, project) as baseline, snapshot_members(repo, head, project) as current:
            old_manifest = cli.snapshot_input(repo, pin, manifest, baseline)
            old = requirements.load_entries(repo, project, old_manifest)
            names = {name for entry in old.values() for name in [entry['document'], *entry['sources']]}
            old_files = {name: cli.snapshot_input(repo, pin, name, baseline) for name in names}
            commit_manifest = cli.snapshot_input(repo, head, manifest, current)
            commit_files = {name: cli.snapshot_input(repo, head, name, current)
                            for name in names | referenced(commit_manifest)}
            index_manifest = _index_blob(repo, manifest, package=current(manifest, cli.MAX_FILE))
            index_files = {name: _index_blob(repo, name, package=current(name, cli.MAX_FILE), allow_new=name not in names)
                           for name in names | referenced(index_manifest)}
        working_manifest = _working_file(repo, project, manifest)
        working_files = {name: _working_file(repo, project, name)
                         for name in names | referenced(working_manifest)}
        views = {'commit': {'manifest': commit_manifest, 'files': commit_files},
                 'index': {'manifest': index_manifest, 'files': index_files},
                 'working': {'manifest': working_manifest, 'files': working_files}}
        technical = {project_relative(project) + '/' + product_plan.DIRECTORY + '/' + plan_id + '.json': raw}
        for model in plan['models']:
            for name in (model['contract'], model['candidate'], model['negative'], *model['evidence']):
                path = project_relative(project) + '/' + name
                technical[path] = _working_file(repo, project, path)
        if 'architecture' in plan:
            for name in ('model', 'proofs'):
                path = project_relative(project) + '/' + plan['architecture'][name]
                technical[path] = _working_file(repo, project, path)
        record = authority.issue(
            repo=repo, project=project, sessions=sessions, source=source,
            consumer={'session': session, 'product': product, 'checkout': str(checkout), 'productCommit': base},
            owner_commit=pin, baseline_manifest=old_manifest, baseline_files=old_files, views=views,
            plan_bytes=raw, technical_files=technical, decision=decision)
        with snapshot_members(repo, head, project) as current:
            if (_index_blob(repo, manifest, package=current(manifest, cli.MAX_FILE)) != index_manifest
                    or any(_index_blob(repo, name, package=current(name, cli.MAX_FILE), allow_new=name not in names) != value
                           for name, value in index_files.items())
                    or cli.git(repo, 'diff', '--cached', '--name-only', '-z', head, '--', *locks).stdout):
                raise ValueError('The owner index changed while collecting authority evidence')
        if (cli.commit_sha(repo, 'HEAD') != head or configured(repo, project) != owner
                or product_checkout.head() != base or (not allow_dirty and not product_checkout.clean())
                or product_plan._document(repo, project, plan_path, '.json')[0] != raw
                or _working_file(repo, project, manifest) != working_manifest
                or any(_working_file(repo, project, name) != value for name, value in working_files.items())
                or any(_working_file(repo, project, name) != value for name, value in technical.items())):
            raise ValueError('The task inputs changed while collecting authority evidence')
        bootstrap._started(session, target)
        return record


def replay(record, *args, **kwargs):
    """Replay on the same live session and current, independently collected inputs."""
    if collect(*args, **kwargs) != record:
        raise ValueError('The task or its authority evidence changed')
    return record

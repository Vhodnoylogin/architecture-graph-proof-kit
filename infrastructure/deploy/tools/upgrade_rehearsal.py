"""Rehearse a trusted package update on a real journal without activating it."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

import dependency_graph as graph
from dolt_project import ProjectStore
import dolt_runtime
from durable_file import durable_bytes
from federated_graph_sources import GitTree, MANIFEST
from federated_graph_store import Store, journal_head
from layout import project_relative
import package_runtime as packages
import session_drafts
import upgrade_references


TOOLS = Path('infrastructure/deploy/tools')


def _save(path, record):
    durable_bytes(path, packages.encode(record).encode('utf8'))


def _git(repo, *args):
    return packages.git(repo, *args, timeout=180).stdout


def _digest(value):
    return packages.digest(graph.compact(value).encode('utf8'))


def _inputs(local, pid):
    # Do not export client secrets, profile settings or product worktrees.
    files = [local / 'graph-bindings' / (pid + '.json')]
    files.extend(local/'product-authority'/(pid+suffix) for suffix in
                 ('.json','.allowed-signers','.products.allowed-signers'))
    files.extend(sorted((local / 'product-identities').glob('*.json')))
    for path in files:
        if path.resolve() != path or path.is_symlink():
            raise ValueError('Use direct graph binding and identity files')
    return {p.relative_to(local): p.read_bytes() for p in files if p.is_file()}


def _snapshot(repo, pid, drafts):
    if _git(repo, 'branch', '--show-current').decode().strip() != project_relative(pid):
        raise ValueError('Select the active project branch')
    store = ProjectStore(repo, pid)
    if not store.direct or not (store.native.repo / '.dolt').is_dir() or store.native_pending.exists():
        raise ValueError('Rehearsal needs an attached direct Dolt journal without a pending merge')
    if not (store.native.home / '.dolt/config_global.json').is_file():
        raise ValueError('Initialize the source session before rehearsal')
    from experimental_checkpoint_lfs import migration_profile
    with migration_profile():
        state = session_drafts._snapshot(repo, drafts, time.monotonic() + 60, [0])
    position = store.native.retained_position()
    if store.point_at(state['head']) != position['base']:
        raise ValueError('Recheck the Git and Dolt checkpoint pair after the concurrent save')
    from federated_graph import local_store
    published = local_store(repo, pid)
    generation = published.current()
    if generation:
        published.get(generation)
    inputs = _inputs(store.local, pid)
    config = store.local / 'paths.json'
    state.update(dolt=position, generation=generation, pendingDolt=bool(store.native._working_changes()),
                 index=packages.digest(_git(repo, 'ls-files', '--stage', '-z')),
                 bindings={k.as_posix(): packages.digest(v) for k, v in inputs.items()},
                 settings=packages.file_digest(config) if config.is_file() else None)
    if journal_head(repo) != state['head']:
        raise ValueError('Journal moved during capture')
    return state, inputs, store.native


def _check_destination(root, repo, releases, inputs, pid, archive=None):
    data = inputs.get(Path('graph-bindings') / (pid + '.json'), b'{}')
    bindings = graph.parse(data.decode('utf-8-sig'))
    if not isinstance(bindings, dict) or not all(isinstance(v, str) and Path(v).is_absolute()
                                                for v in bindings.values()):
        raise ValueError('Use absolute product bindings')
    from workspace_layout import direct, key
    direct(root)
    internal = root.parent == repo.parent/'local/recovery/rehearsals'
    if internal:
        key(root.name)
    protected = [repo if internal else repo.parent, releases, Path(__file__).resolve().parents[3],
                 *(Path(v).resolve() for v in bindings.values())]
    if archive:
        protected.append(Path(archive[0]).resolve())
    if root.exists() or root.is_symlink() or any(root.is_relative_to(p) for p in protected):
        raise ValueError('Use a new private rehearsal directory in local/recovery/rehearsals/ID or an independent directory outside session, products and releases')


def _import(repo, dest, pid, head):
    # Independent objects and refs. No origin, checkout sharing or source-side hooks.
    dest.mkdir(parents=True)
    _git(dest, 'init', '-q', '-b', project_relative(pid))
    if Path(_git(dest, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != dest:
        raise ValueError('Rehearsal repository redirected outside the new directory')
    _git(dest, 'fetch', '--no-tags', '--no-recurse-submodules', repo.as_uri(), head)
    _git(dest, 'sparse-checkout', 'set', '--cone', project_relative(pid))
    _git(dest, 'checkout', '-q', '-b', project_relative(pid), head)
    if journal_head(dest) != head or _git(dest, '--no-optional-locks', 'status', '--porcelain'):
        raise ValueError('Could not recover the exact clean journal revision')


def _stage(dest, pid, pin, releases, head):
    packages.update_checkout(dest, pin, releases, pid)
    paths = _git(dest, 'diff', '--cached', '--name-only', '-z')
    if paths != packages.LOCK.encode() + b'\0':
        raise ValueError('A core update must stage exactly the changed architecture pin')
    _git(dest, '-c', 'user.name=AGPK rehearsal', '-c', 'user.email=rehearsal@local.invalid',
         'commit', '-qm', 'Rehearse a core package update')
    if (_git(dest, 'diff', '--name-only', '-z', head, 'HEAD') != paths or
            _git(dest, 'rev-parse', 'HEAD^').decode().strip() != head or packages.read_pin(dest) != pin):
        raise ValueError('Rehearsal changed project data or the expected commit parent')


def _cli(repo, script, *args):
    # Run each version's installed reader, never the orchestrator's substitute.
    result = subprocess.run([sys.executable, '-B', str(repo / TOOLS / script), *args],
                            cwd=repo, stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError(f'{script} failed in {repo.parent.name}: ' +
                         result.stderr.decode('utf8', 'replace')[-600:])
    return graph.parse(result.stdout)


def _semantic_graph(full, revision, pid, database):
    # Only references to the current journal commit may differ across package versions.
    info = full['sources']['journal']
    if (info['commit'], info['project'], info['doltRevision']) != (revision, pid, database):
        raise ValueError('Regenerated graph selected a different journal checkpoint')
    info['commit'] = None
    # The completion reader stamps the journal revision it inspected. Verify
    # that stamp before comparing all product, evidence and database pins.
    for item in full.get('completions', []):
        if (not isinstance(item, dict) or item.get('journalCommit') != revision
                or item.get('doltRevision') != database):
            raise ValueError('Completion provenance differs from the selected journal checkpoint')
        item['journalCommit'] = None
    for edge in full['origins']['edges']:
        for ref in edge['origins']:
            if ref['kind'] == 'manifest' and ref['owner'] == 'journal:' + pid:
                if ref['revision'] != revision:
                    raise ValueError('Manifest edge provenance differs from the selected commit')
                ref['revision'] = None
    return _digest(full)


def _restore(repo, pid, releases, backup, executable, inputs, database):
    head = journal_head(repo)
    local = repo.parent / 'local'
    packages.install_projection(repo, pid, releases)
    packages.verify_projection(repo, pid)
    for path, raw in inputs.items():
        durable_bytes(local / path, raw)
    _, _, runtime = dolt_runtime._release(local)
    runtime.parent.mkdir(parents=True)
    shutil.copy2(executable, runtime)
    store = ProjectStore(repo, pid)
    native = store.native
    native.repo.parent.mkdir(parents=True)
    native._run('clone', '--branch', 'working', '--single-branch', backup.as_uri(),
                str(native.repo), cwd=local, timeout=180)
    if native.head() != database or store.point_at(head) != database:
        raise ValueError('Cold restore lost the pinned database revision')
    native.assert_clean()
    native.validate_subject_checks(database)
    local_graph = _cli(repo, 'dependency-graph.py', 'show')
    tree = GitTree(repo, head)
    manifest = tree.entry(project_relative(pid) + '/' + MANIFEST)
    if manifest:
        report = _cli(repo, 'federated-graph.py', 'refresh')
        storage = Store(local / 'federated-graphs' / pid, pid)
        gen = storage.current()
        if gen != report['generation']:
            raise ValueError('Cannot read back the rehearsed graph')
        envelope = storage.get(gen)
        if envelope['journalCommit'] != head:
            raise ValueError('Graph does not belong to the rehearsed journal')
        full = envelope['graph']
        view = envelope['view']
        visible = _digest({k: view[k] for k in ('nodes', 'edges', 'edgeBundles', 'groups')})
        # Reconstruct only the missing journal layer for a legacy reader.
        # New readers must return exactly what the selected Git tree contains.
        import federated_journal
        expected = federated_journal.load(tree, pid, {n['id'] for n in full['nodes']})
        integrated = 'journalGraph' in full
        if (expected is not None and not integrated
                and (repo / TOOLS / 'federated_journal.py').is_file()):
            raise ValueError('The installed journal reader omitted the pinned index')
        if integrated and full['journalGraph'] != expected:
            raise ValueError('Journal graph projection differs from the pinned index')
        if expected is not None:
            full['journalGraph'] = expected
        digest = _semantic_graph(full, head, pid, database)
        products = [pin['id'] for pin in full['sources']['products']]
    else:
        gen, full, products, visible = None, local_graph, [], None
        digest = _digest(full)
    if (journal_head(repo) != head or _git(repo, '--no-optional-locks', 'status', '--porcelain')
            or native.head() != database):
        raise ValueError('The installed reader changed the restored checkpoint')
    native.assert_clean()
    check = dict(dolt=database, nativeGraph=_digest(local_graph), graph=digest, visible=visible,
                 nodes=len(full['nodes']), edges=len(full['edges']), products=products)
    stage = dict(head=head, generation=gen, checked=check)
    if manifest and expected is not None:
        stage['journalIntegrated'] = integrated
        check['journal'] = dict(nodes=len(expected['nodes']), edges=len(expected['edges']),
                                issues=len(expected['issues']), sha256=_digest(expected))
    return stage, full['nodes']


def _compare(before, after, rollback, original, reread):
    if before['checked'] != after['checked'] or before != rollback:
        raise ValueError('Updated or rollback graph differs from the saved original')
    if before.get('journalIntegrated') and not after.get('journalIntegrated'):
        raise ValueError('The new reader would lose journal graph integration')
    if original != reread:
        raise ValueError('Concurrent journal changes detected. Rehearse the new state in a new directory.')


def _verify_drafts(folder, snapshot):
    for change in snapshot['changes']:
        for entry in [*change['index'], change['working']]:
            if 'sha256' in entry:
                path = folder / 'blobs' / entry['sha256']
                if path.resolve() != path or packages.file_digest(path) != entry['sha256']:
                    raise ValueError('Captured draft content changed')


def _restore_git_drafts(repo, pid, folder, state):
    """Rebuild both layers in an independent checkout of the original commit."""
    if not state['changes']:
        return {'status': 'empty', 'paths': 0}
    for change in state['changes']:
        if (change['working']['kind'] not in ('file', 'missing')
                or any(row['stage'] or row['mode'] == '120000' for row in change['index'])):
            return {'status': 'manual', 'reason': 'link-or-conflict'}
    dest = folder / 'replay'
    if dest.exists() or dest.is_symlink():
        raise ValueError('Use a fresh private draft replay directory')
    _import(repo, dest, pid, state['head'])

    _apply_drafts(dest, folder, state)
    from experimental_checkpoint_lfs import migration_profile
    with migration_profile():
        actual = session_drafts._snapshot(dest, folder / 'readback', time.monotonic()+60, [0])
    if (actual != {k: state[k] for k in ('head','changes')}
            or packages.digest(_git(dest, 'ls-files', '--stage', '-z')) != state['index']):
        raise ValueError('Restored Git index or working drafts differ from capture')
    return dict(status='verified', paths=len(actual['changes']), index=state['index'],
                snapshot=_digest(actual))


def _apply_drafts(dest, folder, state):
    """Restore only into an independent, freshly imported clean checkout."""
    from workspace_layout import child
    if _git(dest, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError('Restore into an empty checkout without additional drafts')
    for entry in state['changes']:
        if (entry['working']['kind'] not in ('file','missing') or
                any(row['stage'] or row['mode'] not in ('100644','100755') for row in entry['index'])):
            raise ValueError('Preserve indirect or conflicting draft paths for manual recovery')
        target = child(dest, entry['path'])
        if target.exists() and (not target.is_file() or target.stat().st_nlink!=1 or
                not _git(dest,'ls-files','--',entry['path'])):
            raise ValueError('Do not replace untracked or shared files during draft restore')

    def content(entry):
        raw = child(folder, 'blobs/' + entry['sha256']).read_bytes()
        if len(raw) != entry['bytes'] or packages.digest(raw) != entry['sha256']:
            raise ValueError('Captured draft content changed')
        return raw

    for change in state['changes']:
        name = change['path']
        target = child(dest, name)
        if change['index']:
            row, = change['index']
            oid = packages.git(dest, 'hash-object', '-w', '--stdin', data=content(row)).stdout.strip().decode()
            if oid != row['oid']:
                raise ValueError('Draft index object mismatch')
            _git(dest, 'update-index', '--add', '--cacheinfo', row['mode'], oid, name)
        else:
            _git(dest, 'update-index', '--force-remove', '--', name)
        work = change['working']
        if work['kind'] == 'missing':
            target.unlink(missing_ok=True)
        else:
            durable_bytes(target, content(work))
            target.chmod(work['mode'] & 0o777)


def _restore_native_drafts(folder, backup, executable, pid, expected):
    """Check the actual saved working set independently of committed graph readers."""
    from dolt_native import DoltNative, WORK_BRANCH
    from workspace_layout import direct
    local = direct(folder / 'native-replay')
    local.mkdir(mode=0o700, exist_ok=False)
    native = DoltNative(executable, local, pid)
    native.repo.parent.mkdir(parents=True)
    # The CLI selects the default branch during restore. Only configure the
    # new DoltNative instance's private DOLT_ROOT_PATH.
    native._run('config', '--global', '--add', 'init.defaultbranch', WORK_BRANCH, cwd=local)
    native._run('backup', 'restore', direct(backup).as_uri(), native.repo.name,
                cwd=native.repo.parent, timeout=300)
    actual = native.retained_position()
    if actual != expected:
        raise ValueError('Recovered Dolt base, staged or working root differs from capture')
    return dict(status='verified', position=actual)


def rehearse(repo, pid, pin, release_dir, output, *, archive=None, relocate=False):
    """Materialize before, candidate and rollback. Keep the receipt outside the running project."""
    if {k.upper(): v for k, v in os.environ.items() if k.upper().startswith('GIT_')} != CLEAN_GIT:
        raise ValueError('Run the isolated upgrade CLI without inherited Git overrides')
    repo, releases = Path(repo).resolve(strict=True), Path(release_dir).resolve(strict=True)
    root = Path(output).absolute()
    if root.resolve() != root:
        raise ValueError('Use a direct path to the rehearsal output')
    project_relative(pid)
    if not (repo / '.git').exists():
        raise ValueError('Use the journal checkout root')
    _check_destination(root, repo, releases, _inputs(repo.parent / 'local', pid), pid, archive)
    if archive:
        GitTree(*archive)
    packages.validate_pin(pin, 'architecture')
    head = journal_head(repo)
    original = packages.preflight(repo, head, pid, releases)
    if relocate and pin != original[0]:
        raise ValueError('Relocation must keep the current package')
    if not relocate and pin == original[0]:
        raise ValueError('Select a different candidate package')
    with packages.package(pin, releases):
        pass
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    drafts = root / 'drafts'
    state, inputs, native = _snapshot(repo, pid, drafts)
    if state['head'] != head:
        raise ValueError('Journal changed since package preflight')
    _save(drafts / 'snapshot.json', state)
    backup = root / 'database'
    backup.mkdir()
    native._run('backup', 'sync-url', backup.as_uri(), timeout=300)
    db = state['dolt']['base']
    stages = {}
    for name in ('before', 'candidate', 'rollback'):
        dest = root / name / 'journal'
        _import(repo, dest, pid, head)
        if name == 'candidate' and not relocate:
            _stage(dest, pid, pin, releases, head)
        step, nodes = _restore(dest, pid, releases, backup, native.executable, inputs, db)
        stages[name] = step
        if name == 'candidate':
            refs = upgrade_references.audit(dest, pid, step['head'], nodes, archive=archive)
        _save(dest.parent / 'check.json', step)
    _verify_drafts(drafts, state)
    if graph.parse((drafts / 'snapshot.json').read_bytes()) != state:
        raise ValueError('The stored draft manifest changed')
    git_replay = _restore_git_drafts(repo, pid, drafts, state)
    native_replay = _restore_native_drafts(drafts, backup, native.executable, pid, state['dolt'])
    reread, _, _ = _snapshot(repo, pid, drafts)
    _compare(stages['before'], stages['candidate'], stages['rollback'], state, reread)
    from product_baselines import inspect
    result = dict(version=1, status='rehearsed', scope='committed-checkpoint-only',
                  workflowReadiness=inspect(root/'candidate'/'journal',pid),
                  activated=False, activationReady=False,
                  draftRestoreVerified=(git_replay['status'] in ('verified', 'empty')
                                        and native_replay['position'] == state['dolt']),
                  doltDraftReplay=native_replay,
                  gitDraftReplay=git_replay,
                  project=pid, stages=stages, pendingDolt=state['pendingDolt'],
                  publishedGenerationMatches=state['generation'] == stages['before']['generation'],
                  originalPackages=original, candidatePackage=pin, sourceSnapshotSha256=_digest(state),
                  pendingGitPaths=len(state['changes']), sourcePosition=state['dolt'],
                  sourceGeneration=state['generation'], references=refs)
    if relocate:
        if stages['before'] != stages['candidate']:
            raise ValueError('Relocation changed journal identity')
        result['operation'] = 'relocate'
    _save(root / 'receipt.json', result)
    return result


CLEAN_GIT = dict(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                 GIT_ALLOW_PROTOCOL='file', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0',
                 GIT_OPTIONAL_LOCKS='0', GIT_LFS_SKIP_SMUDGE='1')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repo', 'release-dir', 'architecture', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--project', required=True)
    parser.add_argument('--archive', nargs=2, metavar=('JOURNAL', 'COMMIT'),
                        help='Resolve historical references against this exact archived Git revision')
    parser.add_argument('--relocate',action='store_true')
    args = parser.parse_args(argv)
    try:
        # Eliminate inherited Git index, URL rewrite, template and hook overrides in this CLI process.
        packages.restrict_transport('file', dict(os.environ))
        for key in list(os.environ):
            if key.upper().startswith('GIT_'):
                del os.environ[key]
        os.environ.update(CLEAN_GIT)
        result = rehearse(args.repo, args.project, graph.parse(args.architecture.read_bytes()),
                          args.release_dir, args.output, archive=args.archive, relocate=args.relocate)
        print(packages.encode(result), end='')
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()

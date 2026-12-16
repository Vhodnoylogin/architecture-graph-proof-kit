"""Save a reviewed subset of an active journal without staging its other drafts."""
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
    from dependency_graph import parse
    data = parse(path.read_text(encoding='utf-8-sig'))
    if (not isinstance(data, dict) or set(data) not in ({'version', 'gitHead', 'paths'},
                                                       {'version', 'gitHead', 'paths', 'dolt'},
                                                       {'version', 'gitHead', 'paths', 'preserveDolt'},
                                                       {'version', 'gitHead', 'paths', 'preserveDolt', 'reviewedFiles'})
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
    if 'preserveDolt' in data:
        roots = data['preserveDolt']
        if (not isinstance(roots, dict) or set(roots) != {'base', 'staged', 'working'}
                or not all(is_hash(value, DOLT_HASH) for value in roots.values())):
            raise ValueError('Preserving database drafts requires their exact base, staged and working roots')
        if 'reviewedFiles' in data:
            _review_digest(data['paths'], data['reviewedFiles'])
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


def check_retained(store, base, roots):
    if store is None or not store.direct:
        raise ValueError('Preserving database drafts requires direct Dolt')
    if store.point_at(base) != roots['base'] or store.native.retained_position() != roots:
        raise ValueError('The retained Dolt base, staged or working roots changed')


# Per-invocation Git config is inherited by the native pre-commit child; no
# worktree or repository configuration is changed and a crash leaves no marker.
RETAINED_CONFIG = 'agpk.retainGraphDolt'


def _review_digest(paths, reviewed):
    from dependency_graph import DIGEST, compact, digest

    if (not isinstance(reviewed, dict) or set(paths) != set(reviewed)
            or not all(is_hash(value, DIGEST) for value in reviewed.values())):
        raise ValueError('Bind each reviewed report and graph path to its SHA-256')
    return digest(compact(reviewed).encode())


def _retained_report(project, paths):
    prefix = project_relative(project) + '/'
    if paths and all(re.fullmatch(re.escape(prefix)+r'knowledge/owner-approvals/[a-z0-9][a-z0-9-]{0,95}\.json',p)
                     for p in paths):
        return None
    if paths == [prefix + 'index/graph-sources.json']:
        return None
    name = prefix + 'index/journal-graph.json'
    reports = [p for p in paths if re.fullmatch(
        re.escape(prefix)+r'knowledge/task-results/task-[0-9a-f]{32}\.json', p)]
    if len(reports)==1 and set(paths) in ({name,reports[0]}, {name,reports[0],prefix+'index/graph-sources.json'}):
        return None, reports[0], name
    if len(paths) == 2 and name in paths:
        report = next((p for p in paths if p != name), '')
        match = re.fullmatch(prefix + r'chats/([a-z0-9][a-z0-9-]{0,95})/report\.md', report)
        if match:
            return match[1], report, name
    raise ValueError('A retained Dolt declaration is restricted to the graph manifest or one journal report pair')


def _task_delta(tree, project, report, graph, files):
    """Allow exactly one new task leaf and its references, with owned pin updates."""
    from dependency_graph import parse, digest, compact, COMMIT
    from federated_graph_sources import validate_manifest
    prefix = project_relative(project)+'/'
    key = report.rsplit('/',1)[-1][:-5]
    if tree.entry(report) is not None:
        raise ValueError('Task evidence is create-only')
    data = parse(files[report])
    if not isinstance(data,dict):
        raise ValueError('Invalid task report')
    products = data.get('products')
    artifacts = data.get('artifacts')
    contexts = data.get('context')
    if (not isinstance(products,dict) or not isinstance(data.get('features'),dict)
            or set(data['features'])!=set(products)
            or not isinstance(contexts,dict) or not isinstance(contexts.get('contexts'),dict)
            or not isinstance(artifacts,dict) or not all(isinstance(v,dict) for v in artifacts.values())
            or not all(is_hash(pin,COMMIT) for pin in products.values())
            or not isinstance(data.get('summary'),str) or not data['summary'].strip()
            or len(data['summary'])>500 or not isinstance(data.get('checks'),list)
            or not all(isinstance(c,str) for c in data['checks'])):
        raise ValueError('Invalid task report')
    original = parse(tree.blob(graph))
    if any(node['id']==key for node in original['nodes']):
        raise ValueError('Task result already exists')
    original['nodes'].append(dict(id=key,kind='evidence',title=data['summary'],
        source=dict(path=report[len(prefix):],sha256=digest(files[report]))))
    if data['checks']:
        from journal_assignment import attach
        attach(original,dict(plan=data.get('assignment'),products=list(products)),data['checks'],key)
    for role in products:
        original['edges'].append(dict(source=key,relation='references',target='@graph/'+role))
    original['edges'].append(dict(source=project,relation='contains',target=key))
    if compact(original)!=compact(parse(files[graph])):
        raise ValueError('Unrelated changes in task graph')
    path = prefix+'index/graph-sources.json'
    manifest = parse(tree.blob(path))
    if not set(products)<=validate_manifest(manifest,project):
        raise ValueError('Task references an unknown product')
    for item in manifest['products']:
        role = item['id']
        if role in products:
            if item['mode']!='snapshot':
                raise ValueError('Task needs a product snapshot')
            baseline = contexts['contexts'].get(role)
            if not isinstance(baseline,dict) or baseline.get('commit')!=item['commit']:
                raise ValueError('The task did not start on this product revision')
            if any(v.get('role')==role for v in artifacts.values()):
                item.pop('implementationCommit',None)
            item['commit']=products[role]
    if compact(manifest)!=compact(parse(files[path] if path in files else tree.blob(path))):
        raise ValueError('Unrelated task manifest change')


def _check_report(repo, project, base, pair, files, reviewed):
    """Only one append and one evidence leaf on a pre-existing journal-only chat."""
    from dependency_graph import ID, compact, digest, parse
    from federated_graph_sources import GitTree

    chat, report, graph = pair
    if _review_digest(list(files) if chat is None else [report, graph], {path: digest(raw) for path, raw in files.items()}) != reviewed:
        raise ValueError('The report or journal graph changed after review')
    tree = GitTree(repo, base)
    if chat is None:
        return _task_delta(tree,project,report,graph,files)
    if any(tree.entry(key) is None or tree.entry(key)[0] != '100644' for key in files):
        raise ValueError('A journal report pair needs two regular files at the reviewed base')
    original = tree.blob(report)
    current = files[report]
    if (not current.startswith(original) or b'\0' in current
            or not current[len(original):].decode('utf-8').strip()):
        raise ValueError('Append a text result without replacing any prior report bytes')
    before, after = parse(tree.blob(graph)), parse(files[graph])
    for doc in (before, after):
        if (not isinstance(doc, dict) or set(doc) != {'version', 'project', 'nodes', 'edges'}
                or type(doc['version']) is not int or doc['version'] != 1 or doc['project'] != project
                or not isinstance(doc['nodes'], list) or not isinstance(doc['edges'], list)
                or any(not isinstance(node, dict) or not is_hash(node.get('id'), ID)
                       for node in doc['nodes'])
                or len({node['id'] for node in doc['nodes']}) != len(doc['nodes'])):
            raise ValueError('Expected a versioned journal graph with unique node IDs')
    path = report.removeprefix(project_relative(project) + '/')
    old = {'path': path, 'sha256': digest(original)}
    new = {'path': path, 'sha256': digest(current)}
    nodes = {node['id']: node for node in before['nodes']}
    owner = nodes.get(chat, {})
    if owner.get('kind') != 'verification-chat' or owner.get('source') != old:
        raise ValueError('The journal-only chat must already reference its exact report')
    for node in nodes.values():
        ref = node.get('source')
        if isinstance(ref, dict) and ref.get('path') == path:
            if ref != old:
                raise ValueError('The previously recorded report digests disagree')
            node['source'] = new
    added = [node for node in after['nodes'] if node['id'] not in nodes]
    if (len(added) != 1 or set(added[0]) != {'id', 'kind', 'title', 'source'}
            or added[0]['kind'] != 'evidence' or added[0]['source'] != new
            or not isinstance(added[0]['title'], str) or not added[0]['title'].strip()):
        raise ValueError('Add exactly one evidence node bound to the appended report')
    edge = {'source': chat, 'relation': 'contains', 'target': added[0]['id']}
    after['nodes'].remove(added[0])
    if after['edges'].count(edge) != 1:
        raise ValueError('Attach the new evidence to its verification chat exactly once')
    after['edges'].remove(edge)
    if compact(before) != compact(after):
        raise ValueError('The journal graph includes changes outside this report')


def check_retained_commit(repo, project, store, staged, declaration, run):
    """Independently verify what the temporary Git commit index will publish."""
    pair = _retained_report(project, staged)
    git_base, native_base, staged_root, working, *reviewed = declaration.split(':')
    if len(reviewed) != int(pair is not None):
        raise ValueError('The retained declaration must describe the reviewed files')
    roots = {'base':native_base,'staged':staged_root,'working':working}
    if (not is_hash(git_base, GIT_HASH) or not all(is_hash(v,DOLT_HASH) for v in roots.values())
            or run(repo,'rev-parse','HEAD').stdout.decode('ascii').strip() != git_base):
        raise ValueError('The retained Git or Dolt declaration changed')
    pointer = f'{project_relative(project)}/{POINTER}'
    previous = run(repo,'show',git_base+':'+pointer)
    current = run(repo,'show',':'+pointer)
    if (previous.returncode or current.returncode or current.stdout != previous.stdout
            or (repo/pointer).read_bytes() != current.stdout or checkpoint(current.stdout.decode()) != native_base):
        raise ValueError('Preserving database drafts requires the unchanged historical Dolt pointer')
    store.require_bound()
    if store.native_pending.exists():
        raise ValueError('Dolt synchronization is pending')
    check_retained(store,git_base,roots)
    store.native.graph_snapshot(native_base)
    store.native.validate_subject_checks(native_base)
    from dependency_graph import parse
    from federated_graph_sources import validate_manifest
    files = {}
    for name in staged:
        selected = run(repo,'ls-files','--stage','--',name)
        blob = run(repo,'show',':'+name)
        if selected.returncode or not selected.stdout.startswith(b'100644 ') or blob.returncode:
            raise ValueError('Retained journal inputs must be ordinary staged files')
        files[name] = blob.stdout
    actual = run(repo, 'diff', '--cached', '--no-renames', '--name-only', '-z', git_base)
    if actual.returncode or set(actual.stdout.decode().split('\0')[:-1]) != set(staged):
        raise ValueError('The temporary index contains unreviewed paths')
    if pair:
        _check_report(repo, project, git_base, pair, files, reviewed[0])
    elif staged[0].startswith(project_relative(project)+'/knowledge/owner-approvals/'):
        from product_baselines import preserve
        preserve(repo,project,{name.removeprefix(project_relative(project)+'/') for name in staged})
    else:
        validate_manifest(parse(files[staged[0]]), project)
    check_retained(store,git_base,roots)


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
    retained = scope.get('preserveDolt')
    if retained is not None:
        pair = _retained_report(pid, paths)
        if 'dolt' in scope or (not pair and 'reviewedFiles' in scope):
            raise ValueError('Conflicting retained save modes')
        if pair:
            if (untracked and (pair[0] is not None or untracked!=[pair[1]])) or any(not (repo / p).is_file() for p in paths):
                raise ValueError('A journal report pair needs two tracked files')
            report_digest = _review_digest(paths, scope.get('reviewedFiles'))
            _check_report(repo, pid, base, pair, {p: (repo / p).read_bytes() for p in paths}, report_digest)
        check_retained(store, base, retained)
        if git('diff', 'HEAD', '--name-only', '--', literal(pointer)).stdout:
            raise ValueError('A Git-only save must preserve the existing Dolt pointer exactly')
        native_head = retained['base']
    else:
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
        if retained is not None:
            check_retained(store, base, retained)
            all_paths = paths
        else:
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
            options = []
            if retained is not None:
                reviewed = ':'.join((base,retained['base'],retained['staged'],retained['working']))
                if pair:
                    reviewed += ':' + report_digest
                options = ['-c', RETAINED_CONFIG + '=' + reviewed]
            git(*options, 'commit', '--only', '-qm', message, '--', *map(literal, changed))
    finally:
        if untracked and git('rev-parse', 'HEAD').stdout.strip() == base:
            git('reset', '-q', base, '--', *map(literal, untracked))
    return {'journalCommit': git('rev-parse', 'HEAD').stdout.strip(), 'doltCommit': head, 'paths': changed}

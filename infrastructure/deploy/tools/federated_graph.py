"""Build and inspect an exact journal and product graph, or switch its published view."""
import argparse
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys

import dependency_graph as graph
from federated_graph_store import PublicationConflict, Store, journal_head


def read_json(path):
    return graph.parse(Path(path).read_text(encoding='utf-8-sig'))


def local_store(journal, project, directory=None):
    if directory is None:
        from workspace_layout import active
        layout = active(project)
        if layout and layout.paths['journal'] == Path(journal).resolve():
            directory = layout.paths.get('graph')
    folder = Path(directory).absolute() if directory else journal.parent / 'local/federated-graphs' / project
    if folder.resolve().is_relative_to(journal.resolve()):
        raise ValueError('Keep generated graphs in a local directory outside the journal checkout')
    return Store(folder, project)


def build(journal, project, revision, bindings, store, *, review=None, unfolded=False):
    from federated_graph_sources import load_sources
    from federated_graph_view import build_view, completion_review
    if not graph.COMMIT.fullmatch(revision):
        raise ValueError('Rebuild requires a full immutable journal commit')
    for product in bindings.values():
        if not isinstance(product, str) or store.root.is_relative_to(Path(product).resolve()):
            raise ValueError('Keep generated graphs outside the product checkouts')
    full = load_sources(journal, project, revision, None, bindings)
    if review is None and not unfolded:
        review = completion_review(full)
    view = build_view(full, review)
    envelope = {'version': 1, 'project': project, 'journalCommit': revision, 'graph': full, 'view': view}
    gen = store.put(envelope)
    extra = {}
    if 'journalGraph' in full:
        index = full['journalGraph']
        extra = dict(journalNodeCount=len(index['nodes']), journalEdgeCount=len(index['edges']),
                     journalIssueCount=len(index['issues']))
    return {'generation': gen, 'journalCommit': revision, 'sources': full['sources'], **extra,
            'nodeCount': len(full['nodes']), 'edgeCount': len(full['edges']), 'groupCount': len(view['groups']),
            'visibleNodeCount': len(view['nodes'])}


class SavedSnapshot:
    """An explicit read-only generation, never a source of active graph updates."""
    def __init__(self, path, project):
        path = Path(path)
        if path.suffix != '.json' or not graph.DIGEST.fullmatch(path.stem):
            raise ValueError('Select an exported <generation-sha256>.json')
        self.project = project
        self.generation = path.stem
        raw = path.read_bytes()
        if graph.digest(raw) != self.generation:
            raise ValueError('Snapshot digest mismatch')
        self.data = graph.parse(raw)
        if (self.data.get('version') != 1 or self.data.get('project') != project
                or self.data['graph']['sources']['journal']['project'] != project
                or self.data['graph']['sources']['journal']['commit'] != self.data['journalCommit']):
            raise ValueError('Snapshot belongs to another project or journal revision')

    def current(self):
        return self.generation

    def get(self, identifier):
        if identifier != self.generation:
            raise ValueError('Selected snapshot does not contain this generation')
        return self.data


def product_directory(full):
    """Navigate all registered products, including those with only journal records."""
    pins = {item['id']: item for item in full['sources']['products']}
    members = {}
    for edge in full['edges']:
        if edge['relation'] == 'belongs-to':
            members.setdefault(edge['target_id'], []).append(edge['source_id'])
    products = []
    for node in sorted(full['nodes'], key=lambda item: item['id']):
        if node['kind'] != 'product':
            continue
        key = node['id']
        pin = pins.get(key)
        entry = {'id': key, 'members': sorted(members.get(key, [])), 'coverage': 'journal-only'}
        if pin:
            entry.update(commit=pin['commit'], fragments=pin['fragments'])
            if pin['mode'] == 'snapshot' or pin['fragments']:
                entry['coverage'] = pin['mode']
            else:
                entry['coverage'] = 'pinned-without-fragments'
        products.append(entry)
    return {'project': full['sources']['journal']['project'], 'products': products}


def query(store, operation, generation, *, node=None, target=None, relations=None, group=None):
    from federated_graph_view import expand, path
    selected = generation or store.current()
    if selected is None:
        raise ValueError('No active graph yet; rebuild and activate the first pinned snapshot')
    obj = store.get(selected)
    full, view = obj['graph'], obj['view']
    if operation in ('show', 'structure', 'structure-path'):
        from federated_graph_structure import structure, structure_path
        journal = full['sources']['journal']
        if journal['project'] != store.project or journal['commit'] != obj['journalCommit']:
            raise ValueError('The graph sources belong to a different journal generation')
        topology = structure(full)
        if operation == 'show':
            summary = {key: val for key, val in topology.items() if key not in ('nodes', 'edges')}
            value = {'sources': full['sources'], 'view': view, 'structure': summary}
            if 'journalGraph' in full:
                value['journalGraph'] = full['journalGraph']
        elif operation == 'structure':
            value = topology
        else:
            value = structure_path(topology, node, target)
    elif operation == 'compatibility':
        nodes = {item['id']: item for item in full['nodes']}
        value = {'product': node, 'compatibility': graph.compatibility_report(nodes, full['edges'], node)}
    elif operation == 'products':
        value = product_directory(full)
    elif operation == 'expand':
        value = expand(full, view, group)
    elif operation == 'path':
        value = path(full, node, target, relations)
    elif operation == 'origin':
        fact = next((row for row in full['nodes'] if row['id'] == node), None)
        if fact is None:
            if not isinstance(node, str):
                raise ValueError('Unknown graph node')
            from federated_journal import origin
            fact = next((row for row in full.get('journalGraph', {}).get('nodes', [])
                         if row['id'] in (node, '@journal/' + node)), None)
            if fact is None:
                raise ValueError('Unknown graph node')
            value = {'node': fact, 'origins': [origin(full)]}
        else:
            value = {'node': fact, 'origins': full['origins']['nodes'][node]}
    else:
        raise ValueError('Unknown graph query')
    return {'generation': selected, **value}


def manifest_template(project, entries):
    pins = {}
    for name, mode, revision in entries:
        if (not graph.ID.fullmatch(name) or name in pins or mode not in ('snapshot', 'fragments')
                or not graph.COMMIT.fullmatch(revision)):
            raise ValueError('Specify each product once with its mode and full commit')
        pins[name] = {'id': name, 'mode': mode, 'commit': revision}
    return {'version': 1, 'project': project, 'products': [pins[key] for key in sorted(pins)]}


def _refresh(source, project, store):
    """Follow concurrent journal saves without overriding a different published view."""
    from federated_graph_sources import GitTree
    config = source.parent / 'local/graph-bindings' / (project + '.json')

    def bindings():
        if config.resolve() != config:
            raise ValueError('The product bindings file must be direct')
        values = read_json(config) if config.exists() else {}
        if not isinstance(values, dict):
            raise ValueError('Bindings must map product IDs to absolute checkout paths')
        return values

    previous, serial = store.refresh_token()
    inputs = bindings()
    revision = journal_head(source)
    for attempt in range(3):
        result = build(source, project, revision, inputs, store)
        if bindings() != inputs:
            raise ValueError('The product bindings changed during graph refresh')
        try:
            result['publication'] = store.switch(result['generation'], previous, source, refresh_serial=serial)
            return result
        except PublicationConflict:
            # Keep the ORIGINAL publication token. After a competing switch
            # only an identical generation can succeed, without another write.
            latest = journal_head(source)
            if attempt == 2 or latest == revision:
                raise
            tree = GitTree(source, latest)
            if (tree.run('symbolic-ref', '--quiet', 'HEAD').stdout.decode('utf8').strip()
                    != 'refs/heads/projects/' + project
                    or tree.run('merge-base', '--is-ancestor', revision, latest, check=False).returncode):
                raise
            revision = latest


def graph_request(source, project, values):
    """Serve bounded, read-only subject queries or rebuild from installed project pins."""
    source = Path(source).resolve(strict=True)
    store = local_store(source, project)
    op, *args = values
    if op == 'graph-current' and not args:
        return {'project': project, 'generation': store.current()}
    if op == 'graph-refresh' and not args:
        return _refresh(source, project, store)
    if not all(isinstance(item, str) and len(item) <= 160 for item in args):
        raise ValueError('Use graph identifiers and relation names')
    if op in ('graph-show', 'graph-structure') and not args:
        return query(store, op.removeprefix('graph-'), None)
    if op == 'graph-structure-path' and len(args) == 2:
        return query(store, 'structure-path', None, node=args[0], target=args[1])
    if op == 'graph-products' and not args:
        return query(store, 'products', None)
    if op == 'graph-compatibility' and len(args) == 1:
        return query(store, 'compatibility', None, node=args[0])
    if op == 'graph-origin' and len(args) == 1:
        return query(store, 'origin', None, node=args[0])
    if op == 'graph-expand' and len(args) == 1:
        return query(store, 'expand', None, group=args[0])
    if op == 'graph-path' and 2 <= len(args) <= 2 + len(graph.RELATIONS):
        return query(store, 'path', None, node=args[0], target=args[1], relations=args[2:] or None)
    raise ValueError('Invalid graph operation or arguments')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--store', type=Path, help='Default: local/federated-graphs/<project> beside the journal')
    sub = parser.add_subparsers(dest='operation', required=True)
    init = sub.add_parser('manifest', help='Emit a journal Git manifest for review')
    init.add_argument('--product', nargs=3, action='append', default=[], metavar=('ID', 'MODE', 'COMMIT'))
    export = sub.add_parser('prepare-product', help='Emit the canonical snapshot and the journal ownership declaration')
    export.add_argument('product')
    export.add_argument('--checkout', required=True, type=Path)
    export.add_argument('--commit', required=True, help='Full journal commit')
    export.add_argument('--product-commit', required=True)
    sub.add_parser('current')
    for op in ('rebuild', 'refresh'):
        cur = sub.add_parser(op, help='Build an immutable generation' if op == 'rebuild'
                             else 'Rebuild the current journal HEAD and activate using compare-and-swap')
        cur.add_argument('--bindings', type=Path)
        if op == 'rebuild':
            cur.add_argument('--commit', required=True)
        how = cur.add_mutually_exclusive_group()
        how.add_argument('--review', type=Path)
        how.add_argument('--unfolded', action='store_true')
    for op in ('activate', 'rollback'):
        cur = sub.add_parser(op)
        cur.add_argument('generation')
        cur.add_argument('--expect', required=True, help='Currently active SHA-256 or none')
    for op in ('show', 'products', 'compatibility', 'expand', 'path', 'origin', 'structure', 'structure-path'):
        cur = sub.add_parser(op)
        cur.add_argument('--generation', help='Immutable saved generation; defaults to current')
        cur.add_argument('--snapshot', type=Path, help='Query a portable digest-named generation without activation')
        if op == 'expand':
            cur.add_argument('group')
        if op in ('path', 'origin', 'structure-path', 'compatibility'):
            cur.add_argument('node')
        if op in ('path', 'structure-path'):
            cur.add_argument('target')
        if op == 'path':
            cur.add_argument('--relation', action='append')
    args = parser.parse_args(argv)
    try:
        repo = args.journal.resolve(strict=True)
        project, _ = import_module('dependency-graph').active_project(repo)
        snapshot = getattr(args, 'snapshot', None)
        if snapshot and args.store:
            raise ValueError('Select a local store or a saved snapshot')
        store = SavedSnapshot(snapshot, project) if snapshot else local_store(repo, project, args.store)
        op = args.operation
        if op == 'manifest':
            result = manifest_template(project, args.product)
        elif op == 'prepare-product':
            from federated_graph_sources import prepare_product_snapshot
            result = prepare_product_snapshot(repo, project, args.commit, args.product,
                                              args.checkout, args.product_commit)
        elif op == 'current':
            result = {'project': project, 'generation': store.current()}
        elif op in ('activate', 'rollback'):
            expected = None if args.expect == 'none' else args.expect
            result = store.switch(args.generation, expected, repo, rollback=(op == 'rollback'))
        elif op == 'refresh' and not (args.store or args.bindings or args.review or args.unfolded):
            result = _refresh(repo, project, store)
        elif op in ('rebuild', 'refresh'):
            previous = store.current() if op == 'refresh' else None
            revision = journal_head(repo) if op == 'refresh' else args.commit
            binding_file = args.bindings or repo.parent / 'local/graph-bindings' / (project + '.json')
            bindings = read_json(binding_file) if args.bindings or binding_file.exists() else {}
            if not isinstance(bindings, dict):
                raise ValueError('Bindings must map product IDs to absolute checkout paths')
            result = build(repo, project, revision, bindings, store,
                           review=read_json(args.review) if args.review else None, unfolded=args.unfolded)
            if op == 'refresh':
                result['publication'] = store.switch(result['generation'], previous, repo)
        else:
            result = query(store, op, args.generation, node=getattr(args, 'node', None),
                           target=getattr(args, 'target', None), group=getattr(args, 'group', None),
                           relations=getattr(args, 'relation', None))
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'error', 'detail': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2

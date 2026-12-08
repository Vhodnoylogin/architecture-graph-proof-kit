"""Bind a product's development graph fragment to the same Git tree as its implementation."""
import json
from pathlib import PurePosixPath
import stat

import dependency_graph as graph
from storage_io import atomic_write


DIRECTORY = 'docs/development/graph'
OWNED_KINDS = {'feature', 'interface', 'symbol', 'capability'}


def _artifact(plan):
    identifier = plan['id']
    if not isinstance(identifier, str) or not graph.ID.fullmatch(identifier):
        raise ValueError('The product graph fragment needs a valid plan ID')
    return PurePosixPath(DIRECTORY, f'{identifier}.json')


def _entry(checkout, tree, artifact):
    """Walk exact Git tree names and reject aliases on case-insensitive checkouts."""
    for position, part in enumerate(artifact.parts):
        matches = []
        for entry in checkout.run('ls-tree', '-z', tree).stdout.split(b'\0')[:-1]:
            header, name = entry.split(b'\t', 1)
            name = name.decode('utf-8', errors='surrogateescape')
            if name.casefold() == part.casefold():
                matches.append((name, *header.decode('ascii').split()))
        if not matches:
            return None
        if len(matches) != 1 or matches[0][0] != part:
            raise ValueError(f'Ambiguous product graph path: {artifact}')
        _, mode, kind, tree = matches[0]
        if position < len(artifact.parts) - 1 and kind != 'tree':
            raise ValueError(f'The product graph path requires Git directories: {artifact}')
    return mode, kind, tree


def _changed_paths(checkout, base, tree, artifact, *, required):
    paths = checkout.run('diff-tree', '--no-commit-id', '--no-renames', '--ignore-submodules=none',
                         '-r', '-z', '--name-status', base, tree).stdout.split(b'\0')[:-1]
    try:
        changes = [(status.decode('ascii'), path.decode('utf-8')) for status, path in zip(paths[::2], paths[1::2])]
    except UnicodeDecodeError as error:
        raise ValueError('Use UTF-8 Git paths in a product development graph') from error
    prefix = DIRECTORY.casefold()
    fragment = artifact.as_posix()
    graph_changes = [(status, path) for status, path in changes
                     if path.casefold() == prefix or path.casefold().startswith(prefix + '/')]
    if graph_changes and graph_changes != [('A', fragment)]:
        raise ValueError(f'Product graph history is append-only. Add only {fragment}')
    if required and not graph_changes:
        raise ValueError(f'Stage the product graph fragment {fragment} with the implementation')
    if _entry(checkout, base, artifact) is not None:
        raise ValueError(f'Product graph history already contains {fragment}; use a new plan ID')
    implementation = sorted(path for _, path in changes if path != fragment)
    if not implementation:
        raise ValueError('Stage implementation changes before generating the product graph fragment')
    return implementation


def _topology(plan):
    product, features, impact = plan['product'], plan['features'], plan['impact']
    linked = {item['source_id'] for item in impact['edges']
              if item['relation'] == 'belongs-to' and item['target_id'] == product}
    nodes = {item['id']: item['kind'] for item in impact['nodes']
             if item['id'] in linked and item['kind'] in OWNED_KINDS}
    nodes.update({feature: 'feature' for feature in features})
    nodes[product] = 'product'

    def internal(edges):
        return sorted((item for item in edges if item['source_id'] in nodes and item['target_id'] in nodes),
                      key=graph.edge_key)

    return {'nodes': [{'id': identifier, 'kind': kind} for identifier, kind in sorted(nodes.items())],
            'edges': internal(impact['edges']), 'removeEdges': internal(impact['removeEdges'])}


def _document(base, plan, reference, paths):
    document = {'version': 1, 'id': plan['id'], 'product': plan['product'], 'base': base,
                'features': sorted(plan['features']), 'requirements': sorted(plan['requirements']),
                'obligations': sorted(item['obligation'] for item in plan['models']),
                'planSha256': reference['sha256'], 'proofSha256': reference['receiptSha256'],
                'graph': _topology(plan), 'implementationPaths': paths}
    if 'architecture' in plan:
        document.update(version=2, architecture=plan['architecture']['topology'])
    return document


def _architecture_sources(checkout, tree, plan):
    if 'architecture' not in plan:
        return
    topology = plan['architecture']['topology']
    modeled = {judgment['node'] for judgment in topology['judgments']}
    for node in topology['nodes']:
        if node['kind'] == 'function' and node['id'] in modeled:
            path = PurePosixPath(node['locator']['path'])
            entry = _entry(checkout, tree, path)
            if entry is None or entry[1] != 'blob' or entry[0] not in {'100644', '100755'}:
                raise ValueError(f'The architectural function {node["id"]} needs a committed source file: {path}')


def _serialize(document):
    return json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + '\n'


def check(checkout, base, tree, plan, reference):
    """Check the exact staged or committed tree independently of its working copy."""
    artifact = _artifact(plan)
    paths = _changed_paths(checkout, base, tree, artifact, required=True)
    entry = _entry(checkout, tree, artifact)
    if entry is None or entry[:2] != ('100644', 'blob'):
        raise ValueError(f'Use a regular, non-executable product graph file: {artifact}')
    _architecture_sources(checkout, tree, plan)
    expected = _serialize(_document(base, plan, reference, paths)).encode('utf-8')
    if checkout.run('cat-file', 'blob', entry[2]).stdout != expected:
        raise ValueError(f'Product graph fragment does not match the plan and changed paths: {artifact}')
    return artifact.as_posix()


def _working_path(checkout, artifact):
    path = checkout.path
    for position, part in enumerate(artifact.parts):
        if path.is_dir():
            matches = {entry.name for entry in path.iterdir() if entry.name.casefold() == part.casefold()}
            if matches - {part}:
                raise ValueError(f'Ambiguous working product graph path: {artifact}')
        path = path / part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        check_mode = stat.S_ISREG if position == len(artifact.parts) - 1 else stat.S_ISDIR
        if (not check_mode(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f'Use ordinary working directories and a regular product graph file: {artifact}')
    return path


def write(checkout, base, tree, plan, reference):
    """Generate a reviewable artifact from the staged source paths, leaving staging to the caller."""
    artifact = _artifact(plan)
    paths = _changed_paths(checkout, base, tree, artifact, required=False)
    _entry(checkout, tree, artifact)
    _architecture_sources(checkout, tree, plan)
    document = _document(base, plan, reference, paths)
    path = _working_path(checkout, artifact)
    if path.exists():
        try:
            previous = graph.parse(path.read_bytes())
        except ValueError as error:
            raise ValueError(f'Will not overwrite a different working file: {artifact}') from error
        if not isinstance(previous, dict) or {**previous, 'implementationPaths': paths} != document:
            raise ValueError(f'Will not overwrite a different working file: {artifact}')
    atomic_write(path, _serialize(document))
    return artifact.as_posix()

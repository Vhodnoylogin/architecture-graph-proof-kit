"""Bind a product's development graph fragment to the same Git tree as its implementation."""
import ast
from collections import defaultdict
import json
from pathlib import PurePosixPath
import stat

import dependency_graph as graph
import product_cpp_oracle as cpp
from storage_io import atomic_write


from graph_layout import FRAGMENTS as DIRECTORY, OLD_FRAGMENTS, select
OWNED_KINDS = {'feature', 'interface', 'symbol', 'capability'}


def directory(checkout, tree):
    return select(lambda path: _entry(checkout,tree,PurePosixPath(path)))[1]


def _artifact(plan, folder=DIRECTORY):
    identifier = plan['id']
    if not isinstance(identifier, str) or not graph.ID.fullmatch(identifier):
        raise ValueError('The product graph fragment needs a valid plan ID')
    return PurePosixPath(folder, f'{identifier}.json')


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
            raise ValueError(f'Ambiguous product graph path: {artifact}. Product graph history is append-only')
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
    prefixes = (DIRECTORY.casefold(), OLD_FRAGMENTS.casefold())
    fragment = artifact.as_posix()
    graph_changes = [(status, path) for status, path in changes
                     if any(path.casefold() == prefix or path.casefold().startswith(prefix + '/') for prefix in prefixes)]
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


def _document(base, plan, reference, paths, tests):
    document = {'version': 1, 'id': plan['id'], 'product': plan['product'], 'base': base,
                'features': sorted(plan['features']), 'requirements': sorted(plan['requirements']),
                'obligations': sorted(item['obligation'] for item in plan['models']),
                'planSha256': reference['sha256'], 'proofSha256': reference['receiptSha256'],
                'graph': _topology(plan), 'implementationPaths': paths}
    if 'architecture' in plan:
        document.update(version=2, architecture=plan['architecture']['topology'])
    if tests is not None:
        document.update(version=3, tests=tests)
    return document


def _python_main(statement):
    if not isinstance(statement, ast.If) or not isinstance(statement.test, ast.Compare):
        return False
    guard = statement.test
    if len(guard.ops) != 1 or not isinstance(guard.ops[0], ast.Eq):
        return False
    operands = (guard.left, guard.comparators[0])
    return (any(isinstance(item, ast.Name) and item.id == '__name__' for item in operands)
            and any(isinstance(item, ast.Constant) and item.value == '__main__' for item in operands))


def _python_symbols(statements, prefix=''):
    for statement in statements:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + statement.name, ast.dump(statement)
        elif isinstance(statement, ast.ClassDef):
            yield from _python_symbols(statement.body, prefix + statement.name + '.')
        elif not prefix and _python_main(statement):
            yield '__main__', ast.dump(statement)


def _source_symbols(checkout, tree, path):
    entry = _entry(checkout, tree, path)
    if entry is None:
        return {}
    if entry[1] != 'blob' or entry[0] not in {'100644', '100755'}:
        raise ValueError(f'Architecture source must be a regular committed file: {path}')
    if path.suffix.lower() in cpp.SUFFIXES:
        try:
            return cpp.symbols(checkout.run('cat-file', 'blob', entry[2]).stdout)
        except ValueError as error:
            raise ValueError(f'{tree}:{path} ({entry[2]}): {error}') from error
    if path.suffix.lower() not in {'.py', '.pyw'}:
        raise ValueError(f'Workflow 3 cannot verify source symbols in {path}: add an exact Git-blob symbol '
                         'reader for this language to AGPK and qualify it before enrolling this source')
    try:
        module = ast.parse(checkout.run('cat-file', 'blob', entry[2]).stdout, filename=path.as_posix())
    except (SyntaxError, ValueError) as error:
        raise ValueError(f'The exact staged Python source cannot be parsed: {path}') from error
    symbols = {}
    for name, declaration in _python_symbols(module.body):
        symbols.setdefault(name, []).append(declaration)
    return symbols


def _test_path(path):
    return (path.parts[0] in {'test', 'tests'} or path.parts[:2] == ('src', 'test')
            or len(path.parts) == 1 and path.name.startswith('test_') and path.suffix == '.py')


def _supporting_path(path):
    return (_test_path(path)
            or (len(path.parts) == 1 or path.parts[0] == 'docs') and path.suffix in {'.md', '.rst'})


def knowledge_locator(locator):
    """Only a signed topology can supply this exact transition and review inventory."""
    import re
    if locator['path'] != 'infrastructure/admin/knowledge/knowledge-checks.json':
        return None
    match = re.fullmatch(r'knowledge-v1:([a-f0-9]{40}):([a-f0-9]{64}):([a-f0-9]{64}):([a-f0-9]{64})',
                         locator['symbol'])
    if not match or match[2] == match[3]:
        raise ValueError('Expected parent, two different record hashes and independent review digest')
    return match.groups()


def verify_knowledge_transition(checkout, base, tree, locator):
    """Check one reviewed Git transition. Review authenticity belongs to W4 admission."""
    from product_knowledge_record import knowledge_record_errors
    from datetime import datetime
    import re

    parent, before, after, review = knowledge_locator(locator)
    issues = {key: [] for key in ('path', 'base', 'content', 'mode')}

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError('Duplicate knowledge key')
        return dict(pairs)

    def read(rev, name):
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or path.as_posix() != name or '..' in path.parts
                or '\\' in name or ':' in name or any(part.endswith((' ', '.')) for part in path.parts)):
            raise ValueError('Noncanonical knowledge path')
        entry = _entry(checkout, rev, path)
        if not entry or entry[:2] != ('100644', 'blob'):
            raise ValueError('Expected ordinary non-executable Git blob: ' + name)
        return checkout.run('cat-file', 'blob', entry[2]).stdout

    def records(rev, expected):
        raw = read(rev, locator['path'])
        if graph.digest(raw) != expected:
            raise ValueError('Knowledge registry digest mismatch')
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
        if (type(data) is not dict or data.keys() != {'version', 'records'}
                or type(data['version']) is not int or data['version'] != 1
                or type(data['records']) is not dict or not data['records']):
            raise ValueError('Invalid knowledge registry')
        return data['records']

    if parent != base:
        raise ValueError('Knowledge review belongs to another parent')
    old, new = records(base, before), records(tree, after)
    if old.keys() != new.keys():
        raise ValueError('Cannot add or delete knowledge records')
    reviews = {}
    for doc, row in sorted(new.items()):
        prior = old[doc]
        if _serialize(row) == _serialize(prior):
            continue
        if (type(row) is not dict or type(prior) is not dict or row.keys() != prior.keys()
                or row.keys() != {'actor', 'checkedAt', 'documentSha256', 'sources', 'evidence'}
                or type(row['sources']) is not dict or not row['sources']
                or type(prior['sources']) is not dict or row['sources'].keys() != prior['sources'].keys()
                or type(row['actor']) is not str or not row['actor'].strip()
                or type(row['checkedAt']) is not str or datetime.fromisoformat(row['checkedAt']).tzinfo is None
                or type(row['evidence']) is not list or not row['evidence']
                or any(type(item) is not str or not item.strip() for item in row['evidence'])):
            raise ValueError('Invalid knowledge review for ' + doc)
        evidence = re.fullmatch(r'review:([A-Za-z0-9_.-]+):([a-f0-9]{64})', row['evidence'][0])
        if (not evidence or evidence[1].casefold() == row['actor'].strip().casefold()
                or type(prior['evidence']) is not list or row['evidence'][0] in prior['evidence']):
            raise ValueError('Fresh independent review required for ' + doc)
        reviews[doc] = row['evidence'][0]
        for name, digest in [(doc, row['documentSha256']), *row['sources'].items()]:
            if graph.digest(read(tree, name)) != digest:
                issues['content'].append(name)
    if not reviews or graph.digest(_serialize(reviews).encode()) != review:
        issues['content'].append('review inventory')
    if knowledge_record_errors(issues):
        raise ValueError('Stale knowledge input or unrelated review')


def document_locator(locator):
    """Read a UTF-8 Git path. Signed plans also need the architecture path grammar."""
    import re
    from product_architecture import _shape, _text

    _shape(locator, 'path symbol', 'Markdown')
    name, symbol = locator['path'], locator['symbol']
    _text(name, 'Markdown path')
    _text(symbol, 'Markdown selector')
    for part in name.split('/'):
        if (not re.fullmatch(r'[\w-](?:[\w. -]*[\w-])?', part)
                or re.match(r'(?:con|aux|prn|nul|(?:lpt|com)[1-9¹²³]) *(?:\.|$)', part, re.I)):
            raise ValueError('Noncanonical Markdown path')
    path = PurePosixPath(name)
    match = re.fullmatch(r'markdown-blob-v1:([0-9a-f]{64}):([0-9a-f]{64})', symbol)
    if (not match or match[1] == match[2] or path.suffix != '.md'
            or path.parts[0].casefold() == 'local'):
        raise ValueError(f'Expected a canonical Markdown path and distinct SHA-256 digests: {path}')
    return match.groups()


def verify_document_transition(checkout, base, tree, locator):
    from product_documentation import documentation_errors

    before, after = document_locator(locator)
    path = PurePosixPath(locator['path'])
    entries = [_entry(checkout, revision, path) for revision in (base, tree)]
    missing = entries.count(None)
    modes = sum(entry is not None and entry[:2] != ('100644', 'blob') for entry in entries)
    hashes = []
    for entry in entries:
        if not entry or entry[:2] != ('100644', 'blob'):
            hashes.append(None)
            continue
        size = int(checkout.run('cat-file', '-s', entry[2]).stdout)
        if size > 2 * 1024 * 1024:
            raise ValueError(f'Markdown blob exceeds 2 MiB: {path}')
        raw = checkout.run('cat-file', 'blob', entry[2]).stdout
        if not raw or len(raw) != size or any(byte < 32 and byte not in (9, 10, 13) for byte in raw):
            raise ValueError(f'Expected nonempty Markdown text: {path}')
        raw.decode('utf-8')
        hashes.append(graph.digest(raw))
    if documentation_errors(missing, int(hashes[0] != before), int(hashes[1] != after), modes):
        raise ValueError(f'Markdown transition requires exact before/after hashes and regular mode 100644: {path}')


def validate_tests(plan):
    """Resolve declared tests against the selected approved architecture judgments."""
    from product_architecture import _closure, _index
    from product_test_efficacy import validate

    if not isinstance(plan, dict):
        raise ValueError('Product tests need a product plan')
    reference = plan.get('architecture')
    topology = reference.get('topology') if isinstance(reference, dict) else None
    models = plan.get('models')
    if (not isinstance(topology, dict) or not isinstance(models, list)
            or any(not isinstance(model, dict) or not isinstance(model.get('obligation'), str)
                   or not graph.ID.fullmatch(model['obligation']) for model in models)):
        raise ValueError('Product tests need a topology and selected requirement obligations')
    tests = _index(plan.get('tests'), 'product tests', maximum=64)
    nodes = _index(topology.get('nodes'), 'test architecture nodes')
    judgments = _index(topology.get('judgments'), 'test architecture judgments')
    from product_architecture import _source_locator
    documents = set()
    for item in nodes.values():
        if item['kind'] != 'function':
            continue
        locator = item.get('locator')
        _source_locator(locator, item['id'])
        if locator['path'].lower().endswith('.md') or locator['symbol'].startswith('markdown-blob-v1:'):
            document_locator(locator)
            key = locator['path'].casefold()
            if plan.get('version') != 4 or key in documents:
                raise ValueError('Use one exact Markdown locator per path under Workflow 4')
            documents.add(key)
    by_obligation = {}
    for judgment in judgments.values():
        node, premises = judgment.get('node'), judgment.get('premises')
        if (not isinstance(node, str) or node not in nodes or not isinstance(premises, list)
                or any(not isinstance(premise, str) for premise in premises)):
            raise ValueError('A test requires well-formed proofs in the architecture topology')
        if nodes[node]['kind'] == 'function':
            path = PurePosixPath(nodes[node]['locator']['path'])
            if (path.suffix.lower() not in {'.py', '.pyw', '.md', *cpp.SUFFIXES}
                    and knowledge_locator(nodes[node]['locator']) is None):
                raise ValueError(f'Workflow 4 has no exact source reader for {path}')
        if 'obligation' in judgment:
            obligation = judgment['obligation']
            if (not isinstance(obligation, str) or not graph.ID.fullmatch(obligation)
                    or obligation in by_obligation):
                raise ValueError('Use distinct requirement obligations in the architecture topology')
            by_obligation[obligation] = judgment
    selected = {item['obligation'] for item in models}
    if documents:
        roots = [item['id'] for key, item in by_obligation.items() if key in selected]
        contributing = _closure(roots, judgments) & judgments.keys()
        linked = {judgments[key]['node'] for key in contributing}
        if any(item['kind'] == 'function' and item['locator']['path'].endswith('.md')
               and item['id'] not in linked for item in nodes.values()):
            raise ValueError('Each Markdown transition must support a selected obligation')
    declared, used_paths = set(), set()
    for identifier, spec in tests.items():
        validate(spec, topology)
        if identifier in nodes or identifier in judgments:
            raise ValueError(f'{identifier}: use a test ID distinct from architecture nodes and judgments')
        locator = spec['locator']
        path = PurePosixPath(locator['path'])
        if not _test_path(path) or path.as_posix().casefold() in used_paths:
            raise ValueError(f'{identifier}: use one declared test in each file under a recognized test path')
        used_paths.add(path.as_posix().casefold())
        obligation = spec['obligation']
        if obligation not in selected or obligation not in by_obligation:
            raise ValueError(f'{identifier}: select a requirement obligation covered by this plan')
        requirement = by_obligation[obligation]
        if nodes.get(requirement['node'], {}).get('kind') != 'requirement':
            raise ValueError(f'{identifier}: the selected obligation must belong to a requirement judgment')
        contributing = _closure([requirement['id']], judgments) & judgments.keys()
        targets = [key for key in contributing if judgments[key]['node'] == spec['target']]
        witnesses = _closure(targets, judgments) & judgments.keys()
        if (nodes[spec['target']]['kind'] not in {'requirement', 'module-contract'}
                or not any(judgments[key]['node'] == spec['functions'][0] for key in witnesses)):
            raise ValueError(f'{identifier}: the tested function must support the target and selected obligation')
        declared.add(obligation)
    if not tests or declared != selected:
        missing = ', '.join(sorted(selected - declared))
        raise ValueError(f'Declare a test for every selected requirement obligation: {missing}')
    return tests


def test_bindings(checkout, tree, plan):
    """Return the exact versioned test and implementation bindings by test ID."""
    from product_test_efficacy import bind

    return {identifier: bind(checkout, tree, spec, plan['architecture']['topology'])
            for identifier, spec in sorted(validate_tests(plan).items())}


def _test_overlay(checkout, tree, plan, paths):
    if plan.get('version') != 4:
        return None
    from product_test_efficacy import bind

    tests = validate_tests(plan)
    covered = {spec['locator']['path'] for spec in tests.values()}
    test_subjects = {spec['functions'][0] for spec in tests.values()}
    implementation = {node['locator']['path'] for node in plan['architecture']['topology']['nodes']
                      if node['id'] in test_subjects and node['kind'] == 'function'}
    unlisted = [name for name in paths if _test_path(PurePosixPath(name))
                and PurePosixPath(name).suffix.lower() not in {'.md', '.rst'}
                and name not in covered and name not in implementation]
    if unlisted:
        raise ValueError('Changed test paths without a registered test: ' + ', '.join(unlisted))
    nodes, edges = [], []
    for identifier, spec in sorted(tests.items()):
        nodes.append({'id': identifier, 'kind': 'test', 'obligation': spec['obligation'],
                      'binding': bind(checkout, tree, spec, plan['architecture']['topology'])})
        edges.append({'relation': 'declares-test', 'source_id': plan['product'], 'target_id': identifier})
        edges.append({'relation': 'tests-function', 'source_id': identifier, 'target_id': spec['functions'][0]})
        edges.append({'relation': 'verifies', 'source_id': identifier, 'target_id': spec['target']})
    return {'nodes': nodes, 'edges': sorted(edges, key=graph.edge_key)}


def _oracle_headers(checkout, base, tree, plan, changed):
    """Cover just the registered ABI declaration and its implementation include."""
    signatures, includes = defaultdict(dict), defaultdict(set)
    if plan.get('version') != 4:
        return signatures, includes
    from product_test_efficacy import _blob, profile

    locators = {node['id']: node['locator'] for node in plan['architecture']['topology']['nodes']
                if node['kind'] == 'function'}

    for spec in validate_tests(plan).values():
        if profile(spec) not in cpp.PROFILES:
            continue
        native = spec['efficacy']['native']
        source = locators[spec['functions'][0]]
        path, header = PurePosixPath(source['path']), PurePosixPath(native['header'])
        symbol, types = source['symbol'], tuple(native['parameters'])
        if profile(spec) == cpp.READ_PROFILE:
            types = cpp.READ_PROFILE
            cpp.check_read_header(_blob(checkout,tree,header.as_posix()),symbol)
        if signatures[header].setdefault(symbol, types) != types:
            raise ValueError('A modeled C ABI function cannot have conflicting oracle signatures')
        # The selected exact implementation translation unit may include its own
        # approved header. All other changed top-level tokens still need coverage.
        includes[path].add(header)
    for header in signatures.keys() & changed:
        entry, previous = _entry(checkout, tree, header), _entry(checkout, base, header)
        if not entry or entry[0] != (previous[0] if previous else '100644'):
            raise ValueError('An oracle declaration requires a regular header with its original file mode')
        header_name = header.as_posix()
        cpp.check_declaration_header(_blob(checkout, tree, header_name), signatures[header])
        if previous is not None:
            cpp.check_declaration_header(_blob(checkout, base, header_name), signatures[header], require_all=False)
    return signatures, includes


def _omit_oracle_includes(symbols, path, headers, checkout, tree):
    """Ignore at most one direct, Git-resolved include per approved header."""
    key = '<translation-unit>'
    if key not in symbols or not headers:
        return symbols
    remaining = set(headers)
    other = []
    for token in symbols[key][0]:
        match = cpp.QUOTED_INCLUDE.fullmatch(token)
        if match:
            name = PurePosixPath(match[1])
            if not name.is_absolute() and '..' not in name.parts and name.as_posix() == match[1]:
                relative = path.parent / name
                resolved = relative if _entry(checkout, tree, relative) is not None else name
                if resolved in remaining:
                    remaining.remove(resolved)
                    continue
        other.append(token)
    if other:
        symbols[key] = [other]
    else:
        del symbols[key]
    return symbols


def _architecture_sources(checkout, base, tree, plan, paths):
    if 'architecture' not in plan:
        return
    topology = plan['architecture']['topology']
    modeled = {judgment['node'] for judgment in topology['judgments']}
    locators = defaultdict(dict)
    for node in topology['nodes']:
        if node['kind'] == 'function':
            locator = node.get('locator')
            if plan.get('version') == 4:
                from product_architecture import _source_locator
                _source_locator(locator, node['id'])
                if locator['symbol'].startswith('markdown-blob-v1:'):
                    document_locator(locator)
            path, symbol = PurePosixPath(locator['path']), locator['symbol']
            if symbol in locators[path]:
                raise ValueError(f'Use one architecture function for the source declaration {path}:{symbol}')
            locators[path][symbol] = node['id']
    changed = {PurePosixPath(path) for path in paths}
    documents = {path for path in locators if path.suffix.lower() == '.md'}
    if documents:
        validate_tests(plan)
        if changed != documents:
            raise ValueError('Change only the exact declared Markdown documents')
        for path in sorted(documents):
            symbol, = locators.pop(path)
            verify_document_transition(checkout, base, tree, dict(path=path.as_posix(), symbol=symbol))
        changed -= documents
    headers, includes = _oracle_headers(checkout, base, tree, plan, changed)
    uncovered = sorted(path for path in changed - locators.keys() - headers.keys() if not _supporting_path(path))
    if uncovered:
        raise ValueError('Changed product files without architecture source locators: ' + ', '.join(map(str, uncovered)))
    for path, declarations in locators.items():
        expected = {name for name, node in declarations.items() if node in modeled}
        if path not in changed and not expected:
            continue
        if path.as_posix() == 'infrastructure/admin/knowledge/knowledge-checks.json':
            if (plan.get('version') != 4 or changed != {path} or len(declarations) != 1
                    or expected != declarations.keys()):
                raise ValueError('Require one isolated, modeled W4 knowledge transition')
            verify_knowledge_transition(checkout, base, tree,
                                        {'path': path.as_posix(), 'symbol': next(iter(expected))})
            continue
        actual = _source_symbols(checkout, tree, path)
        if path.suffix.lower() in cpp.SUFFIXES:
            if '<translation-unit>' in declarations:
                raise ValueError(f'Use a named C++ function, not a translation unit, as the source locator: {path}')
            if any(len(actual.get(name, [])) > 1 for name in expected):
                raise ValueError(f'Overloaded C++ architecture source requires a unique supported locator: {path}')
        for name in sorted(expected - actual.keys()):
            if not actual and _entry(checkout, tree, path) is None:
                raise ValueError(f'The architectural function {declarations[name]} needs a committed source file: {path}')
            raise ValueError(f'The architectural function {declarations[name]} has no declared symbol {name!r}: {path}')
        if path in changed:
            prior = _source_symbols(checkout, base, path)
            if path in includes:
                _omit_oracle_includes(actual, path, includes[path], checkout, tree)
                _omit_oracle_includes(prior, path, includes[path], checkout, base)
            allowed = expected | {name for name in declarations if name not in actual}
            untracked = sorted(name for name in prior.keys() | actual.keys()
                               if prior.get(name) != actual.get(name) and name not in allowed)
            if untracked or not allowed.intersection(prior.keys() | actual.keys()):
                missing = ', '.join(untracked) or 'no modeled current or recorded removed symbol'
                raise ValueError(f'Changed declarations without architecture coverage in {path}: {missing}')


def _serialize(document):
    return json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + '\n'


def check(checkout, base, tree, plan, reference):
    """Check the exact staged or committed tree independently of its working copy."""
    artifact = _artifact(plan, directory(checkout, tree))
    if directory(checkout,base)==DIRECTORY and artifact.parent.as_posix()!=DIRECTORY and (_entry(checkout,base,PurePosixPath(DIRECTORY)) or _entry(checkout,base,PurePosixPath('Graph/graph-snapshot.json'))):
        raise ValueError('Cannot downgrade the graph layout')
    paths = _changed_paths(checkout, base, tree, artifact, required=True)
    entry = _entry(checkout, tree, artifact)
    if entry is None or entry[:2] != ('100644', 'blob'):
        raise ValueError(f'Use a regular, non-executable product graph file: {artifact}')
    _architecture_sources(checkout, base, tree, plan, paths)
    tests = _test_overlay(checkout, tree, plan, paths)
    expected = _serialize(_document(base, plan, reference, paths, tests)).encode('utf-8')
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


def _refreshable(previous, document):
    if not isinstance(previous, dict):
        return False
    comparable = {**previous, 'implementationPaths': document['implementationPaths']}
    if document['version'] == 3:
        overlay = previous.get('tests')
        old = overlay.get('nodes') if isinstance(overlay, dict) else None
        new = document['tests']['nodes']
        if not isinstance(old, list) or len(old) != len(new):
            return False
        refreshed = []
        for former, current in zip(old, new):
            if not isinstance(former, dict) or 'binding' not in former:
                return False
            refreshed.append({**former, 'binding': current['binding']})
        comparable['tests'] = {**overlay, 'nodes': refreshed}
    return comparable == document


def write(checkout, base, tree, plan, reference):
    """Generate a reviewable artifact from the staged source paths, leaving staging to the caller."""
    artifact = _artifact(plan, directory(checkout, tree))
    if directory(checkout,base)==DIRECTORY and artifact.parent.as_posix()!=DIRECTORY and (_entry(checkout,base,PurePosixPath(DIRECTORY)) or _entry(checkout,base,PurePosixPath('Graph/graph-snapshot.json'))):
        raise ValueError('Cannot downgrade the graph layout')
    paths = _changed_paths(checkout, base, tree, artifact, required=False)
    _entry(checkout, tree, artifact)
    _architecture_sources(checkout, base, tree, plan, paths)
    tests = _test_overlay(checkout, tree, plan, paths)
    document = _document(base, plan, reference, paths, tests)
    path = _working_path(checkout, artifact)
    if path.exists():
        try:
            previous = graph.parse(path.read_bytes())
        except ValueError as error:
            raise ValueError(f'Will not overwrite a different working file: {artifact}') from error
        if not _refreshable(previous, document):
            raise ValueError(f'Will not overwrite a different working file: {artifact}')
    atomic_write(path, _serialize(document))
    return artifact.as_posix()

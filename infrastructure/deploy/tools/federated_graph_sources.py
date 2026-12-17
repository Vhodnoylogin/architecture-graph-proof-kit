"""Assemble the project graph from immutable journal and product revisions."""
from pathlib import Path
import os
import re
import subprocess

import dependency_graph as graph
import dolt_project
import dolt_runtime
import product_architecture
import product_identity
from product_development import repository_identity
import product_source_graph
from dolt_contract import CONTRACT, parse_contract
from dolt_native import DoltNative
from layout import project_relative

MANIFEST = 'index/graph-sources.json'
from graph_layout import SNAPSHOT, select
FRAGMENTS = product_source_graph.DIRECTORY
MAX_DOCUMENT = 8 * 1024 * 1024


def _shape(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError('Unexpected graph document fields, expected ' + ', '.join(required))


def _match(value, pattern, label):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError('Invalid ' + label)
    return value


def _list(value, label):
    if not isinstance(value, list):
        raise ValueError('Expected a list of ' + label)
    return value


def _path(value):
    if (not isinstance(value, str) or not value or len(value) > 4096 or '\\' in value
            or any(p in {'', '.', '..'} or p.casefold() == '.git' or ':' in p for p in value.split('/'))
            or any(ord(c) < 32 for c in value)):
        raise ValueError('Expected a portable repository-relative graph path')
    return value


class GitTree:
    """Read exact Git objects. Disable replacement refs, promisor fetches and inherited Git overrides."""

    def __init__(self, repo, commit):
        self.repo = Path(repo).resolve(strict=True)
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.env.update(GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='',
                        GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
        self.commit = _match(commit, graph.COMMIT, 'full Git commit')
        if self.run('cat-file', '-t', commit).stdout.strip() != b'commit':
            raise ValueError('Expected a Git commit object')
        self.tree = self.run('rev-parse', '--verify', commit + '^{tree}').stdout.decode().strip()
        self._trees = {}

    def run(self, *args, check=True):
        result = subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(self.repo), *args],
                                env=self.env, capture_output=True, timeout=30,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if check and result.returncode:
            raise ValueError('Pinned Git object unavailable: ' + ' '.join(args))
        return result

    def entries(self, tree):
        if tree not in self._trees:
            rows = {}
            for entry in self.run('ls-tree', '-z', tree).stdout.split(b'\0')[:-1]:
                header, raw = entry.split(b'\t', 1)
                name = raw.decode('utf8', errors='surrogateescape')
                rows.setdefault(name.casefold(), []).append((name, *header.decode('ascii').split()))
            self._trees[tree] = rows
        return self._trees[tree]

    def entry(self, path):
        tree = self.tree
        parts = _path(path).split('/')
        for index, name in enumerate(parts):
            matches = self.entries(tree).get(name.casefold(), [])
            if not matches:
                return None
            if len(matches) != 1 or matches[0][0] != name:
                raise ValueError('Ambiguous Git graph path: ' + path)
            _, mode, kind, tree = matches[0]
            if index != len(parts) - 1 and kind != 'tree':
                raise ValueError('Non-directory in Git graph path: ' + path)
        return mode, kind, tree

    def blob(self, path, *, optional=False):
        entry = self.entry(path)
        if entry is None and optional:
            return None
        if entry is None or entry[0] not in ('100644', '100755') or entry[1] != 'blob':
            raise ValueError('Missing or non-regular pinned Git blob: ' + path)
        oid = entry[2]
        if int(self.run('cat-file', '-s', oid).stdout) > MAX_DOCUMENT:
            raise ValueError('Graph document exceeds 8 MiB: ' + path)
        return self.run('cat-file', 'blob', oid).stdout


def _journal_snapshot(tree, project):
    prefix = project_relative(project) + '/'
    pin = dolt_project.checkpoint(tree.blob(prefix + dolt_project.POINTER).decode('utf8'))
    if not pin or graph.parse(tree.blob(prefix + dolt_project.STORAGE)) != dolt_project.DIRECT_DESCRIPTOR:
        raise ValueError('The journal revision requires a pinned direct Dolt store')
    raw = tree.blob(prefix + CONTRACT, optional=True)
    contract = parse_contract(raw) if raw is not None else None
    local = tree.repo.parent / 'local'
    executable = dolt_runtime.binary(local)
    if executable is None:
        raise ValueError('The pinned local Dolt runtime is unavailable')
    store = DoltNative(executable, local, project, contract=contract, allow_dependency_graph=True)
    if not (store.repo / '.dolt').is_dir() or not (store.home / '.dolt/config_global.json').is_file():
        raise ValueError('An existing Dolt repository and configuration are required')
    rows, edges = store.graph_snapshot(pin)
    return pin, graph.validate(rows, edges), edges


def validate_manifest(doc, project):
    _shape(doc, ('version', 'project', 'products'), ('links',))
    if type(doc['version']) is not int or doc['version'] != 1 or doc['project'] != project:
        raise ValueError('Wrong graph manifest version or project')
    ids = set()
    for item in _list(doc['products'], 'product pins'):
        _shape(item, ('id', 'commit', 'mode'), ('delegation','implementationCommit'))
        product = _match(item['id'], graph.ID, 'product ID')
        _match(item['commit'], graph.COMMIT, 'product commit')
        if product in ids or item['mode'] not in ('snapshot', 'fragments'):
            raise ValueError('Duplicate product pin or unsupported source mode: ' + product)
        if 'implementationCommit' in item:
            _match(item['implementationCommit'], graph.COMMIT, 'implementation commit')
            if item['mode'] != 'snapshot':
                raise ValueError('Only a metadata-only canonical snapshot can declare an implementation commit')
        if 'delegation' in item:
            if item['mode'] != 'snapshot':
                raise ValueError('A delegated product needs a canonical snapshot')
            _delegation(item['delegation'])
        ids.add(product)
    if any(rel == 'belongs-to' for rel, _, _ in _edges(doc.get('links', []))):
        raise ValueError('Manifest links cannot assign product ownership')
    return ids


def _edges(edges):
    result = {}
    for row in _list(edges, 'typed edges'):
        key = graph.edge_key(row)
        if key in result or key[0] not in graph.RELATIONS or not all(graph.ID.fullmatch(v) for v in key[1:]):
            raise ValueError('Duplicate or invalid graph edge: ' + repr(key))
        result[key] = row
    return result


def _delegation(spec):
    """A Git manifest authorizes custody of exact assertions in the journal's pinned Dolt graph."""
    _shape(spec, ('nodes', 'edges'))
    nodes, edges = {}, {}
    for item in _list(spec['nodes'], 'delegated nodes'):
        _shape(item, ('id', 'sha256'))
        name = _match(item['id'], graph.ID, 'delegated node ID')
        if name in nodes:
            raise ValueError('Duplicate delegated node: ' + name)
        nodes[name] = _match(item['sha256'], graph.DIGEST, 'delegated node digest')
    for item in _list(spec['edges'], 'delegated edges'):
        _shape(item, ('relation', 'source_id', 'target_id', 'sha256'))
        edge = {k: v for k, v in item.items() if k != 'sha256'}
        key, = _edges([edge])
        if key in edges:
            raise ValueError('Duplicate delegated edge: ' + repr(key))
        edges[key] = _match(item['sha256'], graph.DIGEST, 'delegated edge digest')
    return nodes, edges


def assertion_digest(assertion):
    """Digest one decoded node or edge for an explicit manifest delegation."""
    return graph.digest(graph.compact(assertion).encode('utf8'))


def _held_checkout(repo, journal, repository):
    if product_identity.is_local(repository):
        product_identity.verify_local_origin(repository, journal.repo, repo.repo, repo.run, revision=repo.commit)
        return
    expected = repository_identity(repository)
    for flag in ((), ('--push',)):
        urls = repo.run('remote', 'get-url', *flag, '--all', 'origin').stdout.decode('utf8').splitlines()
        if len(urls) != 1 or repository_identity(urls[0]) != expected:
            raise ValueError('The product checkout origin differs from the pinned journal repository identity')


def _verify_implementation_commit(tree, baseline):
    """Prove that the snapshot revision has the same implementation tree as a pinned ancestor."""
    known = tree.run('cat-file', '-t', baseline).stdout.strip()
    if known != b'commit' or tree.run('merge-base', '--is-ancestor', baseline, tree.commit, check=False).returncode:
        raise ValueError('The implementation commit must be an ancestor of the graph pin')
    paths = tree.run('diff-tree', '--no-commit-id', '--no-ext-diff', '--no-renames', '--ignore-submodules=none',
                     '-r', '-z', '--name-only', baseline, tree.commit).stdout.split(b'\0')[:-1]
    if any(path != select(tree.entry)[0].encode('ascii') for path in paths):
        raise ValueError('The graph metadata revision changes implementation files')


def prepare_product_snapshot(journal, project, journal_commit, product, product_checkout, product_commit):
    """Generate a packet for the first physical split, without modifying a Git repo or a Dolt checkpoint."""
    project_relative(project)
    _match(product, graph.ID, 'product ID')
    source = GitTree(journal, journal_commit)
    pin, nodes, rows = _journal_snapshot(source, project)
    if nodes.get(product, {}).get('kind') != 'product':
        raise ValueError('Product is absent from the registered journal graph: ' + product)
    if not Path(product_checkout).is_absolute():
        raise ValueError('Use an absolute product checkout binding')
    repo = GitTree(product_checkout, product_commit)
    repository = nodes[product]['payload']['repository']
    _held_checkout(repo, source, repository)
    if repo.entry(select(repo.entry)[0]) is not None:
        raise ValueError('The product already has a canonical graph; review the existing snapshot')
    edges = _edges(rows)
    owned = {s for rel, s, t in edges
             if rel == 'belongs-to' and t == product and nodes[s]['kind'] in product_source_graph.OWNED_KINDS}
    # A consumer pin, an inter-product edge or an observed historical relation remains at its journal source.
    parts = [edges[key] for key in sorted(edges)
             if key[1] in owned and (key[2] in owned or key[2] == product)
             and key[0] not in graph.USES and key[0] != 'supersedes']
    canonical = {'version': 1, 'product': product, 'nodes': [nodes[i] for i in sorted(owned)], 'edges': parts}
    delegation = {'nodes': [{'id': n['id'], 'sha256': assertion_digest(n)} for n in canonical['nodes']],
                  'edges': [{**e, 'sha256': assertion_digest(e)} for e in parts]}
    return {'snapshot': canonical, 'delegation': delegation,
            'basis': {'project': project, 'journalCommit': journal_commit, 'doltRevision': pin,
                      'product': product, 'repository': repository, 'productCommit': product_commit,
                      'productTree': repo.tree}}


def _withdraw_delegated(item, nodes, edges, node_origins, edge_origins, journal_owners):
    if 'delegation' not in item:
        return set()
    product = item['id']
    held_nodes, held_edges = _delegation(item['delegation'])
    for name, expected in held_nodes.items():
        prior = nodes.get(name)
        if (prior is None or name not in journal_owners or journal_owners[name] != product
                or prior['kind'] not in product_source_graph.OWNED_KINDS
                or assertion_digest(prior) != expected):
            raise ValueError('Delegated node differs from its journal baseline or owner: ' + name)
        del nodes[name], node_origins[name]
    for key, expected in held_edges.items():
        prior = edges.get(key)
        rel, source, target = key
        if (prior is None or source not in held_nodes or assertion_digest(prior) != expected
                or (rel in graph.USES or rel == 'supersedes')):
            raise ValueError('Delegated edge differs from its journal baseline, scope or protected pin: ' + repr(key))
        del edges[key], edge_origins[key]
    return set(held_nodes)


def _id_list(values, *, requirement=False):
    pattern = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}') if requirement else graph.ID
    items = [_match(v, pattern, 'fragment identifier') for v in _list(values, 'identifiers')]
    if len(set(items)) != len(items):
        raise ValueError('Duplicate fragment identifier')
    return items


def _fragment_overlay(doc):
    topology = doc['architecture']
    _shape(topology, ('product', 'nodes', 'edges', 'judgments'))
    if topology['product'] != doc['product']:
        raise ValueError('Fragment architecture belongs to a different product')
    nodes, *_ = product_architecture._graph(topology)
    judgments = product_architecture._index(topology['judgments'], 'architecture judgments')
    for item in judgments.values():
        _shape(item, ('id', 'node', 'premises'), ('obligation',))
        if not isinstance(item['node'], str) or nodes.get(item['node'], {}).get('kind') not in product_architecture.PROVABLE:
            raise ValueError('Unknown architecture judgment node')
        _id_list(item['premises'])
        if ('obligation' in item) != (nodes[item['node']]['kind'] == 'requirement'):
            raise ValueError('Fragment obligation and requirement judgment disagree')
        if 'obligation' in item:
            _match(item['obligation'], graph.ID, 'obligation')
    if doc['version'] != 3:
        return
    tests = doc['tests']
    _shape(tests, ('nodes', 'edges'))
    declarations = product_architecture._index(tests['nodes'], 'test declarations')
    for name, item in declarations.items():
        _shape(item, ('id', 'kind', 'obligation', 'binding'))
        if name in nodes or item['kind'] != 'test' or item['obligation'] not in doc['obligations']:
            raise ValueError('Invalid fragment test node')
        _match(item['obligation'], graph.ID, 'test obligation')
        binding = item['binding']
        _shape(binding, ('testSource', 'functionSource', 'assertionLines', 'controlSourceSha256', 'definitionSha256'),
               ('nativeSources',))
        for key in ('testSource', 'functionSource'):
            location = binding[key]
            _shape(location, ('path', 'symbol', 'sha256'))
            product_architecture._source_locator({k: location[k] for k in ('path', 'symbol')}, name)
            _match(location['sha256'], graph.DIGEST, 'source digest')
        _match(binding['definitionSha256'], graph.DIGEST, 'test definition digest')
        lines = _list(binding['assertionLines'], 'assertion lines')
        if not lines or any(type(n) is not int or n <= 0 for n in lines):
            raise ValueError('Invalid test assertion lines')
        controls = _list(binding['controlSourceSha256'], 'negative control digests')
        if not controls:
            raise ValueError('Missing archived negative control digest')
        for sha in controls:
            _match(sha, graph.DIGEST, 'negative control digest')
        if 'nativeSources' in binding:
            if not isinstance(binding['nativeSources'], dict):
                raise ValueError('Invalid native test source mapping')
            for path, sha in binding['nativeSources'].items():
                _path(path)
                _match(sha, graph.DIGEST, 'native source digest')
    keys = set()
    for edge in _list(tests['edges'], 'test edges'):
        rel, source, target = key = graph.edge_key(edge)
        valid = ((rel=='declares-test' and source==doc['product'] and target in declarations)
                 or (rel=='tests-function' and source in declarations and nodes.get(target, {}).get('kind')=='function')
                 or (rel=='verifies' and source in declarations
                     and nodes.get(target, {}).get('kind') in {'requirement', 'module-contract'}))
        if not valid or key in keys:
            raise ValueError('Invalid fragment test edge')
        keys.add(key)
    for name in declarations:
        if (('declares-test', doc['product'], name) not in keys
                or any(sum(r==relation and s==name for r, s, t in keys) != 1
                       for relation in ('tests-function', 'verifies'))):
            raise ValueError('Incomplete archived test bindings: ' + name)


def _fragment(doc, name, product):
    if not isinstance(doc, dict) or type(doc.get('version')) is not int or doc['version'] not in (1, 2, 3):
        raise ValueError('Unsupported product graph fragment version: ' + name)
    keys = ['version', 'id', 'product', 'base', 'features', 'requirements', 'obligations', 'graph', 'implementationPaths']
    if doc['version'] >= 2:
        keys.append('architecture')
    if doc['version'] == 3:
        keys.append('tests')
    _shape(doc, keys, ('planSha256', 'proofSha256'))
    if doc['product'] != product or _match(doc['id'], graph.ID, 'fragment ID')+'.json' != name:
        raise ValueError('Fragment name or product differs from its pin: ' + name)
    _match(doc['base'], graph.COMMIT, 'fragment baseline')
    if ('planSha256' in doc) != ('proofSha256' in doc):
        raise ValueError('Incomplete fragment plan/proof digest pair')
    for key in ('planSha256', 'proofSha256'):
        if key in doc:
            _match(doc[key], graph.DIGEST, 'fragment proof digest')
    _id_list(doc['features'])
    _id_list(doc['requirements'], requirement=True)
    _id_list(doc['obligations'], requirement=True)
    paths = [_path(p) for p in _list(doc['implementationPaths'], 'implementation paths')]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError('Duplicate or missing implementation paths')
    claims = doc['graph']
    _shape(claims, ('nodes', 'edges', 'removeEdges'))
    nodes = {}
    for claim in _list(claims['nodes'], 'fragment nodes'):
        _shape(claim, ('id', 'kind'))
        i = _match(claim['id'], graph.ID, 'fragment node ID')
        if i in nodes or not isinstance(claim['kind'], str) or claim['kind'] not in graph.FIELDS:
            raise ValueError('Invalid fragment node ' + i)
        nodes[i] = claim['kind']
    if nodes.get(product) != 'product' or any(nodes.get(i) != 'feature' for i in doc['features']):
        raise ValueError('Missing product or feature declaration in fragment: ' + name)
    add, remove = _edges(claims['edges']), _edges(claims['removeEdges'])
    if add.keys() & remove.keys():
        raise ValueError('A fragment both adds and removes the same edge')
    for rel, s, t in (*add, *remove):
        kinds = graph.RELATIONS[rel]
        if (s in nodes and nodes[s] not in kinds[0].split()) or (t in nodes and nodes[t] not in kinds[1].split()):
            raise ValueError('Conflicting typed endpoints in a historical fragment')
    if doc['version'] >= 2:
        _fragment_overlay(doc)
    return doc


def _origin(kind, owner, revision, path=None, blob=None):
    record = {'kind': kind, 'owner': owner, 'revision': revision}
    if path is not None:
        record.update(path=path, blob=blob)
    return record


def load_sources(journal, project, journal_commit, manifest, bindings):
    """Load a journal pin and all declared product Git objects without using working graph files."""
    prefix = project_relative(project) + '/'
    source = GitTree(journal, journal_commit)
    saved = graph.parse(source.blob(prefix + MANIFEST))
    ids = validate_manifest(saved, project)
    if manifest is not None and graph.compact(manifest) != graph.compact(saved):
        raise ValueError('The supplied graph manifest differs from the pinned journal')
    if not isinstance(bindings, dict) or set(bindings) != ids:
        raise ValueError('Local product checkout bindings must exactly match the pinned manifest roster')
    dolt, nodes, journal_edges = _journal_snapshot(source, project)
    return _compose(source, project, journal_commit, saved, bindings, dolt, nodes, journal_edges)


def workflow_rows(journal, project, commit, pin, rows, edges):
    """Apply the same pinned graph overlays to historical and live Dolt inputs."""
    prefix = project_relative(project) + '/'
    source = GitTree(journal, commit)
    if source.entry(prefix+MANIFEST) is None:
        return rows, edges
    manifest = graph.parse(source.blob(prefix + MANIFEST))
    ids = validate_manifest(manifest, project)
    config = source.repo.parent / 'local/graph-bindings' / (project + '.json')
    if config.resolve() != config:
        raise ValueError('Use direct graph bindings')
    bindings = graph.parse(config.read_bytes()) if config.exists() else {}
    if not isinstance(bindings,dict) or not ids <= bindings.keys():
        raise ValueError('Restore graph bindings for the pinned workflow roster')
    full = _compose(source, project, commit, manifest, bindings, pin,
                    dict(graph.validate(rows,edges)), edges)
    return [graph.node_row(n) for n in full['nodes']], full['edges']


def _compose(source, project, journal_commit, saved, bindings, dolt, nodes, journal_edges):
    prefix = project_relative(project) + '/'
    baseline = dict(nodes)
    registered = {i for i, n in baseline.items() if n['kind'] == 'product'}
    journal_origin = _origin('journal', 'journal:'+project, dolt)
    node_origins = {key: [journal_origin] for key in nodes}
    edges = _edges(journal_edges)
    edge_origins = {key: [journal_origin] for key in edges}
    journal_owners = {s: t for rel, s, t in edges if rel=='belongs-to'}
    sources, fragments, owners, delegated = [], [], {}, {}
    for item in saved['products']:
        for name in _withdraw_delegated(item, nodes, edges, node_origins, edge_origins, journal_owners):
            delegated[name] = item['id']
    for item in sorted(saved['products'], key=lambda item:item['id']):
        product, commit = item['id'], item['commit']
        if product not in registered:
            raise ValueError('Product is absent from the registered journal graph: ' + product)
        if not isinstance(bindings[product], (str, Path)) or not Path(bindings[product]).is_absolute():
            raise ValueError('Use an absolute local checkout binding: ' + product)
        repo = GitTree(bindings[product], commit)
        repository = baseline[product]['payload']['repository']
        _held_checkout(repo, source, repository)
        if 'implementationCommit' in item:
            _verify_implementation_commit(repo, item['implementationCommit'])
        snapshot, fragments_path = select(repo.entry)
        entry = repo.entry(snapshot)
        if (entry is not None) != (item['mode']=='snapshot'):
            raise ValueError('Canonical graph snapshot and declared product source mode disagree: ' + product)
        metadata = dict(item, repository=repository, tree=repo.tree, fragments=0)
        sources.append(metadata)
        if entry is not None:
            doc = graph.parse(repo.blob(snapshot))
            _shape(doc, ('version', 'product', 'nodes', 'edges'))
            if type(doc['version']) is not int or doc['version'] != 1 or doc['product'] != product:
                raise ValueError('Unsupported canonical graph version or owner: ' + product)
            origin = _origin('snapshot', product, commit, snapshot, entry[2])
            metadata['snapshotBlob'] = entry[2]
            claimed = set()
            for node in _list(doc['nodes'], 'canonical nodes'):
                graph.node_row(node)
                i = node['id']
                if (i in owners or (i in delegated and delegated[i] != product)
                        or (i in nodes and nodes[i] != node)
                        or (node['kind']=='product' and i != product)
                        or (i in nodes and i != product and journal_owners.get(i) != product)):
                    raise ValueError('Conflicting canonical node or owner: ' + i)
                claimed.add(i)
                owners[i] = product
                nodes[i] = node
                node_origins.setdefault(i, []).append(origin)
            claimed.add(product)
            for key, edge in _edges(doc['edges']).items():
                rel, s, t = key
                if s not in claimed or (rel=='belongs-to' and t != product):
                    raise ValueError('Canonical edge has a foreign source or owner: ' + repr(key))
                edges[key] = edge
                edge_origins.setdefault(key, []).append(origin)
        directory = repo.entry(fragments_path)
        if directory is not None:
            if directory[1] != 'tree':
                raise ValueError('The fragment directory must be a Git tree')
            for names in sorted(repo.entries(directory[2]).values()):
                if len(names) != 1:
                    raise ValueError('Ambiguous graph fragment filename')
                filename, _, kind, oid = names[0]
                path = fragments_path + '/' + filename
                if kind != 'blob' or not filename.endswith('.json'):
                    raise ValueError('Unsupported file in product graph fragments: ' + path)
                doc = _fragment(graph.parse(repo.blob(path)), filename, product)
                origin = _origin('fragment', product, commit, path, oid)
                fragments.append(dict(origin, document=doc))
                metadata['fragments'] += 1

    manifest_path = prefix + MANIFEST
    manifest_blob = source.entry(manifest_path)[2]
    manifest_origin = _origin('manifest', 'journal:'+project, journal_commit, manifest_path, manifest_blob)
    for key, edge in _edges(saved.get('links', [])).items():
        edges[key] = edge
        edge_origins.setdefault(key, []).append(manifest_origin)

    final_rows = [graph.node_row(node) for node in nodes.values()]
    if delegated:
        graph.validate_history([graph.node_row(n) for n in baseline.values()], journal_edges,
                               final_rows, list(edges.values()))
    final = graph.validate(final_rows, list(edges.values()))
    for i, owner in owners.items():
        if final[i]['kind'] in graph.RELATIONS['belongs-to'][0].split() and ('belongs-to', i, owner) not in edges:
            raise ValueError('Product node is attached to a foreign owner: ' + i)
    for item in fragments:
        origin = {k: v for k, v in item.items() if k != 'document'}
        claims = item['document']['graph']
        for node in claims['nodes']:
            i = node['id']
            if i in nodes:
                if nodes[i]['kind'] != node['kind']:
                    raise ValueError('Historical fragment disagrees about the type of ' + i)
                node_origins[i].append(origin)
        for edge in claims['edges']:
            key = graph.edge_key(edge)
            if key in edge_origins:
                edge_origins[key].append(origin)
    result = {
        'nodes': [final[i] for i in sorted(final)], 'edges': [edges[k] for k in sorted(edges)],
        'sources': {'journal': {'project': project, 'commit': journal_commit, 'doltRevision': dolt,
                              'manifestPath': manifest_path, 'manifestBlob': manifest_blob},
                   'products': sources},
        'origins': {'nodes': node_origins, 'edges': [dict(edges[k], origins=edge_origins[k]) for k in sorted(edges)],
                   'fragments': fragments, 'delegatedJournalNodes': {
                       name: {'owner': owner, 'journalSha256': assertion_digest(baseline[name]),
                              'state': 'present' if name in final else 'retired'}
                       for name, owner in sorted(delegated.items())}},
    }
    from federated_graph_view import collect_completions

    def read_journal_blob(name):
        if not isinstance(name, str) or not graph.KNOWLEDGE.fullmatch(name):
            raise ValueError('Completion evidence must be project-relative knowledge')
        return source.blob(prefix+name, optional=True)

    result['completions'] = collect_completions(result, read_journal_blob)
    # Resolve the optional journal only after the full native graph is known.
    # Older projects must retain the exact shape and digest of their generation.
    import federated_journal
    index = federated_journal.load(source, project, final.keys())
    if index is not None:
        result['journalGraph'] = index
    return result

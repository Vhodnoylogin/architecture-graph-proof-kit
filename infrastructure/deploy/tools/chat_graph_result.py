"""Append a chat's factual result to its product's journal graph."""
from contextlib import closing
from importlib import import_module
from pathlib import Path

import cycle_supervisor
import dependency_graph as graph
from dolt_project import ProjectStore
from dolt_session import DoltSession
from federated_graph_sources import GitTree, _held_checkout
from save_lock import SaveLock


def _checkout(journal, project, product, commit, repository, selected):
    if selected:
        candidates = [selected]
    else:
        scope = (cycle_supervisor._path(journal.repo), project, product)
        candidates = [row['checkout'] for row in cycle_supervisor.protected_targets()
                      if (row['repo'], row['project'], row['product']) == scope]
    for path in candidates:
        try:
            tree = GitTree(path, commit)
            top = Path(tree.run('rev-parse', '--show-toplevel').stdout.decode('utf8').strip()).resolve()
            if top != tree.repo or tree.run('merge-base', '--is-ancestor', commit, 'HEAD',
                                            check=False).returncode:
                continue
            _held_checkout(tree, journal, repository)
        except (ValueError, OSError):
            continue
        return
    raise ValueError('Use an existing commit from the selected product checkout history')


def _subject(nodes, edges, identifier):
    node = nodes.get(identifier)
    if node is None:
        raise ValueError('This feature is absent from the working journal graph. Use its registered product ID.')
    if node['kind'] == 'feature':
        owner, = graph.links(edges, identifier, 'belongs-to')
        return owner, identifier, [], []
    if node['kind'] != 'product':
        raise ValueError('Use a graph feature or its registered product ID')
    feature = f'{identifier}-chat-work-results'
    if not graph.ID.fullmatch(feature):
        feature = 'chat-work-results-' + graph.digest(identifier.encode('ascii'))
    anchor = {'id': feature, 'kind': 'feature',
              'payload': {'title': 'Recorded chat work results', 'state': 'declared'}}
    linked = {'relation': 'belongs-to', 'source_id': feature, 'target_id': identifier}
    if feature not in nodes:
        return identifier, feature, [anchor], [linked]
    if nodes[feature] != anchor or linked not in edges:
        raise ValueError('The chat result feature ID is already in use')
    return identifier, feature, [], []


def record(repo, project, values, *, checkout=None, expected_product=None):
    """Write one immutable observation to the working graph, with no plan or Git mutations."""
    if (not isinstance(values, list) or len(values) != 4 or values[0] != 'graph-result'
            or not all(isinstance(value, str) for value in values[1:])):
        raise ValueError('Use graph-result, a feature or product ID, a full product commit and a factual summary')
    _, subject, commit, summary = values
    if (not graph.ID.fullmatch(subject) or not graph.COMMIT.fullmatch(commit) or not summary.strip()
            or not summary.isprintable() or len(summary.encode('utf8')) > 1000):
        raise ValueError('Use a graph ID, full product commit and a printable single-line summary up to 1000 bytes')
    cli = import_module('dependency-graph')
    repo = Path(repo).resolve(strict=True)
    active, _ = cli.active_project(repo)
    if active != project:
        raise ValueError('Select the active project journal')
    store = ProjectStore(repo, project)
    from task_journal import owner, transact
    task = owner(repo,project,expected_product)
    if task:
        snapshot = store.native.graph_snapshot(store.point_at(cli.commit_sha(repo,'HEAD')))
        role = _subject(graph.validate(*snapshot),snapshot[1],subject)[0]
        if expected_product and expected_product!=role:
            raise ValueError('The graph feature belongs to a different product')
        observation = dict(subject=subject,commit=commit,summary=summary)
        return transact(task,dict(id=graph.digest(graph.compact(observation).encode()),
                                  product=role,observation=observation))
    with SaveLock(store.local / 'save.lock', report=False):
        store.require_readable()
        rows, edges = store.native.graph_snapshot()
        nodes = graph.validate(rows, edges)
        product, feature, new_nodes, new_edges = _subject(nodes, edges, subject)
        if expected_product is not None and expected_product != product:
            raise ValueError('The graph feature belongs to a different product')

        revision = cli.commit_sha(repo, 'HEAD')
        journal = GitTree(repo, revision)
        _checkout(journal, project, product, commit, nodes[product]['payload']['repository'], checkout)
        record_data = {'version': 1, 'kind': 'chat-graph-result', 'project': project, 'product': product,
                       'feature': feature, 'commit': commit, 'summary': summary}
        digest = graph.digest(graph.compact(record_data).encode('utf8'))
        identifier = f'chat-result-{digest}'
        observation = {'id': identifier, 'kind': 'observation', 'payload': {
            'title': summary, 'commit': commit, 'artifact': digest, 'locator': f'chat-graph-result/1/{identifier}'}}
        linked = {'relation': 'observed-on', 'source_id': identifier, 'target_id': feature}
        if identifier in nodes and nodes[identifier] != observation:
            raise ValueError('The chat result ID is already in use')
        edit = {'version': 1, 'nodes': [*new_nodes, observation], 'edges': [*new_edges, linked]}
        updated_rows, updated_edges = graph.patch(rows, edges, edit)
        pin = store.point_at(revision)
        saved = False
        if identifier in nodes and pin:
            saved_rows, saved_edges = store.native.graph_snapshot(pin)
            saved = graph.node_row(observation) in saved_rows and linked in saved_edges
        changed = identifier not in nodes
        if changed:
            with closing(DoltSession(store, under_save_lock=True)) as con, con:
                cli.edit_rows(con, rows, edges, updated_rows, updated_edges)
        dolt_base, working, _ = store.native.scope_position()
        return {'status': 'working' if changed else 'unchanged',
                'persistence': 'saved' if saved else 'working',
                'observation': identifier, 'feature': feature, 'product': product,
                'productCommit': commit, 'recordSha256': digest,
                'journalCommit': revision, 'doltPin': pin,
                'doltBase': dolt_base, 'doltWorking': working}

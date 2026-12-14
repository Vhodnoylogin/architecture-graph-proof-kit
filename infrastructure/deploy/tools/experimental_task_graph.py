"""Non-admitting, additive, task-bound pre-plan graph preparation experiment."""
from contextlib import closing
from importlib import import_module
import json
from pathlib import Path

import assignment_source
import cycle_supervisor as supervisor
import dependency_graph as graph
from dolt_project import ProjectStore
from dolt_session import DoltSession
import experimental_chat_history as history
import experimental_split_plan as split
from layout import project_relative
from package_runtime import verify_projection
import product_bootstrap
import product_plan
from save_lock import SaveLock
from scoped_save import commit


def scoped_edit(nodes, edges, product, edit):
    """Permit only new task scaffolding linked to features of the selected product."""
    if (not isinstance(edit, dict) or edit.keys() != {'version', 'nodes', 'edges'}
            or type(edit['version']) is not int or edit['version'] != 1 or not isinstance(edit['nodes'], list) or not 1 <= len(edit['nodes']) <= 16
            or not isinstance(edit['edges'], list) or not 1 <= len(edit['edges']) <= 32):
        raise ValueError('Use a bounded additive task graph draft')
    old = graph.validate(nodes, edges)
    if old.get(product, {}).get('kind') != 'product':
        raise ValueError('The task product is absent')
    added = {item.get('id'): item for item in edit['nodes'] if isinstance(item, dict)}
    if (len(added) != len(edit['nodes']) or set(added) & old.keys()
            or any(node.get('kind') not in {'feature', 'requirement', 'contract', 'obligation'}
                   for node in added.values())):
        raise ValueError('Task graph nodes must be new and of the allowed technical kinds')
    keys = [graph.edge_key(edge) for edge in edit['edges']]
    if len(keys) != len(set(keys)) or set(keys) & set(map(graph.edge_key, edges)):
        raise ValueError('Task graph links must be new and unique')
    owned = {source for relation, source, target in map(graph.edge_key, edges)
             if relation == 'belongs-to' and target == product and old.get(source, {}).get('kind') == 'feature'}
    features = {key for key, item in added.items() if item['kind'] == 'feature'}
    for identifier in features:
        if ('belongs-to', identifier, product) not in keys:
            raise ValueError('Each new feature must belong to the task product')
    for relation, source, target in keys:
        left, right = added.get(source), added.get(target)
        valid = (relation == 'belongs-to' and source in features and target == product
                 or relation == 'specifies' and left and left['kind'] == 'requirement' and target in owned | features
                 or relation == 'defines' and left and left['kind'] == 'requirement' and right and right['kind'] == 'contract'
                 or relation == 'checked-by' and left and left['kind'] == 'contract' and right and right['kind'] == 'obligation')
        if not valid:
            raise ValueError('Task graph links must stay within this product and new technical nodes')
    for identifier, node in added.items():
        if node['kind'] != 'feature' and not any(identifier in (source, target) for _, source, target in keys):
            raise ValueError('Each new technical node must be linked')
    return graph.patch(nodes, edges, edit)


def record(repo, project, *, session, product, checkout, source, task_id, task_text, sessions, draft):
    repo, checkout = Path(supervisor._path(repo)), Path(supervisor._path(checkout))
    if source['thread'] != session:
        raise ValueError('The task graph source must be the current session')
    directory = supervisor.draft_directory(repo, project)
    draft = Path(draft).absolute()
    if draft.parent != directory or draft.resolve() != draft or not draft.is_file() or draft.suffix != '.json':
        raise ValueError('Use a direct task graph draft in the project request directory')
    raw = draft.read_bytes()
    if len(raw) > 65536:
        raise ValueError('The task graph draft exceeds its size limit')
    edit = graph.parse(raw)
    if not isinstance(edit, dict) or edit.keys() != {'version','nodes','edges'}:
        raise ValueError('Use a bounded additive task graph draft')
    target = product_bootstrap._product(repo, project, supervisor.protected_targets(), product, checkout)
    product_bootstrap._started(session, target)
    generation = history.prompt_generation(repo, project, session)
    chat = history.snapshot(sessions, session)
    cli = import_module('dependency-graph')
    gate = import_module('product-gate')
    base = gate.Checkout(checkout).head()
    binding = assignment_source.bind_task(sessions, thread=session, message=source['message'], quote=source['quote'],
        session=session, project=project, product=product, checkout=str(checkout), task_id=task_id,
        task_text=task_text, product_commit=base)
    store = ProjectStore(repo, project)
    mutated = False
    with SaveLock(store.local / 'save.lock', report=False):
        verify_projection(repo, project)
        store.require_readable()
        head = store.git('rev-parse', '--verify', 'HEAD').stdout.strip()
        saved = store.point_at(head)
        native, working, parents = store.native.scope_position()
        if native != saved and parents != (saved,):
            raise ValueError('Other unsaved Dolt history needs isolated preparation')
        if native != saved and store.native._working_changes():
            raise ValueError('Other working Dolt rows need isolated preparation')
        saved_data = store.native.snapshot(saved)
        matches = [row for row in saved_data['decisions'] if (row.get('ref') or '').endswith(binding['bindingSha256'])]
        if len(matches) != 1:
            raise ValueError('Save this session task decision before the technical graph')
        split._decision({'id':task_id, 'decisions':[matches[0]['id']]}, saved_data, store.native.working_snapshot(),
                        sessions=sessions, source=source, session=session, project=project, product=product,
                        checkout=checkout, base=base, task_id=task_id, task_text=task_text)
        old_nodes, old_edges = store.native.graph_snapshot(saved)
        existing = {row['id']: row for row in old_nodes}
        requested = [graph.node_row(node) for node in edit.get('nodes', [])]
        if (requested and all(existing.get(row['id']) == row for row in requested)
                and all(graph.edge_key(edge) in set(map(graph.edge_key, old_edges)) for edge in edit.get('edges', []))):
            if store.native._working_changes() or native != saved:
                raise ValueError('Other working Dolt rows need isolated preparation')
            ids = {row['id'] for row in requested}
            keys = set(map(graph.edge_key, edit['edges']))
            previous_nodes = [row for row in old_nodes if row['id'] not in ids]
            previous_edges = [edge for edge in old_edges if graph.edge_key(edge) not in keys]
            restored_nodes, restored_edges = scoped_edit(previous_nodes, previous_edges, product, edit)
            if ({graph.compact(row) for row in restored_nodes} != {graph.compact(row) for row in old_nodes}
                    or {graph.edge_key(row) for row in restored_edges} != {graph.edge_key(row) for row in old_edges}):
                raise ValueError('The saved graph does not match this task draft')
            return {'status':'already-saved', 'experiment':'non-admitting', 'admission':False,
                    'journalCommit':head, 'doltCommit':saved}
        expected_nodes, expected_edges = scoped_edit(old_nodes, old_edges, product, edit)
        requirements = product_plan.tools()[1].load_entries(repo, project, cli.blob(repo, head,
            project_relative(project) + '/knowledge/requirements.json'))
        for node in edit['nodes']:
            if node['kind'] in {'requirement','obligation'}:
                kind = requirements.get(node['payload']['entry'], {}).get('kind')
                allowed = {'requirement','derived-requirement','invariant'} if node['kind'] == 'requirement' else {'obligation'}
                if kind not in allowed:
                    raise ValueError('Save each technical graph entry in the requirements manifest first')
            if node['kind'] == 'contract':
                cli.blob(repo, head, project_relative(project) + '/' + node['payload']['path'])
        canonical = lambda rows: sorted(graph.compact(row) for row in rows)
        current_nodes, current_edges = store.native.graph_snapshot()
        if native == saved and not store.native._working_changes():
            store.enable_dependency_graph()
            with closing(DoltSession(store, under_save_lock=True)) as con, con:
                cli.edit_rows(con, old_nodes, old_edges, expected_nodes, expected_edges)
            mutated = True
            current_nodes, current_edges = store.native.graph_snapshot()
        try:
            if (canonical(current_nodes) != canonical(expected_nodes)
                    or canonical(current_edges) != canonical(expected_edges)):
                raise ValueError('Other working graph rows need isolated preparation')
            revision = native if native != saved else 'WORKING'
            summary, = store.native._queries([f"SELECT * FROM DOLT_DIFF_SUMMARY('{saved}', '{revision}')"])
            if ({row.get('to_table_name') for row in summary} != {'dependency_nodes','dependency_edges'}
                    or any(row.get('schema_change') or row.get('diff_type') != 'modified' for row in summary)):
                raise ValueError('Other working Dolt rows need isolated preparation')
            native, working, _ = store.native.scope_position()
            if (draft.read_bytes() != raw or history.prompt_generation(repo, project, session) != generation
                    or history.snapshot(sessions, session) != chat or gate.Checkout(checkout).head() != base):
                raise ValueError('The task inputs changed while preparing the graph')
            product_bootstrap._started(session, target)
            store.enable_dependency_graph()
            result = commit(repo, project, store, {'version':1, 'gitHead':head, 'paths':[],
                            'dolt':{'base':saved,'working':working}}, 'Save task technical graph ' + task_id,
                            store.git, lambda *_args, **_kwargs: None)
            return {'status':'saved', 'experiment':'non-admitting', 'admission':False,
                    'nodes':len(edit['nodes']), 'edges':len(edit['edges']), **result}
        except (ValueError, RuntimeError, OSError) as error:
            if mutated:
                raise ValueError(str(error) + '; the task graph may remain as a working draft, not a saved result') from error
            raise

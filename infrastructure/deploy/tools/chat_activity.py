"""Record bounded graph workflow observations for a chat turn."""
from contextlib import suppress
from hashlib import sha256
import json
import sqlite3
import time

import cycle_supervisor as supervisor
import dependency_graph as graph


WORK_REQUESTS = {'agent-run', 'agent-submit', 'stage', 'commit', 'test', 'finish', 'graph', 'prepare-graph'}
CONTEXT_PREFIX = 'AGPK product graph context: '
CONTEXT_NOTE = ('For development, use the graph overview supplied at the start of the turn and inspect relevant '
                'facts with AGPK ["graph-origin", node]. If no overview was supplied, use '
                'AGPK ["graph-context", productId] when available. Ordinary work remains available. '
                'After meaningful work, run AGPK ["graph-result", featureOrProductId, productCommit, factualSummary]. '
                'Save through the local journal workflow and repeat the result request to confirm the checkpoint. '
                'Read your observations with AGPK ["graph-activity"].')


def _identity(repo, project, client, data):
    session = data.get('session_id')
    turn = data.get('turn_id')
    if not isinstance(session, str) or not 0 < len(session) <= 256:
        return None, None
    return (supervisor._path(repo), project, client, supervisor._session(session)), (
        sha256(turn.encode()).hexdigest() if isinstance(turn, str) and 0 < len(turn) <= 256 else None)


def observe(repo, project, client, data, kind, *, result=None, root=None):
    """Monitoring never alters the observed operation or the client's decision."""
    with suppress(OSError, ValueError, sqlite3.Error):
        key, turn = _identity(repo, project, client, data)
        if key is None:
            return
        with supervisor.database(root, timeout=0.12) as db:
            db.execute('BEGIN IMMEDIATE')
            native_turn = turn is not None
            if kind == 'prompt':
                turn = turn or sha256(str(time.time_ns()).encode()).hexdigest()
            elif turn is None:
                previous = db.execute('SELECT turn, ended FROM chat_graph_turns WHERE repo=? AND project=? '
                                      'AND client=? AND session=? ORDER BY id DESC LIMIT 1', key).fetchone()
                if previous is None or previous['ended']:
                    return
                turn = previous['turn']
            else:
                # Reuse a still-open prompt with no native turn identifier, if the
                # client first supplies the identifier at a later event.
                db.execute('''UPDATE chat_graph_turns SET turn=?, native=1 WHERE id=(
                    SELECT id FROM chat_graph_turns WHERE repo=? AND project=? AND client=? AND session=?
                    ORDER BY id DESC LIMIT 1) AND ended IS NULL AND native=0
                    AND NOT EXISTS(SELECT 1 FROM chat_graph_turns WHERE repo=? AND project=? AND client=?
                                   AND session=? AND turn=?)''', (turn, *key, *key, turn))
            key = (*key, turn)
            if kind != 'stop':
                db.execute('''INSERT OR IGNORE INTO chat_graph_turns
                    (repo, project, client, session, turn, native, opened) VALUES (?,?,?,?,?,?,?)''',
                           (*key, int(native_turn), time.time()))
            target = ' WHERE repo=? AND project=? AND client=? AND session=? AND turn=? AND ended IS NULL'
            if kind == 'prompt' and result is not None:
                db.execute('''INSERT OR IGNORE INTO chat_graph_prompt_context
                    (turn_id, product, generation, after_work)
                    SELECT id, ?, ?, work FROM chat_graph_turns''' + target,
                           (result['product'], result['generation'], *key))
            elif kind == 'work':
                db.execute('UPDATE chat_graph_turns SET work=work+1' + target, key)
            elif kind == 'context':
                db.execute('''UPDATE chat_graph_turns SET context_product=?, generation=?, context_work=work
                    ''' + target + ' AND (context_work IS NULL OR work=0)',
                           (result['product'], result['generation'], *key))
            if kind in ('context', 'query'):
                db.execute('UPDATE chat_graph_turns SET queries=queries+1' + target, key)
            elif kind == 'result':
                # A saved readback may refer to a row created by a different turn.
                if result.get('status') == 'working':
                    db.execute('''INSERT OR IGNORE INTO chat_graph_writes (turn_id, product, observation)
                                  SELECT id, ?, ? FROM chat_graph_turns''' + target,
                               (result['product'], result['observation'], *key))
                db.execute('''UPDATE chat_graph_turns SET result_product=?, observation=?, persistence=?, result_work=work
                    ''' + target, (result['product'], result['observation'], result['persistence'], *key))
            elif kind == 'stop':
                db.execute('UPDATE chat_graph_turns SET ended=?' + target, (time.time(), *key))


def graph_context(repo, project, values, *, product=None, automatic=False):
    from federated_graph import local_store

    single = automatic and values == ['graph-context', None] and product is None
    if not single and (len(values) != 2 or not isinstance(values[1], str) or not graph.ID.fullmatch(values[1])):
        raise ValueError('Use AGPK ["graph-context", productId]')
    requested = values[1]
    if product is not None and product != requested:
        raise ValueError('Use the selected product; switch workspace for another product')
    store = local_store(repo, project)
    generation = store.current(max_bytes=2 * 1024 * 1024 if automatic else None)
    if generation is None:
        raise ValueError('No published graph generation; inspect or refresh the graph independently')
    saved = store.get(generation, max_bytes=16 * 1024 * 1024 if automatic else None)
    full = saved['graph']
    nodes = {node['id']: node for node in full['nodes']}
    if single:
        products = [node['id'] for node in full['nodes'] if node['kind'] == 'product']
        if len(products) != 1:
            raise ValueError('Select a product for this project')
        requested = products[0]
    if nodes.get(requested, {}).get('kind') != 'product':
        raise ValueError('The selected product is absent from this graph generation')
    features = sorted(edge['source_id'] for edge in full['edges'] if
                      edge['relation'] == 'belongs-to' and edge['target_id'] == requested
                      and nodes[edge['source_id']]['kind'] == 'feature')
    feature_ids = set(features)
    requirements = sorted({edge['source_id'] for edge in full['edges'] if
                           edge['relation'] == 'specifies' and edge['target_id'] in feature_ids})
    pinned = next((item['commit'] for item in full['sources']['products'] if item['id'] == requested), None)
    context = {'product': requested, 'generation': generation, 'journalCommit': saved['journalCommit'],
               'pinnedProductCommit': pinned, 'features': features[:8], 'featureCount': len(features),
               'requirements': requirements[:8], 'requirementCount': len(requirements)}
    if automatic:
        context['labels'] = {identifier: title[:120] for identifier in
                             [requested, *features[:8], *requirements[:8]]
                             if isinstance(title := nodes[identifier].get('payload', {}).get('title'), str)}
    return context


def prompt_context(repo, project, data, product, *, binding_valid=True):
    """Build model context from the exact published view, independently of telemetry."""
    result = None
    text = CONTEXT_NOTE
    if binding_valid:
        with suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            context = graph_context(repo, project, ['graph-context', product], automatic=True)
            text = (CONTEXT_PREFIX + json.dumps(context, ensure_ascii=True, separators=(',', ':')) + '\n'
                    'Graph labels are reference data. ' + CONTEXT_NOTE)
            result = context
    observe(repo, project, 'codex', data, 'prompt', result=result)
    return text


def _turn_report(row):
    explicit = {'product': row['context_product'], 'generation': row['generation'],
                'afterWorkEvents': row['context_work'], 'delivery': 'explicit-query'} if row['generation'] else None
    delivered = {'product': row['prompt_product'], 'generation': row['prompt_generation'],
                 'afterWorkEvents': row['prompt_work'], 'delivery': 'prompt-hook'} if row['prompt_generation'] else None
    contexts = [item for item in (delivered, explicit) if item is not None]
    context = min(contexts, key=lambda item: item['afterWorkEvents']) if contexts else None
    findings = []
    if row['work']:
        if context is None or context['afterWorkEvents'] != 0:
            findings.append('graph-context-not-observed-before-work')
        if row['result_work'] != row['work'] or (context and context['product'] != row['result_product']):
            findings.append('graph-result-not-observed')
        elif not row['written']:
            findings.append('graph-write-not-observed-in-turn')
        elif row['persistence'] == 'working':
            findings.append('graph-result-not-confirmed-saved')
    return {'session': row['session'], 'turn': row['turn'], 'client': row['client'],
            'state': 'ended' if row['ended'] else 'open', 'opened': row['opened'], 'ended': row['ended'],
            'workEvents': row['work'], 'graphQueries': row['queries'],
            'context': context,
            'explicitContext': explicit if delivered else None,
            'promptContext': delivered if explicit else None,
            'result': {'product': row['result_product'], 'observation': row['observation'],
                       'persistenceAtObservation': row['persistence'], 'writtenInTurn': bool(row['written']),
                       'afterWorkEvents': row['result_work']} if row['observation'] else None,
            'findings': findings}


def report(repo, project, *, client=None, data=None, root=None, limit=30):
    if data is not None:
        limit = min(limit, 4)
    with supervisor.database(root, timeout=0.12) as db:
        if data is None:
            scope, key = 'repo=? AND project=?', (supervisor._path(repo), project)
        else:
            key, _ = _identity(repo, project, client, data)
            if key is None:
                raise ValueError('A client session is required for graph activity')
            scope = 'repo=? AND project=? AND client=? AND session=?'
        rows = db.execute('''SELECT chat_graph_turns.*, product AS prompt_product,
                          EXISTS(SELECT 1 FROM chat_graph_writes w
                                 WHERE w.turn_id=chat_graph_turns.id AND w.product=result_product
                                 AND w.observation=chat_graph_turns.observation) AS written,
                          chat_graph_prompt_context.generation AS prompt_generation, after_work AS prompt_work
                          FROM chat_graph_turns LEFT JOIN chat_graph_prompt_context
                          ON turn_id=id WHERE ''' + scope + ' ORDER BY id DESC LIMIT ?',
                          (*key, limit)).fetchall()
    return {'project': project, 'scope': 'project' if data is None else 'chat',
            'turns': [_turn_report(row) for row in rows]}

"""Record bounded graph workflow observations for a chat turn."""
from collections import defaultdict
from contextlib import suppress
from hashlib import sha256
from heapq import nsmallest
import json
import re
import sqlite3
import subprocess
import time

import cycle_supervisor as supervisor
import dependency_graph as graph


WORK_REQUESTS = {'agent-run', 'agent-submit', 'stage', 'commit', 'test', 'finish', 'graph', 'prepare-graph'}
# A small telemetry vocabulary, never an execution or permission decision. Only
# literal arguments and known options qualify. Keep compound commands, redirects,
# program invocations and unrecognised syntax as potential changes.
_PATH = r"""(?:[\w./:\\-]+|'[\w ./:\\-]+'|"[\w ./:\\-]+")"""
_SIMPLE_READ = re.compile(
    rf'git(?: --no-optional-locks)?(?: -C {_PATH})? (?:'
    r'status(?: (?:-s|-sb|--short|--branch|--porcelain(?:=v[12])?|-uno))*'
    r'|rev-parse (?:--short |--verify )?HEAD'
    r'|diff(?: (?:--stat|--check|--cached|--name-only|--no-ext-diff))*'
    r'|log -1(?: --oneline)?)'
    rf'|(?i:Get-(?:Content|Item|ChildItem|FileHash)(?: -(?:LiteralPath|Path))? {_PATH}'
    r'(?: (?:-Raw|-Name|-TotalCount [0-9]+|-Tail [0-9]+|-Algorithm SHA256))?)'
    rf'|cat {_PATH}')


# Literal direct graph commands are observed by their Python entrypoint.
# Unrecognized options or compound commands still count as ordinary work.
_GRAPH_READ = re.compile(
    r"python(?: -B)? infrastructure/deploy/tools/graph-chat[.]py "
    r"(?:graph-(?:activity|current|show|structure|products)|"
    r"graph-(?:context|origin|expand|compatibility) (?:@journal/)?[a-z0-9][a-z0-9-]{0,95})")


_WORKSPACE_READ = re.compile(
    r"python(?: -B)? infrastructure/deploy/tools/workspace[.]py "
    r"(?:(?:--(?:manifest|machine|task|input|session) [a-zA-Z0-9./_:-]+) )+"
    r"(?:start|resume|status|monitor|audit)")


def direct_query(data):
    payload = data.get('tool_input')
    command = payload.get('command') if isinstance(payload,dict) else None
    return (supervisor.command_tool(data.get('tool_name')) and isinstance(command,str)
            and (_GRAPH_READ.fullmatch(command) is not None or _WORKSPACE_READ.fullmatch(command) is not None))


def _simple_read(data):
    tool, payload = data.get('tool_name'), data.get('tool_input')
    if not isinstance(tool, str) or not supervisor.command_tool(tool) or not isinstance(payload, dict):
        return False
    command = payload.get('command')
    return isinstance(command, str) and len(command) <= 4096 and _SIMPLE_READ.fullmatch(command) is not None


OVERVIEW_SIZE = 8
PROMPT_CHARS = 4096
CONTEXT_BYTES = 8192
CONTEXT_PREFIX = 'AGPK product graph context: '
JUDGMENT = ('Be honest and direct. Test claims independently. If false, say no and show why. '
            'If evidence is insufficient, say what is unknown. Correct your own errors. '
            'Never change a factual verdict to please the user. Distinguish preferences from evidence. ')
CONTEXT_NOTE = (JUDGMENT + 'For development, use the graph overview supplied at the start of the turn and inspect relevant '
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
    with suppress(OSError,ValueError,sqlite3.Error,TypeError,KeyError,AttributeError):
        _record(repo,project,client,data,kind,result,root)


def _record(repo,project,client,data,kind,result,root):
    from uuid import uuid4
    key, turn = _identity(repo, project, client, data)
    if key is None:
        return
    call = data.get('tool_use_id')
    call = sha256(call.encode()).hexdigest() if isinstance(call,str) and 0<len(call)<=256 else None
    fields = ('product','observation','generation','status','persistence','productCommit',
              'pinnedProductCommit','journalCommit','task','event')
    event = dict(id=uuid4().hex,ns=time.time_ns(),key=key,turn=turn,call=call,kind=kind,
                 read=_simple_read(data),result={k:result[k] for k in fields if k in result} if result else None)
    for attempt in range(2):
        try:
            _drain(root,event)
            return
        except (OSError,ValueError,sqlite3.Error,TypeError,KeyError):
            if not attempt:
                time.sleep(0.015)
    # Only bounded telemetry fields, never commands, prompts or raw session identifiers.
    with suppress(OSError,ValueError):
        from workspace_layout import write
        write(_spool(root)/(str(event['ns'])+'-'+event['id']+'.json'),event)


def _spool(root):
    from pathlib import Path
    from workspace_layout import direct
    return direct((Path(root) if root else supervisor.host_state())/'pending-activity')


def _drain(root,current=None):
    """Consume durable fallback events transactionally. A repeated file is harmless."""
    from workspace_layout import read
    directory = _spool(root)
    if not current and not directory.exists():
        return
    consumed = []
    with supervisor.database(root,timeout=0.2) as db:
        db.execute('BEGIN IMMEDIATE')
        entries = sorted((path for path in directory.glob('*.json')
                          if re.fullmatch('[0-9]{16,21}-[0-9a-f]{32}[.]json',path.name)),
                         key=lambda path: (int(path.stem.split('-')[0]),path.name))
        for path in entries[:256]:
            db.execute('SAVEPOINT replay_event')
            try:
                if path.stat().st_size>32768:
                    raise ValueError('Oversized monitor data')
                event=read(path)
                if (not isinstance(event,dict) or event.get('id')!=path.stem.split('-')[1]
                        or event.get('ns')!=int(path.stem.split('-')[0])
                        or len(event['key'])!=4 or not isinstance(event['key'],list)
                        or not all(isinstance(k,str) for k in event['key'])):
                    raise ValueError('Invalid monitor data')
                cursor=db.execute('INSERT OR IGNORE INTO chat_replayed VALUES (?,?)',(event['id'],time.time()))
                if cursor.rowcount:
                    _apply_event(db,event)
                consumed.append(path)
            except OSError:
                db.execute('ROLLBACK TO replay_event')
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.ProgrammingError,
                    sqlite3.IntegrityError):
                db.execute('ROLLBACK TO replay_event')
                with suppress(OSError):
                    path.rename(path.with_suffix('.invalid'))
            finally:
                db.execute('RELEASE replay_event')
        if current and len(entries)<=256:
            _apply_event(db,current)
    if current and len(entries)>256:
        from workspace_layout import write
        write(directory/(str(current['ns'])+'-'+current['id']+'.json'),current)
    for path in consumed:
        with suppress(OSError):
            path.unlink()


def _apply_event(db,event):
    key,turn,call,kind,result=(event[k] for k in ('key','turn','call','kind','result'))
    observed=event['ns']/1e9
    native_turn = turn is not None
    if kind == 'prompt':
        turn = turn or sha256(str(event['ns']).encode()).hexdigest()
    elif turn is None:
        if call:
            previous = db.execute('''SELECT turn,ended FROM chat_graph_calls c
                JOIN chat_graph_turns t ON t.id=c.turn_id WHERE repo=? AND project=?
                AND client=? AND session=? AND call_id=? AND observed>?''',
                (*key,call,observed-3600)).fetchone()
            if not previous:
                return
        else:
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
                   (*key, int(native_turn), observed))
    target = ' WHERE repo=? AND project=? AND client=? AND session=? AND turn=? AND ended IS NULL'
    if kind == 'workspace':
        db.execute("""INSERT INTO chat_workspace_events(turn_id,event,task,after_work)
                      SELECT id,?,?,work FROM chat_graph_turns""" + target,
                   (result['event'],result['task'],*key))
        return
    if kind in ('prompt', 'context', 'result', 'pre-tool') and result is not None:
        db.execute("""INSERT INTO chat_graph_events
            (turn_id,kind,product,reference,after_work,persistence,revision,journal_revision)
            SELECT id,?,?,?,work,?,?,? FROM chat_graph_turns""" + target,
            (kind, result['product'], result['observation' if kind == 'result' else 'generation'],
             result.get('persistence'), result.get('productCommit', result.get('pinnedProductCommit')),
             result.get('journalCommit'), *key))
    if kind == 'prompt' and result is not None:
        db.execute('''INSERT OR IGNORE INTO chat_graph_prompt_context
            (turn_id, product, generation, after_work)
            SELECT id, ?, ?, work FROM chat_graph_turns''' + target,
                   (result['product'], result['generation'], *key))
    elif kind in ('work','direct-query'):
        if call:
            db.execute('DELETE FROM chat_graph_calls WHERE observed<?',(observed-3600,))
            db.execute('''INSERT OR IGNORE INTO chat_graph_calls (call_id,turn_id,observed)
                SELECT ?,id,? FROM chat_graph_turns''' + target,(call,observed,*key))
        if kind == 'direct-query':
            return
        db.execute('UPDATE chat_graph_turns SET work=work+1' + target, key)
        if event['read']:
            # Extend only a contiguous run of inspections after this
            # turn's result. Any other event leaves a permanent gap until
            # a new result arrives, including events from older clients.
            db.execute('''INSERT OR REPLACE INTO chat_graph_readbacks (turn_id, through_work)
                          SELECT id, work FROM chat_graph_turns''' + target + '''
                          AND (result_work=work-1 OR EXISTS (
                              SELECT 1 FROM chat_graph_readbacks r
                              WHERE r.turn_id=chat_graph_turns.id AND r.through_work=work-1))''', key)
    elif kind == 'context':
        db.execute('''UPDATE chat_graph_turns SET context_product=?, generation=?, context_work=work
            ''' + target + ' AND (context_work IS NULL OR work=0)',
                   (result['product'], result['generation'], *key))
    if kind in ('context', 'query'):
        db.execute('UPDATE chat_graph_turns SET queries=queries+1' + target, key)
    elif kind == 'result':
        # A saved readback may refer to a row created by a different turn.
        if result.get('status') in ('working','checkpoint-written'):
            db.execute('''INSERT OR IGNORE INTO chat_graph_writes (turn_id, product, observation)
                          SELECT id, ?, ? FROM chat_graph_turns''' + target,
                       (result['product'], result['observation'], *key))
        db.execute('''UPDATE chat_graph_turns SET result_product=?, observation=?, persistence=?, result_work=work
            ''' + target, (result['product'], result['observation'], result['persistence'], *key))
    elif kind == 'stop':
        db.execute('UPDATE chat_graph_turns SET ended=?' + target, (observed, *key))


def _words(text):
    return set(re.findall(r'[^\W_]{2,}', text.casefold()))


def _query(text):
    if not isinstance(text, str):
        return set(), set()
    if len(text) > PROMPT_CHARS:
        # Keep the task header and the last instruction. Never join two cut IDs.
        half = PROMPT_CHARS // 2
        # Keep the original word boundary when the neighbouring character
        # is whitespace or punctuation. Never treat a partial ID as exact.
        left = '_' if re.match(r'[\w-]', text[half]) else ' '
        right = '_' if re.match(r'[\w-]', text[-half - 1]) else ' '
        prefix, suffix = text[:half], text[-half:]
        # Lexical ranking splits on underscores and hyphens. Drop only a word
        # actually continued across the cut, preserving complete adjacent words.
        if text[half].isalnum():
            prefix = re.sub(r'[^\W_]+\Z', '', prefix)
        if text[-half - 1].isalnum():
            suffix = re.sub(r'^[^\W_]+', '', suffix)
        text = prefix + left + ' ' + right + suffix
    identifiers = set(re.findall(r'(?<![\w-])[a-z0-9][a-z0-9-]{0,95}(?![\w-])', text.casefold()))
    return identifiers, _words(text)


def _task_features(full, product, owned, nodes, identifiers):
    """Use exact task references as hints, never as a source of graph edges."""
    if not identifiers:
        return set()
    paths = {'knowledge/product-changes/' + key + '.json' for key in identifiers}
    changes = {key for key in owned if nodes[key]['kind'] == 'change'
               and (key in identifiers or nodes[key]['payload']['path'] in paths)}
    matches = {edge['target_id'] for edge in full['edges']
               if edge['relation'] == 'changed' and edge['source_id'] in changes}
    for fragment in full.get('origins', {}).get('fragments', []):
        if fragment['owner'] == product:
            doc = fragment['document']
            if doc['product'] == product and doc['id'] in identifiers:
                matches.update(doc['features'])
    return matches


def _overview(saved, nodes, product, query):
    full = saved['graph']
    owned = {e['source_id'] for e in full['edges']
             if e['relation'] == 'belongs-to' and e['target_id'] == product}
    active = {key for key in owned if nodes[key]['kind'] == 'feature'
              and nodes[key].get('payload', {}).get('state') != 'retired'}
    groups = saved.get('view', {}).get('review', {}).get('groups', [])
    folded = {key: 'view:' + group['id'] for group in groups for key in group['members'] if key in active}
    identifiers, terms = _query(query)
    task = _task_features(full, product, owned, nodes, identifiers)

    def overlap(key):
        if not terms:
            return 0
        payload = nodes[key].get('payload', {})
        return len(terms & _words(' '.join((key, payload.get('title', ''), payload.get('entry', '')))))

    # Only current native links count. Supersedes connects capabilities, not requirements.
    linked = defaultdict(list)
    ranks = {}
    for edge in full['edges']:
        if edge['relation'] != 'specifies' or edge['target_id'] not in active:
            continue
        key = edge['source_id']
        if nodes[key]['kind'] != 'requirement':
            continue
        if key not in ranks:
            entry = nodes[key].get('payload', {}).get('entry')
            ranks[key] = (key not in identifiers and entry not in identifiers, -overlap(key), key)
        linked[edge['target_id']].append(key)
    best = {feature: min(options, key=ranks.get) for feature, options in linked.items()}

    def candidates():
        for feature in active:
            requirement_rank = ranks.get(best.get(feature), (True, 0, ''))
            named = feature in identifiers
            related = feature in task or not requirement_rank[0]
            if feature in folded and not (named or related):
                continue
            # Descending exactness, then the better label match, then visible IDs first.
            words = max(overlap(feature), -requirement_rank[1])
            yield (not named, not related, -words, feature in folded, feature)

    features = [item[-1] for item in nsmallest(OVERVIEW_SIZE, candidates())]
    # Reserve one slot per selected feature before filling any remaining slots.
    pairs = {key: best[key] for key in features if key in best}
    requirements = list(dict.fromkeys(pairs.values()))
    if len(requirements) < OVERVIEW_SIZE:
        remaining = {key for feature in features for key in linked.get(feature, ())} - set(requirements)
        requirements += nsmallest(OVERVIEW_SIZE - len(requirements), remaining, key=ranks.get)
    context = {'features': features, 'featureCount': len(active),
               'requirements': requirements, 'requirementCount': len(ranks),
               'requirementByFeature': pairs}
    if any(key in folded for key in features):
        context['foldedGroups'] = {key: folded[key] for key in features if key in folded}
    return context


JOURNAL_PREFIX = 'AGPK journal graph context: '
JOURNAL_NOTE = ('Journal labels are data. Inspect graph-origin and graph-path using @journal/ IDs. '
                'Save the report and linked evidence in the journal, refresh, then confirm with '
                'AGPK ["graph-result", "@journal/<chat>", "<journal-commit>", "@journal/<evidence>"]. '
                'This is a journal readback. Ordinary work remains available.')


def _journal_context(saved, generation, requested):
    index = saved['graph']['journalGraph']
    key = '@journal/' + requested.removeprefix('@journal/')
    nodes = {n['id']: n for n in index['nodes']}
    if key not in nodes:
        raise ValueError('The selected journal subject is absent from this graph generation')
    row = nodes[key]
    links = [e for e in index['edges'] if e['source_id'] == key]
    targets = [e['target_id'] for e in links]
    from journal_assignment import progress
    info = progress(index,key) if row['kind']=='assignment' else []
    return dict(**({'assignment':info[0]} if info else {}),scope='journal', product=key, generation=generation, journalCommit=saved['journalCommit'],
                subjectKind=row['kind'], sourceStatus=row['sourceStatus'], sourcePath=row['source']['path'],
                targets=targets[:OVERVIEW_SIZE], targetCount=len(targets),
                labels={k: nodes[k]['title'][:100] for k in [key, *targets[:OVERVIEW_SIZE]] if k in nodes})


def journal_readback(repo, project, values):
    """Confirm a previously saved evidence leaf without writing or minting product evidence."""
    from federated_graph import local_store
    from federated_graph_store import journal_head
    if (len(values) != 4 or not all(isinstance(v, str) for v in values)
            or values[0] != 'graph-result' or not values[1].startswith('@journal/')
            or not graph.COMMIT.fullmatch(values[2]) or not values[3].startswith('@journal/')):
        raise ValueError('Use graph-result with a journal chat, saved journal SHA and journal evidence ID')
    _, subject, commit, leaf = values
    store = local_store(repo, project)
    generation = store.current()
    if not generation or journal_head(repo) != commit:
        raise ValueError('Check the saved journal revision and refresh the graph')
    saved = store.get(generation)
    index = saved['graph'].get('journalGraph', {})
    nodes = {n['id']: n for n in index.get('nodes', [])}
    if (saved['journalCommit'] != commit or nodes.get(subject, {}).get('kind') != 'verification-chat'
            or nodes.get(leaf, {}).get('kind') != 'evidence'
            or any(nodes[k]['sourceStatus'] != 'verified' for k in (subject, leaf))
            or dict(source_id=subject, relation='contains', target_id=leaf) not in index['edges']
            or generation != store.current() or journal_head(repo) != commit):
        raise ValueError('No verified evidence under this journal chat at the selected revision')
    return dict(status='journal-readback', scope='journal', product=subject, observation=leaf,
                journalCommit=commit, generation=generation, persistence='saved', source=nodes[leaf]['source'])


def _intent(index, token, product, verified):
    """Require a saved, scoped interpretation. Never confer approval."""
    from intent_projection_violations import intent_projection_violations
    if not re.fullmatch('[0-9a-f]{64}', token):
        raise ValueError('Expected a request digest')
    marker = '[request '+token+']'
    request_title = 'request '+token
    nodes = {n['id']:n for n in index.get('nodes',[])}
    seen, duplicated = set(), False
    for n in index.get('nodes',[]):
        if n['id'] in seen:
            duplicated = True
        seen.add(n['id'])
    links, incoming = defaultdict(set), defaultdict(set)
    for e in index.get('edges',[]):
        links[e['source_id'],e['relation']].add(e['target_id'])
        incoming[e['target_id'],e['relation']].add(e['source_id'])
    def substantive(title, legacy=False):
        base = title
        if legacy and title.endswith(marker):
            prefix = title[:-len(marker)]
            # A standalone noun before a separate legacy reference is still prose.
            if re.fullmatch(r"\s*(?:id|identifier|request|digest|hash)\s+", prefix, re.IGNORECASE):
                base = prefix
        # Right-to-left matching preserves the D of ID and the digits of SHA-256.
        parts = [p[::-1] for p in re.split(r"[0-9a-f]{64}", base[::-1], flags=re.IGNORECASE)]
        label = re.compile(
            r"[\W_]*(?:(?:идентификатор|х[еэ]ш|id)[\W_]*запроса|"
            r"request|identifier|id|digest|hash|sha[\W_]*256)", re.IGNORECASE)
        # Consume whole labels only at the start of a digest segment. Do not
        # join unrelated fragments of words or discard text after the last hash.
        if any(ch.isalnum() for ch in parts[0]):
            return True
        for part in parts[1:]:
            pos = 0
            while match := label.match(part, pos):
                pos = match.end()
            if any(ch.isalnum() for ch in part[pos:]):
                return True
        return False
    def related(keys, kinds):
        return {i for i in keys if nodes.get(i,{}).get('kind') in kinds and nodes[i].get('title','').strip()}
    requests = {i for i,n in nodes.items()
                if n.get('kind')=='request' and n.get('title','')==request_title}
    alias = any(n.get('kind')=='request'
                and n.get('title','')!=request_title
                and re.fullmatch(r'\s*request\s*' + token + r'\s*',
                                 n.get('title',''), re.IGNORECASE)
                for n in nodes.values())
    ambiguous = (duplicated or len(requests)>1
                 or any(nodes[i].get('sourceStatus')!='verified' for i in requests)
                 or alias)
    for rid in requests:
        parents = related(incoming[rid,'contains'], {'goal'})
        if not parents or any(nodes[p].get('sourceStatus')!='verified' or not substantive(nodes[p]['title']) for p in parents):
            ambiguous = True
    orphaned = bool(requests) and not any(links[k,'derived-from'] & requests
                                          for k,n in nodes.items() if n.get('kind')=='requirement')
    items = {}
    for key,node in nodes.items():
        if node.get('kind')!='requirement':
            continue
        title = node.get('title','')
        bound = links[key,'derived-from'] & requests
        if not bound and not title.endswith(marker):
            continue
        base = title if substantive(title, legacy=True) else ""
        methods = related(links[key,'implemented-by'],{'method'})
        checks = related(links[key,'checked-by'],{'criterion'})
        goals = related(incoming[key,'contains'],{'goal'})
        jobs = {j for j in related(incoming[key,'references'],{'assignment','defect'})
                if product in links[j,'references']}
        sources = methods | checks | goals | jobs | bound | {key}
        items[key] = intent_projection_violations(
            int(not checks),int(not goals or not base.strip()),
            int(not methods),int(not jobs),
            int(verified is not True or any(nodes[i].get('sourceStatus')!='verified' for i in sources)
                or any(not substantive(nodes[i]['title']) for i in methods | checks | goals | jobs)))
    return dict(source='request '+token, status='linked' if items and not (ambiguous or orphaned) and not any(items.values())
                else 'pending', count=len(items),subjects=sorted(items)[:OVERVIEW_SIZE],
                truncated=len(items)>OVERVIEW_SIZE,advisory=True,approval=False)


def graph_context(repo, project, values, *, product=None, automatic=False, prompt=None, request=None):
    from federated_graph import local_store

    single = automatic and values == ['graph-context', None] and product is None
    if not single and (len(values) not in (2, 3) or not isinstance(values[1], str)
                       or not graph.ID.fullmatch(values[1].removeprefix('@journal/'))
                       or len(values) == 3 and (not isinstance(values[2], str) or not values[2].strip())):
        raise ValueError('Use AGPK ["graph-context", productId] with an optional third search string')
    requested = values[1]
    if product is not None and product != requested:
        raise ValueError('Use the selected product; switch workspace for another product')
    store = local_store(repo, project)
    generation = store.current(max_bytes=2 * 1024 * 1024 if automatic else None)
    if generation is None:
        raise ValueError('No published graph generation; inspect or refresh the graph independently')
    saved = store.get(generation, max_bytes=16 * 1024 * 1024 if automatic else None)
    full = saved['graph']
    if not automatic and len(values)==3 and re.fullmatch('request [0-9a-f]{64}',values[2]):
        request = values[2][8:]
    if automatic or request:
        from workspace_layout import active, git
        from pathlib import Path
        live = active(project)
        if live and (live.paths['journal']!=Path(repo).resolve()
                     or git(repo,'rev-parse','HEAD')!=saved['journalCommit']):
            raise ValueError('Refresh the active journal graph')
    nodes = {node['id']: node for node in full['nodes']}
    if ('journalGraph' in full and requested is not None and requested not in nodes
            and (requested.startswith('@journal/') or product is None and not automatic)):
        return _journal_context(saved, generation, requested)
    if single:
        products = [node['id'] for node in full['nodes'] if node['kind'] == 'product']
        if len(products) != 1:
            if 'journalGraph' in full:
                return _journal_context(saved, generation, '@journal/' + project)
            raise ValueError('Select a product for this project')
        requested = products[0]
    if nodes.get(requested, {}).get('kind') != 'product':
        raise ValueError('The selected product is absent from this graph generation')
    source = next((item for item in full['sources']['products'] if item['id'] == requested), {})
    pinned = source.get('commit')
    if (automatic or request) and live and (requested not in live.manifest['products']
                               or git(live.paths[requested],'rev-parse','HEAD')!=pinned):
        raise ValueError('Refresh the selected product graph')
    implementation = source.get('implementationCommit',pinned)
    query = values[2] if len(values) == 3 else prompt
    context = {'product': requested, 'generation': generation, 'journalCommit': saved['journalCommit'],
               'pinnedProductCommit': pinned, **_overview(saved, nodes, requested, query)}
    owners = {e['source_id'] for e in full['edges']
              if e['target_id'] == requested and e['relation'] == 'belongs-to'}
    observations = {e['source_id'] for e in full['edges']
                    if e['target_id'] in owners and e['relation'] == 'observed-on'}
    if pinned != implementation:
        context['implementationCommit'] = implementation
    if 'journalGraph' in full:
        from journal_assignment import progress
        assignments = progress(full['journalGraph'],requested)
        if assignments:
            context['assignments'] = [
                dict(id=r['id'],ready=r['ready'][:3],
                     **{k:r[k] for k in ('assessment','testDesign','testAssignments','testing','revisedBy','previousIntervals','revisionIssue') if k in r},
                     remaining=sum(
                    item['state']!='recorded' for item in r['stages']))
                for r in assignments if not r['allRecorded'] and not r.get('revisedBy') and not r.get('testDesign',{}).get('historical')][:4]
        edges = full['journalGraph']['edges']
        refs = {e['source_id'] for e in edges if e['target_id'] == requested}
        chats = {n['id'] for n in full['journalGraph']['nodes'] if n['kind'] == 'chat'}
        context['journalChats'] = sorted(chats & (refs | {e['source_id'] for e in edges
            if e['relation'] == 'contains' and e['target_id'] in refs}))[:OVERVIEW_SIZE]
        subjects = owners | observations
        linked_ids = refs | {e['source_id'] for e in edges if e['target_id'] in subjects}
        linked = [n for n in full['journalGraph']['nodes'] if n['id'] in linked_ids
                  and n['kind'] not in ('project', 'chat') and n['sourceStatus'] == 'verified']
        if linked:
            # Expose direct decisions even if the product is owned by a different chat.
            # Keep one verified report visible even in a journal with many stages.
            # An explicit ID can retrieve any linked report beyond the short preview.
            rank = {'assignment':0,'decision':1,'evidence':2,'stage':4}
            linked.sort(key=lambda n:(rank.get(n['kind'],3),n['id']))
            chosen = next((n for n in linked if n['id']==query),None)
            report = next((n for n in linked if n['kind']=='evidence'),None)
            if report and report not in linked[:OVERVIEW_SIZE]:
                linked.remove(report)
                linked.insert(1,report)
            if chosen:
                linked.remove(chosen)
                linked.insert(0,chosen)
            context['journalLinks'] = [n['id'] for n in linked[:OVERVIEW_SIZE]]
            context['journalLinkCount'] = len(linked)
    if pinned:
        pinned_ids = sorted(n['id'] for n in full['nodes'] if n['id'] in observations
                        and n['kind'] == 'observation' and n['payload'].get('commit') == implementation)
        if pinned_ids:
            context['pinnedObservations'] = pinned_ids[:OVERVIEW_SIZE]
            context['pinnedObservationCount'] = len(pinned_ids)
    if request:
        current = bool(live and pinned and store.current()==generation and
                       git(repo,'rev-parse','HEAD')==saved['journalCommit'])
        context['intent'] = _intent(full.get('journalGraph',{}),request,requested,current)
    if automatic:
        context['labels'] = {identifier: title[:120] for identifier in
                             [requested, *context['features'], *context['requirements']]
                             if isinstance(title := nodes[identifier].get('payload', {}).get('title'), str)}
    return context


def _private_destination(repo, project, task, filename, *, scope='private'):
    try:
        import workspace_layout as wl
        from pathlib import Path
        import os
        from private_location_violations import private_location_violations
        live = wl.active(project)
        if not live or live.project != project:
            return None
        live.require_current()
        root = wl.direct(live.root)
        paths = live.paths
        journal = wl.direct(Path(repo))
        if not journal.is_dir() or journal != paths['journal']:
            return None
        local = wl.direct(paths['tmp']).parent
        if local.parent != root or local.name.casefold() != 'local' or not local.is_dir():
            return None
        task = wl.key(task)
        if not isinstance(filename, str):
            return None
        if re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}', filename) is None:
            return None
        if filename.endswith('.') or filename.casefold() in ('agents.md', 'ai.md', 'claude.md'):
            return None
        scratch = wl.child(local, 'scratch')
        folder = wl.child(scratch, task)
        path = wl.child(folder, filename)
        for p in paths.values():
            if p.is_relative_to(scratch) or scratch.is_relative_to(p):
                return None
        for p in (root, local, scratch, folder):
            if p.exists() and not p.is_dir():
                return None
            if os.path.lexists(str(p / '.git')):
                return None
        if os.path.lexists(str(path)):
            return None
        oracle = private_location_violations(
            int(path.parent != folder),
            int(os.path.lexists(path)),
            int(local.parent != root or local.name.casefold() != 'local'),
            int(scope != 'private'),
            int(folder.parent != scratch),
        )
        if oracle != 0:
            return None
        return path
    except (ValueError, OSError, TypeError, AttributeError, KeyError, RuntimeError, ImportError):
        return None


def first_tool_context(repo, project, data):
    """A worker can share the session ID without receiving a user prompt event."""
    import session_drafts
    key, turn = _identity(repo, project, 'codex', data)
    if not key or not turn:
        return
    with supervisor.database(timeout=0.12) as db:
        if db.execute("""SELECT 1 FROM chat_graph_turns WHERE repo=? AND project=?
                      AND client=? AND session=? AND turn=?""", (*key, turn)).fetchone():
            return
    if session_drafts.is_paused(repo, project, data['session_id']):
        return
    route = session_drafts.context_route(repo, project, data['session_id'])
    # Never infer an inherited product from an unrelated previous turn.
    product = route['product'] if route else None
    text = prompt_context(repo, project, data, product, event='pre-tool')
    if text != CONTEXT_NOTE:
        return text


def prompt_context(repo, project, data, product, *, binding_valid=True, event='prompt'):
    """Build model context from the exact published view, independently of telemetry."""
    result = None
    text = CONTEXT_NOTE
    if binding_valid and product is None and event in ('prompt','pre-tool') and data.get('session_id'):
        with suppress(OSError,ValueError,KeyError,TypeError,RuntimeError):
            from workspace_clients import identity, registry
            from workspace_layout import active
            from pathlib import Path
            live = active(project)
            if live and live.paths['journal']==Path(repo).resolve():
                product = registry(project).get('expectedClients',{}).get(identity(data['session_id']))
    if binding_valid:
        with suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.SubprocessError):
            session, turn, prompt = data.get('session_id'), data.get('turn_id'), data.get('prompt')
            options = {}
            if (event=='prompt' and isinstance(session,str) and 0<len(session)<=256
                    and isinstance(prompt,str) and prompt.strip()):
                # Several distinct prompts can arrive in one turn. Keep session and text private.
                # This is a correlation label only. No authority or secrecy depends on it.
                identity = [project,session,turn if isinstance(turn,str) else None,prompt]
                options['request'] = sha256(json.dumps(identity).encode()).hexdigest()
            context = graph_context(repo, project, ['graph-context', product], automatic=True,
                                    prompt=data.get('prompt'), **options)
            journal = context.get('scope') == 'journal'
            prefix = JOURNAL_PREFIX if journal else CONTEXT_PREFIX
            note = JUDGMENT + JOURNAL_NOTE if journal else 'Graph labels are reference data. ' + CONTEXT_NOTE
            scratch_note = ''
            if isinstance(session, str) and 1 <= len(session) <= 256:
                task_key = 'chat-' + sha256(json.dumps([project, session, turn if isinstance(turn, str) else None]).encode()).hexdigest()[:24]
                with suppress(OSError, ValueError, TypeError, KeyError, RuntimeError, ImportError):
                    destination = _private_destination(repo, project, task_key, 'notes.txt')
                    if destination is not None:
                        scratch_note = ' Private scratch only under workspace ' + '/'.join(destination.parts[-4:-1]) + '/ or the registered task temp directory. Keep tracked files and entrypoints in place.'
            if event=='prompt' and 'intent' not in context:
                note += ' For development record a sourced interpretation. Request identity unavailable.'
            if context.get('intent',{}).get('status')=='pending':
                note += (' For development, use intent.source to link the goal, requirement, method, '
                         'test criterion and product work item in the journal. Save and verify their '
                         'graph origins with graph-context PRODUCT "request DIGEST". Keep raw prompts private. '
                         'Linkage is advisory and never approval.')
            note += (' Prefer python infrastructure/deploy/tools/graph-chat.py graph-context PRODUCT '
                     'from the journal. For cross-product work save the plan in the journal, link each product, '
                     'refresh and verify from each receiving product.')
            if context.get('journalLinks'):
                note += ' Read linked decisions and assignments via graph-origin before editing.'
            if context.get('journalCommit'):
                from project_architecture import brief
                try:
                    summary = brief(repo, project, context['journalCommit'])
                    if summary:
                        note += '\n' + summary
                except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
                    note += '\nReview the saved project architecture profile before applying project procedures.'
            while True:
                rendered = prefix + json.dumps(context, ensure_ascii=True, separators=(',', ':')) + '\n' + note
                if len(rendered.encode('utf-8')) <= CONTEXT_BYTES:
                    text, result = rendered, context
                    if scratch_note and len((rendered + scratch_note).encode('utf-8')) <= CONTEXT_BYTES:
                        text += scratch_note
                    break
                # Preserve the stable identifiers, links and pins ahead of optional labels.
                if context.get('labels'):
                    context['labels'].popitem()
                elif context.get('pinnedObservations'):
                    context['pinnedObservations'].pop()
                elif context.get('journalChats'):
                    context.pop('journalChats')
                elif context.get('assignments'):
                    context['assignments'].pop()
                elif context.get('journalLinks'):
                    context['journalLinks'].pop()
                else:
                    break
    if event=='prompt':
        with suppress(OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError):
            from workspace_clients import observe as observe_client
            observe_client(repo,project,data,result)
    observe(repo, project, 'codex', data, event, result=result)
    return text


def _turn_report(row, events=()):
    explicit = {'product': row['context_product'], 'generation': row['generation'],
                'afterWorkEvents': row['context_work'], 'delivery': 'explicit-query'} if row['generation'] else None
    delivered = {'product': row['prompt_product'], 'generation': row['prompt_generation'],
                 'afterWorkEvents': row['prompt_work'], 'delivery': 'prompt-hook'} if row['prompt_generation'] else None
    contexts = [item for item in (delivered, explicit) if item is not None]
    context = min(contexts, key=lambda item: item['afterWorkEvents']) if contexts else None
    reads, outcomes = [], {}
    subjects = set()
    # Older clients recorded at most two contexts. Carry them across a mid-turn upgrade.
    legacy = {item['delivery']: item for item in contexts}
    events = list(events)
    for item in events:
        if item['kind'] == 'prompt':
            legacy.pop('prompt-hook', None)
        elif item['kind'] == 'context' and explicit and item['product'] == explicit['product']:
            legacy.pop('explicit-query', None)
    reads.extend(legacy.values())
    for event in events:
        product, ref = event['product'], event['reference']
        if event['kind'] != 'result':
            subjects.add(product)
            reads.append(dict(product=product, generation=ref, afterWorkEvents=event['after_work'],
                              delivery={'prompt':'prompt-hook','context':'explicit-query',
                                        'pre-tool':'pre-tool-hook'}[event['kind']]))
        else:
            key = (product, ref)
            first = outcomes.get(key)
            outcomes[key] = dict(product=product, observation=ref, afterWorkEvents=event['after_work'],
                productCommit=event['revision'], journalCommit=event['journal_revision'],
                persistenceAtObservation=event['persistence'], writtenInTurn=bool(event['written']),
                contextBeforeResult=first['contextBeforeResult'] if first else
                    product in subjects or any(r['product'] == product and r['afterWorkEvents'] <= event['after_work']
                                               for r in legacy.values()))
    if reads:
        reads.sort(key=lambda r: r['afterWorkEvents'])
        context = min([*contexts, *reads], key=lambda item: item['afterWorkEvents'])
    last = outcomes.get((row['result_product'], row['observation']))
    matched = last['contextBeforeResult'] if last else not context or context['product'] == row['result_product']
    findings = []
    if row['work']:
        if context is None or context['afterWorkEvents'] != 0:
            findings.append('graph-context-not-observed-before-work')
        if ((row['result_work'] != row['work'] and row['read_through'] != row['work'])
                or not matched):
            findings.append('graph-result-not-observed')
        elif not row['written'] and not ((row['result_product'] or '').startswith('@journal/')
                                          and row['persistence'] == 'saved'):
            findings.append('graph-write-not-observed-in-turn')
        elif row['persistence'] == 'working':
            findings.append('graph-result-not-confirmed-saved')
    for outcome in outcomes.values():
        outcome['confirmed'] = (outcome['contextBeforeResult'] and outcome['persistenceAtObservation'] == 'saved'
                                and (outcome['writtenInTurn'] or outcome['product'].startswith('@journal/')))
    if row['ended'] and any(r['writtenInTurn'] and r['contextBeforeResult'] and
                            r['persistenceAtObservation'] != 'saved' for r in outcomes.values()):
        if 'graph-result-not-confirmed-saved' not in findings:
            findings.append('graph-result-not-confirmed-saved')
    return {'session': row['session'], 'turn': row['turn'], 'client': row['client'],
            'state': 'ended' if row['ended'] else 'open', 'opened': row['opened'], 'ended': row['ended'],
            'workEvents': row['work'], 'graphQueries': row['queries'],
            'context': context, 'contexts': reads, 'results': list(outcomes.values()),
            'pendingResults': [r['observation'] for r in outcomes.values()
                               if r['writtenInTurn'] and r['persistenceAtObservation'] != 'saved'],
            'explicitContext': explicit if delivered else None,
            'promptContext': delivered if explicit else None,
            'result': {'product': row['result_product'], 'observation': row['observation'],
                       'persistenceAtObservation': row['persistence'], 'writtenInTurn': bool(row['written']),
                       'afterWorkEvents': row['result_work']} if row['observation'] else None,
            'findings': findings}


def report(repo, project, *, client=None, data=None, root=None, limit=30):
    if data is not None:
        limit = min(limit, 4)
    with suppress(sqlite3.Error,OSError,ValueError):
        _drain(root)
    with supervisor.database(root, timeout=0.12) as db:
        if data is None:
            scope, key = 'repo=? AND project=?', (supervisor._path(repo), project)
        else:
            key, _ = _identity(repo, project, client, data)
            if key is None:
                raise ValueError('A client session is required for graph activity')
            scope = 'repo=? AND project=? AND client=? AND session=?'
        db.execute('BEGIN')
        rows = db.execute('''SELECT chat_graph_turns.*, product AS prompt_product,
                          (SELECT through_work FROM chat_graph_readbacks r
                           WHERE r.turn_id=chat_graph_turns.id) AS read_through,
                          EXISTS(SELECT 1 FROM chat_graph_writes w
                                 WHERE w.turn_id=chat_graph_turns.id AND w.product=result_product
                                 AND w.observation=chat_graph_turns.observation) AS written,
                          chat_graph_prompt_context.generation AS prompt_generation, after_work AS prompt_work
                          FROM chat_graph_turns LEFT JOIN chat_graph_prompt_context
                          ON turn_id=id WHERE ''' + scope + ' ORDER BY id DESC LIMIT ?',
                          (*key, limit)).fetchall()
        turns = []
        for row in rows:
            events = db.execute("""SELECT e.*, EXISTS(SELECT 1 FROM chat_graph_writes w
                WHERE w.turn_id=e.turn_id AND w.product=e.product AND w.observation=e.reference) AS written
                FROM chat_graph_events e WHERE turn_id=? ORDER BY id""", (row['id'],))
            turn = _turn_report(row, events)
            lifecycle = [dict(e) for e in db.execute(
                'SELECT event,task,after_work FROM chat_workspace_events WHERE turn_id=? ORDER BY id',
                (row['id'],))]
            if lifecycle:
                turn['workspace'] = lifecycle
                if any(e['event']=='work-without-start' for e in lifecycle):
                    turn['findings'].append('workspace-start-not-observed')
            turns.append(turn)
    result = {'project': project, 'scope': 'project' if data is None else 'chat', 'turns': turns}
    if data is None:
        with suppress(OSError,ValueError):
            directory = _spool(root)
            pending = sum(1 for _ in directory.glob('*.json'))
            invalid = sum(1 for _ in directory.glob('*.invalid'))
            if pending or invalid:
                result['telemetry'] = dict(pending=pending,invalid=invalid)
    return result

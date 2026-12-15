from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
TOOLS = REPO / 'infrastructure/deploy/tools'
sys.path.insert(0, str(TOOLS))
import chat_activity
import cycle_supervisor
from federated_graph_store import Store


class ChatGraphActivityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.repo = self.folder / 'journal'
        self.repo.mkdir()
        self.host = self.folder / 'host'
        self.context = {'product': 'sample', 'generation': '1' * 64}
        self.result = {'product': 'sample', 'observation': 'chat-result-' + '2' * 64, 'persistence': 'working', 'status': 'working'}

    def observe(self, kind, session='chat-a', turn='turn-1', result=None, project='demo'):
        chat_activity.observe(self.repo, project, 'codex', {'session_id': session, 'turn_id': turn,
                              'prompt': 'private prompt', 'tool_input': {'command': 'private command'}},
                              kind, result=result, root=self.host)

    def report(self, session='chat-a', project='demo'):
        return chat_activity.report(self.repo, project, client='codex', data={'session_id': session},
                                    root=self.host)['turns']

    def test_only_current_chat_and_turn_count_and_stop_is_idempotent(self):
        self.observe('prompt')
        self.observe('context', session='chat-b', result=self.context)
        self.observe('context', project='other', result=self.context)
        self.observe('work')
        self.observe('result', turn='turn-2', result=self.result)
        self.observe('stop')
        first = self.report()[1]
        self.observe('stop')
        self.observe('context', result=self.context)
        self.assertEqual(first, self.report()[1])
        self.assertEqual(first['state'], 'ended')
        self.assertEqual(first['session'], sha256(b'chat-a').hexdigest())
        self.assertEqual(first['turn'], sha256(b'turn-1').hexdigest())
        self.assertEqual(first['findings'], ['graph-context-not-observed-before-work', 'graph-result-not-observed'])
        self.assertNotIn(b'private prompt', (self.host / 'cycle-supervision.sqlite').read_bytes())
        self.assertNotIn(b'private command', (self.host / 'cycle-supervision.sqlite').read_bytes())

    def test_context_and_result_must_be_in_order_and_same_product(self):
        self.observe('prompt')
        self.observe('context', result=self.context)
        self.observe('work')
        self.observe('result', result=dict(self.result, product='other'))
        self.assertEqual(self.report()[0]['findings'], ['graph-result-not-observed'])
        self.observe('result', result=self.result)
        self.assertEqual(self.report()[0]['findings'], ['graph-result-not-confirmed-saved'])
        self.observe('work')
        self.assertEqual(self.report()[0]['findings'], ['graph-result-not-observed'])
        self.observe('result', result=dict(self.result, status='unchanged', persistence='saved'))
        self.observe('stop')
        self.assertEqual(self.report()[0]['findings'], [])

    def test_readback_is_not_a_write_by_a_new_turn(self):
        self.observe('prompt', result=self.context)
        self.observe('work')
        for _ in range(3):
            self.observe('context', result=self.context)
        self.observe('result', result=self.result)
        replay = dict(self.result, status='unchanged', persistence='saved')
        self.observe('result', result=replay)
        self.observe('stop')
        original = self.report()[0]
        self.assertEqual(original['graphQueries'], 3)
        self.assertEqual(original['explicitContext']['afterWorkEvents'], 1)
        self.assertEqual(original['findings'], [])
        for session, turn in [('chat-b', 'turn-1'), ('chat-a', 'turn-2')]:
            self.observe('prompt', session, turn, self.context)
            self.observe('work', session, turn)
            self.observe('result', session, turn, replay)
            row = self.report(session)[0]
            self.assertEqual(row['findings'], ['graph-write-not-observed-in-turn'])
            self.assertFalse(row['result']['writtenInTurn'])
            self.assertEqual(row['result']['persistenceAtObservation'], 'saved')

    def test_readback_of_another_result_cannot_inherit_a_write(self):
        self.observe('prompt', result=self.context)
        self.observe('work')
        self.observe('result', result=self.result)
        self.observe('result', result=dict(self.result, observation='other', status='unchanged', persistence='saved'))
        self.assertEqual(self.report()[0]['findings'], ['graph-write-not-observed-in-turn'])

    def test_only_contiguous_simple_reads_can_follow_a_confirmed_result(self):
        spec = importlib.util.spec_from_file_location('chat_readback_hook', TOOLS / 'hooks/cycle-client-hook.py')
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)

        def event(command, tool='Bash'):
            data = {'session_id': 'chat-a', 'turn_id': 'turn-1', 'hook_event_name': 'PreToolUse',
                    'tool_name': tool, 'tool_input': {'command': command}}
            with patch.object(cycle_supervisor, 'host_state', return_value=self.host):
                self.assertEqual(hook.handle(self.repo, 'demo', 'codex', data), {})

        self.observe('prompt', result=self.context)
        event('git status')
        self.assertIn('graph-result-not-observed', self.report()[0]['findings'])
        self.observe('result', result=self.result)
        event('git rev-parse HEAD')
        self.assertEqual(self.report()[0]['findings'], ['graph-result-not-confirmed-saved'])
        saved = dict(self.result, status='unchanged', persistence='saved')
        self.observe('result', result=saved)
        for command in ('git status -sb', 'git -C "Private folder" diff --stat',
                        "Get-Content -LiteralPath 'local/Private folder/file.json' -Raw",
                        'Get-FileHash -LiteralPath file.json', 'cat notes.md'):
            event(command)
        row = self.report()[0]
        self.assertEqual(row['workEvents'], 7)
        self.assertEqual(row['result']['afterWorkEvents'], 2)
        self.assertEqual(row['findings'], [])
        self.assertNotIn(b'Private folder', (self.host / 'cycle-supervision.sqlite').read_bytes())
        for command, tool in [('git status', 'apply_patch'), ('git status; git add .', 'Bash'),
                              ('git status > notes', 'Bash'), ('git diff --output=out', 'Bash'),
                              ('git status\nmake test', 'Bash'), ('Get-Content $(Set-Content f 1)', 'shell'),
                              ('git commit -m test', 'Bash'), ('python task.py', 'Bash'),
                              ('AGPK ["test"]', 'apply_patch')]:
            with self.subTest(command=command, tool=tool):
                self.observe('result', result=saved)
                event(command, tool)
                event('git status')
                self.assertEqual(self.report()[0]['findings'], ['graph-result-not-observed'])

    def test_late_context_and_mixed_client_ids_are_handled(self):
        self.observe('prompt', turn=None)
        self.observe('work')
        self.observe('context', result=self.context)
        self.observe('result', turn=None, result=self.result)
        self.observe('stop', turn=None)
        self.assertEqual(len(self.report()), 1)
        row = self.report()[0]
        self.assertEqual(row['state'], 'ended')
        self.assertEqual(row['context']['afterWorkEvents'], 1)
        self.assertIn('graph-context-not-observed-before-work', row['findings'])

    def test_pointer_is_not_context_and_question_without_work_has_no_finding(self):
        self.observe('prompt')
        self.observe('query')
        self.observe('stop')
        row = self.report()[0]
        self.assertEqual(row['findings'], [])
        self.assertIsNone(row['context'])
        self.assertEqual(row['graphQueries'], 1)

    def test_context_is_bound_to_immutable_product_graph(self):
        store = Store(self.folder / 'local/federated-graphs/demo', 'demo')
        commit = 'a' * 40
        nodes = [{'id': 'sample', 'kind': 'product'}, {'id': 'feature', 'kind': 'feature'},
                 {'id': 'requirement', 'kind': 'requirement'}]
        edges = [{'relation': 'belongs-to', 'source_id': 'feature', 'target_id': 'sample'},
                 {'relation': 'specifies', 'source_id': 'requirement', 'target_id': 'feature'}]
        generation = store.put({'version': 1, 'project': 'demo', 'journalCommit': commit,
                                'graph': {'nodes': nodes, 'edges': edges, 'sources': {
                                    'products': [{'id': 'sample', 'commit': commit}]}}})
        with patch('federated_graph_store.journal_head', return_value=commit):
            store.switch(generation, None, self.repo)
        result = chat_activity.graph_context(self.repo, 'demo', ['graph-context', 'sample'], product='sample')
        self.assertEqual(result['generation'], generation)
        self.assertEqual(result['features'], ['feature'])
        self.assertEqual(result['requirements'], ['requirement'])
        with self.assertRaisesRegex(ValueError, 'selected product'):
            chat_activity.graph_context(self.repo, 'demo', ['graph-context', 'sample'], product='other')
        with patch.object(chat_activity, 'observe'):
            context = chat_activity.prompt_context(self.repo, 'demo', {}, 'sample')
            self.assertEqual(json.loads(context.splitlines()[0].removeprefix(chat_activity.CONTEXT_PREFIX)),
                             dict(result, labels={}))
            self.assertEqual(chat_activity.prompt_context(self.repo, 'demo', {}, None), context)
            self.assertEqual(chat_activity.prompt_context(self.repo, 'demo', {}, None, binding_valid=False),
                             chat_activity.CONTEXT_NOTE)
            nodes.append({'id': 'other', 'kind': 'product'})
            other = store.put({'version': 1, 'project': 'demo', 'journalCommit': commit,
                               'graph': {'nodes': nodes, 'edges': edges, 'sources': {'products': []}}})
            with patch('federated_graph_store.journal_head', return_value=commit):
                store.switch(other, generation, self.repo)
            self.assertEqual(chat_activity.prompt_context(self.repo, 'demo', {}, None), chat_activity.CONTEXT_NOTE)
            store._file(other).write_bytes(b'corrupt')
            self.assertEqual(chat_activity.prompt_context(self.repo, 'demo', {}, 'sample'), chat_activity.CONTEXT_NOTE)

    def test_legacy_database_retains_observations_and_separates_automatic_from_explicit(self):
        self.observe('prompt')
        self.observe('context', result=self.context)
        with closing(sqlite3.connect(self.host / 'cycle-supervision.sqlite')) as db, db:
            db.execute('DROP TABLE chat_graph_prompt_context')
        self.observe('prompt', turn='turn-2', result=self.context)
        self.observe('work', turn='turn-2')
        later = dict(self.context, generation='2' * 64)
        self.observe('context', turn='turn-2', result=later)
        current, old = self.report()
        self.assertEqual(old['context']['delivery'], 'explicit-query')
        self.assertEqual(current['context']['generation'], self.context['generation'])
        self.assertEqual(current['context']['afterWorkEvents'], 0)
        self.assertEqual(current['context']['delivery'], 'prompt-hook')
        self.assertEqual(current['explicitContext']['afterWorkEvents'], 1)
        self.assertEqual(current['explicitContext']['generation'], later['generation'])
        self.assertEqual(current['graphQueries'], 1)
        self.assertNotIn('graph-context-not-observed-before-work', current['findings'])

    def test_busy_spool_is_private_ordered_and_replay_safe(self):
        from unittest.mock import patch
        with patch.object(chat_activity.supervisor,'database',side_effect=sqlite3.OperationalError('busy')):
            self.observe('prompt',result=self.context)
            self.observe('work')
        folder = self.host/'pending-activity'
        saved = {p:p.read_bytes() for p in folder.glob('*.json')}
        self.assertEqual(len(saved),2)
        for raw in saved.values():
            self.assertNotIn(b'private',raw)
            self.assertNotIn(b'chat-a',raw)
        self.observe('work')
        self.assertFalse(list(folder.glob('*.json')))
        for p,raw in saved.items():
            p.write_bytes(raw)
        turn, = self.report()
        self.assertEqual(turn['workEvents'],2)
        self.assertEqual(turn['context']['afterWorkEvents'],0)

    def test_backlog_preserves_order_and_ignores_foreign_names(self):
        from unittest.mock import patch
        import json
        with patch.object(chat_activity.supervisor,'database',side_effect=sqlite3.OperationalError('busy')):
            self.observe('prompt',result=self.context)
        folder = self.host/'pending-activity'
        path, = folder.glob('*.json')
        event = json.loads(path.read_bytes())
        for i in range(256):
            row = dict(event,ns=event['ns']+i+1,id=f'{i:032x}',kind='work',result=None)
            (folder/f"{row['ns']}-{row['id']}.json").write_text(json.dumps(row))
        foreign = folder/'0000.json'
        foreign.write_text('unrelated')
        self.observe('work')
        self.assertEqual(len(list(folder.glob('*.json'))),3)
        turn, = self.report()
        self.assertEqual(turn['workEvents'],257)
        self.assertEqual(turn['context']['afterWorkEvents'],0)
        self.assertEqual(foreign.read_text(),'unrelated')

    def test_corrupt_telemetry_does_not_hide_next_turn(self):
        folder = self.host/'pending-activity'
        folder.mkdir(parents=True)
        path = folder/('1234567891234567890-'+'b'*32+'.json')
        path.write_bytes(b'{')
        self.observe('prompt',result=self.context)
        self.assertEqual(self.report()[0]['context']['product'],'sample')
        summary=chat_activity.report(self.repo,'demo',root=self.host)
        self.assertEqual(summary['telemetry']['invalid'],1)
        self.assertTrue(path.with_suffix('.invalid').is_file())

    def test_transient_busy_on_prompt_retries_without_duplicate(self):
        from unittest.mock import patch
        original = chat_activity.supervisor.database
        error=sqlite3.OperationalError('busy')
        error.sqlite_errorcode=sqlite3.SQLITE_BUSY
        with patch.object(chat_activity.supervisor,'database',
                          side_effect=[error,original(self.host)]) as attempt:
            self.observe('prompt', result=self.context)
        self.assertEqual(attempt.call_count,2)
        self.observe('work')
        turn, = self.report()
        self.assertEqual(turn['workEvents'],1)
        self.assertEqual(len(turn['contexts']),1)
        self.assertEqual(turn['context']['afterWorkEvents'],0)

    def test_parallel_cold_start_retains_each_context_and_work_event(self):
        start = Barrier(9)

        def writer(i):
            start.wait(timeout=10)
            self.observe('prompt', session=str(i), result=dict(self.context, product=f'product-{i}'))
            self.observe('work', session=str(i))

        with ThreadPoolExecutor(max_workers=9) as workers:
            list(workers.map(writer, range(9)))
        for i in range(9):
            row, = self.report(session=str(i))
            self.assertEqual(row['context']['product'], f'product-{i}')
            self.assertEqual(row['context']['afterWorkEvents'], 0)
            self.assertEqual(row['workEvents'], 1)

    def test_initialized_monitor_can_be_read_while_a_writer_is_active(self):
        self.observe('prompt', result=self.context)
        with cycle_supervisor.database(self.host) as writer:
            writer.execute('BEGIN IMMEDIATE')
            row, = self.report()
            self.assertEqual(row['context']['generation'], self.context['generation'])

    def test_schema_upgrade_is_atomic_on_failure(self):
        self.observe('prompt', result=self.context)
        with cycle_supervisor.database(self.host) as db:
            db.execute('DROP TABLE chat_graph_prompt_context')
        with patch.object(cycle_supervisor, 'SCHEMA', cycle_supervisor.SCHEMA + 'INVALID SQL;'):
            with self.assertRaises(sqlite3.OperationalError), cycle_supervisor.database(self.host):
                self.fail('partial migration was accepted')
        with closing(sqlite3.connect(self.host / 'cycle-supervision.sqlite')) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_graph_prompt_context'").fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM chat_graph_turns').fetchone()[0], 1)
        self.observe('prompt', result=self.context)
        self.assertEqual(self.report()[0]['context']['generation'], self.context['generation'])

    def test_context_in_prompt_survives_unavailable_telemetry(self):
        source = TOOLS / 'hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('chat_activity_prompt_hook_test', source)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        with patch.object(cycle_supervisor, 'database', side_effect=sqlite3.DatabaseError), \
                patch.object(cycle_supervisor, 'host_state', return_value=self.host), \
                patch.object(cycle_supervisor, 'client_event', side_effect=sqlite3.DatabaseError), \
                patch.object(chat_activity, 'graph_context', return_value=self.context):
            result = hook.handle(self.repo, 'demo', 'codex',
                {'session_id': 'chat-a', 'turn_id': 'turn-1', 'hook_event_name': 'UserPromptSubmit'},
                prompt_product='sample')
        self.assertEqual(set(result), {'hookSpecificOutput'})
        text = result['hookSpecificOutput']['additionalContext']
        self.assertTrue(text.startswith(chat_activity.CONTEXT_PREFIX))
        self.assertEqual(json.loads(text.splitlines()[0].removeprefix(chat_activity.CONTEXT_PREFIX)), self.context)

    def test_passive_hook_does_not_deny_shell_editor_or_stop_when_storage_fails(self):
        source = TOOLS / 'hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('chat_activity_hook_test', source)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        with patch.object(cycle_supervisor, 'database', side_effect=sqlite3.DatabaseError):
            for event, tool in [('PreToolUse', 'Bash'), ('PreToolUse', 'apply_patch'), ('Stop', None)]:
                result = hook.handle(self.repo, 'demo', 'codex',
                    {'session_id': 'chat-a', 'turn_id': 'turn-1', 'hook_event_name': event,
                     'tool_name': tool, 'tool_input': {'command': 'git status'}})
                self.assertEqual(result, {})

    def test_independent_product_results_and_pins(self):
        self.observe('prompt',result=self.context)
        self.observe('work')
        results = []
        for i,name in enumerate(('second','third','sample')):
            self.observe('context',result=dict(self.context,product=name))
            item = dict(self.result,product=name,observation='obs-'+str(i),productCommit=str(i)*40)
            self.observe('result',result=item)
            results.append(item)
        for item in reversed(results):
            self.observe('result',result=dict(item,status='unchanged',persistence='saved'))
        self.observe('stop')
        row, = self.report()
        self.assertEqual(row['findings'],[])
        self.assertEqual(len(row['contexts']),4)
        self.assertEqual([r['productCommit'] for r in row['results']],[str(i)*40 for i in range(3)])
        self.assertTrue(all(r['confirmed'] for r in row['results']))

    def test_context_arriving_after_write_cannot_retroactively_approve(self):
        self.observe('prompt',result=self.context)
        self.observe('work')
        other = dict(self.result,product='other')
        self.observe('result',result=other)
        self.observe('context',result=dict(self.context,product='other'))
        self.observe('result',result=dict(other,status='unchanged',persistence='saved'))
        row, = self.report()
        self.assertFalse(row['results'][0]['confirmed'])
        self.assertIn('graph-result-not-observed',row['findings'])

    def test_last_success_does_not_hide_earlier_pending(self):
        self.observe('prompt',result=self.context)
        self.observe('work')
        self.observe('result',result=dict(self.result,observation='pending'))
        self.observe('result',result=self.result)
        self.observe('result',result=dict(self.result,status='unchanged',persistence='saved'))
        self.observe('stop')
        row, = self.report()
        self.assertIn('graph-result-not-confirmed-saved',row['findings'])
        self.assertEqual(row['pendingResults'],['pending'])

    def test_parallel_tools_join_by_call_instead_of_last_open_turn(self):
        for turn in ('first','second'):
            self.observe('prompt',turn=turn,result=self.context)
            chat_activity.observe(self.repo,'demo','codex',
                dict(session_id='chat-a',turn_id=turn,tool_use_id='call-'+turn),'work',root=self.host)
        for call in ('call-first','never-observed'):
            chat_activity.observe(self.repo,'demo','codex',
                dict(session_id='chat-a',tool_use_id=call),'result',result=self.result,root=self.host)
        second,first = self.report()
        self.assertIsNone(second['result'])
        self.assertEqual(first['result']['observation'],self.result['observation'])

    def test_graph_inspection_is_not_new_work(self):
        cmd = 'python -B infrastructure/deploy/tools/graph-chat.py graph-context app'
        for suffix,expected in [('',True),(' && echo write',False),(' > result',False)]:
            self.assertEqual(chat_activity.direct_query(
                dict(tool_name='Bash',tool_input={'command':cmd+suffix})),expected)

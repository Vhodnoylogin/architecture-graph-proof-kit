"""The prompt can rank pinned facts but cannot choose their product or establish a new link."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import chat_activity as activity
import cycle_supervisor as supervisor
import dependency_graph as graph
from federated_graph_store import Store
from federated_graph_view import build_view, completion_review
from product_development import edge

spec = importlib.util.spec_from_file_location('relevance_hook', TOOLS / 'hooks/cycle-client-hook.py')
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


class ContextRelevance(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = root / 'journal'
        self.repo.mkdir()
        self.host = root / 'host'
        self.enterContext(patch.object(supervisor, 'host_state', return_value=self.host))
        self.store = Store(root / 'local/federated-graphs/demo', 'demo')
        self.nodes = [node('app', 'product', title='App', repository='https://example.org/demo/app')]
        self.edges = []
        self.full = {'nodes': self.nodes, 'edges': self.edges, 'origins': {'fragments': []},
                     'sources': {'products': [{'id': 'app', 'commit': 'b'*40}]}}

    def feature(self, key, title, requirement, *, owner='app', state='implemented', entry=None):
        self.nodes.extend([node(key, 'feature', title=title, state=state),
                           node(requirement, 'requirement', entry=entry or requirement)])
        self.edges.extend([edge('belongs-to', key, owner), edge('specifies', requirement, key)])

    def publish(self):
        graph.validate([graph.node_row(item) for item in self.nodes], self.edges)
        view = build_view(self.full, completion_review(self.full))
        generation = self.store.put({'version': 1, 'project': 'demo', 'journalCommit': 'a'*40,
                                     'graph': self.full, 'view': view})
        with patch('federated_graph_store.journal_head', return_value='a'*40):
            self.store.switch(generation, self.store.current(), self.repo)
        return generation

    def prompt(self, text):
        raw = activity.prompt_context(self.repo, 'demo', {'prompt': text}, 'app')
        self.assertLessEqual(len(raw.encode()), 8192)
        return json.loads(raw.splitlines()[0].removeprefix(activity.CONTEXT_PREFIX))

    def test_bound_task_and_requirement_displace_unrelated_alphabetical_entries(self):
        for i in range(12):
            self.feature(f'a{i}', 'Graph work', f'a-rule-{i}')
        self.feature('chat-graph-observation', 'Проверка контекста', 'z-scoped-rule', entry='prompt-binding')
        self.nodes.append(node('other', 'product', title='Other', repository='https://example.org/demo/other'))
        self.feature('foreign', 'Проверка контекста', 'foreign-rule', owner='other')
        generation = self.publish()
        target = 'chat-graph-observation'
        self.assertNotIn(target, self.prompt('')['features'])
        for query in ('foreign GRAPH WORK ' * 100 + target, 'ПРОВЕРКА контекста', 'z-scoped-rule',
                      'prompt-binding', 'x'*50000 + ' ' + target):
            with self.subTest(query=query[:20]):
                result = self.prompt(query)
                self.assertEqual(result['generation'], generation)
                self.assertEqual(result['pinnedProductCommit'], 'b'*40)
                self.assertEqual(result['features'][0], target)
                self.assertEqual(result['requirements'][0], 'z-scoped-rule')
                self.assertEqual(result['featureCount'], 13)
                self.assertEqual(len(result['features']), 8)
                self.assertEqual(len(result['requirements']), 8)
                self.assertEqual(set(result['requirementByFeature'].values()), set(result['requirements']))
                self.assertNotIn('foreign', result['features'])
        self.assertEqual(activity.prompt_context(self.repo, 'demo', {'prompt': 'app'}, None), activity.CONTEXT_NOTE)
        with self.assertRaisesRegex(ValueError, 'selected product'):
            activity.graph_context(self.repo, 'demo', ['graph-context', 'other', target], product='app')

    def test_distinct_words_tie_break_and_best_requirement_per_feature(self):
        self.feature('a', 'Audit', 'a-rule')
        self.feature('b', 'Audit workspace', 'b-rule')
        self.nodes.append(node('z-rule', 'requirement', entry='selected-entry'))
        self.edges.append(edge('specifies', 'z-rule', 'b'))
        self.publish()
        query = 'audit ' * 60 + 'workspace'
        self.assertEqual(self.prompt(query)['features'], ['b', 'a'])
        self.assertEqual(self.prompt('selected-entry')['requirementByFeature']['b'], 'z-rule')
        self.assertEqual(self.prompt('a selected-entry')['features'][0], 'a')
        self.nodes.reverse()
        self.edges.reverse()
        self.publish()
        self.assertEqual(self.prompt('audit')['features'], ['a', 'b'])
        self.assertEqual(self.prompt(query)['features'], ['b', 'a'])

    def test_fragments_only_identify_tasks_and_current_links_decide_requirements(self):
        self.feature('a', 'Alpha', 'active')
        self.feature('later', 'Beta', 'new-rule')
        self.feature('old', 'Original', 'obsolete', state='retired')
        self.full['origins']['fragments'] = [
            {'owner': product, 'document': {'id': task, 'product': product, 'features': ['later', 'old'],
                'requirements': ['obsolete'], 'graph': {'edges': [edge('specifies', 'obsolete', 'later')]}}}
            for product, task in [('app', 'work-42'), ('other', 'other-42')]]
        self.publish()
        self.assertEqual(self.prompt('other-42')['features'][0], 'a')
        result = self.prompt('work-42 old obsolete')
        self.assertEqual(result['features'], ['later', 'a'])
        self.assertEqual(result['requirements'], ['new-rule', 'active'])
        self.assertEqual(result['requirementCount'], 2)

    def test_exact_identifiers_at_both_boundaries_are_distinct_from_truncated_ids(self):
        left = 'x' * 2041 + ' target'
        right = 'target ' + 'x' * 2041
        for sep in (' ', '.', ',', '\n'):
            self.assertIn('target', activity._query(left + sep + 'x'*5000)[0])
            self.assertIn('target', activity._query('x'*5000 + sep + right)[0])
        for sep in ('-', 'a', '_', '1'):
            self.assertNotIn('target', activity._query(left + sep + 'x'*5000)[0])
            self.assertNotIn('target', activity._query('x'*5000 + sep + right)[0])

    def test_truncation_does_not_create_a_lexical_match(self):
        for word in ('target', 'задача'):
            pad = 'x' * (2047 - len(word))
            for query in (pad + ' ' + word + 'long ' + 'x'*5000,
                          'x'*5000 + ' long' + word + ' ' + pad):
                self.assertNotIn(word, activity._query(query)[1])
            self.assertIn(word, activity._query(pad + ' ' + word + ' ' + 'x'*5000)[1])
            self.assertIn(word, activity._query('x'*5000 + ' ' + word + ' ' + pad)[1])

    def test_only_exact_references_surface_folded_details(self):
        self.feature('live', 'Pending work', 'live-rule')
        self.feature('joined', 'Automated artifact', 'linked-rule')
        self.feature('peer', 'Companion', 'peer-rule')
        self.nodes.append(node('delivered', 'change', title='Release', commit='b'*40, record='c'*64,
                               path='knowledge/product-changes/ticket-12.json'))
        self.edges.extend([edge('belongs-to', 'delivered', 'app'), edge('changed', 'delivered', 'joined'),
                           edge('changed', 'delivered', 'peer')])
        self.full['completions'] = [{'change': 'delivered', 'features': ['joined', 'peer']}]
        self.publish()
        self.assertEqual(self.prompt('Automated artifact prefix-joined')['features'], ['live'])
        for query in ('joined', 'linked-rule', 'ticket-12', 'delivered'):
            result = self.prompt(query)
            self.assertEqual(result['foldedGroups']['joined'], 'view:delivered')
            self.assertEqual(result['requirementByFeature']['joined'], 'linked-rule')

    def test_prompt_and_explicit_hook_share_scope_without_recording_query_text(self):
        self.feature('alpha', 'Primary', 'first')
        self.feature('omega', 'Secondary', 'last')
        self.publish()
        secret = 'private-string-no-persistence'
        data = {'session_id': 'fixture', 'turn_id': 'one'}
        with patch.object(supervisor, 'client_event', return_value=''):
            delivered = hook.handle(self.repo, 'demo', 'codex', dict(data, hook_event_name='UserPromptSubmit',
                                    prompt=secret + ' omega'))
        text = delivered['hookSpecificOutput']['additionalContext']
        self.assertNotIn(secret, text)
        self.assertEqual(json.loads(text.splitlines()[0].removeprefix(activity.CONTEXT_PREFIX))['features'][0], 'omega')
        command = 'AGPK ' + json.dumps(['graph-context', 'app', secret + ' alpha'])
        selected = hook.handle(self.repo, 'demo', 'codex', dict(data, hook_event_name='PreToolUse',
                               tool_name='Bash', tool_input={'command': command}))
        response = selected['hookSpecificOutput']['permissionDecisionReason']
        self.assertNotIn(secret, response)
        self.assertEqual(json.loads(response)['features'][0], 'alpha')
        turn = activity.report(self.repo, 'demo', client='codex', data=data)['turns'][0]
        self.assertEqual(turn['graphQueries'], 1)
        self.assertEqual(turn['context']['delivery'], 'prompt-hook')
        for file in self.host.glob('cycle-supervision.sqlite*'):
            self.assertNotIn(secret.encode(), file.read_bytes())

    def test_long_labels_and_missing_publication(self):
        self.assertEqual(activity.prompt_context(self.repo, 'demo', {'prompt': 'missing'}, 'app'),
                         activity.CONTEXT_NOTE)
        for i in range(12):
            self.feature(f'f{i}' + 'x'*90, '🙂'*180, f'r{i}' + 'y'*90)
        self.publish()
        result = self.prompt(None)
        self.assertEqual(len(result['features']), 8)
        self.assertEqual(len(result['requirements']), 8)
        self.assertIn(result['features'][0], result['labels'])

    def test_automatic_read_limits_and_untrusted_binding_leave_only_guidance(self):
        with patch('federated_graph.local_store') as lookup:
            data = {'prompt': 'find an entry'}
            self.assertEqual(activity.prompt_context(self.repo, 'demo', data, 'app', binding_valid=False),
                             activity.CONTEXT_NOTE)
            lookup.assert_not_called()
            store = lookup.return_value
            store.current.return_value = '1'*64
            store.get.side_effect = ValueError('oversize')
            self.assertEqual(activity.prompt_context(self.repo, 'demo', data, 'app'), activity.CONTEXT_NOTE)
            store.current.assert_called_once_with(max_bytes=2 * 1024 * 1024)
            store.get.assert_called_once_with('1'*64, max_bytes=16 * 1024 * 1024)

    def test_capability_replacement_does_not_retire_consumer_requirement(self):
        self.feature('consumer', 'Uses pinned exporter', 'stable-rule')
        for version in ('1', '2'):
            key = 'api-' + version
            self.nodes.append(node(key, 'capability', title='Exporter', key='api', version=version,
                                   commit=version*40, contract=version*64))
            self.edges.append(edge('belongs-to', key, 'app'))
        self.edges.extend([edge('uses-runtime', 'consumer', 'api-1'), edge('supersedes', 'api-2', 'api-1')])
        self.publish()
        self.assertEqual(self.prompt('api-2')['requirementByFeature'], {'consumer': 'stable-rule'})

    def test_first_worker_command_has_fallback_without_own_prompt(self):
        self.feature('api','Test','req')
        self.publish()
        data = dict(session_id='worker',turn_id='t',hook_event_name='PreToolUse',
                    tool_name='Bash',tool_input={'command':'git status'})
        response = hook.handle(self.repo,'demo','codex',data)
        self.assertIn('additionalContext',response['hookSpecificOutput'])
        self.assertEqual(hook.handle(self.repo,'demo','codex',data),{})
        row, = activity.report(self.repo,'demo')['turns']
        self.assertEqual(row['context']['delivery'],'pre-tool-hook')
        self.assertEqual(row['context']['afterWorkEvents'],0)
        self.assertEqual(row['workEvents'],2)

    def test_graph_cli_and_linked_decision(self):
        self.feature('api','Test','req')
        self.full['journalGraph'] = dict(
            nodes=[dict(id='@journal/'+i,kind='decision',sourceStatus=status)
                   for i,status in [('plan','verified'),('obsolete','stale')]],
            edges=[edge('references','@journal/'+i,'app') for i in ('plan','obsolete')])
        self.publish()
        from importlib import import_module
        cli = import_module('graph-chat')
        value = cli.execute(self.repo,'demo',['graph-context','app'],'session','turn')
        self.assertEqual(value['journalLinks'],['@journal/plan'])
        self.assertEqual(self.prompt('')['journalLinks'],value['journalLinks'])
        with self.assertRaises(ValueError):
            cli.execute(self.repo,'demo',['graph-context','unknown'],'session','turn')


    def test_stages_do_not_hide_result(self):
        self.full['journalGraph'] = dict(nodes=[],edges=[])
        index = self.full['journalGraph']
        for kind,number in [('decision',10),('stage',7),('evidence',20)]:
            for i in range(number):
                name = '@journal/'+kind+str(i)
                index['nodes'].append(dict(id=name,kind=kind,sourceStatus='verified'))
                index['edges'].append(edge('references',name,'app'))
        self.publish()
        from chat_activity import graph_context
        visible = graph_context(self.repo,'demo',['graph-context','app'])
        self.assertEqual(visible['journalLinkCount'],37)
        self.assertIn('@journal/evidence0',visible['journalLinks'])
        exact = graph_context(self.repo,'demo',['graph-context','app','@journal/evidence9'])
        self.assertEqual(exact['journalLinks'][0],'@journal/evidence9')

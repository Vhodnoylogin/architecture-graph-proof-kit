"""Owner stop and resume operate on the original drafts, independently of edit approval."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_session_control as control

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import chat_activity
import experimental_session_router as router
from federated_graph_store import Store
import session_drafts as drafts


class ResumeDraftTests(unittest.TestCase):
    setUp = control.StopPromptCheckpoint.setUp
    git = staticmethod(control.StopPromptCheckpoint.git)
    _event = control.StopPromptCheckpoint._event

    def command(self, *values):
        event = self._event('PreToolUse', tool_name='Bash',
                            tool_input={'command': 'AGPK ' + json.dumps(values)})
        return event['hookSpecificOutput']['permissionDecisionReason']

    def select(self):
        self.route['productCommit'] = self.git(self.product, 'rev-parse', 'HEAD').decode().strip()
        source, token, marker = router._route_path(*self.args[:3])
        key = router.workspace_token(source, self.project, self.session, self.route['product'],
                                     self.route['sourceCheckout'])
        self.marker = marker
        self.retained = marker.parent / token / (key + '.json')
        self.retained.parent.mkdir(parents=True)
        for selection in (marker, self.retained):
            selection.write_text(json.dumps(self.route), encoding='utf8')
        store = Store(self.repo.parent / 'local/federated-graphs/demo', self.project)
        commit = self.route['productCommit']
        products = ['billing', 'other']
        graph = {'nodes': [{'kind': 'product', 'id': p} for p in products], 'edges': [],
                 'sources': {'products': [{'id': p, 'commit': commit} for p in products]}}
        generation = store.put({'version': 1, 'project': self.project, 'journalCommit': commit,
                                'graph': graph})
        with patch('federated_graph_store.journal_head', return_value=commit):
            store.switch(generation, None, self.repo)
        return generation

    def test_stop_before_private_copy_matches_readback_and_allows_later_capture(self):
        first = json.loads(self.command('session-save-stop'))
        self.assertEqual(first['snapshot'], 'no-private-route')
        self.assertEqual(json.loads(self.command('session-status'))['snapshot'], first['snapshot'])
        self.select()
        second = json.loads(self.command('session-save-stop'))
        self.assertEqual(second['snapshot'], 'captured')
        self.assertEqual(first['checkpoint'], second['checkpoint'])
        self.marker.unlink()
        lost = self._event('UserPromptSubmit', prompt='Продолжай работу')
        self.assertIn('remains paused', lost['systemMessage'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(json.loads(self.command('session-status'))['snapshot'], 'captured')
        restored = json.loads(self.command('session-restore'))
        self.assertEqual((Path(restored['directory']) / 'journal/index-0/both.txt').read_bytes(),
                         b'staged\n')

    def test_damaged_verifier_preserves_resume_and_graph_reads_without_authorizing_execution(self):
        generation = self.select()
        ready = self.journal.parent / 'ready.json'
        ready.write_text('{}', encoding='utf8')
        for missing_ready in (False, True):
            with self.subTest(missing_ready=missing_ready):
                if missing_ready:
                    ready.unlink()
                with patch.object(router, 'resolve', side_effect=ValueError('No verified isolation')) as verify:
                    self.assertIn('captured', self._event('UserPromptSubmit',
                                  prompt='Сохрани работу и остановись')['systemMessage'])
                    self.assertIn('new user request', self.command('session-resume'))
                    self.assertIn('paused', self._event('UserPromptSubmit', prompt='Что сохранено?')['systemMessage'])
                    self.assertTrue(drafts.is_paused(*self.args[:3]))
                    resumed = self._event('UserPromptSubmit', prompt='Продолжай работу')
                    self.assertFalse(drafts.is_paused(*self.args[:3]))
                    self.assertIn(generation, resumed['hookSpecificOutput']['additionalContext'])
                    current = json.loads(self.command('session-status'))
                    self.assertEqual(current['repositories']['product']['total'], 3)
                    self.assertEqual(self.git(self.product, 'show', ':both.txt'), b'staged\n')
                    self.assertEqual((self.product / 'both.txt').read_bytes(), b'unstaged\n')
                    self.assertEqual(json.loads(self.command('graph-context', 'billing'))['generation'], generation)
                    self.assertIn('selected product', self.command('graph-context', 'other'))
                    turn = json.loads(self.command('graph-activity'))['turns'][0]
                    self.assertEqual(turn['context']['product'], 'billing')
                    self.assertEqual(turn['context']['afterWorkEvents'], 0)
                    verify.assert_not_called()
                    self.assertIn('No verified isolation', self.command('agent-run', 'billing', 'path', 'id'))
                    verify.assert_called_once()

    def test_missing_retained_selection_and_wrong_product_cannot_pick_graph_context(self):
        self.select()
        self.retained.unlink()
        for active in (self.route, {**self.route, 'product': 'other'}):
            self.marker.write_text(json.dumps(active), encoding='utf8')
            result = self._event('UserPromptSubmit', prompt='Review changes')
            self.assertNotIn(chat_activity.CONTEXT_PREFIX, result['hookSpecificOutput']['additionalContext'])
            self.assertIn('private workspace', self.command('graph-context', active['product']))
        self.marker.unlink()
        result = self._event('UserPromptSubmit', prompt='Review changes')
        self.assertNotIn(chat_activity.CONTEXT_PREFIX, result['hookSpecificOutput']['additionalContext'])
        self.assertIn('private workspace', self.command('graph-context', 'other'))

    def test_missing_worktree_or_other_session_does_not_release_pause(self):
        self.select()
        self.command('session-save-stop')
        self.marker.write_text(json.dumps({**self.route, 'session': 'another'}), encoding='utf8')
        blocked = self._event('UserPromptSubmit', prompt='Continue working')
        self.assertIn('remains paused', blocked['systemMessage'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertIn('routeError', json.loads(self.command('session-status')))
        self.marker.write_text(json.dumps(self.route), encoding='utf8')
        self.product.rename(self.product.parent / 'missing')
        blocked = self._event('UserPromptSubmit', prompt='Continue working')
        self.assertIn('remains paused', blocked['systemMessage'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(self._event('PreToolUse', tool_name='Bash', tool_input={'command': 'git status'}), {})

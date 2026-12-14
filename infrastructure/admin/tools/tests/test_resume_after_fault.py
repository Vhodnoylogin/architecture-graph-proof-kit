"""Owner stop and resume operate on the original drafts, independently of edit approval."""
import json
from pathlib import Path
import subprocess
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

    def test_owner_can_resume_politely_but_questions_and_quotes_keep_the_pause(self):
        self.command('session-save-stop')
        for prompt in ('«Пожалуйста, продолжай»', 'Пожалуйста, продолжай?', 'Не продолжай.',
                       'Как выполнить «пожалуйста, продолжай»?', 'Остановись, а после продолжай'):
            with self.subTest(prompt=prompt):
                self._event('UserPromptSubmit', prompt=prompt)
                self.assertTrue(drafts.is_paused(*self.args[:3]))
        self._event('UserPromptSubmit', prompt='Пожалуйста,  продолжай.')
        self.assertFalse(drafts.is_paused(*self.args[:3]))

    def test_crash_during_first_selection_does_not_trap_owner_pause(self):
        _, _, marker = router._route_path(*self.args[:3])
        lock = marker.with_suffix('.lock')
        child = """import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from save_lock import SaveLock
with SaveLock(Path(sys.argv[2]), report=False):
    os._exit(23)
"""
        result = subprocess.run([sys.executable, '-B', '-c', child, str(control.TOOLS), str(lock)],
                                timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 23)
        self.assertTrue(lock.is_file())
        self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'no-private-route')
        self._event('UserPromptSubmit', prompt='Resume work')
        self.assertFalse(drafts.is_paused(*self.args[:3]))
        self.assertFalse(lock.exists())
        self.assertIsNone(router.resolve_binding(*self.args[:3]))

    def test_live_first_selection_keeps_its_lock_and_can_finish(self):
        _, _, marker = router._route_path(*self.args[:3])
        lock = marker.with_suffix('.lock')
        with drafts.SaveLock(lock, report=False):
            self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'route-unavailable')
            self._event('UserPromptSubmit', prompt='Resume work')
            self.assertTrue(drafts.is_paused(*self.args[:3]))
            self.assertTrue(lock.is_file())
        self._event('UserPromptSubmit', prompt='Resume work')
        self.assertFalse(drafts.is_paused(*self.args[:3]))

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

    def test_orphaned_selection_never_becomes_an_unbound_journal_write_or_empty_resume(self):
        self.select()
        self.marker.unlink()
        with patch('chat_graph_result.record', return_value={}) as write:
            denial = self.command('graph-result', 'billing', '1'*40, 'Current result')
            write.assert_not_called()
            self.assertIn('private workspace', denial)
        stop = json.loads(self.command('session-save-stop'))
        self.assertNotEqual(stop['snapshot'], 'no-private-route')
        resume = self._event('UserPromptSubmit', prompt='Продолжай работу')
        self.assertIn('remains paused', resume['systemMessage'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertEqual(self._event('PreToolUse', tool_name='Bash', tool_input={'command':'git status'}), {})

        self.assertIn('unavailable', self.command('session-rebind', 'other', self.route['sourceCheckout']))
        self.assertFalse(self.marker.exists())
        request = ('session-rebind', 'billing', self.route['sourceCheckout'])
        result = json.loads(self.command(*request))
        self.assertFalse(result['admission'])
        self.assertTrue(drafts.is_paused(*self.args[:3]))
        self.assertIn('unavailable', self.command(*request))
        self.assertEqual(json.loads(self.marker.read_bytes()), self.route)
        self.assertEqual(json.loads(self.command('session-save-stop'))['snapshot'], 'captured')
        self._event('UserPromptSubmit', prompt='Продолжай')
        self.assertFalse(drafts.is_paused(*self.args[:3]))

    def test_working_bytes_change_even_with_same_git_status_and_size(self):
        self.select()
        original = drafts._working
        target = self.journal / 'both.txt'
        def change_after_first_read(*args, **kwargs):
            data = original(*args, **kwargs)
            if Path(args[0]) / args[1] == target and target.read_bytes() == b'unstaged\n':
                target.write_bytes(b'modified\n')
            return data
        with patch.object(drafts, '_working', side_effect=change_after_first_read):
            self.assertEqual(drafts.stop(*self.args)['snapshot'], 'incomplete')
        self.assertEqual(target.read_bytes(), b'modified\n')
        self.assertEqual(drafts.stop(*self.args)['snapshot'], 'captured')
        restored = Path(drafts.restore(*self.args)['directory'])
        self.assertEqual((restored/'journal/working/both.txt').read_bytes(), b'modified\n')

from importlib import util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_session_drafts as draft_tests

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import session_control
import session_drafts
import experimental_session_router as router

spec = util.spec_from_file_location('session_control_hook', TOOLS / 'hooks/cycle-client-hook.py')
hook = util.module_from_spec(spec)
spec.loader.exec_module(hook)


class SessionCommands(unittest.TestCase):
    def test_stop_is_a_direct_command(self):
        for request in ('пожалуйста, сохрани текущую работу и остановись', 'Сохранись и остановись.',
                        'пожалуйста, сохрани сделанную работу и завершись.', 'Save current work and stop.'):
            self.assertTrue(session_control.stop_requested(request))
        for request in ('как выполнить «сохранись и остановись»?', 'не сохраняй и не останавливайся',
                        'запусти игры и затем расскажи, как сохранить работу', 'выключи ПК через 3 часа'):
            self.assertFalse(session_control.stop_requested(request))

    def test_early_pause_is_per_session_and_preservation_works_without_a_plan(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        repo = root / 'journal'
        repo.mkdir()
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE':str(root/'host')}))
        def event(name, **kwargs):
            return hook.handle(repo, 'demo', 'codex', dict(hook_event_name=name, session_id='test-session', **kwargs))
        output = event('UserPromptSubmit', prompt='пожалуйста, сохрани текущую работу и остановись')
        self.assertIn('no-private-route', output['systemMessage'])
        self.assertTrue(session_drafts.is_paused(repo, 'demo', 'test-session'))
        self.assertFalse(session_drafts.is_paused(repo, 'demo', 'different-session'))
        self.assertEqual({}, event('PreToolUse', tool_name='exec_command', tool_input={'command':'git status'}))
        denial = event('PreToolUse', tool_name='exec_command', tool_input={'command':'AGPK ["products"]'})
        self.assertEqual(denial['hookSpecificOutput']['permissionDecision'], 'deny')
        saved = event('PreToolUse', tool_name='exec_command', tool_input={'command':'AGPK ["session-save-stop"]'})
        self.assertIn('no-private-route', saved['hookSpecificOutput']['permissionDecisionReason'])
        def cmd(name):
            return event('PreToolUse', tool_name='Bash', tool_input={'command':'AGPK ["'+name+'"]'})
        self.assertIn('new user request',cmd('session-resume')['hookSpecificOutput']['permissionDecisionReason'])
        event('UserPromptSubmit',prompt='Какие черновики сохранены?')
        self.assertTrue(session_drafts.is_paused(repo, 'demo', 'test-session'))
        event('UserPromptSubmit',prompt='Продолжай работу')
        self.assertFalse(session_drafts.is_paused(repo, 'demo', 'test-session'))


class StopPromptCheckpoint(unittest.TestCase):
    setUp = draft_tests.SessionDrafts.setUp
    git = staticmethod(draft_tests.SessionDrafts.git)

    def _event(self, name, **kwargs):
        return hook.handle(self.repo, self.project, 'codex',
                           dict(hook_event_name=name, session_id=self.session, **kwargs))

    def test_repeated_startup_is_quiet_with_pending_drafts_in_both_repositories(self):
        _, _, marker = router._route_path(*self.args[:3])
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(self.route), encoding='utf-8')
        with patch.object(router, 'resolve', return_value=self.route):
            self.assertEqual(self._event('SessionStart', source='startup'), {})
            self.assertEqual(self._event('SessionStart', source='resume'), {})
            output = self._event('PreToolUse', tool_name='Bash', tool_input={'command':'AGPK ["session-status"]'})
        report = json.loads(output['hookSpecificOutput']['permissionDecisionReason'])
        self.assertEqual(report['phase'], 'active')
        for tree, role in ((self.journal, 'journal'), (self.product, 'product')):
            record = report['repositories'][role]
            self.assertEqual(record['status'], 'pending')
            self.assertEqual({row['path']: row['xy'] for row in record['paths']},
                             {'both.txt':'MM', 'removed.txt':' D', 'untracked.bin':'??'})
            self.assertEqual(self.git(tree, 'show', ':both.txt'), b'staged\n')
            self.assertEqual((tree / 'both.txt').read_bytes(), b'unstaged\n')

    def test_startup_notifies_when_user_paused_or_checkout_is_unavailable(self):
        _, _, marker = router._route_path(*self.args[:3])
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(self.route), encoding='utf-8')
        with patch.object(router, 'resolve', return_value=self.route):
            session_drafts.stop(*self.args)
            paused = self._event('SessionStart', source='resume')
            self.assertIn('paused by its owner', paused['systemMessage'])
            self.assertNotIn('pending path', paused['systemMessage'])
            session_drafts.resume(*self.args)
            self.product.rename(self.product.with_name('missing-product'))
            missing = self._event('SessionStart', source='startup')
            self.assertIn('product unavailable', missing['systemMessage'])
            self.assertIn('session-status', missing['systemMessage'])
            self.assertNotIn('pending path', missing['systemMessage'])

    def test_prompt_captures_without_model_tool_or_edit_admission(self):
        _, _, marker = router._route_path(*self.args[:3])
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(self.route), encoding='utf-8')
        with patch.object(router, 'resolve', side_effect=ValueError('Edit route disabled')):
            output = self._event('UserPromptSubmit', prompt='пожалуйста, сохрани текущую работу и остановись')
            self.assertIn('"snapshot": "captured"', output['systemMessage'])
            captured = session_drafts.resume_status(*self.args)
            self.assertEqual(captured['snapshot'], 'captured')
            restored = session_drafts.restore(*self.args)
            self.assertEqual((Path(restored['directory'])/'product/working/both.txt').read_bytes(), b'unstaged\n')
            retry = self._event('PreToolUse', tool_name='Bash', tool_input={'command':'AGPK ["session-save-stop"]'})
            self.assertIn(captured['checkpoint'], retry['hookSpecificOutput']['permissionDecisionReason'])
        self.assertFalse(session_drafts.is_paused(self.repo, self.project, 'different-session'))

    def test_invalid_host_binding_retains_pause_without_capturing_foreign_bytes(self):
        _, _, marker = router._route_path(*self.args[:3])
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({**self.route, 'session':'another-session'}), encoding='utf-8')
        output = self._event('UserPromptSubmit', prompt='Сохранись и остановись')
        self.assertIn('"snapshot": "route-unavailable"', output['systemMessage'])
        self.assertIn('session-save-stop', output['systemMessage'])
        self.assertEqual(session_drafts.resume_status(*self.args[:3], None)['snapshot'], 'interrupted')

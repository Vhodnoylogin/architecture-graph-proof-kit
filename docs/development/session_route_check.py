"""Isolated hook boundary checks. Never operate a desktop client or a real journal."""
import importlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'
sys.path[:0] = [str(TOOLS),str(TOOLS/'hooks')]
hook = importlib.import_module('cycle-client-hook')
import workspace_layout as layout
from workspace_storage import route_lease


class Route(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(root/'host')))
        self.old = root/'old'/'journal'
        self.old.mkdir(parents=True)
        self.new = layout.Layout(dict(project='demo',version=1,products=[],cacheBytes=0,
            paths={k:k for k in ('state','journal','tmp','cache','recovery')}),
            dict(version=1,root=str(root/'new'),checks={},entrypoints=[]))
        self.repo = self.new.paths['journal']
        self.repo.mkdir(parents=True)
        self.registry = root/'host/workspaces/demo.json'
        data = dict(project='demo',root=str(self.new.root),package=None,pins={})
        layout.write(self.registry,dict(data,journal=str(self.repo),manifest=self.new.manifest,
                                        machine=self.new.machine))
        layout.write(self.new.paths['state']/'activation.json',data)
        layout.mark_managed(self.new)

    def event(self, repo, event='UserPromptSubmit', **extra):
        return hook.handle(repo,'demo','codex',dict(hook_event_name=event,
            session_id='same-session',turn_id='turn',**extra))['hookSpecificOutput']

    def test_inherit_without_rehashing(self):
        from workspace_clients import identity, transition
        saved = {identity("thread"): "@journal/demo"}
        self.assertEqual(transition(self.new, {"expectedClients": saved}, None), saved)

    def test_explicit_empty_replaces(self):
        from workspace_clients import identity, transition
        saved = {identity("thread"): "@journal/demo"}
        self.assertEqual(transition(self.new, {"expectedClients": saved}, {}), {})

    def test_removed_product_needs_reconciliation(self):
        from workspace_clients import identity, transition
        with self.assertRaisesRegex(ValueError, "subject"):
            transition(self.new, {"expectedClients": {identity("thread"): "retired"}}, None)

    def test_invalid_saved_key(self):
        from workspace_clients import transition
        with self.assertRaisesRegex(ValueError, "digest"):
            transition(self.new, {"expectedClients": {"../oops": "@journal/demo"}}, None)

    def test_no_stale_prompt(self):
        with patch.object(hook.chat_activity,'prompt_context',side_effect=AssertionError):
            self.assertIn('Stale journal',self.event(self.old)['additionalContext'])

    def test_worker_remains_free(self):
        with patch.object(hook.chat_activity,'first_tool_context',side_effect=AssertionError):
            self.assertNotIn('permissionDecision',self.event(self.old,'PreToolUse',tool_name='Bash',
                                                            tool_input={'command':'git status'}))

    def test_wrong_directory(self):
        self.assertIn('outside active',self.event(self.repo,cwd=str(self.old))['additionalContext'])

    def test_missing_registry(self):
        self.registry.unlink()
        self.assertIn('Missing host route',self.event(self.repo)['additionalContext'])

    def test_invalid_registry(self):
        self.registry.write_bytes(b'{')
        self.assertIn('route unavailable',self.event(self.repo)['additionalContext'])

    def test_write_never_reaches_retired_journal(self):
        with patch('chat_graph_result.record',side_effect=AssertionError):
            result = self.event(self.old,'PreToolUse',tool_name='Bash',
                                tool_input={'command':'AGPK ["graph-result","app"]'})
        self.assertIn('Stale journal',result['permissionDecisionReason'])

    def test_switch_in_progress(self):
        with route_lease('demo',exclusive=True):
            self.assertIn('route unavailable',self.event(self.repo)['additionalContext'])

    def test_repeated_prompt_does_not_rewrite_first_tool(self):
        import workspace_clients as clients
        import uuid
        route=layout.read(self.registry)
        session=clients.identity('thread')
        route.update(activationId=str(uuid.uuid4()),expectedClients={session:'@journal/demo'})
        layout.write(self.registry,route)
        layout.write(self.new.root/'.codex/hooks.json',{})
        path=clients.receipt(self.new,route,session)
        def event(name,render=False):
            clients.hook_event(self.repo,'demo',dict(session_id='thread',turn_id='t',
                cwd=str(self.new.root),hook_event_name=name),
                dict(hookSpecificOutput=dict(additionalContext='text' if render else '')))
        event('SessionStart')
        layout.write(path,dict(activation=route['activationId'],generation='old'))
        event('UserPromptSubmit')
        event('PreToolUse')
        layout.write(path,dict(activation=route['activationId'],generation='new'))
        event('UserPromptSubmit',True)
        row=layout.read(path.with_suffix('.events'))
        self.assertFalse(row['beforeFirstTool'])
        self.assertEqual(row['firstTool']['prompt']['generation'],'old')
        self.assertEqual(row['prompts'][-1]['generation'],'new')

    def test_legacy(self):
        self.registry.unlink()
        self.assertIsNone(layout.session_issue(self.old,'demo'))


if __name__=='__main__':
    unittest.main()

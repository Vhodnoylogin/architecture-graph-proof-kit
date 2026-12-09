"""The independent supervisor distinguishes a checked change from missing evidence."""
from contextlib import redirect_stdout
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import cycle_supervisor as monitor


class CycleSupervisorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.host = self.root / 'host'
        self.journal = self.root / 'journal'
        self.checkout = self.root / 'checkout'
        self.checkout.mkdir()
        self.journal.mkdir()
        for checkout in (self.checkout, self.journal):
            self.git(checkout, 'init', '-q')
            self.git(checkout, 'config', 'user.name', 'Fixture')
            self.git(checkout, 'config', 'user.email', 'fixture@example.test')
        self.source = self.checkout / 'src/main/example.py'
        self.source.parent.mkdir(parents=True)
        self.source.write_text('VALUE = False\n', encoding='utf-8')
        self.base = self.commit(self.checkout)
        for hook in ('pre-commit', 'pre-merge-commit', 'pre-applypatch', 'pre-push'):
            (self.checkout / '.git/hooks' / hook).write_bytes(
                b'#!/bin/sh\n# Managed by ai-project-meta product-gate.py\nexit 0\n')
        monitor.enable(self.journal, 'demo', root=self.host)
        monitor.register(self.journal, 'demo', 'tool', self.checkout, self.base, True, root=self.host)
        session = patch.dict(os.environ, {'AGPK_CHAT_ID': 'session-a'})
        session.start()
        self.addCleanup(session.stop)

    @staticmethod
    def git(checkout, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        return subprocess.run(['git', '-C', str(checkout), *args], capture_output=True, check=True,
                              text=True, env=env).stdout.strip()

    def commit(self, checkout):
        self.git(checkout, 'add', '-A')
        self.git(checkout, 'commit', '-qm', 'source')
        return self.git(checkout, 'rev-parse', 'HEAD')

    def record(self, step, outcome='passed', **evidence):
        monitor.record(self.journal, 'demo', 'tool', self.checkout, step, outcome,
                       root=self.host, **evidence)

    def findings(self):
        monitor.service_tick(self.host, heartbeat=False)
        report = monitor.status(self.journal, 'demo', root=self.host)
        self.assertEqual('stale', report['supervisor'])
        return {item['code'] for item in report['products'][0]['observation']['findings']}

    def test_direct_edit_and_commit_are_observed(self):
        patch = {'tool_name': 'apply_patch', 'tool_input': {'command': '*** Update File: src/main/example.py\n'},
                 'cwd': str(self.checkout)}
        self.assertIn('clean exact baseline', monitor.pre_edit(self.journal, 'demo', 'codex', patch, root=self.host))
        self.source.write_text('VALUE = True\n', encoding='utf-8')
        self.assertEqual({'edit-without-observed-plan'}, self.findings())
        self.commit(self.checkout)
        self.assertEqual({'commit-without-observed-gate', 'implementation-test-pending'}, self.findings())

    def test_exact_checked_record_is_correlated_to_saved_journal(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        edit = {'tool_name': 'Edit', 'tool_input': {'file_path': str(self.source)},
                'cwd': str(self.root), 'session_id': 'session-a'}
        with patch.object(monitor, '_live_plan') as live:
            self.assertEqual('', monitor.pre_edit(self.journal, 'demo', 'claude', edit, root=self.host))
        self.assertEqual(live.call_args.args[3:], (self.base, 'a' * 64))
        self.source.write_text('VALUE = True\n', encoding='utf-8')
        self.git(self.checkout, 'add', '-A')
        self.record('commit-gate', revision=self.base, evidence=self.git(self.checkout, 'write-tree'))
        revision = self.commit(self.checkout)
        self.record('test', revision=revision)
        record = self.journal / 'projects/demo/knowledge/product-changes/change.json'
        record.parent.mkdir(parents=True)
        record.write_text('{}\n', encoding='utf-8')
        digest = sha256(b'{}').hexdigest()
        self.record('graph', revision=revision, evidence=digest, artifact='knowledge/product-changes/change.json')
        self.assertEqual({'graph-not-confirmed-saved'}, self.findings())
        pin = self.journal / 'projects/demo/index/dolt-head.json'
        pin.parent.mkdir()
        pin.write_text('{"version":1,"commit":"0123456789abcdefghijklmnopqrstuv"}\n', encoding='utf-8')
        checkpoint = self.commit(self.journal)
        monitor.confirmed_save(self.journal, 'demo', checkpoint, root=self.host)
        self.assertEqual(set(), self.findings())

    def test_primary_review_before_exact_efficacy_is_reported(self):
        attempt = 'attempt-primary'
        for step in ('researcher', 'lean', 'developer', 'critic'):
            monitor.record_agent('tool', self.checkout, attempt, step, 'passed', self.base, root=self.host)
        monitor.record_agent('tool', self.checkout, attempt, 'primary-critic', 'passed', self.base, root=self.host)
        self.record('test-efficacy', revision=self.base)
        self.assertEqual({'primary-review-before-test'}, self.findings())

    def test_worker_order_and_privacy(self):
        monitor.record_agent('tool', self.checkout, 'attempt-1', 'developer', 'passed', self.base, root=self.host)
        self.assertEqual({'worker-stage-out-of-order'}, self.findings())
        monitor.service_tick(self.host)
        details = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'private-session',
                   'turn_id': 'private-turn', 'prompt': 'private-prompt'}
        feedback = monitor.client_event(self.journal, 'demo', 'codex', details, root=self.host)
        self.assertIn('complete lean before developer', feedback)
        with monitor.database(self.host) as db:
            metadata = str([tuple(row) for row in db.execute('SELECT * FROM sessions')])
        self.assertNotIn('private', metadata)
        other = self.root / 'other'
        monitor.enable(other, 'other', root=self.host)
        self.assertEqual('watching', monitor.status(other, 'other', root=self.host)['supervisor'])
        self.assertEqual([], monitor.status(other, 'other', root=self.host)['products'])

    def test_one_chat_cannot_borrow_another_chats_plan_or_reuse_an_older_attempt(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        edit = {'tool_name': 'apply_patch', 'tool_input': {'command': '*** Update File: src/main/example.py\n'},
                'cwd': str(self.checkout), 'session_id': 'session-b'}
        with patch.object(monitor, '_live_plan') as live:
            for actor in ('session-b', None):
                edit['session_id'] = actor
                self.assertIn('from this chat', monitor.pre_edit(self.journal, 'demo', 'codex', edit, root=self.host))
            edit['session_id'] = 'session-a'
            self.assertEqual('', monitor.pre_edit(self.journal, 'demo', 'codex', edit, root=self.host))
            self.record('plan', 'failed', revision=self.base)
            self.assertIn('from this chat', monitor.pre_edit(self.journal, 'demo', 'codex', edit, root=self.host))
            self.record('plan', revision=self.base, evidence='b' * 64)
            self.record('start', revision=self.base)
            self.assertIn('from this chat', monitor.pre_edit(self.journal, 'demo', 'codex', edit, root=self.host))
            self.assertEqual(live.call_count, 1)

    def test_edit_is_denied_when_the_live_selected_scope_changed(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        edit = {'tool_name': 'Edit', 'tool_input': {'file_path': str(self.source)},
                'cwd': str(self.root), 'session_id': 'session-a'}
        with patch.object(monitor, '_live_plan', side_effect=ValueError('The scoped dependency graph changed')):
            self.assertIn('scoped dependency graph changed',
                          monitor.pre_edit(self.journal, 'demo', 'claude', edit, root=self.host))

    def test_hook_declines_an_edit_to_another_registered_journal(self):
        other = self.root / 'other-journal'
        monitor.enable(other, 'other', root=self.host)
        edit = {'tool_name': 'Edit', 'tool_input': {'file_path': str(self.source)},
                'cwd': str(self.root), 'session_id': 'session-a'}
        self.assertIn('journal bound to this product', monitor.pre_edit(other, 'other', 'claude', edit, root=self.host))

    def test_managed_edit_hook_fails_closed_on_corrupt_storage_and_malformed_input(self):
        path = REPO / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('cycle_client_hook', path)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        args = ['--journal', str(self.journal), '--project', 'demo', '--client', 'codex', '--pre-edit']
        for source in ('{"hook_event_name":"PreToolUse"}', 'malformed'):
            with patch.object(monitor, 'pre_edit', side_effect=sqlite3.DatabaseError('cannot read')), \
                    patch.object(sys, 'stdin', io.StringIO(source)), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(hook.main(args), 0)
                self.assertEqual(json.loads(out.getvalue())['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_a_legacy_live_watcher_must_not_be_reused(self):
        with monitor.database(self.host) as db:
            db.executemany('INSERT INTO state VALUES (?, ?)', (
                ('pid', str(os.getpid())), ('heartbeat', str(time.time())),
            ))
        self.assertEqual('incompatible', monitor.status(self.journal, 'demo', root=self.host)['supervisor'])
        with patch.object(monitor.subprocess, 'Popen') as spawn:
            with self.assertRaisesRegex(ValueError, 'Incompatible AGPK supervisor protocol'):
                monitor.ensure_watcher(self.host)
        spawn.assert_not_called()
        monitor.service_tick(self.host)
        self.assertEqual('watching', monitor.status(self.journal, 'demo', root=self.host)['supervisor'])

    @unittest.skipUnless(os.name == 'nt', 'Windows console creation flags')
    def test_detached_watcher_reads_git_without_creating_windows(self):
        with patch.object(monitor.subprocess, 'run', return_value=monitor.subprocess.CompletedProcess(
                ['git'], 0, stdout=b'revision\n')) as git:
            self.assertEqual(monitor._git(str(self.checkout), 'rev-parse', 'HEAD'), b'revision\n')
        self.assertEqual(git.call_args.kwargs['creationflags'], monitor.subprocess.CREATE_NO_WINDOW)


if __name__ == '__main__':
    unittest.main()

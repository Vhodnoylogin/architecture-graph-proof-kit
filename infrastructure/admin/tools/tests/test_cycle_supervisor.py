"""The independent supervisor distinguishes a checked change from missing evidence."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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
        edit = {'tool_name': 'Edit', 'tool_input': {'file_path': str(self.source)}, 'cwd': str(self.root)}
        self.assertEqual('', monitor.pre_edit(self.journal, 'demo', 'claude', edit, root=self.host))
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


if __name__ == '__main__':
    unittest.main()

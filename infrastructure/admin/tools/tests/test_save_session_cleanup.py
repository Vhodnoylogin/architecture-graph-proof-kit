"""Exercise safe cleanup against real refs in an isolated bare Git remote."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selftest import PC, git
import save


class SessionCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / 'checkout'
        self.bare = self.root / 'remote.git'
        git(self.root, 'init', '--bare', '-b', 'main', str(self.bare))
        git(self.root, 'clone', str(self.bare), str(self.repo))
        git(self.repo, 'commit', '--allow-empty', '-qm', 'Common history')
        self.main = git(self.repo, 'rev-parse', 'HEAD')
        self.delivered = self.commit(self.main, 'Own project work')
        self.foreign = self.commit(self.main, 'Other project work')
        self.new_work = self.commit(self.delivered, 'Additional session work')
        git(self.repo, 'push', 'origin', 'main', self.delivered + ':refs/heads/projects/demo',
            self.foreign + ':refs/heads/projects/another')
        self.enterContext(patch.object(save, 'git', side_effect=self.command))
        self.enterContext(patch.object(save, 'project_branch', return_value='projects/demo'))

    def commit(self, parent, message):
        tree = git(self.repo, 'rev-parse', parent + '^{tree}')
        return git(self.repo, 'commit-tree', tree, '-p', parent, '-m', message)

    def command(self, *args, check=True):
        return subprocess.run(['git', '-C', str(self.repo), *args], env=PC, text=True,
                              encoding='utf-8', capture_output=True, check=check)

    def publish_session(self, name, tip):
        git(self.repo, 'push', 'origin', tip + ':refs/heads/' + name)

    def remote_tip(self, branch):
        result = self.command('ls-remote', '--heads', 'origin', 'refs/heads/' + branch)
        return result.stdout.split('\t', 1)[0].strip()

    def test_delete_keeps_session_advanced_after_observation(self):
        name = 'claude/work'
        self.publish_session(name, self.delivered)
        observed = self.remote_tip(name)
        self.publish_session(name, self.new_work)
        state = {}
        self.assertFalse(save.delete_remote(name, observed, state))
        self.assertEqual(self.remote_tip(name), self.new_work)
        self.assertEqual(state, {})

    def test_current_session_cleanup_checks_the_observed_commits_were_delivered(self):
        name = 'claude/work'
        git(self.repo, 'switch', '-c', name, self.delivered)
        self.publish_session(name, self.new_work)
        save.drop_session_branch(name, {})
        self.assertEqual(self.remote_tip(name), self.new_work)

    def test_sweep_only_retires_session_in_the_projects_delivered_history(self):
        for name, tip in (('claude/own', self.delivered), ('claude/other', self.foreign), ('claude/base', self.main)):
            self.publish_session(name, tip)
        save.sweep_sessions('projects/demo', {})
        self.assertEqual(self.remote_tip('claude/own'), '')
        self.assertEqual(self.remote_tip('claude/other'), self.foreign)
        self.assertEqual(self.remote_tip('claude/base'), self.main)

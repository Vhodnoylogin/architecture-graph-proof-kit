"""Check that COMMON release candidates are built from a verified main commit."""

import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import save


class PromoteBaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / 'checkout'
        self.repo.mkdir()
        self.origin = self.root / 'origin.git'
        self.git('init', '-qb', 'main')
        self.git('config', 'user.name', 'release-fixture')
        self.git('config', 'user.email', 'release-fixture@example.com')
        self.git('config', 'commit.gpgsign', 'false')
        (self.repo / 'infrastructure').mkdir()
        self.common = self.repo / 'infrastructure/change.txt'
        self.common.write_text('base\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD')
        self.git('switch', '-qc', 'other-release')
        (self.repo / 'infrastructure/other-release.txt').write_text('keep\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'independent release')
        self.other_release = self.git('rev-parse', 'HEAD')
        self.git('switch', '-qc', 'projects/demo', 'main')
        self.common.write_text('candidate\n', encoding='utf-8')
        self.git('commit', '-qam', 'candidate source')
        self.source = self.git('rev-parse', 'HEAD')

        self.enterContext(patch.object(save, 'REPO', self.repo))
        self.enterContext(patch.object(save, 'P', SimpleNamespace(project_id='demo')))
        self.enterContext(patch('architecture_scope.require'))
        self.open_request = self.enterContext(patch.object(save, 'open_mr', return_value=True))
        self.build_request = self.enterContext(patch.object(save, 'build_request', wraps=save.build_request))

    def git(self, *args):
        return subprocess.run(
            ['git', '-C', str(self.repo), *args], check=True,
            capture_output=True, text=True, encoding='utf-8',
        ).stdout.strip()

    def connect_origin(self):
        self.git('init', '-q', '--bare', '-b', 'main', str(self.origin))
        self.git('remote', 'add', 'origin', str(self.origin))
        self.git('push', '-qu', 'origin', 'main')

    def promote(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return save.promote('release fixture')

    def assert_pinned_candidate(self):
        self.build_request.assert_called_once()
        self.assertEqual(self.build_request.call_args.args[:2], (self.base, self.source))

    def test_aborts_if_main_moves_between_ancestry_check_and_candidate_push(self):
        self.connect_origin()
        original_git = save.git

        def move_main_after_ancestry_check(*args, **kwargs):
            result = original_git(*args, **kwargs)
            if args[:2] == ('merge-base', '--is-ancestor') and result.returncode == 0:
                self.git('push', '-q', 'origin', self.other_release + ':refs/heads/main')
                self.git('update-ref', 'refs/remotes/origin/main', self.other_release)
            return result

        with patch.object(save, 'git', side_effect=move_main_after_ancestry_check):
            self.assertFalse(self.promote())
        self.assert_pinned_candidate()
        self.assertEqual(self.git('rev-parse', 'origin/main'), self.other_release)
        self.assertEqual(self.git('ls-remote', 'origin', 'refs/heads/requests/demo'), '')
        self.open_request.assert_not_called()

    def test_rechecks_remote_main_with_a_narrow_fetch_refspec(self):
        self.connect_origin()
        self.git('config', 'remote.origin.fetch', '+refs/heads/projects/demo:refs/remotes/origin/projects/demo')
        self.git('push', '-q', 'origin', 'projects/demo')
        original_git = save.git

        def advance_remote_main_after_ancestry_check(*args, **kwargs):
            result = original_git(*args, **kwargs)
            if args[:2] == ('merge-base', '--is-ancestor') and result.returncode == 0:
                self.git('push', '-q', 'origin', self.other_release + ':refs/heads/main')
            return result

        with patch.object(save, 'git', side_effect=advance_remote_main_after_ancestry_check):
            self.assertFalse(self.promote())
        self.assert_pinned_candidate()
        self.assertEqual(self.git('ls-remote', 'origin', 'refs/heads/requests/demo'), '')
        self.open_request.assert_not_called()

    def test_fails_closed_when_origin_fetch_fails_but_tracking_main_exists(self):
        self.connect_origin()
        self.git('remote', 'set-url', 'origin', str(self.root / 'missing.git'))
        self.assertEqual(self.git('rev-parse', 'origin/main'), self.base)
        self.assertFalse(self.promote())
        self.build_request.assert_not_called()
        self.open_request.assert_not_called()

    def test_keeps_local_request_when_no_origin_is_configured(self):
        self.assertTrue(self.promote())
        self.assert_pinned_candidate()
        self.assertEqual(self.git('rev-parse', 'requests/demo^'), self.base)
        self.assertEqual(self.git('diff', '--name-only', self.base, 'requests/demo'), 'infrastructure/change.txt')
        self.open_request.assert_not_called()

    def test_pushes_candidate_from_the_stable_base(self):
        self.connect_origin()
        self.assertTrue(self.promote())
        self.assert_pinned_candidate()
        candidate = self.git('ls-remote', 'origin', 'refs/heads/requests/demo').split()[0]
        self.assertEqual(self.git('rev-parse', candidate + '^'), self.base)
        self.assertEqual(self.git('diff', '--name-only', self.base, candidate), 'infrastructure/change.txt')
        self.open_request.assert_called_once_with('requests/demo', 'projects/demo', 'release fixture')

    def test_preserves_local_candidate_when_origin_has_hosted_workflow(self):
        self.git('switch', '-q', 'main')
        workflow = self.repo / '.github/workflows/check.yml'
        workflow.parent.mkdir(parents=True)
        workflow.write_text('name: hosted checks\n', encoding='utf-8')
        self.git('add', '.github')
        self.git('commit', '-qm', 'legacy workflow')
        self.connect_origin()
        self.git('switch', '-q', 'projects/demo')
        self.git('merge', '--no-edit', 'main')
        self.git('rm', '.github/workflows/check.yml')
        self.git('commit', '-qm', 'retire hosted workflow')
        self.assertFalse(self.promote())
        self.assertEqual(self.git('ls-remote', 'origin', 'refs/heads/requests/demo'), '')
        self.assertEqual(self.git('diff', '--name-only', 'HEAD', 'requests/demo'), '')
        self.open_request.assert_not_called()

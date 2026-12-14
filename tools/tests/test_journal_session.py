"""Offline journal session tests. Every Git write is made in a fresh disposable repository."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from tools import journal_session as js


class SessionTests(TestCase):
    def git(self, *args):
        return js.text(self.repo, *args)

    def put(self, name, data):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding='utf8')
        return path

    def commit(self, label):
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', label)
        return self.git('rev-parse', 'HEAD')

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        for key, value in [('user.name', 'Local Test'), ('user.email', 'test@example.invalid'),
                           ('commit.gpgsign', 'false'), ('core.autocrlf', 'false'),
                           ('core.hooksPath', str(self.repo / '.git/test-hooks'))]:
            self.git('config', '--local', key, value)
        self.lock = {'version': 1, 'kind': 'architecture', 'sourceCommit': 'a'*40, 'sha256': 'b'*64}
        self.put('architecture-lock.json', self.lock)
        self.put('.gitignore', '*.ignored\n')
        self.base = self.commit('storage')
        self.git('switch', '-c', 'projects/demo')
        self.put('projects/demo/AI.md', 'journal')
        self.pointer = 'projects/demo/index/dolt-head.json'
        self.put(self.pointer, {'version': 1, 'commit': 'c'*32})
        self.put('projects/demo/index/db-storage.json', {'version': 1, 'backend': 'dolt', 'workingStore': 'dolt'})
        self.note = 'projects/demo/report.md'
        self.put(self.note, 'initial')
        self.start = self.commit('journal')
        self.local = root / 'local'
        self.local.mkdir()
        self.bind('demo')

    def bind(self, pid):
        (self.local / 'paths.json').write_text(json.dumps({'projectId': pid}), encoding='utf8')

    def incoming(self, path=None, data='updated'):
        self.git('switch', '-c', 'incoming')
        self.put(path or self.note, data)
        tip = self.commit('incoming')
        self.git('switch', 'projects/demo')
        return tip

    def check(self, expected, incoming=None, apply=True):
        result = js.session(self.repo, 'demo', incoming, apply=apply)
        self.assertEqual(result['status'], expected, result)
        self.assertEqual(result['dolt'], 'not-verified')
        self.assertEqual(result['head'], self.git('rev-parse', 'HEAD'))
        return result

    def test_cli_status_and_local_commits_are_normal(self):
        self.put(self.note, 'new')
        updated = self.commit('local')
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.repo.rglob('*') if p.is_file()}
        output = subprocess.check_output([sys.executable, '-B', js.__file__, '--repo', self.repo, '--project', 'demo'],
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(json.loads(output)['head'], updated)
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.repo.rglob('*') if p.is_file()})
        self.assertEqual(self.check('current', self.start)['incomingRelation'], 'behind')
        self.put(self.note, 'local draft')
        self.check('draft')

    def test_fast_forward_plain_git_and_replay(self):
        tip = self.incoming()
        self.check('fast-forward', tip, apply=False)
        self.assertEqual(self.git('rev-parse', 'HEAD'), self.start)
        result = self.check('git-updated', tip)
        self.assertEqual(result['applied'], ['fast-forward'])
        self.assertEqual(result['head'], tip)
        self.assertEqual(self.check('current', tip)['incomingRelation'], 'equal')

    def test_detached_and_clean_side_branch(self):
        self.git('switch', '--detach', self.start)
        self.assertIsNone(self.check('return-branch', apply=False)['branch'])
        self.check('git-updated')
        self.git('switch', '-c', 'scratch')
        self.put(self.note, 'scratch')
        self.commit('scratch')
        self.check('git-updated')
        self.assertEqual(self.git('show', 'scratch:' + self.note), 'scratch')
        self.assertEqual(self.git('branch', '--show-current'), 'projects/demo')

    def test_detached_unique_commit(self):
        self.git('switch', '--detach', self.start)
        tip = self.commit('unique')
        self.assertEqual(self.check('detached-commit')['head'], tip)

    def test_dirty_detached_retains_index_and_worktree(self):
        self.git('switch', '--detach', self.start)
        self.put(self.note, 'staged')
        self.git('add', self.note)
        draft = self.put(self.note, 'draft')
        other = self.put('misc', 'untracked')
        self.assertIsNone(self.check('preserve-draft')['branch'])
        self.assertEqual(self.git('show', ':' + self.note), 'staged')
        self.assertEqual(draft.read_text(), 'draft')
        self.assertEqual(other.read_text(), 'untracked')

    def test_clean_main_needs_correct_binding_and_same_package(self):
        self.git('switch', 'main')
        self.bind('other')
        self.check('different-project')
        self.bind('demo')
        self.check('git-updated')
        self.git('switch', 'main')
        self.put('architecture-lock.json', dict(self.lock, sha256='d'*64))
        self.commit('other-package')
        self.assertIn('Package locks', self.check('review')['next'])
        self.assertEqual(self.git('branch', '--show-current'), 'main')

    def test_foreign_branch_and_unrelated_product(self):
        self.git('switch', '-c', 'projects/other')
        self.check('different-project')
        self.git('switch', '-c', 'product')
        self.put('src/file', 'code')
        self.commit('product')
        self.check('review')
        self.assertEqual(self.git('branch', '--show-current'), 'product')

    def test_dirty_main_and_ff_preserve_drafts(self):
        tip = self.incoming()
        draft = self.put('untracked', 'draft')
        self.check('preserve-draft', tip)
        self.git('switch', 'main')
        self.check('preserve-draft')
        self.assertEqual(self.git('branch', '--show-current'), 'main')
        self.assertEqual(draft.read_text(), 'draft')

    def test_shifting_dolt_and_divergence(self):
        tip = self.incoming(self.pointer, {'version': 1, 'commit': 'd'*32})
        self.assertIn('Dolt', self.check('review', tip)['next'])
        head = self.commit('distinct')
        result = self.check('reconcile', tip)
        self.assertEqual(result['incomingRelation'], 'diverged')
        self.assertEqual(result['head'], head)

    def test_package_lock_incoming(self):
        tip = self.incoming('architecture-lock.json', dict(self.lock, sha256='d'*64))
        self.assertIn('Package locks', self.check('review', tip)['next'])

    def test_foreign_paths_incoming(self):
        tip = self.incoming('projects/other/report.md')
        self.check('review', tip)
        self.assertFalse((self.repo / 'projects/other').exists())

    def test_ignored_collision(self):
        path = 'projects/demo/work.ignored'
        self.git('switch', '-c', 'author')
        self.put(path, 'revision')
        self.git('add', '-f', path)
        tip = self.commit('include')
        self.git('switch', 'projects/demo')
        old = self.put(path, 'draft')
        self.check('review', tip)
        self.assertEqual(old.read_text(), 'draft')

    def test_existing_checkout_route_avoids_any_switch(self):
        self.git('switch', 'main')
        draft = self.put('draft', 'local')
        owner = self.repo.parent / 'existing worktree'
        original = js.text

        def listed(repo, *args):
            if args[0] == 'worktree':
                return f'worktree {owner}\0HEAD {self.start}\0branch refs/heads/projects/demo\0\0'
            return original(repo, *args)
        with mock.patch.object(js, 'text', side_effect=listed):
            self.assertEqual(self.check('already-open')['otherWorktrees'], [str(owner)])
        self.assertEqual(draft.read_text(), 'local')
        self.assertEqual(self.git('branch', '--show-current'), 'main')

    def test_ref_injection_and_foreign_process_env(self):
        for bad in ('HEAD', 'a' * 10, '--all', self.start + '^'):
            with self.assertRaises(ValueError):
                js.session(self.repo, 'demo', bad, True)
        with self.assertRaises(ValueError):
            js.session(self.repo, '../other')
        with mock.patch.dict(os.environ, {'GIT_INDEX_FILE': str(self.local / 'wrong-index')}):
            self.check('current')
        self.assertFalse((self.local / 'wrong-index').exists())

    def test_save_marker_and_pending_operation(self):
        tip = self.incoming()
        marker = self.local / 'save.lock'
        marker.write_text('busy')
        self.check('review', tip)
        marker.unlink()
        self.put('.git/CHERRY_PICK_HEAD', self.start + '\n')
        self.check('review', tip)

    def test_assumed_unchanged_draft(self):
        tip = self.incoming()
        self.git('update-index', '--assume-unchanged', self.note)
        draft = self.put(self.note, 'hidden draft')
        self.check('review', tip)
        self.assertEqual(draft.read_text(), 'hidden draft')

    def test_mismatched_installed_projection(self):
        tip = self.incoming()
        (self.local / 'package-runtime.json').write_text(
            json.dumps({'pins': [dict(self.lock, sha256='c'*64)]}))
        self.assertIn('Installed package', self.check('review', tip)['next'])
        self.assertEqual(self.git('rev-parse', 'HEAD'), self.start)

    def test_changed_head_before_apply(self):
        tip = self.incoming()
        with mock.patch.object(js, 'state', side_effect=[
            ('refs/heads/projects/demo', self.start), ('refs/heads/projects/demo', tip)
        ]):
            self.assertIn('checkout changed', self.check('review', tip)['next'])
        self.assertEqual(self.git('rev-parse', 'HEAD'), self.start)

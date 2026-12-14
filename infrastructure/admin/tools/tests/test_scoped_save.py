"""Exercise explicit save scopes using real Git trees and scripted Dolt checkpoints."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import scoped_save
import guard_commit


PREFIX = 'projects/demo/'
POINTER = PREFIX + 'index/dolt-head.json'
BASE = '1' * 32
ROOT = '2' * 32
NEW = '3' * 32
WORKING = '4' * 32


class ScopedSaveTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.git('init', '-q', '-b', 'projects/demo')
        self.git('config', 'user.name', 'Scoped save test')
        self.git('config', 'user.email', 'test@local')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.autocrlf', 'false')
        self.write(POINTER, f'{{"version":1,"commit":"{BASE}"}}\n')
        self.write(PREFIX + 'retired.md', 'obsolete\n')
        self.write(PREFIX + 'neighbor.md', 'previous\n')
        self.git('add', '--all')
        self.git('commit', '-qm', 'Fixture')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()
        self.store = Mock(direct=True)
        self.store.point_at.return_value = BASE
        self.store.native.scope_position.return_value = (BASE, ROOT, ())
        self.store.stage.return_value = NEW
        self.store.write_pointer.side_effect = lambda head: self.write(POINTER, f'{{"version":1,"commit":"{head}"}}\n')
        self.check_files = Mock()

    def git(self, *args, check=True):
        # The fixture can share a busy workstation with native integration tests.
        # Wait once. Never retry a commit whose outcome might be unknown.
        timeout = 60 if 'commit' in args else 15
        return subprocess.run(['git', '-C', str(self.repo), *args], check=check,
                              capture_output=True, text=True, encoding='utf-8', timeout=timeout)

    def test_each_native_position_is_checked_independently_of_git_pointer(self):
        roots = dict(base=BASE, staged=ROOT, working=WORKING)
        self.store.point_at.return_value = BASE
        self.store.native.retained_position.return_value = roots.copy()
        scoped_save.check_retained(self.store, self.base, roots)
        for key in roots:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'retained Dolt'):
                self.store.native.retained_position.return_value = dict(roots, **{key: NEW})
                scoped_save.check_retained(self.store, self.base, roots)

    def write(self, relative, text):
        file = self.repo / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode())

    def save(self, paths, *, declaration=None, head=None):
        scope = {'version': 1, 'gitHead': head or self.base, 'paths': paths}
        if declaration is not None:
            scope['dolt'] = declaration
        return scoped_save.commit(self.repo, 'demo', self.store, scope, 'Save controlled result', self.git, self.check_files)

    def test_only_selected_files_and_checkpoint_enter_commit(self):
        neighbor = PREFIX + 'neighbor.md'
        one = PREFIX + 'knowledge/selected[literal].json'
        retired = PREFIX + 'retired.md'
        another = PREFIX + 'knowledge/foreign-draft.md'
        self.write(neighbor, 'neighbor staged\n')
        self.git('add', '--', neighbor)
        self.write(neighbor, 'neighbor unstaged\n')
        self.write(another, 'neighbor untracked\n')
        self.write(one, '{}\n')
        (self.repo / retired).unlink()
        self.store.native.scope_position.side_effect = [(BASE, WORKING, ()), (NEW, WORKING, (BASE,))]
        info = self.save([one, retired], declaration={'base': BASE, 'working': WORKING})
        self.assertEqual(info['paths'], sorted([POINTER, one, retired]))
        self.assertEqual(info['doltCommit'], NEW)
        self.assertEqual(set(self.git('diff', 'HEAD^', 'HEAD', '--name-only').stdout.splitlines()), set(info['paths']))
        self.assertEqual(self.git('show', ':' + neighbor).stdout, 'neighbor staged\n')
        self.assertEqual((self.repo / neighbor).read_bytes(), b'neighbor unstaged\n')
        self.assertEqual((self.repo / another).read_bytes(), b'neighbor untracked\n')
        self.assertEqual(self.git('status', '--porcelain').stdout.splitlines(), ['MM ' + neighbor, '?? ' + PREFIX + 'knowledge/foreign-draft.md'])
        self.check_files.assert_called_once_with(self.store, paths=[one, retired])

    def test_moving_scope_or_selected_staged_path_is_refused_before_writes(self):
        one = PREFIX + 'neighbor.md'
        self.write(one, 'changed\n')
        with self.assertRaisesRegex(ValueError, 'Git head differs'):
            self.save([one], head='a' * 40)
        with self.assertRaisesRegex(ValueError, 'Dolt head or working root differs'):
            self.save([one], declaration={'base': BASE, 'working': WORKING})
        self.git('add', '--', one)
        with self.assertRaisesRegex(ValueError, 'contains staged changes'):
            self.save([one])
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout.strip(), self.base)
        self.assertEqual(self.git('show', ':' + one).stdout, 'changed\n')
        self.store.stage.assert_not_called()
        self.store.write_pointer.assert_not_called()

    def test_rejected_git_commit_can_retry_same_reviewed_dolt_checkpoint(self):
        one = PREFIX + 'new.md'
        self.write(one, 'new record\n')
        self.write('.git/hooks/pre-commit', '#!/bin/sh\nexit 1\n')
        hook = self.repo / '.git/hooks/pre-commit'
        hook.chmod(hook.stat().st_mode | 0o111)
        self.store.native.scope_position.side_effect = [(BASE, WORKING, ()), (NEW, WORKING, (BASE,))]
        with self.assertRaises(subprocess.CalledProcessError):
            self.save([one], declaration={'base': BASE, 'working': WORKING})
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout.strip(), self.base)
        self.assertEqual(self.git('status', '--porcelain').stdout.splitlines(), [' M ' + POINTER, '?? ' + one])
        hook.unlink()
        self.store.native.scope_position.side_effect = [(NEW, WORKING, (BASE,)), (NEW, WORKING, (BASE,))]
        self.assertEqual(self.save([one], declaration={'base': BASE, 'working': WORKING})['doltCommit'], NEW)
        self.assertEqual(self.git('status', '--porcelain').stdout, '')

    def test_git_only_manifest_preserves_distinct_dolt_draft_layers(self):
        path = PREFIX + 'index/graph-sources.json'
        self.write(path, '{}\n')
        roots = {'base': BASE, 'staged': ROOT, 'working': WORKING}
        scope = {'version': 1, 'gitHead': self.base, 'paths': [path], 'preserveDolt': roots}
        self.store.native.retained_position.side_effect = [roots, dict(roots, staged=NEW)]
        with self.assertRaisesRegex(ValueError, 'retained Dolt'):
            scoped_save.commit(self.repo, 'demo', self.store, scope, 'Register graph sources', self.git, self.check_files)
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout.strip(), self.base)
        self.assertEqual(self.git('status', '--porcelain').stdout.strip(), '?? ' + path)
        self.store.native.retained_position.side_effect = [roots, roots]
        result = scoped_save.commit(self.repo, 'demo', self.store, scope, 'Register graph sources', self.git, self.check_files)
        self.assertEqual(result['paths'], [path])
        self.assertEqual(result['doltCommit'], BASE)
        self.assertEqual(self.git('diff', '--name-only', 'HEAD^', 'HEAD').stdout.strip(), path)
        self.store.stage.assert_not_called()
        self.store.write_pointer.assert_not_called()

    def test_native_guard_checks_exact_temporary_index_and_both_dolt_layers(self):
        name = PREFIX+'index/graph-sources.json'
        self.write(name,'{"version":1,"project":"demo","products":[]}\n')
        self.git('add',name)
        roots = {'base':BASE,'staged':ROOT,'working':WORKING}
        self.store.native.retained_position.return_value = roots
        self.store.native_pending.exists.return_value = False
        declaration = ':'.join([self.base,BASE,ROOT,WORKING])
        def verify(staged, reviewed=declaration):
            return scoped_save.check_retained_commit(self.repo,'demo',self.store,staged,reviewed,guard_commit.run)
        verify([name])
        self.store.native.validate_subject_checks.assert_called_once_with(BASE)
        with self.assertRaisesRegex(ValueError,'restricted'):
            verify([name, PREFIX+'neighbor.md'])
        with self.assertRaisesRegex(ValueError,'retained Dolt'):
            verify([name],':'.join([self.base,BASE,NEW,WORKING]))
        self.write(name,'{"version":1,"project":"wrong","products":[]}\n')
        self.git('add',name)
        with self.assertRaisesRegex(ValueError,'manifest version or project'):
            verify([name])


if __name__ == '__main__':
    unittest.main()

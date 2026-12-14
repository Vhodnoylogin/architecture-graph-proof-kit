"""Exercise explicit save scopes using real Git trees and scripted Dolt checkpoints."""
from pathlib import Path
from hashlib import sha256
import json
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

    def report_scope(self):
        report, graph = PREFIX+'chats/audit/report.md', PREFIX+'index/journal-graph.json'
        original = 'Initial findings\n'
        self.write(report, original)
        source = dict(path='chats/audit/report.md', sha256=sha256(original.encode()).hexdigest())
        nodes = [dict(id='audit', kind='verification-chat', title='Check', source=source),
                 dict(id='issue', kind='issue', title='Open', source=source),
                 dict(id='foreign', kind='issue', title='Other', source=dict(path='elsewhere'))]
        doc = dict(version=1, project='demo', nodes=nodes, edges=[])
        self.write(graph, json.dumps(doc))
        self.git('add', report, graph)
        self.git('commit', '-qm', 'Initial journal')
        self.base = self.git('rev-parse', 'HEAD').stdout.strip()
        self.write(report, original + 'New observation\n')
        source['sha256'] = sha256((self.repo / report).read_bytes()).hexdigest()
        nodes.insert(1, dict(id='result', kind='evidence', title='Measurement', source=source))
        doc['edges'].append(dict(source='audit', relation='contains', target='result'))
        self.write(graph, json.dumps(doc))
        roots = dict(base=BASE, staged=ROOT, working=WORKING)
        self.store.native.retained_position.return_value = roots.copy()
        self.store.native_pending.exists.return_value = False
        pair = [report, graph]
        return dict(version=1, gitHead=self.base, paths=pair, preserveDolt=roots,
                    reviewedFiles={p: sha256((self.repo / p).read_bytes()).hexdigest() for p in pair})

    def save_report(self, scope):
        return scoped_save.commit(self.repo, 'demo', self.store, scope, 'Save report', self.git, self.check_files)

    def test_journal_report_guard_runs_inside_git_only_commit(self):
        scope = self.report_scope()
        neighbor = PREFIX + 'neighbor.md'
        self.write(neighbor, 'unrelated\n')
        self.git('add', neighbor)
        # The hook observes Git's actual temporary index and the inherited per-invocation declaration.
        self.write('.git/verify.py', f"""
import sys
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, {str(Path(scoped_save.__file__).parent)!r})
import scoped_save as s
from guard_commit import run
r = Path.cwd()
store = Mock(direct=True)
store.point_at.return_value = {BASE!r}
store.native_pending.exists.return_value = False
store.native.retained_position.return_value = {scope['preserveDolt']!r}
review = run(r, 'config', '--get', s.RETAINED_CONFIG).stdout.decode().strip()
staged = run(r, 'diff', '--cached', '--name-only').stdout.decode().splitlines()
s.check_retained_commit(r, 'demo', store, staged, review, run)
(r / '.git/verified').write_text('ok')
""")
        self.write('.git/hooks/pre-commit', f'#!/bin/sh\n"{Path(sys.executable).as_posix()}" -B .git/verify.py\n')
        hook = self.repo / '.git/hooks/pre-commit'
        hook.chmod(hook.stat().st_mode | 0o111)
        with TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'scope.json'
            manifest.write_text(json.dumps(scope))
            info = self.save_report(scoped_save.read_scope(manifest, self.repo))
        self.assertTrue((self.repo / '.git/verified').exists())
        self.assertEqual(info['doltCommit'], BASE)
        self.assertEqual(info['paths'], scope['paths'])
        self.assertEqual(self.git('diff', '--name-only', 'HEAD^', 'HEAD').stdout.splitlines(), scope['paths'])
        self.assertEqual(self.git('diff', '--cached', '--name-only').stdout.strip(), neighbor)
        self.store.stage.assert_not_called()
        self.store.write_pointer.assert_not_called()

    def test_journal_report_rejects_foreign_edits_and_non_append_changes(self):
        scope = self.report_scope()
        report, graph = scope['paths']
        original = (self.repo / graph).read_bytes()
        for mutate in (
            lambda d: d['nodes'][-1].update(title='Foreign edit'),
            lambda d: d['nodes'][1]['source'].update(sha256='a'*64),
            lambda d: d['nodes'][1].update(kind='approval'),
            lambda d: d['edges'][0].update(source='foreign'),
            lambda d: d['edges'].append(dict(source='audit', relation='requires', target='foreign')),
            lambda d: d['nodes'].append(d['nodes'][1]),
            lambda d: d.update(policy=True)):
            doc = json.loads(original)
            mutate(doc)
            self.write(graph, json.dumps(doc))
            scope['reviewedFiles'][graph] = sha256((self.repo / graph).read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                self.save_report(scope)
        self.write(report, 'Replacement\n')
        scope['reviewedFiles'][report] = sha256((self.repo / report).read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'Append'):
            self.save_report(scope)
        with self.assertRaisesRegex(ValueError, 'restricted'):
            self.save_report(dict(scope, paths=[report, PREFIX + 'neighbor.md']))
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout.strip(), self.base)

    def test_journal_report_guard_rejects_stale_review_and_unrelated_staged_file(self):
        scope = self.report_scope()
        report, graph = scope['paths']
        digest = scoped_save._review_digest(scope['paths'], scope['reviewedFiles'])
        declaration = ':'.join([self.base, BASE, ROOT, WORKING, digest])
        def verify():
            scoped_save.check_retained_commit(self.repo, 'demo', self.store, scope['paths'],
                                               declaration, guard_commit.run)
        self.git('add', report, graph)
        verify()
        with self.assertRaisesRegex(ValueError, 'staged changes'):
            self.save_report(scope)
        self.write(report, 'Additional change\n')
        self.git('add', report)
        with self.assertRaisesRegex(ValueError, 'changed after review'):
            verify()
        self.write(PREFIX+'neighbor.md', 'Other change\n')
        self.git('add', PREFIX+'neighbor.md')
        with self.assertRaisesRegex(ValueError, 'unreviewed paths'):
            verify()
        self.store.native.retained_position.return_value['staged'] = NEW
        with self.assertRaisesRegex(ValueError, 'retained Dolt'):
            verify()
        with self.assertRaisesRegex(ValueError, 'Git head'):
            self.save_report(dict(scope, gitHead='a'*40))


if __name__ == '__main__':
    unittest.main()

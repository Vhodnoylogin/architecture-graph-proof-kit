"""Verify a chat result changes only the intended working graph rows."""
from importlib import import_module
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from temp_support import LongPathTemporaryDirectory

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import chat_graph_result
import scoped_save
import dependency_graph as graph
from dolt_project import ProjectStore, mark
from dolt_runtime import binary
from save_lock import SaveLock


DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')


class ChatGraphResultValidationTests(unittest.TestCase):
    def test_rejects_invalid_or_multiline_input_before_opening_a_project(self):
        for request in (
                ['other', 'feature', '1' * 40, 'Done'],
                ['graph-result', 'feature', 'HEAD', 'Done'],
                ['graph-result', 'feature', '1' * 40, 'Line one\nLine two'],
                ['graph-result', 'feature', '1' * 40, 'ю' * 501]):
            with self.subTest(request=request[:3]), self.assertRaises(ValueError):
                chat_graph_result.record('missing', 'demo', request)


@unittest.skipUnless(DOLT, 'pinned Dolt runtime required')
class ChatGraphResultTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='chat-result-'))).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.project = self.repo / 'projects/demo'
        self.git(self.repo, 'init', '-q', '-b', 'projects/demo')
        mark(self.project, direct=True)
        self.commit(self.repo, 'Project fixture')
        self.enterContext(patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)))
        self.store = ProjectStore(self.repo, 'demo')
        self.store.bootstrap()
        self.product = self.root / 'product'
        self.product.mkdir()
        self.git(self.product, 'init', '-q', '-b', 'main')
        self.git(self.product, 'remote', 'add', 'origin', 'https://github.com/example/product')
        self.commit(self.product, 'Product fixture')
        self.revision = self.git(self.product, 'rev-parse', 'HEAD')
        with SaveLock(self.store.local / 'save.lock', report=False):
            self.store.enable_dependency_graph()
        import_module('dependency-graph').apply(self.store, {
            'version': 1, 'nodes': [
                {'id': 'product', 'kind': 'product',
                 'payload': {'title': 'Product', 'repository': 'https://github.com/example/product'}},
                {'id': 'feature', 'kind': 'feature', 'payload': {'title': 'Feature', 'state': 'idea'}},
            ], 'edges': [{'relation': 'belongs-to', 'source_id': 'feature', 'target_id': 'product'}],
        })
        self.pin = self.store.stage('Seed product graph')
        self.store.write_pointer(self.pin)
        self.commit(self.repo, 'Pin original graph')
        self.journal = self.git(self.repo, 'rev-parse', 'HEAD')

    def commit(self, repo, message):
        self.git(repo, 'add', '--all')
        self.git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@local',
                 'commit', '-qm', message, '--allow-empty')

    def git(self, repo, *args):
        env = os.environ.copy()
        if os.name == 'nt':
            for index in range(int(env.get('GIT_CONFIG_COUNT', '0'))):
                env.setdefault(f'GIT_CONFIG_VALUE_{index}', '')
        return subprocess.run(['git', '-C', str(repo), *args], check=True, env=env,
                              capture_output=True, text=True, encoding='utf8', timeout=25).stdout.strip()

    def result(self, subject='feature', *, expected='product', revision=None):
        return chat_graph_result.record(
            self.repo, 'demo', ['graph-result', subject, revision or self.revision, 'Observed A and B.'],
            checkout=self.product, expected_product=expected)

    def test_observation_is_idempotent_and_preserves_existing_drafts(self):
        self.store.native._run('sql', script="UPDATE dependency_nodes SET payload = "
                               """'{"title":"Unrelated working draft","state":"idea"}' WHERE id = 'feature';""")
        draft = self.project / 'draft.md'
        draft.write_text('staged draft', encoding='utf8')
        self.git(self.repo, 'add', '--', 'projects/demo/draft.md')
        draft.write_text('working draft', encoding='utf8')
        original = self.store.native.retained_position()

        first = self.result()
        second = self.result()
        self.assertEqual(first['status'], 'working')
        self.assertEqual(second['status'], 'unchanged')
        self.assertEqual(first['observation'], second['observation'])
        self.assertEqual(first['persistence'], 'working')
        self.assertEqual(first['doltPin'], self.pin)
        self.assertEqual(first['journalCommit'], self.journal)
        self.assertEqual(first['doltWorking'], self.store.native.scope_position()[1])
        self.assertEqual(self.store.native.retained_position()['staged'], original['staged'])
        self.assertEqual(self.git(self.repo, 'status', '--porcelain'), 'AM projects/demo/draft.md')
        self.assertEqual(self.git(self.repo, 'show', ':projects/demo/draft.md'), 'staged draft')
        self.assertEqual(draft.read_text(encoding='utf8'), 'working draft')
        rows, edges = self.store.native.graph_snapshot()
        nodes = graph.validate(rows, edges)
        self.assertEqual(nodes['feature']['payload']['title'], 'Unrelated working draft')
        self.assertEqual(nodes[first['observation']]['payload']['artifact'], first['recordSha256'])
        self.assertEqual(graph.links(edges, first['observation'], 'observed-on'), ['feature'])
        self.assertEqual(len(rows), 3)

    def test_upgrade_recovers_distinct_native_draft_layers(self):
        from upgrade_rehearsal import _restore_native_drafts
        from dolt_native import DoltNative
        source = self.store.native
        def change(title):
            payload = graph.compact({'title': title, 'state': 'idea'})
            source._run('sql', script=f"UPDATE dependency_nodes SET payload = '{payload}' WHERE id = 'feature';")
        change('prepared')
        source._run('add', 'dependency_nodes')
        change('unsaved')
        before = source.retained_position()
        self.assertNotEqual(before['working'], before['staged'])
        backup = self.root / 'private backup'
        backup.mkdir()
        source._run('backup', 'sync-url', backup.as_uri())
        other = dict(before, staged=before['working'])
        with self.assertRaisesRegex(ValueError, 'differs from capture'):
            _restore_native_drafts(self.root, backup, source.executable, 'demo', other)
        fresh = self.root / 'retry'
        fresh.mkdir()
        report = _restore_native_drafts(fresh, backup, source.executable, 'demo', before)
        self.assertEqual(report['position'], before)
        replay = DoltNative(source.executable, fresh / 'native-replay', 'demo')
        prepared, working = replay._queries([
            "SELECT payload FROM dependency_nodes AS OF 'STAGED' WHERE id='feature'",
            "SELECT payload FROM dependency_nodes WHERE id='feature'"])
        self.assertIn('prepared', str(prepared))
        self.assertIn('unsaved', str(working))
        self.assertEqual(source.retained_position(), before)
        with self.assertRaises(FileExistsError):
            _restore_native_drafts(fresh, backup, source.executable, 'demo', before)

    def test_manifest_save_preserves_real_git_and_dolt_draft_layers(self):
        def git(*args, check=True):
            return subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Fixture',
                                   '-c', 'user.email=test@local', '-c', 'commit.gpgsign=false', *args],
                                  capture_output=True, text=True, check=check, timeout=60)

        def change_title(title):
            payload = graph.compact({'title': title, 'state': 'idea'})
            self.store.native._run('sql', script=f"UPDATE dependency_nodes SET payload = '{payload}' "
                                                  "WHERE id = 'feature';")

        def stage_nodes():
            self.store.native._run('sql', script="CALL DOLT_ADD('dependency_nodes');")

        draft = self.project / 'other.md'
        draft.write_bytes(b'staged')
        git('add', '--', 'projects/demo/other.md')
        draft.write_bytes(b'working')
        name = 'projects/demo/index/graph-sources.json'
        (self.repo / name).write_text(graph.compact({'version': 1, 'project': 'demo',
                                                     'products': [], 'links': []}), encoding='utf8')

        def save(interleave):
            before = self.store.native.retained_position()
            scope = {'version': 1, 'gitHead': self.journal, 'paths': [name], 'preserveDolt': before}
            return scoped_save.commit(self.repo, 'demo', self.store, scope, 'Record graph sources',
                                      git, lambda store, paths: interleave())

        change_title('staged')
        stage_nodes()
        change_title('working')
        for writer in (lambda: change_title('concurrent edit'), stage_nodes):
            with self.assertRaisesRegex(ValueError, 'retained Dolt'):
                save(writer)
            self.assertEqual(git('rev-parse', 'HEAD').stdout.strip(), self.journal)
            self.assertEqual(git('ls-files', '--', name).stdout, '')
        change_title('final draft')
        before = self.store.native.retained_position()
        self.assertNotEqual(before['staged'], before['working'])
        result = save(lambda: None)
        self.assertEqual(self.store.native.retained_position(), before)
        self.assertEqual(self.store.point_at(result['journalCommit']), self.pin)
        self.assertEqual(git('diff', '--name-only', 'HEAD^', 'HEAD').stdout.strip(), name)
        self.assertEqual(git('show', ':projects/demo/other.md').stdout, 'staged')
        self.assertEqual(draft.read_bytes(), b'working')

    def test_records_against_product_when_no_specific_feature_is_available(self):
        result = self.result('product')
        self.assertEqual(result['feature'], 'product-chat-work-results')
        saved = self.store.stage('Save working graph')
        self.store.write_pointer(saved)
        self.commit(self.repo, 'Pin result')
        repeated = self.result('product')
        self.assertEqual(repeated['observation'], result['observation'])
        self.assertEqual(repeated['persistence'], 'saved')
        self.assertEqual(repeated['doltPin'], saved)

    def test_unknown_commit_and_foreign_scope_do_not_modify_the_graph(self):
        before = self.store.native.graph_snapshot()
        with self.assertRaisesRegex(ValueError, 'different product'):
            self.result(expected='other')
        with self.assertRaisesRegex(ValueError, 'selected product checkout history'):
            self.result(revision='1' * 40)
        self.assertEqual(self.store.native.graph_snapshot(), before)

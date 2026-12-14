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
        self.assertEqual((first['status'], second['status']), ('working', 'unchanged'))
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

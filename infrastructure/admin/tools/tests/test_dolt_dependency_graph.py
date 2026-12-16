"""Exercise dependency graph storage against Dolt and a private generated Git remote."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
from dolt_native import DoltError, GIT_CACHE_DIR
from dolt_project import ProjectStore, mark
from dolt_runtime import binary
from save_lock import SaveLock
from storage_io import atomic_write
from temp_support import LongPathTemporaryDirectory

DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')


@unittest.skipUnless(DOLT, 'install the pinned Dolt executable to test graph transport')
class DoltDependencyGraphTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='graph dolt '))).resolve()
        self.origin = self.root / 'origin.git'
        self.writer = self.root / 'writer' / 'checkout'
        self.writer.mkdir(parents=True)
        self.git(self.root, 'init', '--bare', '-b', 'main', str(self.origin))
        self.git(self.writer, 'init', '-b', 'main')
        self.git(self.writer, 'remote', 'add', 'origin', str(self.origin))
        self.git(self.writer, '-c', 'user.name=Test', '-c', 'user.email=test@local',
                 'commit', '--allow-empty', '-m', 'Initial main')
        self.git(self.writer, 'push', 'origin', 'main')
        self.git(self.writer, 'switch', '-c', 'projects/demo')
        mark(self.writer / 'projects/demo', direct=True)
        self.git(self.writer, 'add', 'projects/demo')
        self.git(self.writer, '-c', 'user.name=Test', '-c', 'user.email=test@local',
                 'commit', '-m', 'Prepare the direct storage descriptor')
        self.store = self.project(self.writer)
        self.store.bootstrap()
        self.original_dolt = self.store.native.head()
        self.original_git = self.publish('Original journal')

    def git(self, repo, *args):
        env = os.environ.copy()
        if os.name == 'nt':
            for index in range(int(env.get('GIT_CONFIG_COUNT', '0'))):
                env.setdefault(f'GIT_CONFIG_VALUE_{index}', '')
        return subprocess.run(
            ['git', '-C', str(repo), *args], env=env, capture_output=True, text=True, check=True, timeout=30,
        ).stdout.strip()

    def project(self, checkout):
        with patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)):
            return ProjectStore(checkout, 'demo')

    def clone(self, name, revision=None, *, direct=True):
        checkout = self.root / name / 'checkout'
        checkout.parent.mkdir()
        self.git(checkout.parent, 'clone', '-b', 'projects/demo', str(self.origin), str(checkout))
        if revision:
            self.git(checkout, 'checkout', '--detach', revision)
        if not direct:
            mark(checkout / 'projects/demo')
        return self.project(checkout)

    def publish(self, message):
        self.store.prepare_publication()
        self.git(self.writer, 'add', 'projects/demo')
        self.git(self.writer, '-c', 'user.name=Test', '-c', 'user.email=test@local', 'commit', '-m', message)
        self.git(self.writer, 'push', 'origin', 'projects/demo')
        return self.git(self.writer, 'rev-parse', 'HEAD')

    def enable(self, store):
        with SaveLock(store.local / 'save.lock', report=False):
            return store.enable_dependency_graph()

    def seed_graph(self):
        self.enable(self.store)
        self.store.native._run('sql', script="""
            INSERT INTO dependency_nodes VALUES
                ('product', 'product', '{"title":"Demo","repository":"https://github.com/example/demo"}'),
                ('feature-a', 'feature', '{"title":"A","state":"implemented"}'),
                ('feature-b', 'feature', '{"title":"B","state":"implemented"}');
            INSERT INTO dependency_edges VALUES
                ('belongs-to', 'feature-a', 'product'), ('belongs-to', 'feature-b', 'product');
        """)
        return self.store.stage('Seed typed dependency graph')

    def test_save_and_clean_restore_graph_and_historical_checkpoint(self):
        self.assertEqual(self.store.native.graph_snapshot(), ([], []))
        self.assertEqual(self.store.native.head(), self.original_dolt)
        revision = self.seed_graph()
        self.assertEqual(self.enable(self.store), revision)
        self.publish('Publish typed graph')

        restored = self.clone('second machine')
        restored.bootstrap()
        self.assertEqual(restored.native.head(), revision)
        self.assertEqual(restored.native.graph_snapshot(), self.store.native.graph_snapshot(revision))
        self.assertEqual(len(restored.native.graph_snapshot()[0]), 3)
        self.assertEqual(self.store.native.snapshot(self.original_dolt), restored.native.snapshot())
        self.assertFalse(restored.sqlite.exists())

        old = self.clone('old checkpoint', self.original_git)
        old.bootstrap()
        self.assertEqual(old.native.head(), self.original_dolt)
        self.assertEqual(old.native.graph_snapshot(), ([], []))

        projected = self.clone('projection client', direct=False)
        with self.assertRaisesRegex(DoltError, 'requires the direct working store'):
            projected.bootstrap()
        self.assertFalse(projected.sqlite.exists())
        self.assertFalse(projected.native.repo.exists())

    def test_interrupted_schema_prepare_preserves_original_working_branch(self):
        # Dolt DDL persists working changes despite a subsequent SQL failure.
        from dolt_native import GRAPH_DDL
        with patch('dolt_native.GRAPH_DDL', GRAPH_DDL + '\nSELECT missing_column;'):
            with self.assertRaisesRegex(DoltError, 'SQL transaction rejected'):
                self.enable(self.store)
        self.store.native.assert_clean()
        self.assertEqual(self.store.native.head(), self.original_dolt)
        self.assertEqual(self.store.native.graph_snapshot(), ([], []))
        self.assertNotEqual(self.enable(self.store), self.original_dolt)

    def test_combined_and_resumed_merge_rejects_a_cycle_from_valid_parents(self):
        self.seed_graph()
        self.publish('Publish base graph for concurrent writers')
        other = self.clone('other writer')
        other.bootstrap()

        left, right = self.store.native, other.native
        left._run('sql', script="INSERT INTO dependency_edges VALUES ('requires','feature-a','feature-b');")
        right._run('sql', script="INSERT INTO dependency_edges VALUES ('requires','feature-b','feature-a');")
        ours = self.store.stage('A requires B')
        theirs = other.stage('B requires A')
        right.publish_checkpoint(theirs)
        left.fetch_checkpoint(theirs)

        atomic_write(self.store.native_pending, json.dumps({'before': ours, 'target': theirs}))
        left._run('merge', '--no-commit', '--no-ff', theirs)
        with self.assertRaisesRegex(ValueError, 'Required feature cycle'):
            self.store.recover(allow_merge=True)
        left.assert_clean()
        self.assertEqual(left.head(), ours)
        self.assertTrue(self.store.native_pending.exists())
        self.assertEqual(left.graph_snapshot(ours)[1][-1]['source_id'], 'feature-a')
        self.assertEqual(left.graph_snapshot(theirs)[1][-1]['source_id'], 'feature-b')

        # A manual Dolt merge can bypass the graph validator. Recovery must
        # still reject the completed merge before clearing the pending record.
        left._run('merge', '--no-edit', theirs)
        with self.assertRaisesRegex(ValueError, 'Required feature cycle'):
            self.store.recover(allow_merge=True)
        self.assertTrue(self.store.native_pending.exists())

    def test_dolt_stage_rejects_pin_removal_even_when_sql_bypasses_graph_editor(self):
        self.seed_graph()
        native = self.store.native
        native._run('sql', script=f"""
            INSERT INTO dependency_nodes VALUES
                ('api-v1', 'capability', '{{"title":"API","key":"api","version":"1",
                    "commit":"{'1' * 40}","contract":"{'1' * 64}"}}'),
                ('api-v2', 'capability', '{{"title":"API","key":"api","version":"2",
                    "commit":"{'2' * 40}","contract":"{'2' * 64}"}}');
            INSERT INTO dependency_edges VALUES ('belongs-to','api-v1','product'), ('belongs-to','api-v2','product'),
                ('supersedes','api-v2','api-v1'), ('uses-runtime','feature-a','api-v1');
        """)
        prior = self.store.stage('Add provider versions and pin the consumer')
        native._run('sql', script="DELETE FROM dependency_edges WHERE relation='uses-runtime';")
        with self.assertRaisesRegex(ValueError, 'requires a passed receipt'):
            self.store.stage('Try to remove the old pin')
        native._run('sql', script="INSERT INTO dependency_edges VALUES ('uses-runtime','feature-a','api-v2');")
        with self.assertRaisesRegex(ValueError, 'requires a passed receipt'):
            self.store.stage('Try to install its successor')
        self.assertEqual(native.head(), prior)
        self.assertIn({'relation': 'uses-runtime', 'source_id': 'feature-a', 'target_id': 'api-v1'},
                      native.graph_snapshot(prior)[1])

    def test_independent_enable_converges_and_merges_disjoint_rows(self):
        other = self.clone('other writer before enable')
        other.bootstrap()
        self.enable(self.store)
        self.enable(other)
        left, right = self.store.native, other.native
        for store, name in ((self.store, 'left'), (other, 'right')):
            store.native._run('sql', script=f"""
                INSERT INTO dependency_nodes VALUES
                    ('{name}', 'product', '{{"title":"{name}","repository":"https://github.com/example/{name}"}}');
            """)
            store.stage(f'Record {name} product')
        ours, theirs = left.head(), right.head()
        right.publish_checkpoint(theirs)
        left.fetch_checkpoint(theirs)
        merged = left.merge_author_checkpoint(theirs, ours)
        self.assertTrue(left.contains(ours, merged))
        self.assertTrue(left.contains(theirs, merged))
        self.assertEqual([row['id'] for row in left.graph_snapshot(merged)[0]], ['left', 'right'])

    @unittest.skipUnless(os.name == 'nt', 'Git for Windows applies a path limit during git init')
    def test_deep_restore_supports_unmodified_caller_config(self):
        cache_config = (self.root / 'reader' / 'local/dolt/projects/demo' /
                        '.building-00000000' / 'repository' / GIT_CACHE_DIR / 'config')
        reader_name = 'reader' + 'x' * max(1, 265 - len(str(cache_config)))
        self.assertGreaterEqual(len(str(self.root / reader_name / cache_config.relative_to(
            self.root / 'reader'))), 265)
        config = self.root / 'caller.gitconfig'
        config_text = '[core]\n\tlongpaths = false\n'
        config.write_text(config_text, encoding='utf-8')
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config)}):
            reader = self.clone(reader_name)
            reader.bootstrap()
        self.assertEqual(reader.native.head(), self.original_dolt)
        self.assertEqual(config.read_text(encoding='utf-8'), config_text)

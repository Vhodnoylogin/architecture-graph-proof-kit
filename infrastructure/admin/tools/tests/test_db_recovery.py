"""Cloud SQLite recovery uses the final, committed Git export."""
import contextlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[4]
TOOLS = REPO / 'infrastructure/deploy/tools'
sys.path[:0] = [str(TOOLS), str(REPO / 'infrastructure/admin/tools')]
spec = importlib.util.spec_from_file_location('recovery_db_export', TOOLS / 'db-export.py')
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)


class CloudDatabaseRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / 'db-text'
        self.database = self.root / 'local.db'
        self.out.mkdir()
        for name, value in (
            ('DB', self.database), ('OUT', self.out), ('SETS', {'tasks': db.SETS['tasks']}),
            ('PROJECT_SETS', set()),
        ):
            mock = patch.object(db, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(db.P, 'repo', self.root)
        mock.start()
        self.addCleanup(mock.stop)

        with contextlib.closing(sqlite3.connect(self.database)) as con:
            db.admin_schema.ensure(con)
            con.execute("INSERT INTO tasks(id, title) VALUES (1, 'baseline')")
            con.commit()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@local')
        self.write_tasks('baseline')
        self.commit('baseline')
        self.base = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), *args], check=True,
                              capture_output=True, text=True, encoding='utf-8').stdout.strip()

    def write_tasks(self, *titles):
        rows = [json.dumps({'id': 1, 'title': title}, ensure_ascii=False) for title in titles]
        (self.out / 'tasks.jsonl').write_text('\n'.join(rows) + '\n', encoding='utf-8')

    def write_schema_version(self, version):
        row = {'component': db.admin_schema.COMPONENT, 'version': version}
        (self.out / 'meta_schema.jsonl').write_text(json.dumps(row) + '\n', encoding='utf-8')

    def commit(self, message):
        self.git('add', 'db-text')
        self.git('commit', '-qm', message)

    def live_title(self):
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            return con.execute('SELECT title FROM tasks WHERE id=1').fetchone()[0]

    def test_applies_merge_resolution_from_resumed_checkout(self):
        self.git('switch', '-qc', 'other')
        self.write_tasks('other machine')
        self.commit('other machine')
        self.git('switch', '-q', 'main')
        self.git('merge', '--no-ff', '--no-commit', 'other')
        self.write_tasks('final\u2028resolution')
        self.commit('resolve database in the merge commit')
        self.assertEqual(db.restore(since=self.base, preserve_live=True), 0)
        self.assertEqual(self.live_title(), 'final\u2028resolution')

    def test_rejects_duplicate_incoming_row_identity(self):
        self.write_tasks('one version', 'another version')
        self.commit('ambiguous snapshot')
        with self.assertRaisesRegex(ValueError, 'tasks: 1'):
            db.restore(since=self.base, preserve_live=True)
        self.assertEqual(self.live_title(), 'baseline')

    def test_rejects_local_export_edits(self):
        self.write_tasks('committed')
        self.commit('published state')
        self.write_tasks('uncommitted')
        with self.assertRaisesRegex(ValueError, 'db-text'):
            db.restore(since=self.base, preserve_live=True)
        self.assertEqual(self.live_title(), 'baseline')

    def test_imports_the_pinned_blob_if_an_edit_arrives_during_restore(self):
        self.write_tasks('committed')
        self.write_schema_version(db.admin_schema.VERSION)
        self.commit('published state')
        cloud_exports = db.cloud_exports

        def edit_after_pin(since):
            exports = cloud_exports(since)
            self.write_tasks('edited during restore')
            self.write_schema_version(db.admin_schema.VERSION + 1)
            return exports

        with patch.object(db, 'cloud_exports', edit_after_pin):
            self.assertEqual(db.restore(since=self.base, preserve_live=True), 0)
        self.assertEqual(self.live_title(), 'committed')

    def test_checks_the_pinned_schema_version_even_if_the_checkout_changes(self):
        self.write_tasks('committed')
        self.write_schema_version(db.admin_schema.VERSION + 1)
        self.commit('requires newer tools')
        cloud_exports = db.cloud_exports

        def edit_after_pin(since):
            exports = cloud_exports(since)
            self.write_schema_version(db.admin_schema.VERSION)
            return exports

        with patch.object(db, 'cloud_exports', edit_after_pin):
            with self.assertRaisesRegex(RuntimeError, 'более новую административную схему'):
                db.restore(since=self.base, preserve_live=True)
        self.assertEqual(self.live_title(), 'baseline')

    def test_rejects_failed_incoming_schema(self):
        self.write_tasks('committed')
        (self.out / 'schema.sql').write_text('-- table broken\nCREATE TABLE broken (;\n', encoding='utf-8')
        self.commit('invalid schema and incoming data')
        with self.assertRaisesRegex(RuntimeError, 'table broken'):
            db.restore(since=self.base, preserve_live=True)
        self.assertEqual(self.live_title(), 'baseline')

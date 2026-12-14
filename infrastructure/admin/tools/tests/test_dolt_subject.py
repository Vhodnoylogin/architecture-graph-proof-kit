"""Exercise checkpoint binding for a project-owned Dolt schema."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from temp_support import LongPathTemporaryDirectory
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
from dolt_contract import CONTRACT, parse_contract
from dolt_native import DoltError, DoltNative
from dolt_project import POINTER, ProjectStore, mark
from dolt_runtime import binary
from dolt_session import DoltSession
from guard_commit import check


DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')
BRANCH = 'projects/demo'
MANIFEST = {
    'version': 1,
    'tables': [{
        'name': 'subject_records',
        'columns': [
            {'name': 'id', 'type': 'bigint', 'nullable': False},
            {'name': 'note', 'type': 'text', 'nullable': True},
        ],
        'primaryKey': ['id'],
        'autoIncrement': 'id',
    }],
    'views': [{'name': 'subject_view', 'query': 'SELECT id, note FROM subject_records'}],
    'checks': [{'name': 'positive_id', 'query': 'SELECT id FROM subject_records WHERE id < 1'}],
    'sqliteDiscard': {},
    'legacySets': [],
}


class ContractParsingTests(unittest.TestCase):
    def test_reserves_graph_names_case_insensitively(self):
        manifest = deepcopy(MANIFEST)
        manifest['views'][0]['name'] = 'Dependency_Edges'
        with self.assertRaisesRegex(ValueError, 'Duplicate native dataset identifiers'):
            parse_contract(json.dumps(manifest))

    def test_checks_are_single_select_statements(self):
        manifest = deepcopy(MANIFEST)
        manifest['checks'][0]['query'] = 'SELECT 1; DROP TABLE journal'
        with self.assertRaisesRegex(ValueError, 'single read-only query'):
            parse_contract(json.dumps(manifest))


@unittest.skipUnless(DOLT, 'install the pinned Dolt runtime to test subject checkpoints')
class NativeSubjectTests(unittest.TestCase):
    def git(self, repo, *args):
        env = os.environ.copy()
        if os.name == 'nt':
            for index in range(int(env.get('GIT_CONFIG_COUNT', '0'))):
                env.setdefault(f'GIT_CONFIG_VALUE_{index}', '')
        return subprocess.run(
            ['git', '-C', str(repo), '-c', 'user.name=Fixture',
             '-c', 'user.email=fixture@example.invalid', *args],
            capture_output=True, text=True, encoding='utf-8', check=True, timeout=30, env=env,
        ).stdout.strip()

    def store(self, checkout):
        with patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)):
            return ProjectStore(checkout, 'demo')

    def clone(self, name):
        root = self.root / name
        root.mkdir()
        checkout = root / 'checkout'
        self.git(root, 'clone', '-b', BRANCH, self.origin.as_uri(), str(checkout))
        return checkout

    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='native subject '))).resolve()
        self.origin = self.root / 'origin.git'
        self.writer = self.root / 'writer' / 'checkout'
        self.writer.mkdir(parents=True)
        self.git(self.root, 'init', '--bare', '-b', 'main', str(self.origin))
        self.git(self.writer, 'init', '-b', 'main')
        self.git(self.writer, 'remote', 'add', 'origin', self.origin.as_uri())
        self.git(self.writer, 'commit', '--allow-empty', '-m', 'Initial main')
        self.git(self.writer, 'push', 'origin', 'main')
        self.git(self.writer, 'switch', '-c', BRANCH)
        subject = self.writer / BRANCH
        mark(subject, direct=True)
        (subject / 'AI.md').write_text('# Fixture\n', encoding='utf-8')

        draft = parse_contract(json.dumps(MANIFEST))
        source = DoltNative(Path(DOLT), self.writer.parent / 'local', 'demo', contract=draft)
        source.initialize()
        source.configure_remote(self.origin.as_uri())
        source._run('sql', script="INSERT INTO subject_records(id, note) VALUES (42, NULL);")
        self.old = source.commit_working('Subject rows with generated IDs')
        self.manifest = {**MANIFEST, 'definitionsSha256': source._definitions(revision=self.old)}
        source.publish_checkpoint(self.old)
        source.enable_dependency_graph()
        source._run('sql', script="""
            INSERT INTO dependency_nodes VALUES
            ('product', 'product', '{"title":"Fixture","repository":"https://github.com/example/fixture"}');
        """)
        self.new = source.commit_working('Include a graph in the same history')
        source.publish_checkpoint(self.new)
        (subject / CONTRACT).write_text(json.dumps(self.manifest), encoding='utf-8')
        (subject / POINTER).write_text(json.dumps({'version': 1, 'commit': self.new}), encoding='utf-8')
        self.git(self.writer, 'add', BRANCH)
        self.git(self.writer, 'commit', '-m', 'Freeze the native dataset and checkpoint')
        self.git(self.writer, 'push', 'origin', BRANCH)

    def test_exact_restore_and_guarded_native_writes(self):
        before = self.git(self.origin, 'show-ref')
        checkout = self.clone('reader')
        store = self.store(checkout)
        store.bootstrap()
        self.assertEqual(store.native.head(), self.new)
        self.assertEqual(store.native.graph_snapshot(self.old), ([], []))
        self.assertEqual([row['id'] for row in store.native.graph_snapshot(self.new)[0]], ['product'])
        with closing(DoltSession(store)) as session, session:
            self.assertEqual(tuple(session.execute('SELECT * FROM subject_view').fetchone()), (42, None))
        with self.assertRaisesRegex(DoltError, 'positive_id'):
            with closing(DoltSession(store)) as session, session:
                result = session.execute('\tUPDATE\nsubject_records SET id = -1 WHERE id = 42')
                self.assertEqual(result.rowcount, 1)
        store.native.assert_clean()
        with closing(DoltSession(store)) as session, session:
            session.execute('INSERT INTO subject_records(note) VALUES (?)', ('new entry',))
        local = store.stage('Keep the valid new subject row')
        self.assertNotEqual(local, self.new)
        store.bootstrap()
        self.assertEqual(store.native.head(), local)
        self.assertEqual(self.git(self.origin, 'show-ref'), before)
        self.assertFalse(store.sqlite.exists())

    def test_rejects_modified_and_mismatched_manifest_without_installing(self):
        checkout = self.clone('wrong manifest')
        manifest = checkout / BRANCH / CONTRACT
        original = manifest.read_bytes()
        renamed = manifest.with_name('renamed.json')
        self.git(checkout, 'mv', str(manifest), str(renamed))
        self.assertEqual(check(checkout), 1)
        self.git(checkout, 'mv', str(renamed), str(manifest))
        manifest.write_text(json.dumps({**self.manifest, 'definitionsSha256': '0' * 64}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'differs from the Git snapshot'):
            self.store(checkout)
        self.git(checkout, 'add', f'{BRANCH}/{CONTRACT}')
        manifest.write_bytes(original)
        self.assertEqual(check(checkout), 1)  # The index alone differs from the valid Git pin.
        self.git(checkout, 'commit', '-m', 'Inject wrong physical fingerprint in the local fixture')
        manifest.write_text(json.dumps({**self.manifest, 'definitionsSha256': '0' * 64}), encoding='utf-8')
        store = self.store(checkout)
        with self.assertRaisesRegex(DoltError, 'differs from the Git-pinned definitions'):
            store.bootstrap()
        self.assertFalse(store.native.repo.exists())

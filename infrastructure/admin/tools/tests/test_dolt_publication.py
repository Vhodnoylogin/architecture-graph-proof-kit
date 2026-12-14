"""Exercise competing first saves against a bare Git remote and native Dolt."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from temp_support import LongPathTemporaryDirectory
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
from dolt_native import DoltError, DoltNative
from dolt_project import ProjectStore, mark
from dolt_runtime import binary
import publication_protocol
import save

DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')
PROJECT = 'demo'
BRANCH = 'projects/demo'
TAG = 'refs/tags/project-genesis/demo'


@unittest.skipUnless(DOLT, 'install the pinned Dolt runtime to exercise first publication')
class FirstPublicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='project publication '))).resolve()
        self.origin = self.root / 'origin.git'
        self.source = self.root / 'source'
        self.origin.mkdir()
        self.source.mkdir()
        self.git(self.origin, 'init', '--bare', '-b', 'main')
        self.git(self.source, 'init', '-b', 'main')
        self.git(self.source, 'commit', '--allow-empty', '-m', 'Selected main')
        self.git(self.source, 'push', str(self.origin), 'main')
        self.enterContext(patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)))

    def git(self, root, *args, check=True):
        return subprocess.run(
            ['git', '-C', str(root), *args], check=check, timeout=30, text=True, capture_output=True,
            env={key: value for key, value in os.environ.items() if not key.startswith('GIT_CONFIG_')}
            | {'GIT_AUTHOR_NAME': 'Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
               'GIT_COMMITTER_NAME': 'Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@example.invalid'},
        )

    def builder(self, name):
        repo = self.root / name / 'repo'
        repo.parent.mkdir()
        self.git(repo.parent, 'clone', str(self.origin), str(repo))
        self.git(repo, 'switch', '-c', BRANCH)
        mark(repo / 'projects/demo', direct=True)
        (repo / 'projects/demo/AI.md').write_text(name, encoding='utf-8')
        self.git(repo, 'add', '.')
        self.git(repo, 'commit', '-m', 'Create the journal')
        store = ProjectStore(repo, PROJECT)
        store.bootstrap()
        store.native._run('sql', script=f"INSERT INTO journal (id, subject) VALUES (1, '{name}');")
        store.stage('Save first row')
        return store

    def synchronize(self, store, before_reserve=None):
        def git(*args, cwd=None, check=True):
            if before_reserve and args[:3] == ('push', '-q', f'--force-with-lease={TAG}:'):
                before_reserve()
            return self.git(cwd or store.repo, *args, check=check)

        paths = SimpleNamespace(project_id=PROJECT, local=store.local)
        with patch.multiple(save, REPO=store.repo, P=paths, git=git, FAILS=[], NOTES=[]):
            return save.synchronize_after_save(BRANCH, True, store)

    def test_competing_initial_saves_and_retry_use_one_exact_snapshot(self):
        first = self.builder('first-writer')
        second = self.builder('second-writer')
        ignored_pin = first.native.head()
        reserved_pin = second.native.head()
        self.assertNotEqual(ignored_pin, reserved_pin)
        base = self.git(self.origin, 'rev-parse', 'main').stdout.strip()
        self.git(self.source, 'commit', '--allow-empty', '-m', 'Main advanced independently')
        self.git(self.source, 'push', str(self.origin), 'main')
        hook = self.origin / 'hooks/pre-receive'
        hook.write_text(
            '#!/bin/sh\nwhile read old new ref; do\n'
            '  if [ "$ref" = refs/heads/projects/demo ]; then exit 1; fi\n'
            'done\n', encoding='utf-8', newline='\n',
        )
        hook.chmod(0o755)

        # Two contenders both saw an empty slot. The second reserves before
        # the first sends its already-prepared CAS, and the project push fails.
        with self.assertRaisesRegex(ValueError, 'Could not reserve'):
            self.synchronize(first, lambda: self.assertEqual(self.synchronize(second), ('initial', False, False)))
        read_ref = lambda *args, **kwargs: self.git(second.repo, *args, **kwargs)
        remote, reserved = publication_protocol.observe(read_ref, PROJECT)
        self.assertIsNone(remote)
        self.assertEqual(reserved, self.git(second.repo, 'rev-parse', 'HEAD').stdout.strip())
        self.assertEqual(second.point_at(reserved), reserved_pin)
        self.assertEqual(self.git(second.repo, 'rev-parse', f'{reserved}^^').stdout.strip(), base)
        probe = DoltNative(Path(DOLT), self.root / 'loser-probe', PROJECT)
        with self.assertRaises(DoltError):
            probe.clone_checkpoint(str(self.origin), ignored_pin)

        hook.unlink()
        second.native._run('sql', script="UPDATE journal SET note = 'later' WHERE id = 1;")
        second.stage('Local work after failed publication')
        later = second.native.head()
        self.assertNotEqual(later, reserved_pin)
        self.assertEqual(self.synchronize(second), ('initial', False, True))
        self.assertEqual(publication_protocol.observe(read_ref, PROJECT), (reserved, reserved))
        self.assertEqual(second.native.head(), later)
        before = self.git(self.origin, 'for-each-ref', '--format=%(refname) %(objectname)').stdout
        with self.assertRaisesRegex(ValueError, 'Another checkout reserved'):
            self.synchronize(first)
        self.assertEqual(before, self.git(self.origin, 'for-each-ref', '--format=%(refname) %(objectname)').stdout)

        reader = DoltNative(Path(DOLT), self.root / 'reader', PROJECT)
        self.assertEqual(reader.clone_checkpoint(str(self.origin), reserved_pin), reserved_pin)
        self.assertEqual(reader.snapshot()['journal'][0]['subject'], 'second-writer')
        self.assertIsNone(reader.snapshot()['journal'][0]['note'])

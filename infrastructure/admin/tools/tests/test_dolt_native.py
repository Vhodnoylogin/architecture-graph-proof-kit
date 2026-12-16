"""Verify native checkpoint transport using an isolated Git remote."""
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
from dolt_native import DoltConflict, DoltError, DoltNative, git_remote_url
from dolt_project import ProjectStore, mark
from dolt_projection import normalize
from dolt_runtime import binary
from storage_io import atomic_write
import save


DOLT = os.environ.get('DOLT_TEST_BINARY') or binary(REPO.parent / 'local')


class DoltOriginTests(unittest.TestCase):
    def test_canonical_remote_urls_and_credentials(self):
        self.assertEqual(git_remote_url('https://example.test/team/repo.git'),
                         'git+https://example.test/team/repo.git')
        self.assertEqual(git_remote_url('git@example.test:team/repo.git'),
                         'git+ssh://git@example.test/team/repo.git')
        with self.assertRaises(DoltError):
            git_remote_url('https://test:password@example.test/team/repo.git')
        with self.assertRaises(DoltError):
            git_remote_url('https://example.test/team/repo.git?token=test')


@unittest.skipUnless(DOLT, 'install the pinned Dolt runtime to exercise native transport')
class DoltNativeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='dolt native '))).resolve()
        self.origin = self.root / 'bare origin.git'
        self.origin.mkdir()
        self.git(self.origin, 'init', '--bare', '-b', 'main')
        seed = self.root / 'seed'
        seed.mkdir()
        self.git(seed, 'init', '-b', 'main')
        self.git(seed, '-c', 'user.name=Test', '-c', 'user.email=test@local', 'commit', '--allow-empty', '-m', 'seed')
        self.git(seed, 'push', str(self.origin), 'main')

    def git(self, root, *args):
        env = os.environ.copy()
        if os.name == 'nt':
            # Some Windows test launchers omit inherited empty config values.
            for index in range(int(env.get('GIT_CONFIG_COUNT', '0'))):
                env.setdefault(f'GIT_CONFIG_VALUE_{index}', '')
        return subprocess.run(['git', '-C', str(root), *args], env=env, capture_output=True, check=True)

    def client(self, workspace):
        return DoltNative(Path(DOLT), self.root / workspace, 'demo')

    def shallow_checkpoints(self):
        writer = self.client('publisher')
        first = writer.initialize()
        writer.configure_remote(str(self.origin))
        writer.publish_checkpoint(first)
        data = writer.snapshot()
        data['chats'] = [{'name': 'added', 'subject': None, 'startedAt': None}]
        second = writer.stage(data, 'Add chat')
        writer.publish_checkpoint(second)
        ref = writer.transport_ref
        self.git(self.origin, 'rev-parse', '--verify', ref + '^')
        shallow = self.root / 'shallow origin.git'
        self.git(self.root, 'init', '--bare', str(shallow))
        self.git(shallow, 'fetch', '--depth=1', '--no-tags', self.origin.as_uri(), 'main:main', f'{ref}:{ref}')
        self.assertEqual(self.git(shallow, 'rev-list', '--count', ref).stdout.strip(), b'1')
        return shallow, first, second

    def test_depth_one_clone_restores_requested_historical_checkpoint(self):
        shallow, first, _ = self.shallow_checkpoints()
        reader = self.client('reader')

        def mirror_state():
            return (self.git(shallow, 'show-ref').stdout, (shallow / 'HEAD').read_bytes(),
                    (shallow / 'shallow').read_bytes())

        before = mirror_state()
        with patch.dict(os.environ, {'GIT_DIR': str(shallow)}):
            restored = reader.clone_checkpoint(str(shallow), first)
        self.assertEqual(before, mirror_state())
        self.assertEqual(restored, first)
        self.assertEqual(reader.head(), first)

    def test_depth_one_fetch_preserves_working_checkpoint(self):
        shallow, first, _ = self.shallow_checkpoints()
        reader = self.client('reader')
        reader.clone_checkpoint(str(shallow), first)
        writer = self.client('publisher')
        writer.configure_remote(str(self.origin))
        data = writer.snapshot()
        data['chats'].append({'name': 'later', 'subject': None, 'startedAt': None})
        fresh = writer.stage(data, 'Add chat after clone')
        writer.publish_checkpoint(fresh)
        ref = writer.transport_ref
        self.git(shallow, 'fetch', '--depth=1', '--no-tags', self.origin.as_uri(), f'+{ref}:{ref}')
        self.assertEqual(self.git(shallow, 'rev-list', '--count', ref).stdout.strip(), b'1')
        reader = self.client('reader')
        reader.configure_remote(str(shallow))
        self.assertEqual(reader.fetch_checkpoint(fresh), fresh)
        self.assertEqual(reader.head(), first)

    def test_depth_one_missing_checkpoint_leaves_no_repository(self):
        shallow, first, _ = self.shallow_checkpoints()
        self.client('control').clone_checkpoint(str(shallow), first)
        reader = self.client('reader')
        with self.assertRaises(DoltError):
            reader.clone_checkpoint(str(shallow), '0' * 32)
        self.assertFalse(reader.repo.exists())

    def test_restore_refuses_published_storage_without_a_checkpoint(self):
        writer = self.root / 'writer' / 'checkout'
        writer.parent.mkdir()
        self.git(writer.parent, 'clone', str(self.origin), str(writer))
        self.git(writer, 'switch', '-c', 'projects/demo')
        project = writer / 'projects/demo'
        mark(project)
        self.git(writer, 'add', '.')
        self.git(writer, '-c', 'user.name=Test', '-c', 'user.email=test@local',
                 'commit', '-m', 'Prepare local Dolt storage')

        with patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)):
            unpublished = ProjectStore(writer, 'demo')
            unpublished.bootstrap()
            self.assertTrue(unpublished.sqlite.is_file())
            unpublished.bootstrap()  # An unpublished local seed can also resume.

            # Simulate an existing branch delivered without the subsequent pointer commit.
            self.git(writer, 'push', 'origin', 'projects/demo')
            fresh = self.root / 'reader' / 'checkout'
            fresh.parent.mkdir()
            self.git(fresh.parent, 'clone', '-b', 'projects/demo', str(self.origin), str(fresh))
            restore = ProjectStore(fresh, 'demo')
            with self.assertRaisesRegex(ValueError, 'published Dolt project has no checkpoint'):
                restore.bootstrap()
            self.assertFalse(restore.sqlite.exists())
            self.assertFalse(restore.native.repo.exists())

    def test_lost_git_reply_checks_exact_accepted_dolt_pin(self):
        writer = self.root / 'writer' / 'checkout'
        writer.parent.mkdir()
        self.git(writer.parent, 'clone', str(self.origin), str(writer))
        branch = 'projects/demo'
        self.git(writer, 'switch', '-c', branch)
        project = writer / branch
        mark(project, direct=True)
        with patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)):
            store = ProjectStore(writer, 'demo')
        store.bootstrap()
        restored = store.native.head()
        store.native.publish_checkpoint(restored)
        unavailable = '0' * 32

        def pin(revision, message):
            atomic_write(project / 'index/dolt-head.json', json.dumps({'version': 1, 'commit': revision}))
            self.git(writer, 'add', str(project))
            self.git(writer, '-c', 'user.name=Test', '-c', 'user.email=test@local', 'commit', '-m', message)
            return self.git(writer, 'rev-parse', 'HEAD').stdout.decode('ascii').strip()

        unbacked = pin(unavailable, 'First Git commit with unavailable data')
        accepted = pin(restored, 'Publish verified native pin')
        newest = pin(unavailable, 'Advance independently of the historical receipt')
        self.git(writer, 'push', 'origin', branch)
        self.git(writer, 'push', 'origin', f'{accepted}:refs/heads/projects/foreign')
        with patch.object(save, 'REPO', writer):
            self.assertTrue(save.landed(branch, accepted, store=store))
            self.assertFalse(save.landed(branch, unbacked, store=store))
            self.assertFalse(save.landed(branch, newest, store=store))
            self.assertFalse(save.landed('projects/foreign', accepted, store=store))
        self.assertEqual(store.native.head(), restored)

    def test_round_trip_and_two_machine_conflict_preserve_exact_checkpoints(self):
        pc = self.client('PC')
        empty = pc.initialize()
        original = pc.snapshot()
        original['journal'] = [{'id': 901111111111111999, 'at': None, 'owner': 'test', 'action': None,
                                'subject': 'кириллица\x85\n\x00😀', 'note': "'quoted' \\ text"}]
        original['chats'] = [{'name': name, 'subject': None, 'startedAt': None} for name in ('a', 'A', 'a ')]
        initial = pc.stage(original, 'Initial journal')
        self.assertEqual(pc.snapshot(), normalize(original))
        self.assertEqual(pc.snapshot(empty)['journal'], [])
        self.assertEqual(pc.stage(original, 'No changes'), initial)
        pc.configure_remote(str(self.origin))
        pc.publish_checkpoint(initial)
        pc.publish_checkpoint(initial)

        other = self.client('Cloud copy')
        self.assertEqual(other.clone_checkpoint(str(self.origin), initial), initial)
        self.assertEqual(other.snapshot(), normalize(original))
        ours, theirs = pc.snapshot(), other.snapshot()
        ours['journal'][0]['owner'] = 'PC edit'
        theirs['journal'][0]['note'] = 'Other edit'
        left = pc.stage(ours, 'Edit owner')
        right = other.stage(theirs, 'Edit note')
        other.publish_checkpoint(right)
        self.assertEqual(pc.fetch_checkpoint(right), right)
        merged = pc.merge_checkpoint(right)
        self.assertTrue(pc.contains(left, merged))
        self.assertTrue(pc.contains(right, merged))
        row = pc.snapshot()['journal'][0]
        self.assertEqual(row['owner'], 'PC edit')
        self.assertEqual(row['note'], 'Other edit')

        pc.publish_checkpoint(merged)
        other.merge_checkpoint(other.fetch_checkpoint(merged))
        ours, theirs = pc.snapshot(), other.snapshot()
        ours['journal'][0]['owner'] = 'conflict PC'
        theirs['journal'][0]['owner'] = 'conflict other'
        left = pc.stage(ours, 'Conflicting edit PC')
        right = other.stage(theirs, 'Conflicting edit other')
        other.publish_checkpoint(right)
        with self.assertRaises(DoltConflict):
            pc.merge_checkpoint(pc.fetch_checkpoint(right))
        pc.assert_clean()
        self.assertEqual(pc.head(), left)
        self.assertEqual(pc.snapshot()['journal'][0]['owner'], 'conflict PC')
        self.assertEqual(pc.snapshot(right)['journal'][0]['owner'], 'conflict other')

        clean_checkout = self.client('Fresh restore')
        self.assertEqual(clean_checkout.clone_checkpoint(str(self.origin), initial), initial)
        self.assertEqual(clean_checkout.snapshot(), normalize(original))

    def test_direct_project_resumes_an_interrupted_native_merge(self):
        writer = self.root / 'writer' / 'checkout'
        writer.parent.mkdir()
        self.git(writer.parent, 'clone', str(self.origin), str(writer))
        mark(writer / 'projects/demo', direct=True)
        with patch('dolt_project.dolt_runtime.binary', return_value=Path(DOLT)):
            store = ProjectStore(writer, 'demo')
        store.bootstrap()
        base = store.native.head()
        store.native.publish_checkpoint(base)
        other = self.client('other')
        other.clone_checkpoint(str(self.origin), base)

        store.native._run('sql', script="INSERT INTO journal (id, subject) VALUES (1, 'local');")
        left = store.stage('Write first row')
        other._run('sql', script="INSERT INTO journal (id, subject) VALUES (2, 'remote');")
        right = other.commit_working('Write disjoint row')
        other.publish_checkpoint(right)
        store.native.fetch_checkpoint(right)
        atomic_write(store.native_pending, json.dumps({'before': left, 'target': right}))
        store.native._run('merge', '--no-commit', '--no-ff', right)

        with self.assertRaisesRegex(ValueError, 'merge is pending'):
            store.require_readable()
        store.recover(allow_merge=True)
        store.require_readable()
        self.assertFalse(store.native_pending.exists())
        self.assertFalse(store.sqlite.exists())
        self.assertTrue(store.native.contains(left))
        self.assertTrue(store.native.contains(right))
        self.assertEqual([row['subject'] for row in store.native.snapshot()['journal']], ['local', 'remote'])

    def test_direct_merge_aborts_semantically_conflicting_decision_histories(self):
        left = self.client('left')
        left.initialize()
        left.configure_remote(str(self.origin))
        left._run('sql', script="""
            START TRANSACTION;
            INSERT INTO decisions (id, status, scope) VALUES (1, 'accepted', 'policy'), (2, 'accepted', 'policy');
            INSERT INTO decision_events (id, decisionId, statusFrom, statusTo)
                VALUES (1, 1, '', 'accepted'), (2, 2, '', 'accepted');
            COMMIT;
        """)
        base = left.commit_working('Accept two independent decisions')
        left.publish_checkpoint(base)
        right = self.client('right')
        right.clone_checkpoint(str(self.origin), base)

        def supersede(client, decision, replacement, event):
            client._run('sql', script=f"""
                START TRANSACTION;
                UPDATE decisions SET status='superseded', supersededBy={replacement} WHERE id={decision};
                INSERT INTO decision_events (id, decisionId, statusFrom, statusTo, replacementId)
                    VALUES ({event}, {decision}, 'accepted', 'superseded', {replacement});
                COMMIT;
            """)
            return client.commit_working(f'Supersede decision {decision} by {replacement}')

        local_tip = supersede(left, 1, 2, 3)
        remote_tip = supersede(right, 2, 1, 4)
        right.publish_checkpoint(remote_tip)
        left.fetch_checkpoint(remote_tip)
        with self.assertRaisesRegex(ValueError, 'invalid replacement chain'):
            left.merge_author_checkpoint(remote_tip, local_tip)

        left.assert_clean()
        self.assertEqual(left.head(), local_tip)
        self.assertEqual(left.snapshot(local_tip)['decisions'][0]['supersededBy'], 2)
        self.assertEqual(left.snapshot(remote_tip)['decisions'][1]['supersededBy'], 1)

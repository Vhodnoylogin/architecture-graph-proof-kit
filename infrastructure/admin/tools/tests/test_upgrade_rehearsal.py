"""Upgrade boundaries on real repositories with private draft data."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import package_runtime as packages
import upgrade_rehearsal as upgrade


class RehearsalTest(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.enterContext(patch.dict(os.environ, {**env, **upgrade.CLEAN_GIT}, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.live = self.root / 'source session' / 'journal'
        self.scratch = self.root / 'trial'
        self.releases = self.root / 'zip'
        self.live.mkdir(parents=True)
        kit = self.root / 'kit'
        kit.mkdir()
        for repo, branch in ((kit, 'main'), (self.live, 'projects/demo')):
            upgrade._git(repo, 'init', '-q', '-b', branch)
        for version in ('v1', 'v2'):
            (kit / 'README.md').write_text(version)
            self.commit(kit)
        self.pin = packages.build_release(kit, 'HEAD', self.releases)
        self.old = packages.build_release(kit, 'HEAD^', self.releases)
        (self.live / packages.LOCK).write_text(packages.encode(self.old))
        (self.live / '.gitignore').write_text('/README.md\n')
        note = self.live / 'note'
        note.write_bytes(b'original')
        self.commit(self.live)
        self.head = upgrade.journal_head(self.live)
        note.write_bytes(b'staged')
        upgrade._git(self.live, 'add', 'note')
        note.write_bytes(b'unsaved')
        (self.live / 'other').write_bytes(b'untracked')

    def commit(self, repo):
        upgrade._git(repo, 'add', '-A')
        upgrade._git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@local.invalid',
                     'commit', '-qm', 'test')

    def test_restore_separate_staged_working_deleted_and_untracked(self):
        tracked = self.live / 'gone'
        tracked.write_bytes(b'old')
        upgrade._git(self.live, 'add', 'gone')
        upgrade._git(self.live, '-c', 'user.name=T', '-c', 'user.email=t@example.invalid',
                     'commit', '--only', '-m', 'add', '--', 'gone')
        tracked.unlink()
        staged = self.live / 'new file'
        staged.write_bytes(b'only in index')
        upgrade._git(self.live, 'add', 'new file')
        staged.unlink()
        snap = upgrade.session_drafts._snapshot(self.live,self.scratch,time.monotonic()+60,[0])
        snap['index'] = packages.digest(upgrade._git(self.live,'ls-files','--stage','-z'))
        result = upgrade._restore_git_drafts(self.live,'demo',self.scratch,snap)
        self.assertEqual(result['status'],'verified')
        dest = self.scratch / 'replay'
        self.assertEqual(upgrade._git(dest,'show',':note'),b'staged')
        self.assertEqual((dest/'note').read_bytes(),b'unsaved')
        self.assertEqual((dest/'other').read_bytes(),b'untracked')
        self.assertFalse((dest/'gone').exists())
        self.assertFalse((dest/'new file').exists())
        self.assertEqual(upgrade._git(dest,'show',':new file'),b'only in index')
        self.assertEqual((self.live/'note').read_bytes(),b'unsaved')
        with self.assertRaisesRegex(ValueError,'fresh private'):
            upgrade._restore_git_drafts(self.live,'demo',self.scratch,snap)

    def test_draft_replay_rejects_mismatched_index(self):
        snap = upgrade.session_drafts._snapshot(self.live,self.scratch,time.monotonic()+60,[0])
        snap['index'] = '0'*64
        with self.assertRaisesRegex(ValueError,'working drafts differ'):
            upgrade._restore_git_drafts(self.live,'demo',self.scratch,snap)
        self.assertEqual(upgrade._git(self.live,'show',':note'),b'staged')

    def test_real_copies_change_only_lock_and_leave_drafts(self):
        target = self.scratch / 'candidate/journal'
        upgrade._import(self.live, target, 'demo', self.head)
        upgrade._stage(target, 'demo', self.pin, self.releases, self.head)
        self.assertEqual(upgrade._git(target, 'remote'), b'')
        self.assertEqual(upgrade._git(target, 'diff', '--name-only', self.head, 'HEAD'),
                         b'architecture-lock.json\n')
        packages.install_projection(target, 'demo', self.releases)
        self.assertEqual((target / 'README.md').read_text(), 'v2')
        rollback = self.scratch / 'rollback/journal'
        upgrade._import(self.live, rollback, 'demo', self.head)
        packages.install_projection(rollback, 'demo', self.releases)
        self.assertEqual((rollback / 'README.md').read_text(), 'v1')
        self.assertEqual(upgrade.journal_head(self.live), self.head)
        self.assertEqual(upgrade._git(self.live, 'show', ':note'), b'staged')
        self.assertEqual((self.live / 'note').read_bytes(), b'unsaved')
        self.assertEqual((self.live / 'other').read_bytes(), b'untracked')

    def test_tampered_backup_blob_is_rejected(self):
        snapshot = upgrade.session_drafts._snapshot(self.live, self.scratch, time.monotonic()+30, [0])
        upgrade._verify_drafts(self.scratch, snapshot)
        self.assertEqual(len(snapshot['changes']), 2)
        blob = self.scratch / 'blobs' / packages.digest(b'staged')
        self.assertEqual(blob.read_bytes(), b'staged')
        blob.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, 'draft content'):
            upgrade._verify_drafts(self.scratch, snapshot)

    def test_no_output_on_invalid_pin_or_inherited_repository(self):
        for pin in (self.old, dict(self.pin, sourceCommit='a'*40)):
            with self.assertRaises(ValueError):
                upgrade.rehearse(self.live, 'demo', pin, self.releases, self.scratch)
        with patch.dict(os.environ, {'GIT_DIR': str(self.live/'.git')}):
            with self.assertRaisesRegex(ValueError, 'Git overrides'):
                upgrade.rehearse(self.live, 'demo', self.pin, self.releases, self.scratch)
        self.assertFalse(self.scratch.exists())

    def test_protected_paths_and_existing_receipts_cannot_be_reused(self):
        bound = self.root / 'product'
        inputs = {Path('graph-bindings/demo.json'): json.dumps({'a':str(bound)}).encode()}
        self.scratch.mkdir()
        for dest in (self.scratch, bound/'out', self.live/'out', self.releases/'out',
                     self.live.parent/'local/trial', self.root/'archive/out'):
            with self.assertRaisesRegex(ValueError, 'private rehearsal'):
                upgrade._check_destination(dest, self.live, self.releases, inputs, 'demo',
                                           (self.root/'archive','f'*40))

    def test_same_size_graph_different_assertions_or_provenance_fail(self):
        def graph(commit, product='one', manifest=None):
            ref = dict(kind='manifest', owner='journal:demo', revision=manifest or commit)
            return dict(sources=dict(journal=dict(commit=commit, project='demo', doltRevision='db')),
                        origins=dict(edges=[dict(origins=[ref])]), nodes=[dict(id=product)])
        old = upgrade._semantic_graph(graph('a'), 'a', 'demo', 'db')
        self.assertEqual(old, upgrade._semantic_graph(graph('b'), 'b', 'demo', 'db'))
        self.assertNotEqual(old, upgrade._semantic_graph(graph('b','two'), 'b', 'demo', 'db'))
        with self.assertRaisesRegex(ValueError, 'provenance'):
            upgrade._semantic_graph(graph('b', manifest='a'), 'b', 'demo', 'db')
        with self.assertRaisesRegex(ValueError, 'checkpoint'):
            upgrade._semantic_graph(graph('b'), 'b', 'demo', 'wrong')

    def test_late_write_and_rollback_drift_do_not_issue_success(self):
        old = dict(head=self.head, checked={'graph':'old', 'visible':'one'})
        new = dict(old, head='next')
        upgrade._compare(old, new, old, {'pending':2}, {'pending':2})
        with self.assertRaisesRegex(ValueError, 'Concurrent'):
            upgrade._compare(old, new, old, {'working':'a'}, {'working':'b'})
        for field in ('graph', 'visible'):
            edited = deepcopy(new)
            edited['checked'][field] = 'other'
            with self.assertRaisesRegex(ValueError, 'graph differs'):
                upgrade._compare(old, edited, old, {}, {})
        with self.assertRaisesRegex(ValueError, 'rollback'):
            upgrade._compare(old, new, new, {}, {})

    def test_no_receipt_when_baseline_advances_during_real_git_rehearsal(self):
        state = dict(head=self.head, changes=[], dolt={'base':'recorded'}, generation=None)
        raw = [(state, {}, Mock()), (dict(state, head='different'), {}, Mock())]
        def restored(repo, *args):
            return dict(head=upgrade.journal_head(repo), checked={'graph':'shared'}), []
        with patch.object(upgrade, '_snapshot', side_effect=raw), \
                patch.object(upgrade, '_restore', side_effect=restored), \
                patch.object(upgrade, '_restore_native_drafts', return_value={'position':state['dolt']}), \
                self.assertRaisesRegex(ValueError, 'Concurrent'):
            upgrade.rehearse(self.live, 'demo', self.pin, self.releases, self.scratch)
        self.assertFalse((self.scratch/'receipt.json').exists())
        self.assertEqual(upgrade.journal_head(self.live), self.head)

"""Publication contracts on a disposable repository and a small project graph."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import upgrade_rehearsal as upgrade


class ExactImport(unittest.TestCase):
    def setUp(self):
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.enterContext(patch.dict(os.environ, {**clean, **upgrade.CLEAN_GIT}, clear=True))
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest = self.repo / 'trial'
        upgrade._git(self.repo, 'init', '-q', '-b', 'projects/demo')
        for version in ('requested', 'later'):
            upgrade._git(self.repo, '-c', 'user.name=T', '-c', 'user.email=t@example.invalid',
                         'commit', '--allow-empty', '-qm', version)
        self.pin = upgrade._git(self.repo, 'rev-parse', 'HEAD^').decode().strip()

    def test_fetch_metadata_not_required_to_restore_older_commit(self):
        git = upgrade._git

        def lose_metadata(repo, *args):
            result = git(repo, *args)
            if args[0] == 'fetch':
                (repo / '.git/FETCH_HEAD').unlink(missing_ok=True)
            return result

        with patch.object(upgrade, '_git', lose_metadata):
            upgrade._import(self.repo, self.dest, 'demo', self.pin)
        self.assertEqual(upgrade.journal_head(self.dest), self.pin)

    def test_missing_revision_cannot_fall_back_to_tip(self):
        with self.assertRaisesRegex(ValueError, 'fetch'):
            upgrade._import(self.repo, self.dest, 'demo', 'f' * len(self.pin))


class Publication(unittest.TestCase):
    def setUp(self):
        import graph_publication
        self.api = graph_publication
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.graph = dict(release=5, nodes=[
            dict(id='a', title='First', status='done', release=1),
            dict(id='b', title='Second', status='done', release=2),
            dict(id='c', title='Third', status='done', release=3)], edges=[])

    def test_independent_completion(self):
        self.assertEqual(self.api.confidence('completed', True), 'high')

    def test_mirrored_closure_is_not_independent(self):
        self.assertEqual(self.api.confidence('completed', False), 'signal')

    def test_not_planned_is_not_completion(self):
        self.assertEqual(self.api.confidence('not_planned', True), 'none')

    def test_archive_restores_boundary_endpoint(self):
        from copy import deepcopy
        self.graph['edges'].append(dict(source='b', target='c'))
        compact = self.api.pack(deepcopy(self.graph), ['a', 'b'], self.folder)
        self.assertEqual(self.api.expand(compact, self.folder), self.graph)

    def test_corrupt_archive_is_rejected(self):
        compact = self.api.pack(self.graph, ['a', 'b'], self.folder)
        for path in self.folder.rglob('*'):
            if path.is_file():
                path.write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            self.api.expand(compact, self.folder)

    def test_third_latest_release_stays_visible(self):
        with self.assertRaises(ValueError):
            self.api.pack(self.graph, ['a', 'c'], self.folder)

    def test_open_dependency_stays_visible(self):
        self.graph['nodes'][2]['status'] = 'open'
        self.graph['edges'].append(dict(source='c', target='b'))
        with self.assertRaises(ValueError):
            self.api.pack(self.graph, ['a', 'b'], self.folder)

    def test_same_snapshot_same_markdown(self):
        self.assertEqual(self.api.markdown(self.graph), self.api.markdown(self.graph))

    def test_both_documents_generated(self):
        self.assertEqual(set(self.api.markdown(self.graph)), {'OVERVIEW.md', 'STATUS.md'})

    def test_private_node_is_not_published(self):
        self.graph['nodes'][0].update(private=True, title='DO_NOT_PRINT')
        self.assertNotIn('DO_NOT_PRINT', ''.join(self.api.markdown(self.graph).values()))

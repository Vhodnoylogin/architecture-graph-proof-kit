"""Recovery oracles for pinned snapshots and ambiguous delivery."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import graph_publication as publication
import graph_mirror as mirror
from test_publication_mirror import Host


class SnapshotRecovery(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            ['git', '-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
             '-c', 'commit.gpgSign=false', *args], cwd=self.repo, text=True).strip()

    def commit(self, release):
        data = dict(self.graph, release=release)
        (self.repo / 'graph.json').write_text(json.dumps(data, indent=2), encoding='utf8')
        self.git('add', 'graph.json')
        self.git('commit', '-qm', str(release))
        return self.git('rev-parse', 'HEAD')

    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.git('init', '-q')
        self.graph = dict(release=8, edges=[], nodes=[
            dict(id=k, product='kit', status='done', release=1) for k in ('a', 'b')])
        self.rev = self.commit(8)
        self.folder = self.repo / 'archives'
        self.view = publication.pack(self.graph, ['a', 'b'], self.folder)

    def test_missing_gzip_uses_exact_old_revision(self):
        pinned = publication.pin(self.view, self.repo, self.rev, 'graph.json')
        self.commit(9)
        (self.folder / (self.view['archive'] + '.json.gz')).unlink()
        self.assertEqual(publication.expand(pinned, self.folder, self.repo), self.graph)

    def test_wrong_snapshot_rejected_even_with_valid_local_archive(self):
        other = self.commit(9)
        with self.assertRaises(ValueError):
            publication.pin(self.view, self.repo, other, 'graph.json')

    def test_symbolic_head_is_not_a_pin(self):
        with self.assertRaises(ValueError):
            publication.pin(self.view, self.repo, 'HEAD', 'graph.json')

    def test_traversal_not_normalized_into_a_valid_path(self):
        with self.assertRaises(ValueError):
            publication.pin(self.view, self.repo, self.rev, 'sub/../graph.json')


class InterruptedHost(Host):
    def create(self, atom, marker):
        super().create(atom, marker)
        raise ConnectionError('Response lost after durable POST')


class DeliveryRecovery(unittest.TestCase):
    def sync(self):
        return mirror.sync(self.folder, self.host.scope(), self.atom, b'x' * 32, self.host)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.host = InterruptedHost()
        self.atom = dict(uuid=str(uuid4()), project='demo', product='kit', kind='issue',
                         title='Restore', criterion='Pin matches', revision=1,
                         event='start', publish=True)
        with self.assertRaises(ConnectionError):
            self.sync()

    def test_lost_reply_recovers_original_identity(self):
        self.assertEqual(self.sync()['object'], self.host.items[0]['node_id'])

    def test_marker_alone_cannot_authorize_changed_body(self):
        self.host.items[0]['body'] = 'altered ' + self.host.items[0]['body']
        with self.assertRaises(ValueError):
            self.sync()

    def test_marker_alone_cannot_authorize_changed_title(self):
        self.host.items[0]['title'] = 'different task'
        with self.assertRaises(ValueError):
            self.sync()

    def test_no_adoption_without_local_intent(self):
        self.folder = self.folder / 'other'
        with self.assertRaises(ValueError):
            self.sync()


class Visibility(unittest.TestCase):
    def test_public_registry_does_not_override_private_visibility(self):
        task = dict(kind='assignment', id='a', title='Internal', visibility='private')
        registry = dict(a=dict(uuid=str(uuid4()), publish=True))
        with self.assertRaises(ValueError):
            list(mirror.journal_events(dict(project='demo', nodes=[task]), registry))

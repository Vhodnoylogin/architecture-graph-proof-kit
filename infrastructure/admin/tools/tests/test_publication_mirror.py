"""Exercise the GitHub adapter through the outbox without a network."""
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import graph_mirror as mirror


class Host(mirror.GitHub):
    def __init__(self):
        super().__init__('example/product')
        self.repository = 'R1'
        self.items = []
        self.messages = []
        self.tag = 'a' * 40
        self.asset = b'archive'

    def api(self, path='', method='GET', data=None, pages=False):
        if not path:
            return dict(node_id=self.repository)
        if path in ('/issues?state=all', '/releases') and method == 'GET':
            return self.items
        if path in ('/issues', '/releases') and method == 'POST':
            item = dict(data, node_id='stable', number=1, id=1, state='open')
            self.items.append(item)
            return item
        if path == '/issues/1/comments':
            if method == 'POST':
                self.messages.append(data)
            return self.messages
        if path == '/issues/1' and method == 'PATCH':
            self.items[0].update(data)
            return self.items[0]
        if path in ('/git/ref/tags/v1','/git/ref/heads/main'):
            return dict(object=dict(type='commit',sha=self.tag))
        if path == '/releases/1/assets':
            return [dict(name='kit.zip', digest='sha256:' + sha256(self.asset).hexdigest())]
        raise AssertionError((path, method))


class Mirror(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.host = Host()
        self.scope = self.host.scope()
        self.atom = dict(uuid=str(uuid4()), project='demo', product='kit', kind='issue',
                         title='Restore', criterion='Pin matches', revision=1,
                         event='start', publish=True)

    def sync(self):
        return mirror.sync(self.folder, self.scope, self.atom, b'x' * 32, self.host, getattr(self,'accepted',None))

    def advance(self, event):
        first = self.sync()
        self.atom.update(event=event, previous=first['events'][-1], revision=2)

    def test_repository_recreated_at_same_url(self):
        self.sync()
        self.host.repository = 'R2'
        with self.assertRaises(ValueError):
            self.sync()

    def test_object_replaced_under_same_number(self):
        self.sync()
        self.host.items[0]['node_id'] = 'replacement'
        with self.assertRaises(ValueError):
            self.sync()

    def test_copied_marker_is_ambiguous(self):
        self.sync()
        self.host.items.append(dict(self.host.items[0], number=2, node_id='copy'))
        with self.assertRaises(ValueError):
            self.sync()

    def test_progress_appends_to_existing_issue(self):
        self.advance('progress')
        self.sync()
        self.assertEqual(len(self.host.messages), 2)

    def test_replay_does_not_repeat_comment(self):
        self.sync()
        self.sync()
        self.assertEqual(len(self.host.messages), 1)

    def test_accepted_completion_closes_as_completed(self):
        self.advance('done')
        self.atom.update(receipt='b' * 64)
        self.accepted=dict(uuid=self.atom['uuid'],project='demo',product='kit',revision=2,status='accepted',receipt='b'*64)
        self.sync()
        self.assertEqual(self.host.items[0]['state_reason'], 'completed')

    def test_completion_without_receipt_cannot_close(self):
        self.advance('done')
        with self.assertRaises(ValueError):
            self.sync()

    def release(self):
        self.atom.update(kind='release', manifest=mirror.release_manifest(
            'v1', self.host.tag, self.host.tag, {'kit.zip': self.host.asset}))
        self.sync()

    def test_replaced_asset_detected_on_replay(self):
        self.release()
        self.host.asset = b'replacement'
        with self.assertRaises(ValueError):
            self.sync()

    def test_moved_tag_detected_on_replay(self):
        self.release()
        self.host.tag = 'c' * 40
        with self.assertRaises(ValueError):
            self.sync()


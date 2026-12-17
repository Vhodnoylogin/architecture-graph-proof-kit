"""Exercise journal routing, durable receipts and group replay without network or processes."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import graph_mirror as mirror


class AutomaticRecovery(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.queue = root / 'outbox'
        self.scope = ['github.com', 'R_demo']
        self.api = Mock()
        self.api.scope.return_value = self.scope
        self.pins = dict(core='a' * 40, lib='b' * 40)
        self.layout = SimpleNamespace(project='demo', paths=dict(journal=root),
                                      manifest=dict(products=list(self.pins)))
        self.cfg = dict(commit='1' * 40, products={p: dict(probes={'profile': p})
                                                  for p in self.pins})
        self.head = '2' * 40
        names = ('parent', 'child')
        self.graph = dict(project='demo',
                          nodes=[dict(id=n, kind='assignment', title=n) for n in names],
                          edges=[dict(source=n, relation='references', target='@graph/' + p)
                                 for n in names for p in self.pins] +
                                [dict(source='child', relation='part-of', target='parent')])
        idx = dict(nodes=[dict(id='@journal/' + n, kind='assignment', sourceStatus='verified')
                          for n in names],
                   edges=[dict(source_id='@journal/' + n, target_id=p, relation='references')
                          for n in names for p in self.pins])
        store = Mock()
        store.current.return_value = 'generation-1'
        store.get.return_value = dict(journalCommit=self.head, graph=dict(journalGraph=idx))
        self.enterContext(patch('federated_graph.local_store', return_value=store))
        self.enterContext(patch('workspace_layout.git', return_value=self.head))
        self.enterContext(patch('product_description.policy', return_value={}))
        self.enterContext(patch('workspace_task.scope', return_value=dict(
            contexts={p: dict(commit=sha) for p, sha in self.pins.items()})))
        self.enterContext(patch('journal_assignment.progress', return_value=[
            dict(id=n['id'], allRecorded=True) for n in idx['nodes']]))
        self.checks = self.enterContext(patch.object(mirror, 'probes', side_effect=self.probes))
        self.enterContext(patch.object(mirror, 'deliver', side_effect=self.deliver))
        self.fail_field = False
        self.interrupt = True
        self.closed = {}
        self.parent_receipts = []
        self.starts = []

    def probes(self, layout, atom, rules, sha):
        return [dict(uuid=atom['uuid'], commit=sha, kind=k, commandHash=mirror.digest(k),
                     outputHash=mirror.digest([sha, k]),
                     status='failed' if self.fail_field and k == 'field' and
                     atom['subject'] == 'child' and atom['product'] == 'lib' else 'passed')
                for k in ('synthetic', 'field')]

    def deliver(self, queue, scope, atom, remote, accepted=None):
        uid = atom['uuid']
        key = (atom['subject'], atom['product'])
        event = mirror.digest(mirror.validate(atom))
        if atom['event'] == 'start':
            self.starts.append(key)
        elif atom['event'] == 'done':
            if atom['subject'] == 'parent' and self.interrupt:
                self.interrupt = False
                self.parent_receipts = [json.loads(f.read_bytes())['commit']
                                        for f in queue.glob('*.receipt')
                                        if 'completed' not in json.loads(f.read_bytes())]
                raise ConnectionError('parent unavailable')
            self.assertEqual(accepted['receipt'], atom['receipt'])
            self.assertEqual(self.closed.setdefault(key, event), event)
        return dict(status='confirmed', url='https://example.org/' + uid, object=uid, event=event)

    def attempt(self):
        return mirror.automatic(self.layout, self.cfg, self.graph, set(), self.head,
                                self.queue, self.scope, self.api)

    def test_all_parent_receipts_durable_before_first_close(self):
        self.attempt()
        self.assertCountEqual(self.parent_receipts, self.pins.values())

    def test_interrupted_parent_pending(self):
        result = self.attempt()
        self.assertCountEqual([v['status'] for v in result.values()], ['confirmed'] * 2 + ['pending'] * 2)

    def test_retry_finishes_both_products(self):
        self.attempt()
        self.attempt()
        self.assertEqual(set(self.closed), {(n, p) for n in ('child', 'parent') for p in self.pins})

    def test_completed_replay_returns_same_events(self):
        self.attempt()
        completed = self.attempt()
        self.assertEqual(self.attempt(), completed)

    def test_retry_does_not_regenerate_probes(self):
        self.attempt()
        self.attempt()
        self.assertEqual(self.checks.call_count, 4)

    def test_replay_does_not_reopen(self):
        self.attempt()
        self.attempt()
        self.attempt()
        self.assertEqual(len(self.starts), 4)

    def test_failed_child_field_prevents_every_close(self):
        self.fail_field = True
        self.interrupt = False
        self.attempt()
        self.assertEqual(self.closed, {})

    def test_changed_reverse_test_dependency_blocks_parent_retry(self):
        from federated_graph import local_store
        idx = local_store.return_value.get.return_value['graph']['journalGraph']
        check = dict(id='@journal/check', kind='assignment', sourceStatus='verified',
                     title='Original field check')
        idx['nodes'].append(check)
        idx['edges'].append(dict(source_id=check['id'], target_id='@journal/parent',
                                 relation='tests-assignment'))
        self.attempt()
        check['title'] = 'Revised field check'
        self.attempt()
        self.assertEqual(set(self.closed), {('child', p) for p in self.pins})

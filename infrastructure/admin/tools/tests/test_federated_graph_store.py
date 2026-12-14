from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
from federated_graph_store import Store, journal_head
from federated_graph import manifest_template, product_directory
import json
from unittest.mock import patch
import product_bootstrap


class GraphPublication(unittest.TestCase):
    def test_read_own_paged_graph_before_enrollment(self):
        expected = "x" * (product_bootstrap.PAGE_SIZE + 7)
        header = product_bootstrap._paged_text(self.repo,"demo","owner","graph-products",0,expected)
        request = json.loads(header.split("\n",1)[1])["nextRequest"]
        with patch.dict(os.environ,{"AGPK_HOST_STATE":str(self.root/"fresh-host")}):
            first = json.loads(product_bootstrap.execute(self.repo,"demo","owner", request))
            second = json.loads(product_bootstrap.execute(self.repo,"demo","owner",first["nextRequest"]))
            self.assertEqual(first["text"]+second["text"],expected)
            self.assertIsNone(second["nextOffset"])
            with self.assertRaisesRegex(ValueError,"unavailable"):
                product_bootstrap.execute(self.repo,"demo","other",request)
            with self.assertRaisesRegex(ValueError,"requires the enrolled journal"):
                product_bootstrap.execute(self.repo,"demo","owner",["products"])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.git('init', '-q')
        self.commit('initial')
        self.store = Store(self.root / 'store', 'demo')
        self.first = self.generation()

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=fixture',
                        '-c', 'user.email=fixture@local.invalid', *args],
                       env=env, check=True, capture_output=True)

    def commit(self, name):
        self.git('commit', '-qm', name, '--allow-empty')

    def generation(self):
        return self.store.put({'version': 1, 'project': 'demo', 'journalCommit': journal_head(self.repo),
                               'graph': {}, 'view': {}})

    def test_rebuild_publication_and_rollback(self):
        self.assertEqual(self.first, self.generation())
        self.assertIsNone(self.store.current())
        self.store.switch(self.first, None, self.repo)
        self.commit('changed pins')
        second = self.generation()
        with self.assertRaisesRegex(ValueError, 'advanced'):
            self.store.switch(self.first, self.first, self.repo)
        with self.assertRaisesRegex(ValueError, 'previously activated'):
            self.store.switch(second, self.first, self.repo, rollback=True)
        self.assertEqual(self.store.current(), self.first)
        self.store.switch(second, self.first, self.repo)
        with self.assertRaisesRegex(ValueError, 'publication changed'):
            self.store.switch(self.first, self.first, self.repo, rollback=True)
        self.store.switch(self.first, second, self.repo, rollback=True)
        self.assertEqual(self.store.current(), self.first)

    def test_atomic_switch_and_digest_readback(self):
        self.store.switch(self.first, None, self.repo)
        self.commit('next')
        second = self.generation()
        with patch('federated_graph_store._replace', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.store.switch(second, self.first, self.repo)
        self.assertEqual(Store(self.store.root, 'demo').current(), self.first)
        self.store.switch(second, self.first, self.repo)
        self.store._file(second).write_bytes(b'partial')
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.store.get(second)

    def test_manifest_input_order_and_duplicate(self):
        pairs = [('beta', 'fragments', 'b'*40), ('alpha', 'snapshot', 'a'*40)]
        self.assertEqual(manifest_template('demo', pairs), manifest_template('demo', reversed(pairs)))
        with self.assertRaises(ValueError):
            manifest_template('demo', [pairs[0], pairs[0]])

    def test_directory_retains_unpinned_products_without_inventing_edges(self):
        roster = [{'id': name, 'kind': 'product'} for name in ['beta', 'gamma', 'alpha']]
        edge = {'relation': 'belongs-to', 'source_id': 'feature', 'target_id': 'alpha'}
        pins = [{'id': 'alpha', 'commit': 'a'*40, 'mode': 'snapshot', 'fragments': 0},
                {'id': 'gamma', 'commit': 'c'*40, 'mode': 'fragments', 'fragments': 0}]
        graph = {'nodes': roster, 'edges': [edge], 'sources': {'products': pins, 'journal': {'project': 'demo'}}}
        directory = product_directory(graph)
        self.assertEqual(directory['project'], 'demo')
        self.assertEqual([(p['id'], p['coverage'], p['members']) for p in directory['products']],
                         [('alpha', 'snapshot', ['feature']), ('beta', 'journal-only', []),
                          ('gamma', 'pinned-without-fragments', [])])
        self.assertEqual(graph['edges'], [edge])

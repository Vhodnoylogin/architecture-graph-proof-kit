from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import io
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
import federated_graph
import json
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

    def refresh(self, during_build, cli=None):
        self.git('branch', '-M', 'projects/demo')
        calls = []

        def controlled(journal, project, revision, bindings, store, **options):
            generation = store.put({'version': 1, 'project': project, 'journalCommit': revision,
                                    'graph': {'sources': bindings}, 'view': {}})
            calls.append(revision)
            during_build(len(calls), generation)
            return {'generation': generation, 'journalCommit': revision}

        with patch.object(federated_graph, 'build', side_effect=controlled), \
                patch.object(federated_graph, 'local_store', return_value=self.store):
            if cli is None:
                return federated_graph.graph_request(self.repo, 'demo', ['graph-refresh']), calls
            with patch.object(federated_graph.import_module('dependency-graph'), 'active_project',
                              return_value=('demo', {})), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                rc = federated_graph.main(['--journal', str(self.repo), *cli])
                return json.loads((err if rc else out).getvalue()), calls

    def test_refresh_rebuilds_at_an_advanced_head_then_reuses_identical_winner(self):
        self.store.switch(self.first, None, self.repo)
        def race(attempt, identifier):
            if attempt == 1:
                self.commit('new journal')
            else:
                self.store.switch(identifier, self.first, self.repo)
                self.winner = (self.store.root / 'current.json').read_bytes()
        result, calls = self.refresh(race)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['journalCommit'], journal_head(self.repo))
        self.assertEqual(result['generation'], self.store.current())
        self.assertEqual((self.store.root / 'current.json').read_bytes(), self.winner)

    def test_refresh_cli_retries_only_default_head_with_stable_publication(self):
        def race(attempt, identifier):
            if attempt == 1:
                self.commit('next')
        result, calls = self.refresh(race, ['refresh'])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['generation'], self.store.current())
        for flags in (['--unfolded'], ['--bindings', str(self.root / 'custom.json')],
                      ['--review', str(self.root / 'custom.json')]):
            (self.root / 'custom.json').write_text('{}', encoding='utf-8')
            error, calls = self.refresh(race, ['refresh', *flags])
            self.assertEqual(len(calls), 1)
            self.assertIn('advanced', error['detail'])
            self.assertEqual(self.store.current(), result['generation'])

    def test_refresh_rechecks_a_winner_published_for_a_newer_journal_head(self):
        def concurrent(attempt, identifier):
            if attempt == 1:
                self.commit('later')
                saved = self.store.put({'version': 1, 'project': 'demo',
                                        'journalCommit': journal_head(self.repo),
                                        'graph': {'sources': {}}, 'view': {}})
                self.winner = self.store.switch(saved, None, self.repo)
        result, calls = self.refresh(concurrent)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['publication'], self.winner)
        self.assertEqual(self.store.current(), result['generation'])
        with self.assertRaisesRegex(ValueError, 'publication changed'):
            self.store.switch(result['generation'], None, self.repo)

    def test_refresh_does_not_follow_another_branch_or_changed_bindings(self):
        self.store.switch(self.first, None, self.repo)
        def other(attempt, identifier):
            self.git('switch', '-qc', 'projects/other')
            self.commit('another branch')
        error, calls = self.refresh(other, ['refresh'])
        self.assertEqual(len(calls), 1)
        self.assertIn('advanced', error['detail'])
        self.git('switch', '-q', 'projects/demo')
        def redirect(attempt, identifier):
            config = self.root / 'local/graph-bindings/demo.json'
            config.parent.mkdir(parents=True)
            config.write_text('{"changed": "product"}', encoding='utf-8')
        error, calls = self.refresh(redirect, ['refresh'])
        self.assertIn('bindings changed', error['detail'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.current(), self.first)

    def test_refresh_fails_on_custom_view_and_concurrent_rollback_even_after_aba(self):
        self.store.switch(self.first, None, self.repo)
        def alternate(attempt, identifier):
            self.store.switch(identifier, self.first, self.repo)
            self.store.switch(self.first, identifier, self.repo, rollback=True)
        # Make the intervening selection differ even though the initial
        # generation and final rollback target are identical.
        self.commit('next')
        with self.assertRaisesRegex(ValueError, 'publication changed'):
            self.refresh(alternate)
        self.assertEqual(self.store.current(), self.first)
        def custom(attempt, identifier):
            self.custom = self.generation()
            self.store.switch(self.custom, self.first, self.repo)
        with self.assertRaisesRegex(ValueError, 'publication changed'):
            self.refresh(custom)
        self.assertEqual(self.store.current(), self.custom)

    def test_refresh_never_retries_unknown_writes_validation_or_unbounded_churn(self):
        self.store.switch(self.first, None, self.repo)
        self.store.put({'version': 1, 'project': 'demo', 'journalCommit': journal_head(self.repo),
                        'graph': {'sources': {}}, 'view': {}})
        with patch('federated_graph_store._replace', side_effect=OSError('uncertain')) as replace:
            with self.assertRaisesRegex(OSError, 'uncertain'):
                self.refresh(lambda *_: None)
            self.assertEqual(replace.call_count, 1)
        def invalid(*_):
            raise ValueError('The journal advanced after the graph was built')
        error, calls = self.refresh(invalid, ['refresh'])
        self.assertEqual(len(calls), 1)
        self.assertIn('advanced', error['detail'])
        error, calls = self.refresh(lambda *_: self.commit('next'), ['refresh'])
        self.assertEqual(len(calls), 3)
        self.assertIn('advanced', error['detail'])
        self.assertEqual(self.store.current(), self.first)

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

"""Compatibility describes possible versions. Exact references preserve consumer history."""
from copy import deepcopy
from importlib import import_module
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from temp_support import LongPathTemporaryDirectory

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import dependency_graph as graph
from dolt_project import ProjectStore, mark
import dolt_runtime
import federated_graph as federation
import federated_graph_sources as sources
from product_development import edge


DOLT = os.environ.get('DOLT_TEST_BINARY') or dolt_runtime.binary(REPO.parent / 'local')


def product(name):
    return {'id': name, 'kind': 'product',
            'payload': {'title': name, 'repository': 'https://example.invalid/team/' + name}}


def feature(name):
    return {'id': name, 'kind': 'feature', 'payload': {'title': name, 'state': 'declared'}}


def capability(name, version, key='api'):
    digest = graph.digest(name.encode())
    return {'id': name, 'kind': 'capability', 'payload': {
        'title': name, 'key': key, 'version': version, 'commit': digest[:40], 'contract': digest}}


def rule(name, expression, role='uses-runtime', key='api'):
    return {'id': name, 'kind': 'compatibility', 'payload': {'role': role, 'key': key, 'range': expression}}


def links(name, consumer='render', provider='ledger'):
    return [edge('allows', consumer, name), edge('from-provider', name, provider)]


def candidate(name, version, match):
    return {'id': name, 'version': version, 'inRange': match}


def release_packet(version, provider='ledger', key='api'):
    rows, edges = graph.patch([], [], {
        'version': 1, 'nodes': [product(provider), feature('publish'), capability('release', version, key)],
        'edges': [edge('belongs-to', name, provider) for name in ('publish', 'release')]
                 + [edge('provides', 'publish', 'release')]})
    return graph.compact(graph.exported(graph.validate(rows, edges), edges, 'release')).encode()


def expected(expression, references, candidates, *, consumer='render', role='uses-runtime',
             provider='ledger', key='api'):
    return {'feature': consumer, 'role': role, 'provider': provider, 'key': key, 'range': expression,
            'references': references, 'candidates': candidates}


def report(rows, edges, owner='billing'):
    nodes = graph.validate(rows, edges)
    return graph.compatibility_report(nodes, edges, owner)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [product('billing'), product('ledger'), feature('render')]
        self.edges = [edge('belongs-to', 'render', 'billing')]

    def test_numeric_ranges_are_inclusive_at_the_floor_and_keep_unknown_versions_unknown(self):
        for version, expression, matches in [
            ('2.3.6', '2.3.7+', False), ('2.3.7', '2.3.7+', True),
            ('v2.3.8', '>=2.3.7', True), ('2.3.10', '>=2.3.7,<3.0.0', True),
            ('3.0.0', '>=2.3.7,<3.0.0', False), ('2.3.6', '>=2.3.7,<3.0.0', False),
            ('2.3.7', '=2.3.7', True), ('2.3.8', '=2.3.7', False), ('2.3.8', 'v2.3.8', True),
            ('10', '>=2', True), ('2', '>=10', False), ('nightly', '2.3.7+', None),
        ]:
            with self.subTest(version=version, expression=expression):
                self.assertIs(graph.version_matches(version, expression), matches)

    def test_invalid_ranges_are_rejected_even_before_a_provider_offers_a_version(self):
        for expression in (None, '', '  ', '>=', '2.3.x+', '2.3.7++', '>=2.3.7,,<3.0.0', '>=3,<3'):
            with self.subTest(expression=expression):
                with self.assertRaises(ValueError):
                    graph.version_matches('2.3.8', expression)
                with self.assertRaises(ValueError):
                    graph.version_matches('nightly', expression)
                with self.assertRaises(ValueError):
                    graph.patch([], [], {'version': 1, 'nodes': [*self.nodes, rule('compat', expression)],
                                         'edges': [*self.edges, *links('compat')]})

    def test_range_can_precede_any_capability_or_reference_and_does_not_assign_one(self):
        rows, edges = graph.patch([], [], {'version': 1, 'nodes': [*self.nodes, rule('compat', '2.3.7+')],
                                           'edges': [*self.edges, *links('compat')]})
        self.assertEqual(report(rows, edges), [expected('2.3.7+', [], [])])
        rows, edges = graph.patch(rows, edges, {'version': 1, 'nodes': [capability('v238', 'v2.3.8')],
                                               'edges': [edge('belongs-to', 'v238', 'ledger')]})
        nodes = graph.validate(rows, edges)
        original = deepcopy((nodes, edges))
        self.assertEqual(graph.compatibility_report(nodes, edges, 'billing'),
                         [expected('2.3.7+', [], [candidate('v238', 'v2.3.8', True)])])
        self.assertEqual((nodes, edges), original)
        self.assertEqual(report(rows, edges, 'ledger'), [])

    def test_conflicting_declarations_malformed_roles_and_incomplete_endpoints_fail(self):
        choices = links('compat')
        for rules, relations in [
            ([rule('compat', '2+')], choices[:1]),
            ([rule('compat', '2+')], choices[1:]),
            ([rule('compat', '2+')], links('compat', provider='render')),
            ([rule('compat', '2+')], [*choices, edge('from-provider', 'compat', 'billing')]),
            ([rule('compat', '2+', role='requires')], choices),
            ([rule('compat', '2+'), rule('another', '3+')], [*choices, *links('another')]),
        ]:
            with self.subTest(rules=rules, relations=relations), self.assertRaises(ValueError):
                graph.patch([], [], {'version': 1, 'nodes': [*self.nodes, *rules],
                                     'edges': [*self.edges, *relations]})

    def test_multiple_references_are_additive_but_removing_one_still_requires_evidence(self):
        first = edge('uses-runtime', 'render', 'v237')
        second = edge('uses-runtime', 'render', 'v238')
        owned = [edge('belongs-to', key, 'ledger') for key in ('v238', 'v237')]
        rows, edges = graph.patch([], [], {
            'version': 1, 'nodes': [*self.nodes, capability('v238', '2.3.8'), capability('v237', '2.3.7')],
            'edges': [*self.edges, *owned, edge('supersedes', 'v238', 'v237'), first]})
        added = graph.patch(rows, edges, {'version': 1, 'edges': [second]})
        self.assertEqual(report(*added), [expected(None, ['v237', 'v238'], [
            candidate('v237', '2.3.7', None), candidate('v238', '2.3.8', None)])])
        self.assertEqual(added[0], rows)
        self.assertEqual(graph.patch(*added, {'version': 1, 'edges': [second]}), added)
        for removals in ([first], [second], [first, second]):
            with self.subTest(removals=removals), self.assertRaises(ValueError):
                graph.patch(*added, {'version': 1, 'removeEdges': removals})

    def test_feature_role_provider_key_and_consumer_are_independent(self):
        nodes = [*self.nodes, product('backup'), product('other'), feature('print'), feature('archive'),
                 capability('new', '2.3.8'), capability('old', '2.3.7'), capability('preview', 'nightly'),
                 capability('mirror', '2.3.8'), capability('batched', '4', key='bulk')]
        edges = [*self.edges, edge('belongs-to', 'print', 'billing'), edge('belongs-to', 'archive', 'other'),
                 edge('belongs-to', 'mirror', 'backup'),
                 *(edge('belongs-to', key, 'ledger') for key in ('new', 'old', 'preview', 'batched'))]
        cases = [
            ('render', 'uses-runtime', 'ledger', 'api', '2.3.7+', 'old'),
            ('render', 'uses-test', 'ledger', 'api', '=2.3.8', 'new'),
            ('render', 'uses-runtime', 'backup', 'api', '=2.3.7', 'mirror'),
            ('render', 'uses-runtime', 'ledger', 'bulk', '>=4', 'batched'),
            ('print', 'uses-runtime', 'ledger', 'api', '=2.3.7', 'old'),
            ('archive', 'uses-build', 'ledger', 'api', '>=3', 'old'),
        ]
        for index, (consumer, role, provider, key, expression, reference) in enumerate(cases):
            name = 'compat-' + str(index)
            nodes.append(rule(name, expression, role, key))
            edges.extend([*links(name, consumer, provider), edge(role, consumer, reference)])
        rows, edges = graph.patch([], [], {'version': 1, 'nodes': nodes, 'edges': edges})

        def versions(new, old):
            return [candidate('new', '2.3.8', new), candidate('old', '2.3.7', old),
                    candidate('preview', 'nightly', None)]

        billing = report(rows[::-1], edges[::-1])
        self.assertCountEqual(billing, [
            expected('2.3.7+', ['old'], versions(True, True)),
            expected('=2.3.8', ['new'], versions(True, False), role='uses-test'),
            expected('=2.3.7', ['mirror'], [candidate('mirror', '2.3.8', False)], provider='backup'),
            expected('>=4', ['batched'], [candidate('batched', '4', True)], key='bulk'),
            expected('=2.3.7', ['old'], versions(False, True), consumer='print'),
        ])
        self.assertEqual(report(rows, edges, 'other'),
                         [expected('>=3', ['old'], versions(False, False), consumer='archive', role='uses-build')])

    def test_range_links_only_reach_matching_candidates_without_creating_uses(self):
        rows, edges = graph.patch([], [], {
            'version': 1, 'nodes': [*self.nodes, rule('compat', '2.3.7+'), product('other'),
                                    capability('current', '2.3.8'), capability('older', '2.3.6'),
                                    capability('preview', 'nightly'), capability('foreign', '2.3.8'),
                                    capability('bulk', '2.3.8', key='bulk')],
            'edges': [*self.edges, *links('compat'), edge('belongs-to', 'foreign', 'other'),
                      *(edge('belongs-to', name, 'ledger') for name in ('current', 'older', 'preview', 'bulk'))]})
        nodes = graph.validate(rows, edges)
        original = deepcopy((nodes, edges))
        self.assertEqual(list(graph.range_links(nodes, edges)), [('uses-runtime', 'render', 'current', '2.3.7+')])
        for key in ('older', 'preview', 'foreign', 'bulk'):
            with self.subTest(key=key):
                self.assertNotIn('render', [item['id'] for item in graph.impact(nodes, edges, key)])
        match, = [item for item in graph.impact(nodes, edges, 'current') if item['id'] == 'render']
        self.assertEqual(match['edge']['relation'], 'range-match')
        self.assertEqual((nodes, edges), original)
        exact = edge('uses-runtime', 'render', 'current')
        match, = [item for item in graph.impact(nodes, [*edges, exact], 'current') if item['id'] == 'render']
        self.assertEqual(match['edge'], exact)

    def test_export_round_trip_distinguishes_a_range_from_an_exact_reference(self):
        initial = graph.patch([], [], {'version': 1, 'nodes': [*self.nodes, rule('compat', '2.3.7+')],
                                      'edges': [*self.edges, *links('compat')]})
        packet = graph.export_uses(graph.validate(*initial), initial[1], 'render')
        declaration = {'provider': product('ledger')['payload']['repository'], **rule('compat', '2.3.7+')['payload']}
        self.assertEqual(packet['version'], 2)
        self.assertEqual(packet['ranges'], [declaration])
        self.assertEqual(packet['uses'], [])
        raw = graph.compact(packet).encode()
        for version, match in [('2.3.8', True), ('2.3.6', False), ('nightly', None)]:
            with self.subTest(version=version):
                provider = release_packet(version)
                compared = graph.portfolio_impact(provider, [raw, raw])
                self.assertEqual(compared['consumerPackets'], 1)
                self.assertEqual(compared['matches'], [])
                comparison, = compared['comparisons']
                self.assertIs(comparison['inRange'], match)
                self.assertEqual(comparison['packetSha256'], graph.digest(raw))
                self.assertEqual(comparison['role'], 'uses-runtime')
                self.assertEqual(comparison['feature']['id'], 'render')
                selected = graph.imported(provider, graph.digest(provider), 'ledger', 'selected')
                imported = graph.patch(*initial, selected)
                self.assertEqual(report(*imported), [expected('2.3.7+', [], [candidate('selected', version, match)])])
                exact = graph.patch(*imported, {'version': 1, 'edges': [edge('uses-runtime', 'render', 'selected')]})
                exported = graph.export_uses(graph.validate(*exact), exact[1], 'render')
                self.assertEqual(exported['ranges'], [declaration])
                use, = exported['uses']
                self.assertEqual(use['capability'], graph.parse(provider)['capability'])
                exported_raw = graph.compact(exported).encode()
                found = graph.portfolio_impact(provider, [exported_raw])
                self.assertEqual(len(found['matches']), 1)
                self.assertIs(found['comparisons'][0]['inRange'], match)
                for other in (release_packet(version, provider='other'), release_packet(version, key='bulk')):
                    unrelated = graph.portfolio_impact(other, [exported_raw])
                    self.assertEqual(unrelated['matches'], [])
                    self.assertEqual(unrelated['comparisons'], [])
        for ranges in ([declaration, declaration], [{**declaration, 'range': '>=3,<3'}]):
            with self.subTest(ranges=ranges), self.assertRaises(ValueError):
                graph.portfolio_impact(release_packet('2.3.8'), [graph.compact({**packet, 'ranges': ranges}).encode()])

    @unittest.skipUnless(DOLT, 'pinned Dolt runtime required')
    def test_federation_combines_saved_dolt_references_with_git_candidates_without_installing(self):
        root = Path(self.enterContext(LongPathTemporaryDirectory(prefix='compat-'))).resolve()
        journal, ledger = root / 'journal', root / 'ledger'
        project = journal / 'projects/demo'

        def git(repo, *args):
            return subprocess.check_output(
                ['git', '-C', str(repo), '-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=' + str(root / 'empty-hooks'), *args],
                timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).decode().strip()

        def commit(repo):
            git(repo, 'add', '--all')
            git(repo, 'commit', '-qm', 'Synthetic compatibility fixture')
            return git(repo, 'rev-parse', 'HEAD')

        for repo in (journal, ledger):
            repo.mkdir()
            git(repo, 'init', '-q', '-b', 'projects/demo' if repo == journal else 'main')
        git(ledger, 'remote', 'add', 'origin', product('ledger')['payload']['repository'])
        mark(project, direct=True)
        commit(journal)
        self.enterContext(patch.object(dolt_runtime, 'binary', return_value=Path(DOLT)))
        store = ProjectStore(journal, 'demo')
        store.bootstrap()
        apply = import_module('dependency-graph').apply
        apply(store, {'version': 1, 'nodes': [*self.nodes, rule('compat', '2.3.7+')],
                      'edges': [*self.edges, *links('compat')]})
        original = store.stage('Record a supported range only')
        foreign = release_packet('2.3.8', provider='other')
        with self.assertRaisesRegex(ValueError, 'different repository'):
            apply(store, graph.imported(foreign, graph.digest(foreign), 'ledger', 'wrong-provider'), imported=True)
        apply(store, {'version': 1, 'nodes': [capability('v237', '2.3.7'), capability('v238', '2.3.8')],
                      'edges': [edge('belongs-to', 'v238', 'ledger'), edge('belongs-to', 'v237', 'ledger'),
                                edge('uses-runtime', 'render', 'v238'), edge('uses-runtime', 'render', 'v237')]})
        pinned = store.stage('Retain two references')
        store.write_pointer(pinned)
        self.assertEqual(report(*store.native.graph_snapshot(original)), [expected('2.3.7+', [], [])])

        snapshot = ledger / sources.SNAPSHOT
        snapshot.parent.mkdir(parents=True)
        snapshot.write_text(graph.compact({'version': 1, 'product': 'ledger',
                                           'nodes': [capability('v239', '2.3.9')],
                                           'edges': [edge('belongs-to', 'v239', 'ledger')]}), encoding='utf8')
        provider = commit(ledger)
        manifest = {'version': 1, 'project': 'demo', 'products': [
            {'id': 'ledger', 'commit': provider, 'mode': 'snapshot'}]}
        (project / sources.MANIFEST).write_text(graph.compact(manifest), encoding='utf8')
        revision = commit(journal)
        snapshot.write_bytes(b'unsaved changes')
        before = store.native.scope_position()
        cache = federation.local_store(journal, 'demo')
        generation = federation.build(journal, 'demo', revision, {'ledger': str(ledger)}, cache)['generation']
        cache.switch(generation, None, journal)
        full = cache.get(generation)['graph']
        result = federation.graph_request(journal, 'demo', ['graph-compatibility', 'billing'])
        matches = [candidate('v237', '2.3.7', True), candidate('v238', '2.3.8', True),
                   candidate('v239', '2.3.9', True)]
        self.assertEqual(result, {'generation': generation, 'product': 'billing',
                                  'compatibility': [expected('2.3.7+', ['v237', 'v238'], matches)]})
        cli = Path(federation.__file__).with_name('federated-graph.py')
        stdout = subprocess.check_output(
            [sys.executable, '-B', str(cli), '--journal', str(journal), 'compatibility', 'billing'],
            timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(graph.parse(stdout), result)
        provider_only = federation.graph_request(journal, 'demo', ['graph-compatibility', 'ledger'])
        self.assertEqual(provider_only['compatibility'], [])
        for args in ([], ['unknown'], ['render'], ['billing', 'ledger']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                federation.graph_request(journal, 'demo', ['graph-compatibility', *args])
        self.assertEqual(cache.current(), generation)
        self.assertEqual(full['origins']['nodes']['compat'][0]['revision'], pinned)
        self.assertEqual(full['origins']['nodes']['v239'][0]['revision'], provider)
        self.assertEqual(full['completions'], [])
        self.assertEqual(store.native.scope_position(), before)
        self.assertEqual(snapshot.read_bytes(), b'unsaved changes')

"""A plan's dependency projection must agree with its materialized graph."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_product_plan as fixture
from test_product_plan import edge, graph, node, product_plan


class ProjectedDependencies(unittest.TestCase):
    def setUp(self):
        self.plan = {
            'product': 'invoice', 'features': ['render'], 'requirements': ['format'],
            'models': [{'obligation': 'display', 'contract': 'knowledge/format.json'}],
            'impact': {'nodes': [], 'edges': [], 'removeEdges': []},
        }
        self.old = edge('uses-runtime', 'render', 'api-v1')
        self.new = edge('uses-runtime', 'render', 'api-v2')
        self.defines = edge('defines', 'format-rule', 'formatter')
        self.rows, self.edges = graph.patch([], [], {
            'version': 1,
            'nodes': [
                node('invoice', 'product', title='Invoice', repository='https://example.org/demo/billing'),
                node('render', 'feature', title='Render invoice', state='implemented'),
                node('share', 'feature', title='Share invoice', state='planned'),
                node('format-rule', 'requirement', entry='format'),
                node('other-rule', 'requirement', entry='other'),
                node('formatter', 'contract', title='Formatting', path='knowledge/format.json'),
                node('display', 'obligation', entry='display'),
                node('ledger', 'product', title='Ledger', repository='https://example.org/demo/ledger'),
                node('api-v1', 'capability', title='API', key='api', version='1', commit='a'*40, contract='1'*64),
                node('api-v2', 'capability', title='API', key='api', version='2', commit='b'*40, contract='2'*64),
            ],
            'edges': [
                edge('belongs-to', 'render', 'invoice'), edge('belongs-to', 'share', 'invoice'),
                edge('requires', 'share', 'render'), edge('specifies', 'format-rule', 'render'),
                edge('specifies', 'other-rule', 'render'), self.defines, edge('checked-by', 'formatter', 'display'),
                edge('belongs-to', 'api-v1', 'ledger'), edge('belongs-to', 'api-v2', 'ledger'),
                edge('supersedes', 'api-v2', 'api-v1'), self.old,
            ],
        })

    def scope(self):
        return product_plan._scope(self.plan, self.rows, self.edges)

    def test_rejects_projected_cycles_but_keeps_other_relations_independent(self):
        self.scope()
        edit = self.plan['impact']
        edit['edges'] = [edge('motivates', 'render', 'share')]
        self.scope()
        for proposed in (edge('requires', 'render', 'share'), edge('requires', 'render', 'render'),
                         edge('supersedes', 'api-v1', 'api-v2')):
            with self.subTest(proposed=proposed):
                edit['edges'] = [proposed]
                with self.assertRaisesRegex(ValueError, 'cycle'):
                    self.scope()
                with self.assertRaisesRegex(ValueError, 'cycle'):
                    graph.patch(self.rows, self.edges, {'version': 1, **edit})

    def test_federated_manifest_preserves_both_version_references(self):
        import test_federated_graph_sources as sources

        case = sources.FederatedGraphTest()
        self.addCleanup(case.doCleanups)
        case.setUp()
        app, provider = case.manifest['products']
        app['commit'] = case.snapshot('app', [case.feature], [
            edge('belongs-to', 'work', 'app'), case.cross])
        successor = node('api-next', 'capability', title='API', key='api', version='2',
                         commit='2'*40, contract='2'*64)
        provider['commit'] = case.snapshot('service', [case.cap, successor], [
            edge('belongs-to', 'api', 'service'), edge('belongs-to', 'api-next', 'service'),
            edge('supersedes', 'api-next', 'api')])
        # Two sources corroborating the same assertion are valid.
        merged = case.read(case.pin(case.manifest))
        self.assertEqual(merged['edges'].count(case.cross), 1)
        case.manifest['links'] = [edge('uses-runtime', 'work', 'api-next')]
        merged = case.read(case.pin(case.manifest))
        nodes = {node['id']: node for node in merged['nodes']}
        entry, = graph.compatibility_report(nodes, merged['edges'], 'app')
        self.assertEqual(entry['references'], ['api', 'api-next'])
        self.assertIsNone(entry['range'])
        self.assertCountEqual([item['id'] for item in entry['candidates']], ['api', 'api-next'])
        self.assertTrue(all(item['inRange'] is None for item in entry['candidates']))
        self.assertIn(case.cross, case.read()['edges'])

    def test_projected_owners_are_unique_and_replacement_cannot_cross_products(self):
        edit = self.plan['impact']
        edit['edges'] = [self.new, edge('belongs-to', 'api-v2', 'invoice')]
        with self.assertRaisesRegex(ValueError, 'one owning product'):
            self.scope()
        edit['removeEdges'] = [edge('belongs-to', 'api-v2', 'ledger')]
        with self.assertRaisesRegex(ValueError, 'previous product'):
            self.scope()

    def test_projected_range_has_one_consumer_and_one_provider_before_materialization(self):
        edit = self.plan['impact']
        edit['nodes'] = [{'id': 'new-range', 'kind': 'compatibility'}]
        links = [edge('allows', 'render', 'new-range'), edge('from-provider', 'new-range', 'ledger')]
        for edges in ([], links[:1], links[1:], [*links, edge('from-provider', 'new-range', 'invoice')],
                      [*links, edge('allows', 'share', 'new-range')]):
            edit['edges'] = edges
            with self.subTest(edges=edges), self.assertRaisesRegex(ValueError, 'one consumer'):
                self.scope()
        edit['edges'] = links
        self.scope()

    def test_provider_plan_includes_ranges_that_did_not_match_the_previous_release(self):
        self.plan['impact'] = {
            'nodes': [{'id': 'next', 'kind': 'capability'}],
            'edges': [edge('belongs-to', 'next', 'invoice'), edge('provides', 'render', 'next'),
                      edge('supersedes', 'next', 'prior')], 'removeEdges': []}
        def scope(expression):
            rows, edges = graph.patch(self.rows, self.edges, {'version': 1, 'nodes': [
                node('prior', 'capability', title='Prior', key='out', version='2', commit='c'*40, contract='3'*64),
                node('reader', 'feature', title='Reads output', state='planned'),
                node('limit', 'compatibility', role='uses-runtime', key='out', range=expression)],
                'edges': [edge('belongs-to', 'reader', 'ledger'), edge('belongs-to', 'prior', 'invoice'),
                          edge('provides', 'render', 'prior'), edge('allows', 'reader', 'limit'),
                          edge('from-provider', 'limit', 'invoice')]})
            return product_plan._scope(self.plan, rows, edges)
        self.assertNotEqual(scope('3+'), scope('4+'))

    def test_only_the_final_projection_is_checked(self):
        self.plan['impact'].update(
            nodes=[{'id': 'preview', 'kind': 'feature'}],
            edges=[edge('belongs-to', 'preview', 'invoice'), edge('requires', 'render', 'preview'),
                   edge('requires', 'preview', 'share')])
        with self.assertRaisesRegex(ValueError, 'Required feature cycle'):
            self.scope()
        self.plan['impact']['removeEdges'] = [edge('requires', 'share', 'render')]
        self.scope()

    def test_references_coexist_but_reviewed_replacement_still_needs_evidence(self):
        self.plan['impact']['edges'] = [self.new]
        self.scope()
        graph.validate(self.rows, [*self.edges, self.new])
        self.plan['impact']['removeEdges'] = [self.old]
        self.scope()
        with self.assertRaisesRegex(ValueError, 'requires a passed receipt'):
            graph.patch(self.rows, self.edges, {'version': 1, **self.plan['impact']})

    def test_other_roles_consumers_providers_and_keys_have_independent_pins(self):
        self.rows, self.edges = graph.patch(self.rows, self.edges, {
            'version': 1,
            'nodes': [
                node('alt', 'capability', title='Alternative', key='api', version='2', commit='c'*40, contract='3'*64),
                node('pdf', 'capability', title='PDF', key='pdf', version='2', commit='d'*40, contract='4'*64),
            ],
            'edges': [
                edge('belongs-to', 'alt', 'invoice'), edge('belongs-to', 'pdf', 'ledger'),
                edge('uses-test', 'render', 'api-v2'), edge('uses-runtime', 'share', 'api-v2'),
                edge('uses-runtime', 'render', 'alt'), edge('uses-runtime', 'render', 'pdf'),
            ],
        })
        baseline = self.scope()
        self.assertIsInstance(baseline, tuple)
        for link in self.edges:
            if link['relation'].startswith('uses-'):
                with self.subTest(link=link):
                    remaining = [item for item in self.edges if item != link]
                    self.assertNotEqual(product_plan._scope(self.plan, self.rows, remaining), baseline)

    def test_unselected_requirement_cannot_supply_the_contract(self):
        self.edges.remove(self.defines)
        self.edges.append(edge('defines', 'other-rule', 'formatter'))
        with self.assertRaisesRegex(ValueError, 'link the approved observable'):
            self.scope()
        self.plan['impact']['edges'] = [self.defines]
        self.scope()

    def test_split_plan_must_match_the_obligation_in_the_lean_topology(self):
        self.plan['requirements'].append('other')
        self.plan['architecture'] = {'topology': {
            'nodes': [{'id': 'other-input', 'kind': 'requirement', 'entry': 'other'}],
            'judgments': [{'node': 'other-input', 'obligation': 'display'}],
        }}
        with self.assertRaisesRegex(ValueError, 'link the approved observable'):
            self.scope()
        self.plan['impact']['edges'] = [edge('defines', 'other-rule', 'formatter')]
        self.scope()

    def test_approved_contract_not_just_any_premise_must_have_a_path(self):
        case = fixture.ProductPlanTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.requirements['entries'].append({
            'id': 'second-premise', 'kind': 'requirement', 'document': 'knowledge/requirement.md'})
        case.requirements['entries'][1]['dependsOn'].append('second-premise')
        case.journal('knowledge/requirements.json', json.dumps(case.requirements))
        case.git('add', 'projects/demo/knowledge/requirements.json')
        case.git('commit', '-m', 'Add second premise')
        case.plan['requirements'].append('second-premise')
        case.plan_path.write_text(json.dumps(case.plan), encoding='utf-8')
        case.rows.append(graph.node_row(node('second', 'requirement', entry='second-premise')))
        original = edge('defines', 'counter-requirement', 'counter-contract')
        case.edges.remove(original)
        case.edges.extend([edge('specifies', 'second', 'counter-core'), edge('defines', 'second', 'counter-contract')])

        def prepare():
            return product_plan.prepare_verification(case.repo, 'demo', case.store, case.plan,
                                                     case.rows, case.edges, fixture.BASE)

        with self.assertRaisesRegex(ValueError, 'approved contract requirement'):
            prepare()
        case.edges.append(original)
        prepare()

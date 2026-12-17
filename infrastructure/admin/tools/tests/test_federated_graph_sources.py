from pathlib import Path
import json, subprocess, sys, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import dependency_graph as graph
import federated_graph_sources as sources


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


def edge(relation, source, target):
    return {'relation': relation, 'source_id': source, 'target_id': target}


class FederatedGraphTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = self.root / 'journal'
        self.repos = {key: self.root / key for key in ('app', 'service')}
        for repo in (self.journal, *self.repos.values()):
            repo.mkdir()
            self.git(repo, 'init', '-q')
            self.git(repo, 'config', 'user.name', 'Graph fixture')
            self.git(repo, 'config', 'user.email', 'fixture@example.invalid')
        for product, repo in self.repos.items():
            self.git(repo, 'remote', 'add', 'origin', 'https://example.org/test/'+product)
        self.shared = [node(p, 'product', title=p, repository='https://example.org/test/'+p) for p in self.repos]
        self.feature = node('work', 'feature', title='Active', state='implemented')
        self.cap = node('api', 'capability', title='API', key='api', version='1', commit='1'*40, contract='1'*64)
        self.cross = edge('uses-runtime', 'work', 'api')
        self.app = self.snapshot('app', [self.feature], [edge('belongs-to', 'work', 'app')])
        self.service = self.snapshot('service', [self.cap], [edge('belongs-to', 'api', 'service')])
        self.manifest = {'version': 1, 'project': 'demo', 'products': [
            {'id': 'app', 'commit': self.app, 'mode': 'snapshot'},
            {'id': 'service', 'commit': self.service, 'mode': 'snapshot'}], 'links': [self.cross]}
        self.rev = self.pin(self.manifest)

    def git(self, repo, *args):
        return subprocess.check_output(['git', '-C', str(repo), '-c', 'commit.gpgsign=false',
                                        '-c', 'core.hooksPath='+str(self.root/'empty-hooks'), *args]).decode().strip()

    def put(self, repo, path, doc):
        out = repo/path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc), encoding='utf8')

    def commit(self, repo):
        self.git(repo, 'add', '--all')
        self.git(repo, 'commit', '-qm', 'fixture')
        return self.git(repo, 'rev-parse', 'HEAD')

    def snapshot(self, product, nodes, edges):
        self.put(self.repos[product], sources.SNAPSHOT, {'version': 1, 'product': product, 'nodes': nodes, 'edges': edges})
        return self.commit(self.repos[product])

    def pin(self, data):
        self.put(self.journal, 'projects/demo/'+sources.MANIFEST, data)
        return self.commit(self.journal)

    def read(self, revision=None, data=None, bindings=None, journal_edges=()):
        stored = {n['id']: n for n in self.shared}
        # These tests exercise immutable Git objects and source reconciliation. Native Dolt is exercised separately.
        with patch.object(sources, '_journal_snapshot', return_value=('0'*32, stored, list(journal_edges))):
            return sources.load_sources(self.journal, 'demo', revision or self.rev, data,
                                        self.repos if bindings is None else bindings)

    def workflow(self):
        return sources.workflow_rows(self.journal,'demo',self.rev,'0'*32,
                                     [graph.node_row(n) for n in self.shared],[])

    def test_workflow_scope_reads_pinned_product_despite_dirty_snapshot(self):
        from product_baselines import scope
        self.put(self.root,'local/graph-bindings/demo.json',{k:str(v) for k,v in self.repos.items()})
        self.put(self.repos['app'], sources.SNAPSHOT, {'version':999})
        rows,edges = self.workflow()
        self.assertIn(('uses-runtime','work','api'),scope(graph.validate(rows,edges),edges,'app')[2])

    def test_workflow_cannot_silently_drop_missing_checkout(self):
        with self.assertRaisesRegex(ValueError,'Restore graph bindings'):
            self.workflow()

    def test_exact_objects_cross_links_and_changes(self):
        first = self.read()
        origin = first['origins']['nodes']['work'][0]
        self.assertEqual(self.app, origin['revision'])
        self.assertEqual('snapshot', origin['kind'])
        from federated_graph_structure import structure, structure_path
        topology = structure(first)
        witness = structure_path(topology, 'work', 'api')
        self.assertEqual([node['id'] for node in witness['nodes']],
                         ['work', '@source/product/app', '@project/demo', '@source/product/service', 'api'])
        self.assertEqual(witness['edges'][0]['origins'], [origin])
        links = [e for e in first['origins']['edges'] if e['relation']=='uses-runtime']
        self.assertEqual('manifest', links[0]['origins'][0]['kind'])
        self.assertEqual(self.rev, links[0]['origins'][0]['revision'])
        self.put(self.repos['app'], sources.SNAPSHOT, {'version': 999})
        self.assertEqual(first, self.read())
        self.assertNotIn(str(self.root), json.dumps(first))
        self.manifest['products'][0]['commit'] = self.snapshot('app', [{**self.feature, 'payload': {'title': 'New', 'state': 'retired'}}],
                                                               [edge('belongs-to', 'work', 'app')])
        new = self.pin(self.manifest)
        self.assertEqual('New', next(n['payload']['title'] for n in self.read(new)['nodes'] if n['id']=='work'))
        self.assertEqual(first, self.read(self.rev))

    def journal_index(self):
        self.put(self.journal, 'projects/demo/chats/check/report.json', {'result': 'readback'})
        source = {'path': 'chats/check/report.json',
                  'sha256': graph.digest((self.journal / 'projects/demo/chats/check/report.json').read_bytes())}
        return {'version': 1, 'project': 'demo', 'nodes': [
                    dict(id='demo', kind='project', title='Shared', source=source),
                    dict(id='check', kind='verification-chat', title='Review', source=source),
                    dict(id='work', kind='proposal', title='Possible issue', source=source)],
                'edges': [dict(source='demo', relation='contains', target='check'),
                          dict(source='check', relation='contains', target='work'),
                          dict(source='work', relation='references', target='@graph/work')]}

    def save_index(self, doc):
        self.put(self.journal, 'projects/demo/index/journal-graph.json', doc)
        return self.commit(self.journal)

    def saved_journal(self):
        from federated_graph import local_store
        from federated_graph_view import build_view
        doc = self.journal_index()
        doc['nodes'][2]['kind'] = 'evidence'
        rev = self.save_index(doc)
        full = self.read(rev)
        store = local_store(self.journal, 'demo')
        saved = dict(project='demo', version=1, journalCommit=rev, graph=full, view=build_view(full))
        gen = store.put(saved)
        store.switch(gen, None, self.journal)
        return rev, full, store, gen

    def test_journal_export_identity(self):
        from federated_graph import query
        rev, full, store, gen = self.saved_journal()
        from federated_graph import SavedSnapshot
        export = self.root / (gen + '.json')
        export.write_bytes(store._file(gen).read_bytes())
        snapshot = SavedSnapshot(export, 'demo')
        self.assertEqual(query(snapshot, 'path', None, node='@journal/check', target='api'),
                         query(store, 'path', gen, node='@journal/check', target='api'))
        with self.assertRaisesRegex(ValueError, 'another project'):
            SavedSnapshot(export, 'other')
        with self.assertRaisesRegex(ValueError, 'generation'):
            snapshot.get('0'*64)
        export.write_bytes(export.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            SavedSnapshot(export, 'demo')

    def test_journal_origin(self):
        from federated_graph import query
        rev, full, store, gen = self.saved_journal()
        self.assertEqual(query(store, 'origin', gen, node='work')['node']['kind'], 'feature')
        lookup = query(store, 'origin', gen, node='@journal/work')
        self.assertEqual(lookup['node']['kind'], 'evidence')
        self.assertEqual(lookup['origins'][0]['revision'], rev)
        self.assertEqual(query(store, 'show', gen)['journalGraph'], full['journalGraph'])
        self.assertEqual(query(store, 'origin', gen, node='check')['node']['id'], '@journal/check')

    def test_journal_prompt_prefix(self):
        from chat_activity import prompt_context, JOURNAL_PREFIX
        self.saved_journal()
        with patch('chat_activity.observe'):
            automatic = prompt_context(self.journal, 'demo', {}, '@journal/check')
            self.assertTrue(automatic.startswith(JOURNAL_PREFIX))

    def test_journal_context_without_product(self):
        from chat_activity import graph_context
        self.saved_journal()
        data = graph_context(self.journal, 'demo', ['graph-context','@journal/check'])
        self.assertEqual(data['targets'], ['@journal/work'])
        self.assertNotIn('pinnedProductCommit', data)
        with self.assertRaisesRegex(ValueError, 'selected product'):
            graph_context(self.journal, 'demo', ['graph-context','@journal/check'], product='app')

    def test_journal_saved_readback(self):
        from chat_activity import journal_readback
        rev, full, store, gen = self.saved_journal()
        args = ['graph-result','@journal/check',rev,'@journal/work']
        value = journal_readback(self.journal, 'demo', args)
        self.assertEqual(value['persistence'], 'saved')
        self.assertEqual(value['scope'], 'journal')

    def test_journal_rejects_mismatched_result(self):
        from chat_activity import journal_readback
        rev, full, store, gen = self.saved_journal()
        args = ['graph-result','@journal/check',rev,'@journal/work']
        for i, wrong in [(1,'@journal/demo'), (2,'0'*40), (3,'@journal/demo')]:
            with self.assertRaises(ValueError):
                journal_readback(self.journal, 'demo', [*args[:i],wrong,*args[i+1:]])

    def test_upgrade_preserves_journal_integration(self):
        from upgrade_rehearsal import _compare
        rev = self.rev
        newer = dict(head=rev, checked={}, journalIntegrated=True)
        old = dict(newer,journalIntegrated=False)
        _compare(old, newer, old, {}, {})
        with self.assertRaisesRegex(ValueError, 'integration'):
            _compare(newer, old, newer, {}, {})

    def test_journal_readback_rejects_newer_commit(self):
        from chat_activity import journal_readback
        rev, full, store, gen = self.saved_journal()
        args = ['graph-result','@journal/check',rev,'@journal/work']
        self.put(self.journal, 'projects/demo/chats/check/report.json', {'result': 'changed'})
        self.commit(self.journal)
        with self.assertRaisesRegex(ValueError, 'revision'):
            journal_readback(self.journal, 'demo', args)

    def test_journal_index_preserves_product_graph(self):
        original = self.read()
        self.assertNotIn('journalGraph', original)
        revision = self.save_index(self.journal_index())
        full = self.read(revision)
        self.assertEqual(original['nodes'], full['nodes'])
        self.assertEqual(original['edges'], full['edges'])
        index = full['journalGraph']
        self.assertEqual(index['issues'], [])

    def test_navigation_route_and_source(self):
        from federated_graph_structure import structure, structure_path
        revision = self.save_index(self.journal_index())
        full = self.read(revision)
        topology = structure(full)
        self.assertEqual(topology['journalNodeCount'], 3)
        self.assertEqual(topology['journalEdgeCount'], 3)
        route = structure_path(topology, '@journal/check', 'work')
        self.assertEqual([n['id'] for n in route['nodes']], ['@journal/check', '@journal/work', 'work'])
        self.assertEqual([e['relation'] for e in route['edges']], ['contains', 'references'])
        self.assertEqual([n['kind'] for n in route['nodes']], ['verification-chat', 'proposal', 'feature'])
        self.assertEqual(route['nodes'][0]['sourceStatus'], 'verified')
        self.assertEqual(route['nodes'][0]['sourceBlob'], self.git(
            self.journal, 'rev-parse', revision + ':projects/demo/chats/check/report.json'))
        origin, = route['edges'][0]['origins']
        self.assertEqual(origin, {'owner': 'journal:demo', 'kind': 'journal-index', 'revision': revision,
                                  'path': 'projects/demo/index/journal-graph.json',
                                  'blob': self.git(self.journal, 'rev-parse', revision + ':projects/demo/index/journal-graph.json')})
        self.assertEqual(structure_path(topology, 'work', '@journal/check')['edges'][0]['direction'], 'reverse')

    def test_runtime_navigation_follows_directed_links(self):
        from federated_graph_structure import structure, structure_path
        from federated_graph_view import path
        revision = self.save_index(self.journal_index())
        full = self.read(revision)
        topology = structure(full)
        route = structure_path(topology, '@journal/check', 'work')
        origin, = route['edges'][0]['origins']
        nav = path(full, '@journal/check', 'api')
        self.assertEqual([e['relation'] for e in nav['edges']], ['contains','references','uses-runtime'])
        self.assertEqual(nav['origins']['nodes']['@journal/work'], [origin])
        self.assertFalse(path(full, '@journal/work', 'work', ['requires'])['reachable'])
        self.assertFalse(path(full, 'work', '@journal/work')['reachable'])
        self.assertTrue(path(full, 'work', 'api', ['uses-runtime'])['reachable'])

    def test_navigation_pins_survive_drafts_and_new_commits(self):
        original = self.read()
        revision = self.save_index(self.journal_index())
        full = self.read(revision)
        self.put(self.journal, 'projects/demo/chats/check/report.json', {'result': 'newer draft'})
        self.assertEqual(full, self.read(revision))
        moved = self.read(self.commit(self.journal))
        self.assertEqual({n['sourceStatus'] for n in moved['journalGraph']['nodes']}, {'stale'})
        self.assertEqual(len(moved['journalGraph']['issues']), 3)
        self.assertEqual(full, self.read(revision))
        self.assertEqual(original, self.read())

    def test_journal_unresolved_references_are_not_claims(self):
        from federated_graph_structure import structure
        doc = self.journal_index()
        doc['nodes'][1]['source'] = {'path': 'knowledge/absent.md', 'sha256': '0' * 64}
        doc['edges'][2]['target'] = '@graph/absent'
        full = self.read(self.save_index(doc))
        index = full['journalGraph']
        self.assertEqual(len(index['edges']), 2)
        self.assertEqual(len(index['issues']), 2)
        self.assertFalse(any(e['target_id'] == 'absent' for e in structure(full)['edges']))
        self.assertEqual(next(n for n in index['nodes'] if n['id'] == '@journal/check')['sourceStatus'], 'missing')
        self.assertIn('@graph/absent', graph.compact(index['issues']))

    def test_journal_index_rejects_ambiguous_or_foreign_claims(self):
        for invalid in ('project', 'duplicate', 'escape', 'cycle', 'collision', 'relation'):
            with self.subTest(invalid=invalid):
                doc = self.journal_index()
                if invalid == 'project':
                    doc['project'] = 'other'
                elif invalid == 'duplicate':
                    doc['nodes'].append(doc['nodes'][1])
                elif invalid == 'escape':
                    doc['nodes'][0]['source']['path'] = '../neighbor/report.json'
                elif invalid == 'cycle':
                    doc['edges'].extend([dict(source='check', relation='requires', target='work'),
                                         dict(source='work', relation='requires', target='check')])
                elif invalid == 'collision':
                    doc['nodes'][1]['id'] = '@source/journal/demo'
                else:
                    doc['edges'][1]['relation'] = 'recorded-in'
                revision = self.save_index(doc)
                with self.assertRaises(ValueError):
                    self.read(revision)

    def test_agpk_product_snapshot_uses_only_its_own_current_policy(self):
        from federated_graph_view import path

        product = 'architecture-toolkit'
        repository = 'https://github.com/Vhodnoylogin/architecture-graph-proof-kit.git'
        checkout = self.root / product
        checkout.mkdir()
        self.git(checkout, 'init', '-q')
        self.git(checkout, 'config', 'user.name', 'Architecture fixture')
        self.git(checkout, 'config', 'user.email', 'fixture@example.invalid')
        self.git(checkout, 'remote', 'add', 'origin', repository)
        source = Path(__file__).resolve().parents[4]
        self.put(checkout, sources.SNAPSHOT, graph.parse((source / sources.SNAPSHOT).read_bytes()))
        fragments = sorted((source / sources.FRAGMENTS).glob('*.json'))
        for fragment in fragments:
            self.put(checkout, f'{sources.FRAGMENTS}/{fragment.name}', graph.parse(fragment.read_bytes()))
        revision = self.commit(checkout)

        self.repos[product] = checkout
        local = 'fixture-environment-policy'
        self.shared.extend([node(product, 'product', title='AGPK', repository=repository),
                            node(local, 'feature', title='Environment policy', state='implemented')])
        self.manifest['products'].append({'id': product, 'commit': revision, 'mode': 'snapshot'})
        integration = 'project-integration-interface'
        self.manifest['links'].append(edge('requires', local, integration))
        generation = self.read(self.pin(self.manifest), journal_edges=[edge('belongs-to', local, 'app')])

        pins = {entry['id']: entry for entry in generation['sources']['products']}
        self.assertEqual(len(fragments), pins[product]['fragments'])
        origins = generation['origins']['nodes']
        self.assertEqual({'snapshot', 'fragment'}, {origin['kind'] for origin in origins['worker-source-slices']})
        self.assertEqual(['journal'], [origin['kind'] for origin in origins[local]])
        self.assertTrue(any(origin['kind'] == 'snapshot' and origin['revision'] == revision
                            for origin in origins[integration]))
        self.assertTrue(all(origin['owner'] == product for origin in origins[integration]))
        self.assertTrue(path(generation, local, integration, ['requires'])['reachable'])
        self.assertFalse(path(generation, integration, local, ['requires'])['reachable'])
        proof = 'agpk-requirements-approval'
        self.assertTrue(path(generation, 'tested-product-delivery', proof, ['requires'])['reachable'])
        for feature in ('local-git-checkpoints', 'remote-journal-checkpoints', 'dependency-compatibility'):
            self.assertFalse(path(generation, feature, proof, ['requires'])['reachable'])
        self.assertTrue(path(generation, 'remote-journal-checkpoints', 'pinned-journal-recovery',
                             ['requires'])['reachable'])
        self.assertTrue(path(generation, 'dependency-compatibility', 'product-architecture-graph',
                             ['requires'])['reachable'])
        self.assertFalse(path(generation, 'advisory-client-workflow', proof, ['requires'])['reachable'])

    def test_missing_pin_links_and_noncanonical_mode(self):
        for field, value, msg in [('commit', 'HEAD', 'commit'), ('mode', 'fragments', 'disagree')]:
            entry = self.manifest['products'][0]
            old = entry[field]; entry[field] = value
            with self.assertRaisesRegex(ValueError, msg): self.read(self.pin(self.manifest))
            entry[field] = old
        self.manifest['links'] = [edge('uses-runtime', 'work', 'absent')]
        with self.assertRaisesRegex(ValueError, 'endpoint'): self.read(self.pin(self.manifest))
        self.manifest['links'] = [edge('belongs-to', 'work', 'service')]
        with self.assertRaisesRegex(ValueError, 'ownership'): self.read(self.pin(self.manifest))
        with self.assertRaisesRegex(ValueError, 'roster'): self.read(bindings={'service': self.repos['service']})

    def test_foreign_node_payload_or_edge_is_rejected(self):
        for which in ('owner', 'duplicate', 'conflict', 'foreign edge'):
            with self.subTest(which=which):
                self.shared = self.shared[:2]
                nodes = [self.feature]
                edges = [edge('belongs-to', 'work', 'app')]
                if which=='owner':
                    edges = [edge('belongs-to', 'work', 'service')]
                elif which=='duplicate':
                    nodes.append(self.feature)
                elif which=='conflict':
                    self.shared.append(node('work', 'feature', title='Foreign', state='retired'))
                else:
                    edges.append(edge('uses-runtime', 'foreign', 'api'))
                self.put(self.repos['app'], 'marker.json', which)
                self.manifest['products'][0]['commit'] = self.snapshot('app', nodes, edges)
                with self.assertRaisesRegex(ValueError, 'owner|source|Conflicting'):
                    self.read(self.pin(self.manifest))

    def test_legacy_claims_do_not_reintroduce_removed_or_historical_edges(self):
        repo=self.repos['app']
        (repo/sources.SNAPSHOT).unlink()
        removed=edge('requires', 'work', 'past')
        doc={'version': 1, 'id': 'past-plan', 'product': 'app', 'base': self.app, 'features': ['work'], 'requirements': [],
             'obligations': [], 'graph': {'nodes': [{'id': 'app', 'kind': 'product'}, {'id': 'work', 'kind': 'feature'}, {'id': 'past', 'kind': 'feature'}],
             'edges': [removed], 'removeEdges': []}, 'implementationPaths': ['main.py']}
        self.put(repo, sources.FRAGMENTS+'/past-plan.json', doc)
        self.manifest['products'][0].update(mode='fragments', commit=self.commit(repo))
        self.manifest['links']=[]
        collected=self.read(self.pin(self.manifest))
        self.assertNotIn(removed, collected['edges'])
        self.assertNotIn('past', collected['origins']['nodes'])
        self.assertEqual(doc, collected['origins']['fragments'][0]['document'])
        from federated_graph_structure import structure
        self.assertNotIn('past', {row['id'] for row in structure(collected)['nodes']})
        doc['version']=4
        self.put(repo, sources.FRAGMENTS+'/past-plan.json', doc)
        self.manifest['products'][0]['commit']=self.commit(repo)
        with self.assertRaisesRegex(ValueError, 'fragment version'):
            self.read(self.pin(self.manifest))

    def test_manifest_identity_and_canonical_shape(self):
        with self.assertRaisesRegex(ValueError, 'differs'): self.read(data={})
        self.put(self.repos['service'], sources.SNAPSHOT, {'version': 8, 'product': 'service', 'nodes': [], 'edges': []})
        self.manifest['products'][1]['commit']=self.commit(self.repos['service'])
        with self.assertRaisesRegex(ValueError, 'version'):
            self.read(self.pin(self.manifest))

    def test_delegated_source_can_change_payload_and_retire_only_reviewed_assertions(self):
        legacy = node('work', 'feature', title='Archived journal copy', state='declared')
        belongs = edge('belongs-to', 'work', 'app')
        dependency = edge('requires', 'work', 'other')
        self.shared.extend([legacy, node('other', 'feature', title='Other', state='planned')])
        journal_edges = [belongs, dependency, edge('belongs-to', 'other', 'app')]
        app_pin = self.manifest['products'][0]
        app_pin['delegation'] = {
            'nodes': [{'id': 'work', 'sha256': sources.assertion_digest(legacy)}],
            'edges': [dict(e, sha256=sources.assertion_digest(e)) for e in (belongs,dependency)]}
        migrated = self.pin(self.manifest)
        out = self.read(migrated, journal_edges=journal_edges)
        self.assertEqual(self.feature, next(n for n in out['nodes'] if n['id']=='work'))
        self.assertNotIn(dependency, out['edges'])
        self.assertIn(self.cross, out['edges'])
        self.assertEqual('snapshot', out['origins']['nodes']['work'][0]['kind'])
        self.shared[-2]['payload']['title'] = 'Unreviewed drift'
        with self.assertRaisesRegex(ValueError, 'baseline'):
            self.read(migrated, journal_edges=journal_edges)
        self.shared[-2]['payload']['title'] = 'Archived journal copy'
        app_pin['commit'] = self.snapshot('app', [], [])
        invalid = self.pin(self.manifest)
        with self.assertRaisesRegex(ValueError, 'endpoint'):
            self.read(invalid, journal_edges=journal_edges)
        self.manifest['links'] = []
        retired = self.pin(self.manifest)
        after = self.read(retired, journal_edges=journal_edges)
        self.assertNotIn('work', after['origins']['nodes'])
        self.assertEqual('retired',after['origins']['delegatedJournalNodes']['work']['state'])
        self.assertEqual(out, self.read(migrated, journal_edges=journal_edges))
        self.shared.append(node('seen', 'observation', title='Evidence', artifact='7'*64, locator='demo', commit='2'*40))
        with self.assertRaisesRegex(ValueError, 'endpoint|historical'):
            self.read(retired, journal_edges=journal_edges+[edge('observed-on','seen','work')])

    def test_delegation_cannot_rewrite_capability_identity_or_use_pin(self):
        belongs = edge('belongs-to','api','service')
        self.shared.extend([self.feature,self.cap])
        journal_edges = [edge('belongs-to','work','app'), belongs, self.cross]
        app, service = self.manifest['products']
        app['delegation']={'nodes':[{'id':'work','sha256':sources.assertion_digest(self.feature)}],
                           'edges':[dict(self.cross,sha256=sources.assertion_digest(self.cross))]}
        with self.assertRaisesRegex(ValueError,'protected pin'):
            self.read(self.pin(self.manifest),journal_edges=journal_edges)
        del app['delegation']
        service['delegation']={'nodes':[{'id':'api','sha256':sources.assertion_digest(self.cap)}], 'edges':[]}
        mutated={**self.cap, 'payload':{**self.cap['payload'],'version':'2'}}
        service['commit']=self.snapshot('service',[mutated],[belongs])
        with self.assertRaisesRegex(ValueError,'new capability ID'):
            self.read(self.pin(self.manifest),journal_edges=journal_edges)
        app['delegation']={'nodes':[{'id':'api','sha256':sources.assertion_digest(self.cap)}], 'edges':[]}
        with self.assertRaisesRegex(ValueError,'baseline or owner'):
            self.read(self.pin(self.manifest),journal_edges=journal_edges)

    def test_product_identity_cannot_be_substituted_at_a_shared_commit(self):
        self.git(self.repos['app'],'remote','set-url','origin','https://example.org/another/app')
        with self.assertRaisesRegex(ValueError,'origin differs'):
            self.read()

    def test_preparing_first_snapshot_is_read_only_and_distinguishes_an_implementation_pin(self):
        repo = self.repos['app']
        (repo/sources.SNAPSHOT).unlink()
        self.put(repo, 'code.json', {'value': 1})
        code_revision = self.commit(repo)
        implementation_tree = self.git(repo,'rev-parse','HEAD^{tree}')
        journal_nodes = [*self.shared,self.feature,self.cap]
        rows = [edge('belongs-to','work','app'), edge('belongs-to','api','service'), self.cross]
        values = {n['id']:n for n in journal_nodes}
        with patch.object(sources,'_journal_snapshot',return_value=('0'*32,values,rows)):
            packet = sources.prepare_product_snapshot(self.journal,'demo',self.rev,'app',repo,code_revision)
        self.assertEqual([self.feature],packet['snapshot']['nodes'])
        self.assertEqual([rows[0]],packet['snapshot']['edges'])
        self.assertEqual(implementation_tree,packet['basis']['productTree'])
        self.assertEqual('', self.git(repo,'status','--porcelain'))
        self.assertEqual(code_revision,self.git(repo,'rev-parse','HEAD'))
        self.put(repo,sources.SNAPSHOT,packet['snapshot'])
        graph_revision = self.commit(repo)
        entry = self.manifest['products'][0]
        entry.update(commit=graph_revision,implementationCommit=code_revision,delegation=packet['delegation'])
        self.manifest['links']=[]
        self.shared=journal_nodes
        result=self.read(self.pin(self.manifest),journal_edges=rows)
        self.assertIn(self.cross,result['edges'])
        self.assertEqual(code_revision,result['sources']['products'][0]['implementationCommit'])
        self.put(repo,'code.json',{'value':2})
        entry['commit']=self.commit(repo)
        with self.assertRaisesRegex(ValueError,'changes implementation'):
            self.read(self.pin(self.manifest),journal_edges=rows)

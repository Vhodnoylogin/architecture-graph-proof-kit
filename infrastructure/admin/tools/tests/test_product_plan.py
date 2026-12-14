"""Product planning requires a pinned model, a meaningful negative probe and stable inputs."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))

import dependency_graph as graph
import package_runtime
from product_development import edge
import product_plan


BASE = '0' * 40
DOLT = '1' * 32


class Native:
    def __init__(self, rows, edges):
        self.rows = rows
        self.edges = edges
        decision = {'id': 71, 'status': 'accepted', 'text': 'Approved counter cannot wrap', 'supersededBy': None}
        event = {'id': 90, 'decisionId': 71, 'statusFrom': '', 'statusTo': 'accepted', 'replacementId': None}
        self.saved = {'decisions': [decision], 'decision_events': [event]}
        self.working = self.saved

    def graph_snapshot(self, revision):
        if revision != DOLT:
            raise ValueError('Expected original native pin')
        return self.rows, self.edges

    def snapshot(self, revision):
        if revision != DOLT:
            raise ValueError('Expected original native pin')
        return self.saved

    def working_snapshot(self):
        return self.working


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


class ProductPlanTests(unittest.TestCase):
    def git(self, *args, repo=None):
        return subprocess.run(['git', '-C', str(repo or self.repo), *args],
                              capture_output=True, check=True).stdout.decode().strip()

    def file(self, name, data):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def journal(self, name, data):
        return self.file('projects/demo/' + name, data)

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name).resolve() / 'journal'
        self.repo.mkdir()
        self.git('init', '--initial-branch=projects/demo')
        self.git('config', 'core.autocrlf', 'false')
        self.git('config', 'user.name', 'Plan Test')
        self.git('config', 'user.email', 'test@example.invalid')
        for filename in product_plan.VERIFIER_FILES:
            name = 'infrastructure/deploy/tools/' + filename
            self.file(name, (REPO / name).read_bytes())
        for filename in ('requirements_graph.py', 'knowledge_freshness.py', 'decision_store.py'):
            name = 'infrastructure/admin/tools/' + filename
            self.file(name, (REPO / name).read_bytes())
        self.journal('index/dolt-head.json', json.dumps({'version': 1, 'commit': DOLT}))
        self.journal('knowledge/requirement.md', 'The resulting integer must be nonnegative.')
        self.journal('tools/reviewed_input.py', 'minimum = 0\n')
        self.file('AI.md', 'Shared approved guidance for the counter example.\n')
        self.requirements = {'version': 1, 'entries': [
            {'id': 'nonnegative', 'kind': 'requirement', 'document': 'knowledge/requirement.md',
             'sources': ['projects/demo/tools/reviewed_input.py', 'AI.md']},
            {'id': 'counter-obligation', 'kind': 'obligation', 'document': 'knowledge/requirement.md',
             'dependsOn': ['nonnegative']},
        ]}
        self.journal('knowledge/requirements.json', json.dumps(self.requirements))
        self.contract = {
            'version': 1, 'requirement': 'nonnegative', 'obligation': 'counter-obligation',
            'observable': 'Counter after increment', 'assumptions': '(declare-const x Int)',
            'approved': '(>= x 0)', 'witness': '(= x 1)',
            'entrypoints': [{'repository': 'https://github.com/test/counter', 'locator': 'counter.py:increment'}],
        }
        self.journal('knowledge/counter.json', json.dumps(self.contract))
        self.git('add', '.')
        self.git('commit', '-m', 'Reviewed requirements, observable and verifier')

        self.plan = {
            'version': 1, 'id': 'counter-task', 'product': 'counter', 'summary': 'Prevent a wrapped counter',
            'features': ['counter-core'], 'decisions': [71], 'requirements': ['nonnegative'],
            'impact': {'nodes': [], 'edges': [], 'removeEdges': []},
            'models': [{'obligation': 'counter-obligation', 'contract': 'knowledge/counter.json',
                        'candidate': 'knowledge/candidate.smt2', 'negative': 'knowledge/negative.smt2',
                        'evidence': ['knowledge/design.md']}],
        }
        self.plan_path = self.journal('knowledge/product-plans/counter-task.json', json.dumps(self.plan))
        self.journal('knowledge/candidate.smt2', '(>= x 1)')
        self.journal('knowledge/negative.smt2', '(>= x (- 1))')
        self.journal('knowledge/design.md', 'The increment path is required to start at one.')
        self.rows, self.edges = graph.patch([], [], {
            'version': 1,
            'nodes': [
                node('counter', 'product', title='Counter', repository='https://github.com/test/counter'),
                node('counter-core', 'feature', title='Count', state='implemented'),
                node('counter-other', 'feature', title='Other', state='planned'),
                node('counter-requirement', 'requirement', entry='nonnegative'),
                node('counter-contract', 'contract', title='Observable', path='knowledge/counter.json'),
                node('counter-obligation', 'obligation', entry='counter-obligation'),
                node('counter-cap', 'capability', title='Version one', key='counter', version='1.0',
                     commit='2' * 40, contract='3' * 64),
                node('consumer', 'product', title='Consumer', repository='https://github.com/test/consumer'),
                node('consumer-core', 'feature', title='Uses counter', state='implemented'),
                node('consumer-wrapper', 'feature', title='Wrapper', state='implemented'),
            ],
            'edges': [
                edge('belongs-to', 'counter-core', 'counter'), edge('belongs-to', 'counter-other', 'counter'),
                edge('specifies', 'counter-requirement', 'counter-core'),
                edge('defines', 'counter-requirement', 'counter-contract'),
                edge('checked-by', 'counter-contract', 'counter-obligation'),
                edge('belongs-to', 'counter-cap', 'counter'), edge('provides', 'counter-core', 'counter-cap'),
                edge('belongs-to', 'consumer-core', 'consumer'), edge('belongs-to', 'consumer-wrapper', 'consumer'),
                edge('uses-runtime', 'consumer-core', 'counter-cap'),
                edge('requires', 'consumer-wrapper', 'consumer-core'),
            ],
        })
        self.native = Native(self.rows, self.edges)
        self.store = type('Store', (), {'native': self.native})()

    def verify(self, rows=None, edges=None):
        return product_plan.verify(self.repo, 'demo', self.store, self.plan,
                                   self.rows if rows is None else rows, self.edges if edges is None else edges, BASE)

    def install_fixture_package(self):
        source = self.repo.parent / 'architecture'
        source.mkdir()
        self.git('init', '--initial-branch=main', repo=source)
        self.git('config', 'core.autocrlf', 'false', repo=source)
        self.git('config', 'user.name', 'Plan Test', repo=source)
        self.git('config', 'user.email', 'test@example.invalid', repo=source)
        for name in ['AI.md', *(path.relative_to(self.repo) for path in
                                 (self.repo / 'infrastructure').rglob('*') if path.is_file())]:
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.repo / name).read_bytes())
        self.git('add', '.', repo=source)
        self.git('commit', '-m', 'Package verifier inputs', repo=source)
        self.git('add', '.')
        self.git('commit', '-m', 'Save candidate files')
        releases = self.repo.parent / 'releases'
        architecture = package_runtime.build_release(source, 'HEAD', releases)
        extension = package_runtime.build_release(self.repo, 'HEAD', releases, 'demo')
        package_runtime.convert_checkout(self.repo, architecture, releases, 'demo', extension)
        self.git('commit', '-m', 'Pin architecture and extension packages')
        package_runtime.install_projection(self.repo, 'demo', releases)
        return releases / (architecture['sha256'] + '.zip')

    @staticmethod
    def solver(repo, assumptions, approved, candidate, witness, *, mode):
        if mode != 'auto':
            raise AssertionError(mode)
        result = 'weaker' if candidate == '(>= x (- 1))' else 'covers'
        return {'status': result, 'solverVersion': 'fixture', 'inputs': {}, 'checks': {}, 'tools': {}}

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_packaged_verifier_and_approved_sources_keep_distinct_provenance(self, spy):
        approval = self.git('rev-parse', 'HEAD')
        archive = self.install_fixture_package()
        self.assertEqual('', self.git('ls-tree', 'HEAD', '--', 'infrastructure', 'AI.md', 'projects/demo/tools'))
        cli, _, _ = product_plan.tools()
        mapped = {
            'features': ['counter-core'],
            'interfaces': [{**self.contract['entrypoints'][0], 'symbols': ['increment']}],
            'requirement': node('counter-requirement', 'requirement', entry='nonnegative'),
            'contract': node('counter-contract', 'contract', path='knowledge/counter.json'),
            'obligation': node('counter-obligation', 'obligation', entry='counter-obligation'),
        }
        reviewed, digests = cli.reviewed_inputs(self.repo, 'demo', self.git('rev-parse', 'HEAD'), approval, mapped)
        self.assertEqual(reviewed, self.contract)
        self.assertEqual(digests['AI.md'], graph.digest((self.repo / 'AI.md').read_bytes()))
        receipt = self.verify()
        self.assertEqual(['covers', 'weaker'],
                         [receipt['checks'][0][variant]['status'] for variant in ('candidate', 'negative')])
        files = receipt['inputs']['files']
        self.assertIn('AI.md', files)
        self.assertIn('projects/demo/tools/reviewed_input.py', files)
        self.assertIn('infrastructure/deploy/tools/product_plan.py', files)
        staged = {path.relative_to(self.repo).as_posix()
                  for path in product_plan.input_files(self.repo, 'demo', receipt)}
        self.assertTrue(staged)
        self.assertTrue(all(path.startswith('projects/demo/knowledge/') for path in staged))

        self.journal('knowledge/product-plans/counter-task.receipt.json', json.dumps(receipt))
        self.git('add', '.')
        self.git('commit', '-m', 'Register receipt')
        registration = self.git('rev-parse', 'HEAD')
        self.file('AI.md', 'Unapproved replacement')
        product_plan.verify_saved_inputs(self.repo, 'demo', registration, receipt)
        with self.assertRaisesRegex(ValueError, 'approved requirement or contract changed: AI.md'):
            self.verify()
        archive.unlink()
        with self.assertRaisesRegex(ValueError, 'Pinned architecture package missing'):
            product_plan.verify_saved_inputs(self.repo, 'demo', registration, receipt)

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_sealed_plan_uses_original_verifier_after_installed_upgrade(self, spy):
        self.install_fixture_package()
        receipt = self.verify()
        filename = 'infrastructure/deploy/tools/product_plan.py'
        self.file(filename, (self.repo / filename).read_bytes() + b'\n# Installed version changed\n')
        with self.assertRaisesRegex(ValueError, 'approved requirement or contract changed: ' + filename):
            self.verify()
        product_plan.check_plan(self.repo, 'demo', self.store, self.plan, receipt,
                                self.rows, self.edges, BASE)
        self.assertNotIn(self.repo / filename, set(product_plan.input_files(self.repo, 'demo', receipt)))
        receipt['inputs']['files'][filename] = '2' * 64
        with self.assertRaisesRegex(ValueError, 'does not match its checked inputs'):
            product_plan.check_scope(self.repo, 'demo', self.store, self.plan, receipt,
                                     self.rows, self.edges, BASE)

    def test_later_owner_pin_preserves_scoped_approval_and_detects_changed_selected_entries(self):
        plan = {**self.plan, 'architecture': {'model': 'knowledge/counter.json'}}
        historical = self.git('rev-parse', 'HEAD')
        paths = product_plan._approval_paths('projects/demo/', plan, {
            entry['id']: {**entry, 'document': 'projects/demo/' + entry['document'],
                          'dependsOn': entry.get('dependsOn', []), 'sources': entry.get('sources', [])}
            for entry in self.requirements['entries']})
        hashes = {name: graph.digest((self.repo / name).read_bytes()) for name in paths}
        entries = [*self.requirements['entries'],
                   {'id': 'unrelated', 'kind': 'requirement', 'document': 'knowledge/requirement.md'}]
        self.journal('knowledge/requirements.json', json.dumps({**self.requirements, 'entries': entries}))
        self.git('add', 'projects/demo/knowledge/requirements.json')
        self.git('commit', '-m', 'Approve an unrelated requirement')
        active = self.git('rev-parse', 'HEAD')
        product_plan._verify_pinned_inputs(self.repo, 'demo', historical, active, plan, hashes,
                                           current=active, scoped_manifest=True, ancestor_of=active)
        with self.assertRaisesRegex(ValueError, 'exact Git commit in the selected journal history'):
            product_plan._verify_pinned_inputs(self.repo, 'demo', historical, active, plan, hashes)
        entries[0] = {**entries[0], 'sources': ['AI.md']}
        self.journal('knowledge/requirements.json', json.dumps({**self.requirements, 'entries': entries}))
        self.git('add', 'projects/demo/knowledge/requirements.json')
        self.git('commit', '-m', 'Change a selected requirement')
        changed = self.git('rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed'):
            product_plan._verify_pinned_inputs(self.repo, 'demo', historical, changed, plan, hashes,
                                               current=changed, scoped_manifest=True, ancestor_of=changed)

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_pins_scope_and_replays_without_invalidating_unrelated_work(self, spy):
        self.assertEqual(self.plan, product_plan.read_plan(self.repo, 'demo', self.plan_path))
        proof = self.verify()
        self.assertEqual(proof['journalCommit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(proof['productCommit'], BASE)
        self.assertEqual(proof['doltRevision'], DOLT)
        self.assertEqual((proof['checks'][0]['candidate']['status'], proof['checks'][0]['negative']['status']),
                         ('covers', 'weaker'))
        path = self.journal('knowledge/product-plans/counter-task.receipt.json', json.dumps(proof))
        self.assertEqual(proof, product_plan.read_receipt(self.repo, 'demo', path))
        self.assertIn(self.repo / 'projects/demo/knowledge/requirements.json',
                      product_plan.input_files(self.repo, 'demo', proof))
        self.assertIn(self.repo / 'projects/demo/tools/reviewed_input.py',
                      product_plan.input_files(self.repo, 'demo', proof))
        for name in ('knowledge/candidate.smt2', 'knowledge/negative.smt2', 'knowledge/design.md'):
            self.git('add', 'projects/demo/' + name)
        self.git('commit', '-m', 'Save the checked plan inputs')
        product_plan.verify_saved_inputs(self.repo, 'demo', self.git('rev-parse', 'HEAD'), proof)
        changed = [row if row['id'] != 'counter-other' else {
            **row, 'payload': '{"state":"planned","title":"Independent update"}'} for row in self.rows]
        self.requirements['entries'].append(
            {'id': 'other', 'kind': 'requirement', 'document': 'knowledge/requirement.md'})
        self.journal('knowledge/requirements.json', json.dumps(self.requirements))
        self.git('add', 'projects/demo/knowledge/requirements.json')
        self.git('commit', '-m', 'An unrelated update')
        product_plan.check_scope(self.repo, 'demo', self.store, self.plan, proof, changed, self.edges, BASE)
        self.assertEqual(spy.call_count, 2)
        product_plan.check_plan(self.repo, 'demo', self.store, self.plan, proof, changed, self.edges, BASE)
        self.assertEqual(spy.call_count, 4)
        changed = [row if row['id'] != 'consumer-wrapper' else {
            **row, 'payload': '{"state":"implemented","title":"Changed impacted consumer"}'} for row in self.rows]
        with self.assertRaisesRegex(ValueError, 'scoped dependency graph changed'):
            product_plan.check_plan(self.repo, 'demo', self.store, self.plan, proof, changed, self.edges, BASE)

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_plans_an_exact_new_owned_feature(self, spy):
        declared = self.plan['impact']
        self.plan['features'] = ['counter-new']
        declared['nodes'] = [{'id': 'counter-new', 'kind': 'feature'}]
        declared['edges'] = [edge('specifies', 'counter-requirement', 'counter-new'),
                             edge('belongs-to', 'counter-new', 'counter')]
        self.plan_path.write_text(json.dumps(self.plan), encoding='utf-8')
        proof = self.verify()
        record = {'product': 'counter', 'features': ['counter-new'], 'graph': {
            'nodes': [node('counter-new', 'feature', title='New feature', state='implemented')],
            'edges': declared['edges'],
        }}
        product_plan.check_plan(self.repo, 'demo', self.store, self.plan, proof, self.rows,
                                self.edges, BASE, record=record)
        record['graph']['edges'] = []
        with self.assertRaisesRegex(ValueError, 'exceeds or omits'):
            product_plan.check_plan(self.repo, 'demo', self.store, self.plan, proof, self.rows,
                                    self.edges, BASE, record=record)

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_rejects_tampered_bytes_decision_and_false_receipt(self, spy):
        proof = self.verify()
        forged = {**proof, 'checks': []}
        with self.assertRaisesRegex(ValueError, 'did not replay'):
            product_plan.check_plan(self.repo, 'demo', self.store, self.plan, forged, self.rows, self.edges, BASE)
        self.journal('knowledge/design.md', 'Changed evidence')
        with self.assertRaisesRegex(ValueError, 'does not match'):
            product_plan.check_scope(self.repo, 'demo', self.store, self.plan, proof, self.rows, self.edges, BASE)
        self.native.working = {**self.native.saved, 'decisions': [
            {**self.native.saved['decisions'][0], 'status': 'superseded'}]}
        with self.assertRaisesRegex(ValueError, 'not currently accepted'):
            self.verify()

    @patch.object(product_plan, 'compare', side_effect=solver)
    def test_blocks_undetected_counterexample_and_edited_approval(self, spy):
        self.journal('knowledge/negative.smt2', '(> x 1)')
        with self.assertRaisesRegex(ValueError, 'expected weaker, got covers'):
            self.verify()
        self.journal('knowledge/counter.json', json.dumps({**self.contract, 'approved': 'true'}))
        with self.assertRaisesRegex(ValueError, 'approved requirement or contract changed'):
            self.verify()


if __name__ == '__main__':
    unittest.main()

"""Composition across worker attempts uses exact baseline ranges and full tested Git hashes."""
from pathlib import Path
import argparse
from copy import deepcopy
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import agent_composition as composition
import agent_review as review
import agent_workflow as worker
import dependency_graph as graph
import test_local_agents as fixture


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.disk = tempfile.TemporaryDirectory()
        self.addCleanup(self.disk.cleanup)
        self.root = Path(self.disk.name).resolve()
        self.product = self.root / 'product'
        self.product.mkdir()
        fixture.CaptureTests.git(self.product, 'init', '-q')
        fixture.CaptureTests.git(self.product, 'config', 'core.autocrlf', 'false')
        (self.product / 'app.py').write_bytes(b'first\r\nkeep\r\nlast')
        fixture.CaptureTests.git(self.product, 'add', '.')
        fixture.CaptureTests.git(self.product, '-c', 'user.name=Fixture', '-c', 'user.email=x@example.invalid',
                                 'commit', '-qm', 'baseline')
        self.base = fixture.CaptureTests.git(self.product, 'rev-parse', 'HEAD')
        self.runs = self.root / 'runs'
        self.plan = {'path': 'knowledge/product-plans/demo.json', 'receipt': 'knowledge/product-plans/demo.receipt.json',
                     'sha256': '2' * 64, 'receiptSha256': '3' * 64}
        self.journal = {'gitCommit': '4' * 40, 'doltRevision': '5' * 32}
        self.recipe = fixture.CLI['read_object'](fixture.CLI['RECIPE_FILE'])
        self.task = {'version': 1, 'id': 'demo', 'product': 'app', 'objective': 'Improve the behavior.',
                     'baseline': self.base, 'inputs': [], 'allowedChanges': [], 'graphScope': {'app': 'product'},
                     'lean': {'target': 'True', 'negativeTarget': 'False', 'version': self.recipe['lean']['version']},
                     'journal': self.journal, 'plan': self.plan}

    def run_member(self, changes, slices=None, options=None):
        task = deepcopy(self.task)
        if options:
            task.update(options)
        task['allowedChanges'] = list(dict.fromkeys(item['path'] for item in changes))
        if slices:
            task['sourceSlices'] = slices
        path = self.root / 'task.json'
        fixture.CaptureTests.write(path, task)
        def infer(role, *args):
            response, runtime = fixture.CaptureTests.infer(self, role)
            if role == 'developer':
                response = {('edits' if slices else 'files'): changes, 'rationale': 'Implement the approved part.'}
            return response, runtime
        record = worker.run_task(path, self.product, self.runs, {role: role for role in worker.ROLES},
                                 infer, fixture.CaptureTests.verify)
        self.assertEqual(record['status'], 'pending-review')
        receipt = Path(record['receiptPath'])
        fixture.CaptureTests.write(receipt.with_name('execution.json'), {
            'version': 1, 'receiptSha256': fixture.CLI['sha256'](receipt), 'recipe': self.recipe,
            'toolSha256': {name: fixture.CLI['sha256'](fixture.TOOLS / name) for name in fixture.TOOL_NAMES}})
        return record['id']

    def fixture(self):
        runs = [self.run_member([{'path': 'app.py', 'part': 1, 'content': 'one\r\nmore\r\n'}],
                                {'app.py': [[1, 1]]}),
                self.run_member([{'path': 'app.py', 'part': 1, 'content': 'three'}], {'app.py': [[3, 3]]}),
                self.run_member([{'path': 'test_a.py', 'content': 'assert True\n'},
                                 {'path': 'test_b.py', 'content': 'assert 1\n'}])]
        return {'version': 1, 'task': 'demo', 'product': 'app', 'baseline': self.base, 'plan': self.plan,
                'journal': self.journal, 'runs': runs,
                'coverage': {'app.py': [[1, 1], [3, 3]], 'test_a.py': 'whole', 'test_b.py': 'whole'}}

    def compose(self, manifest):
        path = self.root / 'manifest.json'
        fixture.CaptureTests.write(path, manifest)
        return composition.compose(argparse.Namespace(manifest=path, runs=self.runs))

    def test_python_compiles_only_after_all_original_ranges_are_joined(self):
        path = 'app.py'
        handler = 'try:\r\n    pass\r\nexcept Exception:\r\n'
        first = self.run_member([{'path': path, 'part': 1, 'content': handler}], {path: [[1, 1]]})
        def body(content):
            return self.run_member([{'path': path, 'part': 1, 'content': content}], {path: [[2, 2]]})
        bad = body('# missing body\r\n')
        manifest = {'version': 1, 'task': 'demo', 'product': 'app', 'baseline': self.base, 'plan': self.plan,
                    'journal': self.journal, 'runs': [first, bad], 'coverage': {path: [[1, 1], [2, 2]]}}
        with self.assertRaisesRegex(ValueError, r'app\.py:5.*indented block'):
            self.compose(manifest)
        self.assertEqual({p.name for p in (self.runs / 'demo').iterdir()}, {first, bad})
        good = body('    raise AssertionError("runtime only")\r\n')
        result = self.compose({**manifest, 'runs': [first, good]})
        item, = fixture.CLI['read_object'](Path(result['proposal']))['files']
        expected = handler + '    raise AssertionError("runtime only")\r\nlast'
        self.assertEqual(item['content'], expected)
        self.assertEqual(item['afterSha256'], graph.digest(expected.encode('utf-8')))
        self.assertEqual((self.product / path).read_bytes(), b'first\r\nkeep\r\nlast')

    def test_check_uses_full_python_file_bytes_and_leaves_other_files_opaque(self):
        doc = self.fixture()
        for content in ('return 1\n', '# coding: unknown-encoding\npass\n'):
            run = self.run_member([{'path': 'entry.pyw', 'content': content}])
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, r'entry\.pyw'):
                self.compose({**doc, 'runs': [*doc['runs'], run], 'coverage': {**doc['coverage'], 'entry.pyw': 'whole'}})
        data = self.run_member([{'path': 'example.txt', 'content': 'except:\n'}])
        self.compose({**doc, 'runs': [*doc['runs'], data], 'coverage': {**doc['coverage'], 'example.txt': 'whole'}})

    def test_replay_disjoint_parts_and_legacy_tests_against_final_git_change(self):
        manifest = self.fixture()
        result = self.compose(manifest)
        self.assertEqual(result, self.compose(manifest))
        self.assertEqual(result['members'], 3)
        proposal_path = Path(result['proposal'])
        proposal = fixture.CLI['read_object'](proposal_path)
        self.assertEqual(proposal['files'][0]['content'], 'one\r\nmore\r\nkeep\r\nthree')
        for item in proposal['files']:
            (self.product / item['path']).write_bytes(item['content'].encode())
        graph_path = self.product / 'docs/development/graph/demo.json'
        graph_path.parent.mkdir(parents=True)
        graph_path.write_bytes(b'{}\n')
        fixture.CaptureTests.git(self.product, 'add', '.')
        fixture.CaptureTests.git(self.product, '-c', 'user.name=Fixture', '-c', 'user.email=x@example.invalid',
                                 'commit', '-qm', 'composed')
        checkout = review.import_module('product-gate').Checkout(self.product)
        record = {'id': 'demo', 'product': 'app', 'plan': self.plan, 'commit': checkout.head()}
        proof = {'productCommit': self.base, 'journalCommit': self.journal['gitCommit'],
                 'doltRevision': self.journal['doltRevision']}
        actual = review._tree_subject(checkout, record)
        attempt, critiques = review._attempt(proposal_path.with_name('receipt.json'), record, proof, actual)
        self.assertEqual({m['id'] for m in attempt['members']}, set(manifest['runs']))
        self.assertEqual(len(critiques), 3)
        wrong = deepcopy(actual)
        wrong['files']['app.py']['afterSha256'] = 'a' * 64
        with self.assertRaisesRegex(ValueError, 'tested Git change'):
            review._attempt(proposal_path.with_name('receipt.json'), record, proof, wrong)
        proposal['files'][0]['content'] += 'outside reviewed regions'
        fixture.CaptureTests.write(proposal_path, proposal)
        with self.assertRaisesRegex(ValueError, 'exact original worker runs'):
            review._attempt(proposal_path.with_name('receipt.json'), record, proof, actual)

    def test_reject_missing_duplicate_overlap_and_cross_plan_subsets(self):
        doc = self.fixture()
        tasks = self.runs / 'demo'
        for mutate in (lambda m: m['runs'].pop(), lambda m: m['runs'].append(m['runs'][0]),
                       lambda m: m['coverage']['app.py'].append([3, 4]),
                       lambda m: m['coverage']['app.py'].insert(1, [2, 2]),
                       lambda m: m['coverage'].update({'app.py': 'whole'}),
                       lambda m: m['coverage'].pop('test_b.py'),
                       lambda m: m.update(baseline='9'*40), lambda m: m.update(product='other'),
                       lambda m: m['plan'].update(receiptSha256='9'*64),
                       lambda m: m['journal'].update(doltRevision='9'*32)):
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                candidate = deepcopy(doc)
                mutate(candidate)
                composition.rebuild(tasks, candidate)
        duplicate = self.run_member([{'path': 'app.py', 'part': 1, 'content': 'different\r\n'}],
                                    {'app.py': [[1, 1]]})
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            composition.rebuild(tasks, {**doc, 'runs': [*doc['runs'], duplicate]})
        receipt = tasks / doc['runs'][0] / 'critic-response.json'
        fixture.CaptureTests.write(receipt, {'verdict': 'revise', 'findings': []})
        with self.assertRaisesRegex(ValueError, 'artifact does not match'):
            composition.rebuild(tasks, doc)


if __name__ == '__main__':
    unittest.main()

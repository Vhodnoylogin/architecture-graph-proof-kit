"""Product-side graph fragments are checked against real Git trees."""
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
source_graph = import_module('product_source_graph')
Checkout = import_module('product-gate').Checkout


class ProductSourceGraphTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.hooks = self.root / 'empty hooks'
        self.hooks.mkdir()
        self.product = self.root / 'product checkout'
        self.product.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.source = self.product / 'source.py'
        self.source.write_text('value = 1\n', encoding='utf-8')
        self.prior = self.product / source_graph.DIRECTORY / 'earlier.json'
        self.prior.parent.mkdir(parents=True)
        self.prior.write_text('{}\n', encoding='utf-8')
        self.git('add', '--all')
        self.git('commit', '-qm', 'baseline')
        self.checkout = Checkout(self.product)
        self.base = self.checkout.head()
        self.artifact = f'{source_graph.DIRECTORY}/next.json'
        self.file = self.product / self.artifact
        self.plan = {
            'id': 'next', 'product': 'demo', 'summary': 'Private design rationale',
            'features': ['demo-feature'], 'requirements': ['demo-requirement'],
            'models': [{'obligation': 'demo-obligation'}],
            'impact': {
                'nodes': [{'id': 'demo-symbol', 'kind': 'symbol'}, {'id': 'other-capability', 'kind': 'capability'}],
                'edges': [
                    {'relation': 'belongs-to', 'source_id': 'demo-symbol', 'target_id': 'demo'},
                    {'relation': 'uses-runtime', 'source_id': 'demo-feature', 'target_id': 'other-capability'},
                ],
                'removeEdges': [],
            },
        }
        self.reference = {'sha256': '1' * 64, 'receiptSha256': '2' * 64}

    def git(self, *args):
        return subprocess.run(
            ['git', '-C', str(self.product), '-c', 'user.name=Product Graph',
             '-c', 'user.email=graph@example.invalid', '-c', 'commit.gpgsign=false',
             '-c', 'core.autocrlf=false', '-c', f'core.hooksPath={self.hooks}', *args],
            check=True, capture_output=True, timeout=20,
        ).stdout.decode('utf-8').strip()

    def stage_source(self):
        self.source.write_text('value = 2\n', encoding='utf-8')
        self.git('add', '--', self.source.name)

    def write(self):
        tree = self.git('write-tree')
        return source_graph.write(self.checkout, self.base, tree, self.plan, self.reference)

    def check(self, tree=None):
        return source_graph.check(self.checkout, self.base, tree or self.git('write-tree'), self.plan, self.reference)

    def test_checks_exact_source_paths_and_product_only_topology(self):
        self.stage_source()
        self.assertEqual(self.write(), self.artifact)
        self.assertEqual(self.git('diff', '--cached', '--name-only'), self.source.name)
        data = json.loads(self.file.read_bytes())
        self.assertEqual(data['implementationPaths'], [self.source.name])
        self.assertEqual(data['base'], self.base)
        self.assertEqual(data['planSha256'], self.reference['sha256'])
        self.assertEqual(data['proofSha256'], self.reference['receiptSha256'])
        self.assertEqual(data['requirements'], ['demo-requirement'])
        self.assertEqual(data['obligations'], ['demo-obligation'])
        self.assertEqual(data['graph']['nodes'], [
            {'id': 'demo', 'kind': 'product'}, {'id': 'demo-feature', 'kind': 'feature'},
            {'id': 'demo-symbol', 'kind': 'symbol'},
        ])
        self.assertEqual(data['graph']['edges'], [
            {'relation': 'belongs-to', 'source_id': 'demo-symbol', 'target_id': 'demo'},
        ])
        self.assertNotIn('Private design', self.file.read_text(encoding='utf-8'))
        with self.assertRaisesRegex(ValueError, 'Stage the product graph'):
            self.check()
        self.git('add', '--', self.artifact)
        self.assertEqual(self.check(), self.artifact)
        self.git('commit', '-qm', 'implementation')
        committed_tree = self.git('rev-parse', 'HEAD^{tree}')
        self.file.write_text('{}\n', encoding='utf-8')
        self.assertEqual(self.check(committed_tree), self.artifact)
        self.git('add', '--', self.artifact)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.check()

    def test_workflow_three_requires_the_named_source_in_the_exact_tree(self):
        self.plan['architecture'] = {
            'topology': {
                'product': 'demo',
                'nodes': [
                    {'id': 'workflow-function', 'kind': 'function', 'title': 'Run workflow',
                     'locator': {'path': 'workflow.py', 'symbol': 'run'}},
                    {'id': 'future-function', 'kind': 'function', 'title': 'Future work',
                     'locator': {'path': 'future.py', 'symbol': 'future'}},
                ],
                'edges': [], 'judgments': [{'id': 'runs-model', 'node': 'workflow-function', 'premises': []}],
            },
        }
        test = self.product / 'test_workflow.py'
        test.write_text('def test_result():\n    assert True\n', encoding='utf-8')
        self.git('add', '--', test.name)
        (self.product / 'workflow.py').write_text('def run():\n    return 2\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'needs a committed source file'):
            self.write()
        self.git('add', '--', 'workflow.py')
        self.assertEqual(self.write(), self.artifact)
        data = json.loads(self.file.read_bytes())
        self.assertEqual(data['version'], 2)
        self.assertEqual(data['architecture'], self.plan['architecture']['topology'])
        self.git('add', '--', self.artifact)
        self.assertEqual(self.check(), self.artifact)
        self.git('rm', '--cached', 'workflow.py')
        with self.assertRaisesRegex(ValueError, 'needs a committed source file'):
            self.check()

    def test_workflow_three_rejects_placeholders_and_unmodeled_staged_source(self):
        self.plan['architecture'] = {'topology': {'nodes': [
            {'id': 'call-handler', 'kind': 'function', 'locator': {'path': 'workflow.py', 'symbol': 'Handler.run'}},
        ], 'judgments': [{'node': 'call-handler'}]}}
        implementation = self.product / 'workflow.py'
        implementation.write_text('value = 2\n# def run():\n', encoding='utf-8')
        self.git('add', '--', implementation.name)
        with self.assertRaisesRegex(ValueError, 'no declared symbol'):
            self.write()
        implementation.write_text('class Handler:\n    def run(self):\n        return 2\n', encoding='utf-8')
        self.git('add', '--', implementation.name)
        implementation.write_text('value = 2\n', encoding='utf-8')
        self.assertEqual(self.write(), self.artifact)
        self.stage_source()
        with self.assertRaisesRegex(ValueError, 'without architecture source locators: source.py'):
            self.write()
        self.git('reset', '-q', 'HEAD', '--', self.source.name)
        implementation.write_text('class Handler:\n    def run(self):\n        return 2\n'
                                  '\ndef other_behavior():\n    return 3\n', encoding='utf-8')
        self.git('add', '--', implementation.name)
        with self.assertRaisesRegex(ValueError, 'without architecture coverage.*other_behavior'):
            self.write()

    def test_workflow_three_explains_how_to_qualify_another_language(self):
        implementation = self.product / 'workflow.rs'
        implementation.write_text('fn run() -> i32 { 1 }', encoding='utf-8')
        self.git('add', '--', implementation.name)
        self.plan['architecture'] = {'topology': {'nodes': [
            {'id': 'call-handler', 'kind': 'function', 'locator': {'path': implementation.name, 'symbol': 'run'}},
        ], 'judgments': [{'node': 'call-handler'}]}}
        with self.assertRaisesRegex(ValueError, 'add an exact Git-blob symbol reader'):
            self.write()

    def stage_workflow_four(self):
        self.plan.update(version=4, architecture={'topology': {
            'nodes': [
                {'id': 'workflow-requirement', 'kind': 'requirement', 'entry': 'demo-requirement'},
                {'id': 'workflow-contract', 'kind': 'module-contract'},
                {'id': 'workflow-function', 'kind': 'function',
                 'locator': {'path': 'workflow.py', 'symbol': 'run'}},
            ],
            'edges': [],
            'judgments': [
                {'id': 'requirement-check', 'node': 'workflow-requirement',
                 'obligation': 'demo-obligation', 'premises': ['contract-check']},
                {'id': 'contract-check', 'node': 'workflow-contract', 'premises': ['function-check']},
                {'id': 'function-check', 'node': 'workflow-function', 'premises': []},
            ],
        }}, tests=[{'id': 'test-workflow', 'locator': {'path': 'test_workflow.py', 'symbol': 'test_run'},
                    'functions': ['workflow-function'], 'target': 'workflow-contract',
                    'obligation': 'demo-obligation',
                    'efficacy': {'cases': [{'args': [0], 'expected': 1, 'violating': 0}]}}])
        (self.product / 'workflow.py').write_text('def run(value):\n    return value + 1\n', encoding='utf-8')
        test = self.product / 'test_workflow.py'
        test.write_text('from workflow import run\n\ndef test_run():\n'
                        '    observed = run(0)\n    assert type(observed) is int and observed == 1\n',
                        encoding='utf-8')
        self.git('add', '--', 'workflow.py', test.name)
        return test

    def test_workflow_four_links_a_test_to_exact_source_and_the_checked_target(self):
        test = self.stage_workflow_four()
        self.assertEqual(self.write(), self.artifact)
        data = json.loads(self.file.read_bytes())
        self.assertEqual(data['version'], 3)
        self.assertEqual(data['tests']['edges'], [
            {'relation': 'declares-test', 'source_id': 'demo', 'target_id': 'test-workflow'},
            {'relation': 'tests-function', 'source_id': 'test-workflow', 'target_id': 'workflow-function'},
            {'relation': 'verifies', 'source_id': 'test-workflow', 'target_id': 'workflow-contract'},
        ])
        node, = data['tests']['nodes']
        self.assertEqual(node['kind'], 'test')
        self.assertEqual(node['obligation'], 'demo-obligation')
        self.assertEqual(node['binding']['testSource']['sha256'], sha256(test.read_bytes()).hexdigest())
        self.assertEqual(node['binding']['functionSource']['symbol'], 'run')
        self.git('add', '--', self.artifact)
        self.assertEqual(self.check(), self.artifact)
        test.write_text('\n' + test.read_text(encoding='utf-8'), encoding='utf-8')
        self.git('add', '--', test.name)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.check()
        self.assertEqual(self.write(), self.artifact)
        self.git('add', '--', self.artifact)
        self.assertEqual(self.check(), self.artifact)

    def test_workflow_four_rejects_unregistered_tests_and_unrelated_targets(self):
        self.stage_workflow_four()
        unlisted = self.product / 'test_unlisted.py'
        unlisted.write_text('def test_unlisted():\n    assert True\n', encoding='utf-8')
        self.git('add', '--', unlisted.name)
        with self.assertRaisesRegex(ValueError, 'without a registered test: test_unlisted.py'):
            self.write()
        self.git('rm', '-f', '--cached', '--', unlisted.name)
        self.plan['architecture']['topology']['judgments'][1]['premises'] = []
        with self.assertRaisesRegex(ValueError, 'must support the target and selected obligation'):
            self.write()

    def test_workflow_four_requires_coverage_of_every_planned_obligation(self):
        self.stage_workflow_four()
        self.plan['models'].append({'obligation': 'other-obligation'})
        with self.assertRaisesRegex(ValueError, 'every selected requirement obligation: other-obligation'):
            self.write()

    def test_changed_staged_paths_require_regeneration(self):
        self.stage_source()
        self.write()
        extra = self.product / 'extra file.py'
        extra.write_text('value = 3\n', encoding='utf-8')
        self.git('add', '--', self.artifact, extra.name)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.check()
        self.write()
        self.git('add', '--', self.artifact)
        self.assertEqual(self.check(), self.artifact)

    def test_append_only_graph_directory_and_no_graph_only_commit(self):
        with self.assertRaisesRegex(ValueError, 'Stage implementation changes'):
            self.write()
        self.stage_source()
        self.write()
        self.git('add', '--', self.artifact)
        self.git('rm', '--', self.prior.relative_to(self.product).as_posix())
        with self.assertRaisesRegex(ValueError, 'append-only'):
            self.check()

    def test_rejects_git_symlink_and_other_working_file(self):
        self.stage_source()
        self.file.write_text('{}\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Will not overwrite'):
            self.write()
        self.assertEqual(self.file.read_bytes().strip(), b'{}')
        blob = self.git('rev-parse', f':{self.source.name}')
        self.git('update-index', '--add', '--cacheinfo', f'120000,{blob},{self.artifact}')
        with self.assertRaisesRegex(ValueError, 'regular, non-executable'):
            self.check()

    def test_rejects_case_alias_added_to_graph_directory(self):
        self.stage_source()
        blob = self.git('rev-parse', f':{self.source.name}')
        self.git('update-index', '--add', '--cacheinfo', f'100644,{blob},{self.artifact.upper()}')
        with self.assertRaisesRegex(ValueError, 'append-only'):
            self.write()


if __name__ == '__main__':
    unittest.main()

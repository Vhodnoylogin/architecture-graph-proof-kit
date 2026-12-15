"""Bind the executable test and its failing control to the approved Lean observation."""
from copy import deepcopy
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

TOOLS = Path(__file__).resolve()
sys.path[:0] = [str(TOOLS.parents[1]), str(TOOLS.parents[3] / 'deploy/tools')]
from product_workflow_selftest import counter_architecture
from product_test_run import execute_snapshot
import product_test_efficacy as efficacy


class TestEfficacy(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='agpk-test-efficacy-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.product = self.root / 'product'
        self.product.mkdir()
        self.fixture = SimpleNamespace(lean_binding=self.root / 'lean.json',
                                       env={'AGPK_HOST_STATE': str(self.root / 'host')},
                                       checked=lambda *args: 'Lean (version 4.29.1,')
        self.fixture.lean_binding.write_text(json.dumps({'path': 'fixture-lean', 'sha256': '0' * 64}),
                                                encoding='utf-8')
        previous = os.environ.get('AGPK_HOST_STATE')
        os.environ.update(self.fixture.env)
        if previous is None:
            self.addCleanup(os.environ.pop, 'AGPK_HOST_STATE', None)
        else:
            self.addCleanup(os.environ.__setitem__, 'AGPK_HOST_STATE', previous)
        reference = counter_architecture(self.fixture, self.root, self.root)
        self.topology = reference['topology']
        self.model = json.loads((self.root / reference['model']).read_bytes())
        self.spec = {
            'id': 'test-increment', 'locator': {'path': 'tests/test_counter.py', 'symbol': 'test_increment'},
            'functions': ['increment-function'], 'target': 'increment-req', 'obligation': 'increment-obligation',
            'efficacy': {'cases': [{'args': [0], 'expected': 1, 'violating': 0},
                                   {'args': [5], 'expected': 6, 'violating': 5}]},
        }
        source = self.product / 'counter.py'
        source.write_text('def increment(value):\n    return value + 1\n', encoding='utf-8')
        self.test = self.product / self.spec['locator']['path']
        self.test.parent.mkdir()
        self.test.write_text('from counter import increment\n\n'
                             'def test_increment():\n'
                             '    observed = increment(0)\n'
                             '    assert type(observed) is int and observed == 1\n'
                             '    observed = increment(5)\n'
                             '    assert type(observed) is int\n'
                             '    assert observed == 6\n', encoding='utf-8')
        self.git('init', '-q', '-b', 'main')
        self.git('add', '.')
        self.git('commit', '-qm', 'Record the efficacy fixture')
        self.checkout = import_module('product-gate').Checkout(self.product)
        self.commit = self.checkout.head()

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Efficacy Test',
                        '-c', 'user.email=efficacy@example.invalid', '-c', 'commit.gpgsign=false', *args],
                       check=True, capture_output=True, timeout=20)

    def proof_fixture(self):
        _, _, basis = efficacy._proof_basis(self.spec, self.topology, self.model)
        return {**basis, 'leanExecutableSha256': 'a' * 64}

    def test_runtime_faults_are_observed_at_each_exact_assertion_in_a_private_snapshot(self):
        proof = self.proof_fixture()
        execution, result = efficacy.run(self.checkout, self.commit, self.spec, self.topology, proof,
                                         self.root / 'runs', execute_snapshot=execute_snapshot)
        self.assertEqual(execution['exitCode'], 0)
        self.assertEqual(result['original']['exitCode'], 0)
        self.assertIs(result['original']['completed'], True)
        self.assertEqual([item['exitCode'] for item in result['controls']], [86, 86])
        binding = efficacy.bind(self.checkout, self.commit, self.spec, self.topology)
        self.assertEqual(binding['assertionLines'], [5, 8])
        self.assertEqual(efficacy.validate_run(self.spec, binding, proof, self.commit, result), result)
        self.assertEqual(efficacy.validate_run(self.spec, None, proof, self.commit, result), result)
        self.assertTrue(self.checkout.clean())
        self.assertFalse(list((self.root / 'runs').glob('*/source')))
        forged = deepcopy(result)
        forged['binding']['testSource']['sha256'] = 'b' * 64
        with self.assertRaisesRegex(ValueError, 'exact source binding'):
            efficacy.validate_run(self.spec, binding, proof, self.commit, forged)
        forged = deepcopy(result)
        forged['controls'][0]['assertionLine'] += 1
        with self.assertRaisesRegex(ValueError, 'exact committed test assertion'):
            efficacy.validate_run(self.spec, binding, proof, self.commit, forged)

    def test_green_but_vacuous_executable_is_rejected_by_the_exact_ast_gate(self):
        content = self.test.read_text(encoding='utf-8')
        self.test.write_text(content.replace('observed == 6', 'observed == observed'), encoding='utf-8')
        self.git('add', '.')
        staged = self.checkout.text('write-tree')
        with self.assertRaisesRegex(ValueError, 'exact test AST'):
            efficacy.bind(self.checkout, staged, self.spec, self.topology)
        efficacy.bind(self.checkout, self.commit, self.spec, self.topology)

    def test_equal_fault_and_stale_proof_are_rejected(self):
        proof = self.proof_fixture()
        efficacy.validate_proof(self.spec, self.topology, self.model, proof)
        modified = deepcopy(self.spec)
        modified['efficacy']['cases'][0]['violating'] = 1
        with self.assertRaisesRegex(ValueError, 'distinct compliant and faulty'):
            efficacy.validate(modified, self.topology)
        modified['efficacy']['cases'][0]['violating'] = 2
        with self.assertRaisesRegex(ValueError, 'pinned test and approved architecture model'):
            efficacy.validate_proof(modified, self.topology, self.model, proof)

    def test_structured_test_rejects_bool_instead_of_exact_integer_and_stale_projection(self):
        registry = [{'observed': number} for number in range(7)]
        registry[0] = {'observed': True}
        self.spec['efficacy'] = {
            'profile': 'python-structured-oracle-v1',
            'cases': [{'args': [{'index': 0}], 'expected': registry[1], 'violating': registry[0]},
                      {'args': [{'index': 5}], 'expected': registry[6], 'violating': registry[5]}],
            'projection': {'inputs': [{'path': [0, 'index'], 'op': 'value'}], 'outputs': registry},
        }
        self.model['testProjections'] = {self.spec['id']: deepcopy(self.spec['efficacy']['projection'])}
        source = self.product / 'counter.py'
        source.write_text("def increment(value):\n    return {'observed': value['index'] + 1}\n", encoding='utf-8')
        identity = {'path': 'counter.py', 'symbol': 'increment'}
        self.test.write_text(efficacy._template(self.spec, identity), encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'Record the typed structured test fixture')
        self.commit = self.checkout.head()
        proof = self.proof_fixture()
        execution, result = efficacy.run(self.checkout, self.commit, self.spec, self.topology, proof,
                                         self.root / 'typed-runs', execute_snapshot=execute_snapshot)
        self.assertEqual(execution['exitCode'], 0)
        self.assertEqual([row['exitCode'] for row in result['controls']], [86, 86])
        binding = efficacy.bind(self.checkout, self.commit, self.spec, self.topology)
        self.assertEqual(efficacy.validate_run(self.spec, binding, proof, self.commit, result), result)
        modified = deepcopy(self.spec)
        modified['efficacy']['projection']['inputs'][0]['path'] = [0, 'missing']
        with self.assertRaisesRegex(ValueError, 'projection does not match'):
            efficacy.validate_proof(modified, self.topology, self.model, proof)
        misclassified = deepcopy(self.spec)
        misclassified['efficacy']['projection']['outputs'].reverse()
        with self.assertRaisesRegex(ValueError, 'differs from the owner-pinned architecture model'):
            efficacy.validate_proof(misclassified, self.topology, self.model, proof)
        self.test.write_text(self.test.read_text(encoding='utf-8').replace('return observed == expected', 'return True'),
                             encoding='utf-8')
        self.git('add', '.')
        with self.assertRaisesRegex(ValueError, 'exact test AST'):
            efficacy.bind(self.checkout, self.checkout.text('write-tree'), self.spec, self.topology)

    def test_cpp_oracle_binds_transitive_headers_and_only_mutates_the_exact_target(self):
        identity = {'path': 'counter.cpp', 'symbol': 'increment'}
        for document in (self.topology, self.model):
            next(node for node in document['nodes'] if node['id'] == 'increment-function')['locator'] = identity
        test = self.product / 'tests/test_counter.cpp'
        self.spec['locator'] = {'path': 'tests/test_counter.cpp', 'symbol': 'main'}
        self.spec['efficacy'].update(profile='cpp-integer-oracle-v1',
                                     native={'header': 'counter.h', 'sources': ['counter.cpp'], 'parameters': ['int']})
        (self.product / 'counter.cpp').write_text('#include "counter.h"\n'
                                                  'extern "C" int increment(int value) { return value + Delta; }\n'
                                                  'extern "C" int other(int value) { return value; }\n',
                                                  encoding='utf-8')
        (self.product / 'counter.h').write_text('#include "delta.h"\nextern "C" int increment(int);\n',
                                                encoding='utf-8')
        (self.product / 'delta.h').write_text('const int Delta = 1;\n', encoding='utf-8')
        test.write_text(efficacy._template(self.spec, identity), encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'Record the native harness and transitive headers')
        self.commit = self.checkout.head()
        binding, _, mutations = efficacy._material(self.checkout, self.commit, self.spec, self.topology)
        self.assertEqual(set(binding['nativeSources']), {'counter.cpp', 'counter.h', 'delta.h', 'tests/test_counter.cpp'})
        baseline = efficacy.cpp.symbols((self.product / 'counter.cpp').read_bytes())
        for variant in mutations:
            mutant = efficacy.cpp.symbols(variant)
            self.assertEqual({name for name in baseline if baseline[name] != mutant[name]}, {'increment'})
        (self.product / 'counter.h').write_text('#include "../delta.h"\n', encoding='utf-8')
        self.git('add', '.')
        with self.assertRaisesRegex(ValueError, 'inside the exact snapshot'):
            efficacy.bind(self.checkout, self.checkout.text('write-tree'), self.spec, self.topology)

    def test_source_graph_admits_just_the_oracle_declaration_and_its_exact_include(self):
        identity = {'path': 'native/counter.cpp', 'symbol': 'increment'}
        next(node for node in self.topology['nodes'] if node['id'] == 'increment-function')['locator'] = identity
        (self.product / 'counter.py').write_bytes(b'if __name__ == "__main__":\n    pass\n')
        self.git('add', '--', 'counter.py')
        self.git('commit', '-qm', 'Provide the unchanged CLI entry point in the fixture baseline')
        self.commit = self.checkout.head()
        self.spec['locator'] = {'path': 'tests/test_counter.cpp', 'symbol': 'main'}
        self.spec['efficacy'].update(profile=efficacy.cpp.PROFILE, native={
            'header': 'native/counter.h', 'sources': [identity['path']], 'parameters': ['int']})
        plan = {'version': 4, 'tests': [self.spec], 'models': [{'obligation': 'increment-obligation'}],
                'architecture': {'topology': self.topology}, 'id': 'change', 'product': 'counter',
                'features': [], 'requirements': [], 'impact': {'nodes': [], 'edges': [], 'removeEdges': []}}
        (self.product / 'native').mkdir()
        source = self.product / identity['path']
        header = self.product / 'native/counter.h'
        test = self.product / self.spec['locator']['path']
        declaration = '#pragma once\n// An interface declaration.\nextern "C" int increment(int input);\n'
        implementation = '#include "counter.h"\nextern "C" int increment(int value) { return value + 1; }\n'
        header.write_bytes(declaration.encode())
        source.write_bytes(implementation.encode())
        test.write_bytes(efficacy._template(self.spec, identity).encode())
        self.git('add', '--', 'native', str(self.spec['locator']['path']))
        tree = self.checkout.text('write-tree')
        ref = {'sha256': 'a' * 64, 'receiptSha256': 'b' * 64}
        name = efficacy.source_graph.write(self.checkout, self.commit, tree, plan, ref)
        self.git('add', '--', name)
        self.assertEqual(efficacy.source_graph.check(self.checkout, self.commit, self.checkout.text('write-tree'),
                                                     plan, ref), name)
        obj = json.loads((self.product / name).read_bytes())
        self.assertEqual(set(obj['implementationPaths']), {'native/counter.h', 'native/counter.cpp', 'tests/test_counter.cpp'})
        self.assertEqual(set(obj['tests']['nodes'][0]['binding']['nativeSources']), set(obj['implementationPaths']))
        # Git staging is authoritative. A correct working copy cannot hide an unapproved declaration in the index.
        for extra in (declaration.replace('int input', 'double input'), declaration + 'extern "C" int unrelated();\n',
                      declaration + '#define hidden 1\n', declaration.replace('int input', 'int input = 1'),
                      declaration.replace('int increment', 'float increment'), declaration + 'static int state;\n',
                      declaration.replace('int increment', 'int other'), declaration.replace(';', ' { return 1; }')):
            with self.subTest(extra=extra):
                header.write_bytes(extra.encode())
                self.git('add', '--', 'native/counter.h')
                header.write_bytes(declaration.encode())
                with self.assertRaisesRegex(ValueError, 'declaration|approved signature|planned function'):
                    efficacy.source_graph.write(self.checkout, self.commit, self.checkout.text('write-tree'), plan, ref)
        self.git('add', '--', 'native/counter.h')
        (self.product / 'native/other.h').write_bytes(b'extern "C" int other(int);\n')
        self.git('add', '--', 'native/other.h')
        with self.assertRaisesRegex(ValueError, 'without architecture source locators: native/other.h'):
            efficacy.source_graph.write(self.checkout, self.commit, self.checkout.text('write-tree'), plan, ref)
        self.git('restore', '--staged', '--', 'native/other.h')
        for bad in ('#include "other.h"\n', '#define FOREIGN 1\n', '#include "counter.h"\n', 'int unmodeled;\n',
                    '#if 1\n#endif\n', 'namespace other { extern "C" int increment(int v) { return v; } }\n'):
            with self.subTest(bad=bad):
                source.write_bytes((bad + implementation).encode())
                self.git('add', '--', 'native/counter.cpp')
                with self.assertRaisesRegex(ValueError, 'declarations without architecture coverage'):
                    efficacy.source_graph.write(self.checkout, self.commit, self.checkout.text('write-tree'), plan, ref)
        for alias in ('./counter.h', 'COUNTER.h', 'native//counter.h', '../native/counter.h'):
            with self.subTest(alias=alias):
                source.write_bytes(implementation.replace('"counter.h"', '"' + alias + '"').encode())
                self.git('add', '--', 'native/counter.cpp')
                with self.assertRaisesRegex(ValueError, 'Ambiguous|declarations without architecture coverage'):
                    efficacy.source_graph.write(self.checkout, self.commit, self.checkout.text('write-tree'), plan, ref)

    def test_staged_header_can_grow_from_a_subset_of_the_two_approved_signatures(self):
        specs = []
        for node in self.topology['nodes']:
            if node['kind'] != 'function':
                continue
            symbol = {'increment-function': 'increment', 'cli-function': 'report'}[node['id']]
            locator = {'path': 'counter.cpp', 'symbol': symbol}
            node['locator'] = locator
            spec = deepcopy(self.spec)
            spec.update(id='test-' + symbol, functions=[node['id']],
                        locator={'path': f'tests/{symbol}.cpp', 'symbol': 'main'})
            spec['efficacy'].update(profile=efficacy.cpp.PROFILE,
                                    native={'header': 'counter.h', 'sources': ['counter.cpp'], 'parameters': ['int']})
            (self.product / spec['locator']['path']).write_bytes(efficacy._template(spec, locator).encode())
            specs.append(spec)
        source = (b'#include "counter.h"\nextern "C" int increment(int x) { return x + 1; }\n'
                  b'extern "C" int report(int x) { return x + 1; }\n')
        (self.product / 'counter.cpp').write_bytes(source)
        plan = {'version': 4, 'tests': specs, 'models': [{'obligation': 'increment-obligation'}],
                'architecture': {'topology': self.topology}, 'id': 'growth', 'product': 'counter',
                'features': [], 'requirements': [], 'impact': {'nodes': [], 'edges': [], 'removeEdges': []}}
        ref = {'sha256': 'a' * 64, 'receiptSha256': 'b' * 64}
        header = self.product / 'counter.h'
        once = b'#pragma once\n'
        first = b'extern "C" int increment(int);\n'
        second = b'extern "C" int report(int);\n'
        header.write_bytes(once)
        self.git('add', '.')
        self.git('commit', '-qm', 'Seed oracle implementations and existing empty header')
        for prior, admitted in ((b'', True), (first, True), (first + b'extern "C" int unrelated();\n', False),
                                (first.replace(b'(int)', b'(float)'), False)):
            with self.subTest(prior=prior):
                header.write_bytes(once + prior)
                self.git('add', '--', 'counter.h')
                baseline = self.checkout.text('write-tree')
                header.write_bytes(once + first + second)
                self.git('add', '--', 'counter.h')
                tree = self.checkout.text('write-tree')
                if admitted:
                    name = efficacy.source_graph.write(self.checkout, baseline, tree, plan, ref)
                    self.git('add', '--', name)
                    self.assertEqual(efficacy.source_graph.check(
                        self.checkout, baseline, self.checkout.text('write-tree'), plan, ref), name)
                    self.git('restore', '--staged', '--', name)
                    (self.product / name).unlink()
                else:
                    with self.assertRaisesRegex(ValueError, 'declaration|approved signature'):
                        efficacy.source_graph.write(self.checkout, baseline, tree, plan, ref)

    def test_parameterized_cpp_header_contract_accepts_unnamed_parameters_and_rejects_hidden_code(self):
        allowed = {'one': ('int', 'float', 'double'), 'zero': ()}
        valid = b'/* header */\n#pragma once\nextern "C" int one(int, float f, double);\nextern "C" int zero(void);\n'
        efficacy.cpp.check_declaration_header(valid, allowed)
        spaced = (b' \t# pragma\tonce // comment\r\n extern/*A*/"C" int\n one ( int /*n*/,'
                  b' float\t f , double\n ) ;\nextern "C" int zero( ); // last')
        efficacy.cpp.check_declaration_header(spaced, allowed)
        for bad in (valid.replace(b'float f', b'float f, int f'), valid.replace(b'double', b'int'),
                    valid + b'extern "C" int zero();', valid + b'#include "additional.h"\n',
                    valid + b'// hidden\\\nextern int extra;\n', valid.replace(b'zero(void);', b'zero(void) {return 0;}'),
                    b'#if false\n' + valid + b'#endif\n', b'namespace other { ' + valid + b'}',
                    valid + b'#define hidden 1\n', valid + b'/* unterminated'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                efficacy.cpp.check_declaration_header(bad, allowed)

    def test_other_failure_does_not_satisfy_a_negative_control(self):
        def wrong_exit(*args, **kwargs):
            result = execute_snapshot(*args, **kwargs)
            if kwargs.get('transform') is not None:
                path = Path(result['stdout'])
                path.write_bytes(b'Different failure\n')
            return result

        proof = self.proof_fixture()
        execution, result = efficacy.run(self.checkout, self.commit, self.spec, self.topology, proof,
                                         self.root / 'bad-controls', execute_snapshot=wrong_exit)
        self.assertEqual(result['original']['exitCode'], 0)
        self.assertEqual(execution['exitCode'], 1)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(result['controls']), len(self.spec['efficacy']['cases']))
        self.assertTrue(all(not item['assertionObserved'] for item in result['controls']))

    def test_process_exit_zero_before_the_final_assertion_is_not_a_pass(self):
        for expression in ('import sys; sys.exit(0)', 'import os; os._exit(0)'):
            with self.subTest(early_exit=expression):
                (self.product / 'counter.py').write_text(
                    'def increment(value):\n'
                    f'    if value == 5:\n        {expression}\n'
                    '    return value + 1\n', encoding='utf-8')
                self.git('add', 'counter.py')
                self.git('commit', '-qm', 'Interrupt the test before the second comparison')
                self.commit = self.checkout.head()
                execution, result = efficacy.run(
                    self.checkout, self.commit, self.spec, self.topology, self.proof_fixture(),
                    self.root / self.commit, execute_snapshot=execute_snapshot)
                self.assertNotEqual(execution['exitCode'], 0)
                self.assertIs(result['original']['completed'], False)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(len(result['controls']), len(self.spec['efficacy']['cases']))
                self.assertTrue(all(item['assertionObserved'] for item in result['controls']))

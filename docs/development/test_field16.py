"""Field regressions for the proof boundary and exact-source accounting."""
import importlib
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'infrastructure' / part / 'tools') for part in ('admin', 'deploy')]
import product_cpp_oracle as cpp
import workflow_entry as entry

graph_cli = importlib.import_module('dependency-graph')


def exercise(lean='available', z3='absent'):
    approval = dict(assumptions=[], approved='b', witness='w')
    sides = dict(candidate='c', negative='n')
    prepared = ({}, [('property', approval, sides)], ('model', []))
    tools = {'lean': (lean, None), 'z3': (z3, None)}
    return entry.run_checks(ROOT, 'demo', {}, prepared, tools)


def timeout():
    return subprocess.TimeoutExpired('fixture-trial', 11)


def report(status):
    return dict(status=status, solverVersion='stub', inputs={}, checks=[], tools=[])


class FormalEntry(unittest.TestCase):
    def test_lean_recovers_after_one_timeout(self):
        with patch.object(entry.architecture, 'verify', side_effect=[timeout(), {}]):
            self.assertEqual(exercise()[0]['lean'], 'passed')

    def test_recovery_keeps_original_diagnostic(self):
        with patch.object(entry.architecture, 'verify', side_effect=[timeout(), {}]):
            self.assertIn('fixture-trial', repr(exercise()[1:]))

    def test_repeated_timeout_is_distinct(self):
        with patch.object(entry.architecture, 'verify', side_effect=timeout()):
            self.assertEqual(exercise()[0]['lean'], 'timeout')

    def test_retry_budget(self):
        with patch.object(entry.architecture, 'verify', side_effect=timeout()) as run:
            exercise()
            self.assertEqual(run.call_count, 2)

    def test_permission_error_is_not_absence(self):
        with patch.object(entry.architecture, 'verify', side_effect=PermissionError('denied')):
            self.assertEqual(exercise()[0]['lean'], 'inaccessible')

    def test_no_retry_of_failed_model(self):
        with patch.object(entry.architecture, 'verify', side_effect=ValueError('bad model')) as run:
            exercise()
            self.assertEqual(run.call_count, 1)

    def test_missing_tool_leaves_debt_after_other_check(self):
        with patch.object(entry.architecture, 'verify', return_value={}):
            self.assertEqual(entry.decide(True, **exercise()[0]), 'unverified')

    def test_failed_model_precludes_debt_path(self):
        with patch.object(entry.architecture, 'verify', side_effect=ValueError('bad model')):
            self.assertEqual(entry.decide(True, **exercise()[0]), 'prepare')

    def test_z3_retries_same_variant(self):
        outcomes = [timeout(), report('covers'), report('weaker')]
        with patch.object(entry.plans, 'compare', side_effect=outcomes) as run:
            states = exercise('absent', 'available')[0]
            self.assertEqual((states['z3'], [c.args[3] for c in run.call_args_list]),
                             ('passed', ['c', 'c', 'n']))

    def test_z3_counterexample_is_not_transient(self):
        with patch.object(entry.plans, 'compare', return_value=report('weaker')):
            self.assertEqual(exercise('absent', 'available')[0]['z3'], 'counterexample')


class ExactIds(unittest.TestCase):
    def test_adjacent_decimal_values(self):
        self.assertEqual(entry.plans.decision_ids(['3373098153514000003','3373098153514000004']),
                         {3373098153514000003,3373098153514000004})

    def test_duplicate_encodings(self):
        with self.assertRaises(ValueError):
            entry.plans.decision_ids([1,'1'])

    def test_lossy_float(self):
        with self.assertRaises(ValueError):
            entry.plans.decision_ids([float(3373098153514000003)])

    def test_phantom_include(self):
        raw = b'auto s = R"(\n#include "missing.h"\n)";'
        self.assertEqual(cpp.dependencies(['app.cpp'],{'app.cpp':raw}.__getitem__),{'app.cpp':raw})


class Snapshot(unittest.TestCase):
    def test_missing_input_identifies_exact_revision(self):
        sha = graph_cli.git(ROOT, 'rev-parse', 'HEAD').stdout.decode().strip()
        with self.assertRaisesRegex(ValueError, sha):
            graph_cli.blob(ROOT, sha, 'missing field fixture/contract.json')


class RawLiteral(unittest.TestCase):
    unit = (b'const char* text = R"abcdefghijklmnop("} //\n'
            b'int phantom(){ return 0; }\n)abcdefghijklmnop";\n'
            b'inline int actual(int x){return x;}')

    def test_only_real_function_is_accounted(self):
        self.assertEqual(set(cpp.symbols(self.unit)), {'actual', '<translation-unit>'})

    def test_raw_payload_edit_is_accounted(self):
        after = self.unit.replace(b'phantom', b'other')
        self.assertNotEqual(cpp.symbols(self.unit)['<translation-unit>'],
                            cpp.symbols(after)['<translation-unit>'])

    def test_raw_string_in_function_is_accounted(self):
        src = b'const char* msg(){return R"%%(})%%";}'
        self.assertNotEqual(cpp.symbols(src)['msg'], cpp.symbols(src.replace(b'}', b'{', 1))['msg'])

    def test_excess_delimiter_rejected(self):
        with self.assertRaises(ValueError):
            cpp.symbols(self.unit.replace(b'abcdefghijklmnop', b'abcdefghijklmnopq'))

    def test_wrong_closer_rejected(self):
        with self.assertRaises(ValueError):
            cpp.symbols(b'auto text = R"xx(body)yy";')


if __name__ == '__main__':
    unittest.main()

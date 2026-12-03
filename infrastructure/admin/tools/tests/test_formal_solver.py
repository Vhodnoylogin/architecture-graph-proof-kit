"""Contracts for the formal worker; semantic checks additionally require the pinned Z3 environment."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


REPO = Path(__file__).resolve().parents[4]
WORKER = REPO / "infrastructure/deploy/tools/formal_solver.py"
DECISIONS = REPO / "infrastructure/admin/tools/decision_store.py"


def load_tool(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


formal_solver = load_tool(WORKER)
formal_runtime = load_tool(WORKER.with_name("formal_runtime.py"))
SOLVER_PYTHON = formal_runtime.installed(REPO) or (sys.executable if importlib.util.find_spec("z3") else None)


class WorkerSyntaxTests(unittest.TestCase):
    def test_smt_comments_strings_and_quoted_symbols_do_not_create_commands(self):
        source = '''; (include "anything")
            (declare-fun f (Int) Int)
            (declare-const |a;()| Int)
            (assert (= (f |a;()|) 0))
            (assert (= "with ""quotes"" and (exit)" "with ""quotes"" and (exit)"))
        '''
        self.assertEqual(formal_solver.assertion_count(source), 2)

    def test_unknown_top_level_commands_are_rejected(self):
        for command in ('(include "sample")', '(set-option :timeout 0)', '(check-sat)', '(get-model)', '(exit)'):
            with self.subTest(command=command), self.assertRaises(ValueError):
                formal_solver.assertion_count("(assert true); split commands\n" + command)

    def test_malformed_or_unbounded_forms_are_rejected(self):
        for source in ('', '(declare-const x Int)', '(assert true', '(assert true))', '(assert |x)', 'true',
                       '(assert true)' * (formal_solver.MAX_COMMANDS + 1),
                       '(assert ' + '(not ' * formal_solver.MAX_DEPTH + 'false' + ')' * (formal_solver.MAX_DEPTH + 1)):
            with self.subTest(source=source[:40]), self.assertRaises(ValueError):
                formal_solver.assertion_count(source)

    def test_decision_literals_are_read_without_executing_module(self):
        source = DECISIONS.read_text(encoding="utf-8") + '\nraise RuntimeError("must not execute")\n'
        edges = formal_solver.decision_edges(source)
        self.assertIn(("accepted", "superseded"), edges)
        self.assertNotIn(("superseded", "accepted"), edges)
        self.assertEqual(len(edges), 6)

    def test_decision_literal_rejects_dynamic_rhs_and_duplicate_keys(self):
        source = DECISIONS.read_text(encoding="utf-8")
        for bad in (source.replace('"rejected": set()', '"rejected": globals()'),
                    source.replace('"rejected": set()', '"superseded": set()'),
                    source + '\nTRANSITIONS = {}\n'):
            with self.assertRaises(ValueError):
                formal_solver.decision_edges(bad)

    def test_request_validates_exact_fields_bounds_and_nul(self):
        for request in ({"source": "(assert true)", "timeoutMs": True}, {"source": "(assert true)", "timeoutMs": 0},
                        {"source": "(assert true)", "timeoutMs": formal_solver.MAX_TIMEOUT_MS + 1},
                        {"source": "\x00", "timeoutMs": 1}, {"source": "; comment\f", "timeoutMs": 1},
                        {"source": "Ж" * formal_solver.MAX_SOURCE_BYTES, "timeoutMs": 1},
                        {"source": "(assert true)", "decisionSource": "", "timeoutMs": 1}):
            with self.assertRaises(ValueError):
                formal_solver.solve_request(None, request)

    def test_unavailable_import_has_its_own_exit_code(self):
        worker = subprocess.run([sys.executable, "-I", "-S", str(WORKER)], capture_output=True, timeout=10)
        self.assertEqual(worker.returncode, 3, worker.stderr)
        self.assertFalse(worker.stdout)

    @patch.object(formal_solver.time, "monotonic", return_value=0)
    def test_unknown_is_not_reported_as_proof(self, _clock):
        z3 = Mock(sat=object(), unsat=object())
        solver = z3.Solver.return_value
        solver.reason_unknown.return_value = "resource limit"
        unknown = object()
        for outcomes, phase in (([unknown], "premise"), ([z3.sat, unknown], "negated conclusion")):
            with self.subTest(phase=phase):
                solver.check.side_effect = outcomes
                status, detail = formal_solver.implication(z3, [], object(), 1500, str)
                self.assertEqual(status, "unknown")
                self.assertIn(phase, detail)


@unittest.skipUnless(SOLVER_PYTHON, "install pinned Z3 to run semantic worker tests")
class WorkerProcessTests(unittest.TestCase):
    def run_worker(self, **payload):
        worker = subprocess.run([SOLVER_PYTHON, "-I", str(WORKER)], input=json.dumps({"timeoutMs": 1500, **payload}),
                                capture_output=True, text=True, encoding="utf-8", check=True, timeout=10)
        self.assertFalse(worker.stderr, worker.stderr)
        self.assertEqual(worker.stdout.count("\n"), 1)
        result = json.loads(worker.stdout)
        self.assertEqual(set(result), {"status", "detail", "solverVersion"})
        self.assertRegex(result["solverVersion"], r"^\d+\.\d+\.\d+$")
        return result

    def test_smt_classifies_proof_counterexample_and_unsatisfiable_premises(self):
        declaration = "(declare-const x Int) "
        for statements, status in (
            ("(assert (> x 1)) (assert (> x 0))", "proved"),
            ("(assert (> x 1)) (assert (> x 3))", "counterexample"),
            ("(assert (> x 1)) (assert (< x 0)) (assert false)", "inconsistent"),
            ("(assert true)", "proved"),
        ):
            with self.subTest(status=status, statements=statements):
                actual = self.run_worker(source=declaration + statements)
                self.assertEqual(actual["status"], status, actual)

    def test_smt_rejects_nonboolean_assertion_and_disallowed_commands(self):
        for source in ('(assert 1)', '(assert true) (check-sat)'):
            with self.subTest(source=source):
                self.assertEqual(self.run_worker(source=source)["status"], "invalid")

    def test_decision_pilot_detects_backward_and_terminal_edges(self):
        source = DECISIONS.read_text(encoding="utf-8")
        self.assertEqual(self.run_worker(decisionSource=source)["status"], "proved")
        for original, replacement, witness in (
            ('"accepted": {"superseded"}', '"accepted": {"superseded", "proposed"}', 'accepted -> proposed'),
            ('"rejected": set()', '"rejected": {"superseded"}', 'rejected -> superseded'),
        ):
            with self.subTest(witness=witness):
                actual = self.run_worker(decisionSource=source.replace(original, replacement))
                self.assertEqual(actual["status"], "counterexample", actual)
                self.assertIn(witness, actual["detail"])

    def test_empty_decision_edge_relation_cannot_pass_vacuously(self):
        states = ", ".join(map(repr, formal_solver.RANKS))
        graph = ", ".join(f"{name!r}: set()" for name in formal_solver.RANKS)
        source = f"STATUSES = ({states})\nTRANSITIONS = {{{graph}}}\n"
        self.assertEqual(self.run_worker(decisionSource=source)["status"], "inconsistent")


if __name__ == "__main__":
    unittest.main()

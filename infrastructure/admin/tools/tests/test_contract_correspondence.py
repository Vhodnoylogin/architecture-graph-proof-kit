from hashlib import sha256
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "infrastructure/deploy/tools"))
import contract_correspondence as correspondence


DOMAIN = "(declare-const calls Int)\n(assert (>= calls 1))"
APPROVED = "(<= calls 3)"
WITNESS = "(= calls 3)"
SOLVER_PYTHON = correspondence.formal_runtime.installed(REPO) or (
    sys.executable if importlib.util.find_spec("z3") else None
)


class ModeAndSyntaxTests(unittest.TestCase):
    def test_disabled_preserves_input_identity_without_opening_runtime(self):
        with patch.object(correspondence.formal_runtime, "installed") as installed:
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS, mode="off")
        installed.assert_not_called()
        self.assertEqual(result["status"], "disabled")
        self.assertEqual(result["checks"], {})
        self.assertEqual(result["inputs"]["approved"], sha256(APPROVED.encode()).hexdigest())

    def test_input_cannot_add_commands_through_a_term_or_prelude(self):
        inputs = (
            (DOMAIN, "true) (declare-const injected Bool", APPROVED, WITNESS),
            (DOMAIN + "\n(check-sat)", APPROVED, APPROVED, WITNESS),
            (DOMAIN + "\n(assert", APPROVED, APPROVED, WITNESS),
        )
        with patch.object(correspondence.formal_runtime, "installed") as installed:
            for arguments in inputs:
                with self.subTest(arguments=arguments):
                    self.assertEqual(correspondence.compare(REPO, *arguments)["status"], "invalid")
        installed.assert_not_called()

    def test_unavailable_and_timeout_do_not_create_coverage(self):
        args = (REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        with (patch.object(correspondence.formal_runtime, "configured", return_value=None),
              patch.object(correspondence.formal_runtime, "installed", return_value=None)):
            self.assertEqual(correspondence.compare(*args)["status"], "unavailable")
        with (patch.object(correspondence.formal_runtime, "installed", return_value=sys.executable),
              patch.object(correspondence, "run_worker", side_effect=subprocess.TimeoutExpired("worker", 1))):
            self.assertEqual(correspondence.compare(*args)["status"], "unknown")

    def test_worker_cannot_override_input_identity(self):
        worker = Mock(returncode=0, stdout='{"status":"covers","inputs":{}}')
        with (patch.object(correspondence.formal_runtime, "installed", return_value=sys.executable),
              patch.object(correspondence, "run_worker", return_value=worker)):
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["inputs"]["approved"], sha256(APPROVED.encode()).hexdigest())

    def test_only_a_process_timeout_is_retried_with_identical_inputs(self):
        version = correspondence.formal_runtime.package_version().rsplit('.', 1)[0]
        worker = Mock(returncode=0, stdout=f'{{"status":"covers","solverVersion":"{version}","checks":{{}}}}')
        timed_out = subprocess.TimeoutExpired('worker', 7)
        with (patch.object(correspondence.formal_runtime, 'configured', return_value=None),
              patch.object(correspondence.formal_runtime, 'installed', return_value=sys.executable),
              patch.object(correspondence, 'run_worker', side_effect=[timed_out, worker]) as run):
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        self.assertEqual(result['status'], 'covers')
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0], run.call_args_list[1])

        with (patch.object(correspondence.formal_runtime, 'configured', return_value=None),
              patch.object(correspondence.formal_runtime, 'installed', return_value=sys.executable),
              patch.object(correspondence, 'run_worker', side_effect=timed_out) as run):
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(run.call_count, 2)

        unknown = Mock(returncode=0, stdout=f'{{"status":"unknown","solverVersion":"{version}","checks":{{}}}}')
        with (patch.object(correspondence.formal_runtime, 'configured', return_value=None),
              patch.object(correspondence.formal_runtime, 'installed', return_value=sys.executable),
              patch.object(correspondence, 'run_worker', return_value=unknown) as run):
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(run.call_count, 1)

        failed = Mock(returncode=1)
        with (patch.object(correspondence.formal_runtime, 'configured', return_value=None),
              patch.object(correspondence.formal_runtime, 'installed', return_value=sys.executable),
              patch.object(correspondence, 'run_worker', return_value=failed) as run):
            result = correspondence.compare(REPO, DOMAIN, APPROVED, APPROVED, WITNESS)
        self.assertEqual(result['status'], 'invalid')
        self.assertEqual(run.call_count, 1)


@unittest.skipUnless(SOLVER_PYTHON, "install pinned Z3 to compare semantic properties")
class SemanticCoverageTests(unittest.TestCase):
    def compare(self, candidate, *, domain=DOMAIN, approved=APPROVED, witness=WITNESS):
        with patch.object(correspondence.formal_runtime, "installed", return_value=SOLVER_PYTHON):
            return correspondence.compare(REPO, domain, approved, candidate, witness)

    def test_equivalent_candidate_covers_the_original_in_common_vocabulary(self):
        result = self.compare("(not (>= calls 4))")
        self.assertEqual(result["status"], "covers", result)
        self.assertEqual({key: value["status"] for key, value in result["checks"].items()},
                         {"domain": "sat", "witness": "sat", "sensitivity": "sat", "weakness": "unsat"})
        self.assertEqual(result["scope"], "abstract-goal-implication")

    def test_trivial_and_weaker_theorems_omit_the_required_retry_limit(self):
        for candidate in ("true", "(<= calls 4)"):
            with self.subTest(candidate=candidate):
                result = self.compare(candidate)
                self.assertEqual(result["status"], "weaker", result)
                self.assertIn("calls", result["checks"]["weakness"]["counterexample"])

    def test_unsatisfiable_domain_and_nonboolean_terms_fail(self):
        result = self.compare(APPROVED, domain=DOMAIN + "\n(assert (< calls 1))")
        self.assertEqual(result["status"], "inconsistent_domain", result)
        self.assertEqual(self.compare("calls")["status"], "invalid")

    def test_candidate_cannot_exclude_the_required_positive_witness(self):
        for candidate in ("false", "(<= calls 2)"):
            with self.subTest(candidate=candidate):
                result = self.compare(candidate)
                self.assertEqual(result["status"], "unreachable_witness", result)

    def test_circular_domain_cannot_make_the_target_insensitive(self):
        result = self.compare("true", domain=DOMAIN + f"\n(assert {APPROVED})")
        self.assertEqual(result["status"], "insensitive", result)
        self.assertEqual(result["checks"]["sensitivity"]["status"], "unsat")

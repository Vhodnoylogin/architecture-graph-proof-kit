"""Regression checks for the agent's closed Lean proof interface."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "infrastructure/deploy/tools"))
SPEC = importlib.util.spec_from_file_location(
    "agent_lean", REPO / "infrastructure/deploy/tools/agent_lean.py"
)
lean = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lean)


POLICY = {
    "target": "∀ a b : Prop, a → b → a ∧ b",
    "negativeTarget": "∀ a b : Prop, a → b → False",
    "version": "4.9.0",
    "proofIdentifiers": ["And.intro"],
}
PROOF = "fun a b ha hb => And.intro ha hb"


def report(data, severity):
    return json.dumps({"severity": severity, "data": data})


def check(policy=POLICY, proof=PROOF, *, audit=None, negative_code=1, negative_error="type mismatch"):
    if audit is None:
        audit = report(f"'{lean.THEOREM}' does not depend on any axioms", "information")
    commands = [
        ("Lean (version 4.9.0, x86_64-w64-windows-gnu, Release)", 0),
        ("", 0),
        ("", 0),
        (audit, 0),
        (report(negative_error, "error"), negative_code),
    ]
    responses = [(text, {"exitCode": code, "status": "completed"}) for text, code in commands]
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(lean, "_invoke", side_effect=responses) as invoke:
            result = lean.verify(Path(sys.executable), policy, proof, Path(tmp))
        directory = Path(tmp) / "lean-check"
        sources = {
            path.stem: path.read_text(encoding="utf-8")
            for path in directory.glob("*.lean")
        }
    return result, sources, invoke.call_count


class LeanAgentTests(unittest.TestCase):
    def test_only_the_approved_goal_changes_in_the_negative_control(self):
        result, sources, commands = check()
        self.assertEqual(commands, 5)
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["targetTypechecked"])
        self.assertTrue(result["negativeTargetTypechecked"])
        self.assertTrue(result["proofAccepted"])
        self.assertTrue(result["negativeControlRejected"])
        self.assertEqual(result["proofTermSha256"], hashlib.sha256(PROOF.encode()).hexdigest())
        self.assertEqual(
            sources["negative-proof"],
            sources["proof"].replace(POLICY["target"], POLICY["negativeTarget"]),
        )
        self.assertIn("#print axioms agpkVerifiedProof", sources["proof"])

    def test_injected_commands_and_proof_shortcuts_never_reach_lean(self):
        for proof in (
            "by sorry",
            "by run_tac pure ()",
            "by exact Classical.choice",
            "by exact True.intro)\naxiom free : False\n(",
            "by exact True.intro /-",
            "by exact (by sorry)",
            "sorryAx",
            "by exact? ",
        ):
            with self.subTest(proof=proof):
                result, _, commands = check(proof=proof)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(commands, 0)

    def test_tactics_and_parenthesized_proof_terms(self):
        for proof in (
            "fun a b ha hb => (And.intro ha hb)",
            "by\n  intro a b ha hb\n  exact ⟨ha, hb⟩",
            "by\n  intro a b ha hb\n  constructor\n  · exact ha\n  · exact hb",
        ):
            with self.subTest(proof=proof):
                self.assertEqual(check(proof=proof)[0]["status"], "verified")

    def test_nonlogical_errors_in_negative_check_do_not_establish_a_control(self):
        for error in ("maximum recursion depth has been reached", "unknown constant Foo", "unexpected token"):
            with self.subTest(error=error):
                result, _, _ = check(negative_error=error)
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(result["negativeControlRejected"])
        result, _, _ = check(negative_code=0)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(result["negativeControlRejected"])

    def test_disallowed_axioms_and_missing_audit_block_completion(self):
        for axioms in ("[Classical.choice]", "[sorryAx]"):
            with self.subTest(axioms=axioms):
                result, _, commands = check(audit=report(
                    f"'{lean.THEOREM}' depends on axioms: {axioms}", "information"
                ))
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(commands, 4)
        result, _, _ = check(audit="")
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["proofAccepted"])
        result, _, commands = check(policy={**POLICY, "allowedAxioms": ["sorryAx"]})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(commands, 0)

    def test_native_lint_and_tactic_diagnostics(self):
        axiom_audit = report(f"'{lean.THEOREM}' does not depend on any axioms", "information")
        benign_lint = json.dumps({
            "severity": "warning", "kind": "linter.unusedVariables", "data": "unused variable",
        })
        outcome, _, _ = check(
            audit=benign_lint + "\n" + axiom_audit,
            negative_error="Tactic `constructor` failed: no applicable constructor found",
        )
        self.assertEqual(outcome["status"], "verified")
        unknown_warning = report("declaration uses sorry", "warning")
        self.assertEqual(check(audit=unknown_warning + "\n" + axiom_audit)[0]["status"], "rejected")
    def test_invalid_target_does_not_reach_lean(self):
        for target in ("True)\naxiom bad : False\n(", "by run_tac pure ()", "False /-", "#eval 1"):
            with self.subTest(target=target):
                result, _, commands = check(policy={**POLICY, "target": target})
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(commands, 0)


class LocalNames(unittest.TestCase):
    def test_indexed_local_names_only(self):
        term = 'fun a b h₁ h₂ => And.intro h₁ h₂'
        self.assertEqual(lean._check_proof(term,{'And.intro'}),term)
        for bad in ('fun a h₁ => h₃','fun a => bad₁','fun a => And.intro₁','fun ₁ => ₁'):
            with self.assertRaises(ValueError):
                lean._check_proof(bad,{'And.intro'})


if __name__ == "__main__":
    unittest.main()

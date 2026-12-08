"""Regressions for the sequencing and trust boundaries of local agent proposals."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "deploy" / "tools"))

import agent_workflow as workflow


RESEARCH = {
    "proofTerm": "fun P h => h",
    "assumptions": ["The proposition is abstract."],
    "graphProposal": {
        "nodes": [{"id": "example", "kind": "product"}, {"id": "safe-result", "kind": "feature"}],
        "edges": [{"relation": "belongs-to", "source_id": "safe-result", "target_id": "example"}],
    },
}
DEVELOPMENT = {"rationale": "Apply the requirement.", "files": [{"path": "feature.py", "content": "limit = 2\n"}]}
CRITIC = {"verdict": "ready", "findings": []}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.checkout = self.root / "product"
        self.checkout.mkdir()
        self.git("init", "-q")
        self.source = self.checkout / "feature.py"
        self.source.write_bytes(b"limit = 1\n")
        self.git("add", "--", "feature.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        self.baseline = self.git("rev-parse", "HEAD").decode("ascii").strip()
        self.task_path = self.root / "task.json"
        self.task = {
            "version": 1, "id": "bounded-proposal", "product": "example",
            "objective": "Increase the limit.", "acceptance": "Check the boundary.", "baseline": self.baseline,
            "inputs": ["feature.py"], "allowedChanges": ["feature.py"],
            "lean": {"target": "∀ P : Prop, P → P", "negativeTarget": "∀ P : Prop, P → False", "proofIdentifiers": []},
            "graphScope": {"example": "product", "safe-result": "feature"},
            "journal": {"gitCommit": self.baseline, "doltRevision": "0" * 32},
        }
        self.calls = []
        self.outputs = copy.deepcopy({"researcher": RESEARCH, "developer": DEVELOPMENT, "critic": CRITIC})
        self.profiles = {role: role for role in workflow.ROLES}
        self.runs = self.root / "runs"

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.checkout, check=True, capture_output=True).stdout

    def infer(self, role, system, prompt, schema):
        self.calls.append(role)
        self.assertEqual(system, workflow.SYSTEMS[role])
        self.assertEqual(schema, workflow.SCHEMAS[role])
        data = json.loads(prompt)
        self.assertEqual(data["task"]["baseline"], self.baseline)
        self.assertEqual(data["source"]["feature.py"], "limit = 1\n")
        if role == "researcher":
            self.assertNotIn("negativeTarget", data["lean"])
        if role == "critic":
            self.assertEqual(data["proposedFiles"][0]["content"], "limit = 2\n")
            self.assertNotIn("rationale", data)
        return self.outputs[role], {"fixtureModel": role}

    def verify(self, term, policy, run_dir):
        self.calls.append("lean")
        self.assertEqual(term, RESEARCH["proofTerm"])
        self.assertEqual(policy, self.task["lean"])
        self.assertTrue((run_dir / "researcher-response.json").is_file())
        return {
            "status": "verified", "method": "lean-kernel", "targetTypechecked": True,
            "negativeTargetTypechecked": True, "proofAccepted": True, "negativeControlRejected": True,
            "proofTermSha256": hashlib.sha256(term.encode()).hexdigest(),
            "policySha256": hashlib.sha256(workflow.graph.compact(policy).encode()).hexdigest(),
        }

    def evaluate(self, *, infer=None, verify=None, runs=None):
        self.task_path.write_bytes(json.dumps(self.task, ensure_ascii=False, indent=2).encode("utf-8"))
        return workflow.run_task(self.task_path, self.checkout, runs or self.runs, self.profiles,
                                 infer or self.infer, verify or self.verify)

    def test_verified_replacements_remain_proposals(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "pending-review")
        self.assertEqual(self.calls, list(workflow.STAGES))
        self.assertEqual(result["declaredJournal"], self.task["journal"])
        self.assertEqual(result["inputs"]["feature.py"]["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(self.source.read_bytes(), b"limit = 1\n")
        self.assertFalse(self.git("status", "--porcelain"))
        receipt_path = Path(result.pop("receiptPath"))
        self.assertEqual(json.loads(receipt_path.read_bytes()), result)
        for name, digest in result["artifacts"].items():
            self.assertEqual(hashlib.sha256((receipt_path.parent / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(result["taskSha256"], result["artifacts"]["task.json"])

    def test_proof_must_cover_exact_term_and_negative_control(self):
        def different_proof(term, policy, run_dir):
            return {**self.verify(term, policy, run_dir), "proofTermSha256": "1" * 64}

        rejected = self.evaluate(verify=different_proof)
        self.assertEqual(rejected["status"], "blocked")
        self.assertEqual(rejected["stages"]["lean"]["status"], "blocked")
        self.assertEqual(rejected["stages"]["developer"]["status"], "not-run")
        self.assertEqual(self.calls, ["researcher", "lean"])
        self.assertIn("lean-receipt.json", rejected["artifacts"])
        self.calls.clear()
        retried = self.evaluate()
        self.assertEqual(retried["status"], "pending-review")
        self.assertNotEqual(rejected["receiptPath"], retried["receiptPath"])

    def test_graph_proposal_must_preserve_endpoint_types(self):
        self.outputs["researcher"]["graphProposal"]["edges"][0]["relation"] = "calls"
        result = self.evaluate()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.calls, ["researcher"])
        self.assertIn("researcher-response.json", result["artifacts"])

    def test_required_graph_links_cannot_be_omitted(self):
        self.task["requiredEdges"] = copy.deepcopy(RESEARCH["graphProposal"]["edges"])
        self.outputs["researcher"]["graphProposal"]["edges"].clear()
        rejected = self.evaluate()
        self.assertEqual(rejected["status"], "blocked")
        self.assertEqual(self.calls, ["researcher"])
        self.assertIn("required relations", (Path(rejected["receiptPath"]).parent / "diagnostic.json").read_text())
        self.outputs["researcher"] = copy.deepcopy(RESEARCH)
        self.assertEqual(self.evaluate()["status"], "pending-review")

    def test_developer_cannot_propose_unapproved_files(self):
        self.outputs["developer"]["files"][0]["path"] = "unapproved.py"
        result = self.evaluate()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.calls, ["researcher", "lean", "developer"])
        self.assertIn("developer-response.json", result["artifacts"])
        self.assertNotIn("development-proposal.json", result["artifacts"])

    def test_critic_notes_can_preserve_a_blocking_verdict(self):
        self.outputs["critic"] = {
            "verdict": "revise",
            "findings": [{"severity": "blocking", "path": "feature.py", "detail": "Missing boundary case."}],
        }
        self.assertEqual(self.evaluate()["status"], "revision-requested")

    def test_changed_baseline_blocks_high_level_handoff(self):
        def drift(role, *args):
            inferred = self.infer(role, *args)
            if role == "critic":
                self.source.write_bytes(b"limit = 3\n")
            return inferred

        result = self.evaluate(infer=drift)
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["stages"]["critic"]["status"], "completed")
        self.assertEqual(self.source.read_bytes(), b"limit = 3\n")

    def test_runtime_failure_keeps_completed_evidence(self):
        class FailedRuntime(ValueError):
            provenance = {"failureCode": "timeout"}

        def failure(role, *args):
            if role == "developer":
                raise FailedRuntime("Timed out")
            return self.infer(role, *args)

        result = self.evaluate(infer=failure)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stages"]["developer"]["runtime"], {"failureCode": "timeout"})
        self.assertIn("lean-receipt.json", result["artifacts"])

    def test_run_output_must_stay_outside_checkout(self):
        with self.assertRaisesRegex(ValueError, "outside the source checkout"):
            self.evaluate(runs=self.checkout / "local")
        self.assertFalse((self.checkout / "local").exists())


if __name__ == "__main__":
    unittest.main()

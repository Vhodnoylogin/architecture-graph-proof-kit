"""Regressions for the sequencing and trust boundaries of local agent proposals."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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

    def test_windows_worker_git_does_not_allocate_a_console(self):
        no_window = 0x08000000
        source = workflow.Source(self.checkout, self.baseline)
        with (
            patch.object(subprocess, "CREATE_NO_WINDOW", no_window, create=True),
            patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run,
        ):
            source.run("rev-parse", "HEAD")
        self.assertEqual(run.call_args.kwargs["creationflags"], no_window)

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

    def store_source(self, raw):
        self.git("config", "core.autocrlf", "false")
        self.source.write_bytes(raw)
        self.git("add", "--", "feature.py")
        self.git("-c", "user.name=Fixture", "-c", "user.email=f@example.invalid", "commit", "-qm", "source")
        self.task["baseline"] = self.baseline = self.git("rev-parse", "HEAD").decode().strip()

    def test_slices_reconstruct_exact_full_files_without_sending_private_bytes(self):
        hidden = b"unselected-sentinel0123456789\r\n" * 1000
        tail = "final line ø".encode()
        original = b"start\r\nold\r\n" + hidden + tail
        self.store_source(original)
        self.assertGreater(len(original), workflow.MAX_CONTEXT_BYTES)
        self.assertEqual(self.evaluate()["status"], "blocked")
        self.assertEqual(self.calls, [])
        self.task["sourceSlices"] = {"feature.py": [[2, 2], [1003, 1003]]}
        self.task["allowedChanges"].append("new.py")
        edits = [{"path": "feature.py", "part": 2, "content": "new tail ø"},
                 {"path": "feature.py", "part": 1, "content": "new\r\nextra\r\n"},
                 {"path": "new.py", "part": 0, "content": "created\n"}]
        expected = b"start\r\nnew\r\nextra\r\n" + hidden + "new tail ø".encode()
        digest = lambda raw: hashlib.sha256(raw).hexdigest()

        def infer(role, system, prompt, schema):
            self.calls.append(role)
            self.assertLess(len(prompt.encode()), workflow.MAX_CONTEXT_BYTES)
            self.assertNotIn("unselected-sentinel", prompt)
            data = json.loads(prompt)
            self.assertEqual(data["source"]["feature.py"], {"parts": [
                {"part": 1, "startLine": 2, "endLine": 2, "content": "old\r\n"},
                {"part": 2, "startLine": 1003, "endLine": 1003, "content": tail.decode()}],
                "blobSha256": digest(original)})
            if role == "developer":
                self.assertEqual(schema, workflow.PATCH_SCHEMA)
                return {"edits": edits, "rationale": "Update selected parts."}, {"fixture": role}
            if role == "critic":
                self.assertEqual(data["proposedEdits"], edits)
                self.assertEqual(data["fileHashes"][0], {"path": "feature.py", "beforeSha256": digest(original),
                                                         "afterSha256": digest(expected)})
            return self.outputs[role], {"fixture": role}

        result = self.evaluate(infer=infer)
        self.assertEqual(result["status"], "pending-review")
        self.assertEqual(self.calls, list(workflow.STAGES))
        folder = Path(result["receiptPath"]).parent
        self.assertEqual(json.loads((folder / "source-blobs.json").read_bytes()), {"feature.py": original.decode()})
        files = json.loads((folder / "development-proposal.json").read_bytes())["files"]
        self.assertEqual(files[0]["content"].encode(), expected)
        self.assertEqual(files[1]["beforeSha256"], None)
        self.assertEqual(files[1]["content"], "created\n")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(self.git("status", "--porcelain"))

    def test_reject_invalid_slice_scopes_bounds_and_response_parts(self):
        for invalid in ({"absent.py": [[1, 1]]}, {"feature.py": [[1, 3], [3, 4]]},
                        {"feature.py": [[True, 1]]}, {"feature.py": []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.task["sourceSlices"] = invalid
                self.evaluate()
        self.task["sourceSlices"] = {"feature.py": [[2, 2]]}
        self.assertEqual(self.evaluate()["status"], "blocked")
        self.assertEqual(self.calls, [])
        self.task["sourceSlices"] = {"feature.py": [[1, 1]]}
        bases = {}
        _, refs = workflow.Source(self.checkout, self.baseline).inputs(self.task, bases=bases)
        edit = {"path": "feature.py", "part": 1, "content": "limit = 2\n"}
        for changes in ([{**edit, "part": 0}], [{**edit, "part": 2}], [edit, edit],
                        [{**edit, "content": "limit = 1\n"}], [{**edit, "path": "outside.py"}]):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                workflow._development({"edits": changes, "rationale": "Change the limit."}, ["feature.py"], refs,
                                      slices=self.task["sourceSlices"], bases=bases)
        with self.assertRaisesRegex(ValueError, "Unapproved"):
            workflow._development({"edits": [edit], "rationale": "Do it."}, ["new.py"], refs,
                                  slices=self.task["sourceSlices"], bases=bases)

    def test_actual_serialized_prompt_budget_includes_escaped_source(self):
        self.store_source(b'\\' * 12500 + b'\n')
        self.task["sourceSlices"] = {"feature.py": [[1, 1]]}
        result = self.evaluate()
        self.assertEqual(self.calls, [])
        self.assertEqual(result["stages"]["researcher"]["status"], "blocked")
        diagnostic = Path(result["receiptPath"]).with_name("diagnostic.json")
        self.assertIn("serialized researcher", json.loads(diagnostic.read_bytes())["detail"])

    def test_committed_lfs_pointer_never_reaches_inference_even_if_worktree_materialized(self):
        self.source.write_text('version https://git-lfs.github.com/spec/v1\noid sha256:'+'a'*64+'\nsize 3\n')
        self.git('add','--','feature.py')
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','pointer')
        self.baseline=self.git('rev-parse','HEAD').decode('ascii').strip();self.task['baseline']=self.baseline
        result=self.evaluate()
        self.assertEqual(result['status'],'blocked');self.assertEqual(self.calls,[])
        self.source.write_bytes(b'actual materialized bytes')
        with self.assertRaisesRegex(ValueError,'Committed Git LFS pointer cannot be used as agent source'):
            workflow.Source(self.checkout,self.baseline).inputs(self.task)
        self.assertEqual(self.calls,[])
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

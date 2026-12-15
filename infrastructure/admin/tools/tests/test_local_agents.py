"""Check the local-agent journal's exact snapshot and portable evidence contract."""

import argparse
import copy
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[3] / "deploy" / "tools"
sys.path.insert(0, str(TOOLS))

from agent_capture import portable_receipt
from agent_workflow import ROLES, run_task
import dependency_graph as graph
from temp_support import LongPathTemporaryDirectory


CLI = runpy.run_path(str(TOOLS / "local-agents.py"))
TOOL_NAMES = ("local-agents.py", "agent_runtime.py", "agent_workflow.py", "agent_lean.py", "agent_capture.py")


class CaptureTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.journal = self.root / "journal"
        self.journal.mkdir()
        self.pin = "a" * 32
        self.git(self.journal, "init", "-q", "--initial-branch=projects/demo")
        path = self.journal / "projects/demo/index/dolt-head.json"
        path.parent.mkdir(parents=True)
        self.write(path, {"version": 1, "commit": self.pin})
        self.commit(self.journal)
        self.product = self.root / "product"
        self.product.mkdir()
        self.git(self.product, "init", "-q")
        (self.product / "app.py").write_bytes(b"flag = False\n")
        self.commit(self.product)
        self.task = self.root / "task.json"
        self.recipe = CLI["read_object"](CLI["RECIPE_FILE"])
        self.write(
            self.task,
            {"version": 1, "id": "fixture", "product": "app", "objective": "Enable the flag.",
             "baseline": self.git(self.product, "rev-parse", "HEAD"), "inputs": ["app.py"],
             "allowedChanges": ["app.py"], "graphScope": {"app": "product"},
             "lean": {"target": "True", "negativeTarget": "False", "version": self.recipe["lean"]["version"]},
             "journal": {"gitCommit": self.git(self.journal, "rev-parse", "HEAD"), "doltRevision": self.pin}},
        )
        result = run_task(self.task, self.product, self.root / "runs", {role: role for role in ROLES},
                          self.infer, self.verify)
        self.assertEqual(result["status"], "pending-review")
        self.receipt = Path(result.pop("receiptPath"))
        self.record = result
        self.execution = self.receipt.with_name("execution.json")
        self.save_run()
        self.args = argparse.Namespace(receipt=self.receipt, journal_checkout=self.journal, project="demo")

    @staticmethod
    def git(checkout, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        return subprocess.check_output(["git", *args], cwd=checkout, env=env, encoding="utf-8").strip()

    def commit(self, checkout, *args):
        self.git(checkout, "add", ".")
        self.git(checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "fixture", *args)

    def save_run(self):
        self.write(self.receipt, self.record)
        self.write(self.execution, {
            "version": 1,
            "receiptSha256": CLI["sha256"](self.receipt),
            "recipe": self.recipe,
            "toolSha256": {name: CLI["sha256"](TOOLS / name) for name in TOOL_NAMES},
        })

    @staticmethod
    def write(path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    @staticmethod
    def verify(term, policy, _directory):
        return {
            "status": "verified", "method": "lean-kernel", "targetTypechecked": True,
            "negativeTargetTypechecked": True, "proofAccepted": True, "negativeControlRejected": True,
            "proofTermSha256": graph.digest(term.encode()), "policySha256": graph.digest(graph.compact(policy).encode()),
            "leanVersion": policy["version"], "leanExecutableSha256": "d" * 64,
        }

    def infer(self, role, *_):
        responses = {
            "researcher": {"proofTerm": "True.intro", "assumptions": [],
                           "graphProposal": {"nodes": [{"id": "app", "kind": "product"}], "edges": []}},
            "developer": {"files": [{"path": "app.py", "content": "flag = True\n"}], "rationale": "Update the flag."},
            "critic": {"verdict": "ready", "findings": []},
        }
        configured = self.recipe["roles"][role]
        model = copy.deepcopy(configured["model"])
        weights = [{**weight, "filename": weight["file"].rsplit("/", 1)[-1]} for weight in model.pop("weights")]
        for item in weights:
            del item["file"]
        effort = configured["effort"]
        native_effort = {"reasoningEffort": effort} if effort != "default" else {}
        resources = {"os": "Windows", "machine": "x86_64", "ramMiB": 1024, "vramMiB": 512, "diskMiB": 1024}
        build = self.recipe["runtime"]["build"]
        facts = {
            "profile": role, "selectedModel": model, "selectedRuntime": build,
            "placement": {"contextTokens": 8192, "gpuLayers": 24, "startupSeconds": 180,
                          "systemMessage": "separate", "gpuIndex": 0, "temperature": 0, "seed": 42},
            "effort": {"requested": effort, "applied": native_effort, "status": "mapped" if native_effort else "runtime-default"},
            "maxTokens": configured["maxTokens"], "timeoutSeconds": configured["timeoutSeconds"],
            "structuredOutput": True, "resourcesBeforeStart": resources, "requirements": resources,
            "model": {**model, "weights": weights},
            "runtime": {"kind": "llama.cpp", "version": build, "commit": "a" * 7,
                        "executable": {"filename": "llama-server.exe", "sha256": "e" * 64, "bytes": 123},
                        "libraries": []},
            "template": None, "status": "completed", "durationSeconds": 1.2, "startupSeconds": .2,
            "inferenceSeconds": 1, "peakWorkingSetMiB": 500, "usage": {"total_tokens": 50},
        }
        return responses[role], facts

    def failed_critic(self):
        def infer(role, *args):
            if role == "critic":
                raise TimeoutError("local timeout")
            return self.infer(role, *args)

        result = run_task(self.task, self.product, self.root / "runs", {role: role for role in ROLES},
                          infer, self.verify)
        self.assertEqual(result["status"], "blocked")
        self.receipt = Path(result.pop("receiptPath"))
        self.execution = self.receipt.with_name("execution.json")
        self.record = result
        self.save_run()
        return CLI["sha256"](self.receipt)

    def resume(self, pin, recipe=None):
        return CLI["critic_input"](self.receipt, pin, self.task, recipe or self.recipe, "d" * 64)

    def test_only_critic_runs_and_reused_evidence_remains_capturable(self):
        pin = self.failed_critic()
        prior = self.resume(pin)
        calls = []

        def critic(role, *args):
            calls.append(role)
            return self.infer(role, *args)

        outcome = run_task(self.task, self.product, self.root/"runs", {r:r for r in ROLES},
                           critic, lambda *_: self.fail("repeated Lean"), retry_critic=prior)
        self.assertEqual(calls, ["critic"])
        self.assertEqual(outcome["status"], "pending-review")
        self.assertEqual(outcome["criticRetry"]["receiptSha256"], pin)
        self.assertEqual(self.record["artifacts"]["development-proposal.json"],
                         outcome["artifacts"]["development-proposal.json"])
        self.assertEqual(CLI["sha256"](self.receipt),pin)
        self.receipt = Path(outcome.pop("receiptPath"))
        self.execution = self.receipt.with_name("execution.json")
        self.record = outcome
        self.save_run()
        self.args.receipt = self.receipt
        self.assertEqual(CLI["capture"](self.args)["status"], "recorded-for-review")
        with self.assertRaisesRegex(ValueError, "stopped at its critic"):
            self.resume(CLI["sha256"](self.receipt))
        self.record["criticRetry"]["prefixSha256"] = "0" * 64
        self.save_run()
        with self.assertRaisesRegex(ValueError, "prior stages"):
            portable_receipt(self.receipt, recipe=self.recipe)

    def test_critic_retry_refuses_receipt_or_artifact_substitution(self):
        pin = self.failed_critic()
        with self.assertRaisesRegex(ValueError, "execution receipt"):
            self.resume("1" * 64)
        recipe = copy.deepcopy(self.recipe)
        recipe["roles"]["critic"]["timeoutSeconds"] += 1
        self.resume(pin, recipe)
        recipe["roles"]["developer"]["timeoutSeconds"] += 1
        with self.assertRaisesRegex(ValueError, "recipe"):
            self.resume(pin, recipe)
        original = self.task.read_bytes()
        self.task.write_bytes(original+b" ")
        with self.assertRaisesRegex(ValueError, "same task"):
            self.resume(pin)
        self.task.write_bytes(original)
        self.receipt.with_name("development-proposal.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.resume(pin)

    def test_retry_rechecks_immutable_inputs_and_the_original_critic_prompt(self):
        prior = self.resume(self.failed_critic())
        def forbidden(*_):
            self.fail("inference or proof should not run")
        def run():
            return run_task(self.task, self.product, self.root/"runs", {r:r for r in ROLES},
                            forbidden, forbidden, retry_critic=prior)
        (self.product/"draft").write_bytes(b"unique")
        self.assertEqual(run()["status"], "stale")
        (self.product/"draft").unlink()
        prior[0]["stages"]["critic"]["promptSha256"] = "0"*64
        result=run()
        self.assertEqual(result["status"], "blocked")
        self.assertIn("Changed role input", Path(result["receiptPath"]).with_name("diagnostic.json").read_text())

    def test_critic_retry_preserves_a_negative_verdict(self):
        prior = self.resume(self.failed_critic())
        def revise(role, *args):
            self.assertEqual(role, "critic")
            _, runtime = self.infer(role, *args)
            return {"verdict":"revise","findings":[{"severity":"blocking","path":"app.py","detail":"Missing test"}]}, runtime
        outcome = run_task(self.task, self.product, self.root/"runs", {r:r for r in ROLES},
                           revise, self.verify, retry_critic=prior)
        self.assertEqual(outcome["status"], "revision-requested")
        self.assertEqual(portable_receipt(Path(outcome["receiptPath"]),recipe=self.recipe)["status"], "revision-requested")

    def test_capture_persists_identity_and_refuses_overwrite(self):
        result = CLI["capture"](self.args)
        record = CLI["read_object"](Path(result["path"]))
        self.assertEqual("recorded-for-review", record["disposition"])
        self.assertEqual(self.record, record["receipt"])
        self.assertEqual(self.recipe, record["execution"]["recipe"])
        with self.assertRaises(FileExistsError):
            CLI["capture"](self.args)

    def test_deep_worker_attempt_and_capture_with_long_plan_id(self):
        with LongPathTemporaryDirectory() as disk:
            runs = Path(disk).resolve() / ("session-copy-" * 7) / ("worker-state-" * 5) / "runs"
            while len(str(runs)) < 220:
                runs = runs / "isolated-worker-session"
            task = CLI["read_object"](self.task)
            task["id"] = "billing-0130-export-csv-release"
            self.write(self.task, task)
            self.assertGreater(len(str(runs / task["id"] / ("a" * 32) / "receipt.json")), 260)
            profiles = {role: {"binding": role, "effort": "default", "maxTokens": 200, "timeoutSeconds": 20}
                        for role in ROLES}

            def infer(binding, **kwargs):
                response, metadata = self.infer(binding)
                return {"output": json.dumps(response), "provenance": metadata}

            with (patch.dict(CLI["run"].__globals__, {
                    "bindings": lambda *_: (self.recipe, {"lean": {"path": "lean", "sha256": "d" * 64}}, profiles),
                    "checked_file": lambda *_: Path("lean")}),
                    patch("agent_runtime.infer", side_effect=infer),
                    patch("agent_lean.verify", side_effect=lambda _exe, policy, term, folder:
                          self.verify(term, policy, folder))):
                result = CLI["run"](argparse.Namespace(checkout=self.product, task=self.task, recipe=None,
                                                        host=None, runs=runs))
            self.assertEqual(result["status"], "pending-review")
            self.args.receipt = runs / task["id"] / result["id"] / "receipt.json"
            self.assertEqual(Path(result["receiptPath"]), self.args.receipt)
            captured = CLI["capture"](self.args)
            self.assertEqual(CLI["read_object"](Path(captured["path"]))["receipt"]["task"], task["id"])
            with self.assertRaises(FileExistsError):
                CLI["capture"](self.args)

    def test_capture_refuses_stale_journal_pin(self):
        self.commit(self.journal, "--allow-empty")
        with self.assertRaisesRegex(ValueError, "journal pair differs"):
            CLI["capture"](self.args)

    def test_capture_refuses_mutated_artifact(self):
        self.write(self.receipt.with_name("task.json"), {"id": "changed"})
        with self.assertRaisesRegex(ValueError, "artifact does not match"):
            portable_receipt(self.receipt, recipe=self.recipe)

    def test_capture_replays_slices_against_full_baseline_and_verifies_untouched_bytes(self):
        original = b"unchanged\nflag = False\n"
        (self.product / "app.py").write_bytes(original)
        self.commit(self.product)
        task = CLI["read_object"](self.task)
        task.update(baseline=self.git(self.product, "rev-parse", "HEAD"), sourceSlices={"app.py": [[2, 2]]})
        self.write(self.task, task)

        def infer(role, *args):
            response, runtime = self.infer(role, *args)
            if role == "developer":
                response = {"edits": [{"path": "app.py", "part": 1, "content": "flag = True\n"}],
                            "rationale": "Enable the flag."}
            return response, runtime

        result = run_task(self.task, self.product, self.root / "runs", {role: role for role in ROLES},
                          infer, self.verify)
        self.assertEqual(result["status"], "pending-review")
        self.receipt = Path(result.pop("receiptPath"))
        self.record = result
        self.execution = self.receipt.with_name("execution.json")
        self.save_run()
        self.args.receipt = self.receipt
        self.assertEqual(CLI["read_object"](Path(CLI["capture"](self.args)["path"]))["receipt"], result)
        bases = self.receipt.with_name("source-blobs.json")
        original_artifact = bases.read_bytes()
        self.write(bases, {"app.py": "modified\nflag = False\n"})
        self.record["artifacts"][bases.name] = CLI["sha256"](bases)
        self.save_run()
        with self.assertRaisesRegex(ValueError, "differs from its run input"):
            portable_receipt(self.receipt, recipe=self.recipe)
        bases.write_bytes(original_artifact)
        self.record["artifacts"][bases.name] = CLI["sha256"](bases)
        self.record["inputs"]["app.py"]["oid"] = "a" * 40
        self.save_run()
        with self.assertRaisesRegex(ValueError, "differs from its Git blob"):
            portable_receipt(self.receipt, recipe=self.recipe)
        self.record["inputs"]["app.py"]["oid"] = self.git(self.product, "rev-parse", "HEAD:app.py")
        proposal = self.receipt.with_name("development-proposal.json")
        data = CLI["read_object"](proposal)
        tampered = "modified\nflag = True\n"
        data["files"][0].update(content=tampered, afterSha256=graph.digest(tampered.encode()))
        self.write(proposal, data)
        self.record["artifacts"][proposal.name] = CLI["sha256"](proposal)
        self.save_run()
        with self.assertRaisesRegex(ValueError, "Development artifact does not match"):
            portable_receipt(self.receipt, recipe=self.recipe)

    def test_capture_refuses_unknown_portable_metadata(self):
        self.record["stages"]["developer"]["runtime"]["localPath"] = "C:/private"
        self.save_run()
        with self.assertRaisesRegex(ValueError, "Expected JSON fields"):
            portable_receipt(self.receipt, recipe=self.recipe)

    def test_capture_refuses_omitted_stage_and_false_formal_claim(self):
        original = copy.deepcopy(self.record)
        self.record["stages"]["lean"] = {"status": "not-run"}
        self.save_run()
        with self.assertRaisesRegex(ValueError, "unstarted lean"):
            portable_receipt(self.receipt, recipe=self.recipe)
        self.record = original
        path = self.receipt.with_name("lean-receipt.json")
        lean = CLI["read_object"](path)
        lean["negativeControlRejected"] = False
        self.write(path, lean)
        self.record["artifacts"][path.name] = CLI["sha256"](path)
        self.save_run()
        with self.assertRaisesRegex(ValueError, "exact approved proof and negative control"):
            portable_receipt(self.receipt, recipe=self.recipe)

    def test_capture_refuses_thin_receipt_and_mismatched_weight_identity(self):
        original = copy.deepcopy(self.record)
        self.record = {field: original[field] for field in ("id", "status", "artifacts", "declaredJournal")}
        self.save_run()
        with self.assertRaisesRegex(ValueError, "Expected JSON fields"):
            portable_receipt(self.receipt, recipe=self.recipe)
        self.record = original
        self.record["stages"]["researcher"]["runtime"]["model"]["weights"][0]["bytes"] += 1
        self.save_run()
        with self.assertRaisesRegex(ValueError, "weights differ"):
            portable_receipt(self.receipt, recipe=self.recipe)


if __name__ == "__main__":
    unittest.main()

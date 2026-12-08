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


TOOLS = Path(__file__).resolve().parents[3] / "deploy" / "tools"
sys.path.insert(0, str(TOOLS))

from agent_capture import portable_receipt
from agent_workflow import ROLES, run_task
import dependency_graph as graph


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

    def test_capture_persists_identity_and_refuses_overwrite(self):
        result = CLI["capture"](self.args)
        record = CLI["read_object"](Path(result["path"]))
        self.assertEqual("recorded-for-review", record["disposition"])
        self.assertEqual(self.record, record["receipt"])
        self.assertEqual(self.recipe, record["execution"]["recipe"])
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

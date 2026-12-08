"""Check that a portable run can be captured only against its exact journal pair."""
import argparse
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
CLI = runpy.run_path(str(TOOLS / "local-agents.py"))


class CaptureTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.journal = self.root / "journal"
        self.journal.mkdir()
        self.pin = "a" * 32
        self.git("init", "-q", "--initial-branch=projects/demo")
        path = self.journal / "projects/demo/index/dolt-head.json"
        path.parent.mkdir(parents=True)
        self.write(path, {"version": 1, "commit": self.pin})
        self.git("add", "--", "projects")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "fixture journal")
        self.attempt = self.root / "attempt"
        self.attempt.mkdir()
        self.task = self.attempt / "task.json"
        self.write(self.task, {"id": "fixture"})
        self.receipt = self.attempt / "receipt.json"
        self.record = {"id": "c" * 32, "status": "pending-review",
                       "declaredJournal": {"gitCommit": self.git("rev-parse", "HEAD"),
                                           "doltRevision": self.pin},
                       "artifacts": {"task.json": CLI["sha256"](self.task)}}
        self.execution = self.attempt / "execution.json"
        self.save_run()
        self.args = argparse.Namespace(receipt=self.receipt, journal_checkout=self.journal,
                                       project="demo")

    def git(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        return subprocess.check_output(["git", *args], cwd=self.journal, env=env,
                                       encoding="utf-8").strip()

    def save_run(self):
        self.write(self.receipt, self.record)
        self.write(self.execution, {"receiptSha256": CLI["sha256"](self.receipt),
                                    "recipe": {"id": "fixture-recipe"}})

    @staticmethod
    def write(path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_capture_persists_identity_and_refuses_overwrite(self):
        result = CLI["capture"](self.args)
        record = CLI["read_object"](Path(result["path"]))
        self.assertEqual("recorded-for-review", record["disposition"])
        self.assertEqual(self.record, record["receipt"])
        self.assertEqual("fixture-recipe", record["execution"]["recipe"]["id"])
        with self.assertRaises(FileExistsError):
            CLI["capture"](self.args)

    def test_capture_refuses_stale_pin_and_mutated_artifact(self):
        self.record["declaredJournal"]["doltRevision"] = "b" * 32
        self.save_run()
        with self.assertRaisesRegex(ValueError, "journal pair differs"):
            CLI["capture"](self.args)
        self.record["declaredJournal"]["doltRevision"] = self.pin
        self.save_run()
        self.write(self.task, {"id": "changed"})
        with self.assertRaisesRegex(ValueError, "artifact does not match"):
            CLI["capture"](self.args)


if __name__ == "__main__":
    unittest.main()

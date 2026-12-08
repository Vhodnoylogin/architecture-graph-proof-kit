import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import context as context_cli
import knowledge_freshness as freshness
import requirements_graph


class RequirementsGraphTests(unittest.TestCase):
    project = "example"
    knowledge = "projects/example/knowledge/"
    manifest = knowledge + "requirements.json"
    document = knowledge + "retry-test.md"
    implementation = "projects/example/tools/retry.py"
    lock = "infrastructure/deploy/tools/formal-requirements.txt"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.entries = [
            {"id": "retry-limit", "kind": "requirement", "document": "retry-spec.md"},
            {"id": "environment", "kind": "assumption", "document": "transport.md"},
            {"id": "retry-contract", "kind": "contract", "document": "retry-contract.md",
             "dependsOn": ["retry-limit", "environment"], "sources": [self.implementation]},
            {"id": "limit-enforced", "kind": "obligation", "document": "retry-contract.md",
             "dependsOn": ["retry-contract"]},
            {"id": "retry-test", "kind": "evidence", "document": "retry-test.md",
             "dependsOn": ["limit-enforced"], "method": "test"},
            {"id": "metrics", "kind": "requirement", "document": "metrics.md"},
            {"id": "metrics-checked", "kind": "obligation", "document": "metrics.md",
             "dependsOn": ["metrics"]},
            {"id": "metrics-bench", "kind": "evidence", "document": "metrics-bench.md",
             "dependsOn": ["metrics-checked"], "method": "measurement"},
        ]
        for entry in self.entries:
            self.write(self.knowledge + entry["document"], entry["document"])
            entry["document"] = "knowledge/" + entry["document"]
        self.write(self.implementation, "implementation")
        self.write(self.lock, "version")
        self.save_manifest()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def save_manifest(self):
        self.write(self.manifest, json.dumps({"version": 1, "entries": self.entries}))

    def report(self, obligation="limit-enforced"):
        return requirements_graph.report(self.repo, self.project, obligation)

    def result(self, obligation="limit-enforced"):
        return self.report(obligation)["obligations"][0]["evidence"][0]

    def attest(self, document, sources):
        freshness.attest(self.repo, self.project, document, sources,
                         at="now", actor="reviewer", evidence=["fixture"])

    def test_changes_in_transitive_inputs_do_not_update_evidence_or_unrelated_status(self):
        self.entries[4]["sources"] = [self.lock]
        self.save_manifest()
        sources = self.result()["requiredSources"]
        self.assertEqual(set(sources), {self.manifest, self.knowledge + "retry-spec.md",
                                       self.knowledge + "transport.md", self.knowledge + "retry-contract.md",
                                       self.implementation, self.lock})
        self.attest(self.document, sources)
        self.attest(self.knowledge + "metrics-bench.md", self.result("metrics-checked")["requiredSources"])
        checks = freshness.manifest_path(self.repo, self.project, False)
        original = checks.read_bytes()
        self.assertEqual(self.result()["inputs"]["status"], "current")
        for source in (self.knowledge + "retry-spec.md", self.implementation, self.lock):
            with self.subTest(source=source):
                path = self.repo / source
                old = path.read_bytes()
                self.write(source, "changed")
                self.assertEqual(self.result()["inputs"]["status"], "needs_review")
                self.assertEqual(self.result()["inputs"]["changed"], [source])
                self.assertEqual(self.result("metrics-checked")["inputs"]["status"], "current")
                self.assertEqual(checks.read_bytes(), original)
                path.write_bytes(old)
        (self.repo / self.implementation).unlink()
        self.assertEqual(self.result()["inputs"]["status"], "needs_review")

    def test_missing_attestation_inputs_and_changed_graph(self):
        self.attest(self.document, [self.implementation])
        result = self.result()
        self.assertEqual(result["inputs"]["status"], "needs_review")
        self.assertIn(self.manifest, result["unrecordedSources"])
        self.attest(self.document, result["requiredSources"])
        self.entries[2]["dependsOn"] = ["retry-limit"]
        self.save_manifest()
        self.assertEqual(self.result()["inputs"]["changed"], [self.manifest])

    def test_whole_journal_reports_missing_obligations_and_separate_methods(self):
        self.entries.append({"id": "retry-delay", "kind": "requirement", "document": "knowledge/delay.md"})
        self.entries.append({"id": "observed-retry", "kind": "evidence", "document": "knowledge/observed.md",
                             "dependsOn": ["limit-enforced"], "method": "observation"})
        self.write(self.knowledge + "delay.md", "Delay between calls.")
        self.write(self.knowledge + "observed.md", "Observed retry once.")
        self.save_manifest()
        self.attest(self.document, self.result()["requiredSources"])

        def coverage():
            return {item["id"]: item for item in self.report(None)["coverage"]["requirements"]}

        all_requirements = coverage()
        self.assertEqual(all_requirements["retry-delay"]["status"], "no-obligation")
        limit = all_requirements["retry-limit"]["obligations"][0]
        self.assertEqual(limit["status"], "current-inputs")
        self.assertEqual(limit["methods"]["test"]["current"], ["retry-test"])
        self.assertEqual(limit["methods"]["formal-proof"]["current"], [])
        self.assertEqual(limit["methods"]["observation"]["unverified"], ["observed-retry"])
        self.write(self.implementation, "edited implementation")
        self.assertEqual(coverage()["retry-limit"]["obligations"][0]["methods"]["test"]["stale"], ["retry-test"])
        self.assertEqual(self.report()["coverage"]["scope"], "selected-obligation")

    def test_manifest_and_attestation_must_agree_during_inspection(self):
        sources = self.result()["requiredSources"]
        records = freshness.records

        def concurrent_edit(*args):
            self.entries[2]["sources"].append(self.lock)
            self.save_manifest()
            self.attest(self.document, sources)
            return records(*args)

        with patch.object(freshness, "records", side_effect=concurrent_edit):
            with self.assertRaisesRegex(ValueError, "manifest changed"):
                self.report()
        self.assertEqual(self.result()["inputs"]["status"], "needs_review")
        self.assertEqual(self.result()["unrecordedSources"], [self.lock])

    def test_graph_rejects_invalid_edges_and_ownership(self):
        cases = (
            ("unknown dependency", 2, "dependsOn", ["missing"]),
            ("dependency cycle", 1, "dependsOn", ["retry-contract"]),
            ("evidence cannot be a premise", 2, "dependsOn", ["retry-test"]),
            ("trace to a requirement", 2, "dependsOn", ["environment"]),
            ("one obligation", 4, "dependsOn", ["retry-contract"]),
            ("duplicate requirements ID", 4, "id", "retry-limit"),
            ("evidence needs its own document", 7, "document", "knowledge/retry-test.md"),
            ("cannot be used as specification", 0, "document", "knowledge/retry-test.md"),
            ("owning journal", 4, "document", "../tools/retry.py"),
            ("чужие журналы", 2, "sources", ["projects/other/tools/code.py"]),
        )
        for message, index, field, value in cases:
            with self.subTest(message=message):
                old = self.entries[index]
                self.entries[index] = {**old, field: value}
                self.save_manifest()
                with self.assertRaisesRegex(ValueError, message):
                    self.report()
                self.entries[index] = old

    def test_cli_is_read_only_in_off_mode_with_pending_evidence(self):
        out = io.StringIO()
        with (patch.object(context_cli.P, "repo", self.repo),
              patch.object(context_cli.P, "project_id", self.project),
              patch.dict("os.environ", {"AI_FORMAL_VERIFICATION": "off"}),
              patch.object(context_cli.ledger, "connect", side_effect=AssertionError("opened database")),
              contextlib.redirect_stdout(out)):
            self.assertEqual(context_cli.main(["obligations", "--id", "limit-enforced"]), 0)
        inputs = json.loads(out.getvalue())["obligations"][0]["evidence"][0]["inputs"]
        self.assertEqual(inputs["status"], "not_tracked")
        self.assertFalse(freshness.manifest_path(self.repo, self.project, False).exists())
        (self.repo / self.manifest).unlink()
        self.assertEqual(requirements_graph.report(self.repo, self.project)["status"], "not_configured")
        with self.assertRaisesRegex(ValueError, "Unknown obligation"):
            self.report()

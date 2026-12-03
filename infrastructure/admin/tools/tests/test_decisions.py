import contextlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schema
import ledger
import decision_store as decisions


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.create_function("ulower", 1, lambda v: v.lower() if v else v)
        schema.ensure(self.con)
        self.at = "2026-10-02T17:30:00+00:00"

    def tearDown(self):
        self.con.close()

    def create(self, status="proposed", scope="storage"):
        return decisions.create(self.con, ledger.insert_row, at=self.at, text="\u0437\u0430\u0449\u0438\u0442\u0430 \u0434\u0430\u043d\u043d\u044b\u0445",
                                scope=scope, actor="test", status=status)

    def change(self, decision_id, status, **extra):
        return decisions.transition(self.con, ledger.insert_row, decision_id, status,
                                    at="2026-10-02T17:31:00+00:00", actor="owner-record",
                                    ref="chats/test/report.md", **extra)

    def test_legacy_rows_are_not_automatically_accepted(self):
        old = sqlite3.connect(":memory:")
        try:
            old.executescript("CREATE TABLE decisions(id INTEGER PRIMARY KEY,at TEXT,goal TEXT,text TEXT,ref TEXT); INSERT INTO decisions VALUES(7,'old','','keep','ref'); CREATE TABLE business(value); INSERT INTO business VALUES('keep');")
            schema.ensure(old)
            self.assertEqual(old.execute("SELECT id,text,status FROM decisions").fetchall(), [(7, "keep", "legacy")])
            self.assertEqual(old.execute("SELECT value FROM business").fetchall(), [("keep",)])
        finally:
            old.close()

    def test_v3_upgrade_keeps_existing_history(self):
        old = sqlite3.connect(":memory:")
        try:
            old.executescript("CREATE TABLE _project_meta_schema(component TEXT PRIMARY KEY,version INTEGER); INSERT INTO _project_meta_schema VALUES('project-meta',3); CREATE TABLE decision_events(id INTEGER PRIMARY KEY,decisionId INTEGER,at TEXT,actor TEXT,statusFrom TEXT,statusTo TEXT,note TEXT,ref TEXT); INSERT INTO decision_events VALUES(5,7,'old','actor','','proposed','keep','ref'); CREATE TABLE business(x); INSERT INTO business VALUES('keep');")
            schema.ensure(old)
            self.assertEqual(old.execute("SELECT id,note,replacementId FROM decision_events").fetchall(), [(5, "keep", None)])
            self.assertEqual(old.execute("SELECT x FROM business").fetchall(), [("keep",)])
            self.assertEqual(old.execute("SELECT version FROM _project_meta_schema").fetchone()[0], 4)
        finally:
            old.close()

    def test_acceptance_and_replacement_keep_history(self):
        first = self.create()
        second = self.create("accepted")
        self.change(first, "accepted")
        self.change(first, "superseded", replacement=second)
        row = self.con.execute("SELECT status,supersededBy FROM decisions WHERE id=?", (first,)).fetchone()
        self.assertEqual(tuple(row), ("superseded", second))
        self.assertEqual([tuple(r) for r in self.con.execute("SELECT statusFrom,statusTo FROM decision_events WHERE decisionId=? ORDER BY id", (first,))],
                         [("", "proposed"), ("proposed", "accepted"), ("accepted", "superseded")])
        with self.assertRaises(ValueError):
            self.change(second, "superseded", replacement=first)

    def test_replacement_requires_accepted_same_scope(self):
        first = self.create("accepted")
        proposed = self.create()
        other = self.create("accepted", "other")
        for replacement in (first, proposed, other, 999):
            with self.assertRaises(ValueError):
                self.change(first, "superseded", replacement=replacement)
        self.assertEqual(self.con.execute("SELECT status FROM decisions WHERE id=?", (first,)).fetchone()[0], "accepted")

    def test_rejected_is_terminal_and_requires_basis(self):
        decision_id = self.create()
        with self.assertRaises(ValueError):
            decisions.transition(self.con, ledger.insert_row, decision_id, "accepted", at=self.at, actor="", ref="")
        self.change(decision_id, "rejected")
        with self.assertRaises(ValueError):
            self.change(decision_id, "accepted")

    def test_event_failure_rolls_back_state_and_creation(self):
        decision_id = self.create()
        self.con.execute("CREATE TRIGGER fail_event BEFORE INSERT ON decision_events BEGIN SELECT RAISE(ABORT,'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.change(decision_id, "accepted")
        self.assertEqual(self.con.execute("SELECT status FROM decisions WHERE id=?", (decision_id,)).fetchone()[0], "proposed")
        with self.assertRaises(sqlite3.IntegrityError):
            self.create()
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 1)

    def test_create_does_not_commit_callers_transaction(self):
        self.con.commit()
        self.con.execute("BEGIN")
        self.create()
        self.con.rollback()
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM decision_events").fetchone()[0], 0)

    def test_concurrent_accept_and_reject_are_quarantined(self):
        decision_id = self.create()
        self.change(decision_id, "accepted")
        decisions.event(self.con, ledger.insert_row, decision_id, self.at, "other-machine", "proposed", "rejected", "parallel", "owner/ref")
        self.assertEqual(decisions.audit(self.con, decision_id), ["conflicting_history"])
        with self.assertRaises(ValueError):
            self.change(decision_id, "superseded", replacement=self.create("accepted"))

    def test_parallel_identical_acceptance_is_consistent(self):
        decision_id = self.create()
        self.change(decision_id, "accepted")
        decisions.event(self.con, ledger.insert_row, decision_id, self.at, "other-machine", "proposed", "accepted", "parallel", "owner/ref")
        self.assertEqual(decisions.audit(self.con, decision_id), [])

    def test_unknown_and_missing_history_are_not_trusted(self):
        self.con.execute("INSERT INTO decisions(id,status) VALUES(10,'typo'),(11,'accepted')")
        self.assertEqual(decisions.audit(self.con, 10), ["unknown_status"])
        self.assertEqual(decisions.audit(self.con, 11), ["history_missing"])

    def test_parallel_replacements_are_detected(self):
        first = self.create("accepted")
        second = self.create("accepted")
        third = self.create("accepted")
        self.change(first, "superseded", replacement=second)
        decisions.event(self.con, ledger.insert_row, first, self.at, "other-machine", "accepted", "superseded", "parallel", "owner/ref", third)
        self.assertEqual(decisions.audit(self.con, first), ["conflicting_history"])

    def test_verification_does_not_run_branch_mutations(self):
        self.assertEqual(ledger.verify_refuse(["python", "branches.py", "status"]), "")
        for action in ("sync", "prune", "rename", "delete"):
            self.assertTrue(ledger.verify_refuse(["python", "branches.py", action]))

    def test_search_never_labels_proposal_as_owner_decision(self):
        decision_id = self.create()
        with tempfile.TemporaryDirectory() as temporary:
            with contextlib.closing(sqlite3.connect(Path(temporary)/"search.db")) as s:
                s.execute("CREATE TABLE pages(path,line,head,body)")
            with patch.object(ledger, "fresh_catalog"), patch.object(ledger.P, "index_data", Path(temporary)), contextlib.redirect_stdout(io.StringIO()) as out:
                ledger.cmd_search(self.con, ["\u0437\u0430\u0449\u0438\u0442\u0430"])
            self.assertNotIn("accepted decision", out.getvalue())
            self.change(decision_id, "accepted")
            with patch.object(ledger, "fresh_catalog"), patch.object(ledger.P, "index_data", Path(temporary)), contextlib.redirect_stdout(io.StringIO()) as out:
                ledger.cmd_search(self.con, ["\u0437\u0430\u0449\u0438\u0442\u0430"])
            self.assertIn("accepted decision", out.getvalue())


if __name__ == "__main__":
    unittest.main()

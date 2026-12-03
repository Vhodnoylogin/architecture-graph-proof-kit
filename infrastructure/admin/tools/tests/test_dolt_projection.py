from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "infrastructure" / "deploy" / "tools"))
import dolt_projection as projection


LARGE_ID = 260927193152000008


def row(table, **values):
    return dict.fromkeys(projection.TABLES[table].fields) | values


class DoltProjectionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.folder / "live.db"

    def test_fresh_projection_preserves_ids_text_and_null_without_coercion(self):
        unicode_text = "ё Ё e\u0301 é 🧪 \0 \n \u2028"
        target = projection.empty()
        target["journal"] = [
            row("journal", id=LARGE_ID + 1, owner=None, note=""),
            row("journal", id=LARGE_ID, owner="test", note=unicode_text),
        ]
        target["runs"] = [
            row("runs", id=LARGE_ID + offset, folder=folder, subject=unicode_text)
            for offset, folder in enumerate(("run ", "run", "Run"))
        ]
        target["messages"] = [
            row("messages", id=LARGE_ID, body=unicode_text),
            row("messages", id=LARGE_ID + 1, threadId=LARGE_ID, replyTo=LARGE_ID, body=""),
        ]
        target["message_reads"] = [row("message_reads", msgId=LARGE_ID, chat="reader", at="")]
        target["chats"] = [row("chats", name="reader", subject=None, startedAt="first")]
        projection.apply(self.db, projection.empty(), target)
        self.assertEqual(projection.snapshot(self.db), projection.normalize(target))
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT lastSeen FROM chats").fetchone(), (None,))

    def test_apply_preserves_local_chat_metadata_sequence_and_business_data(self):
        start = projection.empty()
        start["tasks"] = [row("tasks", id=7, title="before")]
        start["chats"] = [row("chats", name="reader", subject="before")]
        projection.apply(self.db, projection.empty(), start)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE chats SET lastSeen='this PC'")
            con.execute("UPDATE sqlite_sequence SET seq=? WHERE name='tasks'", (LARGE_ID,))
            con.execute("CREATE TABLE custom(content BLOB)")
            con.execute("INSERT INTO custom VALUES (X'00feff')")
        incoming = deepcopy(start)
        incoming["tasks"] = []
        incoming["chats"][0]["subject"] = "from Dolt"
        projection.apply(self.db, start, incoming)
        projection.apply(self.db, start, incoming)  # Safe retry after a durably successful projection.
        self.assertEqual(projection.snapshot(self.db), incoming)
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT subject,lastSeen FROM chats").fetchone(), ("from Dolt", "this PC"))
            self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='tasks'").fetchone(), (LARGE_ID,))
            self.assertEqual(con.execute("SELECT content FROM custom").fetchone(), (b"\0\xfe\xff",))

    def test_apply_detects_a_local_edit_before_touching_authoritative_rows(self):
        baseline = projection.empty()
        baseline["tasks"] = [row("tasks", id=LARGE_ID, title="base")]
        projection.apply(self.db, projection.empty(), baseline)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE tasks SET title='working'")
        incoming = deepcopy(baseline)
        incoming["tasks"][0]["title"] = "incoming"
        with self.assertRaises(projection.ProjectionConflict):
            projection.apply(self.db, baseline, incoming)
        self.assertEqual(projection.snapshot(self.db)["tasks"][0]["title"], "working")

    def test_conflicting_decision_history_rolls_back_other_changes(self):
        before = projection.empty()
        before["decisions"] = [
            row("decisions", id=LARGE_ID, status="accepted", scope="storage"),
            row("decisions", id=LARGE_ID + 1, status="legacy", scope="storage"),
        ]
        before["decision_events"] = [
            row("decision_events", id=1, decisionId=LARGE_ID, statusFrom="", statusTo="proposed"),
            row("decision_events", id=2, decisionId=LARGE_ID, statusFrom="proposed", statusTo="accepted"),
        ]
        projection.apply(self.db, projection.empty(), before)
        after = deepcopy(before)
        after["journal"].append(row("journal", id=1, note="must roll back"))
        after["decision_events"].append(
            row("decision_events", id=3, decisionId=LARGE_ID, statusFrom="proposed", statusTo="rejected")
        )
        with self.assertRaisesRegex(ValueError, "conflicting_history"):
            projection.validate_changed_decisions(before, after)
        with self.assertRaisesRegex(ValueError, "conflicting_history"):
            projection.apply(self.db, before, after)
        self.assertEqual(projection.snapshot(self.db), before)

    def test_staging_tolerates_unrelated_preexisting_decision_anomaly(self):
        before = projection.empty()
        before["decisions"] = [row("decisions", id=1, status="accepted")]
        after = deepcopy(before)
        after["decisions"].append(row("decisions", id=2, status="legacy"))
        projection.validate_changed_decisions(before, after)
        after["decisions"][0]["text"] = "changed without repairing the history"
        with self.assertRaisesRegex(ValueError, "history_missing"):
            projection.validate_changed_decisions(before, after)

    def test_snapshot_does_not_create_database_or_ignore_new_schema_columns(self):
        with self.assertRaises(sqlite3.OperationalError):
            projection.snapshot(self.db)
        self.assertFalse(self.db.exists())
        projection.apply(self.db, projection.empty(), projection.empty())
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("ALTER TABLE journal ADD COLUMN extension TEXT")
        with self.assertRaisesRegex(ValueError, "journal: incompatible SQLite"):
            projection.snapshot(self.db)

    def test_backup_includes_committed_wal_with_sequence_and_preserves_source(self):
        before = projection.empty()
        before["journal"] = [row("journal", id=LARGE_ID, note="committed")]
        projection.apply(self.db, projection.empty(), before)
        target = self.folder / "backup.db"
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("UPDATE journal SET note='committed in WAL'")
            con.execute("UPDATE sqlite_sequence SET seq=? WHERE name='journal'", (LARGE_ID + 5,))
            con.commit()
            con.execute("UPDATE journal SET note='not committed'")
            projection.backup(self.db, target)
            with self.assertRaises(FileExistsError):
                projection.backup(self.db, target)
            self.assertEqual(con.execute("SELECT note FROM journal").fetchone(), ("not committed",))
        with closing(sqlite3.connect(target)) as con:
            self.assertEqual(con.execute("SELECT note FROM journal").fetchone(), ("committed in WAL",))
            self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='journal'").fetchone(),
                             (LARGE_ID + 5,))

    def test_normalization_fails_on_unsupported_types_and_duplicate_run_ids(self):
        for value in (None, str(LARGE_ID), float(LARGE_ID), True, 2 ** 63):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "tasks.id"):
                bad = projection.empty()
                bad["tasks"].append(row("tasks", id=value))
                projection.normalize(bad)
        bad = projection.empty()
        bad["runs"] = [row("runs", id=7, folder="one"), row("runs", id=7, folder="two")]
        with self.assertRaisesRegex(ValueError, r"duplicate key \(id\)"):
            projection.normalize(bad)
        bad = projection.empty()
        bad["messages"] = [row("messages", id=1, body=b"\0\xff")]
        with self.assertRaisesRegex(ValueError, "messages.body"):
            projection.normalize(bad)

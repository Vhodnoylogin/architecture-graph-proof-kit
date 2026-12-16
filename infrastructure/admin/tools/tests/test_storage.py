"""Проверки потери данных, совместимости, асинхронной почты и внешних процессов."""
import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / "infrastructure/admin/tools"), str(REPO / "infrastructure/deploy/tools")]
import schema
import ledger
import external
import catalog
import save_state
import save
from save_lock import SaveLock
from storage_io import atomic_write
from timestamps import stamp, now

spec = importlib.util.spec_from_file_location("db_export", REPO / "infrastructure/deploy/tools/db-export.py")
db_export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db_export)
hook_spec = importlib.util.spec_from_file_location("autosave_hook", REPO / "infrastructure/deploy/tools/hooks/claude_autosave.py")
autosave = importlib.util.module_from_spec(hook_spec)
sys.modules[hook_spec.name] = autosave
hook_spec.loader.exec_module(autosave)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_authorized_release_review_starts_as_a_draft(self):
        origin = SimpleNamespace(stdout="https://github.com/example/repo.git\n")
        listed = SimpleNamespace(returncode=0, stdout="", stderr="")
        created = SimpleNamespace(returncode=0, stdout="https://github.com/example/repo/pull/1\n", stderr="")
        with (patch.object(save, "git", return_value=origin),
              patch.object(save, "run", side_effect=[listed, created]) as runner,
              contextlib.redirect_stdout(io.StringIO())):
            self.assertTrue(save.open_mr("requests/example", "projects/example", "new common set"))
        create_call = runner.call_args_list[1].args
        self.assertEqual(create_call[:3], ("gh", "pr", "create"))
        self.assertIn("--draft", create_call)

    def test_snapshot_survives_concurrent_commit(self):
        db = self.root / "state.db"
        with contextlib.closing(sqlite3.connect(db)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.executescript("CREATE TABLE a(x); CREATE TABLE b(x); INSERT INTO a VALUES(0); INSERT INTO b VALUES(0);")
            with patch.object(db_export, "DB", db):
                reader = db_export.connect()
            try:
                self.assertEqual(reader.execute("SELECT x FROM a").fetchone()[0], 0)
                writer.execute("UPDATE a SET x=1")
                writer.execute("UPDATE b SET x=1")
                writer.commit()
                self.assertEqual(reader.execute("SELECT x FROM b").fetchone()[0], 0)
            finally:
                reader.close()

    def test_atomic_failure_preserves_previous_file(self):
        path = self.root / "result.json"
        path.write_text("previous", encoding="utf-8")
        with patch("storage_io.os.replace", side_effect=OSError("replacement denied")):
            with self.assertRaises(OSError):
                atomic_write(path, "next")
        self.assertEqual(path.read_text(encoding="utf-8"), "previous")
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_failure_before_export_replaces_old_success(self):
        save_state.update(self.root, True, 0, "", [])
        fake = SimpleNamespace(local=self.root)
        before_fails, before_notes = list(save.FAILS), list(save.NOTES)
        try:
            with patch.object(save, "P", fake), patch.object(save, "_main", side_effect=SystemExit("export failed")), \
                    patch.object(save, "project_branch", return_value="projects/demo"), \
                    patch.object(save, "git", return_value=subprocess.CompletedProcess([], 0, "3", "")), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(save.main(), 1)
            state = json.loads((self.root / "save-state.json").read_text(encoding="utf-8"))
            self.assertFalse(state["ok"])
            self.assertEqual(state["ahead"], 3)
            self.assertIn("export failed", state["reason"])
        finally:
            save.FAILS[:] = before_fails
            save.NOTES[:] = before_notes

    def test_unidentified_legacy_owner_never_expires_by_age(self):
        path = self.root / 'save.lock'
        path.write_bytes(b'')
        os.utime(path,(1,1))
        lock = SaveLock(path)
        lock.WAIT_SEC = 0
        with self.assertRaises(SystemExit):
            with lock:
                self.fail('unverified marker was silently reclaimed')
        self.assertEqual(path.read_bytes(),b'')
        self.assertEqual(list(self.root.glob('save.lock.*')), [self.root/'save.lock.kernel'])

    def test_live_legacy_lock_never_expires_by_age(self):
        path = self.root / "save.lock"
        path.write_text("%d %d" % (os.getpid(), time.time() - 1000), encoding="ascii")
        lock = SaveLock(path)
        lock.WAIT_SEC = .15
        with self.assertRaises(SystemExit):
            with lock:
                self.fail("live legacy owner lost the lock")
        self.assertTrue(path.exists())

    def test_hook_failure_reports_state_without_crashing_handler(self):
        with patch.object(autosave, "P", SimpleNamespace(local=self.root)), \
                patch.object(autosave, "on_hook", side_effect=RuntimeError("journal failed")), \
                patch.object(autosave, "note"), patch.object(sys, "argv", ["claude_autosave.py", "stop"]), \
                patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"{}"))), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(autosave.main(), 0)
        state = json.loads((self.root / "save-local-state.json").read_text(encoding="utf-8"))
        self.assertFalse(state["ok"])
        self.assertIn("journal failed", state["reason"])
        self.assertIn("systemMessage", out.getvalue())
        self.assertFalse((self.root / "save-state.json").exists())

    def test_catalog_finds_canonical_tool_not_compatibility_copy(self):
        names = {name for _, name in catalog.scan_dirs()}
        self.assertIn("infrastructure/deploy/save.py", names)
        self.assertIn("infrastructure/admin/external.py", names)
        self.assertNotIn("infrastructure/admin/save.py", names)

    def test_kernel_lock_excludes_second_owner(self):
        path = self.root / "save.lock"
        with SaveLock(path):
            lock = SaveLock(path)
            lock.WAIT_SEC = .15
            with self.assertRaises(SystemExit):
                with lock:
                    self.fail("second owner entered")
        with SaveLock(path):
            self.assertTrue(path.exists())

    def test_crash_releases_lock(self):
        path = self.root / "save.lock"
        code = "import sys;sys.path.insert(0,sys.argv[1]);from save_lock import SaveLock;from pathlib import Path\nwith SaveLock(Path(sys.argv[2])):\n print('ready',flush=True)\n sys.stdin.readline()\n"
        child = subprocess.Popen([sys.executable, "-u", "-c", code, str(REPO / "infrastructure/deploy/tools"), str(path)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            child.kill()
            child.communicate(timeout=5)
            lock = SaveLock(path)
            lock.WAIT_SEC = 1
            with lock:
                pass
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)

    def test_timezone_order_uses_instant_and_update_priority(self):
        old = {"updatedAt": "2026-10-02T12:00:00+03:00", "createdAt": "2026-09-01 13:00:00"}
        new = {"updatedAt": "2026-10-02T10:00:00Z", "note": "2999-01-01"}
        self.assertLess(stamp(old), stamp(new))
        self.assertEqual(stamp({"at": "2026-10-02 12:00:00"}), "")
        self.assertTrue(now().endswith("+00:00"))

    def test_legacy_schema_migration_keeps_business_data(self):
        con = sqlite3.connect(":memory:")
        try:
            con.executescript("CREATE TABLE journal(id INTEGER PRIMARY KEY,at TEXT); INSERT INTO journal VALUES(1,'old'); CREATE TABLE business(x); INSERT INTO business VALUES('keep');")
            schema.ensure(con)
            self.assertEqual(con.execute("SELECT x FROM business").fetchall(), [("keep",)])
            self.assertEqual(con.execute("SELECT id,at FROM journal").fetchall(), [(1, "old")])
            self.assertIn("note", {r[1] for r in con.execute("PRAGMA table_info(journal)")})
            self.assertEqual(con.execute("SELECT version FROM _project_meta_schema").fetchone()[0], schema.VERSION)
            schema.ensure(con)
        finally:
            con.close()

    def test_v1_mail_upgrade_preserves_letters(self):
        con = sqlite3.connect(":memory:")
        try:
            con.executescript("CREATE TABLE _project_meta_schema(component TEXT PRIMARY KEY,version INTEGER); INSERT INTO _project_meta_schema VALUES('project-meta',1); CREATE TABLE messages(id INTEGER PRIMARY KEY,at TEXT,sender TEXT,recipient TEXT,subject TEXT,body TEXT,readAt TEXT); INSERT INTO messages(id,body) VALUES(17,'old letter');")
            schema.ensure(con)
            self.assertEqual(con.execute("SELECT id,body,kind,replyTo FROM messages").fetchall(), [(17, "old letter", "info", None)])
        finally:
            con.close()

    def test_failed_migration_rolls_back_ddl(self):
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE TABLE tasks(wrong TEXT)")
            before = con.execute("SELECT sql FROM sqlite_master").fetchall()
            with self.assertRaises(RuntimeError):
                schema.ensure(con)
            self.assertEqual(con.execute("SELECT sql FROM sqlite_master").fetchall(), before)
        finally:
            con.close()

    def test_future_schema_is_rejected(self):
        con = sqlite3.connect(":memory:")
        try:
            con.executescript("CREATE TABLE _project_meta_schema(component TEXT PRIMARY KEY,version INTEGER); INSERT INTO _project_meta_schema VALUES('project-meta',999);")
            with self.assertRaises(RuntimeError):
                schema.ensure(con)
            self.assertEqual(con.execute("SELECT version FROM _project_meta_schema").fetchone()[0], 999)
            dump = self.root / "meta_schema.jsonl"
            dump.write_text('{"component":"project-meta","version":999}\n', encoding="utf-8")
            with self.assertRaises(RuntimeError):
                schema.validate_dump(dump)
        finally:
            con.close()

    def test_restore_old_dump_adds_current_mail_columns(self):
        dump = self.root / "dump"
        dump.mkdir()
        (dump / "messages.jsonl").write_text(json.dumps({"id": 1, "at": "old", "sender": "a", "recipient": "b", "subject": "old", "body": "keep", "readAt": None}) + "\n", encoding="utf-8")
        db = self.root / "restored.db"
        with patch.object(db_export, "OUT", dump), patch.object(db_export, "DB", db), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(db_export.restore(), 0)
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(con.execute("SELECT body,kind FROM messages").fetchall(), [("keep", "info")])


class MailTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        schema.ensure(self.con)

    def tearDown(self):
        self.con.close()

    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ledger.cmd_msg(self.con, list(args))
        return out.getvalue()

    def test_task_acceptance_result_and_thread(self):
        self.call("task", "author", "worker", "check", "criteria", "goals/check/goal.md")
        task = self.con.execute("SELECT id FROM messages").fetchone()[0]
        self.call("reply", str(task), "worker", "taken", "accepted")
        self.call("reply", str(task), "worker", "done", "result", "chats/worker/report.md")
        rows = self.con.execute("SELECT kind,recipient,replyTo,threadId FROM messages ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("task", "worker", None, None), ("accepted", "author", task, task), ("result", "author", task, task)])
        self.assertIn("done", self.call("thread", str(task)))
        self.assertIn("result", self.call("inbox", "author"))
        with self.assertRaises(SystemExit):
            self.call("read", str(task), "outsider")
        with self.assertRaises(SystemExit):
            self.call("reply", str(task), "outsider", "done")

    def test_broadcast_read_is_individual(self):
        self.call("send", "author", "*", "news", "payload")
        mid = self.con.execute("SELECT id FROM messages").fetchone()[0]
        self.call("read", str(mid), "worker")
        self.assertNotIn("news", self.call("inbox", "worker"))
        self.assertIn("news", self.call("inbox", "another"))


class ExternalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_arguments_are_literal_and_results_persist(self):
        profile = {"executable": "python", "argv": ["-c", "import sys;print(sys.argv[1])", "{text}"], "timeout": 5}
        text = "literal;echo shell & $(example)"
        result, folder = external.execute("echo", profile, {"text": text}, self.root, self.root / "local", {})
        self.assertEqual(result["status"], "ok")
        self.assertEqual((folder / "stdout.txt").read_text().strip(), text)
        self.assertEqual(json.loads((folder / "result.json").read_text())["status"], "ok")

    def test_nonzero_exit_is_failure(self):
        profile = {"executable": "python", "argv": ["-c", "raise SystemExit(7)"]}
        result, _ = external.execute("bad", profile, {}, self.root, self.root, {})
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['exitCode'], 7)

    def test_check_detects_missing_python_module(self):
        good, message = external.check({"executable": "python", "requiresModule": "project_meta_missing_module_for_test"})
        self.assertFalse(good)
        self.assertIn("project_meta_missing_module_for_test", message)

    def test_timeout_terminates_process(self):
        profile = {"executable": "python", "argv": ["-c", "import time;time.sleep(30)"], "timeout": .15}
        start = time.monotonic()
        result, _ = external.execute("wait", profile, {}, self.root, self.root, {})
        self.assertEqual(result['status'], 'timeout')
        self.assertEqual(result['exitCode'], 124)
        self.assertLess(time.monotonic() - start, 5)

    def test_missing_artifact_does_not_report_success(self):
        profile = {"executable": "python", "argv": ["-c", "import sys", "{output}"], "outputs": ["output"]}
        result, _ = external.execute("missing", profile, {"output": "missing.wav"}, self.root, self.root, {})
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()

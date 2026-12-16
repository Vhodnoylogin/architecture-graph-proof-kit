"""A Git merge and the corresponding SQLite import recover together."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selftest import Box, future_main, git, s_cloud, s_pc


class SaveRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Box(Path(temp.name))
        future_main(self.box)
        s_pc(self.box)
        s_cloud(self.box)
        self.db = self.box.pc / "local/index/index.db"
        self.marker = self.box.pc / "local/save-db-sync.json"

    def save(self, machine, *args, succeeds=True):
        rc, output = self.box.tool(machine, "save.py", *args)
        self.assertEqual(rc == 0, succeeds, output)
        return output

    def incoming_run(self, folder, status="ordered"):
        rc, output = self.box.tool("cl", "ledger.py", "run-set", folder, status, "save recovery")
        self.assertEqual(rc, 0, output)
        self.save("cl", "fixture: deliver a run", "--push")
        return self.box.head()

    def test_project_merge_recovers_before_export_or_push(self):
        base = self.box.head()
        side = self.incoming_run("project-recovery")
        canonical = self.incoming_run("project-recovery", "reported")
        tree = git(self.box.bare, "rev-parse", canonical + "^{tree}")
        # A previous Git merge was amended to contain the authoritative result.
        incoming = git(self.box.bare, "commit-tree", tree, "-p", base, "-p", side,
                       "-m", "fixture: a canonical remote merge result")
        git(self.box.bare, "update-ref", "refs/heads/projects/demo", incoming)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("CREATE TRIGGER reject_incoming BEFORE INSERT ON runs "
                        "WHEN NEW.folder = 'project-recovery' "
                        "BEGIN SELECT RAISE(ABORT, 'fixture incoming rejected'); END")

        output = self.save("pc", "--push", succeeds=False)
        self.assertIn("fixture incoming rejected", output)
        self.assertEqual(git(self.box.wt, "rev-parse", "HEAD"), incoming)
        state = json.loads(self.marker.read_text(encoding="utf-8"))
        self.assertEqual(state['fromCommit'], base)
        self.assertEqual(state['source'], 'project')
        export = self.box.wt / "projects/demo/index/db-text/runs.jsonl"
        original = export.read_bytes()
        self.save("pc", "fixture: save while restore still fails", succeeds=False)
        self.assertEqual(export.read_bytes(), original)
        self.assertEqual(git(self.box.wt, "rev-parse", "HEAD"), incoming)

        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("DROP TRIGGER reject_incoming")
            con.execute("INSERT INTO tasks (id, title) VALUES (1, 'local unsaved task')")
        outside = self.box.wt / "unrelated-staged.md"
        outside.write_text("Remain staged through the DB-only recovery commit.\n", encoding="utf-8")
        git(self.box.wt, "add", "--", outside.name)
        self.save("pc", "--push")
        self.assertEqual(git(self.box.wt, "diff", "--cached", "--name-only"), outside.name)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.box.db("pc", "SELECT status FROM runs WHERE folder='project-recovery'"), [("reported",)])
        self.assertIn("project-recovery", git(self.box.bare, "show", "projects/demo:projects/demo/index/db-text/runs.jsonl"))
        self.assertIn("local unsaved task", git(self.box.bare, "show", "projects/demo:projects/demo/index/db-text/tasks.jsonl"))

    def test_main_merge_imports_the_current_projects_rows_without_project_update(self):
        base = self.box.head()
        self.incoming_run("main-recovery")
        checkout = self.box.root / "main-edit"
        git(self.box.root, "clone", "-q", str(self.box.bare), str(checkout))
        git(checkout, "checkout", "origin/projects/demo", "--", "projects/demo")
        git(checkout, "commit", "-qm", "fixture: deliver current project snapshot on main")
        git(checkout, "push", "-q", "origin", "main")
        git(self.box.bare, "update-ref", "refs/heads/projects/demo", base)

        self.save("pc", "--push")
        self.assertEqual(self.box.db("pc", "SELECT status FROM runs WHERE folder='main-recovery'"), [("ordered",)])
        self.assertFalse(self.marker.exists())

    def test_absent_database_cannot_be_replaced_by_empty_catalog(self):
        self.db.replace(self.db.with_name("recovery-test-backup.db"))
        head = self.box.head()
        output = self.save("pc", "fixture: save with missing DB", succeeds=False)
        self.assertIn("init-project.py", output)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.box.head(), head)
        self.assertEqual(git(self.box.wt, "rev-parse", "HEAD"), head)


if __name__ == "__main__":
    unittest.main()

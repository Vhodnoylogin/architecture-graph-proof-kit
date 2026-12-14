"""Exercise package pin publication with disposable, local Git repositories."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "deploy/tools"))
import package_runtime as packages


def commit(repo):
    packages.git(repo, "add", "--all")
    packages.git(repo, "-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "Test input")


class UpdateAtomicTests(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file")
        self.enterContext(patch.dict(os.environ, env, clear=True))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo, source, self.archives = root / "journal", root / "source", root / "releases"
        self.repo.mkdir()
        source.mkdir()
        packages.git(source, "init", "-q", "-b", "main")
        for version in ("old", "new"):
            (source / "README.md").write_text(version)
            commit(source)
        self.old = packages.build_release(source, "HEAD^", self.archives)
        self.new = packages.build_release(source, "HEAD", self.archives)
        module = source / "projects/ledger/tools"
        module.mkdir(parents=True)
        (module / "sample.py").write_text("# local sample")
        commit(source)
        self.optional = packages.build_release(source, "HEAD", self.archives, "ledger")
        self.pin = packages.extension_pin_path("ledger")
        packages.git(self.repo, "init", "-q", "-b", "projects/ledger")
        (self.repo / packages.LOCK).write_text(packages.encode(self.old), newline="\n")
        (self.repo / ".gitignore").write_text("/README.md\n", newline="\n")
        commit(self.repo)
        self.lock = self.repo / ".git/index.lock"

    def update(self):
        packages.update_checkout(self.repo, self.new, self.archives, "ledger", self.optional)

    def test_ignored_pin_does_not_partially_stage_core_and_ignore_rules(self):
        (self.repo / ".gitignore").write_text("/README.md\n**/extension-lock.json\n", newline="\n")
        commit(self.repo)
        with self.assertRaisesRegex(ValueError, "git add"):
            self.update()
        self.assertEqual(packages.git(self.repo, "status", "--porcelain").stdout, b"")
        self.assertEqual(json.loads(packages.git(self.repo, "show", ":" + packages.LOCK).stdout), self.old)
        self.assertFalse((self.repo / self.pin).exists())
        self.assertFalse(self.lock.exists())

    def test_existing_writer_keeps_its_lock_and_worktree(self):
        self.lock.write_bytes(b"another writer")
        with self.assertRaises(FileExistsError):
            self.update()
        self.assertEqual(self.lock.read_bytes(), b"another writer")
        self.assertEqual(packages.git(self.repo, "status", "--porcelain").stdout, b"")

    def test_failure_after_add_preserves_concurrent_draft(self):
        original = packages.git

        def interleave(repo, *args, **kwargs):
            result = original(repo, *args, **kwargs)
            if args[0] == "add":
                (repo / ".gitignore").write_bytes(b"# concurrent work\n")
            return result

        with patch.object(packages, "git", side_effect=interleave):
            with self.assertRaisesRegex(ValueError, "changed during staging"):
                self.update()
        self.assertEqual((self.repo / ".gitignore").read_bytes(), b"# concurrent work\n")
        self.assertEqual(packages.git(self.repo, "status", "--porcelain").stdout, b" M .gitignore\n")
        self.assertFalse(self.lock.exists())

    def test_ignored_untracked_pin_remains_a_draft(self):
        (self.repo / ".gitignore").write_text("**/extension-lock.json\n", newline="\n")
        commit(self.repo)
        draft = self.repo / self.pin
        draft.parent.mkdir(parents=True)
        draft.write_bytes(b"draft")
        with self.assertRaisesRegex(ValueError, "untracked project pin"):
            self.update()
        self.assertEqual(draft.read_bytes(), b"draft")
        self.assertEqual(packages.git(self.repo, "status", "--porcelain").stdout, b"")
        self.assertFalse(self.lock.exists())

    def test_paired_update_stages_exact_pins_as_one_change(self):
        self.update()
        self.assertEqual(json.loads(packages.git(self.repo, "show", ":" + packages.LOCK).stdout), self.new)
        self.assertEqual(json.loads(packages.git(self.repo, "show", ":" + self.pin).stdout), self.optional)
        changed = packages.git(self.repo, "diff", "--cached", "--name-only").stdout.decode().splitlines()
        self.assertCountEqual(changed, [packages.LOCK, ".gitignore", self.pin])
        self.assertEqual(packages.git(self.repo, "diff").stdout, b"")
        self.assertFalse(self.lock.exists())

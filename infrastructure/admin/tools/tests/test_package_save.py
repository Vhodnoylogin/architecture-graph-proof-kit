"""A package-backed journal cannot stage runtime or load an implicit newer release."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "infrastructure/deploy/tools"))

import guard_commit
import package_runtime
import save


class PackageSaveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.release_source = self.root / "architecture"
        self.repo = self.root / "journal"
        self.release_directory = self.root / "releases"
        self.project = self.repo / "projects/demo"
        self.source_path = "infrastructure/admin/README.md"
        self.release_source.mkdir()
        self.repo.mkdir()
        self.git(self.release_source, "init", "-q", "-b", "main")
        self.write(self.release_source / self.source_path, "Architecture source\n")
        self.commit(self.release_source)
        self.pin = package_runtime.build_release(self.release_source, "main", self.release_directory)
        self.git(self.repo, "init", "-q", "-b", "projects/demo")
        self.write(self.project / "AI.md", "Journal map\n")
        self.write(self.repo / ".gitignore", "/infrastructure\n")
        self.write(self.repo / package_runtime.LOCK, package_runtime.encode(self.pin))
        self.commit(self.repo)
        package_runtime.install_projection(self.repo, "demo", self.release_directory)
        self.enterContext(patch.object(save, "REPO", self.repo))
        self.enterContext(patch.object(save, "P", SimpleNamespace(
            project_id="demo", repo_project=self.project, local=self.root / "local",
            admin_tools=self.repo / "infrastructure/admin/tools")))

    def write(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def commit(self, repo):
        self.git(repo, "add", "--all")
        self.git(repo, "-c", "user.name=Package test", "-c", "user.email=test@local",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")

    def test_normal_journal_change_and_forced_shared_projection(self):
        self.write(self.project / "knowledge/fact.md", "A local result.\n")
        self.git(self.repo, "add", "--", "projects/demo/knowledge/fact.md")
        self.assertEqual(guard_commit.check(self.repo), 0)
        self.git(self.repo, "add", "-f", "--", self.source_path)
        self.assertEqual(guard_commit.check(self.repo), 1)

    def test_release_metadata_has_no_build_clock_or_host_dependency(self):
        archive = self.release_directory / (self.pin["sha256"] + ".zip")
        with ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.create_system, 3)

    def test_journal_cannot_add_operational_code_with_a_new_name(self):
        source = "projects/demo/index/new-utility.py"
        self.write(self.repo / source, "# Operational code\n")
        self.git(self.repo, "add", "--", source)
        self.assertEqual(guard_commit.check(self.repo), 1)

    def test_staged_pin_change_and_tampered_runtime_are_rejected(self):
        changed = dict(self.pin, sha256="a" * 64)
        self.write(self.repo / package_runtime.LOCK, package_runtime.encode(changed))
        self.git(self.repo, "add", "--", package_runtime.LOCK)
        self.assertEqual(guard_commit.check(self.repo), 1)
        self.git(self.repo, "restore", "--staged", "--worktree", "--", package_runtime.LOCK)
        self.write(self.repo / self.source_path, "Changed local projection\n")
        self.write(self.project / "knowledge/fact.md", "A local result.\n")
        self.git(self.repo, "add", "--", "projects/demo/knowledge/fact.md")
        self.assertEqual(guard_commit.check(self.repo), 1)

    def test_generic_direct_save_advances_checkpoint(self):
        mock_store = self.enterContext(patch.object(save, "versioned_store")).return_value
        mock_store.stage.return_value = "pinned-native-revision"
        self.enterContext(patch.object(save, "check_product_changes", return_value=False))
        real_run = save.run

        def execute(*command, **kwargs):
            if command[0] == sys.executable:
                return None
            return real_run(*command, **kwargs)

        # The independently validated Dolt store is stubbed here. This checks the
        # orchestration on a project that has no product controls or staged code.
        self.enterContext(patch.object(save, "run", side_effect=execute))
        self.enterContext(patch.object(save, "sync_maps"))
        synchronize = self.enterContext(patch.object(save, "synchronize_after_save"))
        self.assertEqual(save.save("Local result", local_only=True), (False, "local", True))
        mock_store.write_pointer.assert_called_once_with("pinned-native-revision")
        synchronize.assert_not_called()

    def test_explicit_transfer_accepts_file_origin_and_rejects_network_destination(self):
        origin = self.root / "local-file.git"
        self.git(self.root, "init", "--bare", str(origin))
        self.git(self.repo, "remote", "add", "origin", origin.as_uri())
        isolated = SimpleNamespace(name=os.name, environ={})
        with patch.object(save, "os", isolated):
            save.require_package_storage_origin()
            self.assertEqual(isolated.environ["GIT_ALLOW_PROTOCOL"], "file")
        self.git(self.repo, "remote", "set-url", "--push", "origin", "ssh://example.invalid/repo")
        with self.assertRaisesRegex(ValueError, "local file origin"):
            save.require_package_storage_origin()


if __name__ == "__main__":
    unittest.main()

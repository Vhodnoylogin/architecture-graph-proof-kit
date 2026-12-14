"""A package-backed journal cannot stage runtime or load an implicit newer release."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "infrastructure/deploy/tools"))

import guard_commit
from dolt_native import DoltNative, git_remote_url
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

    def test_explicit_transfer_accepts_file_origin_and_rejects_split_destination(self):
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

    def test_package_network_addresses_pin_one_protocol_for_git_and_dolt(self):
        self.git(self.repo, 'remote', 'add', 'origin', 'https://example.invalid/team/demo.git')
        for address, protocol, expected in (
                ('https://example.invalid/team/demo.git', 'https', 'https://example.invalid/team/demo.git'),
                ('ssh://git@example.invalid:2222/team/demo.git', 'ssh', 'ssh://git@example.invalid:2222/team/demo.git'),
                ('git@example.invalid:team/demo.git', 'ssh', 'ssh://git@example.invalid/team/demo.git')):
            with self.subTest(address=address):
                self.git(self.repo, 'remote', 'set-url', 'origin', address)
                self.git(self.repo, 'remote', 'set-url', '--push', 'origin', address)
                isolated = SimpleNamespace(name=os.name, environ={})
                with patch.object(save, 'os', isolated), patch.object(save, 'run_net') as net:
                    save.require_package_storage_origin()
                    net.assert_not_called()
                self.assertEqual(isolated.environ['GIT_ALLOW_PROTOCOL'], protocol)
                self.assertEqual(git_remote_url(address), 'git+' + expected)
                if address.startswith('git@'):
                    native = DoltNative(Path(sys.executable), self.root / 'scratch', 'demo')
                    self.assertEqual(native._use_origin(address), 'git+' + expected)
                    self.assertEqual(native.git_url_aliases, [(f'url.{address}.insteadOf', expected)])
                    native._use_origin(expected)
                    self.assertEqual(native.git_url_aliases, [])
                isolated.environ['GIT_ALLOW_PROTOCOL'] = 'file'
                with patch.object(save, 'os', isolated), self.assertRaises(ValueError):
                    save.require_package_storage_origin()
                self.assertEqual(isolated.environ['GIT_ALLOW_PROTOCOL'], 'file')

    def test_ambiguous_rewritten_or_credentialed_origins_never_transfer_or_echo_the_url(self):
        with self.assertRaises(ValueError):
            save.require_package_storage_origin()
        origin = 'https://example.invalid/team/demo.git'
        self.git(self.repo, 'remote', 'add', 'origin', origin)
        for bad in ('https://secret@example.invalid/repo', 'https://user:secret@example.invalid/repo',
                    'ssh://user:secret@example.invalid/repo', 'git@example.invalid:repo?token=secret.git',
                    'https://example.invalid/repo?token=secret', 'https://example.invalid/repo#secret',
                    'https:///missing-host', 'https://host:', 'ssh://git@host:bad/repo',
                    'file://other/share', 'http://example.invalid/repo', 'ext::command',
                    'relative/path', 'https://example.invalid/team/../other', 'https://example.invalid/repo\n'):
            with self.subTest(bad=bad):
                self.git(self.repo, 'config', 'remote.origin.url', bad)
                with self.assertRaises(ValueError) as error:
                    package_runtime.journal_transport(self.repo)
                self.assertNotIn('secret', str(error.exception))
        self.git(self.repo, 'config', 'remote.origin.url', origin)
        for field in ('url', 'pushurl'):
            with self.subTest(field=field):
                self.git(self.repo, 'config', '--add', 'remote.origin.' + field, origin)
                if field == 'pushurl':
                    self.git(self.repo, 'config', '--add', 'remote.origin.pushurl', origin)
                with self.assertRaises(ValueError):
                    package_runtime.journal_transport(self.repo)
                self.git(self.repo, 'config', '--unset-all', 'remote.origin.' + field)
                self.git(self.repo, 'config', 'remote.origin.url', origin)
        self.git(self.repo, 'config', 'url.https://secret@example.invalid/.insteadOf', 'https://example.invalid/')
        with self.assertRaises(ValueError) as error:
            package_runtime.journal_transport(self.repo)
        self.assertNotIn('secret', str(error.exception))

    def test_acknowledgement_requires_exact_readback_without_unrelated_branch_cleanup(self):
        branch = 'projects/demo'
        origin = self.root / 'journal.git'
        self.git(self.root, 'init', '-q', '--bare', str(origin))
        self.git(self.repo, 'remote', 'add', 'origin', str(origin))
        head = self.git(self.repo, 'rev-parse', 'HEAD')
        store = Mock(pid='demo', origin=str(origin))
        store.point_at.return_value = 'a' * 32
        store.native.fetch_checkpoint.return_value = 'b' * 32
        with patch.object(save, 'FAILS', []), patch.object(save, 'sweep_sessions') as sweep, \
                patch('save_network.P', save.P):
            self.assertFalse(save.push(branch, store=store))
            self.assertEqual(self.git(origin, 'rev-parse', branch), head)
            store.native.fetch_checkpoint.assert_called_once_with('a' * 32)
            with self.assertRaisesRegex(ValueError, 'could not be confirmed'):
                save.push(branch, store=store)
            store.native.fetch_checkpoint.return_value = 'a' * 32
            self.assertTrue(save.push(branch, store=store))
            sweep.assert_not_called()

    def test_local_save_survives_missing_origin_and_remote_denial(self):
        self.git(self.repo, 'config', 'user.name', 'Local draft')
        self.git(self.repo, 'config', 'user.email', 'draft@example.invalid')
        self.write(save.P.local / 'paths.json', '{"aiAdapter":"codex"}')
        save.P.index = self.project / 'index'
        save.P.db = save.P.local / 'index/index.db'
        self.enterContext(patch.object(save, 'NET_SKIP', False))
        self.enterContext(patch.object(save, 'FAILS', []))
        self.enterContext(patch.object(save, 'root_claude'))
        self.enterContext(patch.object(save, 'check_product_changes', return_value=False))
        self.enterContext(patch('cycle_supervisor.enabled', return_value=False))
        real = save.run

        def observe(*command, **kwargs):
            if command[0] == sys.executable:
                self.assertEqual(os.environ['GIT_NO_LAZY_FETCH'], '1')
                self.assertEqual(os.environ['GIT_ALLOW_PROTOCOL'], '')
                return
            return real(*command, **kwargs)

        self.enterContext(patch.object(save, 'run', side_effect=observe))
        net = self.enterContext(patch.object(save, 'run_net', side_effect=AssertionError('unexpected transfer')))
        initial = os.environ.get('GIT_ALLOW_PROTOCOL')
        for args, result in [(['--push', 'missing origin'], 1), (['--local-only', 'offline'], 0),
                             (['ordinary'], 0), (['--push', 'invalid origin'], 1)]:
            if args[-1] == 'offline':
                self.git(self.repo, 'remote', 'add', 'origin', 'https://secret@example.invalid/team/demo.git')
            self.write(self.project / 'note.md', args[-1])
            with patch.object(sys, 'argv', ['save.py', *args]):
                self.assertEqual(save.main(), result)
            self.assertEqual(self.git(self.repo, 'show', 'HEAD:projects/demo/note.md'), args[-1])
            self.assertTrue(save.save_state.read(save.P.local, local_only=True)['ok'])
            status = save.save_state.read(save.P.local)
            self.assertFalse(status['ok'])
            self.assertNotIn('secret', status['reason'])
            self.assertEqual(os.environ.get('GIT_ALLOW_PROTOCOL'), initial)
        net.assert_not_called()

    def test_failed_fetch_or_missing_incoming_dolt_precedes_any_git_merge(self):
        branch = 'projects/demo'
        origin = self.root / 'journal.git'
        self.git(self.root, 'init', '-q', '--bare', str(origin))
        self.git(self.repo, 'remote', 'add', 'origin', str(origin))
        self.git(self.repo, 'push', '-q', 'origin', branch)
        other = self.root / 'sibling'
        self.git(self.root, 'clone', '-q', '-b', branch, str(origin), str(other))
        self.write(other / 'projects/demo/message.md', 'incoming\n')
        self.commit(other)
        self.git(other, 'push', '-q', 'origin', branch)
        head = self.git(self.repo, 'rev-parse', 'HEAD')
        store = Mock(pid='demo', origin=str(origin))
        store.point_at.return_value = store.remote_point.return_value = 'a' * 32
        store.native.fetch_checkpoint.side_effect = ValueError('checkpoint unavailable')
        with patch.object(save, 'run_net', return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(ValueError, 'refresh'):
                save.merge_project(branch, store=store)
        with patch('save_network.P', save.P), self.assertRaisesRegex(ValueError, 'checkpoint unavailable'):
            save.merge_project(branch, store=store)
        self.assertEqual(self.git(self.repo, 'rev-parse', 'HEAD'), head)
        self.assertFalse((self.project / 'message.md').exists())


if __name__ == "__main__":
    unittest.main()

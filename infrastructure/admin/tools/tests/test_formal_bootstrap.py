"""Local bootstrap choices with temporary worktrees and a stand-in solver installer."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[4]
TOOLS = Path('infrastructure/deploy/tools')
sys.path.insert(0, str(REPO / TOOLS))
spec = importlib.util.spec_from_file_location('formal_bootstrap_fixture', REPO / TOOLS / 'init-project.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)

INSTALLER = '''from pathlib import Path
import json

local = Path.cwd().parent / "local"
cfg = json.loads((local / "paths.json").read_text(encoding="utf-8"))
with (local / "installer-runs").open("a", encoding="utf-8") as calls:
    print(cfg["formalVerification"], file=calls)
raise SystemExit(int((local / "installer-failure").exists()))
'''

PINNED_DOLT = '''from pathlib import Path

def mark(project, *, direct):
    assert direct
    path = project / "index/db-storage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"version": 1, "backend": "dolt", "workingStore": "dolt"}', encoding="utf-8")

class ProjectStore:
    def __init__(self, repo, pid, *, provision):
        assert pid == "demo" and provision
        self.receipt = repo.parent / "local/pinned-dolt"

    def bootstrap(self):
        self.receipt.write_text("bootstrapped", encoding="utf-8")

    def require_readable(self):
        assert self.receipt.read_text(encoding="utf-8") == "bootstrapped"
        self.receipt.write_text("validated", encoding="utf-8")
'''

PINNED_CODEX = '''def sync_root(root, repo, pid):
    assert root == repo.parent and pid == "demo"
    path = root / "local/pinned-codex"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("installed", encoding="utf-8")
    return ["Pinned Codex fixture"]
'''


class FormalBootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        protocol = os.environ.get('GIT_ALLOW_PROTOCOL')
        if protocol is None:
            self.addCleanup(os.environ.pop, 'GIT_ALLOW_PROTOCOL', None)
        else:
            self.addCleanup(os.environ.__setitem__, 'GIT_ALLOW_PROTOCOL', protocol)
        root = Path(temp).resolve()
        self.store = root / 'store'
        self.store.mkdir()
        self.root = root / 'project'
        self.root.mkdir()
        self.worktree = self.root / 'wt-store'
        self.local = self.root / 'local'
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Bootstrap Test')
        self.git('config', 'user.email', 'bootstrap@local')
        self.git('commit', '-q', '--allow-empty', '-m', 'older toolkit')
        self.enterContext(patch.object(deploy, 'store_dir', return_value=self.store))
        self.enterContext(patch.object(deploy, 'prepare_database'))
        self.initialize = self.enterContext(patch.object(deploy, 'initialize_new_database'))
        self.save = self.enterContext(patch.object(deploy, 'save_initial_project', return_value=0))
        self.attach = self.enterContext(patch.object(deploy, 'setup_attached_project', return_value=0))
        self.enterContext(patch('claude_harness.sync_root', return_value=[]))
        self.codex = self.enterContext(patch('codex_harness.sync_root', return_value=[]))

    def git(self, *args, cwd=None):
        return subprocess.run(['git', '-C', str(cwd or self.store), *args], capture_output=True, check=True)

    def add_installer(self):
        path = self.store / TOOLS / 'formal-install.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(INSTALLER, encoding='utf-8')
        self.git('add', str(TOOLS / path.name))
        self.git('commit', '-qm', 'add solver installer')

    def add_package(self, *, with_generator=True):
        source = self.store.parent / 'package-source'
        source.mkdir()
        self.git('init', '-q', '-b', 'main', cwd=source)
        sources = {
            'AI.md': 'Archive fixture',
            TOOLS / 'dolt_project.py': PINNED_DOLT,
            TOOLS / 'codex_harness.py': PINNED_CODEX,
        }
        if with_generator:
            generator = TOOLS / 'project_module.py'
            sources[generator] = (REPO / generator).read_text(encoding='utf-8').replace(
                '# Чат-проект: {name}', '# Archived map: {name}')
        for relative, content in sources.items():
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        self.git('add', '--all', cwd=source)
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@local',
                 'commit', '-qm', 'Archived toolkit', cwd=source)
        release_dir = self.store.parent / 'releases'
        pin = deploy.package_runtime.build_release(source, 'main', release_dir)
        (self.store / 'architecture-lock.json').write_text(json.dumps(pin), encoding='utf-8')
        (self.store / '.gitignore').write_text('/AI.md\n/infrastructure/\n', encoding='utf-8')
        self.git('add', '--all')
        self.git('commit', '-qm', 'Select the archived toolkit')
        return ('--journal-store', str(self.store), '--release-dir', str(release_dir),
                '--formal-tools', 'off', '--adapter', 'codex')

    def bootstrap(self, *args, tty=False, answers=()):
        argv = ['init-project.py', '--id', 'demo', '--root', str(self.root), *args]
        with (patch.object(sys, 'argv', argv), patch.object(sys.stdin, 'isatty', return_value=tty),
              patch('builtins.input', side_effect=answers) as prompt,
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as error):
            code = deploy.main()
        return code, prompt.call_count, error.getvalue()

    def config(self):
        return json.loads((self.local / 'paths.json').read_text(encoding='utf-8'))

    def installed(self):
        log = self.local / 'installer-runs'
        return log.read_text(encoding='utf-8').splitlines() if log.exists() else []

    def test_interactive_no_persists_and_explicit_install_reenables(self):
        self.add_installer()
        self.assertEqual(self.bootstrap(tty=True, answers=['n'])[:2], (0, 1))
        self.assertEqual(self.bootstrap(tty=True)[:2], (0, 0))
        self.assertEqual(self.config()['formalVerification'], 'off')
        self.assertEqual(self.installed(), [])
        self.assertEqual(self.bootstrap('--formal-tools', 'install')[:2], (0, 0))
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), ['auto'])

    def test_noninteractive_deployment_leaves_choice_unset(self):
        self.add_installer()
        self.assertEqual(self.bootstrap()[:2], (0, 0))
        self.assertNotIn('formalVerification', self.config())
        self.assertEqual(self.installed(), [])
        self.assertEqual(self.bootstrap('--formal-tools', 'off')[:2], (0, 0))
        self.assertEqual(self.config()['formalVerification'], 'off')

    def test_installer_failure_preserves_success_and_explicit_retry(self):
        self.add_installer()

        def fail_installer(*args):
            (self.local / 'installer-failure').touch()
            return 0

        self.save.side_effect = fail_installer
        code, prompts, error = self.bootstrap(tty=True, answers=['yes'])
        self.assertEqual(code, 0)
        self.assertEqual(prompts, 1)
        self.assertIn('--formal-tools install', error)
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), ['auto'])
        self.save.side_effect = None
        (self.local / 'installer-failure').unlink()
        self.assertEqual(self.bootstrap(tty=True)[:2], (0, 0))
        self.assertEqual(self.installed(), ['auto'])
        self.assertEqual(self.bootstrap('--formal-tools', 'install')[:2], (0, 0))
        self.assertEqual(self.installed(), ['auto', 'auto'])

    def test_existing_branch_uses_its_pinned_toolkit(self):
        journal = self.store / 'projects/demo'
        journal.mkdir(parents=True)
        (journal / 'CLAUDE.md').write_text('# Project at the existing branch\n', encoding='utf-8')
        self.git('add', 'projects/demo')
        self.git('commit', '-qm', 'existing project journal')
        self.git('branch', 'projects/demo')
        before = self.git('rev-parse', 'projects/demo').stdout
        self.add_installer()

        code, prompts, error = self.bootstrap('--formal-tools', 'install')
        self.assertEqual(code, 1)
        self.assertEqual(prompts, 0)
        self.assertIn('installer is missing', error)
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), [])
        self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.worktree).stdout, before)
        self.attach.assert_called_once_with(self.worktree / TOOLS, 'demo', self.config())
        self.initialize.assert_not_called()
        self.save.assert_not_called()

    def test_missing_installer_reports_unavailable(self):
        code, prompts, error = self.bootstrap('--formal-tools', 'install')
        self.assertEqual(code, 1)
        self.assertEqual(prompts, 0)
        self.assertIn('installer is missing', error)
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), [])

    def test_explicit_installer_failure_returns_error_and_can_be_retried(self):
        self.add_installer()
        self.local.mkdir()
        failure = self.local / 'installer-failure'
        failure.touch()

        code, prompts, error = self.bootstrap('--formal-tools', 'install')
        self.assertEqual(code, 1)
        self.assertEqual(prompts, 0)
        self.assertIn('--formal-tools install', error)
        self.assertEqual(self.installed(), ['auto'])
        failure.unlink()
        self.assertEqual(self.bootstrap('--formal-tools', 'install')[:2], (0, 0))
        self.assertEqual(self.installed(), ['auto', 'auto'])

    def test_missing_generator_fails_before_creating_worktree(self):
        options = self.add_package(with_generator=False)
        with self.assertRaisesRegex(SystemExit, 'project generator'):
            self.bootstrap(*options)
        self.assertFalse(self.worktree.exists())
        self.assertFalse(self.git('branch', '--list', 'projects/demo').stdout)

    def test_package_origin_checked_before_first_fetch_and_creation_stays_local(self):
        options = self.add_package()
        url = 'https://example.invalid/team/store.git'
        self.git('remote', 'add', 'origin', url)
        self.git('remote', 'set-url', '--push', 'origin', 'https://secret@example.invalid/team/other.git')
        with patch.object(deploy, 'fetch_origin') as fetch, self.assertRaises(SystemExit) as error:
            self.bootstrap(*options)
        self.assertNotIn('secret', str(error.exception))
        fetch.assert_not_called()
        self.assertFalse(self.worktree.exists())
        self.git('remote', 'set-url', '--push', 'origin', url)

        def inspect_transport(store):
            self.assertEqual(os.environ['GIT_ALLOW_PROTOCOL'], 'https')
            return True

        with (patch.dict(os.environ, {'GIT_ALLOW_PROTOCOL': 'file:https'}),
              patch.object(deploy, 'fetch_origin', side_effect=inspect_transport) as fetch,
              patch.object(deploy, 'require_available_project_id') as available):
            self.assertEqual(self.bootstrap(*options)[:2], (0, 0))
            self.assertEqual(os.environ['GIT_ALLOW_PROTOCOL'], 'file:https')
        fetch.assert_called_once_with(self.store)
        available.assert_called_once_with(self.store, 'demo')
        self.save.assert_called_once_with(self.worktree / TOOLS, 'project', detached=True)

    def test_packaged_creation_uses_archived_database_initializer_and_adapter(self):
        options = self.add_package()
        self.assertEqual(self.bootstrap(*options)[:2], (0, 0))
        self.initialize.assert_not_called()
        self.codex.assert_not_called()
        self.assertEqual((self.local / 'pinned-dolt').read_text(encoding='utf-8'), 'bootstrapped')
        self.assertEqual((self.local / 'pinned-codex').read_text(encoding='utf-8'), 'installed')
        self.save.assert_called_once_with(self.worktree / TOOLS, 'project', detached=True)
        project = self.worktree / 'projects/demo'
        self.assertTrue((project / 'AI.md').read_text(encoding='utf8').startswith('# Archived map:'))
        self.assertEqual(json.loads((project / 'index/graph-sources.json').read_bytes()),
                         {'version': 1, 'project': 'demo', 'products': []})

    def test_generic_packaged_attachment_uses_archived_database_toolkit_and_adapter(self):
        options = self.add_package()
        self.git('switch', '-qc', 'projects/demo')
        journal = self.store / 'projects/demo'
        journal.mkdir(parents=True)
        (journal / 'AI.md').write_text('Pinned journal', encoding='utf-8')
        deploy.mark_dolt(journal, direct=True)
        self.git('add', '--', 'projects/demo')
        self.git('commit', '-qm', 'Generic direct Dolt project')
        before = self.git('rev-parse', 'HEAD').stdout
        self.git('switch', '-q', 'main')

        self.enterContext(patch.object(deploy, 'ProjectStore', side_effect=AssertionError('Launcher used')))
        self.assertEqual(self.bootstrap(*options)[:2], (0, 0))
        self.assertEqual((self.local / 'pinned-dolt').read_text(encoding='utf-8'), 'validated')
        self.assertEqual((self.local / 'pinned-codex').read_text(encoding='utf-8'), 'installed')
        self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.worktree).stdout, before)
        self.codex.assert_not_called()
        self.save.assert_not_called()

    def test_cloud_never_asks_for_pc_installation(self):
        with patch.object(deploy, 'cloud', return_value=0) as cloud:
            self.assertEqual(self.bootstrap('--cloud', tty=True)[:2], (0, 0))
            with self.assertRaises(SystemExit) as invalid:
                self.bootstrap('--cloud', '--formal-tools', 'install', tty=True)
        self.assertEqual(invalid.exception.code, 2)
        cloud.assert_called_once()
        self.assertFalse((self.local / 'paths.json').exists())

    def test_new_projects_reject_legacy_storage_before_checkout(self):
        for args in ((), ('--cloud', '--new', 'demo')):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                self.bootstrap(*args, '--db-backend', 'sqlite')
            self.assertEqual(error.exception.code, 2)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.git('branch', '--list', 'projects/demo').stdout, b'')
        self.initialize.assert_not_called()
        self.save.assert_not_called()

    def test_legacy_codex_journal_recovers_client_choice_on_new_pc(self):
        self.git('switch', '-qc', 'projects/demo')
        journal = Path('projects/demo')
        (self.store / journal).mkdir(parents=True)
        (self.store / journal / 'AI.md').write_text('# Existing Codex project\n', encoding='utf-8')
        self.git('add', str(journal))
        self.git('commit', '-qm', 'existing Codex project')
        self.git('switch', '-q', 'main')

        self.assertEqual(self.bootstrap(tty=True, answers=['n'])[:2], (0, 1))
        self.assertEqual(self.config()['aiAdapter'], 'codex')
        self.assertFalse((self.worktree / journal / 'CLAUDE.md').exists())

    def test_legacy_remote_project_is_rejected_before_creating_checkout_or_journal(self):
        origin = self.store.parent / 'legacy-origin.git'
        origin.mkdir()
        self.git('init', '-q', '--bare', '-b', 'main', cwd=origin)
        self.git('switch', '-qc', 'projects/demo')
        for name in ('admin/README.md', 'deploy/README.md', 'demo/CLAUDE.md'):
            old = self.store / name
            old.parent.mkdir(exist_ok=True)
            old.write_text('# Legacy fixture\n', encoding='utf-8')
        self.git('add', 'admin', 'deploy', 'demo')
        self.git('commit', '-qm', 'legacy layout')
        before = self.git('rev-parse', 'HEAD').stdout
        self.git('switch', '-q', 'main')
        self.git('remote', 'add', 'origin', str(origin))
        self.git('push', '-q', 'origin', 'main', 'projects/demo')
        self.git('branch', '-D', 'projects/demo')

        with self.assertRaisesRegex(SystemExit, r'projects/demo .*origin/projects/demo.*layout-transition\.md'):
            self.bootstrap('--formal-tools', 'install')

        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.git('status', '--porcelain').stdout, b'')
        self.assertEqual(self.git('rev-parse', 'origin/projects/demo').stdout, before)
        self.assertEqual(self.git('branch', '--list', 'projects/demo').stdout, b'')
        self.save.assert_not_called()

    def test_existing_checkout_with_untracked_legacy_map_is_rejected_without_writes(self):
        self.git('worktree', 'add', '-q', '-b', 'projects/demo', str(self.worktree))
        old_map = self.worktree / 'demo' / 'AI.md'
        old_map.parent.mkdir()
        old_map.write_text('# Unsaved legacy journal\n', encoding='utf-8')

        with self.assertRaisesRegex(SystemExit, r'projects/demo.*layout-transition\.md'):
            self.bootstrap(tty=True)

        self.assertEqual(old_map.read_text(encoding='utf-8'), '# Unsaved legacy journal\n')
        self.assertEqual(list(self.root.iterdir()), [self.worktree])
        self.assertFalse((self.worktree / 'projects' / 'demo').exists())
        self.assertEqual(self.git('status', '--porcelain', cwd=self.worktree).stdout.strip(), b'?? demo/')
        self.save.assert_not_called()

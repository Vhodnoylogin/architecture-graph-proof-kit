"""Local bootstrap choices with temporary worktrees and a stand-in solver installer."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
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


class FormalBootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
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
        self.enterContext(patch('codex_harness.sync_root', return_value=[]))

    def git(self, *args, cwd=None):
        return subprocess.run(['git', '-C', str(cwd or self.store), *args], capture_output=True, check=True)

    def add_installer(self):
        path = self.store / TOOLS / 'formal-install.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(INSTALLER, encoding='utf-8')
        self.git('add', str(TOOLS / path.name))
        self.git('commit', '-qm', 'add solver installer')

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
        self.assertEqual((code, prompts), (0, 1))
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
        self.assertEqual((code, prompts), (0, 0))
        self.assertIn('installer is missing', error)
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), [])
        self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.worktree).stdout, before)
        self.attach.assert_called_once_with(self.worktree / TOOLS, 'demo', self.config())
        self.initialize.assert_not_called()
        self.save.assert_not_called()

    def test_missing_installer_reports_unavailable(self):
        code, prompts, error = self.bootstrap('--formal-tools', 'install')
        self.assertEqual((code, prompts), (0, 0))
        self.assertIn('installer is missing', error)
        self.assertEqual(self.config()['formalVerification'], 'auto')
        self.assertEqual(self.installed(), [])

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

"""Check the runtime used to attach a project with native subject tables."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[4] / 'infrastructure/deploy/tools'
sys.path.insert(0, str(TOOLS))
SPEC = importlib.util.spec_from_file_location('project_installer', TOOLS / 'init-project.py')
INSTALLER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALLER)


class SubjectAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.git('init', '-q')
        self.runtime = self.repo / 'infrastructure/deploy/tools/dolt_project.py'
        self.runtime.parent.mkdir(parents=True)
        self.runtime.write_text("""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'admin/tools'))
from subject_fixture import receipt


class ProjectStore:
    def __init__(self, repo, pid, *, provision):
        assert pid == 'demo' and provision
        self.log = repo / 'receipt'

    def bootstrap(self):
        self.log.write_text(receipt, encoding='utf-8')

    def require_readable(self):
        assert self.log.read_text(encoding='utf-8') == receipt
        self.log.write_text(receipt + ' validated', encoding='utf-8')
""", encoding='utf-8')
        admin = self.repo / 'infrastructure/admin/tools'
        admin.mkdir(parents=True)
        (admin / 'subject_fixture.py').write_text("receipt = 'Git fixture'\n", encoding='utf-8')
        self.pin = self.repo / 'projects/demo/index/dolt-head.json'
        self.pin.parent.mkdir(parents=True)
        self.pin.write_text('{"version": 1, "commit": "' + 'a' * 32 + '"}\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'Pin the subject runtime')
        self.revision = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.check_output(
            ['git', '-C', str(self.repo), '-c', 'user.name=Fixture',
             '-c', 'user.email=fixture@example.invalid', *args], text=True, timeout=20,
        ).strip()

    def test_restoration_uses_committed_deploy_and_admin_tools(self):
        self.runtime.write_text("raise AssertionError('Used an edited worktree module')\n", encoding='utf-8')
        INSTALLER.restore_subject_database(self.repo, 'demo', self.revision)
        self.assertEqual((self.repo / 'receipt').read_text(encoding='utf-8'), 'Git fixture validated')
        self.assertEqual(self.git('rev-parse', 'HEAD'), self.revision)

    def test_refuses_custom_snapshot_without_its_pin(self):
        self.git('rm', '-q', str(self.pin))
        self.git('commit', '-qm', 'Remove the checkpoint')
        with self.assertRaisesRegex(SystemExit, 'no Dolt checkpoint'):
            INSTALLER.restore_subject_database(self.repo, 'demo', self.git('rev-parse', 'HEAD'))
        self.assertFalse((self.repo / 'receipt').exists())

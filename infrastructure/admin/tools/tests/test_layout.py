"""Nested layout: scope, staged guards, real resolvers and common-only publication."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
sys.path.insert(0, str(REPO / 'infrastructure/admin/tools'))
import layout
import guard_commit
import knowledge_freshness as freshness
import catalog
import save

class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        # Windows runners may expose TEMP through a DOS short-name alias.
        self.root = Path(self.temp.name).resolve() / 'chat root'
        self.repo = self.root / 'wt-meta'
        self.repo.mkdir(parents=True)
        (self.repo / 'projects/demo').mkdir(parents=True)
        (self.repo / 'projects/demo/AI.md').write_text('# Own map\n', encoding='utf-8')
        (self.repo / 'AI.md').write_text('# Entry\n', encoding='utf-8')
        (self.repo / 'infrastructure').mkdir()
        (self.repo / 'infrastructure/layout.json').write_text('{"version":2}', encoding='utf-8')
        self.env = dict(os.environ, GIT_AUTHOR_NAME='layout-test', GIT_COMMITTER_NAME='layout-test',
                        GIT_AUTHOR_EMAIL='test@local', GIT_COMMITTER_EMAIL='test@local')

    def tearDown(self):
        def unlock(func, path, exc):
            os.chmod(path, 0o700)
            func(path)
        shutil.rmtree(self.temp.name, onerror=unlock)
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], env=self.env, capture_output=True, text=True, encoding='utf-8', check=True).stdout.strip()

    def init(self):
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'layout-test')
        self.git('config', 'user.email', 'test@local')
        for rel in ('projects/other/AI.md', 'projects/other/knowledge/foreign.md'):
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('# Foreign\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('switch', '-qc', 'projects/demo')

    def test_journal_id_and_legacy_layout_fail_closed(self):
        for pid in ('../other', 'a/b', 'projects', 'infrastructure', '', 'ADMIN'):
            with self.assertRaises(ValueError):
                layout.project_path(self.repo, pid)
        self.assertEqual(layout.project_path(self.repo, 'demo'), self.repo / 'projects/demo')
        (self.repo / 'demo').mkdir()
        (self.repo / 'demo/AI.md').write_text('legacy')
        with self.assertRaisesRegex(ValueError, 'миграцию'):
            layout.project_path(self.repo, 'demo')

    def test_precommit_rejects_foreign_edit_and_whole_journal_deletion(self):
        self.init()
        p = self.repo / 'projects/other/knowledge/foreign.md'
        p.write_text('changed')
        self.git('add', '.')
        self.assertEqual(guard_commit.check(self.repo), 1)
        self.git('reset', '--hard', '-q')
        self.git('rm', '-qr', 'projects/other')
        self.assertEqual(guard_commit.check(self.repo), 1)

    def test_precommit_accepts_own_journal_and_refuses_loose_projects_files(self):
        self.init()
        p = self.repo / 'projects/demo/report.md'
        p.write_text('own')
        self.git('add', '.')
        self.assertEqual(guard_commit.check(self.repo), 0)
        (self.repo / 'projects/global.md').write_text('loose')
        self.git('add', '.')
        self.assertEqual(guard_commit.check(self.repo), 1)

    def test_precommit_allows_retiring_hosted_workflow_but_rejects_adding_it(self):
        self.init()
        rel = '.github/workflows/check.yml'
        workflow = self.repo / rel
        workflow.parent.mkdir(parents=True)
        workflow.write_text('name: hosted checks\n', encoding='utf-8')
        self.git('add', rel)
        with patch.object(guard_commit, 'require'):
            self.assertEqual(guard_commit.check(self.repo), 1)
            self.git('commit', '-qm', 'fixture for legacy workflow')
            self.git('rm', rel)
            self.assertEqual(guard_commit.check(self.repo), 0)

    def test_save_scope_omits_absent_optional_root_and_stages_its_last_file_deletion(self):
        self.init()
        with patch.object(save, 'REPO', self.repo), patch.object(save.P, 'repo_project', self.repo / 'projects/demo'), patch.object(save.P, 'project_id', 'demo'):
            self.assertNotIn('.github', save.pathspecs())
            passive = self.repo / '.github/ISSUE_TEMPLATE.md'
            passive.parent.mkdir()
            passive.write_text('Report the observed result.\n', encoding='utf-8')
            self.git('add', '-A', '--', *save.pathspecs())
            self.git('commit', '-qm', 'passive repository metadata')
            passive.unlink()
            passive.parent.rmdir()
            self.assertIn('.github', save.pathspecs())
            self.git('add', '-A', '--', *save.pathspecs())
            self.assertEqual(self.git('diff', '--cached', '--name-status'), 'D\t.github/ISSUE_TEMPLATE.md')
            self.git('commit', '-qm', 'retire optional metadata')
            self.assertNotIn('.github', save.pathspecs())

    def test_context_never_accepts_foreign_nested_project(self):
        for rel in ('projects/other/AI.md', 'projects/demo/../other/AI.md', 'projects/demo', 'demo/AI.md'):
            with self.assertRaises(ValueError):
                freshness.safe_path(self.repo, 'demo', rel)
        self.assertEqual(freshness.safe_path(self.repo, 'demo', 'projects/demo/AI.md'), self.repo / 'projects/demo/AI.md')

    def test_search_excludes_other_nested_journals(self):
        self.init()
        data = self.root / 'local/index'
        with patch.object(catalog.P, 'repo', self.repo), patch.object(catalog.P, 'project_id', 'demo'), patch.object(catalog.P, 'index_data', data):
            catalog.build_search([])
        import sqlite3
        with contextlib.closing(sqlite3.connect(data / 'search.db')) as con:
            paths = [r[0] for r in con.execute('SELECT path FROM pages')]
        self.assertTrue(any('projects/demo/AI.md' in p for p in paths))
        self.assertFalse(any('projects/other/' in p for p in paths))

    def test_save_scope_and_common_tree_keep_project_changes_out(self):
        self.init()
        self.assertNotIn('projects', save.COMMON)
        with patch.object(save, 'REPO', self.repo), patch.object(save.P, 'repo_project', self.repo / 'projects/demo'), patch.object(save.P, 'project_id', 'demo'):
            self.assertIn('projects/demo', save.pathspecs())
            (self.repo / 'projects/demo/own.md').write_text('own')
            (self.repo / 'projects/other/knowledge/foreign.md').write_text('foreign changed')
            self.assertEqual(save.stray_files(), ['projects/other/knowledge/foreign.md'])
            self.git('add', '.')
            self.git('commit', '-qm', 'journals')
            common = self.repo / 'infrastructure/admin/knowledge/test.md'
            common.parent.mkdir(parents=True)
            common.write_text('shared')
            self.git('add', '.')
            self.git('commit', '-qm', 'common')
            candidate = save.build_request('main', 'projects/demo', 'fixture')
        changed = self.git('diff', '--name-only', 'main', candidate).splitlines()
        self.assertEqual(changed, ['infrastructure/admin/knowledge/test.md'])

    def test_common_publication_refuses_old_layout_main(self):
        self.init()
        self.git('switch', '-qc', 'legacy', 'main')
        self.git('rm', '-q', 'infrastructure/layout.json')
        self.git('commit', '-qm', 'old layout')
        self.git('switch', '-q', 'projects/demo')
        with patch.object(save, 'REPO', self.repo):
            with self.assertRaisesRegex(SystemExit, 'структурного'):
                save.build_request('legacy', 'projects/demo', 'must not mix layouts')

    def test_nested_union_attributes_reach_database_and_goal_log(self):
        shutil.copyfile(REPO / '.gitattributes', self.repo / '.gitattributes')
        self.init()
        for rel in ('projects/demo/index/db-text/journal.jsonl', 'projects/demo/goals/g/log.md'):
            self.assertTrue(self.git('check-attr', 'merge', '--', rel).endswith(': union'))

    def test_project_junction_cannot_alias_foreign_journal(self):
        target = self.repo / 'projects/other'
        target.mkdir()
        target.joinpath('AI.md').write_text('foreign')
        link = self.repo / 'projects/demo/alias'
        if os.name == 'nt':
            q = lambda p: "'" + str(p).replace("'", "''") + "'"
            command = 'New-Item -ItemType Junction -Path ' + q(link) + ' -Target ' + q(target) + ' | Out-Null'
            subprocess.run(['powershell', '-NoProfile', '-Command', command], check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)
        try:
            with self.assertRaisesRegex(ValueError, 'чужой'):
                freshness.safe_path(self.repo, 'demo', 'projects/demo/alias/AI.md')
        finally:
            if os.name == 'nt':
                os.rmdir(link)
            else:
                link.unlink()

    def test_historical_old_main_journal_is_not_inferred_as_active(self):
        self.init()
        self.git('switch', '-q', 'main')
        old = self.repo / 'demo'
        old.mkdir()
        (old / 'AI.md').write_text('historical old-main journal')
        self.git('add', '.')
        self.git('commit', '-qm', 'historical journal before relocation')
        self.git('switch', '-qc', 'work/layout')
        self.git('rm', '-qr', 'demo')
        self.git('commit', '-qm', 'relocated journal')
        tools = self.repo / 'infrastructure/deploy/tools'
        tools.mkdir(parents=True)
        for n in ('layout.py', 'paths.py'):
            shutil.copyfile(REPO / 'infrastructure/deploy/tools' / n, tools / n)
        code = 'import sys; sys.path.insert(0,sys.argv[1]); from paths import P; print(P.project_id)'
        out = subprocess.check_output([sys.executable, '-c', code, str(tools)], text=True).strip()
        self.assertEqual(out, 'chat-root')
        spec = importlib.util.spec_from_file_location('historical_init_fixture', REPO / 'infrastructure/deploy/tools/init-project.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.own_journals(self.repo), [])

    def test_generated_subject_proxy_loads_canonical_python_paths(self):
        tools = self.repo / 'infrastructure/deploy/tools'
        tools.mkdir(parents=True)
        for name in ('layout.py', 'paths.py'):
            shutil.copyfile(REPO / 'infrastructure/deploy/tools' / name, tools / name)
        local = self.root / 'local'
        local.mkdir()
        (local / 'paths.json').write_text('{"projectId":"demo"}', encoding='utf-8')
        spec = importlib.util.spec_from_file_location('layout_init_fixture', REPO / 'infrastructure/deploy/tools/init-project.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        subject = self.repo / 'projects/demo/tools'
        subject.mkdir()
        (subject / 'paths.py').write_text(mod.SHIMS['paths.py'], encoding='utf-8')
        result = subprocess.check_output([sys.executable, '-c', 'from paths import P; print(P.repo_project.as_posix())'], cwd=subject, text=True).strip()
        self.assertEqual(Path(result).resolve(), self.repo / 'projects/demo')

    def test_project_paths_extend_only_requested_fields_and_preserve_shared_identity(self):
        tools = self.repo / 'infrastructure/deploy/tools'
        tools.mkdir(parents=True)
        for name in ('layout.py', 'paths.py'):
            shutil.copyfile(REPO / 'infrastructure/deploy/tools' / name, tools / name)
        local = self.root / 'local'
        local.mkdir()
        (local / 'paths.json').write_text('{"projectId":"demo"}')
        helper = self.repo / 'projects/demo/tools/paths_ext.py'
        helper.parent.mkdir()
        helper.write_text("def extend(P, cfg):\n    P.project_id = 'other'\n    P.printer = 'demo'\n")
        code = ("from paths import P; import json; "
                "print(json.dumps([P.project_id, P._extended, P.printer, P.project_id]))")
        result = subprocess.run([sys.executable, '-B', '-O', '-c', code], cwd=tools,
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), ['demo', False, 'demo', 'demo'])

    def test_three_path_resolvers_use_same_nested_journal(self):
        tools = self.repo / 'infrastructure/deploy/tools'
        tools.mkdir(parents=True)
        for n in ('layout.py', 'paths.py', 'paths.ps1', 'paths.sh'):
            shutil.copyfile(REPO / 'infrastructure/deploy/tools' / n, tools / n)
        local = self.root / 'local'
        local.mkdir()
        (local / 'paths.json').write_text('{"projectId":""}', encoding='utf-8')
        code = 'import sys; sys.path.insert(0,sys.argv[1]); from paths import P; print(P.repo_project.as_posix())'
        out = subprocess.check_output([sys.executable, '-c', code, str(tools)], text=True).strip()
        self.assertEqual(Path(out).resolve(), self.repo / 'projects/demo')
        bash = shutil.which('bash')
        if os.name == 'nt':
            bash = str(Path(shutil.which('git')).resolve().parents[1] / 'bin/bash.exe')
        out = subprocess.check_output([bash or 'bash', '-c', 'source "$1" || exit; if command -v cygpath >/dev/null; then cygpath -m "$P_REPO_PROJECT"; else printf "%s" "$P_REPO_PROJECT"; fi', 'layout', str(tools / 'paths.sh').replace('\\', '/')], text=True).strip()
        # Git Bash emits /c/... on Windows.
        if os.name == 'nt' and out.startswith('/') and len(out) > 3 and out[2] == '/':
            out = out[1] + ':' + out[2:]
        self.assertEqual(Path(out).resolve(), self.repo / 'projects/demo')
        if os.name == 'nt':
            shell = shutil.which('pwsh') or shutil.which('powershell')
            command = '. "' + str(tools / 'paths.ps1') + '"; Write-Output $Paths.RepoProject'
            out = subprocess.check_output([shell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', command], text=True).strip()
            self.assertEqual(Path(out).resolve(), self.repo / 'projects/demo')

if __name__ == '__main__':
    unittest.main()

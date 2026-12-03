"""Local release evidence is bound to one exact, clean Git checkout."""
from importlib.util import module_from_spec, spec_from_file_location
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = spec_from_file_location('release_verify', Path(__file__).resolve().parents[1] / 'release-verify.py')
tool = module_from_spec(spec)
spec.loader.exec_module(tool)


class LocalReleaseVerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        self.repo = folder / 'source'
        self.repo.mkdir()
        self.logs = folder / 'logs'
        self.logs.mkdir()
        self.env = tool.environment()
        self.git('init', '-q', '-b', 'main')
        self.source = self.repo / 'source.txt'
        self.source.write_text('initial\n', encoding='utf-8')
        self.git('add', '--', 'source.txt')
        self.git('-c', 'user.name=Local Check', '-c', 'user.email=local@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Source')
        self.commit = self.git('rev-parse', 'HEAD').stdout.decode('ascii').strip()

    def git(self, *args):
        return tool.git(self.repo, self.env, *args)

    def test_rejects_wrong_dirty_or_hidden_checkout(self):
        self.assertIsNone(tool.snapshot(self.repo, self.commit, self.env))
        with self.assertRaisesRegex(ValueError, 'full lowercase SHA'):
            tool.snapshot(self.repo, self.commit[:8], self.env)
        with self.assertRaisesRegex(ValueError, 'expected'):
            tool.snapshot(self.repo, 'f' * 40, self.env)
        self.source.write_text('changed\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'clean checkout'):
            tool.snapshot(self.repo, self.commit, self.env)
        self.git('update-index', '--assume-unchanged', 'source.txt')
        with self.assertRaisesRegex(ValueError, 'assume-unchanged'):
            tool.snapshot(self.repo, self.commit, self.env)

    def test_keeps_pass_and_failure_evidence_without_external_git_access(self):
        steps = [('transport', [sys.executable, '-c',
                                'import os; print(os.environ["GIT_ALLOW_PROTOCOL"])']),
                 ('failure', [sys.executable, '-c', 'raise SystemExit(9)'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env)
        self.assertEqual(report['commit'], self.commit)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual([row['status'] for row in report['results']], ['passed', 'failed'])
        self.assertEqual(report['results'][1]['exitCode'], 9)
        self.assertEqual(report['results'][0]['logSha256'],
                         sha256((self.logs / 'transport.log').read_bytes()).hexdigest())
        self.assertEqual((self.logs / 'transport.log').read_bytes().strip(), b'file')
        failed_remote = tool.git(self.repo, self.env, 'ls-remote', 'https://example.invalid/remote.git', check=False)
        self.assertNotEqual(failed_remote.returncode, 0)
        self.assertIn(b"transport 'https' not allowed", failed_remote.stderr)

    def test_invalidates_a_run_that_changes_the_checkout(self):
        steps = [('mutate', [sys.executable, '-c',
                             'from pathlib import Path; Path("source.txt").write_text("changed")']),
                 ('unreachable', [sys.executable, '-c', 'raise SystemExit(0)'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env)
        self.assertEqual(report['status'], 'invalidated')
        self.assertEqual([row['status'] for row in report['results']], ['invalidated', 'not-run'])
        self.assertFalse((self.logs / 'unreachable.log').exists())

    def test_uses_the_explicit_short_scratch_directory(self):
        scratch = self.repo.parent / 'tmp'
        scratch.mkdir()
        steps = [('temporary', [sys.executable, '-c', 'import tempfile; print(tempfile.gettempdir())'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env, scratch_root=scratch)
        actual = Path((self.logs / 'temporary.log').read_text(encoding='utf-8').strip())
        self.assertEqual(actual, Path(report['scratch']))
        self.assertEqual(actual.parent, scratch)
        self.assertTrue(report['scratchRemoved'])
        self.assertFalse(actual.exists())

    def test_defaults_keep_common_checks_and_require_an_exact_explicit_tlc_jar(self):
        args = SimpleNamespace(checks=tool.DEFAULT_CHECKS, commit=self.commit,
                               metta_python=None, smt_python=None, tlc_jar=None)
        self.assertEqual([name for name, _ in tool.make_checks(args, self.logs)],
                         ['unit', 'selftest', 'formal', 'dolt-selftest', 'architecture-smt', 'architecture-tlc',
                          'package'])
        args.checks = ('dolt',)
        self.assertEqual([name for name, _ in tool.make_checks(args, self.logs)], ['dolt-unit', 'dolt-selftest'])
        args.tlc_jar = self.logs / 'runtime.jar'
        args.tlc_jar.write_bytes(b'not the pinned bytes')
        with self.assertRaisesRegex(ValueError, 'pinned SHA-256'):
            tool.make_checks(args, self.logs)

    def test_reports_missing_runtime_and_unselected_stages_without_qualification(self):
        report = tool.verify(self.repo, self.commit, [('architecture-tlc', None)], self.logs, self.env)
        tool.qualify(report, self.logs, full=False)
        self.assertEqual(report['status'], 'blocked')
        self.assertFalse(report['qualified'])
        self.assertEqual(report['results'][0]['status'], 'blocked')
        self.assertIn('--tlc-jar', report['results'][0]['detail'])
        self.assertTrue(all(row['status'] == 'not-selected' for row in report['results'][1:]))

    def test_selected_passing_check_is_only_partial(self):
        report = {'status': 'passed', 'commit': self.commit, 'results': [{'check': 'formal', 'status': 'passed'}]}
        tool.qualify(report, self.logs, full=False)
        self.assertEqual(report['status'], 'partial')
        self.assertFalse(report['qualified'])
        with self.assertRaisesRegex(ValueError, 'every mandatory'):
            tool.qualify(dict(report, status='passed'), self.logs, full=True)

    def test_release_requires_current_shared_context_with_exact_changed_sources(self):
        with self.assertRaisesRegex(ValueError, 'AI.md.*missing'):
            tool.require_current_knowledge(self.repo)
        records = {}
        for name in ('AI.md', 'infrastructure/admin/knowledge/architecture.md'):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'Rule')
            records[name] = {'documentSha256': sha256(b'Rule').hexdigest(),
                             'sources': {'README.md': sha256(b'Decision').hexdigest()}}
        readme = self.repo / 'README.md'
        readme.write_bytes(b'Decision')
        manifest = self.repo / 'infrastructure/admin/knowledge/knowledge-checks.json'
        manifest.write_text(json.dumps({'version': 1, 'records': records}), encoding='utf-8')
        self.assertEqual([record['status'] for record in tool.require_current_knowledge(self.repo)],
                         ['current', 'current'])
        readme.write_bytes(b'New decision')
        with self.assertRaisesRegex(ValueError, 'AI.md.*needs_review.*README.md'):
            tool.require_current_knowledge(self.repo)

    def test_only_the_exact_accepted_archive_is_released(self):
        payload = b'tested bytes'
        digest = sha256(payload).hexdigest()
        pin = {'version': 1, 'kind': 'architecture', 'sourceCommit': self.commit, 'sha256': digest}
        claims = self.logs / 'package.json'
        claims.write_text(json.dumps({'status': 'passed', 'architecture': pin}), encoding='utf-8')
        candidate = self.logs / 'candidate' / (digest + '.zip')
        candidate.parent.mkdir()
        candidate.write_bytes(b'other bytes')
        release_dir = self.logs / 'release'
        report = {'status': 'passed', 'commit': self.commit,
                  'results': [{'check': name, 'status': 'passed'} for name in tool.CHECK_NAMES.values()]}
        with self.assertRaisesRegex(ValueError, 'differs'):
            tool.qualify(report, self.logs, full=True, release_dir=release_dir)
        self.assertFalse(report['qualified'])
        self.assertFalse(release_dir.exists())
        candidate.write_bytes(payload)
        tool.qualify(report, self.logs, full=True, release_dir=release_dir)
        self.assertTrue(report['qualified'])
        self.assertEqual(Path(report['releasedTo']).read_bytes(), payload)

    def test_removes_ambient_git_override_and_unpinned_native_test_selection(self):
        with patch.dict(os.environ, {'GIT_CONFIG_COUNT': '2', 'GIT_DIR': 'other', 'DOLT_TEST_BINARY': 'other'}):
            environment = tool.environment()
        self.assertNotIn('GIT_CONFIG_COUNT', environment)
        self.assertNotIn('GIT_DIR', environment)
        self.assertNotIn('DOLT_TEST_BINARY', environment)

    def test_refuses_known_external_execution_hosts(self):
        for marker in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
            for value in ('true', '1'):
                with self.subTest(marker=marker, value=value), patch.dict(os.environ, {marker: value}):
                    with self.assertRaisesRegex(ValueError, marker):
                        tool.require_workstation()


if __name__ == '__main__':
    unittest.main()

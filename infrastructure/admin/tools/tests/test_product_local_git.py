"""Native draft saves work with no journal, plan, or AGPK Python runtime."""

from hashlib import sha256
import json
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
import product_local_git as local_git


class ProductLocalGitTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        self.product = self.root / 'product checkout'
        self.product.mkdir()
        self.journal = self.root / "missing owner's journal"
        self.git('init', '-q', '-b', 'main')
        (self.product / 'draft.txt').write_bytes(b'original\n')
        self.git('add', '--', 'draft.txt')
        self.git('commit', '-qm', 'baseline')
        common = self.product / '.git'
        self.hooks = common / 'hooks'
        self.binding = common / 'ai-product-gate' / 'project.json'
        self.binding.parent.mkdir()
        self.binding.write_text(json.dumps({'version': 1, 'journal': str(self.journal)}))
        self.checkout = SimpleNamespace(hooks_path=lambda: self.hooks, binding_path=self.binding)

    def git(self, *args, check=True):
        return subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Local Git',
                               '-c', 'user.email=local@example.invalid', '-c', 'commit.gpgsign=false',
                               '-c', 'core.autocrlf=false', *args], capture_output=True, check=check, timeout=20)

    def write_hook(self, name, source):
        path = self.hooks / name
        path.write_bytes(source.encode('utf-8'))
        path.chmod(path.stat().st_mode | 0o111)
        return path

    def legacy_source(self, name, journal):
        script = journal / 'infrastructure/deploy/tools/product-gate.py'
        interpreter = self.root / 'missing Python' / 'python.exe'
        command = ' '.join(shlex.quote(token) for token in (interpreter.as_posix(), script.as_posix(), name))
        return local_git.PREAMBLE + 'exec ' + command + ' "$@"\n'

    def install_old(self):
        for name in local_git.LOCAL_HOOKS:
            self.write_hook(name, self.legacy_source(name, self.journal))

    def test_migration_unblocks_real_git_without_journal_and_preserves_other_hooks(self):
        self.install_old()
        unrelated = {
            'pre-push': self.legacy_source('pre-push', self.journal),
            'reference-transaction': '#!/bin/sh\nexit 0\n',
            'post-commit': '#!/bin/sh\nexit 0\n',
        }
        for name, source in unrelated.items():
            self.write_hook(name, source)
        (self.product / 'draft.txt').write_bytes(b'unproved working draft\n')
        self.git('add', '--', 'draft.txt')
        self.assertNotEqual(self.git('commit', '-qm', 'blocked before migration', check=False).returncode, 0)
        head = self.git('rev-parse', 'HEAD').stdout
        status = self.git('status', '--porcelain=v1').stdout
        binding = self.binding.read_bytes()
        result = local_git.migrate(self.checkout)
        self.assertEqual(result, {'status': 'migrated', 'hooks': dict.fromkeys(local_git.LOCAL_HOOKS, 'migrated')})
        self.assertEqual(local_git.migrate(self.checkout),
                         {'status': 'unchanged', 'hooks': dict.fromkeys(local_git.LOCAL_HOOKS, 'active')})
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, head)
        self.assertEqual(self.git('status', '--porcelain=v1').stdout, status)
        self.assertEqual(self.binding.read_bytes(), binding)
        for name, source in unrelated.items():
            self.assertEqual((self.hooks / name).read_bytes(), source.encode('utf-8'))
        for name in ('pre-merge-commit', 'pre-applypatch'):
            self.git('hook', 'run', name)
        self.git('commit', '-qm', 'save draft')
        self.assertEqual(self.git('show', 'HEAD:draft.txt').stdout, b'unproved working draft\n')

    def test_prior_repository_hook_retains_its_native_decision(self):
        self.install_old()
        saved = '#!/bin/sh\necho "product check" >&2\nexit 42\n'
        prior = self.write_hook(local_git.PRIOR_COMMIT_HOOK, saved)
        with self.assertRaisesRegex(ValueError, 'preservation pin'):
            local_git.migrate(self.checkout)
        self.assertEqual((self.hooks / 'pre-commit').read_bytes(),
                         self.legacy_source('pre-commit', self.journal).encode('utf-8'))
        data = json.loads(self.binding.read_bytes())
        data['preservedHooks'] = {'pre-commit': sha256(prior.read_bytes()).hexdigest()}
        self.binding.write_text(json.dumps(data))
        local_git.migrate(self.checkout)
        for name in local_git.LOCAL_HOOKS:
            result = self.git('hook', 'run', name, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'product check', result.stderr)
        head = self.git('rev-parse', 'HEAD').stdout
        (self.product / 'draft.txt').write_bytes(b'rejected by own hook\n')
        self.git('add', '--', 'draft.txt')
        result = self.git('commit', '-qm', 'locally rejected draft', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'product check', result.stderr)
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, head)
        self.assertEqual(prior.read_bytes(), saved.encode('utf-8'))

    def test_merge_and_am_save_without_a_plan(self):
        self.git('switch', '-qc', 'feature')
        (self.product / 'feature.txt').write_bytes(b'feature\n')
        self.git('add', '--', 'feature.txt')
        self.git('commit', '-qm', 'feature change')
        patch = self.root / 'feature.patch'
        patch.write_bytes(self.git('format-patch', '-1', '--stdout').stdout)
        self.git('switch', '-q', 'main')
        self.git('branch', 'apply-copy')
        self.install_old()
        local_git.migrate(self.checkout)
        self.git('merge', '--no-ff', '-qm', 'merge locally', 'feature')
        self.assertEqual(len(self.git('show', '-s', '--format=%P', 'HEAD').stdout.split()), 2)
        self.assertEqual(self.git('show', 'HEAD:feature.txt').stdout, b'feature\n')
        self.git('switch', '-q', 'apply-copy')
        self.git('am', '-q', str(patch))
        self.assertEqual(self.git('show', 'HEAD:feature.txt').stdout, b'feature\n')
        self.assertEqual(self.git('log', '-1', '--format=%s').stdout.strip(), b'feature change')

    def test_migration_only_replaces_exact_bound_legacy_wrappers(self):
        wrong = self.legacy_source('pre-commit', self.root / 'another journal')
        custom = self.legacy_source('pre-merge-commit', self.journal) + 'echo owner command\n'
        self.write_hook('pre-commit', wrong)
        self.write_hook('pre-merge-commit', custom)
        result = local_git.migrate(self.checkout)
        self.assertEqual(result, {'status': 'unchanged', 'hooks': {
            'pre-commit': 'foreign', 'pre-merge-commit': 'foreign', 'pre-applypatch': 'missing',
        }})
        self.assertEqual((self.hooks / 'pre-commit').read_bytes(), wrong.encode())
        self.assertEqual((self.hooks / 'pre-merge-commit').read_bytes(), custom.encode())


if __name__ == '__main__':
    unittest.main()

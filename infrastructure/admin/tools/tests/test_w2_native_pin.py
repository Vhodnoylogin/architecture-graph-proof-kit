"""Bind a W2 native procedure to the extension at the proved journal revision."""
from hashlib import sha256
import os
import subprocess
import unittest

import test_experimental_w2_native as descriptors
import test_project_adapter as fixture
import experimental_w2_native as native


class NativePinTests(unittest.TestCase):
    def test_replacing_only_the_executable_requires_new_proof(self):
        project = fixture.ProjectAdapterTests()
        self.addCleanup(project.doCleanups)
        project.setUp()
        kind = 'native-ledger'
        name = 'tests/runner.py'
        project.manifest['procedures'] = {kind: [name]}
        spec = {'version': 1, 'kind': kind, 'product': 'ledger', 'stage': 'test',
                'runnerPins': {name: sha256(name.encode()).hexdigest()}}

        def command(revision):
            return native.command(spec, descriptors.FakeCheckout(), 'a' * 40, repo=project.repo,
                                  journal_commit=revision, project='ledger', product='ledger', stage='test')

        def run(argv):
            return subprocess.run(argv, cwd=project.root, capture_output=True, timeout=15,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        def head():
            return fixture.git(project.repo, 'rev-parse', 'HEAD').decode().strip()

        unpinned = head()
        script = project.folder / 'procedure.py'
        script.write_bytes(b'print("original")\n')
        first = project.install()
        proved = head()
        (project.project / 'AI.md').write_text('A new journal note')
        fixture.commit(project.repo)
        with self.assertRaisesRegex(ValueError, 'exact proved journal'):
            command('HEAD')
        with self.assertRaisesRegex(ValueError, 'differs from the proved journal'):
            command(unpinned)
        original = command(proved)
        self.assertIn(first['sha256'], original)
        initial = run(original)
        self.assertEqual(initial.returncode, 0, initial.stderr)
        self.assertEqual(initial.stdout.strip(), b'original')

        # A clean successor journal with identical descriptor, runner and project.
        old = project.repo
        project.repo = project.root / 'next' / 'journal'
        project.repo.parent.mkdir()
        fixture.git(old, 'clone', '-q', '--no-local', str(old), str(project.repo))
        script.write_bytes(b'print("replacement")\n')
        second = project.install()
        self.assertNotEqual(first, second)
        with self.assertRaisesRegex(ValueError, 'differs from the proved journal'):
            command(proved)
        replacement = command(head())
        updated = run(replacement)
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(updated.stdout.strip(), b'replacement')

        # Even a request prepared before an upgrade is rechecked by the child.
        stale = [str(project.repo) if arg == str(old) else arg for arg in original]
        rejected = run(stale)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b'differs from the selected project extension', rejected.stderr)
        self.assertEqual(rejected.stdout, b'')

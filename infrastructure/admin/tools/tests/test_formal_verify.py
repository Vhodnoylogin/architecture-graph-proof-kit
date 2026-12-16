"""Verification policy, registry scope and immutable input checks."""
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy' / 'tools'
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location('formal_verify_cli', TOOLS / 'formal-verify.py')
formal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(formal)


class FormalVerifyTests(unittest.TestCase):
    def test_registry_and_selected_batch_can_exceed_original_twelve_claims(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / 'projects/demo/knowledge/formal/claims.json'
            registry.parent.mkdir(parents=True)
            records = [{'id': f'claim-{index}', 'knowledge': 'knowledge/test.md', 'model': 'test.smt2'}
                       for index in range(15)]
            registry.write_text(json.dumps({'version': 1, 'claims': records}), encoding='utf-8')
            snapshot = formal.Snapshot(root, None)
            declared, _ = formal.claims(snapshot, 'projects/demo', {'claim-1', 'claim-14'})
            self.assertEqual([row[0] for row in declared], ['claim-1', 'claim-14'])
            declared, _ = formal.claims(snapshot, 'projects/demo', None)
            self.assertEqual(len(declared), 15)
        report, code = formal.verify(formal.REPO, shared=True, mode='auto',
                                     selected=['decision-transitions', 'missing'])
        self.assertEqual(report['status'], 'no-claims')
        self.assertEqual(code, 1)
        self.assertEqual(report['results'], [])
        self.assertIn('missing', report['detail'])

    def test_saved_off_needs_no_git_or_solver_and_cannot_pass_strict(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / 'local/paths.json'
            settings.parent.mkdir()
            settings.write_text('{"formalVerification": "off"}', encoding='utf-8')
            with patch.object(formal, 'git', side_effect=AssertionError('Git must not start')):
                report, code = formal.verify(root / 'checkout', strict=True)
            self.assertEqual(report['status'], 'disabled')
            self.assertEqual(code, 1)

    def test_committed_claim_reads_git_not_worktree_and_cannot_leave_project(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            formal.git(root, 'init', '-q', '-b', 'projects/demo')
            registry = root / 'projects/demo/knowledge/formal/claims.json'
            registry.parent.mkdir(parents=True)
            data = {'version': 1, 'claims': [
                {'id': 'test', 'knowledge': 'knowledge/test.md', 'model': 'test.smt2'}]}
            registry.write_text(json.dumps(data), encoding='utf-8')
            formal.git(root, 'add', '.')
            formal.git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                       '-c', 'core.hooksPath=unused', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
            data['claims'][0]['model'] = '../../foreign/test.smt2'
            registry.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'relative'):
                formal.claims(formal.Snapshot(root, None), 'projects/demo', None)
            exact = formal.Snapshot(root, 'HEAD')
            declared, inputs = formal.claims(exact, 'projects/demo', None)
            self.assertEqual(declared[0][2], 'projects/demo/knowledge/formal/test.smt2')
            self.assertEqual(inputs['projects/demo/knowledge/formal/claims.json'],
                             formal.digest(exact.read('projects/demo/knowledge/formal/claims.json')))

    def test_unavailable_is_fallback_only_outside_strict_mode(self):
        with patch.object(formal, 'solver', return_value=None):
            normal, normal_code = formal.verify(formal.REPO, shared=True, mode='auto')
            strict, strict_code = formal.verify(formal.REPO, shared=True, mode='auto', strict=True)
        self.assertEqual(normal['status'], 'unavailable')
        self.assertEqual(normal_code, 0)
        self.assertEqual(strict['status'], 'unavailable')
        self.assertEqual(strict_code, 1)

    def test_worker_cannot_override_provenance(self):
        result = subprocess.CompletedProcess([], 0,
                                             '{"status":"proved","detail":"test","solverVersion":"4.16.0","id":"forged"}',
                                             '')
        with patch.object(formal, 'run_worker', return_value=result):
            with self.assertRaisesRegex(ValueError, 'Unexpected response'):
                formal.solve('python', b'worker', 'source', b'(assert true)', 5)

    def test_source_hashes_use_exact_git_blobs_and_reject_nonregular_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            formal.git(root, 'init', '-q', '-b', 'projects/demo')
            paths = {
                'projects/demo/knowledge/formal/claims.json': json.dumps({'version': 1, 'claims': [{
                    'id': 'test', 'knowledge': 'knowledge/test.md', 'model': 'test.smt2',
                    'sources': ['infrastructure/example.py'],
                }]}).encode('ascii'),
                'projects/demo/knowledge/test.md': b'A claim',
                'projects/demo/knowledge/formal/test.smt2': b'(assert true)',
                'infrastructure/example.py': b'example = 1',
            }
            for name in formal.TOOL_FILES:
                paths[f'{formal.TOOL_DIR}/{name}'] = (TOOLS / name).read_bytes()
            for relative, data in paths.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            formal.git(root, '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', 'add', '.')
            commit = ('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                      '-c', 'core.hooksPath=unused', '-c', 'commit.gpgsign=false', 'commit', '-qm')
            formal.git(root, *commit, 'Source in a regular Git blob')
            source = root / 'infrastructure/example.py'
            source.write_bytes(b'example = 2')
            with patch.object(formal, 'solver', return_value=None):
                report, code = formal.verify(root, revision='HEAD', mode='auto')
                self.assertEqual(report['status'], 'unavailable')
                self.assertEqual(code, 0)
                self.assertEqual(report['results'][0]['inputs']['infrastructure/example.py'],
                                 formal.digest(b'example = 1'))
                oid = formal.git(root, 'hash-object', '-w', str(source)).stdout.decode('ascii').strip()
                formal.git(root, 'update-index', '--cacheinfo', f'120000,{oid},infrastructure/example.py')
                formal.git(root, *commit, 'Source replaced with a non-regular Git entry')
                report, code = formal.verify(root, revision='HEAD', mode='auto')
                self.assertEqual(report['status'], 'invalid')
                self.assertEqual(code, 1)
                self.assertIn('non-regular file', report['detail'])

    def test_package_replay_uses_pinned_shared_and_extension_bytes_with_exact_journal_git(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder).resolve()
            root = directory / 'journal'
            package = directory / 'package'
            root.mkdir()
            formal.git(root, 'init', '-q', '-b', 'projects/demo')
            pin = {'version': 1, 'kind': 'architecture', 'sourceCommit': '1' * 40, 'sha256': '2' * 64}
            shared_source = 'infrastructure/example.py'
            extension_source = 'projects/demo/tools/extension.py'
            journal_source = 'projects/demo/knowledge/formal/test.smt2'
            journal = {
                'architecture-lock.json': json.dumps(pin).encode('ascii'),
                'projects/demo/knowledge/formal/claims.json': json.dumps({'version': 1, 'claims': [{
                    'id': 'test', 'knowledge': 'knowledge/test.md', 'model': 'test.smt2',
                    'sources': [shared_source, extension_source],
                }]}).encode('ascii'),
                'projects/demo/knowledge/test.md': b'A claim from the journal Git commit',
                journal_source: b'(assert true)',
            }
            release = {shared_source: b'example = 1', extension_source: b'extension = 1'}
            for name in formal.TOOL_FILES:
                release[f'{formal.TOOL_DIR}/{name}'] = (TOOLS / name).read_bytes()
            release[f'{formal.TOOL_DIR}/package_runtime.py'] = b'# Fixture runtime loader'
            for destination, files in ((root, journal), (package, release)):
                for relative, data in files.items():
                    path = destination / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            formal.git(root, '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', 'add', '.')
            formal.git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                       '-c', 'core.hooksPath=unused', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
            expected = formal.git(root, 'rev-parse', 'HEAD').stdout.decode('ascii').strip()
            (root / 'architecture-lock.json').write_text('{}', encoding='utf-8')
            (root / journal_source).write_bytes(b'(assert false)')
            for relative in (shared_source, extension_source):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'unverified projected input')

            def read_pin(repo, commit):
                self.assertEqual(repo, root)
                self.assertEqual(commit, expected)
                return json.loads(formal.git(root, 'show', f'{commit}:architecture-lock.json').stdout)

            @contextmanager
            def snapshot_members(repo, commit, *, pid):
                self.assertEqual(repo, root)
                self.assertEqual(commit, expected)
                self.assertEqual(pid, 'demo')
                yield lambda name, limit: release.get(name)

            package_runtime = SimpleNamespace(read_pin=read_pin, snapshot_members=snapshot_members)
            with (patch.dict(sys.modules, {'package_runtime': package_runtime}),
                  patch.object(formal, 'TOOLS', package / formal.TOOL_DIR),
                  patch.object(formal, 'solver', return_value=None)):
                report, code = formal.verify(root, revision='HEAD', mode='auto')
            self.assertEqual(report['status'], 'unavailable')
            self.assertEqual(code, 0)
            self.assertEqual(report['architecturePackage'], pin)
            self.assertEqual(report['commit'], expected)
            self.assertEqual(report['results'][0]['inputs'][journal_source], formal.digest(journal[journal_source]))
            for relative in (shared_source, extension_source):
                self.assertEqual(report['results'][0]['inputs'][relative], formal.digest(release[relative]))

            with (patch.dict(sys.modules, {'package_runtime': package_runtime}),
                  patch.object(package_runtime, 'snapshot_members',
                               side_effect=ValueError('The locked architecture package is unavailable')),
                  patch.object(formal, 'solver', side_effect=AssertionError('Solver must not start'))):
                error, exit_code = formal.verify(root, revision='HEAD', mode='auto')
            self.assertEqual(error['status'], 'invalid')
            self.assertEqual(exit_code, 1)
            self.assertEqual(error['results'], [])
            self.assertEqual(error['architecturePackage'], pin)
            self.assertIn('architecture package is unavailable', error['detail'])

    def test_claim_sources_cannot_reference_another_project_or_escape_the_checkout(self):
        for source in ('projects/foreign/knowledge/note.md', '../local/index.db', 'local/index.db'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                formal.claim_sources([source], 'projects/demo', ())

    def test_empty_explicit_identifiers_cannot_fall_back_to_default_inputs(self):
        for option in ({'revision': ''}, {'selected': ''}):
            with self.subTest(option=option):
                receipt, code = formal.verify(formal.REPO, shared=True, strict=True, mode='auto', **option)
                self.assertEqual(receipt['status'], 'invalid')
                self.assertEqual(code, 1)

    def test_receipts_are_distinct_and_stored_beside_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            repo = root / 'checkout'
            repo.mkdir()
            first = formal.save_receipt(repo, {'status': 'proved'})
            second = formal.save_receipt(repo, {'status': 'counterexample'})
            self.assertNotEqual(first['receipt'], second['receipt'])
            for evidence in (first, second):
                path = root / evidence['receipt']
                self.assertEqual(path.parent, root / 'local/formal-verification/receipts')
                self.assertEqual(json.loads(path.read_text(encoding='utf-8')), evidence)
            self.assertEqual(list(repo.iterdir()), [])

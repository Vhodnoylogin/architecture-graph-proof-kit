"""Disposable Git/gate/supervisor recovery checks; saved Dolt graph is stubbed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import cycle_supervisor as supervisor
import package_runtime
import product_bootstrap as bootstrap
import product_development as development


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')}))
        self.repo, self.checkout = self.root / 'journal', self.root / 'product'
        self.repo.mkdir(); self.checkout.mkdir()
        for path in (self.repo, self.checkout):
            self.git(path, 'init', '-q')
            self.git(path, 'config', 'user.name', 'Fixture')
            self.git(path, 'config', 'user.email', 'fixture@example.invalid')
            (path / 'readme').write_text('fixture', encoding='utf-8')
            self.git(path, 'add', 'readme')
            self.git(path, 'commit', '-qm', 'base')
        self.head = self.git(self.checkout, 'rev-parse', 'HEAD')
        self.journal_head = self.git(self.repo, 'rev-parse', 'HEAD')
        self.origin = 'https://example.invalid/fixture'
        self.git(self.checkout, 'remote', 'add', 'origin', self.origin)
        self.gate = supervisor.import_module('product-gate')
        selected = self.gate.Checkout(self.checkout)
        self.gate.write_metadata(selected.binding_path, {'version': 1, 'journal': str(self.repo),
            'project': 'demo', 'product': 'billing', 'repository': self.origin, 'gitLfs': False})
        for name in self.gate.HOOKS:
            path = selected.hooks_path() / name
            path.write_bytes(self.gate.hook_source(name).encode('utf-8'))
            path.chmod(path.stat().st_mode | 0o111)
        self.nodes = {'billing': {'kind': 'product', 'payload': {'repository': self.origin}}}

    @staticmethod
    def git(path, *args):
        return subprocess.run(['git', '-C', str(path), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def evidence(self, *, projection=None):
        stack = ExitStack()
        # This fixture creates Git bindings only; the package projection is a test double.
        stack.enter_context(patch.object(bootstrap, '_gate_for', return_value=self.gate))
        stack.enter_context(patch.object(package_runtime, 'verify_projection', side_effect=projection or (lambda *a: {})))
        stack.enter_context(patch.object(self.gate, 'saved_graph', return_value=(self.journal_head, 'a' * 32, self.nodes, [])))
        stack.enter_context(patch.object(self.gate, 'policy_at', return_value={'billing': {'requiredChecks': ['test'], 'workflow': 4}}))
        stack.enter_context(patch.object(development, 'product_id', side_effect=lambda nodes, product: product))
        return stack

    def test_empty_state_recovery_and_session_start_are_independent(self):
        with self.evidence():
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda _: bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout), range(2)))
        self.assertTrue(supervisor.enabled(self.repo, 'demo'))
        rows = supervisor.protected_targets()
        self.assertEqual(len(rows), 1)
        with supervisor.database() as db:
            self.assertEqual(db.execute('SELECT initial FROM targets').fetchone()[0], self.head)
        for session in ('thread-a', 'thread-b'):
            with patch.dict(os.environ, {'AGPK_CHAT_ID': session}):
                supervisor.record(self.repo, 'demo', 'billing', self.checkout, 'start', 'passed', revision=self.head)
        with supervisor.database() as db:
            sessions = {row[0] for row in db.execute("SELECT session FROM events WHERE step='start'")}
        self.assertEqual(sessions, {supervisor._session('thread-a'), supervisor._session('thread-b')})

    def test_disappeared_managed_copy_is_restored_from_dirty_registered_origin_and_reused(self):
        import managed_checkout
        missing = self.root / 'disappeared'
        with self.evidence():
            bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout)
            supervisor.register(self.repo, 'demo', 'billing', missing, self.head, True)
            registered = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', ['enrolled-products', 'billing']))
            unavailable = [entry for entry in registered if not entry['directoryPresent']]
            self.assertEqual(len(unavailable), 1)
            self.assertEqual(unavailable[0]['recoveryRequest'], ['recover-checkout', 'billing', supervisor._path(missing)])
            self.assertEqual(unavailable[0]['registeredBase'], self.head)
            (self.checkout/'readme').write_text('original pending draft')
            a = managed_checkout.recover(self.repo, 'demo', 'billing', missing, worktrees=self.root/'worktrees')
            b = managed_checkout.recover(self.repo, 'demo', 'billing', missing, worktrees=self.root/'worktrees')
            self.assertEqual(a['checkout'], b['checkout'])
            self.assertTrue(b['reused'])
            self.assertFalse(missing.exists())
            self.assertEqual(self.git(Path(a['checkout']), 'rev-parse', 'HEAD'), self.head)
            self.assertEqual(self.git(Path(a['checkout']), 'status', '--porcelain'), '')
            self.assertEqual((self.checkout/'readme').read_text(), 'original pending draft')
            self.assertIn('locked', self.git(self.checkout, 'worktree', 'list', '--porcelain'))
            with self.assertRaisesRegex(ValueError, 'no enrolled local revision'):
                managed_checkout.recover(self.repo, 'demo', 'billing', self.root/'unknown')

    def test_foreign_product_or_binding_never_enrolls(self):
        with self.evidence():
            with self.assertRaisesRegex(ValueError, 'bound to'):
                bootstrap._restore_target(self.repo, 'demo', 'other', self.checkout)
            with self.assertRaisesRegex(ValueError, 'bound to'):
                bootstrap._restore_target(self.repo, 'wrong', 'billing', self.checkout)
        self.assertFalse(supervisor.enabled(self.repo, 'demo'))

    def test_prompt_delivered_before_enrollment_is_available_to_the_same_turn(self):
        import experimental_chat_history as history
        event = {'hook_event_name': 'UserPromptSubmit', 'session_id': '01234567-0123-7123-8123-0123456789ab',
                 'turn_id': 'cold-turn'}
        pin = {'version': 1, 'kind': 'architecture', 'sourceCommit': self.journal_head, 'sha256':'f' * 64}
        (self.repo / package_runtime.LOCK).write_text(json.dumps(pin))
        self.git(self.repo, 'add', package_runtime.LOCK)
        self.git(self.repo, 'commit', '-qm', 'pin')
        self.journal_head = self.git(self.repo, 'rev-parse', 'HEAD')
        with self.evidence():
            self.assertEqual(supervisor.client_event(self.repo, 'demo', 'codex', event), '')
            self.assertFalse(supervisor.enabled(self.repo, 'demo'))
            bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout)
            generation = history.prompt_generation(self.repo, 'demo', event['session_id'])
        self.assertEqual(generation['turnSha256'], supervisor._session('cold-turn'))

    def test_unverified_cold_journal_cannot_record_a_prompt(self):
        event = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'unknown', 'turn_id':'cold-turn'}
        self.assertEqual(supervisor.client_event(self.repo, 'demo', 'codex', event), '')
        self.assertFalse(supervisor._database_exists())

    def test_projection_failure_and_checkout_race_never_enroll(self):
        with self.evidence(projection=lambda *_: (_ for _ in ()).throw(ValueError('projection unavailable'))):
            with self.assertRaisesRegex(ValueError, 'Local package state is missing'):
                bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout)
        def mutate(*_):
            (self.checkout / 'readme').write_text('changed concurrently', encoding='utf-8')
        with self.evidence(projection=mutate):
            with self.assertRaisesRegex(ValueError, 'changed during supervisor recovery'):
                bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout)
        self.assertFalse(supervisor.enabled(self.repo, 'demo'))

    def test_existing_checkout_conflict_does_not_add_journal(self):
        supervisor.enable(self.repo, 'other')
        supervisor.register(self.repo, 'other', 'other', self.checkout, self.head, False)
        with self.evidence(), self.assertRaisesRegex(ValueError, 'another product journal'):
            bootstrap._restore_target(self.repo, 'demo', 'billing', self.checkout)
        self.assertFalse(supervisor.enabled(self.repo, 'demo'))

    def package_fixture(self, extra=0):
        (self.repo / '.gitignore').write_text('infrastructure/\n', encoding='utf-8')
        files = {'infrastructure/deploy/tools/fixture.py': b'fixed missing member\n',
                 'infrastructure/deploy/tools/present.py': b'fixed present member\n'}
        files.update({f'infrastructure/deploy/tools/extra-{index}.py': f'extra {index}\n'.encode()
                      for index in range(extra)})
        manifest = {'version': 1, 'kind': 'architecture', 'sourceCommit': self.journal_head,
                    'files': {name: {'sha256': package_runtime.digest(data), 'executable': False}
                              for name, data in files.items()}}
        releases = self.root / 'local/releases'; releases.mkdir(parents=True)
        draft = releases / 'draft.zip'
        with zipfile.ZipFile(draft, 'w') as archive:
            archive.writestr(package_runtime.MANIFEST, json.dumps(manifest))
            for name, data in files.items():
                archive.writestr(name, data)
        pin = {'version': 1, 'kind': 'architecture', 'sourceCommit': self.journal_head,
               'sha256': package_runtime.file_digest(draft)}
        draft.rename(releases / (pin['sha256'] + '.zip'))
        state = package_runtime.local_state(self.repo)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({'version': 1, 'releaseDirectory': str(releases), 'pins': [pin],
                                     'files': {name: package_runtime.digest(data) for name, data in files.items()}}),
                         encoding='utf-8')
        present = self.repo / 'infrastructure/deploy/tools/present.py'
        present.parent.mkdir(parents=True, exist_ok=True)
        present.write_bytes(files['infrastructure/deploy/tools/present.py'])
        return files, pin, state

    def test_repair_only_missing_from_pinned_local_zip_and_preserves_state(self):
        files, pin, state = self.package_fixture()
        before = state.read_bytes()
        with patch.object(package_runtime, 'package_pins', return_value=[pin]):
            bootstrap._repair_missing_projection(self.repo, 'demo')
        self.assertEqual(state.read_bytes(), before)
        for name, value in files.items():
            self.assertEqual((self.repo / name).read_bytes(), value)

    def test_repair_refuses_any_changed_member_before_creating_missing(self):
        _, pin, state = self.package_fixture()
        before = state.read_bytes()
        present = self.repo / 'infrastructure/deploy/tools/present.py'
        present.write_bytes(b'user change')
        with patch.object(package_runtime, 'package_pins', return_value=[pin]), \
                self.assertRaisesRegex(ValueError, 'changed package member'):
            bootstrap._repair_missing_projection(self.repo, 'demo')
        self.assertEqual(present.read_bytes(), b'user change')
        self.assertFalse((self.repo / 'infrastructure/deploy/tools/fixture.py').exists())
        self.assertEqual(state.read_bytes(), before)

    def test_repair_never_overwrites_concurrent_destination(self):
        _, pin, _ = self.package_fixture()
        link = os.link
        def race(src, dst):
            Path(dst).write_bytes(b'concurrent writer')
            return link(src, dst)
        with patch.object(package_runtime, 'package_pins', return_value=[pin]), patch.object(os, 'link', side_effect=race), \
                self.assertRaises(FileExistsError):
            bootstrap._repair_missing_projection(self.repo, 'demo')
        self.assertEqual((self.repo / 'infrastructure/deploy/tools/fixture.py').read_bytes(), b'concurrent writer')

    def test_missing_state_uses_only_the_known_local_pinned_zip(self):
        files, pin, state = self.package_fixture()
        state.unlink()
        with patch.object(package_runtime, 'package_pins', return_value=[pin]):
            bootstrap._repair_missing_projection(self.repo, 'demo')
            package_runtime.verify_projection(self.repo, 'demo')
        restored = json.loads(state.read_bytes())
        self.assertEqual(restored['pins'], [pin])
        self.assertEqual(Path(restored['releaseDirectory']), self.root / 'local/releases')
        for name, value in files.items():
            self.assertEqual((self.repo / name).read_bytes(), value)

    def test_missing_state_never_guesses_archive_or_replaces_changed_member(self):
        _, pin, state = self.package_fixture()
        state.unlink()
        present = self.repo / 'infrastructure/deploy/tools/present.py'
        present.write_bytes(b'private change')
        with patch.object(package_runtime, 'package_pins', return_value=[pin]), \
                self.assertRaisesRegex(ValueError, 'changed package member'):
            bootstrap._repair_missing_projection(self.repo, 'demo')
        self.assertFalse(state.exists())
        self.assertEqual(present.read_bytes(), b'private change')
        with patch.object(package_runtime, 'package_pins', return_value=[{**pin, 'sha256': '0' * 64}]), \
                self.assertRaisesRegex(ValueError, 'package missing'):
            bootstrap._repair_missing_projection(self.repo, 'demo')
        self.assertFalse(state.exists())

    def test_five_concurrent_starts_preserve_unrelated_dolt_state(self):
        neighbor = self.root / 'local/dolt/projects/unrelated/fixture-pending.json'
        neighbor.parent.mkdir(parents=True)
        neighbor.write_bytes(b'other-project-dirty-sentinel')
        result = {'checkout': {'commit': self.head}, 'context': {'complete': True, 'required': {}}}
        output = subprocess.CompletedProcess([], 0, stdout=json.dumps(result).encode(), stderr=b'')
        before = time.monotonic()
        with self.evidence(), patch.object(bootstrap, '_invoke', return_value=output), \
                patch.object(bootstrap.context_delivery, 'schedule_sweep'):
            with ThreadPoolExecutor(max_workers=5) as pool:
                replies = list(pool.map(lambda i: bootstrap.execute(self.repo, 'demo', f'chat-{i}',
                    ['start', 'billing', str(self.checkout), 'fixture task']), range(5)))
            self.assertEqual(self.gate.saved_graph.call_count, 1)
        elapsed = time.monotonic() - before
        self.assertTrue(all('AGPK start prepared a paged result' in reply for reply in replies))
        self.assertEqual(len(supervisor.protected_targets()), 1)
        self.assertEqual(neighbor.read_bytes(), b'other-project-dirty-sentinel')
        self.assertLess(elapsed, 30, f'five fixture starts unexpectedly waited {elapsed:.1f}s')

    def test_process_crash_after_each_package_publication_recovers(self):
        files, pin, state = self.package_fixture(extra=2)
        child = r'''
import json,os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import package_runtime as p,product_bootstrap as b
pin=json.loads(sys.argv[3]);p.package_pins=lambda *args:[pin]
real=os.link;counter=0
def link(*args):
 global counter
 real(*args);counter+=1
 if counter==int(sys.argv[4]):os._exit(85)
os.link=link
b._repair_missing_projection(Path(sys.argv[2]),'demo')
'''
        missing = [self.repo / name for name in files if not name.endswith('/present.py')]
        present = self.repo / 'infrastructure/deploy/tools/present.py'
        sentinel = self.root / 'local/dolt/projects/unrelated/dirty.bin'
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b'preserve unrelated pending state')
        for stop_after in range(1, len(missing) + 2):
            with self.subTest(stop_after=stop_after):
                state.unlink(missing_ok=True)
                for path in missing:
                    path.unlink(missing_ok=True)
                proc = subprocess.run([sys.executable, '-I', '-B', '-c', child,
                    str(REPO / 'infrastructure/deploy/tools'), str(self.repo), json.dumps(pin), str(stop_after)],
                    capture_output=True, timeout=30)
                self.assertEqual(proc.returncode, 85, proc.stderr.decode('utf8', 'replace'))
                with patch.object(package_runtime, 'package_pins', return_value=[pin]):
                    if state.exists() and all(path.exists() for path in missing):
                        package_runtime.verify_projection(self.repo, 'demo')
                    else:
                        bootstrap._repair_missing_projection(self.repo, 'demo')
                for name, content in files.items():
                    self.assertEqual((self.repo / name).read_bytes(), content)
                self.assertEqual(present.read_bytes(), files['infrastructure/deploy/tools/present.py'])
                self.assertEqual(sentinel.read_bytes(), b'preserve unrelated pending state')


if __name__ == '__main__':
    unittest.main()

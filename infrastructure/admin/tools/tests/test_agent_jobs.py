"""Exercise the durable worker API, especially the transitions that recover its prerequisites."""
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import subprocess
import sys
import unittest

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path[:0] = [str(TOOLS), str(TOOLS / 'hooks')]
import agent_jobs as jobs
import cycle_supervisor as monitor
import host_resources
import package_runtime
import product_bootstrap
import session_drafts
import experimental_session_router as router


class DurableWorkerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        source = self.root / 'canonical/journal'
        private = self.root / 'private/journal'
        checkout = self.root / 'private/product'
        self.route = {'source': monitor._path(source), 'journal': monitor._path(private),
                      'checkout': monitor._path(checkout), 'session': 'owner', 'product': 'counter', 'project': 'demo'}
        self.state = self.root / 'state'
        self.enterContext(patch.object(monitor, 'host_state', return_value=self.state))
        self.enterContext(patch.object(monitor, 'stop_requested', return_value=False))
        self.enterContext(patch.object(router, 'resolve', return_value=self.route))
        self.pins = self.enterContext(patch.object(package_runtime, 'package_pins', return_value=[{'sha256': '1' * 64}]))
        self.origin = self.enterContext(patch.object(package_runtime, 'read_pin', return_value={'sha256': '2' * 64}))
        self.enterContext(patch.object(session_drafts, '_control', return_value=None))
        self.launch = self.enterContext(patch.object(jobs, '_launch', side_effect=self.register))
        self.draft = monitor.draft_directory(private, 'demo') / 'feature.json'
        self.draft.parent.mkdir(parents=True)
        self.draft.write_text(json.dumps({'id': 'feature', 'product': 'counter', 'plan': {'sha256': 'p'},
                                          'journal': {'gitCommit': 'g'}}))
        self.profile = private.parent / 'local/agpk-agent-profile'
        self.profile.mkdir(parents=True)
        bindings = {}
        for role in jobs.ROLES:
            file = self.profile / (role + '.json')
            file.write_text(json.dumps({'role': role}))
            bindings[role] = str(file)
        (self.profile / 'host.json').write_text(json.dumps({'bindings': bindings}))
        (self.profile / 'recipe.json').write_text('{}')

    def register(self, db, ticket, attempt):
        db.execute('UPDATE jobs SET pid=?,identity=? WHERE ticket=?',
                   (os.getpid(), host_resources.process_identity(os.getpid()), ticket))

    def request(self, op, item, *extra, route=None):
        route = self.route if route is None else route
        return jobs.request(Path(route['source']), 'demo', route['session'], route,
                            [op, route['product'], route['checkout'], item, *extra])

    def submitted(self):
        return self.request('agent-submit', 'feature')['ticket']

    def exit_worker(self, ticket, status='running'):
        with jobs._database() as db:
            db.execute('UPDATE jobs SET status=?,pid=NULL,identity=NULL WHERE ticket=?', (status, ticket))

    def test_concurrent_submit_and_canonical_upgrade_start_one_worker(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            submitted = list(pool.map(lambda _: self.submitted(), range(4)))
        self.assertEqual(len(set(submitted)), 1)
        self.origin.return_value = {'sha256': 'x' * 64}
        self.assertEqual(self.submitted(), submitted[0])
        self.assertEqual(self.request('agent-job', submitted[0])['attempt'], 1)
        self.launch.assert_called_once()
        self.exit_worker(submitted[0], 'interrupted')
        response = self.request('agent-retry', submitted[0], 1)
        self.assertEqual(response['attempt'], 2)
        self.assertEqual(response['ticket'], submitted[0])
        with jobs._database() as db:
            self.assertEqual(json.loads(db.execute('SELECT request FROM jobs').fetchone()[0])['origin'],
                             self.origin.return_value)

    def test_retry_after_unknown_outcome_is_explicit_idempotent_and_bound(self):
        ticket = self.submitted()
        self.exit_worker(ticket)
        self.assertEqual(self.request('agent-job', ticket)['status'], 'interrupted')
        self.assertEqual(self.submitted(), ticket)
        self.launch.assert_called_once()
        self.assertEqual(self.request('agent-retry', ticket)['attempt'], 2)
        self.exit_worker(ticket, 'blocked')
        self.assertEqual(self.request('agent-retry', ticket, 1)['attempt'], 2)
        self.assertEqual(self.launch.call_count, 2)
        (self.profile / 'developer.json').write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, 'inputs or package changed'):
            self.request('agent-retry', ticket, 2)
        self.assertNotEqual(ticket, self.submitted())

    def test_failed_launch_rolls_back_without_an_unfulfillable_ticket(self):
        self.launch.side_effect = OSError('spawn failed')
        with self.assertRaisesRegex(OSError, 'spawn failed'):
            self.submitted()
        with jobs._database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
        self.launch.side_effect = self.register
        self.assertEqual(self.request('agent-submit', 'feature')['attempt'], 1)

    def test_foreign_or_guessed_ticket_rejects_without_disclosing_the_task(self):
        ticket = self.submitted()
        for item, route in [('a' * 64, self.route), (ticket, {**self.route, 'session': 'other'})]:
            with self.assertRaisesRegex(ValueError, 'Unknown worker ticket'):
                self.request('agent-job', item, route=route)
        for invalid in ('/etc/file', '..', 'a' * 65):
            with self.assertRaisesRegex(ValueError, 'Invalid agent job'):
                self.request('agent-job', invalid)
        self.launch.assert_called_once()

    def test_living_child_or_unknown_os_identity_prevents_a_second_worker(self):
        ticket = self.submitted()
        self.exit_worker(ticket)
        with jobs._database() as db:
            db.execute('UPDATE jobs SET child_pid=?,child_identity=? WHERE ticket=?',
                       (os.getpid(), host_resources.process_identity(os.getpid()), ticket))
        self.assertEqual(self.request('agent-retry', ticket)['status'], 'running')
        with patch.object(host_resources, 'process_identity', return_value='?'):
            self.assertEqual(self.request('agent-job', ticket)['status'], 'running')
        self.launch.assert_called_once()

    def prepare_terminal(self, ticket, attempt=1):
        with jobs._database() as db:
            row = db.execute('SELECT * FROM jobs WHERE ticket=?', (ticket,)).fetchone()
        run = 'f' * 32
        staging = jobs._staging(self.route, ticket, attempt) / 'feature' / run
        staging.mkdir(parents=True)
        receipt = jobs._encoded({'id': run, 'status': 'pending-review', 'taskSha256': jobs._sha(self.draft.read_bytes())})
        (staging / 'receipt.json').write_bytes(receipt)
        (staging / 'execution.json').write_bytes(b'{}')
        result = {'ticket': ticket, 'attempt': attempt, 'runId': run, 'status': 'pending-review',
                  'receiptSha256': jobs._sha(receipt), 'executionSha256': jobs._sha(b'{}')}
        directory = jobs._directory(ticket, attempt)
        directory.mkdir(parents=True)
        (directory / 'result.json').write_bytes(jobs._encoded(result))
        request = json.loads(row['request'])
        (directory / 'request.json').write_bytes(
            jobs._encoded({key: value for key, value in request.items() if key not in {'body', 'epoch'}}))
        return row, staging, result

    def blocked_terminal(self):
        ticket = self.submitted()
        self.exit_worker(ticket, 'blocked')
        self.assertEqual(self.request('agent-retry', ticket, 1)['attempt'], 2)
        _, staging, result = self.prepare_terminal(ticket, 2)
        self.exit_worker(ticket, 'blocked')
        with jobs._database() as db:
            db.execute('UPDATE jobs SET child_pid=?,child_identity=?,detail=? WHERE ticket=?',
                       (2147483647, 'fixture-exited',
                        'The session copy lacks the scoped Git isolation marker; preserve it for recovery', ticket))
        return ticket, staging, result

    def test_blocked_monitor_recovers_its_second_attempt_without_rerunning_models(self):
        ticket, staging, expected = self.blocked_terminal()
        with patch.object(jobs, '_verify_restored') as verify:
            status = self.request('agent-retry', ticket, 2)
            self.assertEqual(status['attempt'], 2)
            self.assertEqual(status['status'], 'pending-review')
            self.assertEqual(status['runId'], expected['runId'])
            self.assertEqual(status['receiptSha256'], expected['receiptSha256'])
            self.assertEqual(self.request('agent-job', ticket), status)
            verify.assert_called_once()
        self.assertFalse(staging.exists())
        self.assertEqual(self.launch.call_count, 2)

    def test_blocked_monitor_recovery_refuses_stale_paused_or_tampered_evidence(self):
        ticket, staging, expected = self.blocked_terminal()
        result_file = jobs._directory(ticket, 2) / 'result.json'
        request_file = result_file.with_name('request.json')
        recorded = request_file.read_bytes()
        with patch.object(jobs, '_verify_restored') as verify:
            with patch.object(monitor, 'stop_requested', return_value=True):
                self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            with patch.object(host_resources, 'process_identity', return_value='?'):
                self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            result_file.write_bytes(jobs._encoded({**expected, 'attempt': 1}))
            self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            result_file.write_bytes(jobs._encoded(expected))
            request_file.write_bytes(b'{}')
            self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            request_file.write_bytes(recorded)
            verify.assert_not_called()
            with patch.object(jobs, '_verify_restored', side_effect=ValueError('selection changed')):
                self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            origin = self.origin.return_value
            old_pins = self.pins.return_value
            self.pins.return_value = [{'sha256': '3' * 64}]
            self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            self.pins.return_value = old_pins
            self.origin.return_value = {'sha256': 'new origin'}
            (staging / 'execution.json').write_bytes(b'altered')
            self.assertEqual(self.request('agent-job', ticket)['status'], 'blocked')
            (staging / 'execution.json').write_bytes(b'{}')
            self.assertEqual(self.request('agent-job', ticket)['status'], 'pending-review')
            self.origin.return_value = origin
        self.assertFalse(staging.exists())
        self.assertEqual(self.launch.call_count, 2)

    def test_expired_worker_is_never_promoted_by_monitor_recovery(self):
        ticket, staging, _ = self.blocked_terminal()
        with jobs._database() as db:
            db.execute("UPDATE jobs SET status='interrupted',detail='The bounded worker deadline expired' WHERE ticket=?",
                       (ticket,))
        with patch.object(jobs, '_verify_restored') as verify:
            self.assertEqual(self.request('agent-job', ticket)['status'], 'interrupted')
            verify.assert_not_called()
        self.assertTrue(staging.exists())

    def test_reconcile_crash_before_and_after_rename_without_rerun(self):
        ticket = self.submitted()
        row, staging, expected = self.prepare_terminal(ticket)
        self.exit_worker(ticket)
        self.assertEqual(jobs._terminal(row)[2:], (expected['runId'], expected['receiptSha256']))
        self.assertFalse(staging.exists())
        self.assertEqual(self.request('agent-job', ticket)['receiptSha256'], expected['receiptSha256'])
        self.assertEqual(self.submitted(), ticket)
        with self.assertRaisesRegex(ValueError, 'Retry only a failed'):
            self.request('agent-retry', ticket)
        self.launch.assert_called_once()

    def test_old_pin_or_tampered_receipt_cannot_be_recovered_as_accepted(self):
        ticket = self.submitted()
        _, staging, _ = self.prepare_terminal(ticket)
        self.exit_worker(ticket)
        (staging / 'execution.json').write_bytes(b'{"altered":true}')
        state = self.request('agent-job', ticket)
        self.assertEqual(state['status'], 'interrupted')
        self.assertNotIn('receiptSha256', state)
        self.exit_worker(ticket)
        self.pins.return_value = [{'sha256': '3' * 64}]
        self.assertEqual(self.request('agent-job', ticket)['status'], 'stale')
        self.assertTrue(staging.exists())
        with self.assertRaisesRegex(ValueError, 'inputs or package changed'):
            self.request('agent-retry', ticket, 1)
        self.assertNotEqual(ticket, self.submitted())

    def test_recovering_the_original_plan_can_retry_its_existing_ticket(self):
        gate = import_module('product-gate')
        selector = self.root / 'selected.json'
        product = SimpleNamespace(plan_path=selector)
        wanted = {'plan': {'sha256': 'old'}, 'baseline': '1' * 40}
        with patch.object(gate, 'read_selector', side_effect=ValueError('absent or invalid')):
            with self.assertRaisesRegex(ValueError, 'Restore the approved') as error:
                jobs._current_plan(gate, product, {}, wanted)
            self.assertNotIsInstance(error.exception, jobs.StaleTask)
            selector.write_text('{}')
            with self.assertRaises(jobs.StaleTask):
                jobs._current_plan(gate, product, {}, wanted)
        with patch.object(gate, 'read_selector', return_value=wanted):
            self.assertEqual(jobs._current_plan(gate, product, {}, wanted), wanted)
            with self.assertRaises(jobs.StaleTask):
                jobs._current_plan(gate, product, {}, {**wanted, 'baseline': '2' * 40})
        ticket = self.submitted()
        self.exit_worker(ticket, 'blocked')
        self.assertEqual(self.request('agent-submit', 'feature')['status'], 'blocked')
        response = self.request('agent-retry', ticket, 1)
        self.assertEqual(response['ticket'], ticket)
        self.assertEqual(response['attempt'], 2)
        self.assertEqual(self.launch.call_count, 2)

    def test_hook_dispatches_ticket_in_running_and_paused_chats(self):
        hook = import_module('cycle-client-hook')
        flags = Path(self.route['source']).parent / 'local/agpk-experiments'
        flags.mkdir(parents=True)
        (flags / 'primary-w4.json').write_text('{}')
        ticket = self.submitted()
        def call(op):
            args = [op, 'counter', self.route['checkout'], ticket]
            data = {'hook_event_name': 'PreToolUse', 'session_id': 'owner', 'tool_name': 'exec_command',
                    'tool_input': {'command': 'AGPK ' + json.dumps(args)}}
            return hook.handle(Path(self.route['source']), 'demo', 'codex', data)['hookSpecificOutput']['permissionDecisionReason']
        for paused in (False, True):
            with patch.object(session_drafts, 'is_paused', return_value=paused):
                self.assertEqual(json.loads(call('agent-job'))['ticket'], ticket)
                if paused:
                    self.assertIn('chat is paused', call('agent-retry'))
        self.launch.assert_called_once()

    def test_pause_cancels_a_lost_owner_even_if_it_left_terminal_files(self):
        ticket = self.submitted()
        self.prepare_terminal(ticket)
        self.exit_worker(ticket)
        with patch.object(monitor, 'stop_requested', return_value=True):
            self.assertEqual(self.request('agent-job', ticket)['status'], 'cancelled')
            with self.assertRaisesRegex(ValueError, 'stop request'):
                self.request('agent-retry', ticket)
        self.assertEqual(self.request('agent-retry', ticket)['attempt'], 2)

    def test_stale_retry_requires_a_reverified_selection_and_deduplicates_the_retry(self):
        ticket = self.submitted()
        self.exit_worker(ticket, 'stale')
        with patch.object(jobs, '_verify_restored', side_effect=ValueError('selection changed')):
            with self.assertRaisesRegex(ValueError, 'selection changed'):
                self.request('agent-retry', ticket, 1)
        self.assertEqual(self.request('agent-job', ticket)['status'], 'stale')
        self.launch.assert_called_once()
        with patch.object(jobs, '_verify_restored') as verify:
            self.assertEqual(self.request('agent-retry', ticket, 1)['attempt'], 2)
            self.assertEqual(self.request('agent-retry', ticket, 1)['attempt'], 2)
            verify.assert_called_once()
        self.assertEqual(self.launch.call_count, 2)

    def test_git_tree_absent_differs_from_failing_to_read_the_private_pin(self):
        path = self.root / 'git'
        subprocess.run(['git', 'init', '-q', str(path)], check=True)
        subprocess.run(['git', '-C', str(path), '-c', 'user.name=fixture', '-c', 'user.email=fixture@invalid',
                        'commit', '--allow-empty', '-qm', 'empty'], check=True)
        self.assertIsNone(package_runtime.read_git_pin(path, 'HEAD', package_runtime.LOCK, 'architecture'))
        with self.assertRaisesRegex(ValueError, 'git ls-tree'):
            package_runtime.read_git_pin(path, 'missing-ref', package_runtime.LOCK, 'architecture')

    def test_private_recovery_probe_binds_both_sealed_documents_to_the_exact_w4_pair(self):
        from contextlib import ExitStack
        oldroute = self.route
        self.root.joinpath('private/journal').mkdir(parents=True, exist_ok=True)
        gate = import_module('product-gate')
        task = {'product': 'counter', 'baseline': 'abc', 'plan': {'sha256': 'sealed'},
                'journal': {'gitCommit': 'journal-head', 'doltRevision': 'sql-head'}}
        payload = {'route': oldroute, 'pins': self.pins.return_value, 'task': task}
        with ExitStack() as ctx:
            ctx.enter_context(patch.object(Path, 'cwd', return_value=Path(oldroute['journal'])))
            ctx.enter_context(patch.dict(os.environ, AGPK_CHAT_ID=oldroute['session']))
            ctx.enter_context(patch.object(monitor, 'enabled', return_value=True))
            ctx.enter_context(patch.object(monitor, 'protected_targets', return_value=[]))
            ctx.enter_context(patch.object(product_bootstrap, '_product'))
            ctx.enter_context(patch.object(gate, 'Checkout'))
            ctx.enter_context(patch.object(gate, 'require_binding'))
            selector = ctx.enter_context(patch.object(gate, 'read_selector', return_value=task))
            docs = ctx.enter_context(patch.object(gate, 'selected_documents', return_value=(
                {'version': 4, 'product': 'counter'}, {'journalCommit': 'journal-head', 'doltRevision': 'sql-head'})))
            jobs._check_selection(payload)
            selector.return_value = {**task, 'baseline': 'other'}
            with self.assertRaises(jobs.StaleTask):
                jobs._check_selection(payload)
            selector.return_value = task
            docs.return_value[1]['doltRevision'] = 'other'
            with self.assertRaisesRegex(ValueError, 'Git/Dolt pair changed'):
                jobs._check_selection(payload)


if __name__ == '__main__':
    unittest.main()

"""Regression tests for independent admissions from concurrent project clients."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy' / 'tools'
sys.path.insert(0, str(TOOLS))

import resource_manager as manager
from host_resources import Capacity, Snapshot


HOST = Snapshot(Capacity(3, 3), Capacity(100, 100), {'GPU-one': Capacity(20, 20)}, {'0': 'GPU-one'})


class ResourceManagerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='agpk-resource-manager-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = {'AGPK_HOST_STATE': str(self.root), 'PYTHONPATH': str(TOOLS)}
        scope = patch.dict(os.environ, self.env)
        scope.start()
        self.addCleanup(scope.stop)

    def state(self, ticket):
        return next(row for row in manager.tickets() if row['id'] == ticket)['state']

    def test_disjoint_request_passes_an_older_request_waiting_for_vram(self):
        queue = manager.Queue()
        owner = queue.submit('model', manager.Resources(15, 1, 16, 'GPU-one'), 'project-a')
        older = queue.submit('model', manager.Resources(15, 1, 10, 'GPU-one'), 'project-b')
        smaller = queue.submit('lean', manager.Resources(10, 1), 'project-b')
        self.assertEqual(queue.admit(owner, HOST), 'running')
        self.assertEqual(queue.admit(older, HOST), 'queued')
        self.assertEqual(queue.admit(smaller, HOST), 'running')
        manager.Queue().finish(owner, 'succeeded')
        self.assertEqual(queue.admit(older, HOST), 'running')

    def test_older_feasible_ticket_has_priority_over_a_later_competitor(self):
        queue = manager.Queue()
        older = queue.submit('lean', manager.Resources(80, 1), 'first')
        newer = queue.submit('build', manager.Resources(60, 1), 'second')
        self.assertEqual(queue.admit(newer, HOST), 'queued')
        self.assertEqual(queue.admit(older, HOST), 'running')
        queue.finish(older, 'succeeded')
        self.assertEqual(queue.admit(newer, HOST), 'running')

    def test_aged_request_stops_continuous_conflicting_backfill(self):
        queue = manager.Queue()
        holder = queue.submit('lean', manager.Resources(50, 1), 'first')
        self.assertEqual(queue.admit(holder, HOST), 'running')
        older = queue.submit('build', manager.Resources(100, 1), 'older')
        young = queue.submit('lean', manager.Resources(50, 1), 'young')
        self.assertEqual(queue.admit(young, HOST), 'running')
        now = time.time()
        with patch.object(manager.time, 'time', return_value=now + manager.BACKFILL_SECONDS + 1):
            for i in range(8):
                competing = queue.submit('lean', manager.Resources(50, 1), f'newer-{i}')
                queue.finish(young if i == 0 else previous, 'succeeded')
                self.assertEqual(queue.admit(competing, HOST), 'queued')
                previous = competing
            disjoint = queue.submit('inspection', manager.Resources(0, 1), 'disjoint')
            self.assertEqual(queue.admit(disjoint, HOST), 'running')
            queue.finish(holder, 'succeeded')
            self.assertEqual(queue.admit(older, HOST), 'running')

    def test_exact_model_weights_allow_only_one_live_server_across_bindings(self):
        queue = manager.Queue()
        request = manager.Resources(10, 1)
        first = queue.submit('llama-inference', request, 'first', exclusive_key='llama-same')
        duplicate = queue.submit('llama-inference', request, 'second', exclusive_key='llama-same')
        independent = queue.submit('llama-inference', request, 'third', exclusive_key='llama-other')
        self.assertEqual(queue.admit(first, HOST), 'running')
        self.assertEqual(queue.admit(duplicate, HOST), 'queued')
        self.assertEqual(queue.admit(independent, HOST), 'running')
        queue.finish(first, 'succeeded')
        self.assertEqual(queue.admit(duplicate, HOST), 'running')

    def test_missing_device_fails_but_known_device_with_transient_telemetry_loss_waits(self):
        queue = manager.Queue()
        task = queue.submit('model', manager.Resources(1, 1, 8, 'GPU-one'), 'project-a')
        no_gpu = Snapshot(HOST.cpu, HOST.ram, {}, {})
        self.assertEqual(queue.admit(task, no_gpu, known_gpu=True), 'queued')
        self.assertEqual(queue.admit(task, HOST, known_gpu=True), 'running')
        task = queue.submit('model', manager.Resources(1, 1, 8, 'GPU-invalid'), None)
        self.assertEqual(queue.admit(task, HOST), 'rejected')
        self.assertEqual(self.state(task), 'rejected')

    def test_managed_native_command_preserves_output_and_provenance(self):
        with patch.object(manager, 'snapshot', return_value=HOST):
            marker = []
            result = manager.run('lean', [sys.executable, '-c', 'print("argument-canary")'],
                                 resources=manager.Resources(10, 1), project_id='project-a',
                                 prelaunch=lambda: marker.append(manager.tickets()[0]['state']),
                                 capture_output=True, text=True, check=True)
        self.assertEqual(marker, ['running'])
        self.assertEqual(result.stdout.strip(), 'argument-canary')
        self.assertRegex(result.resource_ticket, r'^[a-f0-9]{32}$')
        self.assertEqual(self.state(result.resource_ticket), 'succeeded')
        self.assertNotIn('argument-canary', manager.Queue().path.read_bytes().decode('latin1'))

    def test_timeout_frees_reservation_and_keeps_its_failed_ticket(self):
        with patch.object(manager, 'snapshot', return_value=HOST):
            with self.assertRaises(subprocess.TimeoutExpired) as error:
                manager.run('lean', [sys.executable, '-c', 'import time; time.sleep(30)'],
                            resources=manager.Resources(100, 1), timeout=0.2, capture_output=True)
            with manager.acquire('build', manager.Resources(100, 1)) as lease:
                self.assertEqual(self.state(lease.ticket), 'running')
        self.assertEqual(self.state(error.exception.resource_ticket), 'failed')

    def test_live_child_keeps_capacity_after_requester_releases_its_lease(self):
        with patch.object(manager, 'snapshot', return_value=HOST):
            with manager.acquire('server', manager.Resources(90, 1)) as lease:
                process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
                self.addCleanup(process.kill)
                lease.record_process(process.pid)
            try:
                self.assertEqual(self.state(lease.ticket), 'draining')
                queue = manager.Queue()
                waiting = queue.submit('lean', manager.Resources(20, 1), 'waiting')
                self.assertEqual(queue.admit(waiting, HOST), 'queued')
            finally:
                process.kill()
                process.wait(timeout=5)
            self.assertEqual(queue.admit(waiting, HOST), 'running')
            self.assertEqual(self.state(lease.ticket), 'interrupted')

    def test_host_service_singleton_can_be_reopened_after_exit(self):
        with manager.singleton('supervisor'):
            with self.assertRaises(BlockingIOError), manager.singleton('supervisor'):
                self.fail('second host service acquired the same singleton')
        with manager.singleton('supervisor'):
            self.assertTrue((self.root / 'supervisor.lock').is_file())

    def test_hosted_mode_is_rejected_before_a_ticket_or_process_exists(self):
        with patch.dict(os.environ, {'GITHUB_ACTIONS': 'true'}):
            with self.assertRaisesRegex(ValueError, 'Hosted environment: GITHUB_ACTIONS'):
                manager.run('lean', [sys.executable, '-c', 'raise RuntimeError("must not run")'])
        self.assertEqual(manager.tickets(), [])

    def _spawn(self, project_id, ram, native_args):
        # Distinct project processes and cwd, sharing only the simulated workstation and queue.
        script = ('import sys,resource_manager as m; from host_resources import Capacity,Snapshot; '
                  'm.snapshot=lambda **kw: Snapshot(Capacity(3,3),Capacity(100,100),{},{}); '
                  'r=m.run("fixture",[sys.executable,"-c",sys.argv[3],*sys.argv[4:]], '
                  'resources=m.Resources(int(sys.argv[2]),1),project_id=sys.argv[1],timeout=6, '
                  'capture_output=True,text=True,check=True); print(r.resource_ticket)')
        workspace = self.root / project_id
        workspace.mkdir(exist_ok=True)
        process = subprocess.Popen([sys.executable, '-c', script, project_id, str(ram), *native_args],
                                   cwd=workspace, env=os.environ.copy(), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)

        def cleanup():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)

        self.addCleanup(cleanup)
        return process

    def _wait_for(self, project_id, expected):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            for row in manager.tickets():
                if row['project_id'] == project_id and row['state'] == expected:
                    return row['id']
            time.sleep(0.05)
        self.fail(f'{project_id} did not reach {expected}: {manager.tickets()}')

    def test_two_waiting_project_clients_share_the_queue_and_run_independently(self):
        flag = self.root / 'release'
        blocker = ('import pathlib,sys,time\n'
                   'while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)')
        first = self._spawn('holding-project', 75, [blocker, str(flag)])
        first_ticket = self._wait_for('holding-project', 'running')
        second = self._spawn('queued-project', 75, ['print("second")'])
        second_ticket = self._wait_for('queued-project', 'queued')
        third = self._spawn('small-project', 20, ['print("third")'])
        third_ticket = self._wait_for('small-project', 'succeeded')
        self.assertEqual(self.state(second_ticket), 'queued')
        flag.touch()
        for process, ticket in ((first, first_ticket), (second, second_ticket), (third, third_ticket)):
            out, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, err)
            self.assertEqual(out.strip(), ticket)
            self.assertEqual(self.state(ticket), 'succeeded')


if __name__ == '__main__':
    unittest.main()

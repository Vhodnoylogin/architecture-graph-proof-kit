"""Synthetic worker claims bound repeated starts and recover after a crash."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[3]/'deploy/tools';sys.path.insert(0,str(TOOLS))
import experimental_checkpoint_scheduler as scheduler
from save_lock import pid_alive


def cleanup_worker_fixture(temp):
    # Windows may retain the child's working directory briefly after PID exit.
    deadline = time.monotonic() + 2
    while True:
        try:
            return temp.cleanup()
        except PermissionError as error:
            if getattr(error, 'winerror', None) != 32 or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


class FixtureCleanupTest(unittest.TestCase):
    def test_windows_sharing_violation_is_bounded_and_unrelated_errors_propagate(self):
        temporary = Mock()
        busy = PermissionError('sharing violation')
        busy.winerror = 32
        temporary.cleanup.side_effect = [busy, None]
        with patch.object(time, 'sleep'):
            cleanup_worker_fixture(temporary)
        self.assertEqual(temporary.cleanup.call_count, 2)
        temporary.cleanup.side_effect = busy
        with patch.object(time, 'monotonic', side_effect=[0, 3]), self.assertRaises(PermissionError):
            cleanup_worker_fixture(temporary)
        temporary.cleanup.side_effect = PermissionError('access denied')
        with self.assertRaisesRegex(PermissionError, 'access denied'):
            cleanup_worker_fixture(temporary)


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='agpk-claims-');self.addCleanup(cleanup_worker_fixture, self.temp)
        self.root=Path(self.temp.name).resolve();self.folder=self.root/'job';self.folder.mkdir()
        self.worker=self.root/'worker.py'
        self.worker.write_text('import os,sys,time\nfrom pathlib import Path\nsys.path.insert(0,'+repr(str(TOOLS))+')\n'
            'import experimental_checkpoint_scheduler as s\n'
            'folder=Path(sys.argv[1]); token=sys.argv[2]\n'
            'def action():\n'
            ' (folder/"started").write_text("yes")\n'
            ' if (folder/"crash").exists(): os._exit(91)\n'
            ' until=time.monotonic()+15\n'
            ' while not (folder/"release").exists() and time.monotonic()<until: time.sleep(.05)\n'
            ' (folder/"done").write_text("yes")\n'
            's.run(folder,token,action)\n')

    def wait_for(self, predicate, seconds=12):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.05)
        self.fail('Timed out waiting for a synthetic checkpoint worker')

    def start(self):
        self.assertTrue(scheduler.spawn(self.folder,self.worker,self.root,dict(os.environ)))
        self.wait_for(lambda:(self.folder/'started').exists())
        return json.loads((self.folder/'process-claim.json').read_bytes())['pid']

    def test_repeated_requests_do_not_spawn_parallel_workers(self):
        pid=self.start()
        for _ in range(5):self.assertFalse(scheduler.spawn(self.folder,self.worker,self.root,dict(os.environ)))
        (self.folder/'release').write_text('yes');self.wait_for(lambda:(self.folder/'done').exists())
        self.wait_for(lambda:not pid_alive(pid));self.assertFalse((self.folder/'process-claim.json').exists())

    def test_dead_worker_claim_is_retired_and_retry_runs(self):
        (self.folder/'crash').write_text('yes');pid=self.start();self.wait_for(lambda:not pid_alive(pid))
        (self.folder/'crash').unlink();(self.folder/'started').unlink()
        second=self.start();self.assertNotEqual(pid,second)
        self.assertEqual(len(list(self.folder.glob('retired-claim-*.json'))),1)
        (self.folder/'release').write_text('yes');self.wait_for(lambda:(self.folder/'done').exists())
        self.wait_for(lambda:not pid_alive(second));self.assertFalse((self.folder/'process-claim.json').exists())

    def test_wall_clock_never_retires_a_live_pre_lock_claim(self):
        claim=self.folder/'process-claim.json'
        claim.write_text(json.dumps(dict(version=1,pid=os.getpid(),created=1,token='f'*32)))
        with patch.object(scheduler.subprocess,'Popen') as launch:
            self.assertFalse(scheduler.spawn(self.folder,self.worker,self.root,dict(os.environ)))
            launch.assert_not_called()
        self.assertEqual(json.loads(claim.read_bytes())['pid'],os.getpid())

    def test_concurrent_requests_publish_one_claim(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:scheduler.spawn(self.folder,self.worker,self.root,dict(os.environ)),range(8)))
        self.assertEqual(sum(results),1);self.wait_for(lambda:(self.folder/'started').exists())
        pid=json.loads((self.folder/'process-claim.json').read_bytes())['pid']
        (self.folder/'release').write_text('yes');self.wait_for(lambda:(self.folder/'done').exists());self.wait_for(lambda:not pid_alive(pid))

    def test_crash_after_claim_before_spawn_is_recovered(self):
        code=('import os,sys;sys.path.insert(0,'+repr(str(TOOLS))+');import experimental_checkpoint_scheduler as s;'
              's.subprocess.Popen=lambda *a,**k:os._exit(91);s.spawn(sys.argv[1],sys.argv[2],sys.argv[3],dict(os.environ))')
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        process=subprocess.run([sys.executable,'-c',code,str(self.folder),str(self.worker),str(self.root)],
                               capture_output=True,timeout=15,creationflags=flags)
        self.assertEqual(process.returncode,91);self.assertTrue((self.folder/'process-claim.json').is_file())
        pid=self.start();self.assertEqual(len(list(self.folder.glob('retired-claim-*.json'))),1)
        (self.folder/'release').write_text('yes');self.wait_for(lambda:(self.folder/'done').exists());self.wait_for(lambda:not pid_alive(pid))

    def test_inventory_keeps_only_a_bounded_set_and_skips_completed(self):
        for n in range(100):
            folder=self.root/('job-%03d'%n);folder.mkdir()
            if n%2==0:(folder/'complete.json').write_text('{}')
        selected,total=scheduler.recent_directories(self.root,limit=4,skip=('complete.json',),
                                                     predicate=lambda p:p.name.startswith('job-'))
        self.assertEqual(total,50);self.assertEqual(len(selected),4)
        self.assertTrue(all(not (folder/'complete.json').exists() for folder in selected))


if __name__=='__main__':unittest.main()

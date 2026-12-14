"""A W2 fixture must not run a cached module in place of its pinned source."""
from pathlib import Path
import errno
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'deploy/tools'))
import product_test_run as runner


class Checkout:
    def __init__(self,path):self.path=path
    def run(self,*args):
        return subprocess.run(['git','-C',str(self.path),*args],check=True,capture_output=True)


class NoBytecodeTests(unittest.TestCase):
    def test_snapshot_write_failure_stops_its_git_child_without_hanging(self):
        with tempfile.TemporaryDirectory(prefix='agpk-w2-enospc-') as name:
            root=Path(name).resolve();repo=root/'repo';repo.mkdir();checkout=Checkout(repo)
            checkout.run('init','-q');checkout.run('config','user.name','Fixture')
            checkout.run('config','user.email','fixture@local')
            (repo/'large.bin').write_bytes(os.urandom(4*1024*1024))
            checkout.run('add','--','large.bin');checkout.run('commit','-qm','Synthetic large input')
            commit=checkout.run('rev-parse','HEAD').stdout.decode().strip()
            target=root/'snapshot';target.mkdir()
            opened=[]; original_open=Path.open; original_popen=subprocess.Popen
            class FullDisk:
                def __enter__(self):return self
                def __exit__(self,*args):return False
                def write(self,data):raise OSError(errno.ENOSPC,'synthetic disk full')
            def fake_open(path,*args,**kwargs):
                if path == target/'large.bin' and args and args[0] == 'xb':return FullDisk()
                return original_open(path,*args,**kwargs)
            def capture(*args,**kwargs):
                process=original_popen(*args,**kwargs);opened.append(process);return process
            start=time.monotonic()
            with patch.object(Path,'open',autospec=True,side_effect=fake_open), \
                    patch.object(runner.subprocess,'Popen',side_effect=capture):
                with self.assertRaises(OSError) as caught:
                    runner._snapshot(checkout,commit,target,reject_lfs_pointers=True)
            self.assertEqual(caught.exception.errno,errno.ENOSPC)
            self.assertTrue(opened)
            self.assertTrue(all(process.poll() is not None for process in opened))
            self.assertLess(time.monotonic()-start,10)

    def test_w2_rejects_tracked_bytecode_without_changing_default_snapshot(self):
        with tempfile.TemporaryDirectory(prefix='agpk-w2-bytecode-') as name:
            root=Path(name).resolve();repo=root/'repo';repo.mkdir();checkout=Checkout(repo)
            checkout.run('init','-q');checkout.run('config','user.name','Fixture')
            checkout.run('config','user.email','fixture@local')
            (repo/'test_probe.py').write_text('print("source")\n',encoding='utf8')
            (repo/'__pycache__').mkdir();(repo/'__pycache__/test_probe.cpython-312.pyc').write_bytes(b'cache')
            checkout.run('add','--','test_probe.py','__pycache__/test_probe.cpython-312.pyc')
            checkout.run('commit','-qm','Synthetic snapshot')
            commit=checkout.run('rev-parse','HEAD').stdout.decode().strip()
            normal=root/'normal';normal.mkdir();runner._snapshot(checkout,commit,normal)
            self.assertEqual((normal/'__pycache__/test_probe.cpython-312.pyc').read_bytes(),b'cache')
            guarded=root/'guarded';guarded.mkdir()
            with self.assertRaisesRegex(ValueError,'bytecode caches'):
                runner._snapshot(checkout,commit,guarded,reject_python_bytecode=True)
            with patch.object(runner,'require_local_execution'), patch.object(runner,'_stable',return_value=True), \
                    patch.object(runner,'managed_run') as launch:
                with self.assertRaisesRegex(ValueError,'bytecode caches'):
                    runner.execute_snapshot(checkout,commit,root/'logs',['not-a-real-program'],
                                            timeout=10,project_id='fixture',resources=None,
                                            reject_python_bytecode=True)
                launch.assert_not_called()

    def test_w2_rejects_lfs_pointer_before_any_runner(self):
        with tempfile.TemporaryDirectory(prefix='agpk-w2-lfs-') as name:
            root=Path(name).resolve();repo=root/'repo';repo.mkdir();checkout=Checkout(repo)
            checkout.run('init','-q');checkout.run('config','user.name','Fixture')
            checkout.run('config','user.email','fixture@local')
            checkout.run('config','core.autocrlf','false')
            pointer=(b'version https://git-lfs.github.com/spec/v1\r\n'
                     b'oid sha256:'+b'a'*64+b'\r\nsize 123\r\n')
            (repo/'asset.bin').write_bytes(pointer)
            checkout.run('add','--','asset.bin');checkout.run('commit','-qm','Synthetic pointer')
            commit=checkout.run('rev-parse','HEAD').stdout.decode().strip()
            normal=root/'normal';normal.mkdir();runner._snapshot(checkout,commit,normal)
            self.assertEqual((normal/'asset.bin').read_bytes(),pointer)
            guarded=root/'guarded';guarded.mkdir()
            with self.assertRaisesRegex(ValueError,'unmaterialized Git LFS pointer'):
                runner._snapshot(checkout,commit,guarded,reject_lfs_pointers=True)
            with patch.object(runner,'require_local_execution'), patch.object(runner,'_stable',return_value=True), \
                    patch.object(runner,'managed_run') as launch:
                with self.assertRaisesRegex(ValueError,'unmaterialized Git LFS pointer'):
                    runner.execute_snapshot(checkout,commit,root/'logs',['not-a-real-program'],
                                            timeout=10,project_id='fixture',resources=None,
                                            reject_lfs_pointers=True)
                launch.assert_not_called()
            (repo/'asset.bin').write_bytes(pointer+b'x'*(2*1024*1024))
            checkout.run('add','--','asset.bin');checkout.run('commit','-qm','Oversized pointer')
            oversized=checkout.run('rev-parse','HEAD').stdout.decode().strip()
            guarded_large=root/'large-pointer';guarded_large.mkdir()
            with self.assertRaisesRegex(ValueError,'unmaterialized Git LFS pointer'):
                runner._snapshot(checkout,oversized,guarded_large,reject_lfs_pointers=True)
            self.assertEqual((guarded_large/'asset.bin').stat().st_size,0)


if __name__=='__main__':unittest.main()

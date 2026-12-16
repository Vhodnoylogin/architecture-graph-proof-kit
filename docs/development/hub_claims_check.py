"""Local controls for the host catalogue and cooperative checkout claims."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import os
import shutil
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
import tool_hub as hub
from workspace_claims import reserve
from workspace_layout import write,digest,read
from workspace_task import session_id
from resource_manager import ResourceUnavailable,tickets


class Controls(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()).strip()).resolve()
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(root/'host')))
        self.layout=SimpleNamespace(project='demo',repos=['journal','app'],
            paths={k:root/k for k in ('state','app','journal')})
        self.file=root/'journal/shared.md'
        for owner in ('one','two'):
            write(root/'state/tasks'/(owner+'.json'),dict(id=owner,owner=session_id(owner),instance=owner,
                  project='demo',phase='active',products=['app']))

    def test_shared_file(self):
        reserve(self.layout,'one',[self.file])
        with self.assertRaisesRegex(ValueError,'held by task one'):
            reserve(self.layout,'two',[self.file])

    def test_separate_paths(self):
        reserve(self.layout,'one',[self.file])
        self.assertTrue(reserve(self.layout,'two',[self.file.with_name('other.md')]))

    def test_no_external_control(self):
        self.assertFalse(reserve(self.layout,'one',[self.file.parent.parent/'other']))

    def test_release(self):
        reserve(self.layout,'one',[self.file])
        reserve(self.layout,'one',[self.file],task='one',release=True)
        self.assertTrue(reserve(self.layout,'two',[self.file]))

    def test_done(self):
        reserve(self.layout,'one',[self.file])
        path=self.layout.paths['state']/'tasks/one.json'
        write(path,dict(read(path),phase='done'))
        self.assertTrue(reserve(self.layout,'two',[self.file]))

    def tool(self,cpu=1):
        target=hub.catalogue()/'demo'/('whoami.exe' if os.name=='nt' else 'whoami')
        target.parent.mkdir(parents=True)
        shutil.copy2(shutil.which('whoami'),target)
        hub.bind('demo',target,digest(target),dict(cpu_slots=cpu,ram_mib=64))
        return target

    def test_queue(self):
        self.tool()
        hub.launch('demo',[],'first',capture_output=True,check=True)
        hub.launch('demo',[],'second',capture_output=True,check=True)
        self.assertEqual([(t['project_id'],t['state']) for t in tickets()],
                         [('second','succeeded'),('first','succeeded')])

    def test_over_capacity(self):
        self.tool(1000000)
        with self.assertRaises(ResourceUnavailable):
            hub.launch('demo',[],'demo')

    def test_changed_binary(self):
        self.tool().write_bytes(b'invalid')
        with self.assertRaises(ValueError):
            hub.launch('demo',[],'demo')


if __name__=='__main__':
    unittest.main()

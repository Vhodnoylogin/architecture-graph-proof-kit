"""Migration identity controls on ordinary files in a private directory."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'infrastructure/deploy/tools'))
from workspace_layout import Layout
from workspace_isolation import inspect_links, require_separate


class VolumeIdentity(unittest.TestCase):
    """Provide the cross-volume cases that a single temporary volume cannot supply."""
    def compare(self, key):
        left = iter([((1, 2), Path('source')/'a.txt')])
        right = iter([(key, Path('destination')/'b.txt')])
        with patch('workspace_isolation._linked', side_effect=[left, right]):
            return inspect_links('source', 'destination')['paths']

    def test_same_inode_on_another_volume(self):
        self.assertEqual(self.compare((2, 2)), [])

    def test_same_volume_different_inode(self):
        self.assertEqual(self.compare((1, 3)), [])


class Isolation(unittest.TestCase):
    def setUp(self):
        self.box = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        policy = dict(project='demo',version=1,products=['app'],cacheBytes=0,
                      paths={k:k for k in ('state','journal','tmp','cache','recovery','app')})
        self.a, self.b = [Layout(policy,dict(version=1,root=str(self.box/n),checks={},entrypoints=[]))
                          for n in ('a','b')]
        self.src = self.a.root/'app/data'
        self.dst = self.b.root/'journal/renamed'
        self.src.parent.mkdir(parents=True)
        self.dst.parent.mkdir(parents=True)
        self.src.write_bytes(b'only')

    def test_renamed_across_roles(self):
        os.link(self.src,self.dst)
        self.assertEqual(inspect_links(self.a,self.b)['paths'],
                         [dict(source=str(self.src),sources=[str(self.src)],destination=str(self.dst))])

    def test_all_source_names(self):
        alias = self.src.with_name('alias')
        os.link(self.src,alias)
        os.link(self.src,self.dst)
        self.assertEqual(inspect_links(self.a,self.b)['paths'][0]['sources'],
                         sorted([str(self.src),str(alias)]))

    def test_redirected_subdirectory(self):
        link = self.dst.parent/'redirect'
        if os.name=='nt':
            import _winapi
            _winapi.CreateJunction(str(self.src.parent),str(link))
        else:
            link.symlink_to(self.src.parent,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'redirected'):
            inspect_links(self.a,self.b)

    def test_link_after_preview(self):
        self.dst.write_bytes(self.src.read_bytes())
        require_separate(self.a,self.b)
        self.dst.unlink()
        os.link(self.src,self.dst)
        with self.assertRaisesRegex(ValueError,'inspect-links'):
            require_separate(self.a,self.b)

    def test_unrelated_alias_and_equal_bytes(self):
        os.link(self.src,self.box/'outside')
        self.dst.write_bytes(self.src.read_bytes())
        self.assertEqual(inspect_links(self.a,self.b)['sharedFiles'],0)

    def test_hidden_git_state(self):
        index = self.dst.parent/'.git/index'
        index.parent.mkdir()
        os.link(self.src,index)
        self.assertEqual(inspect_links(self.a,self.b)['sharedFiles'],1)

    def test_db_state(self):
        db = self.b.root/'local/dolt/table'
        db.parent.mkdir(parents=True)
        os.link(self.src,db)
        self.assertEqual(inspect_links(self.a,self.b)['sharedFiles'],1)

    def test_external_manager_excluded(self):
        media = self.b.root/'media'
        media.mkdir()
        os.link(self.src,media/'clip')
        self.assertEqual(inspect_links(self.a,self.b)['sharedFiles'],0)


if __name__ == '__main__':
    unittest.main()

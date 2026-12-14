"""Read-only original checkout view filters hidden paths and never executes filters."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import os,subprocess,sys,unittest

REPO=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(REPO/'infrastructure/deploy/tools'))
import experimental_source_view as view


class SourceViewTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        def git(*args):return subprocess.run(['git','-C',str(self.root),*args],check=True,capture_output=True,timeout=30)
        self.git=git;git('init','-q');git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid')
        (self.root/'tracked.txt').write_text('before',encoding='utf8');git('add','tracked.txt');git('commit','-qm','Fixture')
        (self.root/'tracked.txt').write_text('changed value',encoding='utf8')
        (self.root/'visible.txt').write_text('neighbor draft',encoding='utf8')
        (self.root/'.secret').write_text('hidden',encoding='utf8')
        self.identity=self.enterContext(patch.object(view,'_identity',return_value=SimpleNamespace(path=self.root)))

    def test_status_pages_are_stable_and_hidden_names_not_exposed(self):
        first=view.status({},limit=1)
        self.assertFalse(first['complete']);self.assertGreaterEqual(first['omittedHiddenOrUnsafe'],1)
        second=view.status({},cursor=first['nextCursor'],expected=first['snapshotSha256'],limit=1)
        self.assertEqual({first['entries'][0]['path'],second['entries'][0]['path']},{'tracked.txt','visible.txt'})
        (self.root/'new.txt').write_text('changed',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'changed'):
            view.status({},cursor=first['nextCursor'],expected=first['snapshotSha256'],limit=1)

    def test_read_rejects_hidden_traversal_and_changed_pagination(self):
        first=view.read({},'tracked.txt',limit=4)
        self.assertEqual(first['text'],'chan');self.assertEqual(first['nextOffset'],4)
        self.assertEqual(view.read({},'tracked.txt',offset=4,expected=first['sha256'])['text'],'ged value')
        for name in ('.secret','../other','folder/.hidden','C:/outside'):
            with self.assertRaises(ValueError):view.read({},name)
        (self.root/'tracked.txt').write_text('changed again',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'changed'):
            view.read({},'tracked.txt',offset=4,expected=first['sha256'])

    def test_external_filter_is_not_executed(self):
        sentinel=self.root/'filter-ran.txt'
        self.git('config','filter.rogue.clean','python -c "open(\'filter-ran.txt\',\'w\').write(\'x\')"')
        with self.assertRaisesRegex(ValueError,'external Git filters'):
            view.status({})
        self.assertFalse(sentinel.exists())
        self.assertEqual(view.read({},'visible.txt')['text'],'neighbor draft')

    def test_source_view_rejects_unmaterialized_lfs_pointer(self):
        pointer='version https://git-lfs.github.com/spec/v1\noid sha256:'+'a'*64+'\nsize 3\n'
        (self.root/'visible.txt').write_text(pointer,encoding='utf8')
        with self.assertRaisesRegex(ValueError,'unmaterialized Git LFS pointer'):
            view.read({},'visible.txt')

    def test_replace_refs_do_not_hide_real_working_change(self):
        head=self.git('rev-parse','HEAD').stdout.decode().strip()
        blob=self.git('hash-object','-w','tracked.txt').stdout.decode().strip()
        index=self.root/'temporary-index'
        env=dict(os.environ,GIT_INDEX_FILE=str(index))
        def run(*args):return subprocess.run(['git','-C',str(self.root),*args],env=env,check=True,capture_output=True,timeout=30)
        run('read-tree','HEAD');run('update-index','--cacheinfo','100644,'+blob+',tracked.txt')
        tree=run('write-tree').stdout.decode().strip()
        replacement=subprocess.run(['git','-C',str(self.root),'commit-tree',tree,'-p',head],
                                   input=b'replacement\n',check=True,capture_output=True,timeout=30).stdout.decode().strip()
        self.git('replace',head,replacement)
        page=view.status({},limit=100)
        row=next(x for x in page['entries'] if x['path']=='tracked.txt')
        self.assertEqual(row['status'],' M')

    def test_file_symlink_is_not_followed(self):
        link=self.root/'visible-link.txt'
        try:
            link.symlink_to(self.root/'.secret')
            requested='visible-link.txt'
        except OSError:
            if os.name!='nt':self.skipTest('This account cannot create a symlink')
            hidden=self.root/'.hidden-dir';hidden.mkdir();(hidden/'file.txt').write_text('hidden',encoding='utf8')
            junction=self.root/'visible-dir'
            result=subprocess.run(['cmd','/c','mklink','/J',str(junction),str(hidden)],capture_output=True,timeout=30)
            if result.returncode:self.skipTest('This account cannot create a junction')
            requested='visible-dir/file.txt'
        with self.assertRaisesRegex(ValueError,'unavailable or indirect'):
            view.read({},requested)


if __name__=='__main__':unittest.main()

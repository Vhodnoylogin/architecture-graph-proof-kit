"""Session copies materialize only from local Git LFS cache or fail explicitly."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from hashlib import sha256
import json,os,shutil,subprocess,sys,unittest

REPO=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(REPO/'infrastructure/deploy/tools'))
import experimental_session_isolation as isolation
import experimental_partial_lfs as readiness
import product_bootstrap as bootstrap


@unittest.skipUnless(shutil.which('git') and subprocess.run(['git','lfs','version'],capture_output=True).returncode==0,
                     'Git LFS is needed for the local-cache fixture')
class SessionLfsTests(unittest.TestCase):
    def fixture(self, root, files):
        source=root/'source';clone=root/'clone';source.mkdir(parents=True)
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_ALLOW_PROTOCOL='file',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM='1',GIT_LFS_SKIP_SMUDGE='1')
        def run(*args):
            return subprocess.run(list(map(str,args)),env=env,check=True,capture_output=True,timeout=60)
        run('git','-C',source,'init','-q');run('git','-C',source,'config','user.name','LFS fixture')
        run('git','-C',source,'config','user.email','fixture@example.invalid')
        for name,raw in files.items():(source/name).write_bytes(raw)
        run('git','-C',source,'add','--all');run('git','-C',source,'commit','-qm','Synthetic pointers')
        run('git','clone','-q','--no-hardlinks',source,clone)
        return source,clone

    def test_crlf_and_oversized_malformed_pointers_fail_before_materialization(self):
        prefix=b'version https://git-lfs.github.com/spec/v1'
        for label,raw in [('crlf',prefix+b'\r\noid sha256:'+b'a'*64+b'\r\nsize 12\r\n'),
                          ('oversized',prefix+b'\noid sha256:'+b'a'*64+b'\nsize 12\n'+b'x'*1200)]:
            with self.subTest(label=label), TemporaryDirectory() as folder:
                source,clone=self.fixture(Path(folder).resolve(),{'asset.bin':raw})
                with self.assertRaisesRegex(ValueError,'malformed|oversized'):
                    isolation._materialize_lfs(SimpleNamespace(repo=source),clone)
                self.assertEqual((clone/'asset.bin').read_bytes(),raw)

    def test_missing_one_object_does_not_partially_materialize_another(self):
        def pointer(data):
            oid=sha256(data).hexdigest()
            return oid,(f'version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(data)}\n').encode()
        first=b'first available asset';second=b'second unavailable asset';one,p1=pointer(first);_,p2=pointer(second)
        with TemporaryDirectory() as folder:
            source,clone=self.fixture(Path(folder).resolve(),{'one.bin':p1,'two.bin':p2})
            cached=source/'.git/lfs/objects'/one[:2]/one[2:4]/one;cached.parent.mkdir(parents=True);cached.write_bytes(first)
            with self.assertRaisesRegex(ValueError,'unavailable in the local cache'):
                isolation._materialize_lfs(SimpleNamespace(repo=source),clone)
            self.assertEqual((clone/'one.bin').read_bytes(),p1)
            self.assertEqual((clone/'two.bin').read_bytes(),p2)

    def test_partial_inventory_allows_only_independent_explicit_paths(self):
        content=b'synthetic missing asset';oid=sha256(content).hexdigest()
        pointer=(f'version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(content)}\n').encode()
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source,clone=self.fixture(root,{'asset.bin':pointer,'plain.txt':b'independent\n'})
            session=root/'session';journal=session/'journal';journal.mkdir(parents=True)
            flag=session/'local/agpk-experiments/session-partial-lfs.json';flag.parent.mkdir(parents=True)
            flag.write_text(json.dumps({'version':1,'project':'demo','mode':'synthetic-partial-lfs'}))
            inventory=isolation._materialize_lfs(SimpleNamespace(repo=source),clone,allow_partial=True)
            self.assertEqual([item['path'] for item in inventory['missing']],['asset.bin'])
            state=readiness.record(journal,'demo',clone,inventory)
            self.assertEqual(state['status'],'partial');self.assertEqual(state['missing'][0]['oid'],oid)
            readiness.require_scope(journal,'demo',clone,['plain.txt'])
            target={'repo':bootstrap.supervisor._path(journal),'project':'demo',
                    'checkout':bootstrap.supervisor._path(clone),'product':'counter'}
            with patch.object(bootstrap.supervisor,'enabled',return_value=True), \
                 patch.object(bootstrap.supervisor,'protected_targets',return_value=[target]), \
                 patch.object(bootstrap.supervisor,'matching_checkout',return_value=target):
                self.assertIn('independent',bootstrap.execute(journal,'demo','chat',['read',str(clone/'plain.txt'),1,10]))
                with self.assertRaisesRegex(ValueError,'asset.bin'):
                    bootstrap.execute(journal,'demo','chat',['read',str(clone/'asset.bin'),1,10])
            with self.assertRaisesRegex(ValueError,'asset.bin'):
                readiness.require_scope(journal,'demo',clone,['asset.bin'])
            with self.assertRaisesRegex(ValueError,'asset.bin'):
                readiness.require_scope(journal,'demo',clone,[],unknown_dependencies=True)
            (clone/'asset.bin').write_bytes(content)
            readiness.require_scope(journal,'demo',clone,['asset.bin'])
            self.assertEqual(readiness.status(journal,'demo',clone)['status'],'ready')

    def test_tampered_inventory_cannot_hide_missing_pointer(self):
        data=b'unavailable';oid=sha256(data).hexdigest()
        pointer=(f'version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(data)}\n').encode()
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source,clone=self.fixture(root,{'asset.bin':pointer,'plain.txt':b'ok'})
            journal=root/'session/journal';journal.mkdir(parents=True)
            flag=journal.parent/'local/agpk-experiments/session-partial-lfs.json';flag.parent.mkdir(parents=True)
            flag.write_text(json.dumps({'version':1,'project':'demo','mode':'synthetic-partial-lfs'}))
            inv=isolation._materialize_lfs(SimpleNamespace(repo=source),clone,allow_partial=True)
            readiness.record(journal,'demo',clone,inv)
            marker=flag.parent/'lfs-readiness.json';value=json.loads(marker.read_bytes());value['pointers']=[]
            marker.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError,'differs from the exact committed tree'):
                readiness.require_scope(journal,'demo',clone,['plain.txt'])

    def test_partial_mode_recognizes_crlf_pointer_without_blocking_another_file(self):
        data=b'crlf unavailable';oid=sha256(data).hexdigest()
        pointer=(f'version https://git-lfs.github.com/spec/v1\r\noid sha256:{oid}\r\nsize {len(data)}\r\n').encode()
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source,clone=self.fixture(root,{'asset.bin':pointer,'plain.txt':b'ok'})
            journal=root/'session/journal';journal.mkdir(parents=True)
            flag=journal.parent/'local/agpk-experiments/session-partial-lfs.json';flag.parent.mkdir(parents=True)
            flag.write_text(json.dumps({'version':1,'project':'demo','mode':'synthetic-partial-lfs'}))
            inv=isolation._materialize_lfs(SimpleNamespace(repo=source),clone,allow_partial=True)
            self.assertEqual([x['path'] for x in inv['missing']],['asset.bin'])
            readiness.record(journal,'demo',clone,inv)
            readiness.require_scope(journal,'demo',clone,['plain.txt'])
            with self.assertRaisesRegex(ValueError,'asset.bin'):
                readiness.require_scope(journal,'demo',clone,['asset.bin'])

    def test_partial_crlf_pointer_with_lfs_attributes_keeps_checkout_clean(self):
        data=b'crlf missing asset';oid=sha256(data).hexdigest()
        pointer=(f'version https://git-lfs.github.com/spec/v1\r\noid sha256:{oid}\r\nsize {len(data)}\r\n').encode()
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'source';clone=root/'clone';source.mkdir()
            env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
            env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_ALLOW_PROTOCOL='file',
                       GIT_TERMINAL_PROMPT='0',GIT_LFS_SKIP_SMUDGE='1')
            def git(cwd,*args):
                return subprocess.run(['git','-C',str(cwd),*args],env=env,check=True,capture_output=True,timeout=60)
            git(source,'init','-q');git(source,'config','user.name','Fixture');git(source,'config','user.email','fixture@example.invalid')
            (source/'.gitattributes').write_text('*.bin filter=lfs diff=lfs merge=lfs -text\n')
            (source/'asset.bin').write_bytes(pointer)
            git(source,'-c','filter.lfs.clean=cat','-c','filter.lfs.process=','-c','filter.lfs.required=false','add','--all')
            git(source,'commit','-qm','fixture')
            subprocess.run(['git','clone','-q','--single-branch','--no-tags',source.as_uri(),str(clone)],
                           env=env,check=True,capture_output=True,timeout=60)
            inventory=isolation._materialize_lfs(SimpleNamespace(repo=source),clone,allow_partial=True)
            self.assertEqual([item['path'] for item in inventory['missing']],['asset.bin'])
            self.assertEqual((clone/'asset.bin').read_bytes(),pointer)
            self.assertEqual(git(clone,'status','--porcelain').stdout,b'')

    def test_missing_local_cache_refuses_pointer_and_existing_cache_materializes(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'source';empty=root/'no-cache';clone=root/'clone'
            source.mkdir();empty.mkdir()
            env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
            env.update(GIT_ALLOW_PROTOCOL='file',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_NOSYSTEM='1',GIT_LFS_SKIP_SMUDGE='1')
            def run(*args):
                return subprocess.run(list(map(str,args)),env=env,check=True,capture_output=True,timeout=60)
            run('git','-C',source,'init','-q');run('git','-C',source,'config','user.name','LFS fixture')
            run('git','-C',source,'config','user.email','fixture@example.invalid');run('git','-C',source,'lfs','install','--local')
            (source/'.gitattributes').write_text('*.bin filter=lfs diff=lfs merge=lfs -text\n',encoding='utf8')
            payload=b'synthetic-local-lfs-asset\n'*80;(source/'asset.bin').write_bytes(payload)
            run('git','-C',source,'add','.gitattributes','asset.bin');run('git','-C',source,'commit','-qm','Synthetic asset')
            run('git','-C',empty,'init','-q')
            run('git','clone','-q','--no-hardlinks',source,clone)
            self.assertTrue((clone/'asset.bin').read_bytes().startswith(b'version https://git-lfs.github.com/spec/v1\n'))
            with self.assertRaisesRegex(ValueError,'unavailable in the local cache'):
                isolation._materialize_lfs(SimpleNamespace(repo=empty),clone)
            isolation._materialize_lfs(SimpleNamespace(repo=source),clone)
            self.assertEqual((clone/'asset.bin').read_bytes(),payload)
            head=run('git','-C',clone,'rev-parse','HEAD').stdout.decode().strip()
            self.assertTrue(isolation._complete_git(clone,head))
            self.assertEqual(run('git','-C',clone,'write-tree').stdout,
                             run('git','-C',clone,'rev-parse','HEAD^{tree}').stdout)


if __name__=='__main__':unittest.main()

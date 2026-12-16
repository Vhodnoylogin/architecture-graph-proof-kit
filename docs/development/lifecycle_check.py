"""Local lifecycle qualification, with real task leases and disposable Git repositories."""
import os
import sys
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch
import tempfile

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'infrastructure/admin/tools/tests'),str(ROOT/'infrastructure/deploy/tools')]
import test_workspace_lifecycle as fixtures
from workspace_layout import Layout, git, digest, write, read
from workspace_operations import operate, register_external, review
from workspace_policy import effective, rules
from workspace_media import expiration, product_copy
from workspace_storage import stamp
from workspace_task import Task


class Lifecycle(unittest.TestCase):
    publish=fixtures.WorkspaceTest.publish
    start=fixtures.WorkspaceTest.start

    def setUp(self):
        fixtures.WorkspaceTest.setUp(self)
        self.layout.manifest['paths']['operations']='Run/external'
        self.layout.manifest['destinations']={'media':{'app':['pictures']}}
        self.layout=Layout(self.layout.manifest,self.layout.machine)
        self.paths=self.layout.deploy()
        self.task=Task(self.layout,'alpha','s')
        self.journal=self.paths['journal']
        self.policy=self.journal/'projects/demo/knowledge/lifecycle.json'
        write(self.journal/'architecture-lock.json',dict(version=1,kind='architecture',
              sourceCommit='a'*40,sha256='b'*64))
        self.configure()
        self.f=self.paths['operations']/'before'
        self.f.write_bytes(b'base')

    def configure(self,mode='git'):
        write(self.policy,dict(version=1,project='demo',api=1,rules=dict(
            cleanup=['operation-backup','temporary','dump'],review={'temporary':'end','dump':'release'},
            products={'app':dict(media=mode,successors=2)})))
        self.layout.machine['acceptedPolicy']=digest(self.policy)
        git(self.journal,'add','.')
        git(self.journal,'commit','-m','policy')
        self.publish()

    def reserve(self):
        self.start()
        files={'before':sha256(b'edit').hexdigest(),'new':sha256(b'new').hexdigest()}
        spec=dict(files=files,purpose='restore settings')
        p=operate(self.task,'reserve','change',**spec)
        op=operate(self.task,'reserve','change',apply=True,preview=p['preview'],**spec)
        self.f.write_bytes(b'edit')
        self.f.with_name('new').write_bytes(b'new')
        return self.paths['recovery']/op['backup']/sha256(b'base').hexdigest()

    def restore(self):
        p=operate(self.task,'restore','change')
        return operate(self.task,'restore','change',apply=True,preview=p['preview'])

    def test_recover_failed_run(self):
        backup=self.reserve()
        self.restore()
        self.assertEqual(self.f.read_bytes(),b'base')
        self.assertFalse(self.f.with_name('new').exists())
        self.assertTrue(backup.is_file())
        receipt=self.task.end(self.results,apply=True)
        self.assertFalse(backup.exists())
        self.assertEqual(self.task.end(apply=True),receipt)

    def test_success_alone_insufficient(self):
        self.reserve()
        with self.assertRaisesRegex(ValueError,'Verify restored'):
            self.task.end(self.results,apply=True)

    def test_foreign_write(self):
        backup=self.reserve()
        self.f.write_bytes(b'foreign')
        with self.assertRaisesRegex(ValueError,'Foreign'):
            self.restore()
        self.assertEqual(backup.read_bytes(),b'base')

    def test_corrupt_backup(self):
        self.reserve().write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError,'damaged'):
            self.restore()

    def test_interruption(self):
        self.reserve()
        with patch('workspace_operations.create',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.restore()
        self.restore()
        self.assertEqual(self.f.read_bytes(),b'base')

    def test_concurrent_claim(self):
        self.reserve()
        other=Task(self.layout,'other','s2')
        self.start(other)
        with self.assertRaisesRegex(ValueError,'owns'):
            operate(other,'reserve','second',files={'before':None},purpose='race')

    def test_changed_preview(self):
        self.reserve()
        p=operate(self.task,'restore','change')
        self.f.unlink()
        self.f.write_bytes(b'edit')
        with self.assertRaisesRegex(ValueError,'preview'):
            operate(self.task,'restore','change',apply=True,preview=p['preview'])

    def ingest(self,category='temporary',consumers=None):
        self.start()
        files={'before':{'role':'app','purpose':'check','class':category,'recipe':'generate',
                         'hold':False,'consumers':consumers or [],'diagnosis':'hang',
                         'inputs':'fixture','example':'replay'}}
        p=register_external(self.task,files)
        register_external(self.task,files,apply=True,preview=p['preview'])

    def test_replacement_after_planning(self):
        from workspace_operations import release,plan_release
        self.ingest()
        state=self.task.load()
        state['cleanup']=dict(backups=plan_release(self.task,state,{}))
        self.f.write_bytes(b'foreign')
        with self.assertRaisesRegex(ValueError,'changed'):
            release(self.task,state)
        self.assertEqual(self.f.read_bytes(),b'foreign')

    def test_changed_approval(self):
        from workspace_operations import release,plan_release
        self.reserve()
        self.restore()
        state=self.task.load()
        state['cleanup']=dict(backups=plan_release(self.task,state,{}))
        self.layout.machine['acceptedPolicy']='0'*64
        with self.assertRaisesRegex(ValueError,'policy'):
            release(self.task,state)

    def test_import_only(self):
        self.ingest()
        self.task.end(self.results,apply=True)
        self.assertFalse(self.f.exists())

    def test_database_retained(self):
        self.ingest('database')
        self.task.end(self.results,apply=True)
        self.assertTrue(self.f.exists())

    def test_moved_import_never_inherits_delete_right(self):
        self.ingest('dump')
        self.task.end(self.results,apply=True)
        self.f.rename(self.f.with_name('renamed'))
        row=review(self.layout,'release')['objects'][0]
        self.assertEqual(row['reason'],'moved')
        self.assertEqual(row['foundAt'],'renamed')

    def test_missing_import(self):
        self.ingest('dump')
        self.task.end(self.results,apply=True)
        self.f.unlink()
        self.assertEqual(review(self.layout,'release')['objects'][0]['reason'],'missing')

    def test_live_consumer(self):
        self.ingest('dump',['open-defect'])
        self.task.end(self.results,apply=True)
        self.assertEqual(review(self.layout,'release')['logicalBytes'],0)

    def test_release_event(self):
        self.ingest('dump')
        self.task.end(self.results,apply=True)
        self.assertTrue(self.f.exists())
        p=review(self.layout,'release')
        self.assertEqual(p['logicalBytes'],4)
        review(self.layout,'release',apply=True,preview=p['preview'])
        self.assertFalse(self.f.exists())

    def test_no_retroactive_cleanup(self):
        self.ingest('dump')
        self.task.end(self.results,apply=True)
        self.configure('private')
        self.assertEqual(review(self.layout,'release')['logicalBytes'],0)

    def test_migration_backup_retained(self):
        self.ingest('migration-backup')
        self.task.end(self.results,apply=True)
        self.assertTrue(self.f.exists())

    def test_policy_scope(self):
        original=effective(self.layout)
        second=self.dir/'second'
        git(self.dir,'clone','--no-local',str(self.journal),str(second))
        other=Layout(dict(self.layout.manifest,project='other',paths=dict(self.layout.manifest['paths'],journal='second')),
                     dict(self.layout.machine,acceptedPolicy=None))
        git(second,'switch','-c','projects/other')
        self.assertEqual(effective(other)['roles']['app']['values']['successors'],3)
        self.assertEqual(original,effective(self.layout))

    def test_retire(self):
        pool=fixtures.WorkspaceTest.managed(self)
        a=Task(self.layout,'first','a')
        lease=a.start(['app'],'isolate',worktree='app')['checkout']
        with self.assertRaises(ValueError):
            pool.retire(lease['id'])
        a.end(self.results,apply=True)
        token=pool.retire(lease['id'])['preview']
        pool.retire(lease['id'],apply=True,preview=token)
        self.assertFalse(Path(lease['path']).exists())

    def test_object_consumers(self):
        from workspace_objects import objects
        def run(action,**kw):
            p=objects(self.layout,action,**kw)
            return objects(self.layout,action,apply=True,preview=p['preview'],**kw)
        oid=run('retain',consumer='queue',name='before')['sha256']
        run('retain',consumer='job',name='before')
        run('copy',name='edit',sha256=oid)
        self.f.with_name('edit').write_bytes(b'changed')
        run('release',consumer='job',sha256=oid)
        with self.assertRaisesRegex(ValueError,'referenced'):
            run('collect',sha256=oid)
        run('release',consumer='queue',sha256=oid)
        self.assertEqual(run('collect',sha256=oid)['phase'],'removed')

    def test_escalation(self):
        with self.assertRaises(ValueError):
            rules({'cleanup':['database']},['app'])

    def test_publication_boundary(self):
        uses=[dict(task='t',sha256='h',category='media',products=['app'],releases={'app':'1'})]
        rows=[dict(status='published',release=x,evidence='log') for x in ['1','2','3']]
        rows[1]['prerelease']=True
        policy=dict(publications=dict(app=rows),reviewed={'t':{'h':'released'}})
        roles=effective(self.layout)['roles']
        self.assertEqual(expiration(uses,policy,3,roles),'current-or-unknown-release')
        rows[1]['prerelease']=False
        self.assertEqual(expiration(uses,policy,3,roles),'expired')

    def media(self,lfs):
        repo=self.paths['app']
        path=repo/'pictures/screen.png'
        path.parent.mkdir()
        path.write_bytes(b'content')
        if lfs:
            self.configure('git-lfs')
            git(repo,'lfs','install','--local','--skip-repo')
            (repo/'.gitattributes').write_bytes(b'*.png filter=lfs -text\n')
        git(repo,'add','.')
        git(repo,'commit','-m','picture')
        self.publish()
        self.start()
        item=dict(product='app',rights='own-public',private=False,path='pictures/screen.png',releases={'app':'1'})
        return product_copy(self.layout,self.task.load(),item,stamp(path))

    def test_git(self):
        self.assertEqual(self.media(False)['storage'],'git')

    def test_lfs(self):
        self.assertEqual(self.media(True)['storage'],'git-lfs')


if __name__=='__main__':
    unittest.main(verbosity=2)

"""Exercise the public lifecycle on disposable, non-domain projects."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import shutil
from collections import namedtuple
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0,str(TOOLS))
import chat_activity
from federated_graph_store import Store
from host_resources import Snapshot, Capacity
import resource_manager as rm
from workspace_layout import Layout, digest, git, identity, read, write
from workspace_storage import cache_lease, release_view, trim_cache
from workspace_task import Task
from workspace_monitor import report


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,AGPK_HOST_STATE=str(self.dir/'host')))
        self.layout = Layout(dict(project='demo',version=1,products=['app'],cacheBytes=2,
            paths=dict(journal='Book',app='Code',tmp='Run/temp',state='Run/state',cache='Run/cache',
                       recovery='Run/backup',graph='Run/view',tools='Tools')),
            dict(root=str(self.dir),version=1,checks={},entrypoints=['client']))
        self.paths = self.layout.deploy()
        for r,branch in [('journal','projects/demo'),('app','develop')]:
            repo = self.paths[r]
            repo.mkdir()
            git(repo,'init','-b',branch)
            git(repo,'config','user.name','Test')
            git(repo,'config','user.email','test@example.invalid')
            git(repo,'config','core.hooksPath',str(repo/'.git/hooks'))
            (repo/'f').write_bytes(b'base')
            git(repo,'add','f')
            git(repo,'commit','-m','base')
        path = self.paths['tools']/'client'
        path.write_bytes(b'v1')
        self.layout.machine['checks']['client'] = dict(role='tools',file='client',sha256=digest(path))
        self.store = Store(self.paths['graph'],'demo')
        self.results = dict(journal='@journal/result',products={'app':'feature'})
        self.task = Task(self.layout,'alpha','s')
        self.publish()

    def publish(self, **extra):
        full = dict(nodes=[dict(id='feature',kind='feature',payload={'title':'A'})],
            edges=[dict(source_id='feature',relation='belongs-to',target_id='app')],
            sources=dict(products=[dict(id='app',commit=git(self.paths['app'],'rev-parse','HEAD'))]),
            journalGraph=dict(nodes=[dict(id='@journal/result',kind='evidence',sourceStatus='verified')],
                edges=[dict(source_id='@journal/result',target_id='app',relation='references')]),**extra)
        current = self.store.put(dict(project='demo',version=1,graph=full,
            journalCommit=git(self.paths['journal'],'rev-parse','HEAD')))
        self.store.switch(current,self.store.current(),self.paths['journal'])
        return current

    def start(self,task=None):
        return Path((task or self.task).start(['app'],'inspect')['workspace'])

    def output(self):
        f = self.start()/'temporary.bin'
        f.write_bytes(b'123')
        self.task.register(f.name,'build','test','compile')
        return f

    def test_readback_and_repeat(self):
        f = self.output()
        self.assertEqual(self.task.end(self.results)['logicalBytes'],3)
        self.assertTrue(f.exists())
        result = self.task.end(self.results,apply=True)
        self.assertFalse(f.parent.exists())
        self.assertEqual(result,self.task.end(apply=True))
        self.assertEqual(self.task.load()['phase'],'done')

    def test_cross_session_and_unclassified(self):
        root = self.start()
        (root/'new').write_text('only copy')
        with self.assertRaises(ValueError):
            Task(self.layout,'alpha','other').end(self.results,apply=True)
        self.assertEqual(self.task.end(self.results,apply=True)['retained'],['new'])
        self.assertTrue((root/'new').exists())
        self.assertIn('unclassified',[r['code'] for r in report(self.layout,'s')])
        self.assertNotIn('unclassified',[r['code'] for r in report(self.layout,'other')])

    def test_replaced_or_linked(self):
        f = self.output()
        link = self.dir/'other'
        os.link(f,link)
        with self.assertRaises(ValueError):
            self.task.end(self.results,apply=True)
        link.unlink()
        f.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.task.end(self.results,apply=True)
        self.assertTrue(f.exists())

    def test_directory_escape(self):
        f = self.output()
        folder = self.dir/'other'
        folder.mkdir()
        link = f.parent/'redirect'
        if os.name=='nt':
            import _winapi
            _winapi.CreateJunction(str(folder),str(link))
        else:
            link.symlink_to(folder,target_is_directory=True)
        with self.assertRaises(ValueError):
            self.task.end(self.results,apply=True)
        self.assertTrue(folder.is_dir())

    def test_preserve_draft_and_missing_checkout(self):
        f = self.output()
        (self.paths['app']/'f').write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'draft'):
            self.task.end(self.results,apply=True)
        self.paths['app'].rename(self.dir/'lost')
        with self.assertRaises((OSError,subprocess.SubprocessError,ValueError)):
            self.task.end(self.results,apply=True)
        self.assertTrue(f.exists())

    def test_recover_after_removal(self):
        f = self.output()
        original = self.task.save
        def fail(t):
            if t['removed']:
                raise OSError('interrupted')
            original(t)
        with patch.object(self.task,'save',fail), self.assertRaises(OSError):
            self.task.end(self.results,apply=True)
        self.assertFalse(f.exists())
        self.assertEqual(self.task.end(apply=True)['uncertain'],[f.name])

    def test_stale_cleanup_after_disruption(self):
        f = self.output()
        with patch('workspace_task.discard',side_effect=OSError), self.assertRaises(OSError):
            self.task.end(self.results,apply=True)
        self.publish(other=True)
        with self.assertRaisesRegex(ValueError,'Refresh'):
            self.task.end(apply=True)
        self.assertTrue(f.exists())
        self.task.recheck()
        self.assertEqual(self.task.end(apply=True)['task'],'alpha')
        self.assertFalse(f.exists())

    def test_activation_retires_only_legacy_observation(self):
        import cycle_supervisor as monitor
        with monitor.database() as db:
            db.executemany('INSERT OR REPLACE INTO state VALUES (?, ?)', [
                ('pid',str(os.getpid())),('protocol','5')])
        self.layout.activate()
        self.assertTrue(monitor.stop_requested())
        monitor.begin_explicit_watch()
        self.layout.activate()
        self.assertFalse(monitor.stop_requested())

    def test_route_uses_a_matching_activation(self):
        from workspace_layout import active
        self.layout.activate()
        registry = self.dir/'host/workspaces/demo.json'
        old = read(registry)
        write(registry,dict(old,root=str(self.dir/'notmine')))
        with self.assertRaisesRegex(ValueError,'Inconsistent'):
            active('demo')
        write(registry,dict(old,pins={}))
        with self.assertRaisesRegex(ValueError,'receipt'):
            active('demo')
        write(registry,old)
        self.assertEqual(active('demo').paths,self.paths)

    def test_new_journal_has_its_own_graph(self):
        import project_module
        project = self.paths['journal']/'projects/demo'
        project_module.lay_journal(project,detached=True)
        path = project/'index/journal-graph.json'
        from workspace_layout import read
        graph = read(path)
        root, = graph['nodes']
        self.assertEqual(root['id'],'demo')
        self.assertEqual(root['source']['sha256'],digest(project/root['source']['path']))
        graph['nodes'].append(dict(id='nonempty'))
        write(path,graph)
        project_module.lay_journal(project,detached=True)
        self.assertEqual(read(path),graph)

    def test_unreadable_foreign_record_does_not_hide_own_task(self):
        from workspace_monitor import observe_work,brief
        self.layout.activate()
        folder = self.paths['state']/'tasks'
        folder.mkdir(exist_ok=True)
        (folder/'bad.json').write_bytes(b'{')
        self.start()
        self.assertIn('alpha',brief(self.layout,'s'))
        self.assertNotIn('alpha',brief(self.layout,'unrelated'))
        self.assertIsNone(observe_work(self.paths['journal'],'demo','codex',dict(session_id='s')))
        self.assertIn('inventory-unavailable',[r['code'] for r in report(self.layout)])
        self.assertNotIn('inventory-unavailable',[r['code'] for r in report(self.layout,'s')])

    def test_advisory_scoped_to_owner(self):
        import workspace
        from workspace_monitor import observe_work
        self.layout.activate()
        repo = self.paths['journal']
        payload = dict(session_id='s',turn_id='first',tool_use_id='call')
        chat_activity.observe(repo,'demo','codex',payload,'prompt')
        chat_activity.observe(repo,'demo','codex',payload,'work')
        self.assertIn('start',observe_work(repo,'demo','codex',payload))
        self.start()
        with patch.dict(os.environ,CODEX_THREAD_ID='s',CODEX_TOOL_CALL_ID='call',CODEX_TURN_ID='first'):
            workspace.notify(self.task,'s','start',None,{})
        self.assertIsNone(observe_work(repo,'demo','codex',payload))
        self.assertIn('start',observe_work(repo,'demo','codex',dict(payload,session_id='other')))
        row = chat_activity.report(repo,'demo',client='codex',data=payload)['turns'][0]
        self.assertIn('workspace-start-not-observed',row['findings'])
        self.assertEqual([x['event'] for x in row['workspace']],['work-without-start','start'])
        self.assertEqual(row['contexts'][0]['product'],'app')

    def managed(self):
        self.layout.manifest['paths']['worktrees']='Run/checkouts'
        self.layout.manifest['worktreeLimit']=1
        self.layout=Layout(self.layout.manifest,self.layout.machine)
        self.layout.deploy()
        from workspace_pool import Pool
        return Pool(self.layout,'app')

    def test_checkout_lifecycle(self):
        pool = self.managed()
        a,b = Task(self.layout,'first','a'),Task(self.layout,'second','b')
        t = a.start(['app'],'isolate',worktree='app')
        root = Path(t['checkout']['path'])
        self.assertTrue(root.exists())
        self.assertEqual(b.start(['app'],'wait',worktree='app')['checkout']['state'],'waiting')
        from workspace import task_command
        queued = task_command(b,'resume',{},None)
        self.assertEqual(queued['status'],'starting')
        self.assertIn('resume',queued['repair'])
        (root/'draft').write_bytes(b'unsaved')
        with self.assertRaisesRegex(ValueError,'uncommitted'):
            a.end(self.results,apply=True)
        self.assertEqual((root/'draft').read_bytes(),b'unsaved')
        (root/'draft').unlink()
        result=a.end(apply=True)
        self.assertEqual(result['returned']['state'],'idle')
        successor=b.resume()
        self.assertEqual(successor['checkout']['id'],t['checkout']['id'])
        self.assertEqual(a.end(apply=True),result)
        self.assertEqual(pool.release(t,t['checkout']['id'])['state'],'idle')
        self.assertEqual(pool.report()['held'],1)
        b.end(self.results,apply=True)
        self.assertEqual(pool.report()['idle'],1)

    def test_detached_slot_follows_descendants_and_preserves_late_drafts(self):
        pool = self.managed()
        repo = self.paths['app']
        def task(i):
            return dict(context=dict(contexts=dict(app=dict(commit=git(repo,'rev-parse','HEAD')))),
                        objective='test revision',id=str(i),instance=str(i),owner='client-'+str(i))
        a = task(1)
        first = pool.acquire(a)
        dest = Path(first['path'])
        pool.release(a,first['id'])
        (repo/'feature').write_bytes(b'first')
        git(repo,'add','feature')
        git(repo,'commit','-m','next')
        b = task(2)
        second = pool.acquire(b)
        self.assertEqual(second['id'],first['id'])
        self.assertEqual(second['previousBase'],first['base'])
        self.assertEqual((dest/'feature').read_bytes(),b'first')
        pool.release(b,second['id'])
        (dest/'feature').write_bytes(b'late draft')
        (repo/'feature').write_bytes(b'second')
        git(repo,'commit','-am','next')
        self.assertEqual(pool.acquire(task(3))['state'],'waiting')
        self.assertEqual((dest/'feature').read_bytes(),b'late draft')
        self.assertEqual(pool.report()['recovery'],1)

    def test_resume_before_and_after_detached_switch(self):
        pool = self.managed()
        repo = self.paths['app']
        def task(i):
            return dict(context=dict(contexts=dict(app=dict(commit=git(repo,'rev-parse','HEAD')))),
                        objective='test interruption',id=str(i),instance=str(i),owner='client-'+str(i))
        a = task(1)
        first = pool.acquire(a)
        pool.release(a,first['id'])
        for i in (2,3):
            git(repo,'commit','--allow-empty','-m','advance')
            active = task(i)
            def interrupt(path,*args):
                if args[0]=='switch':
                    if i==3:
                        git(path,*args)
                    raise RuntimeError('interrupted')
                return git(path,*args)
            with patch('workspace_pool.git',side_effect=interrupt):
                with self.assertRaisesRegex(RuntimeError,'interrupted'):
                    pool.acquire(active)
            self.assertEqual(pool.report()['recovery'],1)
            held = pool.acquire(active)
            self.assertEqual(held['id'],first['id'])
            self.assertEqual(held['state'],'held')
            pool.release(active,held['id'])

    def test_checkout_unique_commit(self):
        pool = self.managed()
        t = Task(self.layout,'first','a').start(['app'],'test',worktree='app')
        root = Path(t['checkout']['path'])
        git(root,'commit','--allow-empty','-m','independent')
        unique = git(root,'rev-parse','HEAD')
        with self.assertRaisesRegex(ValueError,'changed-head'):
            pool.release(t,t['checkout']['id'])
        self.assertEqual(git(root,'rev-parse','HEAD'),unique)
        self.assertEqual(pool.report()['held'],1)

    def test_checkout_parallel_and_fifty_handoffs(self):
        pool = self.managed()
        t = dict(context=dict(contexts=dict(app=dict(commit=git(self.paths['app'],'rev-parse','HEAD')))),
                 objective='verification')
        def task(i):
            return dict(t,id=str(i),instance=str(i),owner='client-'+str(i))
        with ThreadPoolExecutor(4) as workers:
            results=list(workers.map(lambda i:pool.acquire(task(i)),range(4)))
        first, = [r for r in results if r['state']=='held']
        self.assertEqual([r['state'] for r in results].count('waiting'),3)
        saved=task(int(first['instance']))
        self.assertEqual(pool.acquire(saved),first)
        with self.assertRaises(ValueError):
            pool.release(task(99),first['id'])
        pool.release(saved,first['id'])
        for i in range(4,54):
            lease=pool.acquire(task(i))
            self.assertEqual(lease['id'],first['id'])
            pool.release(task(i),lease['id'])
        self.assertEqual(pool.report()['managed'],1)
        self.assertEqual(pool.report()['registered'],2)

    def test_agent_doctor_does_not_claim_inference(self):
        import workspace_review as w
        from unittest.mock import Mock
        cli = Mock()
        cli.doctor_report.return_value={'roles':{}}
        with patch.object(w,'profiles',return_value=(cli,None,None)):
            status = w.doctor(self.layout)
            self.assertFalse(status['inference'])
            cli.run.assert_not_called()

    def test_review_recovery_and_changed_artifact(self):
        import workspace_review as w
        from unittest.mock import Mock
        self.start()
        request = dict(id='unit',product='app',baseline=git(self.paths['app'],'rev-parse','HEAD'))
        cli = Mock()
        def run(args):
            folder = args.runs/'unit'/'first'
            write(folder/'diagnostic.json',{'detail':'offline'})
            write(folder/'receipt.json',dict(id='first',product='app',baseline=request['baseline'],
                  taskSha256=digest(args.task),status='blocked',stages={'lean':dict(status='not-run')},
                  artifacts={'diagnostic.json':digest(folder/'diagnostic.json')}))
        cli.run.side_effect=run
        with patch.object(w,'profiles',return_value=(cli,None,None)):
            first=w.review(self.task,request)
            self.assertEqual(first['status'],'blocked')
            self.assertEqual(first,w.review(self.task,request))
            self.assertFalse(first['acceptance'])
            cli.run.assert_called_once()
            self.assertIn('local-review-incomplete',[x['code'] for x in report(self.layout,'s')])
            next(self.paths['recovery'].rglob('diagnostic.json')).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                w.review(self.task,request)
            cli.run.assert_called_once()

    def test_workspace_critic_retry_uses_own_pinned_attempt_and_rolls_back_setup_errors(self):
        from unittest.mock import Mock
        import workspace_review as w
        self.start()
        cli=Mock()
        request=dict(id='trial',product='app',baseline=git(self.paths['app'],'rev-parse','HEAD'))
        def run(args):
            if hasattr(args,'retry_critic'):
                self.assertEqual(args.retry_critic.name,'receipt.json')
                self.assertEqual(args.receipt_sha256,digest(args.retry_critic))
                raise ValueError('runtime unavailable')
            folder=args.runs/'trial'/'original'
            write(folder/'receipt.json',dict(id='original',product='app',baseline=request['baseline'],
                taskSha256=digest(args.task),status='blocked',artifacts={},
                stages={n:dict(status='blocked' if n=='critic' else 'completed')
                        for n in ('researcher','lean','developer','critic')}))
        cli.run.side_effect=run
        with patch.object(w,'profiles',return_value=(cli,None,None)):
            with self.assertRaisesRegex(ValueError,'No retained'):
                w.review(self.task,request,retry='critic')
            first=w.review(self.task,request)
            self.assertIn('critic',first['repair'])
            self.assertTrue(any('critic' in row['repair'] for row in report(self.layout,'s')))
            with self.assertRaisesRegex(ValueError,'boolean'):
                w.review(self.task,request,retry='false')
            with self.assertRaisesRegex(ValueError,'runtime unavailable'):
                w.review(self.task,request,retry='critic')
            self.assertEqual(w.review(self.task,request),first)
            self.assertEqual(cli.run.call_count,2)
            self.assertEqual(self.task.load()['previousReviews'][0]['status'],'unavailable')
            with self.assertRaisesRegex(ValueError,'No retained'):
                w.review(self.task,dict(request,objective='new task'),retry='critic')
            self.assertEqual(cli.run.call_count,2)

    def test_review_resumes_failed_critic_once_and_keeps_original_evidence(self):
        import workspace_review as w
        import importlib
        import json
        from test_local_agents import CaptureTests
        cli=importlib.import_module('local-agents')
        recipe=cli.read_object(cli.RECIPE_FILE)
        runner=CaptureTests()
        runner.recipe=recipe
        calls=[]
        self.start()
        request=dict(version=1,id='critic-test',product='app',baseline=git(self.paths['app'],'rev-parse','HEAD'),
                     objective='Add a file',inputs=['f'],allowedChanges=['app.py'],graphScope={'app':'product'},
                     lean=dict(version=recipe['lean']['version'],target='True',negativeTarget='False'))
        def infer(role,**kwargs):
            calls.append(role)
            if role=='critic' and calls.count(role)==1:
                raise TimeoutError('unavailable critic')
            result,metadata=runner.infer(role)
            return dict(output=json.dumps(result),provenance=metadata)
        profiles={role:dict(binding=role,effort='default',maxTokens=200,timeoutSeconds=20)
                  for role in recipe['roles']}
        with (patch.object(w,'profiles',return_value=(cli,None,None)),
              patch.object(cli,'bindings',return_value=(recipe,dict(lean=dict(path='lean',sha256='d'*64)),profiles)),
              patch.object(cli,'checked_file',return_value=Path('lean')),
              patch('agent_lean.verify',side_effect=lambda _,policy,term,folder:runner.verify(term,policy,folder)) as lean,
              patch('agent_runtime.infer',side_effect=infer)):
            first=w.review(self.task,request)
            self.assertEqual(first['status'],'blocked')
            retry=w.review(self.task,request,retry='critic')
            self.assertEqual(retry['status'],'pending-review')
            self.assertFalse(retry['acceptance'])
            self.assertEqual(retry['criticRetry']['receiptSha256'],first['receipt'])
            self.assertEqual(first,self.task.load()['previousReviews'][0])
            self.assertEqual(retry,w.review(self.task,request))
            with self.assertRaisesRegex(ValueError,'stopped at the critic'):
                w.review(self.task,request,retry='critic')
            self.assertEqual(calls,['researcher','developer','critic','critic'])
            lean.assert_called_once()
            self.assertIn('primary-review-needed',[row['code'] for row in report(self.layout,'s')])

    def test_busy_checkpoint_waits_without_replaying_the_body(self):
        from workspace_checkpoint import writer
        from threading import Event
        entered = Event()
        calls = []
        def save():
            entered.set()
            with writer('demo',timeout=5):
                calls.append('second')
                raise BlockingIOError('body interrupted')
        with ThreadPoolExecutor(1) as workers:
            with writer('demo'):
                future = workers.submit(save)
                self.assertTrue(entered.wait(2))
                with self.assertRaisesRegex(BlockingIOError,'Repeat the same request'):
                    with writer('demo',timeout=0):
                        self.fail('foreign lease')
                self.assertEqual(calls,[])
            with self.assertRaisesRegex(BlockingIOError,'body interrupted'):
                future.result()
        self.assertEqual(calls,['second'])

    def test_two_tasks(self):
        other = Task(self.layout,'beta','other')
        with ThreadPoolExecutor(2) as pool:
            roots = list(pool.map(self.start,[self.task,other]))
        self.assertNotEqual(*roots)
        self.task.end(self.results,apply=True)
        self.assertTrue(roots[1].is_dir())

    def test_native_process(self):
        root = self.start()
        self.assertEqual(self.task.execute([sys.executable,'-c',
            "import tempfile,pathlib;pathlib.Path('here').write_text(tempfile.gettempdir())"],disk_bytes=4096),0)
        self.assertEqual(Path((root/'here').read_text()),root)
        self.assertEqual(self.task.load()['processes'][0]['code'],0)

    def test_disk_queue(self):
        q = rm.Queue()
        host = Snapshot(Capacity(8,8),Capacity(4096,4096),{}, {})
        t = [q.submit('test',rm.Resources(disk_bytes=n,disk_path=str(self.dir)),'demo') for n in (70,70,200)]
        with patch('resource_manager.shutil.disk_usage',return_value=namedtuple('Disk','total used free')(100,0,100)):
            self.assertEqual(q.admit(t[0],host),'running')
            self.assertEqual(q.admit(t[1],host),'queued')
            self.assertEqual(q.admit(t[2],host),'rejected')
            q.finish(t[0],'succeeded')
            self.assertEqual(q.admit(t[1],host),'running')
            q.finish(t[1],'succeeded')

    def test_kernel_cache_leases(self):
        with cache_lease(self.layout):
            with cache_lease(self.layout):
                with self.assertRaises(BlockingIOError), cache_lease(self.layout,exclusive=True):
                    self.fail('eviction started during a read')
        with cache_lease(self.layout,exclusive=True):
            with self.assertRaises(BlockingIOError), cache_lease(self.layout):
                self.fail('reader entered during eviction')
        with cache_lease(self.layout):
            pass

    def test_batch_interruption(self):
        from workspace_storage import discard
        root = self.start()
        group = root/'objects'
        group.mkdir()
        for name in ('one','two','three'):
            (group/name).write_bytes(name.encode())
        self.task.register('objects','build','sample','build again')
        count = 0
        def fail(*args):
            nonlocal count
            count += 1
            if count==2:
                raise OSError('stopped')
            discard(*args)
        with patch('workspace_task.discard',side_effect=fail), self.assertRaises(OSError):
            self.task.end(self.results,apply=True)
        self.assertEqual(len(self.task.load()['batch']),3)
        self.task.recheck()
        receipt = self.task.end(apply=True)
        self.assertEqual(len(receipt['uncertain']),1)
        self.assertEqual(len(receipt['removed']),2)
        self.assertFalse(set(receipt['removed']) & set(receipt['uncertain']))
        self.assertFalse(group.exists())

    def test_cache_references_allow_other_evictions(self):
        root = self.paths['cache']
        self.publish(attachment='storage/first.bin')
        for name in ['first.bin','next.bin']:
            (root/name).write_bytes(name.encode())
            trim_cache(self.layout,dict(path=name,owner='s',task='alpha',recipe='rebuild'),
                       apply=True,protected=['first.bin','next.bin'])
        self.assertEqual(trim_cache(self.layout,apply=True)['selected'],['next.bin'])
        self.assertTrue((root/'first.bin').exists())

    def test_cache_reader(self):
        path = self.paths['cache']/'x'
        path.write_bytes(b'123')
        item = dict(path='x',owner='s',task='alpha',recipe='compile')
        trim_cache(self.layout,item)
        self.assertFalse((self.paths['state']/'cache.json').exists())
        trim_cache(self.layout,item,apply=True,protected=['x'])
        with cache_lease(self.layout), self.assertRaises(BlockingIOError):
            trim_cache(self.layout,apply=True)
        trim_cache(self.layout,apply=True,protected=['x'])
        self.assertTrue(path.exists())
        trim_cache(self.layout,apply=True)
        self.assertFalse(path.exists())

    def test_activation_cannot_overtake_start_or_ignore_lost_route(self):
        from workspace_storage import route_lease
        from resource_manager import host_state
        self.layout.activate()
        with route_lease('demo'):
            with self.assertRaises(BlockingIOError):
                self.layout.activate()
            self.start()
        with route_lease('demo',exclusive=True):
            with self.assertRaises(BlockingIOError):
                self.task.resume()
        (host_state()/'workspaces/demo.json').unlink()
        with self.assertRaisesRegex(ValueError,'Missing host route'):
            self.task.resume()
        self.layout.activate()
        self.assertEqual(self.task.resume()['phase'],'active')

    def test_stale_client(self):
        self.layout.activate()
        (self.paths['tools']/'client').write_bytes(b'v2')
        with self.assertRaisesRegex(ValueError,'stale'):
            self.layout.activate()

    def test_stale_session_cannot_rebind_origin(self):
        import workspace
        self.layout.activate()
        (self.paths['tools']/'client').write_bytes(b'v2')
        for op in ('transport','promote'):
            with patch.object(workspace,'Layout',return_value=self.layout), patch.object(workspace,'read',return_value={}):
                with self.assertRaisesRegex(ValueError,'binding changed'):
                    workspace.command([op,'--manifest','manifest','--machine','machine','--apply'])

    def test_grouped_history_keeps_individual_verdicts(self):
        from workspace_storage import grouped_history
        rows = [dict(release=str(i),facts=[dict(id='issue',conclusion='result',origin='source',
                versions=[i],requirements=[],dependencies=[],limits=[],sha256='a'*64,status='unknown',
                availability='deleted' if i==0 else 'available',detail='extra')]) for i in range(5)]
        projection = grouped_history(rows)
        group, = projection['groups']
        self.assertTrue(group['recheck'])
        self.assertEqual([r['release'] for r in group['history']],['0','1'])
        self.assertNotIn('status',group)
        self.assertEqual([len(r['facts']) for r in projection['releases']],[0,0,1,1,1])
        self.assertEqual(group['history'][0]['fact']['status'],'unknown')
        self.assertIn('detail',rows[0]['facts'][0])
        rows[-1]['facts'][0]['openIssue'] = True
        self.assertEqual(grouped_history(rows)['groups'],[])

    def test_temporary_inventory_identifies_groups_without_claiming_unknowns(self):
        from workspace_inventory import inventory
        from workspace import command
        self.layout.activate()
        root=self.start()
        report=command(['--project','demo','--session','s','temporary'])
        self.assertEqual(report['tasks'][0]['path'],str(root))
        (root/'build').mkdir()
        (root/'build'/'object').write_bytes(b'abc')
        self.task.register('build','temporary','translation','build')
        (root/'unique').write_bytes(b'draft')
        self.assertEqual(inventory(self.layout,'other',apply=True)['tasks'],[])
        row,=inventory(self.layout,'s',apply=True)['tasks']
        self.assertEqual(row['unclassified'],['unique'])
        self.assertEqual(row['groups'][0]['bytes'],3)
        self.assertEqual(row['action'],'retained')
        self.assertEqual((root/'unique').read_bytes(),b'draft')
        self.assertTrue((root/'build'/'object').exists())

    def test_project_inventory_never_takes_active_or_unclaimed_work(self):
        from workspace import command
        from workspace_inventory import inventory
        self.layout.activate()
        root=self.start()
        (root/'private.log').write_bytes(b'abc')
        self.task.register('private.log','temporary','sensitive','secret command',hold=True)
        unowned=self.paths['tmp']/'legacy'
        unowned.mkdir()
        (unowned/'important').write_bytes(b'only copy')
        args=['--project','demo','--session','maintainer','--all-sessions','--apply','temporary']
        result=command(args)
        self.assertEqual(result['unowned'],[str(unowned)])
        row,=result['tasks']
        self.assertEqual(row['action'],'retained')
        self.assertEqual(row['registeredBytes'],3)
        for private in ['secret command','private.log','sensitive','inspect']:
            self.assertNotIn(private,str(result))
        self.assertTrue((root/'private.log').exists())
        self.assertTrue((unowned/'important').exists())
        with self.assertRaises(ValueError):
            Task(self.layout,'alpha','maintainer').register('private.log','temporary','unapproved','x')
        self.assertEqual(inventory(self.layout,'maintainer',apply=True)['tasks'],[])

    def test_owner_resume_invalidates_a_pending_project_preview(self):
        from workspace_task import cleanup_digest
        self.layout.activate()
        f=self.output()
        t=self.task.load()
        self.task.save(t,defer=True)
        old=t['cleanupRequested']
        self.assertEqual(old,cleanup_digest(t))
        self.task.resume()
        self.assertNotIn('cleanupRequested',self.task.load())
        other=Task(self.layout,'alpha','another')
        with self.assertRaisesRegex(ValueError,'changed'):
            other.end(apply=True,maintenance=True,project_request=old)
        self.assertTrue(f.exists())
        self.task.save(t,defer=True)
        self.task.register(f.name,'temporary','new use','rebuild')
        self.assertNotIn('cleanupRequested',self.task.load())
        self.assertTrue(f.exists())

    def test_media_retention_shared_release_and_diagnostic(self):
        from workspace_media import expiration
        media=dict(category='media',products=['app','lib'],releases={'app':'a','lib':'1'},sha256='sha',task='a')
        dump=dict(category='diagnostic',sha256='sha',task='b',created=10)
        policy=dict(releases=dict(app=['a','b','c','d'],lib=['1','2','3']),reviewed={'a':{'sha':'released'}})
        def state():
            return expiration([media,dump],policy,3)
        self.assertEqual(state(),'current-or-unknown-release')
        policy['releases']['lib'].append('4')
        self.assertEqual(state(),'review-or-hold')
        policy['reviewed']['b']={'sha':'released'}
        self.assertEqual(state(),'expired')
        self.assertEqual(expiration([],policy,3),'unindexed')

    def test_media_is_separate_and_verified(self):
        from workspace_media import preserve,location
        self.layout.manifest['paths']['media']='Run/temp/media'
        with self.assertRaises(ValueError):
            Layout(self.layout.manifest,self.layout.machine)
        self.layout.manifest['paths']['media']='Media'
        self.layout=Layout(self.layout.manifest,self.layout.machine)
        self.layout.deploy()
        self.task=Task(self.layout,'alpha','s')
        root=self.start()
        for name in ('one.png','two.png'):
            (root/name).write_bytes(b'picture')
            self.task.register(name,'media','screen')
        rows=preserve(self.task,self.task.load(),[{'from':n} for n in ('one.png','two.png')])
        oid=rows['one.png']['sha256']
        self.assertEqual(rows['two.png']['sha256'],oid)
        dest=location(self.layout,oid)
        self.assertEqual(list(dest.parent.iterdir()),[dest])
        dest.write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'mismatch'):
            preserve(self.task,self.task.load(),[{'from':'one.png'}])
        self.assertEqual((root/'one.png').read_bytes(),b'picture')

    def test_history(self):
        entry = dict(id='a',status='unknown',availability='missing',sha256='b'*64,
            origin='old',conclusion='pending',versions=['1'],requirements=[],dependencies=[],limits=[],detail='x')
        releases = [dict(release=str(i),facts=[entry,dict(entry,id="b",activeProof=True)]) for i in range(5)]
        view = release_view(releases)
        self.assertEqual([v['facts'][0]['folded'] for v in view],[True,True,False,False,False])
        self.assertFalse(view[0]['facts'][1]['folded'])
        self.assertTrue(view[0]['facts'][0]['recheck'])
        self.assertEqual(view[0]['facts'][0]['status'],'unknown')

    def test_hook_header_is_not_enough(self):
        repo = self.paths['app']
        nested = repo/'.git/hooks/pre-commit.d'
        nested.mkdir()
        (nested/'test').write_bytes(b'one')
        before = identity(repo)
        (nested/'test').write_bytes(b'two')
        self.assertNotEqual(identity(repo)['hookHashes'],before['hookHashes'])

    def test_transport_rechecks_both_refs_and_restores_previous_origin(self):
        import workspace_transport as wt
        from contextlib import nullcontext
        from unittest.mock import Mock
        repo = self.paths['journal']
        origin = self.dir/'next.git'
        origin.mkdir()
        git(repo,'remote','add','origin',origin.as_uri())
        anchor = git(repo,'rev-parse','HEAD')
        ref = 'refs/dolt/projects/demo'
        refs = {'refs/heads/projects/demo':anchor,ref:'b'*40}
        old = 'git+'+(self.dir/'previous.git').as_uri()
        desired = 'git+'+origin.as_uri()
        remote = [old]
        def run(*args):
            if args[:2]==('remote','remove'):
                remote[0]=None
            elif args[:2]==('remote','add'):
                remote[0]=args[-1]
        fake = Mock(origin=origin.as_uri(),direct=True,local=self.paths['state'])
        fake.native.assert_clean=Mock()
        fake.native.transport_ref=ref
        fake.native.head.return_value=fake.point_at.return_value='d'*32
        fake.pending.exists.return_value=fake.native_pending.exists.return_value=False
        fake.native._run.side_effect=run
        fake.native.configure_remote.side_effect=lambda url:remote.__setitem__(0,'git+'+url)
        def remote_table(values):
            return Mock(stdout=''.join(f'{v}\t{k}\n' for k,v in values.items()))
        with patch.object(wt,'ProjectStore',return_value=fake), patch.object(wt,'_probe',return_value=refs), \
             patch.object(wt,'_current',side_effect=lambda native:remote[0]), \
             patch.object(wt,'journal_transport',return_value='file'), patch.object(wt,'restrict_transport'), \
             patch.object(wt,'journal_git_environment',return_value=nullcontext()):
            for name in refs:
                fake.git.side_effect=[Mock(returncode=0),remote_table(refs),remote_table({**refs,name:'0'*40})]
                with self.assertRaisesRegex(ValueError,'Remote advanced'):
                    wt.reconcile(repo,'demo',apply=True,anchor=anchor)
                self.assertEqual(remote[0],old)
            fake.git.side_effect=[Mock(returncode=0),remote_table(refs),remote_table(refs)]
            self.assertTrue(wt.reconcile(repo,'demo',apply=True,anchor=anchor)['matches'])
            self.assertEqual(remote[0],desired)

    def test_relocate_and_rollback(self):
        previous = self.layout.activate()
        other = self.dir/'other'
        other.mkdir()
        for name in ('Book','Code','Tools','Run'):
            shutil.copytree(self.dir/name,other/name)
        candidate = Layout(self.layout.manifest,dict(self.layout.machine,root=str(other)))
        for role in candidate.repos:
            git(candidate.paths[role],'config','core.hooksPath',str(candidate.paths[role]/'.git/hooks'))
        (self.paths['journal']/'draft').write_bytes(b'uncommitted')
        with self.assertRaisesRegex(ValueError,'Previous root'):
            candidate.activate(previous)
        (self.paths['journal']/'draft').unlink()
        after = candidate.activate(previous)
        with self.assertRaisesRegex(ValueError,'Stale workspace'):
            self.start()
        self.assertEqual(self.layout.activate(after),previous)
        candidate.machine['entrypoints'].append('previous')
        with self.assertRaisesRegex(ValueError,'entrypoint'):
            candidate.activate(previous)

    def test_checkpoint_cannot_claim_unrelated_revision_after_crash(self):
        from workspace_checkpoint import _verify_child
        repo = self.paths['app']
        base = git(repo,'rev-parse','HEAD')
        (repo/'f').write_bytes(b'saved')
        git(repo,'commit','-am','checkpoint')
        saved = git(repo,'rev-parse','HEAD')
        _verify_child(repo,base,saved,{'f':b'saved'})
        with self.assertRaisesRegex(ValueError,'intent'):
            _verify_child(repo,base,saved,{'f':b'other'})
        (repo/'g').write_bytes(b'unrelated')
        git(repo,'add','g')
        git(repo,'commit','-m','another change')
        head = git(repo,'rev-parse','HEAD')
        with self.assertRaisesRegex(ValueError,'intervening'):
            _verify_child(repo,base,head,{'f':b'saved','g':b'unrelated'})
        with self.assertRaisesRegex(ValueError,'intent'):
            _verify_child(repo,saved,head,{'f':b'saved'})

    def test_resume_checkpoint_on_real_git_and_federation(self):
        self._checkpoint_recovery(False)

    def test_project_cleanup_requires_exact_report_and_unchanged_group(self):
        self._checkpoint_recovery(True)

    def _checkpoint_recovery(self, deferred):
        import workspace_checkpoint as cp
        import federated_graph_sources as sources
        from federated_graph import build
        app, book = self.paths['app'], self.paths['journal']
        self.layout.manifest['destinations'] = {'test':{'app':['tests']}}
        git(app,'remote','add','origin','https://example.org/test/app')
        for repo in (app,book):
            git(repo,'config','core.autocrlf','false')
        write(app/sources.SNAPSHOT, dict(version=1,product='app',nodes=[
            dict(id='feature',kind='feature',payload=dict(title='A',state='implemented'))],
            edges=[dict(source_id='feature',target_id='app',relation='belongs-to')]))
        git(app,'add','--all')
        git(app,'commit','-m','graph')
        project = book/'projects/demo'
        write(project/sources.MANIFEST,dict(project='demo',version=1,products=[
            dict(id='app',commit=git(app,'rev-parse','HEAD'),mode='snapshot')]))
        write(project/'index/journal-graph.json',dict(project='demo',version=1,
            nodes=[dict(id='demo',kind='project',title='Demo',
                        source=dict(path='AI.md',sha256='1'*64))],edges=[]))
        git(book,'add','--all')
        git(book,'commit','-m','journal')
        self.publish()
        self.layout.activate()
        f = self.start()/'test.txt'
        f.write_bytes(b'unique test')
        self.task.register(f.name,'test','regression')
        if deferred:
            scratch=f.parent/'trace.bin'
            scratch.write_bytes(b'rebuildable')
            self.task.register(scratch.name,'temporary','private purpose','private recipe',hold=True)
        raw = dict(features={'app':'feature'},summary='Test coverage added',
                   files=[{'role':'app','from':'test.txt','to':'tests/example.txt'}])
        original = cp._checkpoint
        def save(task,role,updates,base):
            if role=='journal':
                cp._apply(book,updates)
                if not git(book,'status','--porcelain'):return git(book,'rev-parse','HEAD')
                git(book,'add','--all')
                git(book,'commit','-m','local fixture')
                return git(book,'rev-parse','HEAD')
            return original(task,role,updates,base)
        with self.assertRaisesRegex(ValueError,'feature'):
            self.task.end(dict(raw,features={'app':'bad'}),apply=True)
        self.assertNotIn('request',self.task.load())
        with patch.object(cp,'_checkpoint',side_effect=save), patch.object(sources,'_journal_snapshot',
                return_value=('0'*32,{'app':dict(id='app',kind='product',
                payload=dict(title='App',repository='https://example.org/test/app'))},[])):
            with patch('federated_graph.build',side_effect=OSError), self.assertRaises(OSError):
                self.task.end(raw,apply=True)
            saved = git(app,'rev-parse','HEAD')
            self.assertTrue(f.exists())
            result = self.task.end(raw,apply=True)
            if deferred:
                from workspace_inventory import inventory
                self.assertEqual(result['retained'],['trace.bin'])
                def inspect(apply=False):
                    return inventory(self.layout,'operator',project=True,apply=apply)['tasks'][0]
                self.assertEqual(inspect()['action'],'eligible')
                self.assertTrue(scratch.exists())
                t=self.task.load()
                changed=dict(t,savedJournal=git(book,'rev-parse','HEAD^'))
                self.task.save(changed,defer=True)
                self.assertEqual(inspect(True)['action'],'retained')
                self.assertTrue(scratch.exists())
                self.task.save(t,defer=True)
                scratch.write_bytes(b'late draft')
                self.assertEqual(inspect(True)['reason'],'changed-files')
                self.assertEqual(scratch.read_bytes(),b'late draft')
                self.task.register(scratch.name,'temporary','reviewed','recreate',hold=True)
                self.assertEqual(inspect(True)['action'],'retained')
                self.task.end(apply=True)
                row=inspect(True)
                self.assertEqual(row['action'],'finished')
                self.assertFalse(scratch.exists())
                self.assertNotIn('private',str(row))
                result=self.task.end(apply=True)
                self.assertEqual(result['maintenance']['scope'],'project')
                self.assertEqual(inventory(self.layout,'operator',project=True,apply=True)['tasks'],[])
            self.assertEqual(git(app,'rev-parse','HEAD'),saved)
            self.assertFalse(f.exists())
            self.assertEqual((app/'tests/example.txt').read_bytes(),b'unique test')
            self.assertIn('journal',result['results'])

    def test_lease_and_stale_client_session(self):
        from workspace_layout import session_issue
        self.layout.activate()
        self.assertIn('Stale journal',session_issue(self.paths['app'],'demo'))
        self.assertIsNone(session_issue(self.paths['journal'],'demo'))
        self.start()
        self.task.resource('reader','cache')
        with self.assertRaisesRegex(ValueError,'resources'):
            self.task.end(self.results,apply=True)
        self.task.resource('reader','cache',release=True)
        self.assertEqual(self.task.end(self.results,apply=True)['task'],'alpha')

    def test_unknown_orphan_survives(self):
        root = self.paths['tmp']/'unknown'
        root.mkdir()
        (root/'x').write_text('keep')
        self.assertIn('orphan-workspace',[r['code'] for r in report(self.layout)])
        self.assertEqual((root/'x').read_text(),'keep')

    def test_proof_protects_indirect_evidence(self):
        def fact(id,deps,proof=False):
            return dict(id=id,status='unknown',availability='missing',sha256='a'*64,origin='r1',
                        conclusion='limited',versions=['1'],requirements=[],dependencies=deps,
                        limits=[],detail='pinned',activeProof=proof)
        old = dict(release='old',facts=[fact('a',[]),fact('b',['a'])])
        new = dict(release='new',facts=[fact('c',['b'],True)])
        facts = release_view([old,new],1)[0]['facts']
        self.assertCountEqual([(f['id'], f['folded']) for f in facts], [('a', False), ('b', False)])

    def test_stale_prepared_index_does_not_overwrite_other_writer(self):
        from workspace_checkpoint import _apply
        repo = self.paths['journal']
        base = git(repo,'rev-parse','HEAD')
        (repo/'f').write_bytes(b'other')
        git(repo,'commit','-am','other')
        with self.assertRaisesRegex(ValueError,'current revision'):
            _apply(repo,{'f':b'mine'},base)
        self.assertEqual((repo/'f').read_bytes(),b'other')

    def test_foreign_report_does_not_block(self):
        self.output()
        foreign = self.paths['journal']/'draft'
        foreign.write_bytes(b'unrelated')
        self.assertEqual(self.task.end(self.results,apply=True)['task'],'alpha')
        self.assertEqual(foreign.read_bytes(),b'unrelated')

    def test_selected_store(self):
        from federated_graph import local_store
        self.layout.activate()
        current = local_store(self.paths['journal'],'demo')
        self.assertEqual(current.current(),self.store.current())

    def test_cache_interrupt_persists_intent(self):
        path = self.paths['cache']/'item'
        path.write_bytes(b'abc')
        trim_cache(self.layout,dict(path='item',task='a',owner='b',recipe='regenerate'),apply=True,protected=['item'])
        with patch('workspace_storage.discard',side_effect=OSError), self.assertRaises(OSError):
            trim_cache(self.layout,apply=True)
        self.assertEqual(read(self.paths['state']/'cache-intent.json')['phase'],'cleaning')
        trim_cache(self.layout,apply=True)
        self.assertFalse(path.exists())
        self.assertEqual(read(self.paths['state']/'cache-intent.json')['phase'],'done')

    def test_cache_endpoint_respects_registered_reader(self):
        self.start()
        self.task.resource('shared','cache')
        with self.assertRaises(BlockingIOError):
            trim_cache(self.layout,apply=True)

    def test_unrelated_missing_product_is_scoped(self):
        self.layout.manifest['products'].append('other')
        self.layout.repos.append('other')
        self.layout.paths['other'] = self.dir/'other'
        root = self.start()
        self.assertTrue(root.exists())
        self.task.end(self.results,apply=True)
        self.assertFalse(root.exists())

    def test_no_unbounded_nested_disk_admission(self):
        request = rm.Resources(disk_path=str(self.dir),disk_bytes=123)
        with patch.object(rm,'snapshot',return_value=Snapshot(Capacity(2,2),Capacity(4096,4096),{},{})), \
             patch.object(rm.time,'monotonic',side_effect=[0,61]), self.assertRaises(rm.ResourceUnavailable):
            with rm.acquire('child',request):
                self.fail('admission expired')
        self.assertFalse(any(t['state']=='queued' for t in rm.tickets()))

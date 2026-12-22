"""Recoverable task transitions. Metadata and receipts live outside temporary roots."""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

import chat_activity
from federated_graph import local_store
from host_resources import process_identity
from resource_manager import Resources, run, singleton
from workspace_layout import child, digest, direct, git, key, read, write
from workspace_storage import CATEGORIES, TRANSIENT, cache_lease, discard, folder_id, scan, stamp


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def scope(layout, products):
    journal = layout.paths['journal']
    store = local_store(journal,layout.project,layout.paths.get('graph'))
    gen,serial = store.refresh_token()
    if not gen:
        raise ValueError('Refresh the journal graph to obtain task context')
    snapshot = store.get(gen)
    head = git(journal,'rev-parse','HEAD')
    if snapshot['journalCommit'] != head:
        raise ValueError('Refresh the graph after saving the journal')
    full = snapshot['graph']
    nodes = {n['id']:n for n in full['nodes']}
    contexts = {}
    for product in products:
        if product not in layout.manifest['products']:
            raise ValueError('Select enrolled product or empty list for journal work')
        pin = next((item['commit'] for item in full['sources']['products'] if item['id']==product),None)
        if not pin:
            raise ValueError('Connect the product to the journal graph first: '+product)
        if git(layout.paths[product],'rev-parse','HEAD') != pin:
            raise ValueError('Reconcile product graph source pin')
        contexts[product] = dict(commit=pin,**chat_activity._overview(snapshot,nodes,product,''))
        if 'journalGraph' in full:
            from journal_assignment import progress
            assignments = progress(full['journalGraph'],product)
            contexts[product]['assignments'] = [{k:x[k] for k in ('id','ready','assessment','testAssignments','testing','testDesign','revisedBy','previousIntervals','revisionIssue') if k in x}
                                                for x in assignments if not x['allRecorded']]
    if not products:
        contexts['journal'] = chat_activity._journal_context(snapshot,gen,layout.project)
    dolt = None
    if (journal/'projects'/layout.project/'index/dolt-head.json').exists():
        from dolt_project import ProjectStore
        database = ProjectStore(journal,layout.project)
        database.require_checkpoint()
        dolt = database.point_at(head)
        if not dolt or database.native.head() != dolt:
            raise ValueError('Reconcile journal and Dolt checkpoints')
        if not database.direct:
            raise ValueError('Expected a pinned native graph')
    context = dict(generation=gen,serial=serial,journal=head,dolt=dolt,contexts=contexts)
    uncertain = sorted({i['source'] for i in full.get('journalGraph',{}).get('issues',[])
                        if i.get('code')=='interval-revision-mismatch'})
    if uncertain:
        context['intervalRevisionIssues'] = uncertain
    return context


def session_id(value):
    if not isinstance(value,str) or not value.strip():
        raise ValueError('Session required')
    return sha256(value.encode()).hexdigest()


def cleanup_digest(t):
    # Any mutation of the task after the end request invalidates the release.
    return fingerprint({k:v for k,v in t.items() if k not in ('updated','cleanupRequested')})


class Task:
    def __init__(self, layout, identifier, session):
        self.layout = layout
        self.id = key(identifier)
        self.owner = session_id(session)
        self.session = session
        self.path = child(layout.paths['state'],'tasks/'+self.id+'.json')

    def load(self):
        task = self._bound_record()
        if task['owner'] != self.owner:
            raise ValueError('Different task owner')
        return task

    def _bound_record(self):
        task = read(self.path)
        if (task['id'],task['project']) != (self.id,self.layout.project):
            raise ValueError('Different project or task')
        if task['binding'] != fingerprint([self.layout.manifest,self.layout.machine]):
            raise ValueError('Restore original machine binding or revalidate the task')
        if task.get('continuation') and (not task.get('directory') or task.get('priorInstance')==task['instance']):
            raise ValueError('Invalid successor')
        if task['instance'] != key(task['instance']) or len(task['instance']) != 32:
            raise ValueError('Invalid task instance')
        return task

    def root(self,t):
        root = child(self.layout.paths['tmp'],t['instance'])
        if folder_id(root) != t['directory'] or t.get('continuation') and str(root)!=t['workspace']:
            raise ValueError('Temporary root was replaced')
        return root

    @contextmanager
    def locked(self):
        from workspace_storage import route_lease
        with route_lease(self.layout.project), singleton('task-' + fingerprint(os.path.normcase(str(self.path)))):
            self.layout.require_current()
            yield

    def save(self,t,*,defer=False):
        t.pop('cleanupRequested',None)
        if defer:
            t['cleanupRequested']=cleanup_digest(t)
        t['updated'] = time.time()
        write(self.path,t)

    def start(self,products,objective,plan=None,worktree=None,*,continuation=None):
        if worktree is not None and not self.path.exists():
            limit = self.layout.manifest.get('worktreeLimit')
            if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
                raise ValueError('worktreeLimit must be a positive integer')
        if (not self.path.exists() and self.layout.machine.get('acceptedPolicy')
                and 'operations' in self.layout.paths):
            from workspace_operations import review
            retention = review(self.layout,'start')
            if any(row['reason']=='remove' for row in retention['objects']):
                review(self.layout,'start',apply=True,preview=retention['preview'])
        with self.locked():
            if continuation is not None and self.path.exists():
                raise ValueError('Successor already created. Resume normally')
            if self.path.exists():
                t = self.load()
                if (t['products'],t['objective'],t.get('worktreeRole')) != (products,objective,worktree):
                    raise ValueError('Task id already used for a different assignment')
                if t.get('cleanupRequested'):
                    self.save(t)
                if t['phase']=='starting':
                    return self._open(t,child(self.layout.paths['tmp'],t['instance']))
                return t
            prior = child(self.layout.paths['state'],'continuations/records/'+self.id+'.json')
            from resource_manager import host_state
            registry = direct(host_state()/'workspaces'/(self.layout.project+'.json'))
            seals = read(registry).get('continuations',{}) if registry.exists() else {}
            if prior.exists() or continuation is not None or self.id in seals:
                from workspace_upgrade import _continuations
                if (not continuation or self.session!=os.environ.get('CODEX_THREAD_ID')
                        or self.id not in seals or seals[self.id]['token']!=continuation
                        or _continuations(self.layout,archive=True)!=seals):
                    raise ValueError('Resume with the verified continuation in the current client')
                raw = direct(prior).read_bytes()
                if sha256(raw).hexdigest()!=seals[self.id]['record']:
                    raise ValueError('Changed task record')
                previous = json.loads(raw)
                products,objective = previous['products'],previous['objective']
                plan = worktree = None
                if previous['phase']=='starting':
                    worktree = previous['worktreeRole']
                    limit = self.layout.manifest.get('worktreeLimit')
                    if (not isinstance(worktree,str) or not worktree
                            or type(limit) is not int or limit<=0):
                        raise ValueError('worktreeLimit must be a positive integer')
            if not objective or not isinstance(products,list):
                raise ValueError('Supply objective and product list')
            if not set(products) <= set(self.layout.manifest['products']):
                raise ValueError('Select enrolled products')
            if worktree is not None and (worktree not in products or 'worktrees' not in self.layout.paths):
                raise ValueError('Select one managed product worktree')
            from workspace_checkpoint import writer
            with writer(self.layout.project):
                from task_journal import recover_before_start
                recover_before_start(self.layout)
                baseline = self.layout.audit(products)
                if baseline['issues']:
                    raise ValueError(baseline['issues'])
                initial = scope(self.layout,products)
            instance = uuid4().hex
            root = child(self.layout.paths['tmp'],instance)
            t = dict(version=1,id=self.id,instance=instance,project=self.layout.project,owner=self.owner,
                     objective=objective,products=products,worktreeRole=worktree,plan=plan,planNeeded=not bool(plan),
                     policy=self.layout.manifest.get('retention',{}),started=time.time(),phase='starting',
                     binding=fingerprint([self.layout.manifest,self.layout.machine]),baseline=baseline,
                     context=initial,groups={},processes=[],receipts=[],removed=[],resources={})
            from product_description import adoption
            enrolled = adoption(self.layout,t)
            if enrolled:
                t['descriptions']=enrolled
                t['requiredDescriptions']=list(enrolled)
                t['descriptionBases']={p:initial['contexts'][p]['commit'] for p in enrolled}
            if continuation is not None:
                root.mkdir(mode=0o700)
                identity = folder_id(root)
                if previous['phase']=='starting':
                    if (read(registry).get('continuations')!=seals
                            or _continuations(self.layout,archive=True)!=seals
                            or folder_id(root)!=identity
                            or any(root.iterdir())):
                        raise ValueError('Changed held request')
                    t.update(directory=identity,workspace=str(root),
                             continuation=seals[self.id],priorInstance=previous['instance'])
                    self.save(t)
                    return self._open(t,root)
                if (_continuations(self.layout,archive=True,destination=child(root,'prior'),resume=self.id)!=seals
                        or folder_id(root)!=identity):
                    raise ValueError('Changed task archive')
                t.update(phase='active',directory=identity,workspace=str(root),
                         continuation=seals[self.id],priorInstance=previous['instance'])
                from workspace_isolation import _extended
                t['groups']['prior'] = dict(category='recovery',purpose='Suspended work',
                                             recipe=None,hold=True,files=scan(_extended(root)))
                if read(registry).get('continuations')!=seals:
                    raise ValueError('Changed continuation route')
                self.save(t)
                return t
            self.save(t)
            return self._open(t,root)

    def _open(self,t,root):
        if not root.exists():
            root.mkdir(mode=0o700)
        if any(root.iterdir()):
            raise ValueError('Unexpected content in a new task directory')
        if t.get('worktreeRole'):
            from workspace_pool import Pool
            t['checkout'] = Pool(self.layout,t['worktreeRole']).acquire(t)
            if t['checkout']['state']=='waiting':
                self.save(t)
                return t
        t.update(phase='active',directory=folder_id(root),workspace=str(root))
        self.save(t)
        return t

    def resume(self, *,plan=None,continuation=None):
        if continuation is not None:
            if plan or not isinstance(continuation,str):
                raise ValueError('Revalidate plans separately after restoration')
            return self.start([],'',continuation=continuation)
        with self.locked():
            t = self.load()
            if t['phase']=='starting':
                if plan:
                    t.update(plan=plan,planNeeded=False)
                return self._open(t,child(self.layout.paths['tmp'],t['instance']))
            if t['phase']=='active':
                self.root(t)
                if t.pop('cleanupRequested',False):
                    self.save(t)
                if plan and not t.get('request'):
                    t['context'] = scope(self.layout,t['products'])
                if plan:
                    t.update(plan=plan,planNeeded=False)
                    self.save(t)
            return t

    def resource(self,name,role,*,release=False):
        lease = cache_lease(self.layout) if role == 'cache' and not release else nullcontext()
        with self.locked(), lease:
            t = self.load()
            if t['phase'] != 'active':
                raise ValueError('Use an active task')
            if release:
                t['resources'].pop(key(name),None)
            else:
                path = direct(self.layout.paths[role])
                t['resources'][key(name)] = dict(role=role,path=str(path),directory=folder_id(path))
            self.save(t)
            return t['resources']

    def register(self,name,category,purpose,recipe=None,expires=None,hold=False):
        with self.locked():
            t = self.load()
            if t['phase'] != 'active' or category not in CATEGORIES or not purpose:
                raise ValueError('Register a classified group on an active task')
            root = self.root(t)
            if expires is not None or type(hold)!=bool:
                raise ValueError('Use hold=true until explicit cleanup instead of an expiry date')
            if recipe is not None and (not isinstance(recipe,str) or not recipe.strip()):
                raise ValueError('Supply a reproducible recipe')
            src = child(root,name)
            members = scan(src) if src.is_dir() else {'':stamp(src)}
            files = {name+'/'+k if k else name:v for k,v in members.items()}
            if any(set(item['files']) & files.keys() for k,item in t['groups'].items() if k != name):
                raise ValueError('Overlapping artifact registration')
            t['groups'][name] = dict(category=category,purpose=purpose,recipe=recipe,
                                    hold=hold,files=files)
            self.save(t)
            return t['groups'][name]

    def execute(self,argv,**resources):
        with self.locked():
            t = self.load()
            if t['phase'] != 'active':
                raise ValueError('Resume the task before running commands')
            root = self.root(t)
            from workflow_client import enforce
            enforce(self.layout,self.session,dict(tool_name='Bash',cwd=str(root),tool_input=dict(command=argv)))
            env = dict(os.environ, TMP=str(root),TEMP=str(root),TMPDIR=str(root),
                       AGPK_TASK_ROOT=str(root),AGPK_CACHE=str(self.layout.paths['cache']))
            if t.get('checkout'):
                env['AGPK_WORKTREE'] = t['checkout']['path']
            request = Resources(**resources,disk_path=str(root))
            t['runner'] = [os.getpid(), process_identity(os.getpid())]
            self.save(t)
            try:
                def launched(lease,pid):
                    t['processes'].append(dict(pid=pid,start=process_identity(pid),ticket=lease.ticket))
                    self.save(t)
                with cache_lease(self.layout):
                    proc = run('workspace-task',argv,env=env,cwd=root,resources=request,
                               stdout=sys.stderr,
                               project_id=self.layout.project, on_launch=launched)
                t['processes'][-1]['code'] = proc.returncode
                return proc.returncode
            finally:
                t.pop('runner',None)
                self.save(t)

    def _check(self,t):
        if t.get('runner'):
            from resource_manager import Queue
            from contextlib import closing
            queue = Queue()
            queue.reconcile()
            with closing(queue.connect()) as db:
                if db.execute("SELECT 1 FROM queue WHERE owner_pid=? AND owner_identity=? AND "
                              "state IN ('running','draining','queued')", t['runner']).fetchone():
                    raise ValueError('Wait for the recorded worker lease before recovery')
        for proc in t['processes']:
            identity = process_identity(proc['pid'])
            if identity and (identity in ('?',proc['start']) or proc['start'] in ('?',None)):
                raise ValueError('Wait for registered process and release its resources')
        if t['resources']:
            raise ValueError('Release registered resources before cleanup')
        from federated_graph_sources import GitTree
        import json
        journal = self.layout.paths['journal']
        intents = child(self.layout.paths['state'],'transactions/'+t['instance'])
        if intents.exists():
            tree = GitTree(journal,git(journal,'rev-parse','HEAD'))
            for file in intents.glob('*.json'):
                receipt = tree.blob('projects/'+self.layout.project+'/knowledge/transactions/'+file.name,optional=True)
                from task_journal import withdrawal
                cancel = withdrawal(self,t,file.stem)
                if not receipt and cancel.exists() and read(cancel)['intent']==read(file):
                    continue
                if not receipt or json.loads(receipt)['intent']!=read(file):
                    raise ValueError('Resume pending transaction '+file.stem+' before ending the task')
        current = self.layout.audit(t['products'])
        if current['issues']:
            raise ValueError(current['issues'])
        for role in t['products']:
            if current['repos'][role]['changes']:
                raise ValueError('Save or isolate Git drafts for ' + role)
        journal = self.layout.paths['journal']
        for path in ('journal-graph.json','graph-sources.json','dolt-head.json'):
            name = 'projects/'+self.layout.project+'/index/'+path
            if git(journal,'status','--porcelain','--',name):
                raise ValueError('Preserve changed graph inputs and recheck after save')
        graph = scope(self.layout,t['products'])
        if graph['dolt']:
            from dolt_project import ProjectStore
            database = ProjectStore(journal,self.layout.project)
            # Empty task areas cannot contain a file referenced by an unpublished row.
            root = child(self.layout.paths['tmp'],t['instance'])
            if t.get('operations') or t.get('imports') or t.get('checkout') or t.get('groups') or (root.exists() and scan(root)):
                database.native.assert_clean()
            else:
                database.native._working_changes()  # still reject an unresolved merge
        current['repos'] = {k:current['repos'][k] for k in ['journal',*t['products']]}
        current['repos']['journal']['changes'] = []
        return dict(graph=graph,inventory=current)

    def _prepare(self,t,results,*,resume=False,maintenance=False):
        checked = self._check(t)
        from workflow_client import completion
        from product_description import gate
        descriptions = gate(self.layout,t)
        completion(self.layout,t)
        store = local_store(self.layout.paths['journal'],self.layout.project,self.layout.paths.get('graph'))
        full = store.get(checked['graph']['generation'])['graph']
        links = full['journalGraph']
        by_id = {n['id']:n for n in links['nodes']}
        native = {n['id']:n for n in full['nodes']}
        if t.get('verified') and t['verified']!=results:
            raise ValueError('Use the graph identities from this task checkpoint')
        if results.get('journal') not in by_id:
            raise ValueError('Run checkpoint or provide saved result identifiers')
        evidence = by_id[results['journal']]
        if evidence['sourceStatus'] != 'verified' or evidence['kind'] not in ('evidence','decision'):
            raise ValueError('Save the journal result and verify its source')
        pins = {}
        for product in t['products']:
            node = results['products'][product]
            if not any(e['source_id']==node and e['target_id']==product and e['relation']=='belongs-to'
                       for e in full['edges']) or node not in native:
                raise ValueError('Missing product graph result')
            if not any(e['source_id']==evidence['id'] and e['target_id'] in (product,node)
                       for e in links['edges']):
                raise ValueError('Missing project link to product')
            pins[product] = dict(node=node,commit=checked['graph']['contexts'][product]['commit'])
        root = self.root(t)
        files = scan(root)
        retained = sorted(set(files)-{k for g in t['groups'].values() for k in g['files']})
        removable = {}
        already = set(t['removed']) | set(t.get('uncertain',[])) | set(t.get('batch',[]))
        from workspace_storage import reference_index, referenced
        references = reference_index(full)
        for group in t['groups'].values():
            for name,expected in group['files'].items():
                if resume and (name in already or name == t.get('intent')) and name not in files:
                    removable[name] = expected
                    continue
                if files.get(name) != expected:
                    raise ValueError('Changed artifact needs classification: ' + name)
                copy = t.get('preserved',{}).get(name)
                if copy and copy['role']=='media':
                    from workspace_media import location
                    if stamp(location(self.layout,copy['sha256']))[-1]!=expected[-1]:
                        raise ValueError('Central copy changed')
                    removable[name] = expected
                elif copy and copy.get('storage') in ('git','git-lfs'):
                    from workspace_media import verify_media
                    repo=self.layout.paths[copy['role']]
                    verify_media(repo,copy,git(repo,'rev-parse','HEAD'))
                    removable[name]=expected
                elif copy:
                    from workspace_checkpoint import _blob
                    repo = self.layout.paths[copy['role']]
                    raw = _blob(repo,copy['path'])
                    if (raw is None or sha256(raw).hexdigest()!=expected[-1] or
                            child(repo,copy['path']).read_bytes()!=raw):
                        raise ValueError('Persistent copy changed')
                    removable[name] = expected
                elif (group['category'] in TRANSIENT and group['recipe'] and
                    not referenced(references,root,name,expected[-1]) and
                    (maintenance or resume or not (group.get('hold') or group.get('expires')))):
                    removable[name] = expected
                else:
                    retained.append(name)
        from workspace_operations import plan_release
        backups = plan_release(self,t,full)
        return dict(descriptions=descriptions,guard=fingerprint(checked),results=results,products=pins,graph=checked['graph'],backups=backups,
                    workflow={p:e['status'] for p,e in t.get('workflowEntry',{}).items()},
                    evidence=evidence,retained=retained,remove=removable,files=files,
                    logicalBytes=sum(v[4] for v in removable.values()),
                    allocatedBytes=sum(v[5] for v in removable.values()) if all(
                        v[5] is not None for v in removable.values()) else None)

    def recheck(self):
        with self.locked():
            t = self.load()
            if t['phase']!='cleaning':
                raise ValueError('Only interrupted cleanup needs recheck')
            old = t['cleanup']
            plan = self._prepare(t,old['results'],resume=True)
            if plan['retained'] or plan['remove'] != old['remove'] or plan['evidence']!=old['evidence']:
                raise ValueError('Keep unverified data and inspect the new references')
            t.setdefault('priorGuards',[]).append(old['guard'])
            t['cleanup']=plan
            self.save(t)
            return plan

    def _verify_deferred(self,t,plan):
        from federated_graph_sources import GitTree
        if t['phase']!='active' or t.get('cleanupRequested')!=cleanup_digest(t):
            raise ValueError('Obtain a fresh end request from the task owner')
        key = 'task-'+t['instance']
        source = plan['evidence']['source']
        name = 'knowledge/task-results/'+key+'.json'
        if t['verified']['journal']!='@journal/'+key or source['path']!=name:
            raise ValueError('Task report identity mismatch')
        repo = self.layout.paths['journal']
        tree = GitTree(repo,t['savedJournal'])
        tree.run('merge-base','--is-ancestor',t['savedJournal'],plan['graph']['journal'])
        report = tree.blob('projects/'+self.layout.project+'/'+name)
        if sha256(report).hexdigest()!=source['sha256'] or json.loads(report)['task']!=self.id:
            raise ValueError('Original task report no longer matches the graph')

    def end(self,results=None,*,apply=False,maintenance=False,project_request=None):
        from workspace_checkpoint import _record_result,writer
        if project_request is not None and (not maintenance or results is not None):
            raise ValueError('Project maintenance cannot submit a result')
        if results and 'summary' in results and not apply:
            return dict(pending='checkpoint',assigned=results.get('files',[]),deletions=[])
        # Keep the graph stable across the transition from publication to
        # cleanup. A concurrent journal writer waits before reading its base.
        with self.locked(), writer(self.layout.project):
            t = self.load() if project_request is None else self._bound_record()
            if project_request is not None and (not isinstance(project_request,str)
                    or project_request!=t.get('cleanupRequested') or project_request!=cleanup_digest(t)):
                raise ValueError('Deferred request changed. Inspect again')
            if results and 'summary' in results:
                if t['phase']=='active':
                    _record_result(self,results)
                    t = self.load()
                results = None
            if t['phase']=='done':
                return t['receipt']
            if maintenance and (not t.get('cleanupRequested') or t['phase']!='active'):
                raise ValueError('Wait for an explicit end request')
            if t['phase']=='starting':
                raise ValueError('Repeat start to recover the task directory')
            if t['phase']=='active':
                plan = self._prepare(t,results or t.get('verified',{}),maintenance=maintenance)
                if maintenance:
                    self._verify_deferred(t,plan)
                if apply and not maintenance and plan['retained'] and t.get('verified'):
                    self.save(t,defer=True)
                if not apply or plan['retained']:
                    return plan
                if maintenance:
                    t['maintenance']=dict(request=t['cleanupRequested'],operator=self.owner,
                                          scope='project' if project_request else 'session')
                t.update(phase='cleaning',cleanup=plan)
                self.save(t)
            if not apply:
                return t['cleanup']
            from save_lock import SaveLock
            store = local_store(self.layout.paths['journal'],self.layout.project,self.layout.paths.get('graph'))
            with SaveLock(store.root/'publication.lock', report=False):
                return self._clean(t)

    def _clean(self,t):
        plan = t['cleanup']
        root = child(self.layout.paths['tmp'],t['instance'])
        before = shutil.disk_usage(root.parent).free
        if fingerprint(self._check(t)) != plan['guard']:
            raise ValueError('Refresh task evidence with recheck before resuming cleanup')
        if t.get('operations') or t.get('imports'):
            from workspace_operations import release
            release(self,t)
        if t.get('checkout') and 'returned' not in t:
            from workspace_pool import Pool
            returned = Pool(self.layout,t['worktreeRole']).release(t,t['checkout']['id'])
            t['returned'] = dict(id=returned['id'],state=returned['state'],released=returned['released'])
            self.save(t)
        if root.exists():
            self.root(t)
            observed = scan(root)
            extra = observed.keys() - plan['remove'].keys()
            if extra:
                raise ValueError('Unregistered files appeared during cleanup')
            # Durable batch intent bounds the number of unconfirmed removals on crash.
            # A new object at a previously removed name never inherits permission.
            removed = set(t['removed']) | set(t.get('uncertain',[]))
            interrupted = set(t.get('batch',[])) | {t.get('intent')}
            if removed.intersection(observed):
                raise ValueError('Replacement must be retained')
            pending = [name for name in plan['remove'] if name not in removed]
            # Finish the interrupted batch first, independently of JSON key order.
            pending.sort(key=lambda name: (name not in interrupted,name))
            for offset in range(0,len(pending),256):
                batch = pending[offset:offset+256]
                for name in batch:
                    if not child(root,name).exists() and name not in interrupted:
                        raise ValueError('Missing file without removal intent')
                t['batch'] = batch
                self.save(t)
                for name in batch:
                    if child(root,name).exists():
                        copy = t.get('preserved',{}).get(name)
                        if copy and copy['role']=='media':
                            from workspace_media import location
                            if stamp(location(self.layout,copy['sha256']))[-1]!=plan['remove'][name][-1]:
                                raise ValueError('Restore the central copy before resuming')
                        if copy and copy.get('storage') in ('git','git-lfs'):
                            from workspace_media import verify_media
                            repo=self.layout.paths[copy['role']]
                            verify_media(repo,copy,git(repo,'rev-parse','HEAD'))
                        discard(root,name,plan['remove'][name])
                        t['removed'].append(name)
                    elif name in interrupted:
                        t.setdefault('uncertain',[]).append(name)
                    else:
                        raise ValueError('Object disappeared during cleanup')
                t.pop('batch')
                t.pop('intent',None)
                self.save(t)
            if any(scan(root)):
                raise ValueError('New file appeared during cleanup')
            for base,dirs,files in os.walk(root,topdown=False,followlinks=False):
                direct(Path(base)).rmdir()
        elif (set(t['removed']) | set(t.get('uncertain',[]))) != plan['remove'].keys():
            raise ValueError('Task directory disappeared')
        # Older task drafts counted unconfirmed names in both lists.
        uncertain = set(t.get('uncertain',[]))
        t['removed'] = [name for name in t['removed'] if name not in uncertain]
        t.update(phase='done',receipt=dict(task=self.id,returned=t.get('returned'),instance=t['instance'],guard=plan['guard'],
                 graph=plan['graph'],results=plan['results'],removed=t['removed'],uncertain=t.get('uncertain',[]),
                 freeBytesDelta=shutil.disk_usage(root.parent).free-before))
        if plan.get('descriptions'):
            t['receipt']['descriptions']=plan['descriptions']
        if plan.get('workflow'):
            t['receipt']['workflow']=plan['workflow']
            t['receipt']['plans']={p:dict(id=e.get('plan'),previous=e.get('previousPlan'),
                sha256=e.get('fields',{}).get('planSha256'),baseline=e.get('baseline'),
                productCommit=plan['products'].get(p,{}).get('commit'),modelStatus=e['status'])
                for p,e in t.get('workflowEntry',{}).items()}
        if t.get('operations') or t.get('imports'):
            t['receipt']['backups']=plan['backups']
        if 'maintenance' in t:
            t['receipt']['maintenance']=t['maintenance']
        self.save(t)
        return t['receipt']

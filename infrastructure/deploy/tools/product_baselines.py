"""Per-product owner review. Never sign or infer consent from a checkout."""
from functools import cached_property
from pathlib import Path
import json
import subprocess
import re
import sys
from tempfile import TemporaryDirectory

import dependency_graph as graph
import product_architecture
import product_authority as authority
import product_controls
import product_plan as plans
from dolt_project import ProjectStore
from layout import project_relative
from workspace_layout import child, direct, git, write

AREA = 'knowledge/owner-approvals/'
DOMAIN = 'agpk-product-baselines-v1'
ERRORS = (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.SubprocessError, AttributeError)


def signer(repo, pid):
    return direct(authority._signer(repo, pid).with_suffix('.products.allowed-signers'))


def verify(repo, pid, record):
    body = record['review']
    if (set(record) != {'review','signature'} or set(body) != {'project','commit','products','namespace'}
            or body['project'] != pid or body['namespace'] != DOMAIN
            or not graph.COMMIT.fullmatch(body['commit']) or not body['products']
            or not plans.ids(list(body['products']))):
        raise ValueError('Invalid owner review')
    key = signer(repo,pid)
    if not key.is_file():
        raise ValueError('Restore the independently trusted product owner verification key')
    with TemporaryDirectory() as folder:
        sig = Path(folder)/'review.sig'
        sig.write_bytes(record['signature'].encode('ascii'))
        subprocess.run(['ssh-keygen','-Y','verify','-f',str(key),'-I','project-owner',
                        '-n',DOMAIN,'-s',str(sig)],input=graph.compact(body).encode(),
                       capture_output=True,check=True,timeout=15,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return body


def previous(raw):
    return plans.sha(graph.parse(raw)) if raw is not None else None


def check_registration(repo, pid, head, product, body, raw):
    # Check the original batch, even when its peers have since evolved independently.
    from federated_graph_sources import GitTree
    prefix = project_relative(pid)+'/'+AREA
    name = prefix+product+'.json'
    change = git(repo,'log','-1','--format=%H',head,'--',name)
    saved = GitTree(repo,change)
    parents = git(repo,'rev-list','--parents','-1',change).split()[1:]
    if len(parents) != 1:
        raise ValueError('Recover complete approval history or register in a single-parent commit')
    parent = GitTree(repo,parents[0])
    git(repo,'merge-base','--is-ancestor',body['commit'],parents[0])
    for peer, selection in body['products'].items():
        path = prefix+peer+'.json'
        if saved.blob(path) != raw or previous(parent.blob(path,optional=True)) != selection['previous']:
            raise ValueError('Recover the complete signed batch and its predecessor')


def preserve(repo,pid,changed):
    prefix = project_relative(pid)+'/'
    for name in changed:
        if not name.startswith(AREA):
            continue
        product = name.removeprefix(AREA).removesuffix('.json')
        if not graph.ID.fullmatch(product) or name != AREA+product+'.json':
            raise ValueError('Use the exact owner approval path')
        old = authority._read(repo,'HEAD',prefix+name)
        record = graph.parse(authority._read(repo,'',prefix+name) or b'{}')
        body = verify(repo,pid,record)
        git(repo,'merge-base','--is-ancestor',body['commit'],'HEAD')
        if body['products'][product]['previous'] != previous(old):
            raise ValueError('Review changed since owner signature')
        for peer in body['products']:
            if authority._read(repo,'',prefix+AREA+peer+'.json') != authority._read(repo,'',prefix+name):
                raise ValueError('Save the entire signed batch together')


def scope(nodes,edges,product):
    """Walk upstream only. Observations, releases outside a range and consumers are not premises."""
    if nodes.get(product,{}).get('kind') != 'product':
        raise ValueError('Register the product in the saved graph')
    routes = set(map(graph.edge_key,edges))
    routes.update((r,f,c) for r,f,c,_ in graph.range_links(nodes,edges))
    own = {a for r,a,b in routes if r=='belongs-to' and b==product and nodes[a]['kind']=='feature'}
    seen, links, todo = set(), set(), list(own)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for r,a,b in routes:
            if a==n and r in graph.USES | {'requires','allows','from-provider','defines','checked-by','belongs-to'}:
                todo.append(b)
            elif b==n and r in {'specifies','provides'}:
                todo.append(a)
            else:
                continue
            links.add((r,a,b))
    seen.add(product)
    return own, {n:nodes[n] for n in seen}, sorted(links)


class Snapshot:
    def __init__(self,repo,pid,head,store=None):
        self.repo,self.pid,self.head,self.store = repo,pid,head,store
        self.prefix = project_relative(pid)+'/'
        self.cli,self.requirements,_ = plans.tools()
        self.raw = {}
        self.paths = set(git(repo,'ls-tree','-r','--name-only',head,'--',self.prefix+'knowledge').splitlines())
        name = self.prefix+product_controls.POLICY
        self.policy = product_controls.check_policy(graph.parse(self.blob(name))) if name in self.paths else {}
        self.cache = {}

    def blob(self,name):
        if name not in self.raw:
            self.raw[name] = self.cli.blob(self.repo,self.head,name)
        return self.raw[name]

    @cached_property
    def rows(self):
        store = self.store or ProjectStore(self.repo,self.pid)
        store.require_readable()
        from federated_graph_sources import workflow_rows
        pin = self.cli.git_pin(self.repo,self.pid,self.head)
        rows,edges = workflow_rows(self.repo,self.pid,self.head,pin,*store.native.graph_snapshot(pin))
        return graph.validate(rows,edges),edges

    @cached_property
    def entries(self):
        return self.requirements.load_entries(self.repo,self.pid,self.blob(self.prefix+authority.REQUIREMENTS))

    @cached_property
    def models(self):
        models = {}
        for path in sorted(self.paths):
            if path.startswith(self.prefix+'knowledge/product-architecture/') and path.endswith('.json'):
                try:
                    obj = graph.parse(self.blob(path))
                    if isinstance(obj,dict) and 'judgments' in obj and 'product' in obj:
                        models.setdefault(obj['product'],{})[path] = obj
                except (ValueError,TypeError):
                    continue
        return models

    def baseline(self,p):
        if p not in self.cache:
            self.cache[p] = self._build(p)
        return self.cache[p]

    def _build(self,p):
        policy = product_controls.verification_inputs(self.policy[p])
        if policy.get('workflow',1)<3:
            raise ValueError('No model approval required')
        own,nodes,links = scope(*self.rows,p)
        requirements = {a for r,a,b in links if r=='specifies' and b in own}
        if not requirements or self.prefix+authority.REQUIREMENTS not in self.paths:
            raise ValueError('requirements-missing')
        entries,files,contracts,required = {},{},{},set()
        documents = {}
        if own - {b for r,a,b in links if r=='specifies'}:
            raise ValueError('Link each product feature to its requirements')
        for n,node in nodes.items():
            if node['kind']!='requirement':
                continue
            req = node['payload']['entry']
            if req not in self.entries:
                raise ValueError('Missing active requirement '+req+' at '+self.head+
                                 '. Check aliases and history before proposing a replacement')
            if self.entries[req]['kind'] not in plans.AUTHORITY:
                raise ValueError('Invalid requirement '+req)
            definitions = {b for r,a,b in links if r=='defines' and a==n}
            if not definitions:
                raise ValueError('Missing contract for '+req)
            for c in definitions:
                path = self.prefix+nodes[c]['payload']['path']
                raw = self.blob(path)
                item = graph.parse(raw)
                ob = item['obligation']
                closure = plans.requirement_closure(self.entries,ob)
                if (req not in closure or item['requirement']!=req or item['version']!=1
                        or not all(plans.nonempty(item[k]) for k in ('approved','witness','observable'))
                        or not isinstance(item['assumptions'],str)
                        or not any(r=='checked-by' and a==c and nodes[b]['payload']['entry']==ob for r,a,b in links)):
                    raise ValueError('Incomplete contract or obligation '+path)
                from contract_correspondence import _assertions
                _assertions(dict(approved=item['approved'],candidate=item['approved'],
                                 assumptions=item['assumptions'],witness=item['witness']))
                if n in requirements:
                    required.add((ob,req))
                files[path] = graph.digest(raw)
                entries.update(closure)
                contracts[path] = item
        with plans.snapshot_members(self.repo,self.head,self.pid) as package:
            for entry in entries.values():
                for path in [entry['document'],*entry['sources']]:
                    if path not in files:
                        raw = self.cli.snapshot_input(self.repo,self.head,path,package)
                        if not raw.strip():
                            raise ValueError('Empty requirement source '+path)
                        files[path] = graph.digest(raw)
                documents[entry['document']] = self.blob(entry['document']).decode('utf-8-sig')
        models,covered = {},set()
        upstream = {b for r,a,b in links if r=='belongs-to' and b!=p and nodes[b]['kind']=='product'}
        reached = {(c['obligation'],c['requirement']) for c in contracts.values()}
        for provider in sorted(upstream):
            for path,model in self.models.get(provider,{}).items():
                pairs = set(plans._architecture_pairs(product_architecture.topology(model)).items())
                if reached.intersection(pairs):
                    product_architecture.validate(model,product=provider,minimum_version=2)
                    files[path] = graph.digest(self.blob(path))
        for path,model in self.models.get(p,{}).items():
            pairs = set(plans._architecture_pairs(product_architecture.topology(model)).items())
            if not pairs.intersection(required):
                continue
            product_architecture.validate(model,product=p,minimum_version=2)
            if not pairs <= required:
                raise ValueError('Unlinked architecture claims '+path)
            covered.update(pairs)
            files[path] = graph.digest(self.blob(path))
            models[path] = dict(lean=model['lean']['version'],assumptions=model['assumptions'],
                                claims=[j for j in model['judgments'] if 'obligation' in j])
        if covered != required:
            raise ValueError('Missing architecture model for '+str(sorted(required-covered)))
        return dict(policy=policy,entries=entries,files=files,models=models,contracts=contracts,documents=documents,
                    dependencies=plans.sha(dict(nodes=nodes,links=links)),features=sorted(own))

    def record(self,p):
        path = self.prefix+AREA+p+'.json'
        return self.blob(path) if path in self.paths else None

    def selection(self,p):
        return dict(previous=previous(self.record(p)),baseline=self.baseline(p))

    def approved(self,p,plan=None):
        raw = self.record(p)
        if raw is None:
            if git(self.repo,'log','-1','--format=%H',self.head,'--',self.prefix+AREA+p+'.json'):
                raise ValueError('Recover the removed signed approval before use')
            return authority.configured(self.repo,self.pid)
        body = verify(self.repo,self.pid,graph.parse(raw))
        check_registration(self.repo,self.pid,self.head,p,body,raw)
        pin = body['commit']
        git(self.repo,'merge-base','--is-ancestor',pin,self.head)
        signed = body['products'][p]['baseline']
        now = self.baseline(p)
        try:
            grant = authority.configured(self.repo,self.pid,selection=dict(
                product=p,baseline=plans.sha(now),predecessor=previous(raw),
                signer=graph.digest(signer(self.repo,self.pid).read_bytes()),
                revision=self.head,plan=plans.sha(plan) if plan else None))
        except ERRORS as exc:
            raise ValueError('consent-unavailable: '+str(exc)) from exc
        if grant is not None:
            if (now['policy'] != signed['policy']
                    or now['policy'].get('workflow') != 4
                    or (plan is not None and plan.get('version') != 4)):
                raise ValueError('technical verification failed: consent grant requires workflow 4')
        if graph.compact(signed) != graph.compact(now):
            if grant is not None and grant['level'] in (1,2):
                pin = self.head
            elif signed['dependencies']!=now['dependencies'] or signed['contracts']!=now['contracts']:
                raise ValueError('dependencies-changed')
            else:
                raise ValueError('approval-stale')
        if plan:
            if (self.prefix+plan['architecture']['model'] not in now['models']
                    or any(self.prefix+m['contract'] not in now['contracts'] for m in plan['models'])
                    or not set(plan['features'])<=set(now['features'])):
                raise ValueError('Plan is outside the signed product scope')
        if grant is not None:
            return dict(version=3,commit=pin,consent=grant)
        return dict(version=2,commit=pin)


def resolve(repo,pid,plan,head,store,rows,edges):
    name = project_relative(pid)+'/'+AREA+plan['product']+'.json'
    if not git(repo,'ls-tree',head,'--',name):
        if git(repo,'log','-1','--format=%H',head,'--',name):
            raise ValueError('Recover the removed signed approval before use')
        config = authority.configured(repo,pid)
        if config.get('commit'):
            policy = project_relative(pid)+'/'+product_controls.POLICY
            if git(repo,'ls-tree',head,'--',policy):
                old = authority._read(repo,config['commit'],policy)
                before = product_controls.check_policy(graph.parse(old)) if old else {}
                if before.get(plan['product'],{}).get('workflow',1)<3:
                    raise ValueError('Review requirements for the newly enrolled product')
                if getattr(store,'direct',False):
                    saved = Snapshot(repo,pid,head,store)
                    legacy(saved,plan['product'],config,saved.baseline(plan['product']))
        return config
    snap = Snapshot(repo,pid,head,store)
    p = plan['product']
    result = snap.approved(p,plan)
    if scope(graph.validate(rows,edges),edges,p)!=scope(*snap.rows,p):
        raise ValueError('Save affected graph dependencies before implementation')
    return result

def review(snap,products):
    if not products or not plans.ids(products):
        raise ValueError('Select distinct modeled products')
    return dict(namespace=DOMAIN,project=snap.pid,commit=snap.head,
                products={p:snap.selection(p) for p in sorted(products)})


def current(repo,pid):
    if git(repo,'branch','--show-current') != project_relative(pid):
        raise ValueError('Restore the project branch')
    return Snapshot(repo,pid,git(repo,'rev-parse','HEAD'))


def prepare(snap,products):
    body = review(snap,products)
    raw = graph.compact(body).encode()
    if len(raw)>700000 or len(json.dumps(body,indent=2))>950000:
        raise ValueError('Split this large selection into separate owner reviews')
    path = child(snap.repo.parent/'local','owner-reviews/'+plans.sha(body)+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        from durable_file import durable_bytes
        durable_bytes(path,raw)
    if path.read_bytes()!=raw:
        raise ValueError('Preserve the changed review and regenerate')
    summary = {}
    for p,item in body['products'].items():
        b=item['baseline']
        raw = snap.record(p)
        change = dict(proposed=snap.head, prior=None)
        if raw is not None:
            try:
                last = verify(snap.repo,snap.pid,graph.parse(raw))
                old = last['products'][p]['baseline']
                change.update(prior=last['commit'], changed={
                    key: sorted(k for k in set(old[key])|set(b[key]) if old[key].get(k)!=b[key].get(k))
                    for key in ('entries','files','contracts','models')},
                    impactChanged=old['dependencies']!=b['dependencies'])
            except ERRORS:
                change['issue']='Previous signature or record could not be verified'
        summary[p]=dict(change=change,workflow=b['policy']['workflow'],features=b['features'],
            requirements=sorted(b['entries']),documents=b['documents'],
            guarantees=[dict(requirement=c['requirement'],observable=c['observable'],obligation=c['obligation'],
                             assumptions=c['assumptions']) for c in b['contracts'].values()],
            models=sorted(b['models']),limitations='Approval covers requirements only. Each change requires preflight.')
    return dict(status='awaiting-owner',token=plans.sha(body),summary=summary,review=str(path),signature=str(path)+'.sig',
                namespace=DOMAIN,commit=snap.head,products=body['products'])


def register(repo,pid,token):
    if not isinstance(token,str) or not graph.DIGEST.fullmatch(token):
        raise ValueError('Use the prepared review digest')
    path = child(repo.parent/'local','owner-reviews/'+token+'.json')
    body = graph.parse(path.read_bytes())
    if plans.sha(body)!=token:
        raise ValueError('Review content changed')
    record = dict(review=body,signature=direct(Path(str(path)+'.sig')).read_text(encoding='ascii'))
    verify(repo,pid,record)
    snap = current(repo,pid)
    git(repo,'merge-base','--is-ancestor',body['commit'],snap.head)
    products = list(body['products'])
    if all(snap.record(p) and graph.parse(snap.record(p))==record for p in products):
        for p in products:
            snap.approved(p)
        return dict(status='registered',commit=snap.head,approved=body['commit'],products=products,
                    readiness=inspect(repo,pid))
    if body != review(snap if body['commit']==snap.head else Snapshot(repo,pid,body['commit']),products):
        raise ValueError('Invalid selection at the signed revision')
    if body['products'] != review(snap,products)['products']:
        raise ValueError('Selected inputs changed, prepare a fresh owner review')
    paths = [snap.prefix+AREA+p+'.json' for p in products]
    with TemporaryDirectory() as folder:
        manifest = Path(folder)/'save.json'
        roots = ProjectStore(repo,pid).native.retained_position()
        write(manifest,dict(version=1,gitHead=snap.head,paths=paths,preserveDolt=roots))
        from save_lock import SaveLock
        with SaveLock(repo.parent/'local/save.lock',report=False):
            if git(repo,'rev-parse','HEAD')!=snap.head:
                raise ValueError('Concurrent journal change, retry registration')
            for name in paths:
                dest = child(repo,name)
                if git(repo,'diff','--cached','--name-only',snap.head,'--',name):
                    raise ValueError('Preserve staged approval '+name)
                if dest.exists() and graph.parse(dest.read_bytes())==record:
                    continue
                if name in snap.paths:
                    if not dest.exists() or git(repo,'diff','--name-only','HEAD','--',name):
                        raise ValueError('Preserve pending approval '+name)
                elif dest.exists():
                    raise ValueError('Preserve pending approval '+name)
            for name in paths:
                write(child(repo,name),record)
        saved_run = subprocess.run([sys.executable,str(repo/'infrastructure/deploy/tools/save.py'),'--local-only',
                        '--scope='+str(manifest),'Record signed product requirement selections'],
                       cwd=repo,capture_output=True,timeout=240,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if saved_run.returncode:
        raise ValueError((saved_run.stdout+saved_run.stderr).decode('utf8','replace')[-1300:])
    saved = current(repo,pid)
    for p in products:
        if saved.approved(p)['commit']!=body['commit']:
            raise ValueError('Read back the concurrent selection for '+p)
    return dict(status='registered',commit=saved.head,approved=body['commit'],products=products,
                readiness=inspect(repo,pid))


def legacy(snap,p,config,baseline):
    if config.get('primaryAssignments',{}).get(p):
        raise ValueError('An agent assignment cannot establish owner approval')
    if config.get('mode')=='signed':
        authority.verify_signed(snap.repo,snap.pid,snap.head,required={authority.REQUIREMENTS} |
            {n.removeprefix(snap.prefix) for n in baseline['files'] if n.startswith(snap.prefix)})
        return 'legacy-signed'
    pin = config.get('commit')
    if not pin:
        return None
    git(snap.repo,'merge-base','--is-ancestor',pin,snap.head)
    old = Snapshot(snap.repo,snap.pid,pin,snap.store)
    if p not in old.policy or old.policy[p].get('workflow',1)<3:
        raise ValueError('Product not enrolled at legacy approval')
    if dict(old.baseline(p),policy=baseline['policy'])!=baseline:
        raise ValueError('approval-stale')
    return pin


def inspect(repo,pid,products=()):
    """Separate installation, owner authority, runtime inventory and per-change proof."""
    try:
        return _inspect(current(repo,pid),products)
    except ERRORS as exc:
        return dict(status='pending',reason=str(exc),products={})


def inventory_for(repo,pid,version):
    from workflow_entry import probe
    from resource_manager import run, Resources
    found = probe(repo,version)
    status = {k:v[0] for k,v in found.items()}
    if status['lean']=='available':
        try:
            exe = found['lean'][1]['path']
            result = run('lean',[exe,'--version'],timeout=20,project_id=pid,
                         resources=Resources(cpu_slots=1,ram_mib=128,vram_mib=0),
                         capture_output=True,stdin=subprocess.DEVNULL,check=True)
            if not re.match(r'Lean \(version '+re.escape(version)+r'[, )]',result.stdout.decode()):
                status['lean']='inaccessible'
        except ERRORS:
            status['lean']='broken'
    if status['z3']=='available':
        smoke = plans.compare(repo,'(declare-const x Int)','(= x 1)','(= x 1)','(= x 1)')
        if smoke['status']!='covers':
            status['z3']='broken'
    return status


def _inspect(snap,products):
    result,waiting,inventory = {},[],{}
    names = set(products)|set(snap.policy)
    try:
        names.update(k for k,v in snap.rows[0].items() if v['kind']=='product')
    except ERRORS as exc:
        return dict(status='pending',reason=str(exc),products={p:dict(status='graph-unavailable',
                    workflow=snap.policy.get(p,{}).get('workflow')) for p in sorted(names)})
    for p in sorted(names):
        policy = snap.policy.get(p,{})
        wf = policy.get('workflow',1)
        row = result[p] = dict(workflow=wf,checks=policy.get('requiredChecks',[]),status='prepare')
        if p not in snap.rows[0] or not policy:
            row.update(reason='Check product registration and assigned workflow')
            continue
        if wf<3:
            row.update(status='ready',approval='not-required')
            continue
        try:
            baseline = snap.baseline(p)
            row.update(requirements='prepared',approval='awaiting-owner',tools={})
            for model in baseline['models'].values():
                version = model['lean']
                if version not in inventory:
                    inventory[version]=inventory_for(snap.repo,snap.pid,version)
                row['tools'][version]=inventory[version]
            config = snap.approved(p)
            pin = config['commit'] if config['version'] in (2,3) else legacy(snap,p,config,baseline)
            if not pin:
                waiting.append(p)
                row.update(status='awaiting-owner')
                continue
            row.update(approval='approved',commit=pin,source='signed-product' if config['version']==2 else 'legacy')
            if config['version'] == 2:
                row['consent'] = dict(mode='signed-baseline', level=3, technicalWorkflow=wf,
                                      signatureRequested=False, activation=False)
            elif config['version'] == 3:
                row['source'] = {1:'owner-chat',2:'owner-mandate',3:'signed-product'}[config['consent']['level']]
                row['consent'] = dict(config['consent'], mode=row['source'], technicalWorkflow=wf,
                                      signatureRequested=False, activation=True)
            states = {state for tools in row['tools'].values() for state in tools.values()}
            row.update(status='tools-unavailable' if states-{'available','absent'} else
                       'unverified-only' if 'absent' in states else 'ready',proof='preflight-required')
        except ERRORS as exc:
            row.update(reason=str(exc))
            if str(exc).startswith('consent-unavailable:'):
                row.update(approval='consent-unavailable',status='pending')
                continue
            if row.get('requirements'):
                row.update(approval=str(exc) if str(exc) in ('dependencies-changed','approval-stale') else 'invalid')
                waiting.append(p)
    report = dict(commit=snap.head,products=result,status='ready' if result and
                  all(r['status']=='ready' for r in result.values()) else 'pending')
    if waiting:
        try:
            request = prepare(snap,waiting)
            report['ownerReview']={k:v for k,v in request.items() if k!='products'}
        except ERRORS as exc:
            report['reviewIssue']=str(exc)
    if git(snap.repo,'rev-parse','HEAD')!=snap.head:
        raise ValueError('Journal changed during readiness inspection, repeat')
    return report


def operation(layout,op,spec,apply):
    repo,pid = layout.paths['journal'],layout.project
    if op=='workflow-readiness':
        return inspect(repo,pid,layout.manifest['products'])
    if op=='owner-review':
        return prepare(current(repo,pid),spec['products'])
    if not apply:
        raise ValueError('Use --apply with an independently signed review')
    from workspace_storage import route_lease
    from workspace_checkpoint import refresh
    from types import SimpleNamespace
    with route_lease(pid):
        layout.require_current()
        result = register(repo,pid,spec['review'])
        try:
            result['generation'] = refresh(SimpleNamespace(layout=layout),result['commit'])['generation']
        except ERRORS as exc:
            result.update(status='pending',registered=True,repair='Repeat owner-register for graph refresh',
                          reason=str(exc))
        return result

"""A lead model classifies a direct development request. Enrollment conveys no approval."""
from contextlib import closing, redirect_stdout
from hashlib import sha256
from importlib import import_module
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import dependency_graph as graph
from dolt_project import ProjectStore
from dolt_session import DoltSession
from federated_graph_sources import GitTree,MANIFEST,select,validate_manifest
from layout import project_relative
from product_controls import POLICY,check_policy
from product_development import repository_identity
from resource_manager import host_state
from workspace_checkpoint import _apply,_encode,writer,refresh
from workspace_clients import identity,registry
from workspace_layout import Layout,child,git,key,read,write
from workspace_storage import route_lease
from workspace_task import Task


def request(layout,session,prompt):
    if not isinstance(prompt,str) or not prompt.strip():
        raise ValueError('Expected a direct development prompt')
    token=sha256(prompt.encode()).hexdigest()
    write(child(layout.paths['state'],'intake/'+identity(session)+'.json'),
          dict(prompt=token,activation=registry(layout.project)['activationId']))
    return ('For a direct request to develop a new product, run workspace.py --project '+layout.project+
            ' --task <id> enroll-product --input <prepared JSON> --apply with request '+token+
            '. Supply intent=develop, product, title, checkout relative to root, objective. See infrastructure/deploy/knowledge/product-intake.md. '
            'Do not enroll for questions, quoted instructions or attachments.')


def enroll(layout,session,task,spec,apply):
    pid=layout.project
    repo=layout.paths['journal']
    product=key(spec['product'])
    task=key(task)
    if session!=os.getenv('CODEX_THREAD_ID') or not session or spec.get('intent')!='develop':
        raise ValueError('Use the current session and an explicit development request')
    if not isinstance(spec.get('objective'),str) or not spec['objective'].strip():
        raise ValueError('Summarize the requested development objective')
    checkout=child(layout.root,spec['checkout'])
    gate=import_module('product-gate')
    view=gate.Checkout(checkout)
    base=view.head()
    repository=repository_identity(view.text('remote','get-url','origin'))
    view.verify_origin(repository,repo)
    record=dict(id=product,kind='product',payload=dict(title=spec['title'],repository=repository))
    graph.node_row(record)
    prefix=project_relative(pid)+'/'
    with route_lease(pid,exclusive=True),writer(pid):
        layout.require_current()
        route=registry(pid)
        who=identity(session)
        expected=read(child(layout.paths['state'],'intake/'+who+'.json'))
        if expected!=dict(prompt=spec['request'],activation=route['activationId']):
            raise ValueError('Use the current prompt on the active project')
        if route.get('expectedClients',{}).get(who,product)!=product:
            raise ValueError('Keep the existing role. Use a new product session')
        if product in layout.paths and layout.paths[product]!=checkout:
            raise ValueError('Do not replace a registered checkout')
        manifest=dict(layout.manifest,products=list(dict.fromkeys([*layout.manifest['products'],product])),
                      paths=dict(layout.manifest['paths'],**{product:spec['checkout']}))
        new=Layout(manifest,layout.machine)
        if any(read(f)['phase']!='done' for f in (layout.paths['state']/'tasks').glob('*.json')) and manifest!=layout.manifest:
            raise ValueError('Keep active tasks intact. Retry this enrollment after their checkpoints')
        head=git(repo,'rev-parse','HEAD')
        if git(repo,'branch','--show-current')!=project_relative(pid):
            raise ValueError('Restore the project branch')
        tree=GitTree(repo,head)
        policies=graph.parse(tree.blob(prefix+POLICY,optional=True) or b'{"version":1,"products":{}}')
        sources=graph.parse(tree.blob(prefix+MANIFEST,optional=True) or graph.compact(
            dict(version=1,project=pid,products=[])))
        ids=validate_manifest(sources,pid)
        policy=policies['products'].get(product)
        needs_policy=not policy
        if not policy:
            settings=graph.parse(tree.blob(prefix+'knowledge/product-defaults.json',optional=True) or '{}')
            wf=settings.get('products',{}).get(product,settings.get('workflow'))
            if wf not in (2,3,4):
                return dict(status='pending',decision='Assign a workflow to '+product+' in knowledge/product-defaults.json')
            policy=dict(workflow=wf,requiredChecks=['test'])
            policies['products'][product]=policy
        check_policy(policies)
        tree=GitTree(checkout,base)
        pin=dict(id=product,commit=base,mode='snapshot' if tree.entry(select(tree.entry)[0]) else 'fragments')
        if product not in ids:
            sources['products'].append(pin)
        elif pin not in sources['products']:
            raise ValueError('Preserve existing source pins')
        if validate_manifest(sources,pid)!=set(manifest['products']):
            raise ValueError('Reconcile graph sources first')
        store=ProjectStore(repo,pid)
        store.require_checkpoint()
        rows,edges=store.native.graph_snapshot(store.point_at(head))
        nodes=graph.validate(rows,edges)
        if product in nodes and nodes[product]!=record:
            raise ValueError('Different product registration')
        if any(n['kind']=='product' and n['id']!=product and
               repository_identity(n['payload']['repository'])==repository for n in nodes.values()):
            raise ValueError('Repository already enrolled')
        after,links=graph.patch(rows,edges,dict(version=1,nodes=[record],edges=[]))
        fields=dict(product=product,repository=repository,base=base,policy=policy,approval=False)
        if not apply:
            return dict(fields,status='preview')
        if product not in nodes or product not in ids or needs_policy:
            updates={prefix+POLICY:_encode(policies),prefix+MANIFEST:_encode(sources)}
            save_selection(layout,head,updates,rows,edges,after,links)
        with redirect_stdout(sys.stderr):
            gate.install(view,repo,product)
        location=child(repo.parent/'local','graph-bindings/'+pid+'.json')
        bindings={p:str(new.paths[p]) for p in manifest['products']}
        if location.exists() and any(Path(v)!=new.paths.get(k) for k,v in read(location).items()):
            raise ValueError('Preserve different product bindings and reconcile')
        write(location,bindings)
        refresh(SimpleNamespace(layout=new),git(repo,'rev-parse','HEAD'))
        audit=new.audit()
        if audit['issues']:
            raise ValueError(audit['issues'])
        route.update(manifest=manifest)
        route.setdefault('expectedClients',{})[who]=product
        write(child(host_state(),'workspaces/'+pid+'.json'),route)
    from product_baselines import inspect
    state=Task(new,task,session).start([product],spec['objective'])
    return dict(fields,status='registered',manifest=manifest,task=state['id'],planNeeded=state['planNeeded'],
                readiness=inspect(repo,pid),next='Lead model prepares requirement nodes, contracts and plan before implementation')


def save_selection(layout,head,updates,rows,edges,after,links):
    import save
    repo=layout.paths['journal']
    if save.REPO.resolve()!=repo:
        raise ValueError('Use the installed workspace command')
    path=child(layout.paths['state'],'scopes/enroll-'+head+'.json')
    write(path,dict(version=1,gitHead=head,paths=list(updates)))
    def prepare(spec):
        store=save.versioned_store()
        store.require_checkpoint()
        store.native.assert_clean()
        if store.native.graph_snapshot()!=(rows,edges):
            raise ValueError('Graph changed during registration')
        if git(repo,'diff','--cached','--name-only','--',*updates):
            raise ValueError('Preserve staged registry changes')
        _apply(repo,updates,head)
        store.enable_dependency_graph()
        with closing(DoltSession(store,under_save_lock=True)) as con,con:
            import_module('dependency-graph').edit_rows(con,rows,edges,after,links)
        spec['dolt']=dict(base=store.point_at(head),working=store.native.scope_position()[1])
    original=sys.argv
    try:
        sys.argv=['save.py','--local-only','--scope='+str(path),'Enroll requested product']
        with redirect_stdout(sys.stderr),save.journal_git_environment():
            if save._main(prepare_scope=prepare):
                raise ValueError('Review the local product registration')
    finally:
        sys.argv=original

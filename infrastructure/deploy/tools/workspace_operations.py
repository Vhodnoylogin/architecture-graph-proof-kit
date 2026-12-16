"""Recover temporary changes to regular files in a dedicated operations role.

No commands are loaded from the journal. The adapter declares the exact
postimage before writing. Only cooperative writers under the project lock
are supported. Never use a shared database or repository as this role.
"""
import os
import re
import shutil
from workspace_layout import child, direct, read, write, key, git
from workspace_storage import discard, stamp, reference_index, referenced, folder_id
from workspace_task import fingerprint
from workspace_policy import effective


def observe(path):
    try:
        return stamp(path)
    except FileNotFoundError:
        return None


def oid(info):
    return info[-1] if info else None


def create(src, dst, expected):
    if oid(stamp(src)) != expected:
        raise ValueError('Corrupt source. Keep the operation for recovery')
    with src.open('rb') as f, dst.open('xb') as g:
        shutil.copyfileobj(f,g)
        g.flush()
        os.fsync(g.fileno())
    if oid(stamp(dst))!=expected:
        raise ValueError('Copy verification failed. Keep both files')


def target(layout, name):
    if 'operations' not in layout.manifest['paths']:
        raise ValueError('Configure an isolated operations role')
    base = direct(layout.paths['operations'])
    if any(base.is_relative_to(layout.paths[k]) for k in layout.repos):
        raise ValueError('Operations must stay outside Git')
    path = child(base,name)
    for parent in path.parents:
        if (parent/'.git').exists() or (parent/'.dolt').exists() or parent.is_mount():
            raise ValueError('Do not use a repository or mounted subtree')
        if parent==base:
            break
    if not path.parent.is_dir():
        raise ValueError('Restore the owning directory first')
    return path


def reserve(task, state, name, files, purpose, policy, apply, preview):
    layout = task.layout
    if not files or not isinstance(files,dict) or not isinstance(purpose,str) or not purpose.strip():
        raise ValueError('Describe the operation and its expected temporary content')
    rows = {}
    seen = set()
    for path, expected in files.items():
        if expected is not None and not re.fullmatch('[0-9a-f]{64}',expected):
            raise ValueError('Supply a SHA-256 or null for intended absence')
        src = target(layout,path)
        if src in seen:
            raise ValueError('Duplicate target')
        seen.add(src)
        rows[path] = dict(before=observe(src),after=expected,parent=folder_id(src.parent))
    for f in direct(layout.paths['state']/'tasks').glob('*.json'):
        other=read(f)
        if other['phase']!='done' and any(target(layout,k) in seen for k in other.get('imports',{})):
            raise ValueError('Path registered for maintenance')
        for op in other.get('operations',{}).values():
            if op['phase'] not in ('released','retained') and any(target(layout,k) in seen for k in op['rows']):
                raise ValueError('Another recovery still owns this path')
    plan = dict(task=state['instance'],owner=state['owner'],purpose=purpose,rows=rows,
                revision=state['context']['journal'],products={p:state['context']['contexts'][p]['commit']
                for p in state['products']},policy=policy['policy'] if policy['accepted'] else None,
                backup='operations/'+state['instance']+'/'+name,phase='reserving')
    if not apply:
        return dict(plan,preview=fingerprint(plan))
    if preview!=fingerprint(plan):
        raise ValueError('Reservation changed. Preview again')
    state.setdefault('operations',{})[name]=plan
    task.save(state)
    return plan


def reconcile(task,state,op,restore,apply):
    layout=task.layout
    base=child(layout.paths['recovery'],op['backup'])
    if op['phase']=='reserving' and apply:
        base.mkdir(parents=True,exist_ok=True)
    actions={}
    for name,row in op['rows'].items():
        src=target(layout,name)
        if folder_id(src.parent)!=row['parent']:
            raise ValueError('Parent replaced. Preserve backup')
        current=observe(src)
        original=oid(row['before'])
        if original:
            backup=child(base,original)
            if op['phase']=='reserving' and current!=row['before']:
                raise ValueError('Original changed during reservation')
            if op['phase']=='reserving' and not backup.exists() and apply:
                create(src,backup,original)
            if oid(observe(backup))!=original:
                raise ValueError('Backup missing or damaged. Preserve operation')
        if oid(current)==original:
            actions[name]='original'
        elif oid(current)!=row['after'] and not (current is None and row.get('restoring')):
            raise ValueError('Foreign edit. Preserve operation: '+name)
        else:
            actions[name]='restore'
            if apply and restore:
                row['restoring']=True
                task.save(state)
                if current:
                    discard(layout.paths['operations'],name,current)
                if original:
                    create(backup,src,original)
                if oid(observe(src))!=original:
                    raise ValueError('Recovery readback failed')
                actions[name]='restored'
    return actions


def operate(task,action,name,*,apply=False,preview=None,files=None,purpose=None):
    from workspace_checkpoint import writer
    with task.locked(), writer(task.layout.project):
        state=task.load()
        op=state.get('operations',{}).get(key(name))
        if action=='status':
            return op or dict(status='absent')
        if state['phase']!='active' or state.get('resources') or state.get('runner') or any(
                'code' not in p for p in state.get('processes',[])):
            raise ValueError('Resume the owning task and release active resources')
        if action=='restore' and op and op['phase']=='verified':
            if 'restore' in reconcile(task,state,op,False,False).values():
                raise ValueError('New changes after verification. Create a fresh reservation')
            return op
        if action=='reserve' and op and op['phase']=='reserved' and files=={
                k:r['after'] for k,r in op['rows'].items()} and purpose==op['purpose']:
            reconcile(task,state,op,False,False)
            return op
        if action=='reserve' and not op:
            op=reserve(task,state,name,files,purpose,effective(task.layout),apply,preview)
            if not apply:
                return op
        if not op or action not in ('reserve','verify','restore') or op['phase']=='released':
            raise ValueError('Inspect the existing reservation first')
        if action=='reserve' and (op['phase']!='reserving' or
                files!={k:r['after'] for k,r in op['rows'].items()} or purpose!=op['purpose']):
            raise ValueError('Resume the original reservation or choose another identifier')
        if op['phase']=='reserving' and action!='reserve':
            raise ValueError('Repeat reserve before modifying files')
        steps=reconcile(task,state,op,False,apply and action=='reserve')
        token=fingerprint([action,name,op,steps,{n:observe(target(task.layout,n)) for n in op['rows']}])
        if not apply:
            return dict(steps=steps,preview=token)
        if action=='restore':
            if token!=preview:
                raise ValueError('Review the current recovery preview')
            steps=reconcile(task,state,op,True,True)
        if 'restore' in steps.values():
            raise ValueError('Restore temporary changes before completing')
        op.update(phase='reserved' if action=='reserve' else 'verified',steps=steps)
        task.save(state)
        return op


def plan_release(task,state,graph):
    if not state.get('operations') and not state.get('imports'):
        return {}
    policy=effective(task.layout)
    refs=reference_index(graph)
    busy=any(git(task.layout.paths[k],'status','--porcelain') for k in task.layout.repos) or any(read(p)['phase']!='done' for p in direct(task.layout.paths['state']/'tasks').glob('*.json')
             if p!=task.path)
    plan={}
    for name,op in state.get('operations',{}).items():
        if op['phase']!='verified' or 'restore' in reconcile(task,state,op,False,False).values():
            raise ValueError('Verify restored operation '+name)
        allowed=not busy and policy['accepted'] and policy['policy']==op['policy']
        for role in list(op['products']) or ['journal']:
            rule=policy['roles'][role]['values']
            allowed &= ('operation-backup' in rule['cleanup'] and
                        rule['review'].get('operation-backup','end')=='end')
        base=child(task.layout.paths['recovery'],op['backup'])
        for row in op['rows'].values():
            h=oid(row['before'])
            if h:
                decision='policy-hold' if not allowed else 'referenced' if referenced(refs,base,h,h) else 'remove'
                plan[op['backup']+'/'+h]=dict(reason=decision,stamp=stamp(child(base,h)))
    for name,item in state.get('imports',{}).items():
        src=target(task.layout,name)
        reason='policy-hold'
        if not src.exists():
            reason='missing'
        elif stamp(src)!=item['stamp']:
            reason='changed'
        elif item['hold'] or busy or item['consumers']:
            reason='held-or-in-use'
        elif referenced(refs,task.layout.paths['operations'],name,item['stamp'][-1]):
            reason='referenced'
        elif item['review']=='end' and item['policy'] and policy['accepted'] and item['policy']==policy['policy']:
            reason='remove'
        plan['external/'+name]=dict(reason=reason,stamp=item['stamp'],external=True)
    return plan


def register_external(task,files,*,apply=False,preview=None):
    from workspace_checkpoint import writer
    from workspace_policy import KINDS
    with task.locked(), writer(task.layout.project):
        state=task.load()
        if state['phase']!='active' or not files or state.get('runner') or state.get('resources'):
            raise ValueError('Select an idle active task and classified inputs')
        policy=effective(task.layout)
        plan={}
        occupied=set()
        for f in direct(task.layout.paths['state']/'tasks').glob('*.json'):
            other=read(f)
            for name,record in other.get('imports',{}).items():
                if other['phase']!='done' or not other['receipt']['backups']['external/'+name].get('result'):
                    occupied.add(target(task.layout,name))
            if other['phase']!='done':
                for op in other.get('operations',{}).values():
                    occupied.update(target(task.layout,n) for n in op['rows'])
        for name,row in files.items():
            path=target(task.layout,name)
            role=row['role']
            if role not in (state['products'] or ['journal']):
                raise ValueError('Outside the task')
            rule=policy['roles'][role]['values']
            kind=row['class']
            if kind not in (KINDS-{'operation-backup'}) | {'unknown','database','migration-backup','permanent'}:
                raise ValueError('Unknown class')
            if not row.get('purpose') or not isinstance(row.get('consumers'),list):
                raise ValueError('Supply purpose and consumers')
            if path in occupied:
                raise ValueError('Already registered')
            occupied.add(path)
            event=rule['review'].get(kind,'manual')
            if kind in ('diagnostic','dump','qualification') and not all(
                    isinstance(row.get(k),str) and row[k].strip() for k in ('diagnosis','inputs','example')):
                raise ValueError('Supply diagnosis, inputs and reproducer before classifying diagnostics')
            eligible=(policy['accepted'] and kind in rule['cleanup'] and event!='manual' and
                      isinstance(row.get('recipe'),str) and row['recipe'].strip() and
                      row.get('hold') is False and not row['consumers'])
            plan[name]=dict(owner=state['owner'],task=state['instance'],role=role,
                            revision=state['context']['contexts'][role].get('commit',state['context']['journal']),
                            category=kind,stamp=stamp(path),purpose=row['purpose'],consumers=row['consumers'],
                            hold=row.get('hold') is not False,recipe=row.get('recipe'),review=event,
                            evidence={k:row[k] for k in ('diagnosis','inputs','example') if k in row},
                            policy=policy['policy'] if eligible else None)
        token=fingerprint(plan)
        if apply:
            if preview!=token:
                raise ValueError('External inventory changed. Preview again')
            state.setdefault('imports',{}).update(plan)  # exact registration, never upgraded by policy changes
            task.save(state)
        return dict(objects=plan,preview=token,applied=apply)


def release(task,state):
    plan=state['cleanup'].get('backups',{})
    root=task.layout.paths['recovery']
    for op in state.get('operations',{}).values():
        for name,row in op['rows'].items():
            src=target(task.layout,name)
            if folder_id(src.parent)!=row['parent'] or oid(observe(src))!=oid(row['before']):
                raise ValueError('Restoration changed before cleanup')
    if any(item['reason']=='remove' for item in plan.values()):
        if any(git(task.layout.paths[k],'status','--porcelain') for k in task.layout.repos):
            raise ValueError('Preserve operation data while Git drafts may contain references')
        if any(read(p)['phase']!='done' for p in direct(task.layout.paths['state']/'tasks').glob('*.json')
               if p!=task.path):
            raise ValueError('Wait for concurrent consumers before cleanup')
        policy=effective(task.layout)
        if not policy['accepted'] or any(op['policy']!=policy['policy'] for op in state.get('operations',{}).values()
                if any(k.startswith(op['backup']+'/') and v['reason']=='remove' for k,v in plan.items())):
            raise ValueError('Recheck approved cleanup policy')

    for path,item in plan.items():  # A durable intent precedes each unlink.
        if item['reason']!='remove' or item.get('result'):
            continue
        area=root
        relative=path
        if item.get('external'):
            relative=path[len('external/'):]
            area=task.layout.paths['operations']
            if state['imports'][relative]['policy']!=policy['policy']:
                raise ValueError('Policy changed since import')
            target(task.layout,relative)
        src=child(area,relative)
        if not src.exists() and item.get('intent'):
            item['result']='uncertain'
        else:
            item['intent']=True
            task.save(state)
            discard(area,relative,item['stamp'])
            item['result']='removed'
        task.save(state)
    for op in state.get('operations',{}).values():
        op['phase']='released' if all(x.get('result')=='removed' for k,x in plan.items()
                                      if k.startswith(op['backup']+'/')) else 'retained'
    task.save(state)

def review(layout,event,*,apply=False,preview=None):
    """Explicit event, serialized against cooperating task writers and graph refresh."""
    from workspace_checkpoint import writer
    from workspace_storage import route_lease
    from federated_graph import local_store
    from save_lock import SaveLock
    from workspace_policy import EVENTS
    from uuid import uuid4
    if event not in EVENTS:
        raise ValueError('Unknown review event')
    pid=layout.project
    journal=layout.paths['journal']
    store=local_store(journal,pid,layout.paths.get('graph'))
    with route_lease(pid,exclusive=True),writer(pid),SaveLock(store.root/'publication.lock',report=False):
        layout.require_current()
        generation=store.current()
        if not generation:
            raise ValueError('Refresh the project graph before reviewing files')
        view=store.get(generation)
        policy=effective(layout)
        if view['journalCommit']!=policy['commit']:
            raise ValueError('Stale graph')
        refs=reference_index(view['graph'])
        folder=direct(layout.paths['state']/'tasks')
        records=[read(p) for p in sorted(folder.glob('*.json'))]
        busy=any(t['phase']!='done' for t in records)
        rows=[]
        seen={}
        locations=None
        for t in records:
            for name,item in t.get('imports',{}).items():
                path=target(layout,name)
                seen.setdefault(path,[]).append(item)
                if t['phase']!='done':
                    continue
                info=observe(path)
                prior=t['receipt']['backups']['external/'+name]
                reason='policy-hold'
                if prior.get('result'):
                    reason=prior['result'] if not info else 'replaced'
                elif info is None:
                    if locations is None:
                        from workspace_storage import scan
                        locations={tuple(v[:3]+v[4:5]+v[-1:]):n for n,v in scan(layout.paths['operations']).items()}
                    v=item['stamp']
                    moved=locations.get(tuple(v[:3]+v[4:5]+v[-1:]))
                    reason='moved' if moved else 'uncertain' if prior.get('intent') else 'missing'
                elif info!=item['stamp']:
                    reason='changed'
                elif busy or item['consumers'] or item['hold']:
                    reason='held-or-in-use'
                elif referenced(refs,layout.paths['operations'],name,info[-1]):
                    reason='referenced'
                elif (policy['accepted'] and item['policy']==policy['policy'] and item['review']==event
                      and t['binding']==fingerprint([layout.manifest,layout.machine])):
                    reason='remove'
                rows.append(dict(name=name,task=t['id'],instance=t['instance'],reason=reason,stamp=info))
                if reason=='moved':
                    rows[-1]['foundAt']=moved
        for row in rows:
            if row['reason']=='remove' and len(seen[target(layout,row['name'])])!=1:
                row['reason']='multiple-registrations'
        result=dict(project=pid,event=event,generation=generation,journal=policy['commit'],objects=rows,
                    logicalBytes=sum(i['stamp'][4] for i in rows if i['reason']=='remove'))
        token=fingerprint(result)
        if not apply:
            return dict(result,preview=token)
        if token!=preview:
            raise ValueError('Review changed inventory')
        def guard():
            if (layout.audit()['issues'] or store.current()!=generation or
                    any(git(layout.paths[k],'status','--porcelain') for k in layout.repos)
                    or git(journal,'rev-parse','HEAD')!=policy['commit']):
                raise ValueError('Refresh the graph and resolve drafts first')
            if policy['dolt']:
                from dolt_project import ProjectStore
                ProjectStore(journal,pid).native.assert_clean()
        guard()
        root=layout.paths['operations']
        before=shutil.disk_usage(root).free
        receipt=child(layout.paths['state'],'lifecycle-history/'+uuid4().hex+'.json')
        result.update(phase='cleaning',preview=token)
        write(receipt,result)
        for row in rows:
            if row['reason']!='remove':
                continue
            guard()
            name=row['name']
            target(layout,name)
            f=child(folder,key(row['task'])+'.json')
            state=read(f)
            if state['instance']!=row['instance'] or state['phase']!='done':
                raise ValueError('Changed task identity')
            prior=state['receipt']['backups']['external/'+name]
            prior['intent']=True
            write(f,state)
            discard(root,name,row['stamp'])
            prior['result']=row['result']='removed'
            write(f,state)
            write(receipt,result)
        result.update(phase='done',freeBytesDelta=shutil.disk_usage(root).free-before)
        write(receipt,result)
        return result

"""Project media and disposable diagnostics. The journal keeps durable provenance."""
from collections import defaultdict
from pathlib import Path
from hashlib import sha256
import json
import os
import re
import shutil
import time
from uuid import uuid4

from workspace_layout import child, direct, git, read, write
from workspace_storage import stamp, discard, reference_index


def location(layout, oid):
    if not re.fullmatch('[0-9a-f]{64}',oid):
        raise ValueError('Invalid capture digest')
    return child(layout.paths['media'],layout.project+'/objects/'+oid[:2]+'/'+oid)


def product_copy(layout, state, item, expected):
    from workspace_policy import effective
    role = item['product']
    if (set(item.get('releases',{}))!=set(state['products']) or
            any(not isinstance(v,str) or not v.strip() for v in item['releases'].values())):
        raise ValueError('Pin the release for every consuming product')
    if role not in state['products'] or item.get('rights')!='own-public' or item.get('private') is not False:
        raise ValueError('Only reviewed, publishable first-party product media')
    policy=effective(layout)
    mode=policy['roles'][role]['values']['media']
    if not policy['accepted'] or mode not in ('git','git-lfs'):
        raise ValueError('Review the pinned product media policy first')
    repo=layout.paths[role]
    path=item['path']
    target=child(repo,path)
    if target.suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.mp4','.webm','.mov','.wav','.ogg'):
        raise ValueError('Unsupported product media')
    if not any(path.startswith(p+'/') for p in layout.manifest.get('destinations',{}).get('media',{}).get(role,[])):
        raise ValueError('Outside product media policy')
    revision=state['context']['contexts'][role]['commit']
    result=dict(role=role,path=path,sha256=expected[-1],bytes=expected[4],category='media',
                storage=mode,revision=revision,policy=policy['policy'],task=state['instance'],
                products=state['products'],releases=item.get('releases',{}))
    verify_media(repo,result,revision)
    return result


def verify_media(repo,item,revision):
    from federated_graph_sources import GitTree
    tree=GitTree(repo,revision)
    path=item['path']
    target=child(repo,path)
    if stamp(target)[-1]!=item['sha256']:
        raise ValueError('Restore the full media file')
    entry=tree.entry(path)
    if not entry or entry[:2]!=('100644','blob'):
        raise ValueError('Commit a regular product media file first')
    if item['storage']=='git':
        if git(repo,'hash-object','--no-filters','--',path)!=entry[2]:
            raise ValueError('Git media differs from the selected capture')
    else:
        pointer=('version https://git-lfs.github.com/spec/v1\noid sha256:'+item['sha256']+
                 '\nsize '+str(item['bytes'])+'\n').encode()
        if tree.blob(path)!=pointer:
            raise ValueError('LFS pointer mismatch')
        h=item['sha256']
        common=direct(Path(git(repo,'rev-parse','--path-format=absolute','--git-common-dir')))
        if stamp(child(common,'lfs/objects/'+h[:2]+'/'+h[2:4]+'/'+h))[-1]!=h:
            raise ValueError('Restore the local LFS object')


def preserve(task, state, captures):
    """Caller holds task and journal writer locks. No overwriting stored objects."""
    layout = task.layout
    result = {}
    for item in captures:
        name = item['from']
        group, = [g for g in state['groups'].values() if name in g['files']]
        category = group['category']
        if category not in ('media','diagnostic') or name in result:
            raise ValueError('Register each capture once as media or diagnostic')
        src = child(task.root(state),name)
        expected = group['files'][name]
        if stamp(src)!=expected:
            raise ValueError('Reclassify changed capture')
        if 'product' in item:
            if category!='media':
                raise ValueError('Diagnostics stay private')
            result[name]=product_copy(layout,state,item,expected)
            continue
        oid = expected[-1]
        dest = location(layout,oid)
        if not dest.exists():
            dest.parent.mkdir(parents=True,exist_ok=True)
            temp = child(dest.parent,'.incoming-'+uuid4().hex)
            with src.open('rb') as reader, temp.open('xb') as target:
                shutil.copyfileobj(reader,target,1024*1024)
                target.flush()
                os.fsync(target.fileno())
            if stamp(temp)[-1]!=oid or stamp(src)!=expected:
                raise ValueError('Capture changed while saving')
            os.link(temp,dest)
            temp.unlink()
        if stamp(dest)[-1]!=oid:
            raise ValueError('Stored media content mismatch')
        releases = item.get('releases',{})
        if (not isinstance(releases,dict) or not set(releases)<=set(state['products'])
                or any(not isinstance(v,str) or not v.strip() for v in releases.values())):
            raise ValueError('Use release labels of the affected products')
        result[name] = dict(role='media',sha256=oid,category=category,bytes=expected[4],
                            purpose=group['purpose'],products=sorted(state['products']),
                            releases=releases,created=state['started'],task=state['instance'])
        if layout.machine.get('acceptedPolicy'):
            from workspace_policy import effective
            config=effective(layout)
            if config['accepted']:
                result[name]['policy']=config['policy']
    return result


def expiration(uses,policy,keep,roles=None):
    """Every consumer must explicitly release its use in the committed journal."""
    if not uses:
        return 'unindexed'
    for use in uses:
        approval = policy.get('reviewed',{}).get(use['task'],{})
        if approval.get(use['sha256'])!='released':
            return 'review-or-hold'
        if use['category']=='diagnostic':
            continue
        elif use['category']=='media' and use['products']:
            for role in use['products']:
                history = policy.get('releases',{}).get(role,[])
                if 'publications' in policy:
                    from workspace_policy import published
                    history=list(published(policy['publications'].get(role,[])))
                if (not isinstance(history,list) or any(not isinstance(v,str) or not v.strip() for v in history)
                        or len(set(history))!=len(history)):
                    raise ValueError('Use distinct releases, oldest first')
                count=roles[role]['values']['successors'] if roles else keep
                if use['releases'].get(role) not in history[:-count]:
                    return 'current-or-unknown-release'
        else:
            return 'no-release-policy'
    return 'expired'


def maintenance(layout,apply=False):
    from workspace_checkpoint import writer
    from workspace_storage import route_lease
    from federated_graph import local_store
    from save_lock import SaveLock
    with route_lease(layout.project,exclusive=True),writer(layout.project):
        layout.require_current()
        journal=layout.paths['journal']
        store=local_store(journal,layout.project,layout.paths.get('graph'))
        with SaveLock(store.root/'publication.lock',report=False):
            return _inspect(layout,store,apply)


def _inspect(layout,store,apply):
    from workspace_checkpoint import _blob
    journal=layout.paths['journal']
    config=layout.manifest.get('retention',{})
    keep=config.get('releases',3)
    if type(keep)!=int or keep<1:
        raise ValueError('Keep at least one release')
    prefix='projects/'+layout.project+'/'
    head=git(journal,'rev-parse','HEAD')
    gen=store.current()
    view=store.get(gen)
    if view['journalCommit']!=head:
        raise ValueError('Refresh the graph before checking captures')
    graph=view['graph']
    refs,full=reference_index(graph)
    policy=json.loads(_blob(journal,prefix+'knowledge/retention.json') or b'{}')
    tasks=direct(layout.paths['state']/'tasks')
    def idle():
        if any(read(f)['phase']!='done' for f in tasks.glob('*.json')):
            raise ValueError('Preserve files while project tasks are open')
        if (layout.audit()['issues'] or git(journal,'status','--porcelain') or
                git(journal,'rev-parse','HEAD')!=head or store.current()!=gen):
            raise ValueError('Recheck project state and graph before cleanup')
        for role in layout.manifest['products']:
            if git(layout.paths[role],'status','--porcelain'):
                raise ValueError('Review pending product references')
        if (journal/prefix/'index/dolt-head.json').exists():
            from dolt_project import ProjectStore
            ProjectStore(journal,layout.project).native.assert_clean()
    if apply:
        idle()
    from workspace_policy import effective
    config=effective(layout)
    roles=config['roles'] if config['accepted'] else None
    uses=defaultdict(list)
    products=defaultdict(list)
    previous={}
    for f in direct(layout.paths['state']/'media-history').glob('*.json'):
        old=read(f)
        if old['project']==layout.project:
            for row in old['objects']:
                if row['status']=='removed':
                    previous[row['sha256']]=max(old['at'],previous.get(row['sha256'],0))
    nodes={n['id']:n for n in graph['journalGraph']['nodes']}
    for path in git(journal,'ls-tree','-rz','--name-only',head,'--',prefix+'knowledge/task-results').split(chr(0)):
        if not path.endswith('.json'):
            continue
        body=_blob(journal,path)
        entries=json.loads(body).get('artifacts',{})
        for name,row in entries.items():
            if row.get('role')!='media' and row.get('storage') not in ('git','git-lfs'):
                continue
            node=nodes.get('@journal/task-'+row['task'],{})
            if (node.get('sourceStatus')!='verified' or Path(path).stem!='task-'+row['task']
                    or node.get('source',{}).get('sha256')!=sha256(body).hexdigest()):
                raise ValueError('Restore the capture report and its journal evidence')
            bucket=products if row.get('storage') else uses
            bucket[row['sha256']].append(dict(row,name=name))
    rows=[]
    now=time.time()
    base=child(layout.paths['media'],layout.project+'/objects') if 'media' in layout.paths else None
    if base and base.exists():
        for folder in base.iterdir():
            if direct(folder).is_dir():
                for path in folder.iterdir():
                    if not re.fullmatch('[a-f0-9]{64}',path.name) or path!=location(layout,path.name):
                        rows.append(dict(path=path.name,status='unindexed'))
                    else:
                        uses.setdefault(path.name,[])
    for oid,items in uses.items():
        path=location(layout,oid)
        row=dict(sha256=oid,uses=items,status='missing')
        rows.append(row)
        if not path.exists():
            if oid in previous and all(item['created']<=previous[oid] for item in items):
                row.update(status='removed',removedAt=previous[oid])
            continue
        try:
            identity=stamp(path)
        except (ValueError,OSError):
            row.update(status='shared-or-unreadable')
            continue
        row.update(bytes=identity[4],stamp=identity)
        if identity[-1]!=oid:
            row.update(status='corrupt')
        elif (oid in refs or path.as_posix().casefold() in full
              or any(x['name'].casefold() in refs or Path(x['name']).name.casefold() in refs for x in items)):
            row.update(status='graph-reference')
        else:
            if products.get(oid) or config['policy'] and (not roles or 'publications' not in policy
                    or any(x.get('policy')!=config['policy'] for x in items)):
                row.update(status='review-or-hold')
            else:
                row.update(status=expiration(items,policy,keep,roles))
    for oid,items in products.items():
        reason='review-or-hold'
        if roles and 'publications' in policy and all(i['policy']==config['policy'] for i in items):
            reason=expiration(items+uses.get(oid,[]),policy,keep,roles)
            if oid in refs or any(i['path'].casefold() in full for i in items):
                reason='graph-reference'
            if reason=='expired':
                reason='review-product-removal'
        rows.append(dict(sha256=oid,uses=items,status=reason,historyRetained=True))
    report=dict(project=layout.project,journal=head,generation=gen,objects=rows,at=now,
                eligibleBytes=sum(x['bytes'] for x in rows if x['status']=='expired'),applied=apply)
    if apply:
        receipt=child(layout.paths['state'],'media-history/'+uuid4().hex+'.json')
        volume=layout.paths.get('media',layout.root)
        free=shutil.disk_usage(volume).free
        report.update(phase='cleaning')
        write(receipt,report)
        for row in rows:
            if row['status']=='expired':
                idle()
                discard(base,row['sha256'][:2]+'/'+row['sha256'],row['stamp'])
                row.update(status='removed')
                write(receipt,report)
        report.update(phase='done',freeBytesDelta=shutil.disk_usage(volume).free-free)
        write(receipt,report)
    return report

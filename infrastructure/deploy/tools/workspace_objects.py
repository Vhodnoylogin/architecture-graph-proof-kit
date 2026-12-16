"""Private content store. References, not payloads, live in the local database."""
from contextlib import closing
import shutil
import sqlite3
from uuid import uuid4
from workspace_layout import child, direct, key, read, write, git
from workspace_task import fingerprint
from workspace_operations import create, target
from workspace_storage import discard, stamp, route_lease, reference_index, referenced
from workspace_checkpoint import writer


def objects(layout,action,*,consumer=None,name=None,sha256=None,apply=False,preview=None):
    from federated_graph import local_store
    from save_lock import SaveLock
    pid=layout.project
    journal=layout.paths['journal']
    store=local_store(journal,pid,layout.paths.get('graph'))
    with route_lease(pid,exclusive=True),writer(pid),SaveLock(store.root/'publication.lock',report=False):
        layout.require_current()
        if action not in ('retain','release','copy','inspect','collect'):
            raise ValueError('Unknown object action')
        source=target(layout,name) if action in ('retain','copy') else None
        if action=='retain':
            sha256=stamp(source)[-1]
        # Separate namespace from media GC.
        path=child(layout.paths['recovery'],'objects/'+key(sha256)[:2]+'/'+sha256)
        if len(sha256)!=64 or any(c not in '0123456789abcdef' for c in sha256):
            raise ValueError('Invalid digest')
        dbpath=child(layout.paths['state'],'object-links.sqlite')
        if not dbpath.exists() and action!='retain':
            raise ValueError('Restore the object reference database first')
        if dbpath.exists():
            stamp(dbpath)
        with closing(sqlite3.connect(dbpath if apply or dbpath.exists() else ':memory:')) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS refs(digest TEXT,consumer TEXT,PRIMARY KEY(digest,consumer))')
            db.execute('CREATE TABLE IF NOT EXISTS known(digest TEXT PRIMARY KEY,identity TEXT)')
            db.execute('BEGIN IMMEDIATE')
            users=[r[0] for r in db.execute('SELECT consumer FROM refs WHERE digest=? ORDER BY consumer',(sha256,))]
            known=db.execute('SELECT identity FROM known WHERE digest=?',(sha256,)).fetchone()
            info=stamp(path) if path.exists() else None
            if info and info[-1]!=sha256:
                raise ValueError('Damaged object. Restore from its original producer')
            if action!='retain' and (not info or not known or known[0]!=fingerprint(info)):
                raise ValueError('Missing or replaced object. Restore and re-register it')
            row=dict(project=pid,action=action,sha256=sha256,consumers=users,stamp=info,
                     consumer=consumer,name=name,reason='verified')
            if action in ('retain','release'):
                key(consumer)
            if action=='collect':
                gen=store.current()
                view=store.get(gen)
                row.update(generation=gen,journal=view['journalCommit'])
                if users:
                    row['reason']='referenced'
                elif any(read(p)['phase']!='done' for p in direct(layout.paths['state']/'tasks').glob('*.json')):
                    row['reason']='active-recovery'
                elif referenced(reference_index(view['graph']),path.parent,path.name,sha256):
                    row['reason']='graph-reference'
                elif (view['journalCommit']!=git(journal,'rev-parse','HEAD') or layout.audit()['issues']
                      or any(git(layout.paths[k],'status','--porcelain') for k in layout.repos)):
                    row['reason']='refresh-or-save'
                else:
                    if (journal/'projects'/pid/'index/dolt-head.json').exists():
                        from dolt_project import ProjectStore
                        ProjectStore(journal,pid).native.assert_clean()
                    row.update(reason='unreferenced',logicalBytes=info[4])
            token=fingerprint(row)
            if not apply or action=='inspect':
                return dict(row,preview=token)
            if token!=preview:
                raise ValueError('Object inventory changed. Repeat preview')
            if action=='retain':
                if not info:
                    path.parent.mkdir(parents=True,exist_ok=True)
                    create(source,path,sha256)
                db.execute('INSERT OR REPLACE INTO known VALUES(?,?)',(sha256,fingerprint(stamp(path))))
                db.execute('INSERT OR IGNORE INTO refs VALUES(?,?)',(sha256,consumer))
            elif action=='release':
                db.execute('DELETE FROM refs WHERE digest=? AND consumer=?',(sha256,consumer))
            elif action=='copy':
                create(path,source,sha256)
            elif row['reason']=='unreferenced':
                receipt=child(layout.paths['state'],'object-history/'+uuid4().hex+'.json')
                before=shutil.disk_usage(path.parent).free
                write(receipt,dict(row,phase='intent'))
                discard(path.parent,path.name,info)
                db.execute('DELETE FROM known WHERE digest=?',(sha256,))
                row.update(phase='removed',freeBytesDelta=shutil.disk_usage(path.parent).free-before)
                write(receipt,row)
            else:
                raise ValueError('Preserve object: '+row['reason'])
            return dict(row,applied=True)

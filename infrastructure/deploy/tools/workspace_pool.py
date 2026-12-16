"""Host-wide leases for explicitly managed detached checkouts. Explicit retirement of clean idle copies."""
from contextlib import closing
from hashlib import sha256
import json
import os
import subprocess
from pathlib import Path
import time
from uuid import uuid4

from resource_manager import Queue
from workspace_layout import child,direct,git
from workspace_storage import folder_id


def inventory(repo):
    text = git(repo,'worktree','list','--porcelain','-z')
    rows = {}
    for block in text.strip(chr(0)).split(chr(0)*2):
        fields = dict(line.partition(' ')[::2] for line in block.split(chr(0)))
        if 'worktree' in fields:
            rows[Path(fields['worktree'])] = fields
    return rows


def usage(paths):
    seen = set()
    logical = allocated = 0
    unknown = skipped = 0
    for path in paths:
        for parent,dirs,files in os.walk(direct(path),followlinks=False):
            for item in list(dirs):
                try:
                    if direct(Path(parent)/item).is_mount():
                        raise ValueError('mounted')
                except (OSError,ValueError):
                    skipped += 1
                    dirs.remove(item)
            for name in files:
                try:
                    s = direct(Path(parent)/name).lstat()
                except (OSError,ValueError):
                    skipped += 1
                    continue
                identity = (s.st_dev,s.st_ino)
                if s.st_ino and identity in seen:
                    continue
                seen.add(identity)
                logical += s.st_size
                if hasattr(s,'st_blocks'):
                    allocated += s.st_blocks*512
                else:
                    unknown += 1
    return dict(logicalUniqueBytes=logical,allocatedBytes=None if unknown else allocated,skipped=skipped)


class Pool:
    def __init__(self,layout,role):
        if role not in layout.manifest['products']:
            raise ValueError('Choose an enrolled product')
        self.role = role
        self.project = layout.project
        self.repo = direct(layout.paths[role])
        self.common = direct(Path(git(self.repo,'rev-parse','--path-format=absolute','--git-common-dir')))
        self.key = sha256(str(folder_id(self.common)).encode()).hexdigest()
        self.root = direct(layout.paths['worktrees'])
        self.limit = layout.manifest['worktreeLimit']
        if type(self.limit) is not int or self.limit<1:
            raise ValueError('Use a positive worktree limit')
        self.queue = Queue()
        with closing(self.queue.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS checkout_pool (
                  id TEXT PRIMARY KEY, repo TEXT NOT NULL, path TEXT UNIQUE, record TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS checkout_history (
                  id TEXT PRIMARY KEY, repo TEXT NOT NULL, event TEXT NOT NULL, recorded REAL NOT NULL);
            """)

    def _save(self,db,row):
        row['updated']=time.time()
        raw = json.dumps(row,sort_keys=True)
        db.execute('INSERT INTO checkout_pool VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET record=excluded.record',
                   (row['id'],self.key,row['path'],raw))
        db.execute('INSERT INTO checkout_history VALUES(?,?,?,?)',(uuid4().hex,self.key,raw,row['updated']))

    def _rows(self,db):
        return [json.loads(r[0]) for r in db.execute(
            'SELECT record FROM checkout_pool WHERE repo=? ORDER BY rowid',(self.key,))]

    def _problem(self,row,actual):
        path = direct(Path(row['path']))
        if not path.is_relative_to(self.root):
            return 'different-root'
        info = actual.get(path,{})
        if not info or not path.exists():
            return 'missing'
        if 'locked' in info or 'prunable' in info or 'detached' not in info:
            return 'external-lock-or-branch'
        if info['HEAD']!=row['base']:
            return 'changed-head'
        if folder_id(path)!=row['folder']:
            return 'replaced'
        if Path(git(path,'rev-parse','--path-format=absolute','--git-common-dir'))!=self.common:
            return 'different-repository'
        if git(path,'status','--porcelain=v1','-z','--ignored','--untracked-files=all'):
            return 'uncommitted-or-ignored'
        if any(
                not name.startswith('H ') for name in git(path,'ls-files','-v','-z').split(chr(0)) if name):
            return 'hidden-index-entries'
        gitdir = direct(Path(git(path,'rev-parse','--absolute-git-dir')))
        if any((gitdir/name).exists() for name in ('MERGE_HEAD','REVERT_HEAD','CHERRY_PICK_HEAD',
                'rebase-merge','rebase-apply','sequencer','index.lock','BISECT_START')):
            return 'unfinished-git-operation'
        if git(path,'rev-list','--single-worktree','--reflog','--not','--all','--max-count=1'):
            return 'unreferenced-reflog'
        return None

    def acquire(self,t):
        base = t['context']['contexts'][self.role]['commit']
        if git(self.repo,'rev-parse','HEAD')!=base:
            raise ValueError('Refresh the product source before reserving a checkout')
        lease = dict(instance=t['instance'],owner=t['owner'],task=t['id'],role=self.role,
                     project=self.project,purpose=t['objective'])
        with closing(self.queue.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            actual = inventory(self.repo)
            rows = self._rows(db)
            for row in rows:
                if row['instance']==lease['instance'] and row['state']!='idle':
                    if (row['owner']!=t['owner'] or row['task']!=t['id']
                            or row['project']!=self.project or row['role']!=self.role
                            or row['base']!=base):
                        raise ValueError('Check the original lease and preserve the checkout')
                    if row['state'] in ('creating','recovery') and 'folder' in row:
                        # The task mutex serializes retries. Only the previously
                        # captured folder can be recovered after a lost response.
                        if not self._problem(row,actual):
                            row.update(state='held',acquired=time.time(),reason='verified-resume')
                            self._save(db,row)
                            return row
                        if ('previousBase' in row and
                                not self._problem(dict(row,base=row['previousBase']),actual)):
                            row.update(state='idle',base=row.pop('previousBase'),reason='advance-retry')
                            self._save(db,row)
                            continue
                    if row['state']!='held':
                        raise ValueError('Inspect the interrupted checkout and preserve its contents')
                    if self._problem(row,actual):
                        raise ValueError('Revalidate the interrupted worktree before continuing')
                    return row
            for row in rows:
                if row['state']!='idle' or row['base']!=base or row['project']!=self.project or row['role']!=self.role:
                    continue
                problem = self._problem(row,actual)
                if problem:
                    row.update(state='recovery',reason=problem)
                    self._save(db,row)
                    continue
                row.pop('previousBase',None)
                row.update(**lease,state='held',reason='compatible-idle',acquired=time.time())
                self._save(db,row)
                return row
            # A released slot can follow its product forward. Reserve it
            # before changing any file, and never force a switch.
            advance = None
            for row in rows:
                if (row['state']!='idle' or row['project']!=self.project
                        or row['role']!=self.role or row['base']==base):
                    continue
                problem = self._problem(row,actual)
                if problem:
                    row.update(state='recovery',reason=problem)
                    self._save(db,row)
                    continue
                try:
                    git(self.repo,'merge-base','--is-ancestor',row['base'],base)
                except subprocess.CalledProcessError as error:
                    if error.returncode!=1:
                        raise
                    continue
                advance = dict(row)
                dest = Path(row['path'])
                row.update(**lease,state='creating',reason='advance',previousBase=row['base'],base=base)
                self._save(db,row)
                break
            if advance is None:
                if len(rows)>=self.limit:
                    return dict(state='waiting',reason='capacity',role=self.role)
                uid = uuid4().hex
                dest = child(self.root,'agpk-'+uid+'/'+self.role)
                if dest.exists() or dest in actual:
                    raise ValueError('Unowned checkout collision')
                reason = 'no-compatible-tree' if not rows else 'parallel-or-different-base'
                row = dict(lease,id=uid,base=base,path=str(dest),created=time.time(),state='creating',
                           branch='detached',reason=reason)
                self._save(db,row)
        # Do not hold the global resource database during checkout or filesystem I/O.
        try:
            if advance:
                if self._problem(advance,inventory(self.repo)) or git(self.repo,'rev-parse','HEAD')!=base:
                    raise ValueError('Recheck changed idle checkout or source')
                git(dest,'switch','--detach','--no-overwrite-ignore',base)
            else:
                dest.parent.mkdir(mode=0o700)
                git(self.repo,'worktree','add','--detach','--',str(dest),base)
                row.update(folder=folder_id(dest))
            if self._problem(row,inventory(self.repo)):
                raise ValueError('Verify the new detached checkout')
            row.update(state='held',acquired=time.time())
        except BaseException:
            row.update(state='recovery',reason='creation-interrupted')
            raise
        finally:
            with closing(self.queue.connect()) as db, db:
                self._save(db,row)
        return row

    def release(self,t,uid):
        with closing(self.queue.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row, = [r for r in self._rows(db) if r['id']==uid]
            if row['instance']!=t['instance'] or row['owner']!=t['owner']:
                # A crash after release may leave the previous owner replaying end.
                for prior in db.execute('SELECT event FROM checkout_history WHERE repo=?',(self.key,)):
                    old=json.loads(prior[0])
                    if (old['id']==uid and old['instance']==t['instance'] and old['owner']==t['owner']
                            and old['state']=='idle'):
                        return old
                raise ValueError('Different worktree owner')
            if row['state']=='idle':
                return row
            if row['state']!='held':
                raise ValueError('Inspect the incomplete checkout')
            problem = self._problem(row,inventory(self.repo))
            if problem:
                raise ValueError('Preserve checkout and review '+problem)
            row.update(state='idle',released=time.time(),reason='verified-clean')
            self._save(db,row)
            return row

    def report(self):
        actual = inventory(self.repo)
        with closing(self.queue.connect()) as db:
            rows = self._rows(db)
        paths = {Path(r['path']) for r in rows}
        totals = usage([p for p in paths if p.is_dir() and p.is_relative_to(self.root)])
        for row in rows:
            row['diagnostic'] = self._problem(row,actual) if 'folder' in row else 'unfinished-creation'
        with closing(self.queue.connect()) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS checkout_usage (repo TEXT PRIMARY KEY, at REAL, bytes INTEGER)')
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT at,bytes FROM checkout_usage WHERE repo=?',(self.key,)).fetchone()
            now = time.time()
            db.execute('INSERT OR REPLACE INTO checkout_usage VALUES (?,?,?)',
                       (self.key,now,totals['logicalUniqueBytes']))
        if previous:
            totals.update(previousAt=previous['at'],deltaBytes=totals['logicalUniqueBytes']-previous['bytes'])
        return dict(role=self.role,registered=len(actual),managed=len(rows),limit=self.limit,
                    held=sum(r['state']=='held' for r in rows),idle=sum(r['state']=='idle' for r in rows),
                    recovery=sum(r['state'] in ('creating','recovery') for r in rows),
                    unmanaged=len(set(actual)-paths),rows=rows,
                    usage=totals)

    def retire(self,uid,*,apply=False,preview=None):
        """Remove one released, clean, reproducible checkout. Never prune missing entries."""
        import shutil
        with closing(self.queue.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row,=[r for r in self._rows(db) if r['id']==uid]
            if row['project']!=self.project or row['role']!=self.role or row['state']!='idle':
                raise ValueError('Only a released checkout of this project can be retired')
            path=direct(Path(row['path']))
            if path!=self.root/('agpk-'+uid)/self.role:
                raise ValueError('Wrong worktree location')
            def inspect():
                issue=self._problem(row,inventory(self.repo))
                if issue:
                    raise ValueError('Preserve checkout: '+issue)
                git(self.repo,'merge-base','--is-ancestor',row['base'],'HEAD')
                if git(path,'lfs','ls-files','--name-only'):
                    raise ValueError('Keep LFS checkout until materialization is independently verified')
                # Recheck tracked content without trusting the worktree stat cache.
                for name in git(path,'ls-files','-z').split(chr(0))[:-1]:
                    file=child(path,name)
                    if not file.is_file() or file.stat().st_nlink!=1 or git(
                            path,'hash-object','--no-filters','--',name)!=git(path,'rev-parse',':'+name):
                        raise ValueError('Keep transformed, linked or changed checkout')
                measured=usage([path])
                if measured['skipped']:
                    raise ValueError('Incomplete checkout coverage')
                return measured
            plan=dict(id=uid,reason='verified-idle',usage=inspect(),record=row)
            token=sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
            if not apply:
                return dict(plan,preview=token)
            if token!=preview or inspect()!=plan['usage']:
                raise ValueError('Repeat checkout inspection')
            before=shutil.disk_usage(self.root).free
            row.update(state='retiring',preview=token,usage=plan['usage'])
            self._save(db,row)
            db.commit()
            git(self.repo,'worktree','remove','--',str(path))
            if path.exists() or path in inventory(self.repo):
                raise ValueError('Review interrupted checkout removal')
            row.update(state='retired',freeBytesDelta=shutil.disk_usage(self.root).free-before)
            self._save(db,row)
            db.execute('DELETE FROM checkout_pool WHERE id=? AND repo=?',(uid,self.key))
            return row

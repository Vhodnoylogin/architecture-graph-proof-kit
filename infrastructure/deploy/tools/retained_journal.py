"""Retain pre-isolation drafts exactly, including staged rows. No implied attribution."""
from pathlib import Path
import shutil

from workspace_layout import child, read, write


def retain(store):
    db = store.native
    changes = db._working_changes()
    if not changes:
        return None
    position = db.retained_position()
    if position['base'] != store.point_at('HEAD'):
        raise ValueError('Reconcile the original Git and Dolt checkpoint first')
    area = child(store.local,'retained-journals/'+store.pid+'/'+position['staged']+'-'+position['working'])
    backup = area/'repository'
    receipt = area/'retained.json'
    if not receipt.exists():
        # No DB writes while holding the project save lock. Avoid transport caches.
        from tempfile import TemporaryDirectory
        area.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=area) as tmp:
            copy = Path(tmp)/'repository'
            shutil.copytree(db.repo,copy,ignore=shutil.ignore_patterns('git-remote-cache'))
            from copy import copy as duplicate
            saved = duplicate(db)
            saved.repo = copy
            if saved.retained_position()!=position or db.retained_position()!=position:
                raise ValueError('Mixed draft moved during backup')
            saved._validate()
            if not backup.exists():
                copy.rename(backup)
        write(receipt,dict(roots=position,changes=changes,project=store.pid,
                           state='unassigned',journal=store.git('rev-parse','HEAD').stdout.strip()))
    from copy import copy as duplicate
    saved = duplicate(db)
    saved.repo = backup
    if (read(receipt)['roots']!=position or saved.retained_position()!=position
            or db.retained_position()!=position):
        raise ValueError('Recheck retained rows before migration')
    # Preserve both the independent database and native stash. No broad commit.
    db._run('stash')
    db.assert_clean()
    if db.head()!=position['base'] or saved.retained_position()!=position:
        raise ValueError('Reconcile retained working set')
    return str(receipt)


def inventory(store):
    from copy import copy
    area = child(store.local,'retained-journals/'+store.pid)
    for path in sorted(area.glob('*/retained.json')):
        data = read(path)
        saved = copy(store.native)
        saved.repo = child(path.parent,'repository')
        if saved.retained_position()!=data['roots']:
            raise ValueError('Retained journal integrity mismatch')
        yield saved, data, path


def reserved_ids(store, start):
    for saved, data, path in inventory(store):
        for layer in ('STAGED','WORKING'):
            for table in ('decisions','decision_events'):
                rows, = saved._queries([f"SELECT MAX(id) AS n FROM {table} AS OF '{layer}' WHERE id > {start} AND id < {start+1000000}"])
                if rows[0].get('n'):
                    yield rows[0]['n']

"""Discover session-owned temporary groups and reuse the task cleanup transaction."""
import subprocess

from workspace_layout import direct, read
from workspace_storage import scan, TRANSIENT
from workspace_task import Task, session_id


def inventory(layout,session,*,apply=False,selected=None):
    owner = session_id(session)
    base = direct(layout.paths['tmp'])
    state = direct(layout.paths['state']/'tasks')
    rows = []
    for path in sorted(state.glob('*.json')):
        try:
            stored = read(path)
            if not isinstance(stored,dict) or stored.get('owner')!=owner:
                continue
            task = Task(layout,path.stem,session)
            row = dict(task=task.id,action='retained')
            if selected and task.id!=selected:
                continue
            with task.locked():
                t=task.load()
                if t['phase']=='done':
                    continue
                row.update(phase=t['phase'],objective=t['objective'],groups=[])
                if t['phase']=='starting':
                    row['reason']='resume-start'
                    rows.append(row)
                    continue
                root=task.root(t)
                row['path']=str(root)
                files=scan(root)
                indexed=set()
                for name,group in t['groups'].items():
                    indexed.update(group['files'])
                    row['groups'].append(dict(path=str(root/name),category=group['category'],
                        temporary=group['category'] in TRANSIENT,purpose=group['purpose'],
                        recipe=group.get('recipe'),held=bool(group.get('hold') or group.get('expires')),
                        count=len(group['files']),bytes=sum(v[4] for v in group['files'].values()),
                        changed=any(files.get(k)!=v for k,v in group['files'].items())))
                row.update(logicalBytes=sum(v[4] for v in files.values()),
                           unclassified=sorted(files.keys()-indexed))
                ready = (t['phase']=='active' and t.get('verified') and t.get('savedJournal') and t.get('cleanupRequested')
                         and t['verified'].get('journal')=='@journal/task-'+t['instance']
                         and not row['unclassified'] and any(g['temporary'] for g in row['groups']))
            if not ready:
                row['reason']='inspect-unclassified-or-resume-task'
            else:
                plan=task.end(maintenance=True)
                if plan.get('retained') or not plan.get('remove'):
                    row['reason']='retention-or-reference'
                else:
                    row.update(action='eligible',eligibleBytes=plan['logicalBytes'],
                               allocatedBytes=plan['allocatedBytes'])
                    if apply:
                        receipt=task.end(apply=True,maintenance=True)
                        if 'removed' in receipt:
                            row.update(action='finished',phase='done',removed=len(receipt['removed']),
                                       uncertain=receipt['uncertain'],freeBytesDelta=receipt['freeBytesDelta'])
                        else:
                            row.update(action='retained',reason='changed-preview')
            rows.append(row)
        except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as error:
            rows.append(dict(task=path.stem,action='retained',reason=str(error)))
    return dict(project=layout.project,root=str(base),tasks=rows,applied=apply,
                eligibleBytes=sum(r.get('eligibleBytes',0) for r in rows if r['action']=='eligible'))

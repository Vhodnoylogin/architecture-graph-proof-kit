"""Session inventory and explicit project maintenance of owner-released tasks."""
import subprocess

from workspace_layout import direct, read
from workspace_storage import scan, TRANSIENT
from workspace_task import Task, session_id, cleanup_digest


def _inspect(task, project, apply):
    row = dict(task=task.id,action='retained')
    with task.locked():
        t = task._bound_record() if project else task.load()
        if t['phase']=='done':
            return None
        own = task.owner==t['owner']
        row.update(phase=t['phase'],own=own,groups=[])
        if own:
            row['objective']=t['objective']
        if t['phase']!='active':
            row['reason']='resume-start' if t['phase']=='starting' else 'owner-recovery'
            return row
        root=task.root(t)
        row['path']=str(root)
        release=t.get('cleanupRequested')
        released=bool(release and release==cleanup_digest(t) and t.get('savedJournal')
                      and t.get('verified',{}).get('journal')=='@journal/task-'+t['instance'])
        # Do not scan another session's live files or export its commands.
        files=scan(root) if own or released else None
        indexed=set()
        for name,group in t['groups'].items():
            indexed.update(group['files'])
            item=dict(category=group['category'],temporary=group['category'] in TRANSIENT,
                      held=bool(group.get('hold') or group.get('expires')),
                      count=len(group['files']),bytes=sum(v[4] for v in group['files'].values()))
            if own:
                item.update(path=str(root/name),purpose=group['purpose'],recipe=group.get('recipe'))
            if files is not None:
                item['changed']=any(files.get(k)!=v for k,v in group['files'].items())
            row['groups'].append(item)
        row['registeredBytes']=sum(item['bytes'] for item in row['groups'])
        if files is None:
            return dict(row,reason='owner-active-or-unreleased')
        extra=files.keys()-indexed
        row.update(logicalBytes=sum(v[4] for v in files.values()),unclassifiedCount=len(extra))
        if own:
            row['unclassified']=sorted(extra)
        if extra or not released or not any(g['temporary'] for g in row['groups']):
            return dict(row,reason='inspect-unclassified-or-resume-task')
        if any(g['changed'] for g in row['groups']):
            return dict(row,reason='changed-files')
    # Recheck the identical request under the task and project writer locks.
    ticket = release if project else None
    plan=task.end(maintenance=True,project_request=ticket)
    if plan.get('retained') or not plan.get('remove'):
        return dict(row,reason='retention-or-reference')
    row.update(action='eligible',eligibleBytes=plan['logicalBytes'],allocatedBytes=plan['allocatedBytes'])
    if apply:
        receipt=task.end(apply=True,maintenance=True,project_request=ticket)
        if 'removed' in receipt:
            row.update(action='finished',phase='done',removed=len(receipt['removed']),
                       uncertainCount=len(receipt['uncertain']),freeBytesDelta=receipt['freeBytesDelta'])
            if own:
                row['uncertain']=receipt['uncertain']
        else:
            row.update(action='retained',reason='changed-preview')
    return row


def inventory(layout,session,*,apply=False,selected=None,project=False):
    owner=session_id(session)
    base=direct(layout.paths['tmp'])
    state=direct(layout.paths['state']/'tasks')
    rows=[]
    known=set()
    if project:
        from workspace_layout import active
        if not active(layout.project):
            raise ValueError('Select an activated project')
        layout.require_current()
    for path in sorted(state.glob('*.json')):
        own=False
        try:
            stored=read(path)
            if isinstance(stored,dict) and stored.get('project')==layout.project:
                if stored.get('phase')!='done' and isinstance(stored.get('instance'),str):
                    known.add(stored['instance'])
                own=stored.get('owner')==owner
            if not (project or own) or (selected and path.stem!=selected):
                continue
            if stored.get('phase')=='done' and stored.get('project')==layout.project:
                continue
            row=_inspect(Task(layout,path.stem,session),project,apply)
            if row:
                rows.append(row)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RuntimeError,subprocess.SubprocessError) as error:
            if project or own:
                reason=str(error) if own else 'busy-or-unverified'
                rows.append(dict(task=path.stem,action='retained',reason=reason))
    unowned=[]
    if project and not selected:
        unowned=sorted(str(entry) for entry in base.iterdir() if entry.name not in known)
    return dict(project=layout.project,root=str(base),tasks=rows,applied=apply,
                scope='project' if project else 'session',unowned=unowned,
                eligibleBytes=sum(r['eligibleBytes'] for r in rows if r['action']=='eligible'))

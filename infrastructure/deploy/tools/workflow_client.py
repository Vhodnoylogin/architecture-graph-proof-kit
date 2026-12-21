"""Resolve client writes by destination, independently of the prompt's selected subject."""
from pathlib import Path, PurePosixPath
from graph_layout import SNAPSHOT, OLD_SNAPSHOT
import re
import shlex

from workspace_layout import active, git
from workspace_task import Task, session_id
from workspace_monitor import _owned
from product_source_graph import _supporting_path
from workflow_entry import ERRORS, policies, guidance, validate, checkout_for
import cycle_supervisor as supervisor


def routes(layout, session):
    policy = policies(layout.paths['journal'],layout.project)
    roots = {layout.paths[p]:p for p in layout.manifest['products'] if policy.get(p,{}).get('workflow',1)>=3}
    tasks = list(_owned(layout,session_id(session))) if session else []
    for task in tasks:
        role=task.get('worktreeRole')
        if role in roots.values() and task.get('checkout',{}).get('path'):
            roots[Path(task['checkout']['path'])]=role
    if supervisor._database_exists(None):
        for target in supervisor.protected_targets():
            if (target['repo']==supervisor._path(layout.paths['journal']) and target['project']==layout.project
                    and policy.get(target['product'],{}).get('workflow',1)>=3):
                roots.setdefault(Path(target['checkout']),target['product'])
    return policy,roots,tasks


def brief(layout,session):
    from workspace_clients import identity,registry
    policy,roots,tasks=routes(layout,session)
    subject=registry(layout.project).get('expectedClients',{}).get(identity(session))
    selected={subject} | {p for t in tasks for p in t.get('products',[])}
    if not selected.intersection(policy):
        selected.update(set(policy).intersection(layout.manifest['products']))
    notes=[]
    for p in sorted(set(policy)&selected):
        rule=guidance(policy[p],p)
        note=f"{p} Workflow {rule['workflow']}. "+rule.get('next','Use the assigned checks.')
        note+=' '+rule.get('after','')
        if p in roots.values():
            from workflow_entry import deferred
            if deferred(layout,p):
                note+=' Unverified history exists. Review knowledge/workflow-debt/'+p+' and retry preflight.'
            for t in tasks:
                e=t.get('workflowEntry',{}).get(p)
                if e:
                    note+=' '+t['id']+' last preflight: '+e['status']+' (rechecked on write).'
        notes.append(note)
    return '\n'.join(notes)


def targets(data):
    payload=data.get('tool_input',{})
    tool=data.get('tool_name')
    if tool=='apply_patch':
        text=payload if isinstance(payload,str) else next((payload[k] for k in ('patch','input','command','patchText')
                                                          if isinstance(payload.get(k),str)), '')
        names=re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$',text,re.M)
        if not names:
            raise ValueError('Use explicit patch paths')
        return [name.strip() for name in names]
    if tool in ('Edit','Write','MultiEdit'):
        return [payload['file_path']]
    if supervisor.command_tool(tool):
        command=payload.get('command',payload.get('cmd',''))
        if isinstance(command,list):
            command=' '.join(command)
        if re.fullmatch(r'(?i)(?:git (?:status|diff|log|show|commit)|Get-Content|rg|cat)(?: [^;&|<>\r\n]*)?',command):
            return []
        if re.search(r'(?i)\b(?:set-content|add-content|out-file|remove-item|move-item|copy-item|new-item|'
                     r'rename-item|tee-object|writeall\w*|write_text|write_bytes|unlink|replace_file|'
                     r'apply_patch|touch|rm|mv|cp|tee|truncate|patch|sed\s+-\w*i|del|erase)\b|'
                     r'(?<![=])>|\bopen\s*\([^)]*,\s*["\x27][wax+]|\bgit\b.*\b(?:restore|apply|checkout|reset|clean|merge|rebase|switch)\b',command):
            return None
    return []


def enforce(layout, session, data):
    names=targets(data)
    if names==[]:
        return
    policy,roots,tasks=routes(layout,session)
    if names is None:
        # Straight-line shell writes have a single destination. Resolve it like an editor
        # target. Compound or dynamic commands cannot safely inherit that classification.
        payload=data.get('tool_input',{})
        cmd=payload.get('command',payload.get('cmd',''))
        if isinstance(cmd,str) and not re.search(r'[;&|`$<>\r\n]',cmd):
            words=shlex.split(cmd,posix=False)
            if words and words[0].lower() in ('set-content','add-content','out-file','new-item','touch'):
                i=2 if len(words)>1 and words[1].lower() in ('-path','-literalpath','-filepath') else 1
                if len(words)>i and not words[i].startswith('-') and not re.search(r'[,?*\[\]]',words[i]):
                    if words[0].lower()!='touch' or len(words)==2:
                        names=[words[i].strip(chr(34)+chr(39))]
    if names is None:
        return 'For shared writes declare destinations with workspace.py claim before running the command.'
    payload=data.get('tool_input')
    cwd=Path((payload.get('workdir') if isinstance(payload,dict) else None) or data['cwd'])
    grouped={}
    destinations=[]
    note=None
    for name in names:
        if not cwd.is_absolute() or not name:
            raise ValueError('Supply the absolute working directory and target')
        path=(cwd/name).resolve()
        if (path.is_relative_to(layout.paths['journal'].parent/'local/product-authority')
                or path.is_relative_to(layout.paths['journal']/'projects'/layout.project/'knowledge/owner-approvals')):
            raise ValueError('Only the owner manages trusted approval keys and legacy pins')
        destinations.append(path)
        if not roots:
            continue
        matches=[root for root in roots if path.is_relative_to(root)]
        if not matches:
            target=supervisor.matching_checkout(path,[dict(product=p,checkout=str(r),repo=str(layout.paths['journal']),
                project=layout.project) for r,p in roots.items()])
            if not target:
                continue
            root=Path(target['checkout'])
            roots[root]=target['product']
        else:
            root=max(matches,key=lambda v:len(v.parts))
        rel=path.relative_to(root).as_posix()
        if not _supporting_path(PurePosixPath(rel)):
            grouped.setdefault(root,[]).append(rel)
    for root,files in grouped.items():
        product=roots[root]
        reason='Start the affected product, formalize requirements and run workspace.py preflight'
        for state in tasks:
            if state['phase']!='active' or product not in state.get('products',[]):
                continue
            try:
                current=Task(layout,state['id'],session).load()
                if current['phase']!='active' or current.get('request'):
                    continue
                from product_authority import TASK_SELECTOR
                token=TASK_SELECTOR.set(current['id'])
                try:
                    status=validate(layout,current,product,root,files)
                finally:
                    TASK_SELECTOR.reset(token)
                if status=='unverified':
                    note='Unverified development. Preserve the outstanding obligations and rerun preflight.'
                break
            except ERRORS as exc:
                reason='Stale or invalid workflow entry. '+str(exc)
        else:
            raise ValueError(product+' W'+str(policy[product]['workflow'])+': '+reason)
    from workspace_claims import reserve
    reserve(layout,session,destinations)
    return note


def check(repo, project, data):
    layout=active(project)
    if layout:
        return enforce(layout,data.get('session_id'),data)
    # Older installs without an active workspace still have enrolled product targets.
    # A host database may exist for an entirely different project. A passive
    # hook outside a journal has no product scope to resolve.
    from layout import project_relative
    if not (Path(repo)/project_relative(project)).is_dir() or not supervisor._database_exists(None):
        return
    if supervisor.command_tool(data.get('tool_name')) and targets(data)==[]:
        return
    eligible=[r for r in supervisor.protected_targets() if (r['repo'],r['project'])==
              (supervisor._path(repo),project)]
    if not eligible:
        return
    names=targets(data)
    if names==[]:
        return
    policy=policies(repo,project)
    for target in eligible:
        if policy.get(target['product'],{}).get('workflow',1)<3:
            continue
        if names is None:
            return
        for name in names:
            path=(Path(data['cwd'])/name).resolve()
            if path.is_relative_to(Path(target['checkout'])) and not _supporting_path(
                    PurePosixPath(path.relative_to(target['checkout']).as_posix())):
                session=data.get('session_id')
                reason=supervisor.plan_admission(repo,project,target,supervisor._session(session),session_id=session)
                if reason:
                    raise ValueError(reason)


def completion(layout,state):
    """Do not treat a workspace observation as implementation verification."""
    from importlib import import_module
    gate=import_module('product-gate')
    repo,pid=layout.paths['journal'],layout.project
    policy=policies(repo,pid)
    for p in state['products']:
        if policy.get(p,{}).get('workflow',1)<3:
            continue
        root=checkout_for(layout,state,p)
        base=state['context']['contexts'][p]['commit']
        head=git(root,'rev-parse','HEAD')
        if head==base:
            continue
        changed=git(root,'diff','--name-only','--no-renames','-z',base,head).split(chr(0))
        if all(not n or _supporting_path(PurePosixPath(n)) or n in (SNAPSHOT,OLD_SNAPSHOT)
               for n in changed):
            continue
        entry=state.get('workflowEntry',{}).get(p,{})
        if entry.get('baseline')!=base:
            raise ValueError(p+': implementation without preflight. Preserve the draft and requalify from baseline')
        if entry['status']=='unverified':
            from workflow_entry import deferred
            if not any(row['path']==entry.get('revisionDebt') and row['implementationCommit']==head
                       and row['baseline']==base for row in deferred(layout,p)):
                raise ValueError(p+': use retain-revision and save the exact draft SHA with the debt')
            continue
        if entry['status']!='model-checked':
            raise ValueError(p+': preflight incomplete')
        view=gate.Checkout(root)
        revision,sources=gate.verify_saved(view,repo,pid,p,[head])
        selected,receipt=gate.selected_documents(repo,pid,entry['reference'])
        gate.check_commit_plan(repo,pid,root,sources[head],entry['reference'],source_graph_plan=selected)

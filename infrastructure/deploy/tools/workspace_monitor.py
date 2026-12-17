"""Read-only, session-scoped diagnostics. Missing evidence does not stop other tasks."""
import time
from graph_layout import SNAPSHOT, OLD_SNAPSHOT
import subprocess
from host_resources import process_identity
from workspace_layout import direct, read, key
from workspace_task import session_id, Task
from workspace_storage import scan


def journal_findings(project, envelope, head):
    """Use the saved graph only for its own project and exact revision."""
    if envelope.get('project') != project:
        return [('foreign-graph','Restore the graph binding for '+project)]
    if envelope.get('journalCommit') != head:
        return [('stale-graph','Refresh the graph after verifying the branch and saved journal')]
    graph = envelope['graph']
    index = graph.get('journalGraph')
    if index is None:
        return [('journal-not-indexed','Prepare the project journal index for '+project)]
    if index['project'] != project:
        return [('foreign-journal','Rebuild the journal projection for '+project)]
    rows = [(issue['code'],str(issue.get('node') or issue.get('source'))+
             ' — verify the source and its pin before relying on this evidence')
            for issue in index['issues']]
    return rows


def report(layout,session=None,now=None):
    now = time.time() if now is None else now
    owner = session_id(session) if session else None
    rows, known = [],set()
    def add(task,code,repair):
        rows.append(dict(task=task,code=code,repair=repair))
    try:
        snapshot = layout.audit()
        issues = snapshot['issues']
        for name,repo in snapshot['repos'].items():
            if repo['changes'] and owner is None:
                add(None,'pending-git','Review staged and unstaged changes for '+name)
        from federated_graph import local_store
        store = local_store(layout.paths['journal'],layout.project,layout.paths.get('graph'))
        current = store.current()
        if not current:
            add(None,'stale-graph','Refresh the graph after verifying the branch and saved journal')
        else:
            for code,repair in journal_findings(layout.project,store.get(current),snapshot['repos']['journal']['head']):
                add(None,code,repair)
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError) as exc:
        issues = [str(exc)]
    for issue in issues:
        add(None,'stale-entrypoint-or-binding','Check layout audit before activating: '+issue)
    folder = direct(layout.paths['state']/'tasks')
    for path in folder.glob('*.json'):
        t = {}
        try:
            t = read(path)
            known.add(key(t['instance']))
            if owner and owner != t['owner']:
                continue
            tid = t['id']
            for item in t.get('reviews',{}).values():
                if item['status']=='revision-requested':
                    add(tid,'local-revision-requested','Address the blocking findings before a new proposal')
                elif item['status']!='pending-review':
                    add(tid,'local-review-incomplete',item.get('repair','Read the retained agent attempt and review or retry')
                        if t['phase']=='active' and not t.get('request') else 'Retain the receipt and use a follow-up task')
                else:
                    add(tid,'primary-review-needed','Review the exact proposal and qualify its applied bytes')
            if t['phase']=='done':
                if not t.get('receipt'):
                    add(tid,'missing-receipt','Read back the saved result and repair its receipt')
                continue
            if t.get('checkout',{}).get('state')=='waiting':
                add(tid,'checkout-queued','Use resume after another lease ends')
                continue
            add(tid,'unfinished','Resume the recorded task with its original identity')
            from workflow_entry import policies,checkout_for,ERRORS,validate
            try:
                policy=policies(layout.paths['journal'],layout.project)
                for product in t.get('products',[]):
                    if policy.get(product,{}).get('workflow',1)<3:
                        continue
                    from product_source_graph import _supporting_path
                    from pathlib import PurePosixPath
                    from workspace_layout import git
                    checkout=checkout_for(layout,t,product)
                    base=t['context']['contexts'][product]['commit']
                    changed=git(checkout,'diff','--name-only','--no-renames','-z',base).split(chr(0))
                    changed+=git(checkout,'ls-files','--others','--exclude-standard','-z').split(chr(0))
                    names=[name for name in changed if name and not _supporting_path(PurePosixPath(name))
                           and name not in (SNAPSHOT,OLD_SNAPSHOT)]
                    entry=t.get('workflowEntry',{}).get(product,{})
                    if entry.get('status')=='prepare':
                        add(tid,'workflow-prepare',product+': complete the model and inspect preflight results')
                    if entry.get('status')=='unverified':
                        add(tid,'unverified-model',product+': inspect proof-debt and rerun preflight')
                    if names:
                        if not entry or entry['status']=='prepare':
                            add(tid,'source-before-model',product+': preserve draft and requalify from clean baseline')
                        elif git(checkout,'rev-parse','HEAD')==base:
                            validate(layout,t,product,checkout,names)
                        else:
                            add(tid,'implementation-readback',product+': check exact commit evidence at end')
            except ERRORS as exc:
                add(tid,'workflow-recheck',str(exc))
            if t['phase']=='cleaning':
                add(tid,'incomplete-cleanup','Repeat end. For a newer generation run recheck and inspect the updated preview')
            if t.get('runner') and process_identity(t['runner'][0]) != t['runner'][1]:
                add(tid,'interrupted-run','Review resource leases before resuming')
            if not t.get('cleanup') and not t.get('verified'):
                add(tid,'result-pending','Save verified graph evidence and run end')
            for p in t['processes']:
                if 'code' not in p and not (t.get('runner') and
                        process_identity(t['runner'][0])==t['runner'][1]):
                    add(tid,'orphan-process' if process_identity(p['pid']) == p['start'] else 'interrupted-run',
                        'Inspect the process identity and queue before resume')
            if session and t['phase']=='active':
                task = Task(layout,tid,session)
                root = task.root(task.load())
                pending = set(scan(root)) - {k for g in t['groups'].values() for k in g['files']}
                if pending:
                    add(tid,'unclassified','Register groups, preserve unique data and preview again')
        except (OSError,ValueError,KeyError,TypeError) as exc:
            if not owner or (isinstance(t,dict) and t.get('owner')==owner):
                add(path.stem,'inventory-unavailable','Recheck inventory: '+str(exc))
    if not owner:
        for entry in direct(layout.paths['tmp']).iterdir():
            if entry.name not in known:
                add(None,'orphan-workspace','Inspect ownership and preserve '+entry.name)
    elif not any(t['phase']=='active' for t in _owned(layout,owner)):
        add(None,'no-active-task','Use start before substantive work')
    return rows


def _owned(layout,owner):
    # A corrupt record remains visible to the operator. It cannot obscure
    # a different task's context or prevent a new prompt from being read.
    for path in direct(layout.paths['state']/'tasks').glob('*.json'):
        try:
            item = read(path)
            if (isinstance(item,dict) and item.get('owner')==owner
                    and isinstance(item.get('id'),str)
                    and item.get('phase') in ('starting','active','cleaning')):
                yield item
        except (OSError,ValueError,TypeError):
            continue


def observe_work(repo,project,client,data):
    """An advisory when the hook sees substantive work without an active workspace."""
    import chat_activity
    from workspace_layout import active
    from pathlib import Path
    layout = active(project)
    if not layout or layout.paths['journal'] != Path(repo).resolve():
        return
    owner = session_id(data.get('session_id'))
    for entry in _owned(layout,owner):
        if entry['phase']=='active':
            return
    chat_activity.observe(repo,project,client,data,'workspace',
                          result=dict(task='',event='work-without-start'))
    return 'AGPK saw no active task for this session. Use workspace.py start or resume before continuing.'


def brief(layout,session):
    # Prompt path reads small task metadata only. A full audit is an explicit command.
    owner = session_id(session)
    hint = (' Register temporary files and directories. Inspect with workspace.py --project '
            + layout.project + ' temporary. Add --all-sessions for project scope. Use --apply only for requested cleanup.')
    notes = []
    for t in _owned(layout,owner):
        notes.append(t['id']+' ('+t['phase']+')')
        if len(notes)==6:
            break
    if notes:
        return 'AGPK unfinished tasks: '+', '.join(notes)+'. Inspect status, resume or checkpoint and end.' + hint
    return 'AGPK workspace active. Use workspace.py start before substantive work and end after readback.' + hint

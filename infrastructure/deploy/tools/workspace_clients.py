"""Observe output from the selected project hook. No background task or chat control."""
from hashlib import sha256
from pathlib import Path
import re
import uuid
import subprocess
import sqlite3

from resource_manager import host_state
from workspace_layout import active, child, direct, git, read, session_issue, write


def identity(value):
    if not isinstance(value,str) or not value.strip() or len(value)>256:
        raise ValueError('Use a nonempty session ID')
    return sha256(value.encode()).hexdigest()


def transition(layout, current, clients):
    """Inherit hashed session keys unless the caller supplies a replacement."""
    if clients is not None:
        return expected(layout, clients)
    saved = current.get('expectedClients', {})
    if not isinstance(saved, dict) or any(
            not isinstance(k, str) or not re.fullmatch('[0-9a-f]{64}', k) for k in saved):
        raise ValueError('Invalid session digest. Supply a replacement clients map')
    return _validated(layout, saved, lambda digest: digest)


def expected(layout, clients):
    return _validated(layout, clients, identity)


def _validated(layout, clients, encode):
    if not isinstance(clients,dict):
        raise ValueError('Map each client session to its product or journal subject')
    result = {}
    for session, subject in clients.items():
        if not isinstance(subject,str) or not (subject in layout.manifest['products']
                or subject.startswith('@journal/') and len(subject)>9):
            raise ValueError('Unknown migration subject. Review the destination and supply a replacement clients map')
        result[encode(session)] = subject
    return result


def registry(project):
    return read(direct(host_state()/'workspaces'/(project+'.json')))


def receipt(layout, route, key):
    epoch = str(uuid.UUID(route['activationId']))
    return child(layout.paths['state'],'client-prompts/'+epoch+'/'+key+'.json')


def attempt(project,data,issue):
    """Invalidate a previous success even if this hook exits during graph lookup."""
    if not data.get('session_id'):
        return
    layout = active(project)
    if not layout:
        return
    route = registry(project)
    key = identity(data['session_id'])
    if key in route.get('expectedClients',{}):
        write(receipt(layout,route,key),dict(problem=issue or 'prompt-started-no-output'))


def observe(repo, project, data, context):
    """Called only for rendered prompt context under the shared route lease."""
    if not data.get('cwd') or not data.get('session_id'):
        return
    layout = active(project)
    if not layout or layout.paths['journal']!=Path(repo).resolve():
        return
    route = registry(project)
    key = identity(data['session_id'])
    if key not in route.get('expectedClients',{}):
        return
    subject = route['expectedClients'][key]
    if session_issue(repo,project,cwd=data['cwd']):
        return
    if not context or context['product']!=subject:
        attempt(project,data,'subject-mismatch' if context else 'context-unavailable')
        return
    path = receipt(layout,route,key)
    write(path,dict(activation=route['activationId'],session=key,subject=subject,
                    journal=context['journalCommit'],generation=context['generation'],
                    product=context.get('pinnedProductCommit')))


def replace_client(layout, *, previous, replacement, activation, apply=False):
    """Change one roster key, retaining the original draft and every other binding."""
    from workspace_storage import route_lease
    with route_lease(layout.project,exclusive=True):
        layout.require_current()
        route = registry(layout.project)
        roster = route['expectedClients']
        key = identity(replacement)
        if route['activationId']!=activation or previous not in roster or key in roster:
            raise ValueError('Review current activation, original digest and unused replacement ID')
        summary = dict(previous=previous,replacement=key,subject=roster[previous])
        if apply:
            roster[key] = roster.pop(previous)
            route['activationId'] = str(uuid.uuid4())
            route.setdefault('clientTransitions',[]).append(dict(summary,activation=activation))
            write(direct(host_state()/'workspaces'/(layout.project+'.json')),route)
        return dict(summary,activation=route['activationId'],applied=apply)


_UNSPECIFIED = object()


def status(layout, *, cwd=_UNSPECIFIED, clientProject=None, handler=None, trusted=None):
    from workspace_storage import route_lease
    from federated_graph import local_store
    with route_lease(layout.project):
        route = registry(layout.project)
        if layout.machine!=route['machine'] or layout.manifest!=route['manifest']:
            raise ValueError('Use the active project configuration')
        repo = layout.paths['journal']
        issues = []
        if clientProject is not None and clientProject!=layout.project:
            issues.append('project-mismatch')
        if trusted is False:
            issues.append('client-reports-untrusted')
        expected = repo/'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        if not expected.is_file() and (repo/'architecture-lock.json').is_file():
            issues.append('missing-handler')
        if handler is not None and Path(handler).resolve()!=expected.resolve():
            issues.append('different-handler')
        if cwd is not _UNSPECIFIED and (issue:=session_issue(repo,layout.project,cwd=cwd)):
            issues.append(issue)
        if issue:=session_issue(repo,layout.project):
            issues.append(issue)
        errors = (sqlite3.Error,OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError)
        try:
            head = git(repo,'rev-parse','HEAD')
            store = local_store(repo,layout.project,layout.paths.get('graph'))
            generation = store.current()
            saved = store.get(generation) if generation else {}
            pins = {r['id']:r['commit'] for r in saved.get('graph',{}).get('sources',{}).get('products',[])}
            if not generation or not saved:
                issues.append('graph-unavailable')
            elif saved.get('journalCommit')!=head:
                issues.append('journal-sha-mismatch')
        except errors:
            head,generation,pins = None,None,{}
            issues.append('graph-or-journal-unavailable')
        rows = []
        for key,subject in sorted(route.get('expectedClients',{}).items()):
            path = receipt(layout,route,key)
            reasons = list(issues)
            try:
                value = read(path) if path.is_file() else None
                if value is not None and not isinstance(value,dict):
                    raise ValueError()
            except errors:
                value = {'problem':'invalid-receipt'}
            if value is None:
                reasons.append('no-prompt-evidence')
            elif 'problem' in value:
                reasons.append(value['problem'])
            pin = None
            if not subject.startswith('@journal/'):
                try:
                    pin = git(layout.paths[subject],'rev-parse','HEAD')
                    if pins.get(subject)!=pin:
                        reasons.append('product-sha-mismatch')
                except errors:
                    reasons.append('product-unavailable')
            if value is not None and 'problem' not in value and value!=dict(
                    activation=route['activationId'],session=key,subject=subject,
                    journal=head,generation=generation,product=pin):
                reasons.append('stale-receipt')
            events=path.with_suffix('.events')
            try:
                evidence=read(events) if events.is_file() else {}
                from workspace_layout import digest
                config=child(repo.parent,'.codex/hooks.json')
                if evidence and (not config.is_file() or evidence.get('definition')!=digest(config)):
                    evidence={'issue':'changed-definition'}
            except errors:
                evidence={'issue':'unreadable-hook-evidence'}
            missing=[e for e in ('SessionStart','UserPromptSubmit','PreToolUse','Stop',
                                 'beforeFirstTool','queryIntercepted') if evidence.get(e) is not True]
            first = evidence.get('firstTool')
            prompt = first.get('prompt') if isinstance(first,dict) else None
            if isinstance(prompt,dict):
                if (not generation or prompt.get('generation')!=generation or
                        prompt.get('journal')!=head or prompt.get('product')!=pin):
                    missing.append('currentFirstPrompt')
            elif evidence.get('beforeFirstTool'):
                missing.append('firstPrompt')
            if evidence.get('queryIntercepted') and evidence.get('queryGeneration')!=generation:
                missing.append('currentQuery')
            rows.append(dict(session=key,subject=subject,reasons=reasons,hookEvidence=evidence,
                             awaiting=missing,hookCycle='observed' if not missing and not reasons
                             and not evidence.get('issue') and not evidence.get('unmatchedEvent') else 'pending',
                             state='observed' if not reasons else 'pending' if value is None or 'problem' in value else 'stale'))
        return dict(project=layout.project,root=str(layout.root),clients=rows,activation=route['activationId'],
                    expectedHandler=str(expected),issues=issues,generation=generation,
                    status='unconfigured' if not rows else 'observed' if all(
                        row['state']=='observed' for row in rows) else 'awaiting-prompts',
                    evidence='prompt-hook-output-only',clientTrust='verify-in-client',
                    reportedTrust='unknown' if trusted is None else 'trusted' if trusted else 'declined',
                    trustSource=str(repo.parent/'.codex/hooks.json'),desktopDelivery='independent-confirmation-required')

def registered_context(layout, session):
    """Read-only recovery. Never synthesize a prompt, turn or delivery receipt."""
    from workspace_storage import route_lease
    from chat_activity import graph_context
    with route_lease(layout.project):
        route = registry(layout.project)
        if layout.machine != route['machine'] or layout.manifest != route['manifest']:
            raise ValueError('Reload the active workspace')
        subject = route.get('expectedClients',{}).get(identity(session))
        if not subject:
            raise ValueError('Register this client in the active workspace first')
        repo = layout.paths['journal']
        if issue := session_issue(repo,layout.project):
            raise ValueError(issue)
        import session_drafts
        if session_drafts.is_paused(repo,layout.project,session) or session_drafts.route_for_stop(repo,layout.project,session):
            raise ValueError('Inspect the private session route before reading shared context')
        result = graph_context(repo,layout.project,['graph-context',subject],product=subject,automatic=True)
        return dict(root=str(layout.root), journal=str(repo), context=result,
                    delivery='explicit-read', automaticDeliveryConfirmed=False)


def hook_event(repo,project,data,output):
    # This is local hook evidence only. It cannot identify a parent Desktop
    # process, prove UI trust or demonstrate that the user saw the output.
    import json
    from datetime import datetime, timezone
    from workspace_storage import route_lease
    from workspace_layout import digest
    from resource_manager import singleton
    event=data.get('hook_event_name')
    if event not in ('SessionStart','UserPromptSubmit','PreToolUse','Stop') or not data.get('session_id'):
        return
    with route_lease(project):
        layout=active(project)
        if not layout or layout.paths['journal']!=Path(repo).resolve():
            return
        key=identity(data['session_id'])
        route=registry(project)
        if key not in route.get('expectedClients',{}):
            return
        path=receipt(layout,route,key).with_suffix('.events')
        config=child(repo.parent,'.codex/hooks.json')
        if not config.is_file():
            return
        current=digest(config)
        turn=identity(data['turn_id']) if data.get('turn_id') else None
        with singleton('client-events-'+key):
            row=read(path) if path.is_file() else {}
            issue=session_issue(repo,project,cwd=data.get('cwd'))
            if issue or row.get('definition')!=current or event=='SessionStart':
                row=dict(definition=current)
            if issue:
                write(path,dict(row,issue=issue))
                return
            row.pop('issue',None)
            stamp = datetime.now(timezone.utc).isoformat()
            if event=='UserPromptSubmit':
                prompt=receipt(layout,route,key)
                pin=read(prompt) if prompt.is_file() else {}
                prior = row if turn and row.get('turn')==turn else {}
                row=dict(definition=current,turn=turn,SessionStart=row.get('SessionStart',False),
                         rendered=bool(pin.get('activation')==route['activationId'] and
                                       output.get('hookSpecificOutput',{}).get('additionalContext')))
                row['prompts'] = (prior.get('prompts',[])+[dict(at=stamp,journal=pin.get('journal'),
                    generation=pin.get('generation'),product=pin.get('product'),rendered=row['rendered'])])[-16:]
                if prior.get('PreToolUse'):
                    row.update(PreToolUse=True,beforeFirstTool=prior.get('beforeFirstTool',False),
                               firstTool=prior.get('firstTool'),queryIntercepted=prior.get('queryIntercepted',False))
                    for field in ('queryGeneration','unmatchedEvent'):
                        if field in prior:
                            row[field]=prior[field]
                    if prior.get('Stop'):
                        row['Stop']=True
            row['lastEventAt']=stamp
            if event in ('Stop','PreToolUse'):
                if (not turn or row.get('turn')!=turn or not row.get('UserPromptSubmit')
                        or (event=='PreToolUse' and row.get('Stop'))):
                    row['unmatchedEvent']=event
                    write(path,row)
                    return
                if event=='PreToolUse':
                    row.setdefault('firstTool',dict(at=stamp,prompt=(row.get('prompts') or [None])[-1]))
                    row.setdefault('beforeFirstTool',bool(row.get('rendered') and not row.get('Stop')))
                    details=output.get('hookSpecificOutput',{})
                    if details.get('permissionDecision')=='deny':
                        try:
                            result=json.loads(details.get('permissionDecisionReason',''))
                        except (ValueError,TypeError):
                            result=None
                        if (isinstance(result,dict) and result.get('generation') and
                                result.get('product')==route['expectedClients'][key]):
                            row['queryGeneration']=result['generation']
                            row['queryIntercepted']=True
            row[event]=True
            write(path,row)

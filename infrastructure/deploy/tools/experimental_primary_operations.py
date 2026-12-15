"""Explicitly disabled-by-default, non-admitting Codex-only plan experiment."""
from hashlib import sha256
import json
import os
from pathlib import Path

import cycle_supervisor as supervisor
import experimental_chat_history as history
import experimental_decision_task as decision_task
import experimental_split_plan as split
from layout import project_relative
from package_runtime import verify_projection
import product_plan


def enabled(repo, project):
    """Only a machine-local protected config enables these non-admitting operations."""
    local = Path(supervisor._path(repo)).parent / 'local'
    flag = local / 'agpk-experiments' / 'primary-plan.json'
    if not flag.exists():
        return False
    if flag.resolve() != flag or flag.is_symlink() or not flag.is_file() or flag.stat().st_size > 4096:
        raise ValueError('The experimental flag must be a direct protected local file')
    try:
        value = json.loads(flag.read_bytes())
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError('Invalid experimental primary-plan flag') from error
    return (isinstance(value, dict) and type(value.get('version')) is int
            and value == {'version': 1, 'project': project, 'mode': 'non-admitting-primary-plan'})


def save_assignment(repo, project, session, product, checkout, details):
    """Preserve a verified instruction locally without claiming a formal decision."""
    from assignment_source import bind_task
    from workspace_layout import git
    if len(details)!=3:
        raise ValueError('Supply the plan ID, task text and exact direct user quotation')
    task_id,task_text,quote = details
    sessions = Path.home()/'.codex/sessions'
    verify_projection(repo,project)
    src = history.find_direct_quote(sessions,session,quote)
    revision = git(checkout,'rev-parse','HEAD')
    binding = bind_task(sessions,thread=src['thread'],message=src['message'],quote=quote,
                        session=session,project=project,product=product,checkout=str(checkout),
                        task_id=task_id,task_text=task_text,product_commit=revision)
    intents = Path(repo).parent/'local'/'assignment-intake'/project
    decision_task._store_task_intent(intents,binding)
    from workspace_layout import read,child,write
    token = binding['bindingSha256']
    path = child(intents,token+'.request.json')
    draft = dict(version=1,task=task_id,text=task_text,product=product,
                 source=binding['source'],binding=token,productCommit=revision)
    if path.exists() and read(path)!=draft:
        raise ValueError('Review conflicting local assignment')
    write(path,draft)
    return dict(status='assignment-recorded',scope='local',binding=token,
                decision='not-established',admission=False,productCommit=revision,
                next='Use workspace.py assignment for the journal graph. Review release authority separately.')


def intake_only(repo, project):
    from product_authority import configured
    return (not (Path(repo).parent/'intent.json').is_file()
            or configured(repo,project)=={'version':1})


def execute(repo, project, session, product, checkout, op, details):
    if op=='decision' and intake_only(repo,project):
        return save_assignment(repo,project,session,product,checkout,details)
    if op in {'decision', 'prepare-graph'}:
        import primary_model_plan
        primary_model_plan.require_workspace(repo, project, session, product, checkout)
    elif not enabled(repo, project):
        raise ValueError('The non-admitting primary-plan experiment is disabled')
    if len(details) != (4 if op in {'prepare-graph', 'experimental-graph'} else 3):
        raise ValueError('Supply the plan ID, task text, exact direct user quotation and graph draft if needed')
    task_id, task_text, quote = details[:3]
    sessions = Path.home() / '.codex' / 'sessions'
    verify_projection(repo, project)
    src = history.find_direct_quote(sessions, session, quote)
    context = {'session': session, 'product': product, 'checkout': checkout, 'sessions': sessions,
               'source': src, 'task_id': task_id, 'task_text': task_text}
    if op in {'decision', 'experimental-decision'}:
        decision = decision_task.record(repo, project, **context)
        import primary_model_plan
        primary_model_plan.remember(repo, project, context, decision)
        return decision if op == 'decision' else {'experiment': 'non-admitting', **decision}
    if op in {'prepare-graph', 'experimental-graph'}:
        import experimental_task_graph
        name = details[3]
        if not isinstance(name, str) or not supervisor.ID.fullmatch(name) or ':' in name:
            raise ValueError('Use a graph draft identifier')
        draft = supervisor.draft_directory(Path(repo), project) / (name + '.json')
        return experimental_task_graph.record(repo, project, draft=draft, **context)
    context['plan_id'] = task_id
    if op == 'experimental-plan':
        prepared = split.prepare(repo, project, **context)
        receipt = product_plan.prove_prepared(repo, project, prepared)
        split.check(repo, project, receipt, **context)
        verify_projection(repo, project)
        path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (task_id + '.experimental-receipt.json')
        if path.parent.resolve() != path.parent or path.is_symlink():
            raise ValueError('The experimental receipt path must be direct')
        raw = (json.dumps(receipt, sort_keys=True, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf8')
        try:
            with path.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if path.read_bytes() != raw:
                raise ValueError('This experimental plan already has a different receipt')
        digest = sha256(raw).hexdigest()
        target = supervisor._target(repo, project, product, checkout)
        with supervisor.database() as db:
            supervisor._record(db, target, 'experimental-primary-model', 'plan', 'passed',
                               receipt['productCommit'], digest, None, session_id=session)
        import experimental_session_admission
        experimental_session_admission.remember(repo, project, context, digest)
        return {'status': 'proved', 'experiment': 'non-admitting', 'admission': False,
                'receiptSha256': digest, 'receipt': str(path), 'checks': receipt['checks']}
    if op == 'experimental-rebind':
        path = Path(repo) / project_relative(project) / product_plan.DIRECTORY / (task_id + '.experimental-receipt.json')
        raw, _ = product_plan._document(repo, project, path, '.experimental-receipt.json')
        import experimental_session_admission
        receipt = json.loads(raw)
        if experimental_session_admission.enabled(repo, project):
            context['_allow_dirty'] = True
            head = supervisor._git(checkout, 'rev-parse', '--verify', 'HEAD').decode('ascii').strip()
            if head != receipt['productCommit']:
                result = experimental_session_admission.rebind_committed(repo, project, context, receipt)
            else:
                result = split.rebind_same_task(repo, project, receipt, coordinator_assessment='same-task', **context)
        else:
            result = split.rebind_same_task(repo, project, receipt, coordinator_assessment='same-task', **context)
        experimental_session_admission.remember_rebinding(repo, project, context, result)
        return {'experiment': 'non-admitting', **result}
    raise ValueError('Unknown experimental primary-plan operation')

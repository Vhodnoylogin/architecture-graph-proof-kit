"""Observe prompts and handle explicit AGPK requests from a client."""
import argparse
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cycle_supervisor as monitor
import chat_activity
import product_bootstrap


def deny(reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                   'permissionDecisionReason': reason}}


def explicit_command(data):
    if data.get('hook_event_name') != 'PreToolUse' or not monitor.command_tool(data.get('tool_name')):
        return None
    payload = data.get('tool_input')
    command = payload.get('command') if isinstance(payload, dict) else None
    if isinstance(command, str) and command.startswith(product_bootstrap.PREFIX):
        return command
    return None


def handle(repo, project, client, data, *, prompt_product=None):
    event = data.get('hook_event_name')
    command = explicit_command(data)
    # Session recovery always uses its original draft location. Never redirect
    # a write to another journal based on a thread ID or the caller's cwd.
    import session_control
    request = None
    if event == 'UserPromptSubmit' and session_control.stop_requested(data.get('prompt')):
        return _handle(repo, project, client, data, prompt_product=prompt_product, request=request)
    if command is not None:
        try:
            request = product_bootstrap.request(command)
        except ValueError:
            return deny('AGPK request rejected: send one JSON array after AGPK as the entire command. '
                        'For example, AGPK ["enrolled-products"]. The command may use up to 4096 characters.')
        if request and request[0] in {'session-save-stop','session-resume','session-status','session-restore','session-rebind'}:
            return _handle(repo, project, client, data, prompt_product=prompt_product, request=request)
    if event not in ('SessionStart','UserPromptSubmit','PreToolUse'):
        return _handle(repo, project, client, data, prompt_product=prompt_product, request=request)
    from contextlib import ExitStack
    from workspace_layout import session_issue
    from workspace_storage import route_lease
    with ExitStack() as stack:
        try:
            stack.enter_context(route_lease(project))
            issue = session_issue(repo,project,cwd=data.get('cwd'))
        except (OSError,ValueError,KeyError,RuntimeError,TypeError,subprocess.SubprocessError):
            issue = 'AGPK route unavailable. Verify workspace activation and retry graph context.'
        if client=='codex' and event=='UserPromptSubmit':
            with suppress(OSError,ValueError,KeyError,TypeError,RuntimeError):
                from workspace_clients import attempt
                attempt(project,data,issue)
        if event=='PreToolUse' and command is None:
            try:
                from workflow_client import check,targets
                if issue and targets(data)!=[]:
                    return deny(issue)
                notice=check(repo,project,data)
            except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
                return deny('AGPK workflow: '+str(exc)[:900])
            if notice:
                return {'hookSpecificOutput':dict(hookEventName=event,additionalContext=notice)}
        if issue:
            if command:
                return deny(issue)
            return {'hookSpecificOutput': {'hookEventName':event,'additionalContext':issue}}
        output = _handle(repo, project, client, data, prompt_product=prompt_product, request=request)
        if client == 'codex' and event == 'SessionStart' and data.get('session_id') and not output:
            # Delegated turns can start without UserPromptSubmit. Keep startup
            # output distinct from the ordinary prompt receipt.
            with suppress(OSError, ValueError, KeyError, RuntimeError, TypeError, subprocess.SubprocessError):
                from workspace_clients import identity, registry
                from workspace_layout import active
                import session_drafts
                live = active(project)
                subject = registry(project).get('expectedClients',{}).get(identity(data['session_id']))
                if (live and live.paths['journal'] == Path(repo).resolve() and subject
                        and not session_drafts.is_paused(repo,project,data['session_id'])
                        and not session_drafts.route_for_stop(repo,project,data['session_id'])):
                    result = chat_activity.graph_context(repo,project,['graph-context',subject],
                                                         product=subject,automatic=True)
                    return {'hookSpecificOutput':dict(hookEventName=event,additionalContext=
                        'AGPK startup reference data only: '+json.dumps(result,ensure_ascii=False))}
        return output


def _handle(repo, project, client, data, *, prompt_product=None, request=None):
    event = data.get('hook_event_name')
    command = explicit_command(data)
    if event == 'Stop' or (event == 'PreToolUse' and command is None):
        extra = None
        if client == 'codex':
            if event == 'PreToolUse':
                with suppress(ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
                    extra = chat_activity.first_tool_context(repo, project, data)
            kind = 'stop' if event == 'Stop' else ('direct-query' if chat_activity.direct_query(data) else 'work')
            chat_activity.observe(repo, project, client, data, kind)
            if kind == 'work' and not chat_activity._simple_read(data):
                with suppress(OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error):
                    from workspace_monitor import observe_work
                    if note := observe_work(repo,project,client,data):
                        extra = (extra + '\n' if extra else '') + note
        return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': extra}} if extra else {}
    codex_prompt = client == 'codex' and event == 'UserPromptSubmit'
    original_repo = repo
    route = None
    session = data.get('session_id')
    if request is not None:
        if request == ['graph-activity']:
            try:
                return deny(json.dumps(chat_activity.report(repo, project, client=client, data=data),
                                       ensure_ascii=True))
            except (ValueError, OSError, sqlite3.Error):
                return deny('AGPK graph activity is unavailable. Ordinary work can continue.')
        if client == 'codex' and request[0] in chat_activity.WORK_REQUESTS:
            chat_activity.observe(repo, project, client, data, 'work')
    project_request = request and not product_bootstrap.core_operation(request[0])
    if client == 'codex' and isinstance(session,str) and session:
        import session_control
        import session_drafts
        stop_prompt = codex_prompt and session_control.stop_requested(data.get('prompt'))
        if stop_prompt or request == ['session-save-stop']:
            if stop_prompt:
                chat_activity.observe(repo, project, client, data, 'prompt')
            state = session_drafts.request_stop(original_repo, project, session)
            try:
                saved_route = session_drafts.route_for_stop(original_repo, project, session)
                report = session_drafts.stop(original_repo, project, session, saved_route)
            except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
                report = {'phase': 'paused', 'checkpoint': state['checkpoint'],
                          'snapshot': 'route-unavailable', 'detail': str(error)}
            if stop_prompt:
                return session_control.message(event, session_control.stop_context(report))
            return deny(json.dumps(report, ensure_ascii=False))
        controls = {'session-save-stop', 'session-status', 'session-resume', 'session-restore'}
        paused = session_drafts.is_paused(original_repo, project, session)
        if request and request[0] == 'session-rebind':
            if len(request) != 3:
                return deny('Use session-rebind with a retained product ID and absolute source checkout')
            try:
                report = session_drafts.recover_selection(original_repo, project, session, *request[1:])
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                return deny('Session selection unavailable: ' + str(error))
            return deny(json.dumps(report, ensure_ascii=True))
        if request and request[0] in controls:
            if len(request) != 1:
                return deny('Session commands use the current chat and accept no path or session arguments')
            if request == ['session-resume'] and paused:
                return deny('This chat is paused. A new user request to continue work is required.')
            handlers = {'session-status': session_drafts.resume_status,
                        'session-resume': session_drafts.resume, 'session-restore': session_drafts.restore}
            try:
                saved_route = session_drafts.route_for_stop(original_repo, project, session)
            except (ValueError, OSError) as error:
                if request == ['session-resume']:
                    return deny('The original draft route is unavailable. Check AGPK ["session-status"].')
                report = handlers[request[0]](original_repo, project, session, None)
                return deny(json.dumps({**report, 'routeError': str(error)}, ensure_ascii=False))
            report = handlers[request[0]](original_repo, project, session, saved_route)
            return deny(json.dumps(report, ensure_ascii=False))
        if paused and request and request[0] != 'agent-job':
            return deny('This chat is paused. Finish AGPK ["session-save-stop"]. '
                        'The owner can resume it with «Продолжай работу» or "Resume work".')
        if codex_prompt and paused:
            # Reopen the original Git drafts even if the executable verifier is
            # damaged. The next managed operation must still verify its full route.
            if not session_control.is_resume_prompt(data.get('prompt')):
                chat_activity.observe(repo, project, client, data, 'prompt')
                return session_control.message(event, 'This session is paused. To resume it, the owner can send '
                                               '«Продолжай работу» or "Resume work".')
            try:
                saved_route = session_drafts.route_for_stop(original_repo, project, session)
                resumed = session_drafts.resume(original_repo, project, session, saved_route)['resumed']
            except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
                resumed = False
            if not resumed:
                chat_activity.observe(repo, project, client, data, 'prompt')
                return session_control.message(event, 'This session remains paused. The original worktrees are '
                                               'unavailable. Inspect AGPK ["session-status"] and extract any '
                                               'verified draft with AGPK ["session-restore"]. For a lost selection, use '
                                               'AGPK ["session-rebind", productId, originalSourceCheckout].')
        source=Path(monitor._path(original_repo))
        token=sha256((str(source)+'\n'+project+'\n'+session).encode('utf8')).hexdigest()
        flags = source.parent / 'local/agpk-experiments'
        marker=monitor.host_state()/'session-routes'/(token+'.json')
        graph_read = codex_prompt or (request and request[0] == 'graph-context')
        graph_write = request and request[0] == 'graph-result'
        if graph_read or graph_write or any(path.exists() or path.is_symlink() for path in
                             (marker, flags / 'primary-w4.json', flags / 'primary-plan.json')):
            import experimental_session_router
            source_request = (request and request[0] in {'experimental-isolate', 'isolate', 'recover-checkout'}
                              or project_request)
            try:
                if graph_read:
                    route = session_drafts.context_route(original_repo, project, session)
                elif graph_write:
                    # A lost private selection must never redirect a write to the source journal.
                    route = session_drafts.context_route(original_repo, project, session)
                    if experimental_session_router.resolve_binding(original_repo, project, session) != route:
                        raise ValueError('The private graph selection changed during verification')
                elif event == 'SessionStart':
                    route = session_drafts.route_for_stop(original_repo, project, session)
                elif not source_request:
                    graph_operation = request and request[0].startswith('graph-')
                    resolve = (experimental_session_router.resolve_binding if graph_operation
                               else experimental_session_router.resolve)
                    route = resolve(original_repo, project, session)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                if request:
                    return deny(f'AGPK private workspace: {error}. Check AGPK ["session-status"].')
                if codex_prompt:
                    # A damaged binding must not select a different product. The ordinary prompt
                    # remains available, and the trusted lifecycle event can still be recorded.
                    with suppress(ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
                        monitor.client_event(original_repo, project, client, data)
                    context = chat_activity.prompt_context(original_repo, project, data, None, binding_valid=False)
                    return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': context}}
                if event in {'SessionStart', 'UserPromptSubmit', 'Stop'}:
                    monitor.client_event(original_repo,project,client,data)
                    saved = session_drafts.resume_status(original_repo,project,session,None)
                    if saved.get('checkpointFile') and event != 'Stop':
                        return session_control.message(event, 'The private workspace is unavailable. '
                            'Read the saved checkpoint with AGPK ["session-status"] and extract its verified '
                            'files with AGPK ["session-restore"]. ' + str(error))
                    if event != 'Stop':
                        return session_control.message(event, f'AGPK private workspace: {error}. '
                                                       'Check AGPK ["session-status"].')
                raise
        if event == 'SessionStart' and (route or session_drafts.is_paused(original_repo, project, session)):
            report = session_drafts.resume_status(original_repo, project, session, route)
            recovery = session_control.context(report)
        else:
            recovery = ''
    else:
        recovery = ''
    if request is not None:
        try:
            if project_request:
                return deny(product_bootstrap.execute(original_repo, project, session, request))
            if request[0] in {'agent-submit', 'agent-job', 'agent-retry'}:
                import agent_jobs
                return deny(json.dumps(agent_jobs.request(original_repo, project, session, route, request),
                                       ensure_ascii=True))
            if request[0] in {'source-product-status', 'source-product-read',
                               'experimental-source-status','experimental-source-read'}:
                if not route:raise ValueError('This chat has no bound isolated product session')
                import experimental_source_view
                if request[0] in {'source-product-status','experimental-source-status'} and len(request) in (1,3):
                    result=experimental_source_view.status(route,**({'cursor':request[1],'expected':request[2]} if len(request)==3 else {}))
                elif request[0] in {'source-product-read','experimental-source-read'} and len(request) in (2,4):
                    result=experimental_source_view.read(route,request[1],**({'offset':request[2],'expected':request[3]} if len(request)==4 else {}))
                else:raise ValueError('Use the returned source status or file pagination cursor')
                output=json.dumps(result,ensure_ascii=False)
            else:
                selected = original_repo if request[0] in {'experimental-isolate','isolate','recover-checkout'} or not route else Path(route['journal'])
                if request[0] == 'graph-context':
                    result = chat_activity.graph_context(original_repo, project, request,
                                                         product=route['product'] if route else None)
                    chat_activity.observe(original_repo, project, client, data, 'context', result=result)
                    return deny(json.dumps(result, ensure_ascii=True))
                if (request[0] == 'graph-result' and len(request) > 1
                        and isinstance(request[1], str) and request[1].startswith('@journal/')):
                    result = chat_activity.journal_readback(original_repo, project, request)
                    chat_activity.observe(original_repo, project, client, data, 'result', result=result)
                    return deny(json.dumps(result, ensure_ascii=True))
                if request[0] == 'graph-result':
                    import chat_graph_result
                    result = chat_graph_result.record(selected, project, request,
                        checkout=route['checkout'] if route else None,
                        expected_product=route['product'] if route else None)
                    chat_activity.observe(original_repo, project, client, data, 'result', result=result)
                    return deny(json.dumps(result, ensure_ascii=True))
                if request[0] in {'graph-current', 'graph-refresh', 'graph-show',
                                  'graph-expand', 'graph-path', 'graph-origin', 'graph-products',
                                  'graph-structure', 'graph-structure-path', 'graph-compatibility'}:
                    from federated_graph import graph_request
                    result = graph_request(original_repo, project, request)
                    output = product_bootstrap._paged_text(
                        Path(selected), project, session, request[0], 0,
                        json.dumps(result, ensure_ascii=False, sort_keys=True))
                    chat_activity.observe(original_repo, project, client, data, 'query')
                    return deny(output)
                if request[0] == 'enrolled-products':
                    selected = original_repo
                elif request[0] in {'source-journal-read', 'source-journal-files'}:
                    if not route or len(request) != 5 or not isinstance(request[1], str):
                        raise ValueError('Use a selected workspace and a paged source journal request')
                    name = Path(monitor._path(request[1]))
                    source = Path(monitor._path(original_repo))
                    if not (Path(request[1]).is_absolute() and
                            (name.is_relative_to(source / 'projects' / project)
                             or name.is_relative_to(monitor.draft_directory(source, project)))):
                        raise ValueError('Use an absolute path in the source project or its request directory')
                    op = 'read-chunk' if request[0] == 'source-journal-read' else 'files-page'
                    page = json.loads(product_bootstrap.execute(source, project, session,
                                                                [op, str(name), *request[2:]]))
                    if 'nextRequest' in page:
                        page['nextRequest'][0] = request[0]
                    return deny(json.dumps(page, ensure_ascii=False))
                output = None
                if route and Path(selected) == Path(route['journal']):
                    import private_verifier_dispatch
                    output = private_verifier_dispatch.request(original_repo, project, session, route, request)
                if output is None:
                    output = product_bootstrap.execute(selected, project, data.get('session_id'), request)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            output = f'AGPK request rejected: {error}'
        # The requested operation already ran through Python. The input is never passed to a shell.
        return deny(output)
    if codex_prompt:
        context = chat_activity.prompt_context(original_repo, project, data,
                                               route['product'] if route else prompt_product)
        remedies = []
        if isinstance(session,str) and session:
            with suppress(OSError,ValueError,KeyError,RuntimeError,TypeError):
                from workspace_layout import active
                from workspace_monitor import brief
                layout = active(project)
                if layout:
                    context += '\n' + brief(layout,session)
                    from product_intake import request as intake_request
                    from workspace_layout import session_issue
                    if (layout.paths['journal']==Path(original_repo).resolve() and data.get('prompt')
                            and not session_issue(original_repo,project,cwd=data.get('cwd'))):
                        context += '\n'+intake_request(layout,session,data['prompt'])
                    from workflow_client import brief as workflow_brief
                    try:
                        context += '\n' + workflow_brief(layout,session)
                    except (OSError,ValueError,KeyError,RuntimeError,TypeError,subprocess.SubprocessError):
                        context += '\nWorkflow unavailable. Inspect the saved controls and workspace before implementation.'
        for journal in (original_repo, Path(route['journal'])) if route else (original_repo,):
            with suppress(ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
                if remedy := monitor.client_event(journal, project, client, data):
                    remedies.append(remedy)
        output = {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': '\n'.join([*remedies, context])}}
        if remedies:
            output['systemMessage'] = '\n'.join(remedies)
        return output
    remedy = monitor.client_event(original_repo, project, client, data)
    if route:
        session_remedy = monitor.client_event(Path(route['journal']), project, client, data)
        remedy = '\n'.join(item for item in (remedy, session_remedy) if item)
    if recovery:
        remedy = '\n'.join(item for item in (recovery, remedy) if item)
    if not remedy:
        return {}
    if event in {'SessionStart', 'UserPromptSubmit'}:
        return {'systemMessage': remedy,
                'hookSpecificOutput': {'hookEventName': event, 'additionalContext': remedy}}
    return {'systemMessage': remedy}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--client', choices=('codex', 'claude'), required=True)
    parser.add_argument('--pre-edit', action='store_true')
    args = parser.parse_args(argv)
    explicit = False
    data = {}
    try:
        # Client hook input is UTF-8 JSON, independently of the Windows text code page.
        data = json.load(getattr(sys.stdin, 'buffer', sys.stdin))
        if not isinstance(data, dict):
            raise ValueError('Hook event must be an object')
        explicit = explicit_command(data) is not None
        if args.pre_edit and data.get('hook_event_name') != 'PreToolUse':
            output = {}
        else:
            output = handle(args.journal, args.project, args.client, data)
            if args.client=='codex':
                with suppress(Exception):
                    from workspace_clients import hook_event
                    hook_event(args.journal,args.project,data,output)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, SystemExit, sqlite3.Error, subprocess.SubprocessError):
        if explicit:
            output = deny('AGPK request result unavailable. Check architecture-supervisor.py status '
                          'and the saved operation result before retrying.')
        elif args.pre_edit or (isinstance(data, dict) and data.get('hook_event_name') == 'Stop'):
            output = {}
        else:
            output = {'systemMessage': 'AGPK observation unavailable. Check architecture-supervisor.py status.'}
    print(json.dumps(output, ensure_ascii=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

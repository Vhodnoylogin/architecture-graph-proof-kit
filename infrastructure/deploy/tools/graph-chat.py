"""Graph commands with ordinary stdout and exit status for shells and Codex."""
from importlib import import_module
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import chat_activity
from federated_graph import graph_request


def execute(repo, project, values, session, turn=None):
    from workspace_storage import route_lease
    with route_lease(project):
        return _execute(repo, project, values, session, turn)


def _execute(repo, project, values, session, turn):
    if not values or (not session and values[0]!='admin-context'):
        raise ValueError('Provide a graph operation and the current CODEX_THREAD_ID')
    import session_drafts
    from workspace_layout import session_issue
    if values[:1] == ['admin-context']:
        if len(values)!=2:
            raise ValueError('Specify one graph subject')
        if issue := session_issue(repo,project):
            raise ValueError(issue)
        return dict(delivery='administrative-read-only',
                    context=chat_activity.graph_context(repo,project,['graph-context',values[1]],product=None))
    if issue := session_issue(repo,project,cwd=Path.cwd()):
        raise ValueError(issue)
    data = dict(session_id=session, turn_id=turn, tool_use_id=os.getenv('CODEX_TOOL_CALL_ID'))
    op = values[0]
    if values == ['graph-activity']:
        return chat_activity.report(repo, project, client='codex', data=data)
    route = session_drafts.context_route(repo, project, session)
    product = route['product'] if route else None
    if op == 'graph-context':
        result = chat_activity.graph_context(repo, project, values, product=product)
        kind = 'context'
    elif op == 'graph-result':
        import experimental_session_router
        if session_drafts.is_paused(repo, project, session):
            raise ValueError('Resume the paused session before recording a new result')
        if experimental_session_router.resolve_binding(repo, project, session) != route:
            raise ValueError('Private selection changed during lookup')
        if len(values) > 1 and values[1].startswith('@journal/'):
            result = chat_activity.journal_readback(repo, project, values)
        else:
            import chat_graph_result
            result = chat_graph_result.record(Path(route['journal']) if route else repo, project, values,
                        checkout=route['checkout'] if route else None, expected_product=product)
        kind = 'result'
    else:
        result = graph_request(repo, project, values)
        kind = 'query'
    chat_activity.observe(repo, project, 'codex', data, kind, result=result)
    return result


def main(args):
    repo = Path(__file__).resolve().parents[3]
    try:
        project, _ = import_module('dependency-graph').active_project(repo)
        result = execute(repo, project, args, os.getenv('CODEX_THREAD_ID'), os.getenv('CODEX_TURN_ID'))
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status='error', detail=str(error))), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

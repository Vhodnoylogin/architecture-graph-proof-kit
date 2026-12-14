"""Dispatch a bounded private verifier operation from its exact installed package."""
import json
import os
from pathlib import Path
import subprocess
import sys


OPERATIONS = {'start', 'context-confirm', 'result-confirm', 'decision', 'prepare-graph', 'plan', 'reassess',
              'agent-run', 'agent-capture', 'agent-compose', 'review-request', 'review-complete',
              'stage', 'graph', 'commit', 'test', 'acceptance', 'finish'}
MAX_REPLY = 4_000_000
# Leave the native 670-second hook deadline room for the parent to report an interrupted operation.
CHILD_TIMEOUT = 640


def _canonical(path):
    return os.path.normcase(str(Path(path).resolve()))


def selected_pins(source, project, route):
    """Equal shared versions already use the normal bootstrap, even when extension pins differ."""
    import package_runtime
    origin = package_runtime.read_pin(source)
    journal = Path(route['journal'])
    target = package_runtime.package_pins(journal, 'HEAD', project)
    if origin and target and target[0] != origin:
        return target
    return None


def _match(route, session, project, checkout, product):
    if (route['session'] != session or route['project'] != project or route['product'] != product
            or not isinstance(checkout, str) or not Path(checkout).is_absolute()
            or _canonical(checkout) != route['checkout']):
        raise ValueError('Use the product and checkout selected for this chat')


def request(source, project, session, route, args):
    if args[0] not in OPERATIONS:
        return None
    if len(args) < 3:
        raise ValueError('The private verifier requires the selected product and checkout')
    pins = selected_pins(source, project, route)
    if pins is None:
        return None
    _match(route, session, project, args[2], args[1])
    return _run(source, project, session, route, pins, 'request', args)


def admission(source, project, session, route, pins, target):
    _match(route, session, project, target['checkout'], target['product'])
    return _run(source, project, session, route, pins, 'admission', None)


def _run(source, project, session, route, pins, action, args):
    import package_runtime
    script = Path(__file__).resolve()
    origin = Path(source).resolve()
    name = 'infrastructure/deploy/tools/private_verifier_dispatch.py'
    verified = package_runtime.verify_projection(origin, project)
    if (script != origin / name or verified.get(name) != package_runtime.file_digest(script)
            or _canonical(origin) != route['source']):
        raise ValueError('The private verifier dispatcher must belong to the verified source package')
    payload = {'source': str(origin), 'project': project, 'session': session, 'route': route,
               'targetPins': pins, 'originPin': package_runtime.read_pin(origin), 'action': action, 'request': args}
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(('GIT_', 'PYTHON'))}
    env.update(AGPK_CHAT_ID=session, GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0', PYTHONUTF8='1')
    argv = [sys.executable, '-I', '-B', '-S', str(script)]
    result = _bounded_worker(argv, origin, env, json.dumps(payload, ensure_ascii=True).encode('ascii'))
    if len(result) > MAX_REPLY:
        raise ValueError('Private verifier result unavailable; check saved state before retrying')
    reply = json.loads(result)
    if set(reply) != {'ok', 'text'} or type(reply['ok']) is not bool or not isinstance(reply['text'], str):
        raise ValueError('The private verifier returned an invalid result')
    if not reply['ok']:
        raise ValueError(reply['text'])
    return reply['text']


def _bounded_worker(argv, directory, env, raw, *, timeout=CHILD_TIMEOUT):
    from background_console import background_console_options
    from host_resources import attach_windows_job, stop_group
    with subprocess.Popen(argv, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **background_console_options(start_new_session=True)) as process:
        cleanup = process.kill if os.name == 'nt' else lambda: stop_group(process)
        try:
            if os.name == 'nt':
                cleanup = attach_windows_job(process)
            output, _ = process.communicate(raw, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError('The private verifier timed out. Its result is unknown. Inspect the '
                             'checkout and any existing worker run receipt before retrying') from None
        finally:
            cleanup()
        if process.returncode:
            raise ValueError('Private verifier interrupted; inspect the checkout and existing worker run receipt')
        return output


def _worker(payload):
    # Start with interpreter/stdlib only. Read the pin and verify all projected bytes using the
    # trusted origin runtime, before allowing Python to import anything from the private tree.
    if not (sys.flags.isolated and sys.flags.no_site):
        raise ValueError('The private verifier requires an isolated interpreter')
    source_tools = Path(__file__).resolve().parent
    source = source_tools.parents[2]
    if _canonical(source) != _canonical(payload['source']):
        raise ValueError('The verifier source differs from its installed entry point')
    sys.path.insert(0, str(source_tools))
    import package_runtime
    import experimental_session_router as router
    import session_drafts
    from background_console import background_console_options
    project = payload['project']
    session = payload['session']
    route = router.resolve(source, project, session)
    if (route != payload['route'] or not route or payload['originPin'] != package_runtime.read_pin(source)
            or selected_pins(source, project, route) != payload['targetPins']):
        raise ValueError('The private session route or installed package changed before dispatch')
    if session_drafts.is_paused(source, project, session):
        raise ValueError('The session was paused before private verifier dispatch')
    private = Path(route['journal']).resolve()
    files = package_runtime.verify_projection(private, project)
    required = ('infrastructure/deploy/tools/product_bootstrap.py', 'infrastructure/deploy/tools/cycle_supervisor.py')
    if not all(name in files for name in required):
        raise ValueError('The installed private package lacks the standard verifier')
    # A second clean interpreter prevents even a cached origin dependency from entering the selected verifier.
    child = [sys.executable, '-I', '-B', '-S', str(Path(__file__).resolve()), '--selected']
    args = {'project': project, 'session': session, 'route': route, 'pins': payload['targetPins'],
            'action': payload['action'], 'request': payload['request']}
    result = subprocess.run(child, cwd=private, input=json.dumps(args, ensure_ascii=True).encode('ascii'),
                            capture_output=True, timeout=CHILD_TIMEOUT,
                            **background_console_options())
    if result.returncode or len(result.stdout) > MAX_REPLY:
        raise ValueError('The private verifier process was interrupted; inspect its saved state before retrying')
    return json.loads(result.stdout)


def _selected(payload):
    # The verified source dispatcher selected cwd, never a path from the shell tool payload.
    route, project, session = payload['route'], payload['project'], payload['session']
    private = Path.cwd().resolve()
    if (not (sys.flags.isolated and sys.flags.no_site) or _canonical(private) != route['journal']
            or route['session'] != session or route['project'] != project
            or session != os.environ.get('AGPK_CHAT_ID')):
        raise ValueError('The private verifier process is outside its selected session')
    sys.path.insert(0, str(private / 'infrastructure/deploy/tools'))
    import package_runtime
    import cycle_supervisor as supervisor
    import product_bootstrap
    if package_runtime.package_pins(private, 'HEAD', project) != payload['pins']:
        raise ValueError('The selected private package changed')
    args = payload['request']
    if payload['action'] == 'admission' and args is None:
        target = product_bootstrap._product(private, project, supervisor.protected_targets(),
                                            route['product'], Path(route['checkout']))
        reason = supervisor.plan_admission(private, project, target, supervisor._session(session), session_id=session)
        return '' if reason is None else reason
    if payload['action'] != 'request' or not isinstance(args, list) or len(args) < 3 or args[0] not in OPERATIONS:
        raise ValueError('Unsupported private verifier request')
    _match(route, session, project, args[2], args[1])
    return product_bootstrap.execute(private, project, session, args)


if __name__ == '__main__':
    try:
        payload = json.load(sys.stdin.buffer)
        if sys.argv[1:] == ['--selected']:
            result = {'ok': True, 'text': _selected(payload)}
        elif len(sys.argv) == 1:
            result = _worker(payload)
        else:
            raise ValueError('Unknown private verifier entry point')
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        result = {'ok': False, 'text': str(error)}
    print(json.dumps(result, ensure_ascii=True))

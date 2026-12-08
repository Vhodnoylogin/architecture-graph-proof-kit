"""Evaluate the scope of prior evidence on a frozen, caller-projected snapshot."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


HYPERON_VERSION = '0.2.10'
MAX_BYTES = 512 * 1024
MAX_REPLY_BYTES = 1024 * 1024
MAX_CASES = 64
MAX_ROUTES = 256
MAX_SCOPES = 2048
METTA_ROUTES_PER_CASE = 12
METTA_SCOPES_PER_CASE = 48
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z')
CASE_KEYS = {'id', 'coverage', 'routes'}
ROUTE_KEYS = {'id', 'kind', 'approved', 'providerRelevance', 'outcome', 'expected', 'observed'}
CORE_SCOPES = {'consumerIdentity', 'contractDigest'}
OUTCOMES = {
    'test': {'passed', 'failed', 'unknown'},
    'proof': {'proved', 'counterexample', 'unknown'},
    'observation': {'observed', 'failed', 'unknown'},
}
ROUTE_STATES = {'applicable', 'stale', 'failed', 'unknown', 'rejected'}
CASE_STATES = ROUTE_STATES - {'rejected'}
FINDINGS = {'equal', 'mismatch', 'missing'}

RULES = """
(= (compare-scope $expected $observed)
   (if (== $expected 0) missing
       (if (== $observed 0) missing
           (if (== $expected $observed) equal mismatch))))
(= (derive-field $route $field)
   (match &self (Scope $route $field $expected $observed)
     (let $state (compare-scope $expected $observed)
       (FieldFinding $route $field $state))))
(= (route-has $route $state)
   (let $matches (collapse (match &self (FieldPresent $route $state) Found))
     (if (== $matches ()) False True)))
(= (outcome-state passed) applicable)
(= (outcome-state proved) applicable)
(= (outcome-state observed) applicable)
(= (outcome-state failed) failed)
(= (outcome-state counterexample) failed)
(= (outcome-state unknown) unknown)
(= (route-state $route $approval $relevance $outcome)
   (if (== $approval no) rejected
       (if (== $approval pending) unknown
           (if (== $relevance unknown) unknown
               (if (route-has $route mismatch) stale
                   (if (route-has $route missing) unknown
                       (outcome-state $outcome)))))))
(= (derive-route $case $route)
   (match &self (Route $case $route $approval $relevance $outcome)
     (let $state (route-state $route $approval $relevance $outcome)
       (RouteFinding $case $route $state))))
(= (case-has $case $state)
   (let $matches (collapse (match &self (RoutePresent $case $state) Found))
     (if (== $matches ()) False True)))
(= (case-state $case $coverage)
   (if (case-has $case applicable) applicable
       (if (== $coverage partial) unknown
           (if (case-has $case unknown) unknown
               (if (case-has $case stale) stale
                   (if (case-has $case failed) failed unknown))))))
(= (derive-case $case)
   (match &self (Case $case $coverage)
     (let $state (case-state $case $coverage)
       (CaseFinding $case $state))))
"""
RULES_SHA256 = hashlib.sha256(RULES.encode('utf-8')).hexdigest()


class BackendUnavailable(RuntimeError):
    """The requested optional engine could not complete a comparison."""


def _json(value, *, sort_keys=False):
    return json.dumps(value, ensure_ascii=True, sort_keys=sort_keys, separators=(',', ':')).encode('ascii')


def _read_json(raw):
    def unique_fields(fields):
        value = {}
        for key, field in fields:
            if key in value:
                raise ValueError(f'Duplicate evidence JSON field: {key}')
            value[key] = field
        return value

    try:
        return json.loads(raw, object_pairs_hook=unique_fields)
    except RecursionError as error:
        raise ValueError('Evidence JSON is too deeply nested') from error


def _sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def _label(value):
    return isinstance(value, str) and LABEL.fullmatch(value)


def _validate_route(route):
    if not isinstance(route, dict) or route.keys() != ROUTE_KEYS or not _label(route['id']):
        raise ValueError('Invalid route record')
    kind, outcome = route['kind'], route['outcome']
    if not isinstance(kind, str) or kind not in OUTCOMES or not isinstance(outcome, str) or outcome not in OUTCOMES[kind]:
        raise ValueError('Route outcome disagrees with its evidence kind')
    relevance = route['providerRelevance']
    if relevance not in ('required', 'independent', 'unknown'):
        raise ValueError('Invalid provider relevance')
    if route['approved'] is not None and type(route['approved']) is not bool:
        raise ValueError('Invalid route approval')
    expected, observed = route['expected'], route['observed']
    if not isinstance(expected, dict) or not isinstance(observed, dict) or expected.keys() != observed.keys():
        raise ValueError('Expected and observed scopes must be maps with the same fields')
    if not CORE_SCOPES <= expected.keys() or ('provider' in expected) != (relevance == 'required'):
        raise ValueError('Missing core scope or provider scope contradicts route relevance')
    for scopes in (expected, observed):
        for field, value in scopes.items():
            if not _label(field) or (value is not None and (not isinstance(value, str) or not 0 < len(value) <= 2048)):
                raise ValueError('Invalid scope field or value')


def _validate(packet):
    if (not isinstance(packet, dict) or packet.keys() != {'version', 'cases'}
            or type(packet['version']) is not int or packet['version'] != 1
            or not isinstance(packet['cases'], list) or len(packet['cases']) > MAX_CASES):
        raise ValueError('Expected a bounded version 1 evidence packet')
    case_ids = set()
    route_count = scope_count = 0
    for case in packet['cases']:
        if (not isinstance(case, dict) or case.keys() != CASE_KEYS or not _label(case['id'])
                or case['coverage'] not in ('complete', 'partial') or not isinstance(case['routes'], list)):
            raise ValueError('Invalid evidence case')
        if case['id'] in case_ids:
            raise ValueError('Duplicate evidence case ID')
        case_ids.add(case['id'])
        route_ids = set()
        route_count += len(case['routes'])
        if route_count > MAX_ROUTES:
            raise ValueError('Evidence packet has too many routes')
        for route in case['routes']:
            _validate_route(route)
            if route['id'] in route_ids:
                raise ValueError('Duplicate route ID in an evidence case')
            route_ids.add(route['id'])
            scope_count += len(route['expected'])
            if scope_count > MAX_SCOPES:
                raise ValueError('Evidence packet has too many scopes')


def _route_state(route, mismatches, missing):
    if route['approved'] is False:
        return 'rejected'
    if route['approved'] is None or route['providerRelevance'] == 'unknown':
        return 'unknown'
    if mismatches:
        return 'stale'
    if missing or route['outcome'] == 'unknown':
        return 'unknown'
    if route['outcome'] in ('failed', 'counterexample'):
        return 'failed'
    return 'applicable'


def _case_state(case, states):
    if 'applicable' in states:
        return 'applicable'
    if case['coverage'] == 'partial' or 'unknown' in states:
        return 'unknown'
    for state in ('stale', 'failed'):
        if state in states:
            return state
    return 'unknown'


def _route_result(route, status, mismatches, missing):
    scopes = {field: {'expected': expected, 'observed': route['observed'][field]}
              for field, expected in sorted(route['expected'].items())}
    return {field: route[field] for field in ('id', 'kind', 'approved', 'providerRelevance', 'outcome')} | {
        'status': status, 'mismatches': sorted(mismatches), 'missing': sorted(missing), 'scopes': scopes,
    }


def _python_cases(cases):
    results = []
    for case in cases:
        routes = []
        for route in case['routes']:
            missing = []
            mismatches = []
            for field, expected in route['expected'].items():
                observed = route['observed'][field]
                if expected is None or observed is None:
                    missing.append(field)
                elif observed != expected:
                    mismatches.append(field)
            status = _route_state(route, mismatches, missing)
            routes.append(_route_result(route, status, mismatches, missing))
        status = _case_state(case, {route['status'] for route in routes})
        results.append({'id': case['id'], 'coverage': case['coverage'], 'status': status, 'routes': routes})
    return results


def _report_conflicting_proofs(cases):
    for case in cases:
        by_scope = {}
        for route in case['routes']:
            if route['kind'] != 'proof' or route['status'] not in ('applicable', 'failed'):
                continue
            scope = _json(route['scopes'], sort_keys=True)
            group = by_scope.setdefault(scope, {'proofs': [], 'counterexamples': []})
            group['proofs' if route['status'] == 'applicable' else 'counterexamples'].append(route['id'])
        conflicts = [{'scopeSha256': _sha256(scope), **group} for scope, group in sorted(by_scope.items())
                     if group['proofs'] and group['counterexamples']]
        if conflicts:
            case['status'] = 'conflict'
            case['conflicts'] = conflicts


def _stage(engine, query, tag, states, keys, *, presence=None):
    from hyperon import E, S

    results = {}
    seen = set()
    space = engine.space()
    # The pinned release gives different nested-match results via evaluate_atom.
    # Run one grounded query at a time to bound the number of native alternatives.
    for key in keys:
        arguments = ' '.join(map(str, key))
        derived = engine.run(f'!({query} {arguments})', flat=True)
        if len(derived) != 1:
            raise RuntimeError(f'MeTTa returned no unique {tag}')
        atom, = derived
        children = atom.get_children() if hasattr(atom, 'get_children') else ()
        if not children or children[0] != S(tag):
            raise RuntimeError(f'MeTTa returned an unexpected {tag}')
        try:
            returned = tuple(child.get_object().value for child in children[1:-1])
            state = children[-1].get_name()
        except AttributeError as error:
            raise RuntimeError(f'MeTTa returned a malformed {tag}') from error
        if returned != key or state not in states:
            raise RuntimeError(f'MeTTa returned an invalid {tag}')
        results[key] = state
        presence_key = (key[0], state)
        if presence and presence_key not in seen:
            space.add_atom(E(S(presence), children[1], children[-1]))
            seen.add(presence_key)
    return results


def _metta_cases(cases):
    from importlib.metadata import PackageNotFoundError, version

    try:
        installed = version('hyperon')
    except PackageNotFoundError as error:
        raise BackendUnavailable(f'MeTTa requires hyperon=={HYPERON_VERSION}') from error
    if installed != HYPERON_VERSION:
        raise BackendUnavailable(f'MeTTa requires hyperon=={HYPERON_VERSION}, found {installed}')
    try:
        import hyperon
    except ImportError as error:
        raise BackendUnavailable(f'Could not import the pinned MeTTa runtime: {error}') from error
    return [_metta_case(hyperon, case) for case in cases]


def _metta_case(hyperon, case):
    # Cases have no cross-case premises. Use independent spaces to bound native indexing.
    E, S, ValueAtom = hyperon.E, hyperon.S, hyperon.ValueAtom
    engine = hyperon.MeTTa(env_builder=hyperon.Environment.test_env())
    engine.run(RULES)
    space = engine.space()
    value_keys = {None: 0}
    route_records, field_records = {}, {}
    approvals = {True: 'yes', False: 'no', None: 'pending'}
    case_key = ValueAtom(0)
    space.add_atom(E(S('Case'), case_key, S(case['coverage'])))
    for route_index, route in enumerate(case['routes']):
        route_records[(0, route_index)] = route
        space.add_atom(E(S('Route'), case_key, ValueAtom(route_index),
                         S(approvals[route['approved']]), S(route['providerRelevance']), S(route['outcome'])))
        for field_index, (field, expected) in enumerate(sorted(route['expected'].items())):
            observed = route['observed'][field]
            expected_key = value_keys.setdefault(expected, len(value_keys))
            observed_key = value_keys.setdefault(observed, len(value_keys))
            field_records[(route_index, field_index)] = field
            space.add_atom(E(S('Scope'), ValueAtom(route_index), ValueAtom(field_index),
                             ValueAtom(expected_key), ValueAtom(observed_key)))

    field_states = _stage(engine, 'derive-field', 'FieldFinding', FINDINGS, field_records, presence='FieldPresent')
    route_states = _stage(engine, 'derive-route', 'RouteFinding', ROUTE_STATES, route_records, presence='RoutePresent')
    case_states = _stage(engine, 'derive-case', 'CaseFinding', CASE_STATES, [(0,)])
    findings = {index: {'mismatch': [], 'missing': []} for _, index in route_records}
    for key, field in field_records.items():
        state = field_states[key]
        if state != 'equal':
            findings[key[0]][state].append(field)
    routes = []
    for key, route in route_records.items():
        fields = findings[key[1]]
        routes.append(_route_result(route, route_states[key], fields['mismatch'], fields['missing']))
    return {'id': case['id'], 'coverage': case['coverage'], 'status': case_states[(0,)], 'routes': routes}


def _validate_metta_limits(cases):
    for case in cases:
        if (len(case['routes']) > METTA_ROUTES_PER_CASE
                or sum(len(route['expected']) for route in case['routes']) > METTA_SCOPES_PER_CASE):
            raise BackendUnavailable(f'MeTTa case {case["id"]} exceeds the engine limit of '
                                     f'{METTA_ROUTES_PER_CASE} routes or {METTA_SCOPES_PER_CASE} scope fields')


def _reply(worker, raw, cases):
    return {'version': 1, 'inputSha256': _sha256(raw), 'workerSha256': _sha256(worker),
            'rulesSha256': RULES_SHA256, 'hyperon': HYPERON_VERSION, 'cases': cases}


def _worker():
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('Evidence packet exceeds the byte limit')
        packet = _read_json(raw)
        _validate(packet)
        _validate_metta_limits(packet['cases'])
        cases = _metta_cases(packet['cases'])
        reply = _json(_reply(Path(__file__).read_bytes(), raw, cases))
        if len(reply) > MAX_REPLY_BYTES:
            raise ValueError('Evidence reply exceeds the byte limit')
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except BackendUnavailable as error:
        print(str(error), file=sys.stderr)
        return 4
    sys.stdout.buffer.write(reply)
    return 0


def _verify_metta(raw, cases, *, python_executable, runner, timeout):
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('MeTTa timeout must be greater than zero and at most 60 seconds')
    if runner is not None and python_executable is not None:
        raise ValueError('Choose either a MeTTa runner or a Python executable')
    file = Path(__file__).resolve()
    worker = file.read_bytes()
    try:
        if runner is None:
            executable = str(python_executable or sys.executable)
            from resource_manager import run as managed_run

            run = managed_run("metta", [executable, '-I', '-B', '-X', 'faulthandler', str(file), '--worker'],
                                 input=raw, capture_output=True, timeout=timeout)
        else:
            run = runner(worker, raw, timeout=timeout, args=('--worker',))
    except subprocess.TimeoutExpired as error:
        raise BackendUnavailable('MeTTa exceeded the evaluation time budget') from error
    except OSError as error:
        raise BackendUnavailable('Could not start the requested MeTTa Python environment') from error
    if run.returncode == 4:
        raise BackendUnavailable(run.stderr.decode('utf-8', errors='replace')[:1100].strip())
    if run.returncode or run.stderr or len(run.stdout) > MAX_REPLY_BYTES:
        detail = run.stderr.decode('utf-8', errors='replace')[:1100].strip()
        raise RuntimeError(f'Unexpected MeTTa worker output (exit {run.returncode}). {detail}'.rstrip())
    try:
        reply = _read_json(run.stdout)
    except ValueError as error:
        raise RuntimeError('MeTTa worker did not return structured results') from error
    if _json(reply, sort_keys=True) != _json(_reply(worker, raw, cases), sort_keys=True):
        raise RuntimeError('MeTTa response differs from the request, executing rules, or Python result')


def evaluate(packet, *, backend='python', python_executable=None, timeout=10.0, runner=None):
    """Classify prior receipts using expected and observed scopes supplied by the caller.

    The caller supplies approved scopes and provenance. Each receipt retains its
    original kind and outcome. MeTTa recomputes the same classifications and
    must match Python before this function can return a confirmed result.
    """
    _validate(packet)
    raw = _json(packet, sort_keys=True)
    if len(raw) > MAX_BYTES:
        raise ValueError('Evidence packet exceeds the byte limit')
    if backend not in ('python', 'metta'):
        raise ValueError('Select the python or metta evidence backend')
    results = _python_cases(packet['cases'])
    if backend == 'metta':
        _validate_metta_limits(packet['cases'])
        _verify_metta(raw, results, python_executable=python_executable, runner=runner, timeout=timeout)
    _report_conflicting_proofs(results)
    return {'version': 1, 'inputSha256': _sha256(raw), 'cases': results}


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    raise SystemExit(_worker())

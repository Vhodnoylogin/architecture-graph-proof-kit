"""Verify bounded test oracles and exercise their exact committed assertions."""
import ast
from importlib import import_module
from io import BytesIO
import json
import keyword
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from tokenize import detect_encoding

import agent_lean
import dependency_graph as graph
import product_architecture as architecture
import product_cpp_oracle as cpp
import product_source_graph as source_graph
import product_structured_oracle as structured
from resource_manager import Resources, run as managed_run


TEST_FIELDS = {'id', 'locator', 'functions', 'target', 'obligation', 'efficacy'}
PROFILE = 'python-integer-oracle-v1'
CONTROL_EXIT = 86
PROCESS_FIELDS = {'exitCode', 'stdoutSha256', 'stderrSha256'}
MAX_CASES = 12
MAX_PARAMETERS = 8
MAX_INTEGER = 999_999_999
MAX_SOURCE = 2 * 1024 * 1024


def _id(value):
    return isinstance(value, str) and graph.ID.fullmatch(value) is not None


def _name(value):
    return isinstance(value, str) and value.isidentifier() and not keyword.iskeyword(value)


def _integer(value):
    return type(value) is int and abs(value) <= MAX_INTEGER


def _locator(value, suffixes=frozenset({'.py'})):
    return (isinstance(value, dict) and value.keys() == {'path', 'symbol'} and _name(value['symbol'])
            and isinstance(value['path'], str) and architecture.PATH.fullmatch(value['path']) is not None
            and PurePosixPath(value['path']).parts[0] != 'local'
            and PurePosixPath(value['path']).suffix in suffixes)


def _module_for(path):
    parts = list(PurePosixPath(path).with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    if not parts or not all(map(_name, parts)):
        raise ValueError('A tested function needs a Python import path inside the exact product tree')
    return '.'.join(parts)


def profile(spec):
    return spec['efficacy'].get('profile', PROFILE)


def _validate_native(policy, source, location, arity):
    native = policy['native']
    if not isinstance(native, dict) or native.keys() != {'sources', 'header', 'parameters'}:
        raise ValueError('C++ oracle needs tracked translation units, a header and parameter types')
    files, header, params = native['sources'], native['header'], native['parameters']
    if (not isinstance(files, list) or not 1 <= len(files) <= 16 or not isinstance(params, list)
            or len(params) != arity or any(not isinstance(kind, str) or kind not in cpp.TYPES for kind in params)
            or not _locator({'path': header, 'symbol': source['symbol']}, cpp.SUFFIXES - cpp.TRANSLATION_UNITS)
            or any(not _locator({'path': name, 'symbol': source['symbol']}, cpp.TRANSLATION_UNITS) for name in files)
            or len(files) != len(set(files)) or source['path'] not in files or location['path'] in files
            or location['symbol'] != 'main'):
        raise ValueError('Use a distinct C++ main, canonical sources, and one parameter type per case argument')
    for case in policy['cases']:
        if any(kind == 'float' and abs(value) > 2**24 for kind, value in zip(params, case['args'], strict=True)):
            raise ValueError('C++ float arguments must encode the exact mathematical integer')


def validate(spec, topology):
    if not isinstance(spec, dict) or spec.keys() != TEST_FIELDS:
        raise ValueError('A managed test needs id, locator, functions, target, obligation and efficacy')
    identifier = spec['id']
    policy = spec['efficacy']
    if not isinstance(policy, dict):
        raise ValueError(f'{identifier}: specify an efficacy profile and cases')
    mode = profile(spec)
    if mode == cpp.READ_PROFILE and policy.keys() == {'profile','cases','native','payloads'}:
        suffixes = cpp.TRANSLATION_UNITS
    elif mode == cpp.PROFILE and policy.keys() == {'profile', 'cases', 'native'}:
        suffixes = cpp.TRANSLATION_UNITS
    elif mode == structured.PROFILE and policy.keys() == {'profile', 'cases', 'projection'}:
        suffixes = {'.py'}
    elif mode == PROFILE and policy.keys() in ({'cases'}, {'profile', 'cases'}):
        suffixes = {'.py'}
    else:
        raise ValueError(f'{identifier}: unsupported or malformed efficacy profile')
    if (not all(_id(spec[key]) for key in ('id', 'target', 'obligation')) or not _locator(spec['locator'], suffixes)
            or not isinstance(spec['functions'], list) or len(spec['functions']) != 1
            or not _id(spec['functions'][0])):
        raise ValueError(f'{identifier}: the efficacy profile needs one test and one function locator')
    nodes = {node['id']: node for node in topology['nodes']}
    function = nodes.get(spec['functions'][0], {})
    target = nodes.get(spec['target'], {})
    source = function.get('locator')
    location = spec['locator']
    if (function.get('kind') != 'function' or not _locator(source, suffixes)
            or target.get('kind') not in {'requirement', 'module-contract'}
            or source['path'] == location['path'] or source['symbol'] in {'observed', 'type', 'int', '_agpk_same', location['symbol']}):
        raise ValueError(f'{identifier}: use a distinct, importable tested function and a requirement or contract target')
    if mode not in cpp.PROFILES:
        _module_for(source['path'])
        if mode == structured.PROFILE and location['symbol'] == '_agpk_same':
            raise ValueError('Choose a test name distinct from the structured equality helper')
    cases = policy['cases']
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f'{identifier}: provide between 1 and {MAX_CASES} efficacy cases')
    inputs = set()
    arity = None
    for case in cases:
        if (not isinstance(case, dict) or case.keys() != {'args', 'expected', 'violating'}
                or not isinstance(case['args'], list) or len(case['args']) > MAX_PARAMETERS):
            raise ValueError(f'{identifier}: cases need bounded argument lists and compliant and faulty outputs')
        if mode == structured.PROFILE:
            args = structured.canonical(case['args'])
            if structured.canonical(case['expected']) == structured.canonical(case['violating']):
                raise ValueError(f'{identifier}: structured cases need distinct compliant and faulty outputs')
        elif (not all(map(_integer, [*case['args'], case['expected'], case['violating']]))
              or case['expected'] == case['violating']):
            raise ValueError(f'{identifier}: cases need bounded integer inputs and distinct compliant and faulty outputs')
        else:
            args = tuple(case['args'])
        if args in inputs or arity is not None and len(case['args']) != arity:
            raise ValueError(f'{identifier}: cases need distinct input tuples and a consistent arity')
        inputs.add(args)
        arity = len(case['args'])
    if mode in cpp.PROFILES:
        _validate_native(policy, source, location, arity)
        if mode == cpp.READ_PROFILE:
            cpp.validate_read(policy)
    if mode == structured.PROFILE:
        structured.cases(policy, max_parameters=MAX_PARAMETERS, integer=_integer)
    return source


def _fingerprint(value):
    return graph.digest(graph.compact(value).encode())


def _lean_source(spec, topology, model):
    validate(spec, topology)
    if architecture.validate(model, minimum_version=2) != topology:
        raise ValueError('The test topology differs from the approved architecture model')
    identifier = spec['id']
    params = model['parameters']
    inputs = model['inputParameters']
    outputs = sorted(params.keys() - set(inputs))
    policy = spec['efficacy']
    is_structured = profile(spec) == structured.PROFILE
    if is_structured and graph.compact(policy['projection']) != graph.compact(model.get('testProjections', {}).get(identifier)):
        raise ValueError(f'{identifier}: the structured projection differs from the owner-pinned architecture model')
    cases = structured.cases(policy, max_parameters=MAX_PARAMETERS, integer=_integer) if is_structured else policy['cases']
    if (len(outputs) != 1 or any(sort not in {'Int', 'Nat'} for sort in params.values())
            or len(inputs) != len(cases[0]['args'])):
        raise ValueError(f'{identifier}: specify ordered Int/Nat inputs and exactly one Int/Nat observation in the model')
    output, = outputs
    judgments = model['judgments']
    obligations = [item for item in judgments if item.get('obligation') == spec['obligation']]
    if len(obligations) != 1:
        raise ValueError(f'{identifier}: associate the test with one modeled requirement obligation')
    obligation, = obligations
    targets = [item for item in judgments if item['node'] == spec['target']]
    if len(targets) != 1:
        raise ValueError(f'{identifier}: associate the test target with one modeled claim')
    target, = targets
    domain = obligation['domain']
    terms = [
        'set_option maxHeartbeats 100000',
        'set_option linter.unusedVariables false',
        f"def agpkOracle (observation expected : {params[output]}) : Prop := observation = expected",
    ]
    unfold = 'agpkAdmissible agpkEnvironment agpkClassOutcome agpkRequirement agpkTarget agpkOracle'
    if is_structured:
        terms.append('def agpkTypedOracle (observation expected : List Nat) : Prop := observation = expected')
        unfold += ' agpkTypedOracle'

    def predicate(name, variables, body):
        binders = ''.join(f' ({parameter} : {params[parameter]})' for parameter in variables)
        # Model expressions have already passed the architecture claim grammar, including its namespace guards.
        terms.append(f'def {name}{binders} : Prop := (\n  {body}\n)')

    parameters = list(sorted(params))
    predicate('agpkAdmissible', inputs, domain['admissible'])
    approved_cases = architecture._conjunction  # Same parenthesization as the approved model generator.
    class_outcomes = ' ∨ '.join(f"({approved_cases([item['condition'], item['outcome']])})"
                               for item in domain['classes'])
    predicate('agpkClassOutcome', parameters, class_outcomes)
    predicate('agpkRequirement', parameters, obligation['claim'])
    predicate('agpkTarget', parameters, target['claim'])
    assumptions = [item['claim'] for item in model['assumptions'] if item['scope'] == 'environment']
    predicate('agpkEnvironment', parameters, approved_cases(assumptions))

    def application(name, variables, values):
        return ' '.join([name, *(f'({values[param]} : {params[param]})' for param in variables)])

    names = []
    for index, case in enumerate(cases):
        values = dict(zip(inputs, case['args']))
        normal = {**values, output: case['expected']}
        faulty = {**values, output: case['violating']}
        if any(params[param] == 'Nat' and value < 0 for witness in (normal, faulty)
               for param, value in witness.items()):
            raise ValueError(f'{identifier}: a Nat model parameter cannot take a negative test value')
        name = f'agpkTestCase{index}'
        names.append(name)
        claims = [
            application('agpkAdmissible', inputs, values),
            application('agpkEnvironment', parameters, normal),
            application('agpkEnvironment', parameters, faulty),
            application('agpkClassOutcome', parameters, normal),
            application('agpkRequirement', parameters, normal),
            application('agpkTarget', parameters, normal),
            f"¬ ({application('agpkRequirement', parameters, faulty)})",
            f"¬ ({application('agpkTarget', parameters, faulty)})",
            f"agpkOracle ({case['expected']}) ({case['expected']})",
            f"¬ (agpkOracle ({case['violating']}) ({case['expected']}))",
        ]
        if is_structured:
            raw = policy['cases'][index]
            compliant, defect = (str(list(structured.canonical(raw[key]).encode('ascii')))
                                 for key in ('expected', 'violating'))
            claims.extend([f'agpkTypedOracle {compliant} {compliant}',
                           f'¬ (agpkTypedOracle {defect} {compliant})'])
        # Unfold all closed definitions to synthesize decidability without classical choice.
        terms.append(f'theorem {name} :\n  {approved_cases(claims)} := by\n'
                     f'  unfold {unfold}\n'
                     f'  decide\n#print axioms {name}')
    return ('\n\n'.join(terms) + '\n').encode(), names


def _proof_basis(spec, topology, model):
    source, names = _lean_source(spec, topology, model)
    return source, names, {
        'version': 1, 'method': 'lean-kernel', 'profile': profile(spec), 'status': 'proved-model',
        'test': spec['id'], 'definitionSha256': _fingerprint(spec), 'modelSha256': _fingerprint(model),
        'leanVersion': model['lean']['version'], 'sourceSha256': graph.digest(source),
        'theorems': names, 'axioms': [],
    }


def validate_proof(spec, topology, model, receipt):
    _, _, expected = _proof_basis(spec, topology, model)
    if (not isinstance(receipt, dict) or receipt.keys() != expected.keys() | {'leanExecutableSha256'}
            or {key: receipt[key] for key in expected} != expected
            or not isinstance(receipt['leanExecutableSha256'], str)
            or not graph.DIGEST.fullmatch(receipt['leanExecutableSha256'])):
        raise ValueError('The Lean efficacy proof differs from the pinned test and approved architecture model')
    return receipt


def verify(spec, topology, model, binding, *, project_id=None):
    """Check the exact generated propositions through a pinned Lean in the host queue."""
    source, names, receipt = _proof_basis(spec, topology, model)
    if not isinstance(binding, dict) or binding.keys() != {'path', 'sha256'}:
        raise ValueError('An exact local Lean executable binding is required for test efficacy')
    checked_file = import_module('local-agents').checked_file

    def check_executable():
        return checked_file(binding['path'], binding['sha256'])

    executable = check_executable()
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('LEAN_')}
    env['NO_COLOR'] = '1'
    options = {'capture_output': True, 'env': env, 'stdin': subprocess.DEVNULL,
               'resources': Resources(cpu_slots=1, ram_mib=512), 'project_id': project_id,
               'prelaunch': check_executable}
    version = managed_run('lean', [str(executable), '--version'], timeout=20, check=True, **options)
    detected = re.match(r'Lean \(version ([^,\s)]+)', version.stdout.decode('utf-8', errors='replace'))
    if not detected or detected[1] != receipt['leanVersion']:
        raise ValueError('Lean did not report the exact pinned test efficacy version')
    with TemporaryDirectory(prefix='agpk-test-lean-') as directory:
        path = Path(directory) / 'TestEfficacy.lean'
        path.write_bytes(source)
        result = managed_run('lean', [str(executable), '--json', path.name], cwd=directory, timeout=120,
                             check=False, **options)
    output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
    diagnostics = agent_lean._diagnostics(output, 'error') + agent_lean._diagnostics(output, 'warning')
    if result.returncode or diagnostics:
        detail = '\n'.join(diagnostics) if diagnostics else output.strip() or f'exit {result.returncode}'
        raise ValueError(f"Lean rejected test efficacy for {spec['id']}: {detail[:1500]}")
    audits = [f"'{name}' does not depend on any axioms" for name in names]
    if sorted(agent_lean._diagnostics(output, 'information')) != sorted(audits):
        raise ValueError('Lean did not confirm an axiom-free proof of every test efficacy case')
    return {**receipt, 'leanExecutableSha256': binding['sha256']}


def _template(spec, source):
    mode = profile(spec)
    if mode in cpp.PROFILES:
        return cpp.template(spec, source)[0]
    function = source['symbol']
    lines = [f"from {_module_for(source['path'])} import {function}", '']
    if mode == structured.PROFILE:
        lines.extend([structured.TYPED_EQUALITY, ''])
    lines.append(f"def {spec['locator']['symbol']}():")
    for case in spec['efficacy']['cases']:
        arguments = ', '.join(map(repr, case['args']))
        lines.append(f'    observed = {function}({arguments})')
        if mode == structured.PROFILE:
            lines.append(f"    assert _agpk_same(observed, {case['expected']!r})")
        else:
            lines.append(f"    assert type(observed) is int and observed == {case['expected']}")
    return '\n'.join(lines) + '\n'


def _body(node):
    return node.body[1:] if ast.get_docstring(node) is not None else node.body


def _blob(checkout, tree, path, *, optional=False):
    entry = source_graph._entry(checkout, tree, PurePosixPath(path))
    if entry is None:
        if optional:
            raise FileNotFoundError(path)
        raise ValueError(f'Expected one exact tracked test or source file: {path}')
    mode, kind, oid = entry
    if kind != 'blob' or mode not in {'100644', '100755'}:
        raise ValueError(f'Use a regular, tracked source file: {path}')
    if int(checkout.run('cat-file', '-s', oid).stdout) > MAX_SOURCE:
        raise ValueError(f'Test efficacy requires a bounded source file: {path}')
    return checkout.run('cat-file', 'blob', oid).stdout


def _parse(raw, path):
    try:
        return ast.parse(raw, filename=path)
    except (SyntaxError, ValueError) as error:
        raise ValueError(f'Could not parse the exact Python source for {path}') from error


def _assertions(spec, source, raw):
    expected = ast.parse(_template(spec, source))
    actual = _parse(raw, spec['locator']['path'])
    actual.body = _body(actual)
    if profile(spec) == PROFILE and len(actual.body) == 2 and isinstance(actual.body[1], ast.FunctionDef):
        statements = iter(_body(actual.body[1]))
        type_assertion = ast.dump(ast.parse('assert type(observed) is int').body[0])
        body = []
        for statement in statements:
            if ast.dump(statement) == type_assertion:
                value = next(statements, None)
                if not isinstance(value, ast.Assert) or value.msg is not None:
                    raise ValueError(f"{spec['id']}: a numeric assertion must follow the type assertion")
                checks = ast.BoolOp(op=ast.And(), values=[statement.test, value.test])
                statement = ast.copy_location(ast.Assert(test=checks, msg=None), value)
            body.append(statement)
        actual.body[1].body = body
    if ast.dump(actual) != ast.dump(expected):
        raise ValueError(f"{spec['id']}: exact test AST does not implement the declared observation and assertion cases")
    return [statement.lineno for statement in actual.body[-1].body if isinstance(statement, ast.Assert)]


def _controlled_function(source, raw, arity):
    module = _parse(raw, source['path'])
    declared = [item for item in module.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                and item.name == source['symbol']]
    if len(declared) != 1 or not isinstance(declared[0], ast.FunctionDef) or declared[0].decorator_list:
        raise ValueError(f"{source['path']}: a control needs one undecorated top-level Python function")
    function, = declared
    signature = function.args
    parameters = [item.arg for item in [*signature.posonlyargs, *signature.args]]
    body = _body(function)
    if (len(parameters) != arity or signature.vararg or signature.kwarg or signature.kwonlyargs
            or not body or body[0].lineno <= function.lineno):
        raise ValueError(f"{source['path']}: the failing control needs the declared arity and a multiline executable body")
    encoding = detect_encoding(BytesIO(raw).readline)[0]
    return raw.decode(encoding).splitlines(keepends=True), encoding, function.lineno, body[0].lineno, parameters


def _control_text(function, case, mode):
    lines, encoding, _, row, parameters = function
    first = lines[row - 1]
    indent = re.match(r'[ \t]+', first)
    if not indent:
        raise ValueError('A controlled Python function needs an indented multiline body')
    indent = indent[0]
    newline = '\r\n' if first.endswith('\r\n') else '\n'
    actual = '(' + ''.join(f'{name},' for name in parameters) + ')'
    if mode == structured.PROFILE:
        args = structured.canonical(case['args'])
        insertion = [f'{indent}from json import dumps as _agpk_encode{newline}',
                     f"{indent}if _agpk_encode({actual}, ensure_ascii=True, sort_keys=True, "
                     f"separators=(',', ':')) == {args!r}:{newline}"]
    else:
        insertion = [f"{indent}if {actual} == {tuple(case['args'])!r}:{newline}"]
    insertion.append(f"{indent}    return {case['violating']!r}{newline}")
    return ''.join([*lines[:row - 1], *insertion, *lines[row - 1:]]).encode(encoding)


def _material(checkout, tree, spec, topology):
    source = validate(spec, topology)
    location = spec['locator']
    test_raw = _blob(checkout, tree, location['path'])
    function_raw = _blob(checkout, tree, source['path'])
    cases = spec['efficacy']['cases']
    mode = profile(spec)
    extra = {}
    if mode in cpp.PROFILES:
        native = spec['efficacy']['native']
        template, assertion_lines = cpp.template(spec, source)
        if cpp.text(test_raw).replace('\r\n', '\n') != template:
            raise ValueError(f"{spec['id']}: exact C++ test differs from the declared observation and assertions")
        blobs = cpp.dependencies([location['path'], native['header'], *native['sources']],
                                 lambda path: _blob(checkout, tree, path, optional=True))
        extra['nativeSources'] = {name: graph.digest(raw) for name, raw in sorted(blobs.items())}
        if mode == cpp.READ_PROFILE:
            cpp.check_read_header(blobs[native['header']],source['symbol'])
            # Bind the byte position used for mutation independently of Clang.
            entries = cpp.definitions(function_raw)[0].get(source['symbol'], [])
            if len(entries) != 1:
                raise ValueError('Use one named read adapter')
            extra['bodyOffset'] = len(cpp.text(function_raw)[:entries[0][1]].encode()) - 1
        function_line = None
        mutants = (cpp.read_controls(function_raw, source['symbol'], cases) if mode == cpp.READ_PROFILE
                   else cpp.control(function_raw, source['symbol'], native['parameters'], cases))
    else:
        assertion_lines = _assertions(spec, source, test_raw)
        function = _controlled_function(source, function_raw, len(cases[0]['args']))
        function_line = function[2]
        mutants = [_control_text(function, case, mode) for case in cases]
        for mutant in mutants:
            _parse(mutant, source['path'])
    binding = {'testSource': {**location, 'sha256': graph.digest(test_raw)},
               'functionSource': {**source, 'sha256': graph.digest(function_raw)},
               'assertionLines': assertion_lines, 'definitionSha256': _fingerprint(spec),
               'controlSourceSha256': list(map(graph.digest, mutants)), **extra}
    return binding, function_line, mutants


def bind(checkout, tree, spec, topology):
    """Read exact staged or committed blobs and compare the assertions with the proved oracle."""
    binding, _, _ = _material(checkout, tree, spec, topology)
    return binding


# Both branches call the same declared test with the same isolated import rules. 86 is issued only
# for a traceback ending at the nominated assertion. An import error or an earlier assertion fails
# the efficacy check, even though it exits non-zero.
_RUNNER = '''\
from pathlib import Path
import runpy
import sys
import traceback
from types import FunctionType

test_file, test_name, source_file, source_name, source_row, assertion_row = sys.argv[1:]
root = Path.cwd()
test_path = (root / test_file).resolve()
source_path = (root / source_file).resolve()
sys.path.insert(0, str(root))
def check():
    symbols = runpy.run_path(str(test_path))
    function = symbols[source_name]
    if (type(function) is not FunctionType or Path(function.__code__.co_filename).resolve() != source_path
            or function.__code__.co_firstlineno != int(source_row)):
        raise RuntimeError('Test did not import the exact targeted function from its snapshot')
    try:
        symbols[test_name]()
    except AssertionError as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        if (assertion_row != '0' and Path(frame.filename).resolve() == test_path
                and frame.name == test_name and frame.lineno == int(assertion_row)):
            print('AGPK_EFFICACY_ASSERTION:' + assertion_row, flush=True)
            return 86
        raise
    print('AGPK_EFFICACY_TEST_COMPLETED', flush=True)
    return 0


try:
    exit_code = check()
except SystemExit as error:
    raise RuntimeError('Product code terminated before test completion') from error
raise SystemExit(exit_code)
'''


def parent_imports(checkout, commit, plan, folder, project):
    # Import existing modules in a fresh process from the precise parent Git tree.
    # A new module has no parent witness. The candidate must still pass the full runner.
    from product_test_run import execute_snapshot
    topology = plan['architecture']['topology']
    results = {}
    for spec in plan.get('tests', []):
        source = validate(spec, topology)
        path = source['path']
        if path in results:
            continue
        try:
            raw = _blob(checkout, commit, path, optional=True)
        except FileNotFoundError:
            results[path] = dict(status='new-source')
            continue
        if profile(spec) in cpp.PROFILES:
            cpp.symbols(raw)
            results[path] = dict(status='tokens-only', sha256=graph.digest(raw))
            continue
        command = [sys.executable, '-I', '-B', '-c', _IMPORT, _module_for(path), path]
        result = execute_snapshot(checkout, commit, folder / spec['id'], command, timeout=60,
                                  project_id=project, resources=None, stage='parent-import',
                                  reject_python_bytecode=True)
        if not _observed_marker(result, 0, b'AGPK_PARENT_IMPORTED'):
            detail = Path(result['stderr']).read_bytes()[-600:].decode('utf8','replace')
            raise ValueError(f'Parent import failed before implementation at {commit}:{path}. '
                             f'Check the package imports under python -I. {detail}')
        results[path] = dict(status='imported', sha256=graph.digest(raw), log=result['stdoutSha256'])
    return results


_IMPORT = '''
import importlib, sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root))
module = importlib.import_module(sys.argv[1])
if Path(module.__file__).resolve() != (root / sys.argv[2]).resolve():
    raise RuntimeError("Parent module resolved outside the selected source")
print("AGPK_PARENT_IMPORTED")
'''


def _command(binding, function_line, assertion_line=0):
    test, function = binding['testSource'], binding['functionSource']
    return [sys.executable, '-I', '-B', '-c', _RUNNER, test['path'], test['symbol'], function['path'],
            function['symbol'], str(function_line), str(assertion_line)]


def compiler_binding(local, spec):
    if profile(spec) not in cpp.PROFILES:
        return None
    path = Path(local) / 'product-oracle-tools.json'
    try:
        record = graph.parse(path.read_bytes())
    except OSError as error:
        raise ValueError(f'Configure a local C++ oracle tool at {path}') from error
    if (not isinstance(record, dict) or record.keys() != {'version', 'clangCpp'} or record['version'] != 1
            or not isinstance(record['clangCpp'], dict) or record['clangCpp'].keys() != {'path', 'sha256'}):
        raise ValueError('C++ tool bindings need version 1 and an exact clangCpp path and SHA-256')
    binding = record['clangCpp']
    if not isinstance(binding['path'], str):
        raise ValueError('C++ tool bindings need an absolute executable path')
    import_module('local-agents').checked_file(binding['path'], binding['sha256'])
    return binding


_CPP_RUNNER = '''\
from hashlib import file_digest
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

compiler, digest, standard, *sources = sys.argv[1:]
with Path(compiler).open('rb') as stream:
    if file_digest(stream, 'sha256').hexdigest() != digest:
        raise RuntimeError('The pinned C++ compiler changed before execution')
blocked = {'INCLUDE', 'LIB', 'LIBPATH', 'CPATH', 'CPLUS_INCLUDE_PATH', 'C_INCLUDE_PATH', 'CL', '_CL_',
           'CCC_OVERRIDE_OPTIONS', 'GCC_EXEC_PREFIX', 'COMPILER_PATH', 'LIBRARY_PATH'}
environment = {name: value for name, value in os.environ.items() if name.upper() not in blocked}
with TemporaryDirectory(prefix='agpk-cpp-', dir=Path.cwd()) as output:
    binary = str(Path(output) / 'oracle.exe')
    options = {'env': environment, 'stdin': subprocess.DEVNULL,
               'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)}
    build = subprocess.run([compiler, '--no-default-config', standard, '-iquote', '.', *sources, '-o', binary],
                           stdout=sys.stderr, **options)
    if build.returncode:
        raise SystemExit(2)
    raise SystemExit(subprocess.run([binary], **options).returncode)
'''


def _native_command(spec, compiler):
    if not compiler:
        raise ValueError('Use the pinned local clang++ binding for a C++ oracle test')
    executable = import_module('local-agents').checked_file(compiler['path'], compiler['sha256'])
    return [sys.executable, '-I', '-B', '-c', _CPP_RUNNER, str(executable), compiler['sha256'],
            '-std=c++23' if profile(spec)==cpp.READ_PROFILE else '-std=c++17',
            spec['locator']['path'], *spec['efficacy']['native']['sources']]


def _observed_marker(result, exit_code, marker):
    if result['exitCode'] != exit_code:
        return False
    with Path(result['stdout']).open('rb') as log:
        log.seek(max(0, log.seek(0, os.SEEK_END) - 256))
        output = log.read().splitlines()
    return bool(output and output[-1] == marker)


def _process(result):
    fields = PROCESS_FIELDS | ({'resourceTicket'} if result.get('resourceTicket') else set())
    return {key: result[key] for key in fields}


def run(checkout, commit, spec, topology, proof, folder, *, execute_snapshot, timeout=600,
        project_id=None, resources=None, compiler=None):
    """Exercise the exact test against the original source and each one-function faulty variant."""
    binding, function_line, mutants = _material(checkout, commit, spec, topology)
    mode = profile(spec)
    if (proof.get('definitionSha256') != binding['definitionSha256'] or proof.get('status') != 'proved-model'
            or proof.get('profile') != mode):
        raise ValueError('Run only tests with a matching Lean efficacy proof')
    folder = Path(folder)
    options = {'timeout': timeout, 'project_id': project_id, 'resources': resources}
    is_native = mode in cpp.PROFILES
    command = _native_command(spec, compiler) if is_native else _command(binding, function_line)
    if mode == cpp.READ_PROFILE:
        import product_cpp_ast
        source = binding['functionSource']
        byte_offset = binding['bodyOffset'] + 1
        inspect = [sys.executable, '-I', '-B', product_cpp_ast.__file__, compiler['path'],
                   compiler['sha256'], source['path'], source['symbol'], str(byte_offset)]
        ast_run = execute_snapshot(checkout, commit, folder / 'ast', inspect, **options)
        if ast_run['exitCode']:
            raise ValueError(f"C++23 AST check failed. See {ast_run['stderr']}")
        observation = json.loads(Path(ast_run['stdout']).read_bytes())
        if observation['sourceSha256'] != source['sha256'] or observation['body'] + 1 != byte_offset:
            raise ValueError('AST does not identify the controlled Git definition')
    normal = execute_snapshot(checkout, commit, folder / 'original', command, **options)
    completed = _observed_marker(normal, 0, b'AGPK_EFFICACY_TEST_COMPLETED')
    controls = []
    for number, (line, mutant) in enumerate(zip(binding['assertionLines'], mutants, strict=True)):
        source = binding['functionSource']

        def transform(snapshot):
            path = snapshot / source['path']
            if graph.digest(path.read_bytes()) != source['sha256']:
                raise ValueError('The controlled source differs from the exact snapshot')
            path.write_bytes(mutant)
            return source['path']

        failed_command = command if is_native else _command(binding, function_line, line)
        control = execute_snapshot(checkout, commit, folder / f'control-{number + 1}',
                                   failed_command, transform=transform, **options)
        marker = f'AGPK_EFFICACY_ASSERTION:{number if is_native else line}'.encode()
        controls.append({**_process(control), 'assertionLine': line,
                         'assertionObserved': _observed_marker(control, CONTROL_EXIT, marker),
                         'sourceSha256': binding['controlSourceSha256'][number]})
    passed = completed and all(item['assertionObserved'] for item in controls)
    result = {'version': 1, 'profile': mode, 'test': spec['id'], 'commit': commit,
              'status': 'passed' if passed else 'failed', 'proofSha256': _fingerprint(proof),
              'binding': binding, 'original': {**_process(normal), 'completed': completed}, 'controls': controls}
    if is_native:
        result['clangCppSha256'] = compiler['sha256']
    if mode == cpp.READ_PROFILE:
        result['compilerAst'] = dict(process=_process(ast_run), definition=observation)
    return {**normal, 'command': command, 'exitCode': normal['exitCode'] or (0 if passed else 1)}, result


def _valid_process(record, status, fields):
    return (isinstance(record, dict) and record.keys() in (fields, fields | {'resourceTicket'})
            and type(record['exitCode']) is int and record['exitCode'] == status
            and all(isinstance(record[key], str) and graph.DIGEST.fullmatch(record[key])
                    for key in ('stdoutSha256', 'stderrSha256'))
            and ('resourceTicket' not in record or isinstance(record['resourceTicket'], str)
                 and bool(record['resourceTicket'])))


def _validate_ast(receipt, source, offset, compiler):
    if (not isinstance(receipt, dict) or receipt.keys() != {'process', 'definition'}
            or not _valid_process(receipt['process'], 0, PROCESS_FIELDS)):
        raise ValueError('Missing successful compiler AST observation')
    node = receipt['definition']
    if (not isinstance(node, dict) or node.keys() != {'sourceSha256', 'definitionSha256', 'mangledName',
            'signature', 'standard', 'body', 'start', 'end', 'calls', 'symbol', 'compilerSha256'}
            or node['symbol'] != source['symbol'] or node['compilerSha256'] != compiler
            or type(offset) is not int or node['body'] != offset
            or node['standard'] != 'c++23' or node['sourceSha256'] != source['sha256']
            or not isinstance(node['definitionSha256'], str) or not graph.DIGEST.fullmatch(node['definitionSha256'])
            or any(type(node[k]) is not int for k in ('start', 'body', 'end'))
            or not 0 <= node['start'] < node['body'] < node['end'] <= MAX_SOURCE
            or any(not isinstance(node[k], str) or not node[k] for k in ('mangledName', 'signature'))
            or not isinstance(node['calls'], list) or not all(isinstance(c, str) for c in node['calls'])
            or receipt['process']['stdoutSha256'] not in {
                graph.digest((json.dumps(node, sort_keys=True) + newline).encode()) for newline in ('\n', '\r\n')}):
        raise ValueError('Invalid C++23 compiler AST binding')


def validate_run(spec, binding, proof, commit, result):
    """Verify efficacy evidence; exact source binding is recomputed at the product delivery gate."""
    mode = profile(spec)
    expected = {'version': 1, 'profile': mode, 'test': spec['id'], 'commit': commit, 'status': 'passed',
                'proofSha256': _fingerprint(proof)}
    is_native = mode in cpp.PROFILES
    fields = expected.keys() | {'binding', 'original', 'controls'}
    binding_fields = {'testSource', 'functionSource', 'assertionLines', 'definitionSha256', 'controlSourceSha256'}
    if is_native:
        fields.add('clangCppSha256')
        if mode == cpp.READ_PROFILE:
            fields.add('compilerAst')
            binding_fields.add('bodyOffset')
        binding_fields.add('nativeSources')
    if (not isinstance(result, dict) or result.keys() != fields
            or type(result['version']) is not int or any(result[key] != value for key, value in expected.items())
            or not _valid_process(result['original'], 0, PROCESS_FIELDS | {'completed'})
            or result['original']['completed'] is not True):
        raise ValueError('The original committed test did not pass with the pinned Lean efficacy proof')
    recorded = result['binding']
    if (not isinstance(recorded, dict) or recorded.keys() != binding_fields
            or recorded['definitionSha256'] != _fingerprint(spec) or binding is not None and binding != recorded):
        raise ValueError('Test efficacy evidence differs from its exact source binding')
    suffixes = cpp.TRANSLATION_UNITS if is_native else {'.py'}
    for name in ('testSource', 'functionSource'):
        locator = recorded[name]
        if (not isinstance(locator, dict) or locator.keys() != {'path', 'symbol', 'sha256'}
                or not _locator({key: locator[key] for key in ('path', 'symbol')}, suffixes)
                or not isinstance(locator['sha256'], str) or not graph.DIGEST.fullmatch(locator['sha256'])):
            raise ValueError('Test efficacy evidence lacks a source identity')
    if any(recorded['testSource'][key] != spec['locator'][key] for key in ('path', 'symbol')):
        raise ValueError('Test efficacy evidence refers to a different test location')
    if is_native:
        sources = recorded['nativeSources']
        required = {spec['locator']['path'], spec['efficacy']['native']['header'], *spec['efficacy']['native']['sources']}
        if (not isinstance(result['clangCppSha256'], str) or not graph.DIGEST.fullmatch(result['clangCppSha256'])
                or not isinstance(sources, dict) or not required <= sources.keys() or len(sources) > 128
                or any(not _locator({'path': path, 'symbol': 'source'}, cpp.SUFFIXES)
                       or not isinstance(digest, str) or not graph.DIGEST.fullmatch(digest)
                       for path, digest in sources.items())
                or any(sources.get(recorded[name]['path']) != recorded[name]['sha256']
                       for name in ('testSource', 'functionSource'))):
            raise ValueError('C++ test evidence lacks a pinned compiler and local source identities')
    if mode == cpp.READ_PROFILE:
        _validate_ast(result['compilerAst'], recorded['functionSource'], recorded['bodyOffset'], result['clangCppSha256'])
    count = len(spec['efficacy']['cases'])
    lines, controls, digests = recorded['assertionLines'], result['controls'], recorded['controlSourceSha256']
    if (not all(isinstance(items, list) and len(items) == count for items in (lines, controls, digests))
            or any(type(line) is not int or line < 1 for line in lines) or sorted(set(lines)) != lines):
        raise ValueError('Every proved test case needs an exact assertion and failing runtime control')
    control_fields = PROCESS_FIELDS | {'assertionLine', 'assertionObserved', 'sourceSha256'}
    for line, control, digest in zip(lines, controls, digests, strict=True):
        if (not _valid_process(control, CONTROL_EXIT, control_fields) or control['assertionLine'] != line
                or type(control['assertionLine']) is not int or control['assertionObserved'] is not True
                or not isinstance(digest, str) or not graph.DIGEST.fullmatch(digest)
                or control['sourceSha256'] != digest or digest == recorded['functionSource']['sha256']):
            raise ValueError('The controlled defect did not trigger the exact committed test assertion')
    return result

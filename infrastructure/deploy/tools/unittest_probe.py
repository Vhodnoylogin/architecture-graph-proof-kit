"""Run one exact unittest and report the observation at a specified assertion."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest


def _method(tree, owner, name):
    cls, = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner]
    method, = [node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name]
    return method


def assertion(tree, owner, name, text):
    method = _method(tree, owner, name)
    calls = [node for node in ast.walk(method) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr.startswith('assert')]
    match, = [node for node in calls if ast.unparse(node) == text]
    if match.func.attr == 'assertRaisesRegex' and not any(
            isinstance(parent, ast.withitem) and parent.context_expr is match for parent in ast.walk(method)):
        raise ValueError('Use a context manager for message observations')
    if any(node is not match and node.lineno == match.lineno for node in calls):
        raise ValueError('Ambiguous test assertion line')
    return match


def relax(node):
    """Only drop the message predicate of a literal context-manager assertion."""
    if node.func.attr in ('assertRaisesRegexp','assertRegex','assertNotRegex'):
        raise ValueError('Message predicates need a separate reviewed control')
    if node.func.attr != 'assertRaisesRegex':
        return False
    if (len(node.args) != 2 or node.keywords or not isinstance(node.args[1], ast.Constant)
            or not isinstance(node.args[1].value, str)):
        raise ValueError('Unsupported diagnostic assertion')
    node.func.attr = 'assertRaises'
    node.args.pop()
    return True


class Observation(unittest.TestResult):
    def __init__(self, method):
        super().__init__()
        self.method = method
        self.failed = []
        self.success = []

    def addFailure(self, test, err):
        tb = err[2]
        while tb and tb.tb_frame.f_code is not self.method:
            tb = tb.tb_next
        if tb and issubclass(err[0], AssertionError):
            # A call inside self.assertEqual(f(), x) can itself raise
            # AssertionError. Require the assertion framework to report it.
            origin = tb.tb_next
            if origin and origin.tb_frame.f_globals.get('__name__') in ('unittest.case','unittest.mock'):
                self.failed.append(tb.tb_lineno)
        super().addFailure(test, err)

    def addSuccess(self, test):
        self.success.append(test.id())
        super().addSuccess(test)


def run(spec):
    root = Path.cwd()
    test = root/spec['test']
    source = root/spec['source']
    sys.path[:0] = [str(root/p) for p in spec['imports']] + [str(test.parent), str(root)]
    tree = ast.parse(test.read_bytes(), filename=str(test))
    owner, name = spec['method'].split('.')
    node = assertion(tree, owner, name, spec['assertion'])
    if spec['relax']:
        relax(node)
    module_spec = importlib.util.spec_from_file_location(test.stem, test)
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[test.stem] = module
    exec(compile(tree, str(test), 'exec'), module.__dict__)
    cls = getattr(module, owner)
    case = cls(name)
    code = getattr(cls, name).__code__
    if (not isinstance(case, unittest.TestCase) or code.co_filename != str(test)
            or code.co_name != name or case.id() != test.stem+'.'+spec['method']):
        raise ValueError('Test did not resolve to the declared local method')
    result = Observation(code)
    seen = set()
    target = os.path.normcase(str(source))
    lines = set(spec['lines'])

    def trace(frame, event, arg):
        if frame.f_code is code:
            if event == 'line' and frame.f_lineno == node.lineno:
                seen.add('assertion')
        elif os.path.normcase(frame.f_code.co_filename) == target:
            if event == 'line' and frame.f_lineno in lines:
                seen.add(frame.f_lineno)
        else:
            return None
        return trace

    sys.settrace(trace)
    try:
        unittest.TestSuite([case]).run(result)
    finally:
        sys.settrace(None)
    status = 'unresolved'
    # A guard can make subsequent checks unreachable until it is removed.
    expected = lines if spec['mutated'] else {min(lines)}
    if (result.testsRun == 1 and 'assertion' in seen and expected.issubset(seen)
            and not (result.errors or result.skipped or result.unexpectedSuccesses or result.expectedFailures)):
        if result.success == [case.id()] and result.wasSuccessful():
            status = 'passed'
        elif len(result.failures) == 1 and result.failed == [node.lineno]:
            status = 'targeted'
    for _, detail in result.errors + result.failures:
        print(detail, file=sys.stderr)
    return dict(status=status, test=case.id(), testsRun=result.testsRun,
                assertion=node.lineno, assertionReached='assertion' in seen,
                lines=sorted(lines.intersection(seen)), failures=result.failed,
                errors=len(result.errors), skipped=len(result.skipped))


if __name__ == '__main__':
    os.environ.update(AGPK_HOST_STATE=str(Path.cwd()/'.probe-host'),
                      GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_GLOBAL=os.devnull,
                      GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0', PIP_NO_INDEX='1')
    print('AGPK_OBSERVATION='+json.dumps(run(json.loads(sys.argv[1]))))

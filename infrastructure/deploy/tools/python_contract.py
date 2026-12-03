"""Translate a side-effect-free fragment of Python integer functions to SMT."""
import ast
import re

from contract_correspondence import _single_term
from formal_solver import TOKEN

NAME = re.compile(r'[a-z][a-z0-9_]{0,31}')
DECLARE = re.compile(r'\(declare-const[ \t]+([a-z][a-z0-9_]{0,31})[ \t]+Int\)')
ARITHMETIC = {ast.Add: '+', ast.Sub: '-'}
COMPARISONS = {ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>=', ast.Eq: '=', ast.NotEq: 'distinct'}


def integer(node, arguments):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return str(node.value) if node.value >= 0 else f'(- {-node.value})'
    if isinstance(node, ast.Name) and node.id in arguments:
        return f'|{node.id}|'
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return f'(- {integer(node.operand, arguments)})'
    if isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
        return f'({ARITHMETIC[type(node.op)]} {integer(node.left, arguments)} {integer(node.right, arguments)})'
    if isinstance(node, ast.IfExp):
        return (f'(ite {condition(node.test, arguments)} '
                f'{integer(node.body, arguments)} {integer(node.orelse, arguments)})')
    raise ValueError('Unsupported integer expression in the public Python function')


def condition(node, arguments):
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARISONS:
        return (f'({COMPARISONS[type(node.ops[0])]} '
                f'{integer(node.left, arguments)} {integer(node.comparators[0], arguments)})')
    raise ValueError('The Python fragment requires simple comparisons of integer expressions')


def without_docstring(statements):
    if (statements and isinstance(statements[0], ast.Expr)
            and isinstance(statements[0].value, ast.Constant) and isinstance(statements[0].value.value, str)):
        return statements[1:]
    return statements


def _validate_domain(domain, names):
    declared = []
    for line in domain.splitlines():
        line = line.strip()
        if not line or line.startswith(';'):
            continue
        if match := DECLARE.fullmatch(line):
            declared.append(match[1])
        else:
            assertion = re.fullmatch(r'\(assert[ \t]+(.+)\)', line)
            if not assertion or any(token[0] in {'result', '|result|'} for token in TOKEN.finditer(line)):
                raise ValueError('Implementation proof premises must constrain only inputs, never result')
            _single_term(assertion[1])
    if sorted(declared) != sorted([*names, 'result']):
        raise ValueError('Declare exactly the Python argument names and result as Int')


def output_relation(source, symbol, domain):
    """Return the exact output equation for the accepted module and input domain."""
    if len(source) > 8192:
        raise ValueError('The Python refinement fragment is limited to 8 KiB')
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError) as error:
        raise ValueError('Invalid Python input for refinement') from error
    statements = without_docstring(tree.body)
    if len(statements) != 1 or not isinstance(statements[0], ast.FunctionDef):
        raise ValueError('Expected a standalone module containing one plain public Python function')
    function, = statements
    args = function.args
    names = [arg.arg for arg in args.args]
    body = without_docstring(function.body)
    if (function.name != symbol or function.decorator_list or function.returns or function.type_comment
            or getattr(function, 'type_params', ()) or args.posonlyargs or args.vararg or args.kwarg
            or args.kwonlyargs or args.defaults or not names or len(set(names)) != len(names)
            or any(arg.annotation or arg.type_comment for arg in args.args)
            or any(not NAME.fullmatch(name) or name == 'result' for name in names)
            or len(body) != 1 or not isinstance(body[0], ast.Return)):
        raise ValueError('Expected the named public function with plain integer inputs and one return expression')
    _validate_domain(domain, names)
    try:
        result = integer(body[0].value, set(names))
    except RecursionError as error:
        raise ValueError('Python return expression is too deeply nested') from error
    return f'(= result {result})'

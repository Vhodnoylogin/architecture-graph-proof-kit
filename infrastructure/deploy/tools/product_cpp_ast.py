"""Compiler-derived identity of a selected C++23 definition in an exact snapshot."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def _objects(data):
    decoder = json.JSONDecoder()
    pos = 0
    while pos < len(data):
        if data[pos].isspace():
            pos += 1
            continue
        node, pos = decoder.raw_decode(data, pos)
        yield node


def _walk(node):
    # Nested bodies belong to their own callable, even if unused.
    if node.get('kind') in {'LambdaExpr', 'CXXRecordDecl', 'FunctionDecl', 'CXXMethodDecl'}:
        return
    yield node
    for child in node.get('inner', []):
        yield from _walk(child)


def inspect_unit(compiler, root, source, symbol):
    root = Path(root).resolve(strict=True)
    path = (root / source).resolve(strict=True)
    if not path.is_relative_to(root) or not re.fullmatch(r'[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*', symbol):
        raise ValueError('Expected a local translation unit and named function')
    raw = path.read_bytes()
    blocked = {'INCLUDE', 'LIB', 'LIBPATH', 'CPATH', 'CPLUS_INCLUDE_PATH', 'C_INCLUDE_PATH',
               'CL', '_CL_', 'CCC_OVERRIDE_OPTIONS', 'GCC_EXEC_PREFIX', 'COMPILER_PATH', 'LIBRARY_PATH'}
    env = {key: value for key, value in os.environ.items() if key.upper() not in blocked}

    def dump(option):
        cmd = [compiler, '--no-default-config', '-std=c++23', '-iquote', '.', '-fsyntax-only',
               '-fno-color-diagnostics', '-Xclang', option, '-Xclang', '-ast-dump-filter=' + symbol, path]
        result = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=120)
        if result.returncode:
            raise ValueError('C++23 translation failed: ' + result.stderr[:1500].decode(errors='replace'))
        return result.stdout.decode('utf8')

    # JSON omits the namespace for individually filtered declarations. Require
    # the exact qualified spelling from the matching Clang text traversal too.
    names = re.findall(r'^Dumping (.+):\r?$', dump('-ast-dump'), re.M)
    nodes = _objects(dump('-ast-dump=json'))
    matches = []
    for name, node in zip(names, nodes, strict=True):
        if name != symbol or node.get('kind') not in ('FunctionDecl', 'CXXMethodDecl'):
            continue
        if node.get('name') != symbol.split('::')[-1]:
            raise ValueError('Inconsistent Clang traversals')
        for body in node.get('inner', []):
            if body.get('kind') == 'CompoundStmt':
                matches.append((node, body))
    if len(matches) != 1 or raw != path.read_bytes():
        raise ValueError('Expected one stable C++23 definition for ' + symbol)
    node, body = matches[0]
    loc = node['loc']
    points = [loc, *node['range'].values(), *body['range'].values()]
    if (not loc.get('file') or Path(loc['file']).resolve() != path or
            any('offset' not in p or 'includedFrom' in p or 'expansionLoc' in p for p in points)):
        raise ValueError('Expected a direct definition in the selected translation unit')
    start = node['range']['begin']['offset']
    brace = body['range']['begin']['offset']
    end = body['range']['end']['offset'] + 1
    if (not 0 <= start <= loc['offset'] < brace < end <= len(raw) or
            raw[brace:brace+1] != b'{' or raw[end-1:end] != b'}' or not node.get('mangledName')):
        raise ValueError('Unusable Clang definition extent')
    calls = []
    for call in _walk(body):
        if call.get('kind') not in ('CallExpr', 'CXXMemberCallExpr') or not call.get('inner'):
            continue
        callee = call['inner'][0]
        while callee.get('kind') in ('ImplicitCastExpr', 'ParenExpr'):
            callee = callee['inner'][0]
        ref = callee.get('referencedDecl', {})
        if ref.get('kind') == 'FunctionDecl':
            calls.append(ref['name'])
        elif callee.get('kind') == 'MemberExpr' and callee.get('name'):
            calls.append(callee['name'])
    return dict(mangledName=node['mangledName'], calls=calls, start=start, body=brace, end=end,
                sourceSha256=hashlib.sha256(raw).hexdigest(), signature=node['type']['qualType'],
                definitionSha256=hashlib.sha256(raw[start:end]).hexdigest(), standard='c++23')


def main(compiler, digest, source, symbol, offset):
    with Path(compiler).open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('Compiler identity changed')
    result = inspect_unit(compiler, Path.cwd(), source, symbol)
    if result['body'] + 1 != int(offset):
        raise ValueError('Compiler disagrees with the control insertion point')
    result.update(symbol=symbol, compilerSha256=digest)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    import sys
    main(*sys.argv[1:])

"""Run with python docs/development/clang_ast_check.py /absolute/path/to/clang++."""
from functools import cache
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'infrastructure/deploy/tools'))
from product_cpp_ast import inspect_unit


PREFIX = '''// UTF-8 offset check: проверка
#if __cplusplus <= 202002L
#error C++23 required
#endif
namespace other { int dispatch(int x) { return x; } }
namespace plugin {
int read_bytes(int);
int dispatch(int);
'''
TARGET = '''int dispatch(int key) {
    const char *message = R"_({ } } read_fake(12); // не код)_";
    if consteval { return -1; } else {
        if (key > 0) { return read_bytes(key); }
        return message[0];
    }
}'''
SUFFIX = '''
int dispatch_more(int key) { return dispatch(key); }
}
'''
UNIT = (PREFIX + TARGET + SUFFIX).replace('\n', '\r\n').encode()
EXPECTED = TARGET.replace('\n', '\r\n').encode()


def inspect(raw, symbol='dispatch', header=b''):
    with tempfile.TemporaryDirectory(prefix='clang unit ') as directory:
        root = Path(directory).resolve()
        (root / 'Plugin.cpp').write_bytes(raw)
        (root / 'api.h').write_bytes(header)
        return inspect_unit(COMPILER, root, 'Plugin.cpp', symbol)


@cache
def selected():
    return inspect(UNIT, 'plugin::dispatch')


class CompilerAst(unittest.TestCase):
    def test_exact_utf8_crlf_range(self):
        node = selected()
        self.assertEqual(UNIT[node['start']:node['end']], EXPECTED)

    def test_body_insertion_point(self):
        self.assertEqual(selected()['body'], UNIT.index(EXPECTED) + EXPECTED.index(b'{'))

    def test_compiler_identity(self):
        self.assertIn('dispatch', selected()['mangledName'])

    def test_direct_calls_only(self):
        self.assertEqual([call.split('::')[-1] for call in selected()['calls']], ['read_bytes'])

    def test_unused_lambda_is_not_a_direct_call(self):
        source = b'int hidden(); int dispatch(){auto unused=[](){return hidden();};return 0;}'
        self.assertEqual(inspect(source)['calls'], [])

    def test_missing_symbol(self):
        with self.assertRaises(ValueError):
            inspect(b'int dispatch_more() { return 1; }')

    def test_overloaded(self):
        with self.assertRaises(ValueError):
            inspect(b'int dispatch(int) {return 1;} int dispatch(double) {return 2;}')

    def test_macro_generated(self):
        with self.assertRaises(ValueError):
            inspect(b'#define MAKE(name) int name() {return 1;}\nMAKE(dispatch)\n')

    def test_compilation_error_even_after_valid_definition(self):
        with self.assertRaises(ValueError):
            inspect(b'int dispatch() {return 1;}\n#error incomplete translation unit\n')

    def test_declaration_only(self):
        with self.assertRaises(ValueError):
            inspect(b'int dispatch(int);')

    def test_header_definition_only(self):
        with self.assertRaises(ValueError):
            inspect(b'#include "api.h"\n', header=b'inline int dispatch() {return 1;}')


if __name__ == '__main__':
    COMPILER = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main(verbosity=2)

"""Bind executed Python assertions to symbolic properties and violating observations."""
import ast
import dis
import types
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[1] / 'infrastructure/admin/tools/tests'

# The violated relation describes the SAME operands as the positive one.
# Do not infer production fault detection from a logical complement.
RULES = {
    'Equal': ('a = b', 'a ≠ b'),
    'NotEqual': ('a ≠ b', 'a = b'),
    'True': ('truth(a)', 'falsy(a)'),
    'False': ('falsy(a)', 'truth(a)'),
    'Less': ('a < b', 'a ≥ b'),
    'LessEqual': ('a ≤ b', 'a > b'),
    'Greater': ('a > b', 'a ≤ b'),
    'GreaterEqual': ('a ≥ b', 'a < b'),
    'Is': ('sameObject(a,b)', 'distinctObjects(a,b)'),
    'IsNone': ('a is None', 'a is not None'),
    'IsInstance': ('instance(a,b)', 'not instance(a,b)'),
    'NotIsInstance': ('not instance(a,b)', 'instance(a,b)'),
    'CountEqual': ('bag(a) = bag(b)', 'bag(a) ≠ bag(b)'),
    'In': ('a ∈ b', 'a ∉ b'),
    'NotIn': ('a ∉ b', 'a ∈ b'),
    'Raises': ('raises(a)', 'returns normally'),
    'RaisesRegex': ('raises(a) and matches(b,message)', 'returns normally'),
    'Regex': ('matches(b,a)', 'no match of b in a'),
    '_called_once': ('calls = 1', 'calls = 2'),
    '_called_once_with': ('calls = 1 and last = args', 'calls = 0'),
    '_called_with': ('last = args', 'calls = 0'),
    '_not_called': ('calls = 0', 'calls = 1'),
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def traces(folder, parts_by_run=None, manifest=None):
    from trace_receipt import checked
    if manifest is None:
        manifest = read(folder/'manifest.json')
    inv = folder/'discovery.json'
    inventory = inv.read_bytes()
    discovered = json.loads(inventory)
    ids = discovered['ids']
    require(manifest['passed'] and manifest['coverageExact'] and not manifest['skipped']
            and manifest['commit'] == discovered['commit']
            and sha256(inventory).hexdigest() == manifest['discoverySha256'], 'bad run')
    rows = {}
    for run in manifest['runs']:
        worker, parts = checked(folder, run, manifest['commit'])
        if parts_by_run is not None:
            parts_by_run.append(parts)
        records = [json.loads(line) for line in parts['jsonl'].splitlines()]
        require(Counter(k for k, _ in records) == Counter(worker['success']), 'wrong tests')
        for key, sites in records:
            require(key not in rows and sites, key)
            rows[key] = sites
    require(Counter(rows.keys()) == Counter(ids) and len(ids) == manifest['actualCount'], 'coverage')
    return rows


def index(module):
    source = (TESTS/(module+'.py')).read_bytes()
    tree = ast.parse(source)
    by_line = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr.startswith('assert') and node.func.attr[6:] in RULES:
                by_line.setdefault((node.lineno, node.func.attr), []).append(node)
    positions = {}
    def visit(code):
        for instruction in dis.get_instructions(code, show_caches=True):
            p = instruction.positions
            if p.lineno is not None:
                positions.setdefault((p.lineno, instruction.offset), set()).add(p.col_offset)
        for child in code.co_consts:
            if isinstance(child, types.CodeType):
                visit(child)
    visit(compile(source, module, 'exec', dont_inherit=True))
    return sha256(source).hexdigest(), by_line, positions


def build(rows):
    registry = [json.loads(line) for line in (HERE/'suite-inventory.jsonl').read_bytes().splitlines()[:-1]]
    prior = {entry['id']: entry for entry in registry}
    replacements = read(HERE/'test-lineage.json')
    for old, children in replacements.items():
        parent = prior.pop(old)
        require(not parent['controls'] and children, old)
        for child in children:
            require(child not in prior, child)
            prior[child] = parent
    for key, route in read(HERE/'added-test-routes.json').items():
        require(key not in prior, key)
        prior[key] = dict(route=route, controls=[])
    require(set(prior) == set(rows), 'unaccounted test change')
    files = {}
    for key, sites in sorted(rows.items()):
        claims = []
        for module, line, offset, method in sites:
            if module not in files:
                files[module] = index(module)
            candidates = files[module][1].get((line, method), [])
            if len(candidates) > 1:
                columns = files[module][2].get((line, offset), set())
                candidates = [c for c in candidates if c.col_offset in columns]
            require(len(candidates) == 1, (key, module, line, method, len(candidates)))
            node = candidates[0]
            kind = method[6:]
            claims.append([module, line, node.col_offset, kind, ast.unparse(node)])
        yield dict(test=key, route=prior[key]['route'], controls=prior[key]['controls'], facts=claims)
    yield dict(modules={m: v[0] for m,v in sorted(files.items())}, rules=RULES)


if __name__ == '__main__':
    for row in build(traces(Path(sys.argv[1]))):
        print(json.dumps(row, ensure_ascii=False, separators=(',', ':')))

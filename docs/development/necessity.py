"""Screen every observed test for duplicate bodies, equivalent predicates and compound guards."""
import ast
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys


def groups(index):
    return sorted(sorted(v) for v in index.values() if len(v)>1)


def inspect(registry):
    *rows, meta = [json.loads(x) for x in registry.read_bytes().splitlines()]
    source = Path.cwd()/'infrastructure/admin/tools/tests'
    exact, shapes, predicates = (defaultdict(list) for _ in range(3))
    definitions = {}
    for name, digest in meta['modules'].items():
        data = (source/(name+'.py')).read_bytes()
        if sha256(data).hexdigest()!=digest:
            raise ValueError('Rebuild the assertion registry for '+name)
        for cls in ast.parse(data).body:
            if isinstance(cls,ast.ClassDef):
                for fn in cls.body:
                    if isinstance(fn,ast.FunctionDef):
                        definitions[name+'.'+cls.name+'.'+fn.name] = fn
    unresolved, compound, tautology, replay = [], [], [], []
    for row in rows:
        key = row['test']
        if key not in definitions:
            unresolved.append(key)
        else:
            fn = definitions[key]
            body = ast.Module(body=fn.body,type_ignores=[])
            exact[ast.dump(body)].append(key)
            class WithoutLiterals(ast.NodeTransformer):
                def visit_Constant(self,node):
                    return ast.Constant(value=None)
            shapes[ast.dump(WithoutLiterals().visit(body))].append(key)
        expressions = [x[-1] for x in row['facts']]
        if not expressions or not row['route']:
            raise ValueError(key)
        predicates[tuple(expressions)].append(key)
        for item in row['facts']:
            node = ast.parse(item[-1], mode='eval').body
            args = node.args
            if item[3] in ('True','False') and args:
                if isinstance(args[0],ast.BoolOp):
                    compound.append([key,item[-1]])
                if isinstance(args[0],ast.Constant):
                    tautology.append([key,item[-1]])
            if item[3] in ('Equal','Is') and len(args)>=2 and ast.dump(args[0])==ast.dump(args[1]):
                tautology.append([key,item[-1]])
        for expr,n in Counter(expressions).items():
            if n>1:
                replay.append([key,expr,n])
    return dict(methods=len(rows), routes=Counter(r['route'] for r in rows),
                siteCounts=Counter(len(r['facts']) for r in rows),
                unresolved=unresolved, identicalBodies=groups(exact),
                sameShape=groups(shapes), samePredicates=groups(predicates),
                repeatedExpressions=replay, booleanGroups=compound, trivialCandidates=tautology)


if __name__=='__main__':
    print(json.dumps(inspect(Path(sys.argv[1])), indent=2))

"""Run selected trusted modules in a preconfigured, isolated qualification environment."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

import os

if os.environ.get('AGPK_ORACLE_AUDIT') == '1':
    import atomic_probe as suite_probe
else:
    import suite_probe


def run(folder, modules):
    folder.mkdir()
    sys.path.insert(0, str(Path.cwd() / 'infrastructure/admin/tools/tests'))
    suite_probe.install(folder / 'actual.jsonl')
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    for module in modules:
        if Path(sys.modules[module].__file__).resolve() != Path.cwd() / 'infrastructure/admin/tools/tests' / (module + '.py'):
            raise ValueError(module)
    successful = []

    class Result(unittest.TextTestResult):
        def addSuccess(self, test):
            successful.append(test.id())
            super().addSuccess(test)

    result = unittest.TextTestRunner(resultclass=Result).run(suite)
    if not result.wasSuccessful() or result.skipped or result.expectedFailures:
        raise SystemExit(1)
    (folder / 'actual.json').write_text(json.dumps(dict(success=successful)), encoding='utf8')


def seal(folder):
    def digest(path):
        return sha256(path.read_bytes()).hexdigest()
    inventory = folder / 'discovery.json'
    doc = json.loads(inventory.read_bytes())
    ids, runs = [], []
    for path in sorted(folder.glob('u*/actual.json')):
        ids.extend(json.loads(path.read_bytes())['success'])
        runs.append(dict(actual=path.as_posix(), actualSha256=digest(path)))
    if not ids or len(set(ids)) != len(ids) or Counter(ids) != Counter(doc['ids']):
        raise ValueError('Incomplete or duplicate coverage')
    (folder / 'manifest.json').write_text(json.dumps(dict(
        passed=True, commit=doc['commit'], discoverySha256=digest(inventory), actualCount=len(ids),
        coverageExact=True, skipped=[], runs=runs)), encoding='utf8')


if __name__ == '__main__':
    target = Path(sys.argv[1])
    if len(sys.argv) > 2:
        run(target, sys.argv[2:])
    else:
        seal(target)

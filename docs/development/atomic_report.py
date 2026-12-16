"""Verify atomic audit coverage and reject missing, extra or stale predicates."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import subprocess
import re

from oracle_links import HERE, TESTS, RULES, build, read, require, traces


def records(folder, suffix):
    rows = {}
    for run in read(folder/'manifest.json')['runs']:
        path = folder/Path(run['actual']).parent.name/('actual.'+suffix)
        for line in path.read_bytes().splitlines():
            key, data = json.loads(line)
            require(key not in rows and data, key)
            row = {}
            for site, n in data:
                require(type(n) is int and n > 0 and tuple(site) not in row, key)
                row[tuple(site)] = n
            rows[key] = row
    return rows


def valid_control(method, mode):
    require(method.startswith('assert') and method[6:] in RULES, method)
    if method.startswith('assert_'):
        return mode == 'wrong-call-count'
    if method.startswith('assertRaises'):
        return mode == 'missing-exception'
    if method == 'assertIs':
        return mode == 'distinct-identity'
    if method in ('assertEqual', 'assertNotEqual'):
        return mode in ('expected-literal', 'relation')
    return mode == 'relation'


def verify_source(commit):
    require(re.fullmatch('[0-9a-f]{40}', commit), 'Invalid source revision')
    root = HERE.parents[1]
    scope = [TESTS.relative_to(root).as_posix(), 'infrastructure/deploy/tools',
             'infrastructure/admin/tools', 'docs/development/atomic_probe.py',
             'docs/development/oracle_control.py', 'docs/development/oracle_links.py',
             'docs/development/test-lineage.json', 'docs/development/graph-snapshot.json']
    result = subprocess.run(['git', 'diff', '--quiet', commit, '--', *scope], cwd=root)
    require(result.returncode == 0, 'Run predates changed source or runner')
    extra = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard',
                                     '--', *scope], cwd=root)
    require(not extra, 'Untracked inputs in audited scope')


def verify(folder):
    verify_source(read(folder/'manifest.json')['commit'])
    raw = traces(folder)
    registry = (HERE/'oracle-links.jsonl').read_bytes()
    expected = [json.loads(line) for line in registry.splitlines()]
    actual = json.loads(json.dumps(list(build(raw))))
    require(actual == expected, 'Recheck changed predicates or module bytes')
    atoms = records(folder, 'atoms')
    bad = records(folder, 'controls')
    require(raw.keys() == atoms.keys() == bad.keys(), 'Unmatched methods')
    totals = Counter()
    for key, sites in raw.items():
        calls = atoms[key]
        require(Counter(map(tuple, sites)) == Counter(calls.keys()), key)
        checked = Counter()
        for site, count in bad[key].items():
            mode = site[-1]
            require(valid_control(site[-2], mode), (key, mode))
            totals[mode] += count
            checked[site[:-1]] += count
        require(checked == calls, key)
    return dict(commit=read(folder/'manifest.json')['commit'], tests=len(raw),
                sites=sum(map(len,raw.values())), occurrences=totals.total(),
                challenges=dict(sorted(totals.items())), registry=sha256(registry).hexdigest())


if __name__ == '__main__':
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))

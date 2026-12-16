"""Verify atomic audit coverage and reject missing, extra or stale predicates."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from trace_receipt import verify_source

from oracle_links import HERE, RULES, build, read, require, traces


def records(parts_by_run, suffix):
    rows = {}
    for parts in parts_by_run:
        for line in parts[suffix].splitlines():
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


def verify(folder):
    manifest = read(folder/'manifest.json')
    verify_source(manifest['commit'])
    parts_by_run = []
    raw = traces(folder, parts_by_run, manifest)
    registry = (HERE/'oracle-links.jsonl').read_bytes()
    expected = [json.loads(line) for line in registry.splitlines()]
    actual = json.loads(json.dumps(list(build(raw))))
    require(actual == expected, 'Recheck changed predicates or module bytes')
    atoms = records(parts_by_run, 'atoms')
    bad = records(parts_by_run, 'controls')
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
    return dict(commit=manifest['commit'], tests=len(raw),
                sites=sum(map(len,raw.values())), occurrences=totals.total(),
                challenges=dict(sorted(totals.items())), registry=sha256(registry).hexdigest())


if __name__ == '__main__':
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))

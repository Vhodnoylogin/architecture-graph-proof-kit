"""Verify atomic audit coverage and reject missing, extra or stale predicates."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from oracle_links import HERE, build, read, require, traces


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


def verify(folder):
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
            require(mode in {'wrong-call-count', 'relation', 'missing-exception',
                             'expected-literal', 'distinct-identity'}, mode)
            totals[mode] += count
            checked[site[:-1]] += count
        require(checked == calls, key)
    return dict(commit=read(folder/'manifest.json')['commit'], tests=len(raw),
                sites=sum(map(len,raw.values())), occurrences=totals.total(),
                challenges=dict(sorted(totals.items())), registry=sha256(registry).hexdigest())


if __name__ == '__main__':
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))

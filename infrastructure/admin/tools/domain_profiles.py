"""AGPK maintainer tool. Compare explicitly selected, pinned local Git objects offline."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/tools'))
from profile_bundle import compose, encode, read, validate_lock
from workspace_policy import unique
import json
from project_architecture import compile_profile, FILE
from federated_graph_sources import GitTree
from layout import project_relative
from workspace_layout import key


def fingerprint(rows, step, cache):
    """Ignore project spelling of IDs. Include the full prerequisite structure."""
    if step not in cache:
        item = rows[step]
        parents = sorted(fingerprint(rows, dep, cache) for dep in item['after'])
        cache[step] = sha256(encode([item['action'], item['check'], parents])).hexdigest()
    return cache[step]


def signature(rows, step):
    cache = {}
    root = fingerprint(rows, step, cache)
    return sha256(encode([root, sorted(cache.values())])).hexdigest()


def analyze(sources):
    groups = {}
    seen = set()
    for source in sources:
        pid, revision = source['project'], source['commit']
        lineage, area, problem = (key(source[k]) for k in ('lineage','domain','problem'))
        tree = GitTree(source['repo'], revision)
        path = project_relative(pid)+'/'+FILE
        raw = tree.blob(path)
        data = compile_profile(raw, pid)
        step = key(source['step'])
        if step not in data['active']:
            raise ValueError('Use an adopted procedure')
        identity = revision, path, step
        if identity in seen:
            raise ValueError('Duplicate source observation')
        seen.add(identity)
        digest = signature(data['procedures'], step)
        lock = tree.blob(project_relative(pid)+'/architecture/domains.lock.json', optional=True)
        if lock is not None:
            origins = validate_lock(pid, json.loads(lock, object_pairs_hook=unique))
            for item in origins.values():
                rows = item['procedures']
                if any(signature(rows, k) == digest for k in rows):
                    raise ValueError('Inherited procedure is not independent evidence: '+step)
        entry = dict(lineage=lineage, domain=area, project=pid, commit=revision, path=path,
                     step=step, document=data['digest'])
        groups.setdefault((problem,digest), []).append(entry)
    result = []
    for (problem,digest), entries in sorted(groups.items()):
        # Corroboration needs distinct project identities and independent origins.
        pairs = [(a,b) for a in entries for b in entries
                 if a['lineage'] != b['lineage'] and a['project'] != b['project']
                 and a['document'] != b['document']]
        route = 'local'
        if pairs:
            route = 'core-review' if any(a['domain'] != b['domain'] for a,b in pairs) else 'domain-review'
        result.append(dict(problem=problem, solution=digest, route=route,
                           evidence=sorted(entries, key=encode)))
    return result


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('observations', type=Path)
    print(encode(analyze(read(args.parse_args().observations))).decode())


if __name__ == '__main__':
    main()

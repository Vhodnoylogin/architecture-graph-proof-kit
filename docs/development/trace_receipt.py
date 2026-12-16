"""Bind a local worker result to the bytes used for assertion accounting."""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SCOPE = ('infrastructure', 'docs/development/atomic_probe.py',
         'docs/development/oracle_control.py', 'docs/development/oracle_links.py',
         'docs/development/test-lineage.json', 'docs/development/graph-snapshot.json',
         'docs/development/graph', 'docs/development/trace_receipt.py',
         'docs/development/suite_probe.py', 'docs/development/suite_run.py', 'docs/development/campaign-packet.json',
         'docs/development/suite-inventory.jsonl', 'docs/development/added-test-routes.json')
PARTS = ('jsonl', 'atoms', 'controls')


def verify_source(commit):
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Invalid source revision')
    result = subprocess.run(['git', 'diff', '--quiet', commit, '--', *SCOPE], cwd=ROOT)
    if result.returncode != 1:
        result.check_returncode()
    else:
        raise ValueError('Run predates changed source or runner')
    if subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard',
                                '--', *SCOPE], cwd=ROOT):
        raise ValueError('Untracked inputs in audited scope')


def revision():
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip()
    verify_source(head)
    return head


def payload(folder):
    return {name: (folder/('actual.'+name)).read_bytes() for name in PARTS}


def binding(commit, parts):
    return dict(version=1, commit=commit,
                hashes={k: sha256(parts[k]).hexdigest() for k in PARTS})


def finish(folder, initial):
    if revision() != initial:
        raise ValueError('Changed checkout while running tests')
    return binding(initial, payload(folder))


def checked(folder, run, commit):
    directory = Path(run['actual']).parent.name
    if not re.fullmatch('u[0-9]+', directory):
        raise ValueError('Invalid shard name')
    base = folder/directory
    data = (base/'actual.json').read_bytes()
    if sha256(data).hexdigest() != run['actualSha256']:
        raise ValueError('Changed worker result')
    worker = json.loads(data)
    parts = payload(base)
    if worker.get('traceReceipt') != binding(commit, parts):
        raise ValueError('Missing or stale worker trace receipt')
    return worker, parts

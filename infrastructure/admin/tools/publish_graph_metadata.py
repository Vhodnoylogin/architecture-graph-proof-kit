"""Publish an exact, journal-derived graph snapshot on a new local product metadata branch."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/tools'))
import federated_graph_sources as sources


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf8')


def publish_product_snapshot(journal, project, journal_commit, product, checkout, implementation_commit):
    """First migration only. No input tree, payload, destination ref, index or files are supplied by callers."""
    def derive():
        return sources.prepare_product_snapshot(journal, project, journal_commit, product,
                                                checkout, implementation_commit)

    packet = derive()
    payload = json_bytes(packet['snapshot'])
    fingerprint = hashlib.sha256(json_bytes(packet['basis'])).hexdigest()
    tree = sources.GitTree(checkout, implementation_commit)
    snapshot_path = sources.select(tree.entry)[0]
    ref = 'refs/heads/codex/agpk-graph-source-' + fingerprint[:24]
    # All writes below target immutable objects, a new temporary index, or this create-only ref.
    def git(*args, data=None, env=None, check=True):
        result = subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(tree.repo),
                                 '-c', 'core.splitIndex=false', *args], input=data, env=env or tree.env,
                                capture_output=True, timeout=60)
        if check and result.returncode:
            raise ValueError('Git ' + args[0] + ': ' + result.stderr.decode('utf8', 'replace').strip())
        return result

    blob = git('hash-object', '-w', '--no-filters', '--stdin', data=payload).stdout.decode().strip()
    with tempfile.TemporaryDirectory(prefix='agpk-graph-index-') as scratch:
        index = dict(tree.env, GIT_INDEX_FILE=str(Path(scratch) / 'index'))
        git('read-tree', implementation_commit, env=index)
        git('update-index', '--add', '--cacheinfo', '100644,' + blob + ',' + snapshot_path, env=index)
        next_tree = git('write-tree', env=index).stdout.decode().strip()
    # This commit identifies a derivation. Keep it identical on another machine at the same source pins.
    stamp = git('show', '-s', '--format=%ct', implementation_commit).stdout.decode().strip() + ' +0000'
    ident = dict(tree.env, GIT_AUTHOR_NAME='AGPK graph derivation', GIT_AUTHOR_EMAIL='graph@agpk.invalid',
                 GIT_COMMITTER_NAME='AGPK graph derivation', GIT_COMMITTER_EMAIL='graph@agpk.invalid',
                 GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    message = 'Derive ' + product + ' graph from ' + project + ' journal ' + journal_commit + '\n'
    new_commit = git('-c', 'commit.gpgSign=false', '-c', 'i18n.commitEncoding=UTF-8', 'commit-tree',
                     next_tree, '-p', implementation_commit, '-F', '-', data=message.encode(), env=ident).stdout.decode().strip()
    candidate = sources.GitTree(checkout, new_commit)
    sources._verify_implementation_commit(candidate, implementation_commit)
    if (derive() != packet or candidate.entry(snapshot_path) != ('100644', 'blob', blob)
            or candidate.blob(snapshot_path) != payload
            or git('show', '-s', '--format=%P', new_commit).stdout.decode().strip() != implementation_commit):
        raise ValueError('Graph derivation failed exact parent, blob or payload verification')
    # A checked-out unborn branch or symbolic ref must never become the destination of this operation.
    branch_fields = git('worktree', 'list', '--porcelain', '-z').stdout.split(b'\0')
    existing = git('show-ref', '--verify', '--hash', ref, check=False).stdout.decode().strip()
    if git('symbolic-ref', '--quiet', ref, check=False).returncode == 0:
        raise ValueError('Graph metadata ref is symbolic')
    if existing != new_commit:
        if existing or ('branch ' + ref).encode() in branch_fields:
            raise ValueError('Graph metadata ref already reserved or contains different history')
        update = git('update-ref', '--no-deref', ref, new_commit, '0' * len(new_commit), check=False)
        observed = git('show-ref', '--verify', '--hash', ref, check=False).stdout.decode().strip()
        if observed != new_commit:
            raise ValueError('Graph metadata ref creation failed: ' + update.stderr.decode('utf8','replace').strip())
    return {'basis': packet['basis'], 'ref': ref, 'commit': new_commit, 'tree': next_tree,
            'snapshotBlob': blob, 'snapshotSha256': hashlib.sha256(payload).hexdigest(),
            'manifestEntry': {'id': product, 'mode': 'snapshot', 'commit': new_commit,
                              'implementationCommit': implementation_commit, 'delegation': packet['delegation']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('journal', 'project', 'journal-commit', 'product', 'checkout', 'implementation-commit'):
        parser.add_argument('--' + option, required=True)
    args = parser.parse_args()
    result = publish_product_snapshot(args.journal, args.project, args.journal_commit, args.product,
                                      args.checkout, args.implementation_commit)
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))


if __name__ == '__main__':
    main()

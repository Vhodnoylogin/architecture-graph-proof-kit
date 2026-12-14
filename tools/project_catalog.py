"""Build a project-only catalog commit in a bare integration clone.

Never check out a project branch over main. Do not update main or publish.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'infrastructure/deploy/tools'))
import dependency_graph as graph
import dolt_project
import dolt_runtime
import federated_journal
from dolt_contract import CONTRACT, parse_contract
from dolt_native import DoltNative
from federated_graph_sources import GitTree, MANIFEST, validate_manifest
from layout import project_relative
from package_runtime import LOCK, validate_pin, extension_pin_path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Catalog:
    def __init__(self, repo, project):
        self.repo = Path(repo).resolve(strict=True)
        self.prefix = project_relative(project)
        self.project = project
        self.source = 'refs/heads/' + self.prefix
        self.transport = 'refs/dolt/' + self.prefix
        self.marker = 'index/catalog-checkpoint.json'
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.env.update(GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
        require(self.git('rev-parse', '--is-bare-repository') == 'true',
                'Use a dedicated bare integration clone with local main and project refs')
        require(self.git('rev-parse', '--is-shallow-repository') == 'false', 'Fetch complete history')

    def call(self, *args, data=b'', allowed=(0,)):
        proc = subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C',
                               str(self.repo), *args], input=data, capture_output=True,
                              env=self.env, timeout=90,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        require(proc.returncode in allowed, 'Local Git operation failed: ' + args[0])
        return proc

    def git(self, *args, data=b''):
        return self.call(*args, data=data).stdout.decode().rstrip('\n')

    def heads(self):
        return tuple(self.git('show-ref', '--verify', '--hash', ref)
                     for ref in ('refs/heads/main', self.source, self.transport))

    def files(self, revision, tree):
        # Refuse a case alias or an obstruction at either boundary of the subtree.
        if tree.entry(self.prefix) is None:
            return {}
        require(tree.entry(self.prefix)[1] == 'tree', 'Expected a project directory')
        raw = self.call('ls-tree', '-rz', revision, '--', self.prefix).stdout
        out, seen = {}, {}
        for entry in raw.split(b'\0')[:-1]:
            header, name = entry.split(b'\t', 1)
            mode, kind, oid = header.decode('ascii').split()
            name = name.decode('utf8').removeprefix(self.prefix + '/')
            require(mode in ('100644', '100755') and kind == 'blob', 'Unexpected link or submodule')
            require(not re.search(r'[\x00-\x1f\\:]', name), 'Nonportable project path')
            for part in Path(name).parents:
                if str(part) == '.':
                    continue
                path = part.as_posix()
                require(seen.setdefault(path.casefold(), path + '/') == path + '/', 'Path collision')
            require(name.casefold() not in seen, 'Path collision')
            seen[name.casefold()] = name
            out[name] = (mode, oid)
        return out

    def validate(self, tree):
        prefix = self.prefix + '/'
        def read(name):
            return graph.parse(tree.blob(prefix + name))
        require(read('index/db-storage.json') == dolt_project.DIRECT_DESCRIPTOR, 'Expected native Dolt')
        require(tree.entry(prefix + self.marker) is None, 'Catalog metadata belongs on the target only')
        pin = validate_pin(graph.parse(tree.blob(LOCK)), 'architecture')
        revision = dolt_project.checkpoint(tree.blob(prefix + 'index/dolt-head.json').decode())
        require(revision, 'Missing Dolt revision')
        extension = tree.blob(extension_pin_path(self.project), optional=True)
        if extension is not None:
            validate_pin(graph.parse(extension), 'extension', self.project)
        validate_manifest(read(MANIFEST), self.project)
        routing = tree.blob(prefix + 'index/project-storage.json', optional=True)
        if routing is not None:
            require(graph.parse(routing) == dict(
                version=1, project=self.project, journalRef=self.source, transportRef=self.transport,
                projectRoot=self.prefix, graph=federated_journal.INDEX, products=MANIFEST,
                database=dolt_project.POINTER, catalogCheckpoint=self.marker),
                'Project storage routing disagrees with the selected journal')
        # The catalog checks journal-local structure and evidence. Resolving external
        # product nodes belongs to a full generation rebuild with product bindings.
        doc = read(federated_journal.INDEX)
        external = {e['target'][7:] for e in doc['edges'] if e['target'].startswith('@graph/')}
        index = federated_journal.load(tree, self.project, external)
        require(not index['issues'], 'Journal evidence changed or is missing')
        return pin, revision

    def verify_dolt(self, tree, revision, local):
        executable = dolt_runtime.binary(Path(local).resolve())
        require(executable, 'Install the pinned Dolt runtime in the specified local directory')
        raw = tree.blob(self.prefix + '/' + CONTRACT, optional=True)
        contract = parse_contract(raw) if raw is not None else None
        with tempfile.TemporaryDirectory(dir=self.repo.parent, prefix='c-') as directory:
            db = DoltNative(executable, Path(directory).resolve(), self.project, contract=contract)
            db.repo.parent.mkdir(parents=True, exist_ok=True)
            require(db.clone_checkpoint(str(self.repo), revision) == revision, 'Dolt restore mismatch')
            db.assert_clean()
            db.graph_snapshot(revision)

    def previous(self, tree, previous, incoming, source):
        if not previous:
            return
        if self.marker not in previous:
            require(previous == incoming, 'Unmanaged project in main differs. Reconcile it first')
            return
        record = graph.parse(tree.blob(self.prefix + '/' + self.marker))
        old = record['journal']
        require(record['version'] == 1 and record['project'] == self.project, 'Foreign checkpoint')
        saved = GitTree(self.repo, old)
        require(self.files(old, saved) == {k: v for k, v in previous.items() if k != self.marker},
                'Project in main has independent edits. Preserve and reconcile both histories')
        old_pin, old_db = self.validate(saved)
        transport = record['transport']
        require(isinstance(transport, str) and re.fullmatch('[0-9a-f]{40}', transport),
                'Invalid prior transport')
        require(record == dict(version=1, project=self.project, journal=old,
                               tree=saved.entry(self.prefix)[2], architecture=old_pin,
                               dolt=old_db, transport=transport), 'Invalid prior checkpoint')
        require(self.call('merge-base', '--is-ancestor', transport, self.transport,
                          allowed=(0, 1)).returncode == 0, 'Prior database transport has diverged')
        require(self.call('merge-base', '--is-ancestor', old, source, allowed=(0, 1)).returncode == 0,
                'Diverged or older project revision. Reconcile the journal first')

    def _tree(self, items):
        lines = [f'{mode} {kind} {oid}\t'.encode() + name + b'\0'
                 for name, (mode, kind, oid) in items.items()]
        return self.git('mktree', '-z', data=b''.join(lines))

    def replace(self, tree, segments, entry):
        # Only rebuild ancestors of the selected path. Preserve siblings as opaque tree IDs.
        raw = self.call('ls-tree', '-z', tree).stdout
        current = {}
        for row in raw.split(b'\0')[:-1]:
            header, name = row.split(b'\t', 1)
            current[name] = tuple(header.decode('ascii').split())
        key = segments[0].encode()
        if len(segments) == 1:
            current[key] = entry
        else:
            subtree = current[key][2] if key in current else self._tree({})
            updated = self.replace(subtree, segments[1:], entry)
            current[key] = ('040000', 'tree', updated)
        return self._tree(current)

    def prepare(self, local, expected_main, expected_source, expected_transport, create=False):
        expected = (expected_main, expected_source, expected_transport)
        require(self.heads() == expected, 'A source, transport or base moved. Rebuild from the latest refs')
        base = GitTree(self.repo, expected_main)
        source = GitTree(self.repo, expected_source)
        incoming = self.files(expected_source, source)
        before = self.files(expected_main, base)
        package, database = self.validate(source)
        self.previous(base, before, incoming, expected_source)
        self.verify_dolt(source, database, local)
        original = source.entry(self.prefix)[2]
        record = dict(version=1, project=self.project, journal=expected_source, tree=original,
                      architecture=package, dolt=database, transport=expected_transport)
        payload = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
        report = dict(checkpoint=record, base=expected_main, files=len(incoming), status='ready')
        require(self.heads() == expected, 'Concurrent change during verification')
        if self.marker in before and base.blob(self.prefix + '/' + self.marker) == payload:
            return dict(report, status='current')
        if not create:
            return report
        oid = self.git('hash-object', '-w', '--stdin', data=payload)
        project_tree = self.replace(original, self.marker.split('/'), ('100644', 'blob', oid))
        tree = self.replace(base.tree, self.prefix.split('/'), ('040000', 'tree', project_tree))
        delta = self.call('diff-tree', '--no-renames', '-r', '-z', '--name-only', base.tree, tree).stdout
        paths = delta.split(b'\0')[:-1]
        require(paths and all(p.startswith((self.prefix + '/').encode()) for p in paths),
                'Unexpected out-of-scope change')
        ref = f'refs/heads/codex/catalog/{self.project}/{expected_main}-{expected_source}-{expected_transport}'
        existing = self.call('show-ref', '--verify', '--hash', ref, allowed=(0, 1, 128))
        if not existing.returncode:
            commit = existing.stdout.decode().strip()
            require(self.git('rev-parse', commit + '^{tree}') == tree
                    and self.git('show', '-s', '--format=%P', commit) == expected_main,
                    'Review branch has unrelated changes')
        else:
            commit = self.git('commit-tree', tree, '-p', expected_main, '-m',
                              f'Catalog {self.project} journal {expected_source}')
        require(self.files(commit, GitTree(self.repo, commit)) ==
                {**incoming, self.marker: ('100644', oid)}, 'Project snapshot mismatch')
        # A single ref transaction binds all input tips to a new review branch.
        tx = ''.join(f'verify {r} {v}\n' for r, v in zip(
            ('refs/heads/main', self.source, self.transport), expected))
        op = 'create' if existing.returncode else 'verify'
        self.git('update-ref', '--stdin', data=(tx + f'{op} {ref} {commit}\n').encode())
        return dict(report, status='prepared', candidate=commit, ref=ref, changed=len(paths))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('repo', 'project', 'local', 'main', 'source', 'transport'):
        parser.add_argument('--' + field, required=True)
    parser.add_argument('--create', action='store_true', help='Create a local review branch at a fresh base')
    args = parser.parse_args()
    try:
        result = Catalog(args.repo, args.project).prepare(
            args.local, args.main, args.source, args.transport, args.create)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status='review', reason=str(exc))))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())

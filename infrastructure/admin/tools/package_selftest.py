"""Exercise exact package build, migration, cold recovery and local save."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from shutil import copy2
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from dolt_selftest import Box, PC, binary, expect, seed_tool

REPO = Path(__file__).resolve().parents[3]
TOOLS = Path('infrastructure/deploy/tools')
LEDGER = Path('infrastructure/admin/tools/ledger.py')
PID = 'package-acceptance'
PROJECT = Path('projects') / PID
BRANCH = PROJECT.as_posix()
NOTE = 'knowledge/checkpoint.md'
ORIGINAL_ROW = 'Fixture from the embedded toolkit'
LOCAL_ROW = 'Unpublished local fixture row'
GRAPH = {
    'nodes': [
        {'id': 'fixture', 'kind': 'product', 'payload': {
            'title': 'Fixture', 'repository': 'https://example.invalid/acceptance/fixture'}},
        {'id': 'checkpoint', 'kind': 'feature', 'payload': {
            'title': 'Checkpoints', 'state': 'implemented'}},
    ],
    'edges': [{'relation': 'belongs-to', 'source_id': 'checkpoint', 'target_id': 'fixture'}],
}

sys.path.insert(0, str(REPO / TOOLS))
from local_execution import require_local_execution
from package_runtime import build_release, project_files


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


class Fixture:
    def __init__(self, root, executable, z3_python):
        self.box = Box(root)
        self.dolt = executable
        self.z3_python = z3_python
        self.steps = []
        self.commands = []
        self.env = {name: value for name, value in PC.items()
                    if not name.startswith('GIT_') and name not in {'PYTHONPATH', 'METTA_PYTHON'}}
        self.env.update({
            'GIT_ALLOW_PROTOCOL': 'file',
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_LFS_SKIP_SMUDGE': '1',
            'GIT_TERMINAL_PROMPT': '0',
            'GIT_AUTHOR_NAME': 'Package acceptance',
            'GIT_AUTHOR_EMAIL': 'acceptance@example.invalid',
            'GIT_COMMITTER_NAME': 'Package acceptance',
            'GIT_COMMITTER_EMAIL': 'acceptance@example.invalid',
            'AI_TOOL_RUNTIME_CONFIG': 'off',
            'DOLT_DISABLE_EVENT_FLUSH': '1',
            'DOLT_DISABLE_VERSION_CHECKS': 'true',
            'PIP_NO_INDEX': '1',
        })
        if 'GIT_CONFIG_GLOBAL' in os.environ:
            self.env['GIT_CONFIG_GLOBAL'] = os.environ['GIT_CONFIG_GLOBAL']

    def checked(self, cwd, *argv, env=None):
        args = list(map(str, argv))
        phase = {'command': args, 'directory': str(cwd)}
        self.commands.append(phase)
        started = monotonic()
        run = subprocess.run(args, cwd=cwd, env=env or self.env, stdin=subprocess.DEVNULL,
                             capture_output=True, encoding='utf-8', errors='replace', timeout=180)
        phase.update(exitCode=run.returncode, seconds=round(monotonic() - started, 3))
        if run.returncode:
            raise RuntimeError(f'{args} exited {run.returncode}:\n{run.stdout[-3000:]}\n{run.stderr[-3000:]}')
        return run.stdout.strip()

    def git(self, cwd, *args):
        return self.checked(cwd, 'git', '--no-replace-objects', *args)

    def python(self, cwd, script, *args, env=None):
        return self.checked(cwd, sys.executable, str(cwd / script), *args, env=env)

    def pass_step(self, label, **evidence):
        self.steps.append({'check': label, 'status': 'passed', **evidence})
        print(f'{label} passed', flush=True)

    def clone(self, store, *, branch='main'):
        self.git(self.box.root, 'clone', '-q', '--branch', branch, self.box.bare.as_uri(), store)

    def refs(self):
        return self.git(self.box.bare, 'for-each-ref', '--format=%(refname):%(objectname)')

    def pinned_dolt(self, checkout):
        return json.loads(self.git(checkout, 'show', f'HEAD:{BRANCH}/index/dolt-head.json'))['commit']

    def dolt_head(self, root):
        repo = root / 'local/dolt/projects' / PID / 'repository'
        query = "SELECT HASHOF('HEAD') AS revision"
        return self.checked(repo, self.dolt, 'sql', '-r', 'csv', '-q', query).splitlines()[1]

    def seed_legacy(self, commit):
        self.box.bare.parent.mkdir()
        self.git(self.box.root, 'init', '-q', '--bare', '-b', 'main', self.box.bare)
        self.git(REPO, 'push', '-q', self.box.bare.as_uri(), f'{commit}:refs/heads/main')
        self.clone(self.box.store)
        self.box.pc.mkdir()
        seed_tool(self.dolt, self.box.pc / 'local')
        self.python(self.box.store, TOOLS / 'init-project.py', '--root', self.box.pc,
                    '--id', PID, '--adapter', 'codex', '--formal-tools', 'off')
        writer = self.box.wt
        knowledge = writer / PROJECT / NOTE
        knowledge.write_text('# Fixture checkpoint\n\nThe model bounds the revision above zero.\n',
                             encoding='utf-8')
        formal = knowledge.parent / 'formal'
        formal.mkdir()
        write_json(formal / 'claims.json', {'version': 1, 'claims': [
            {'id': 'positive-revision', 'knowledge': NOTE, 'model': 'revision.smt2'}]})
        (formal / 'revision.smt2').write_text(
            '(declare-const revision Int)\n(assert (>= revision 1))\n(assert (> revision 0))\n',
            encoding='utf-8')
        edit = self.box.root / 'graph.json'
        write_json(edit, {'version': 1, **GRAPH})
        self.python(writer, TOOLS / 'dependency-graph.py', 'apply', edit)
        self.python(writer, LEDGER, 'journal-add', 'selftest', 'TEST', ORIGINAL_ROW)
        self.python(writer, TOOLS / 'save.py', '--push', 'Publish fixture data and graph')
        before = self.pinned_dolt(writer)
        expect(self.dolt_head(self.box.pc) == before, 'Embedded fixture has a mismatched Dolt checkpoint')
        self.pass_step('embedded-save', dolt=before)
        return knowledge.read_bytes(), before

    def convert(self, launcher, releases, pin):
        shared_lock = self.box.root / 'architecture.json'
        write_json(shared_lock, pin)
        storage_main = self.box.root / 'main'
        self.clone(storage_main)
        package_tool = launcher / TOOLS / 'package_runtime.py'
        self.checked(launcher, sys.executable, package_tool, 'convert', '--repo', storage_main,
                     '--release-dir', releases, '--architecture', shared_lock)
        self.git(storage_main, 'commit', '-qm', 'Convert fixture storage main')
        self.git(storage_main, 'push', '-q', 'origin', 'main')

        migration = self.box.root / 'migration'
        self.clone(migration, branch=BRANCH)
        old_revision = self.git(migration, 'rev-parse', 'HEAD')
        extension = build_release(migration, old_revision, releases, PID)
        extension_lock = self.box.root / 'extension.json'
        write_json(extension_lock, extension)
        self.checked(launcher, sys.executable, package_tool, 'convert', '--repo', migration,
                     '--release-dir', releases, '--architecture', shared_lock, '--project', PID,
                     '--extension', extension_lock)
        self.git(migration, 'commit', '-qm', 'Convert fixture journal to locked packages')
        self.git(migration, 'push', '-q', 'origin', BRANCH)
        expect(not self.git(migration, 'ls-tree', 'HEAD', '--', 'infrastructure', (PROJECT / 'tools').as_posix()),
               'Converted journal still tracks packaged tools')
        new_revision = self.git(migration, 'rev-parse', 'HEAD')
        self.pass_step('journal-conversion', embeddedGit=old_revision, packagedGit=new_revision,
                       extension=extension)
        return new_revision

    def restore(self, launcher, releases, mode, git_pin, dolt_pin, note, architecture):
        root = self.box.root / mode
        root.mkdir()
        store = self.box.root / ('store-' + mode)
        self.clone(store)
        seed_tool(self.dolt, root / 'local')
        env = self.env
        if mode == 'auto':
            binding = root / 'local/z3.json'
            write_json(binding, {'version': 1, 'z3': {'python': str(self.z3_python)}})
            env = dict(self.env, AI_TOOL_RUNTIME_CONFIG=str(binding))
        choice = 'install' if mode == 'auto' else 'off'
        output = self.python(launcher, TOOLS / 'init-project.py', '--root', root, '--id', PID,
                             '--journal-store', store, '--release-dir', releases, '--adapter', 'codex',
                             '--formal-tools', choice, env=env)
        if mode == 'auto':
            expect('is available through' in output, 'The provisioned Z3 runtime did not pass the installer check')
        checkout = root / self.box.wt.name
        expect(self.git(checkout, 'rev-parse', 'HEAD') == git_pin
               and not self.git(checkout, 'status', '--porcelain'), 'Restore changed the exact Git snapshot')
        expect(self.dolt_head(root) == dolt_pin == self.pinned_dolt(checkout),
               'Restore did not open the Git-pinned Dolt revision')
        expect((checkout / PROJECT / NOTE).read_bytes() == note, 'Restore changed authored knowledge')
        expect(ORIGINAL_ROW in self.python(checkout, LEDGER, 'journal'),
               'Restore lost the author row')
        actual_graph = json.loads(self.python(checkout, TOOLS / 'dependency-graph.py', 'show'))
        expected_graph = {**GRAPH, 'project': PID, 'nodes': sorted(GRAPH['nodes'], key=lambda node: node['id'])}
        expect(actual_graph == expected_graph, 'Restore changed graph rows')
        proof = json.loads(self.python(checkout, TOOLS / 'formal-verify.py', '--commit', 'HEAD',
                                       *(['--strict'] if mode == 'auto' else []), env=env))
        if mode == 'auto':
            expect(proof['status'] == 'proved' and proof['commit'] == git_pin
                   and proof['architecturePackage'] == architecture
                   and [result['id'] for result in proof['results']] == ['positive-revision'],
                   'The restored proof was not bound to the expected package, claim and Git revision')
        else:
            expect(proof['status'] == 'disabled' and not proof['results'],
                   'Off mode unexpectedly replayed a proof')
        expect((root / 'AGENTS.md').is_file(), 'Restore did not install the Codex entrypoint')
        self.pass_step(f'recovery-{mode}', git=git_pin, dolt=dolt_pin, graph=actual_graph, proof=proof)
        return checkout, actual_graph

    def run(self, commit, result):
        releases = result.parent / 'candidate'
        pin = build_release(REPO, commit, releases)
        expect(pin['sourceCommit'] == commit, 'Build did not use the requested candidate commit')
        self.pass_step('candidate-build', architecture=pin)
        launcher = self.box.root / 'launcher'
        launcher.mkdir()
        project_files(launcher, [pin], releases, install=True)
        note, dolt_pin = self.seed_legacy(commit)
        # Keep only the candidate archive outside of the isolated fixture.
        fixture_releases = self.box.root / 'releases'
        fixture_releases.mkdir()
        archive = pin['sha256'] + '.zip'
        copy2(releases / archive, fixture_releases / archive)
        git_pin = self.convert(launcher, fixture_releases, pin)

        before = self.refs()
        hook = self.box.bare / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\necho attempted >> attachment-write.log\nexit 1\n',
                        encoding='utf-8', newline='\n')
        hook.chmod(0o755)
        off, off_graph = self.restore(launcher, fixture_releases, 'off', git_pin, dolt_pin, note, pin)
        _, auto_graph = self.restore(launcher, fixture_releases, 'auto', git_pin, dolt_pin, note, pin)
        expect(off_graph == auto_graph, 'Restored graph depends on the local solver choice')

        self.python(off, LEDGER, 'journal-add', 'selftest', 'TEST', LOCAL_ROW)
        self.python(off, TOOLS / 'save.py', 'Checkpoint a local-only row')
        saved = self.pinned_dolt(off)
        expect(saved != dolt_pin and saved == self.dolt_head(off.parent), 'Local save did not checkpoint new data')
        expect(LOCAL_ROW in self.python(off, LEDGER, 'journal'), 'Fresh reader lost the locally saved row')
        expect(self.refs() == before and not (self.box.bare / 'attachment-write.log').exists(),
               'A restore or local save attempted to write to its source')
        self.pass_step('local-save', git=self.git(off, 'rev-parse', 'HEAD'), dolt=saved)
        self.pass_step('read-only-source')
        write_json(result, {'version': 1, 'status': 'passed', 'architecture': pin,
                            'steps': self.steps, 'commands': self.commands})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True, help='Exact architecture source commit')
    parser.add_argument('--z3-python', required=True, type=Path, help='Local interpreter with the pinned Z3')
    parser.add_argument('--result', required=True, type=Path, help='Output receipt outside the checkout')
    args = parser.parse_args()
    require_local_execution()
    if not re.fullmatch('[0-9a-f]{40}', args.commit):
        parser.error('--commit requires a full source SHA')
    result = args.result.resolve()
    if result.is_relative_to(REPO) or result.exists() or not result.parent.is_dir():
        parser.error('--result requires a fresh path in an existing directory outside the checkout')
    z3_python = args.z3_python.resolve(strict=True)
    executable = binary(REPO.parent / 'local')
    if executable is None:
        parser.error('Provision the pinned local Dolt executable before this acceptance test')
    with TemporaryDirectory(prefix='pkg-') as scratch:
        fixture = Fixture(Path(scratch), executable, z3_python)
        expect(fixture.git(REPO, 'rev-parse', 'HEAD') == args.commit,
               'Run the package acceptance tool from the exact architecture candidate')
        fixture.run(args.commit, result)


if __name__ == '__main__':
    main()

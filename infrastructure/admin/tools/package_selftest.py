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
from temporary_directory import TemporaryDirectory
from time import monotonic

from dolt_selftest import Box, PC, binary, expect, seed_tool
from dolt_runtime import _release as dolt_release
from product_workflow_selftest import refused, run as run_product_workflow

REPO = Path(__file__).resolve().parents[3]
TOOLS = Path('infrastructure/deploy/tools')
LEDGER = Path('infrastructure/admin/tools/ledger.py')
PID = 'package-acceptance'
NEW_PID = 'package-genesis'
PROJECT = Path('projects') / PID
BRANCH = PROJECT.as_posix()
PACKAGE_METADATA = Path('infrastructure/deploy/package-metadata.json')
COMPONENT_CATALOG = Path('infrastructure/deploy/components/components.json')
EXPECTED_PACKAGE_METADATA = {
    'name': 'architecture-graph-proof-kit',
    'displayName': 'Architecture Graph & Proof Kit',
    'shortName': 'AGPK',
}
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
from package_runtime import build_release, project_files, verify_projection, read_pin


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


class Fixture:
    def __init__(self, root, executable, z3_python, lean_binding=None):
        self.box = Box(root)
        self.dolt = executable
        self.z3_python = z3_python
        self.lean_binding = lean_binding
        _, _, self.shared_dolt = dolt_release(root / 'host/toolchains', shared=True)
        self.shared_dolt.parent.mkdir(parents=True)
        copy2(executable, self.shared_dolt)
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
            'AGPK_HOST_STATE': str(root / 'host'),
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

    def clone(self, store, *, branch='main', origin=None):
        self.git(self.box.root, 'clone', '-q', '--branch', branch, (origin or self.box.bare).as_uri(), store)

    def refs(self, origin=None):
        return self.git(origin or self.box.bare, 'for-each-ref', '--format=%(refname):%(objectname)')

    def pinned_dolt(self, checkout, pid=PID):
        return json.loads(self.git(checkout, 'show', f'HEAD:projects/{pid}/index/dolt-head.json'))['commit']

    def dolt_head(self, root, pid=PID):
        repo = root / 'local/dolt/projects' / pid / 'repository'
        query = "SELECT HASHOF('HEAD') AS revision"
        return self.checked(repo, self.dolt, 'sql', '-r', 'csv', '-q', query).splitlines()[1]

    def protect_source(self, origin):
        hook = origin / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\necho attempted >> attachment-write.log\nexit 1\n',
                        encoding='utf-8', newline='\n')
        hook.chmod(0o755)
        return self.refs(origin)

    def check_source(self, origin, before):
        expect(self.refs(origin) == before and not (origin / 'attachment-write.log').exists(),
               'A new project, restore or local save attempted to write to its source')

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
        note = self.seed_data(writer)
        self.python(writer, TOOLS / 'save.py', '--push', 'Publish fixture data and graph')
        before = self.pinned_dolt(writer)
        expect(self.dolt_head(self.box.pc) == before, 'Embedded fixture has a mismatched Dolt checkpoint')
        self.pass_step('embedded-save', dolt=before)
        return note, before

    def seed_data(self, writer):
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
        return knowledge.read_bytes()

    def convert(self, launcher, releases, pin, previous):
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
        previous_lock = self.box.root / 'previous.json'
        write_json(previous_lock, previous)
        self.checked(launcher, sys.executable, package_tool, 'convert', '--repo', migration,
                     '--release-dir', releases, '--architecture', previous_lock, '--project', PID,
                     '--extension', extension_lock)
        self.git(migration, 'commit', '-qm', 'Convert fixture journal to locked packages')
        self.git(migration, 'push', '-q', 'origin', BRANCH)
        expect(not self.git(migration, 'ls-tree', 'HEAD', '--', 'infrastructure', (PROJECT / 'tools').as_posix()),
               'Converted journal still tracks packaged tools')
        new_revision = self.git(migration, 'rev-parse', 'HEAD')
        self.pass_step('journal-conversion', embeddedGit=old_revision, packagedGit=new_revision,
                       architecture=previous, extension=extension)
        return new_revision

    def upgrade(self, launcher, releases, old_git, dolt_pin):
        checkout = self.box.root / 'update'
        self.clone(checkout, branch=BRANCH)
        new_git = self.update_copy(launcher, releases, checkout, old_git, dolt_pin)
        self.git(checkout, 'push', '-q', 'origin', BRANCH)
        return new_git

    def update_copy(self, launcher, releases, checkout, old_git, dolt_pin):
        expect(self.git(checkout, 'rev-parse', 'HEAD') == old_git, 'Upgrade selected a different input snapshot')
        self.python(launcher, TOOLS / 'package_runtime.py', 'update', '--repo', checkout,
                    '--release-dir', releases, '--architecture', self.box.root / 'architecture.json',
                    '--project', PID)
        expect(self.git(checkout, 'diff', '--cached', '--name-only') == 'architecture-lock.json',
               'Package update staged journal content outside the architecture pin')
        self.git(checkout, 'commit', '-qm', 'Select the candidate package')
        new_git = self.git(checkout, 'rev-parse', 'HEAD')
        expect(self.pinned_dolt(checkout) == dolt_pin, 'Package update moved the Dolt checkpoint')
        self.pass_step('package-update', previousGit=old_git, git=new_git, dolt=dolt_pin)
        return new_git

    def create_packaged(self, launcher, releases, architecture, *, project=NEW_PID, label='new'):
        root = self.box.root / label
        root.mkdir()
        store = self.box.root / ('store-' + label)
        store.mkdir()
        self.git(store, 'init', '-q', '-b', 'main')
        self.git(store, 'commit', '--allow-empty', '-qm', 'Start a new journal repository')
        self.python(launcher, TOOLS / 'package_runtime.py', 'convert', '--repo', store,
                    '--release-dir', releases, '--architecture', self.box.root / 'architecture.json')
        expected_attributes = self.git(REPO, 'rev-parse', architecture['sourceCommit'] + ':.gitattributes')
        expect(self.git(store, 'hash-object', '--no-filters', '.gitattributes') == expected_attributes,
               'New data-only storage did not seed the pinned release Git attributes')
        self.git(store, 'commit', '-qm', 'Select the candidate package for new journals')
        (root / 'local').mkdir()
        binding = root / 'local/z3.json'
        write_json(binding, {'version': 1, 'z3': {'python': str(self.z3_python)}})
        env = dict(self.env, AI_TOOL_RUNTIME_CONFIG=str(binding))
        self.python(launcher, TOOLS / 'init-project.py', '--root', root, '--id', project,
                    '--journal-store', store, '--release-dir', releases, '--adapter', 'codex',
                    '--formal-tools', 'install', env=env)
        checkout = root / ('wt-' + store.name)
        expect(self.git(checkout, 'branch', '--show-current') == f'projects/{project}'
               and not self.git(checkout, 'status', '--porcelain'), 'New journal was not committed locally')
        expect(json.loads(self.git(checkout, 'show', 'HEAD:architecture-lock.json')) == architecture
               and not self.git(checkout, 'ls-tree', 'HEAD', '--', 'infrastructure'),
               'New project did not inherit the data-only main package pin')
        storage = json.loads(self.git(checkout, 'show', f'HEAD:projects/{project}/index/db-storage.json'))
        expect(storage == {'version': 1, 'backend': 'dolt', 'workingStore': 'dolt'},
               'New packaged journal did not initialize direct Dolt')
        roster = f'projects/{project}/index/graph-sources.json'
        if not (checkout / TOOLS / 'project_module.py').is_file():
            expect(not (checkout / roster).exists(), 'Launcher generated data outside the legacy release')
        else:
            expect(json.loads(self.git(checkout, 'show', 'HEAD:' + roster)) ==
                   {'version': 1, 'project': project, 'products': []}, 'Unexpected new product roster')
        dolt_pin = self.pinned_dolt(checkout, project)
        expect(self.dolt_head(root, project) == dolt_pin and (root / 'AGENTS.md').is_file(),
               'New journal did not activate its exact Dolt checkpoint and Codex entrypoint')
        expect(not (root / 'local/dolt/runtime').exists(), 'Genesis provisioned a duplicate Dolt executable')
        self.pass_step('packaged-genesis', project=project, git=self.git(checkout, 'rev-parse', 'HEAD'),
                       dolt=dolt_pin, architecture=architecture)
        return checkout

    def restore(self, launcher, releases, mode, git_pin, dolt_pin, note, architecture, *,
                label=None, origin=None, legacy_runtime=False, local_snapshot=None):
        label = label or mode
        root = self.box.root / label
        root.mkdir()
        store = self.box.root / ('store-' + label)
        (root / 'local').mkdir()
        if local_snapshot is None:
            self.clone(store, origin=origin)
        else:
            journal, backup = local_snapshot
            self.local_journal(store, journal, git_pin)
            db = root / 'local/dolt/projects' / PID / 'repository'
            db.parent.mkdir(parents=True)
            self.checked(root, self.dolt, 'clone', '--branch', 'working', '--single-branch',
                         backup.as_uri(), db)
        if legacy_runtime:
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
        checkout = root / (self.box.wt.name if local_snapshot is None else 'wt-' + store.name)
        expect(self.git(checkout, 'rev-parse', 'HEAD') == git_pin
               and not self.git(checkout, 'status', '--porcelain'), 'Restore changed the exact Git snapshot')
        expect(json.loads(self.git(checkout, 'show', 'HEAD:architecture-lock.json')) == architecture,
               'Restore used a different architecture lock')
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
        if not legacy_runtime:
            expect(not (root / 'local/dolt/runtime').exists(), 'Recovery provisioned a duplicate Dolt executable')
        self.pass_step(f'recovery-{label}', git=git_pin, dolt=dolt_pin, graph=actual_graph, proof=proof)
        return checkout, actual_graph

    def verify_controls(self, launcher, pin):
        evidence = self.checked(REPO, sys.executable, '-I', '-B',
                                REPO/'docs/development/release_controls.py', launcher)
        self.pass_step('reviewed-controls', architecture=pin, observations=json.loads(evidence))

    def verify_assertions(self, launcher, commit, result):
        # Run the installed probe against exact candidate Git blobs. This is
        # independent of the number of tests the release runner discovered.
        output = result.parent/'assertions'
        cmd = [sys.executable,'-B',str(launcher/TOOLS/'unittest_evidence.py'),
               '--repo',str(REPO),'--commit',commit,'--output',str(output),
               '--plan','infrastructure/admin/knowledge/assertion-cases.json',
               '--lean-binding',str(self.lean_binding)]
        run = subprocess.run(cmd,cwd=launcher,env=self.env,capture_output=True,timeout=900,
                             stdin=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        expect(run.returncode==0,'Check assertion measurements and model: '+run.stderr.decode('utf8','replace')[-1000:])
        summary = json.loads(run.stdout)
        raw = (output/'report.json').read_bytes()
        from hashlib import sha256
        doc = json.loads(raw)
        expect(doc['revision']==commit==summary['revision'] and sha256(raw).hexdigest()==summary['reportSha256']
               and doc['model']['intervalExamples']==120 and doc['model']['designCombinations']==36
               and doc['model']['combinations']==81 and doc['model']['status']=='classification-only',
               'Assertion observations belong to a different revision or decision model')
        # These controls check the ability to distinguish equivalent edits,
        # message changes and behavioral faults. They are not a coverage score.
        expected = {'nested-message':'diagnostic','external-message':'diagnostic',
                    'nested-redundancy':'survived','nested-both':'detected','nested-behavior':'detected',
                    'external-unrelated':'detected','same-status':'detected','late-edits':'detected',
                    'busy':'detected','prior-route':'detected','incomplete':'detected',
                    'implicit-watch':'detected','stopped-watch':'detected',
                    'explicit-registration':'detected','prior-content':'detected'}
        expect(len(doc['cases'])==len(expected) and {r['id']:r['finding'] for r in doc['cases']}==expected,
               'Unexpected behavior or diagnostic coverage. Inspect assertions/report.json')
        self.pass_step('unittest-assertion-controls',**summary)

    def verify_development_cycle(self, launcher):
        binding = json.loads(self.lean_binding.read_text(encoding='utf-8-sig'))
        executable = Path(binding['path']).resolve(strict=True)
        from hashlib import file_digest

        with executable.open('rb') as binary_stream:
            expect(file_digest(binary_stream, 'sha256').hexdigest() == binding['sha256'],
                   'The local Lean binding differs from the checked binary')
        model = Path('infrastructure/admin/knowledge/formal/unified-architecture/VerifiedDevelopmentCycle.lean')
        output = self.python(launcher, TOOLS / 'resource-manager.py', 'run', '--tool', 'lean',
                             '--cpu-slots', '1', '--ram-mib', '512', '--timeout', '30',
                             '--', executable, launcher / model)
        expected = ('EvidenceBoundCycle.completed : Cycle 9 1 true 7', 'EvidenceBoundCycle.readiness',
                    'EvidenceBoundCycle.assertionSeparates', 'EvidenceBoundCycle.alwaysGreenRejected',
                    'ChatPreparation.unfinishedCanAdvance', 'ChatPreparation.strictProgress',
                    'ChatPreparation.delegationRequiresDeliveredProof', 'ChatPreparation.circularRegistrationStalls',
                    'WorkerJournalLock.admittedWorkerCanStart', 'WorkerJournalLock.saveExcludedDuringSnapshot',
                    'WorkerJournalLock.saveCanFollowPreflight', 'WorkerJournalLock.nestedPrimaryWaits')
        expect(all(item in output for item in expected) and 'sorryAx' not in output,
               'Lean did not establish the modeled completed cycle and its exclusions')
        self.pass_step('evidence-bound-cycle-native-lean', result=output)
        view_model = launcher / model.with_name('GraphView.lean')
        output = self.python(launcher, TOOLS / 'resource-manager.py', 'run', '--tool', 'lean',
                             '--cpu-slots', '1', '--ram-mib', '512', '--timeout', '30',
                             '--', executable, view_model)
        for theorem in ('summaryPathsHaveWitnesses', 'sameReachabilityAtPorts', 'naiveFoldInventsPath',
                        'typedPathIffOriginalWitness', 'everyVertexReachesProject',
                        'projectStructurallyConnected', 'membershipCannotServeAsSubjectStep',
                        'uncoveredFactCannotReachProject'):
            expect(f"'GraphView.{theorem}' does not depend on any axioms" in output,
                   'Missing axiom-free graph proof: ' + theorem)
        self.pass_step('graph-view-native-lean', result=output)

        advisory_model = launcher / model.with_name('AdvisoryWorkflow.lean')
        output = self.python(launcher, TOOLS / 'resource-manager.py', 'run', '--tool', 'lean',
                             '--cpu-slots', '1', '--ram-mib', '512', '--timeout', '30',
                             '--', executable, advisory_model)
        for theorem in ('ordinaryWorkWithMissingProof', 'nativePermissionPreserved',
                        'delegationRequiresPrimary', 'verificationRequiresSameRevision',
                        'authorizedRequestsQueueWhileBusy', 'developmentWithoutEvidence',
                        'mixedTransferRequiresEvidence', 'pairRequiresBoth', 'openRangePreservesLater',
                        'matchingRangeCannotProveObservation'):
            expect(f"'AdvisoryWorkflow.{theorem}' does not depend on any axioms" in output,
                   'Missing axiom-free advisory workflow proof: ' + theorem)
        self.pass_step('advisory-workflow-native-lean', result=output)

        output = self.python(launcher, TOOLS / 'resource-manager.py', 'run', '--tool', 'lean',
                             '--cpu-slots', '1', '--ram-mib', '512', '--timeout', '30',
                             '--', executable, launcher / model.with_name('ChatGraphObservation.lean'))
        for theorem in ('scopedGraphCyclePossibleWithoutFormalPlan', 'foreignContextDoesNotCount',
                        'laterWorkNeedsAnotherResult', 'outagePreservesOrdinaryWorkAndStop',
                        'automaticContextRequiresBinding', 'automaticContextAndOrdinaryWorkWithoutMonitor',
                        'missingPublicationPreservesWorkAndStop', 'cannotBorrowWrite', 'writeThenConfirm'):
            expect(f"'ChatGraphObservation.{theorem}' does not depend on any axioms" in output,
                   'Missing axiom-free chat graph observation proof: ' + theorem)
        self.pass_step('chat-graph-observation-native-lean', result=output)

        output = self.python(launcher, TOOLS / 'resource-manager.py', 'run', '--tool', 'lean',
                             '--cpu-slots', '1', '--ram-mib', '512', '--timeout', '30',
                             '--', executable, launcher / model.with_name('ProjectAdapter.lean'))
        for theorem in ('availableWithoutExtension', 'coreRouteIndependent', 'dispatchRequiresExactProject',
                        'dispatchRequiresExactRelease', 'dispatchRequiresDeclaredOperation',
                        'verifiedRequestReachable', 'unknownStopsWithoutRetry'):
            expect(f"'ProjectAdapter.{theorem}' does not depend on any axioms" in output,
                   'Missing axiom-free project adapter proof: ' + theorem)
        self.pass_step('project-adapter-native-lean', result=output)

    def verify_components(self, launcher, checkouts):
        catalog = json.loads((launcher / COMPONENT_CATALOG).read_bytes())
        modules = catalog['modules']
        expect(catalog['version'] == 1 and set(modules) == {'core', 'required', 'recommended'},
               'Invalid release module catalog')
        required = modules['required']['components']
        expect(set(required) == {'dependency-graph', 'dolt'}
               and required['dependency-graph']['requires'] == ['dolt'],
               'The base profile must include the graph and its versioned store')
        files = {COMPONENT_CATALOG.as_posix(), catalog['entrypoint']}
        for module in modules.values():
            files.add(module['guide'])
            files.update(module.get('tools', []))
            for component in module.get('components', {}).values():
                files.update(component['tools'])
                if 'runtimeLock' in component:
                    files.add(component['runtimeLock'])
        for filename in sorted(files):
            original = (launcher / filename).read_bytes()
            for checkout in checkouts:
                expect((checkout / filename).read_bytes() == original,
                       f'Installed module file differs from the archive: {filename}')
        for name in ('README.md', 'AI.md', 'AGENTS.md', 'CLAUDE.md'):
            expect(catalog['entrypoint'] in (launcher / name).read_text(encoding='utf-8'),
                   f'{name} does not discover the AGPK entrypoint')
        for checkout in checkouts:
            expect('AI.md' in (checkout.parent / 'AGENTS.md').read_text(encoding='utf-8'),
                   'The generated client entrypoint does not discover the common map')
        self.pass_step('installed-component-modules', modules=list(modules), checkedFiles=len(files))

    def verify_shared_bytes(self, pin, checkouts):
        from hashlib import sha256

        projects = set()
        identities = set()
        for checkout in checkouts:
            branch = self.git(checkout, 'branch', '--show-current')
            project = branch.removeprefix('projects/')
            projects.add(project)
            expect(read_pin(checkout) == pin, 'Project selected a different core')
            hashes = verify_projection(checkout, project, core_only=True)
            identities.add(sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest())
            expect(not self.git(checkout, 'ls-files', '--', 'infrastructure'),
                   'A project adopted shared files as its own')
        expect(len(projects) >= 2 and len(identities) == 1, 'Core projections differ across projects')
        self.pass_step('identical-core-across-projects', projects=sorted(projects), copies=len(checkouts),
                       files=len(hashes), contentSha256=identities.pop(), archiveSha256=pin['sha256'])

    def local_journal(self, destination, journal, revision):
        # Import the exact commit into this fixture's own refs, without configuring an origin.
        self.git(self.box.root, 'init', '-q', '-b', 'main', destination)
        self.git(destination, 'fetch', '-q', '--no-tags', journal.as_uri(), revision)
        self.git(destination, 'branch', BRANCH, 'FETCH_HEAD')

    def run_local(self, commit, previous_commit, result):
        releases = result.parent / 'candidate'
        candidate = build_release(REPO, commit, releases)
        previous = build_release(REPO, previous_commit, releases)
        expect(previous != candidate, 'Use distinct previous and candidate package pins')
        launcher = self.box.root / 'launcher'
        prior_launcher = self.box.root / 'previous-launcher'
        for path, pin in ((launcher, candidate), (prior_launcher, previous)):
            path.mkdir()
            project_files(path, [pin], releases, install=True)
        expect(json.loads((launcher / PACKAGE_METADATA).read_bytes()) == EXPECTED_PACKAGE_METADATA,
               'Candidate package metadata differs from the AGPK identity')
        self.verify_controls(launcher, candidate)
        lock = self.box.root / 'architecture.json'
        write_json(lock, previous)
        source = self.create_packaged(launcher, releases, previous, project=PID, label='prior')
        note = self.seed_data(source)
        self.python(source, TOOLS / 'save.py', '--local-only', 'Save synthetic journal, graph and claim')
        old_git = self.git(source, 'rev-parse', 'HEAD')
        dolt_pin = self.pinned_dolt(source)
        expect(self.dolt_head(source.parent) == dolt_pin, 'Original Git and Dolt checkpoints disagree')
        original_refs = self.refs(source)
        # Keep an unsaved draft in the originating worktree throughout the rehearsal.
        draft = source / PROJECT / 'knowledge/pending.md'
        pending = b'# Unpublished draft\n'
        draft.write_bytes(pending)
        original_status = self.git(source, 'status', '--porcelain')
        backup = self.box.root / 'database-backup'
        backup.mkdir()
        repo = source.parent / 'local/dolt/projects' / PID / 'repository'
        self.checked(repo, self.dolt, 'backup', 'sync-url', backup.as_uri())
        write_json(lock, candidate)
        updated = self.box.root / 'upgrade'
        self.local_journal(updated, source, old_git)
        self.git(updated, 'switch', '-q', BRANCH)
        invalid = self.box.root / 'rejected-architecture.json'
        # The archive exists and has the correct digest, but the supplied source ID is wrong.
        write_json(invalid, {**candidate, 'sourceCommit': previous_commit})
        refused(self, launcher, 'Package provenance differs from pin', sys.executable,
                launcher / TOOLS / 'package_runtime.py', 'update', '--repo', updated,
                '--release-dir', releases, '--architecture', invalid, '--project', PID)
        expect(self.git(updated, 'rev-parse', 'HEAD') == old_git and not self.git(updated, 'status', '--porcelain'),
               'Rejected package update modified the journal')
        self.pass_step('rejected-package-provenance', git=old_git)
        updated_git = self.update_copy(launcher, releases, updated, old_git, dolt_pin)

        fresh = self.create_packaged(launcher, releases, candidate)
        off, off_graph = self.restore(launcher, releases, 'off', updated_git, dolt_pin, note, candidate,
                                      local_snapshot=(updated, backup))
        auto, auto_graph = self.restore(launcher, releases, 'auto', updated_git, dolt_pin, note, candidate,
                                        local_snapshot=(updated, backup))
        _, rollback_graph = self.restore(prior_launcher, releases, 'off', old_git, dolt_pin, note, previous,
                                         label='rollback', local_snapshot=(source, backup))
        expect(off_graph == auto_graph == rollback_graph, 'Recovery changed the fixture graph')
        self.verify_components(launcher, (fresh, off, auto))
        self.python(off, LEDGER, 'journal-add', 'selftest', 'TEST', LOCAL_ROW)
        self.python(off, TOOLS / 'save.py', '--local-only', 'Save an independent restored journal')
        saved = self.pinned_dolt(off)
        expect(saved != dolt_pin and saved == self.dolt_head(off.parent)
               and LOCAL_ROW in self.python(off, LEDGER, 'journal'), 'Restored local save failed')
        expect(self.refs(source) == original_refs and self.dolt_head(source.parent) == dolt_pin
               and self.git(source, 'status', '--porcelain') == original_status and draft.read_bytes() == pending
               and LOCAL_ROW not in self.python(source, LEDGER, 'journal'), 'Rehearsal changed the source journal')
        self.pass_step('local-save-and-original-draft', git=self.git(off, 'rev-parse', 'HEAD'), dolt=saved)
        if self.lean_binding:
            self.verify_development_cycle(launcher)
            self.verify_assertions(launcher,commit,result)
        run_product_workflow(self, fresh, NEW_PID)
        self.verify_shared_bytes(candidate, (fresh, off, auto))
        write_json(result, {'version': 1, 'status': 'rehearsed', 'profile': 'local-package-rehearsal',
                            'qualified': False, 'architecture': candidate, 'previousArchitecture': previous,
                            'excluded': ['Git and Dolt publication and transport-ref recovery',
                                         'Embedded journal conversion and project extension migration',
                                         'Other stages of the full release verification profile'],
                            'steps': self.steps, 'commands': self.commands})

    def run(self, commit, result):
        releases = result.parent / 'candidate'
        pin = build_release(REPO, commit, releases)
        expect(pin['sourceCommit'] == commit, 'Build did not use the requested candidate commit')
        launcher = self.box.root / 'launcher'
        launcher.mkdir()
        project_files(launcher, [pin], releases, install=True)
        metadata = json.loads((launcher / PACKAGE_METADATA).read_bytes())
        expect(metadata == EXPECTED_PACKAGE_METADATA, 'The archive has incorrect AGPK package metadata')
        self.pass_step('candidate-build', architecture=pin, packageMetadata=metadata)
        self.verify_controls(launcher, pin)
        if self.lean_binding:
            self.verify_development_cycle(launcher)
            self.verify_assertions(launcher,commit,result)
        note, dolt_pin = self.seed_legacy(commit)
        # Keep only the candidate archive outside of the isolated fixture.
        fixture_releases = self.box.root / 'releases'
        fixture_releases.mkdir()
        archive = pin['sha256'] + '.zip'
        copy2(releases / archive, fixture_releases / archive)
        previous_commit = self.git(REPO, 'rev-parse', f'{commit}^')
        previous = build_release(REPO, previous_commit, fixture_releases)
        old_git = self.convert(launcher, fixture_releases, pin, previous)
        rollback = self.box.root / 'rollback-source' / self.box.bare.name
        rollback.parent.mkdir()
        self.git(self.box.root, 'clone', '-q', '--mirror', '--no-local', self.box.bare.as_uri(), rollback)
        rollback_before = self.protect_source(rollback)
        git_pin = self.upgrade(launcher, fixture_releases, old_git, dolt_pin)

        before = self.protect_source(self.box.bare)
        new = self.create_packaged(launcher, fixture_releases, pin)
        run_product_workflow(self, new, NEW_PID)
        off, off_graph = self.restore(launcher, fixture_releases, 'off', git_pin, dolt_pin, note, pin)
        auto, auto_graph = self.restore(launcher, fixture_releases, 'auto', git_pin, dolt_pin, note, pin)
        _, rollback_graph = self.restore(launcher, fixture_releases, 'off', old_git, dolt_pin, note,
                                         previous, label='rollback', origin=rollback, legacy_runtime=True)
        expect(off_graph == auto_graph == rollback_graph, 'Restored graph depends on the solver mode or release')
        name_bytes = (launcher / PACKAGE_METADATA).read_bytes()
        for checkout in (new, off, auto):
            expect((checkout / PACKAGE_METADATA).read_bytes() == name_bytes,
                   'A clean installation differs from the archive package metadata')
        self.pass_step('installed-package-metadata', packageMetadata=metadata)
        self.verify_components(launcher, (new, off, auto))

        self.python(off, LEDGER, 'journal-add', 'selftest', 'TEST', LOCAL_ROW)
        self.python(off, TOOLS / 'save.py', 'Checkpoint a local-only row')
        saved = self.pinned_dolt(off)
        expect(saved != dolt_pin and saved == self.dolt_head(off.parent), 'Local save did not checkpoint new data')
        expect(LOCAL_ROW in self.python(off, LEDGER, 'journal'), 'Fresh reader lost the locally saved row')
        self.check_source(self.box.bare, before)
        self.check_source(rollback, rollback_before)
        self.pass_step('local-save', git=self.git(off, 'rev-parse', 'HEAD'), dolt=saved)
        self.verify_shared_bytes(pin, (new, off, auto))
        self.pass_step('read-only-source')
        write_json(result, {'version': 1, 'status': 'passed', 'architecture': pin,
                            'steps': self.steps, 'commands': self.commands})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True, help='Exact architecture source commit')
    parser.add_argument('--z3-python', required=True, type=Path, help='Local interpreter with the pinned Z3')
    parser.add_argument('--lean-binding', type=Path, help='Exercise Workflow 3 with native Lean')
    parser.add_argument('--local-only', action='store_true',
                        help='Rehearse a package upgrade and rollback on independent local journal copies')
    parser.add_argument('--previous-commit', help='Full prior package source SHA for --local-only')
    parser.add_argument('--result', required=True, type=Path, help='Output receipt outside the checkout')
    args = parser.parse_args()
    require_local_execution()
    if not re.fullmatch('[0-9a-f]{40}', args.commit):
        parser.error('--commit requires a full source SHA')
    if args.local_only != bool(args.previous_commit) or (
            args.local_only and (not re.fullmatch('[0-9a-f]{40}', args.previous_commit)
                                 or args.previous_commit == args.commit)):
        parser.error('--local-only requires a distinct full --previous-commit')
    result = args.result.resolve()
    if result.is_relative_to(REPO) or result.exists() or not result.parent.is_dir():
        parser.error('--result requires a fresh path in an existing directory outside the checkout')
    z3_python = args.z3_python.resolve(strict=True)
    executable = binary(REPO.parent / 'local')
    if executable is None:
        parser.error('Provision the pinned local Dolt executable before this acceptance test')
    with TemporaryDirectory(prefix='pkg-') as scratch:
        fixture = Fixture(Path(scratch), executable, z3_python, args.lean_binding)
        expect(fixture.git(REPO, 'rev-parse', 'HEAD') == args.commit,
               'Run the package acceptance tool from the exact architecture candidate')
        try:
            if args.local_only:
                # Never inherit an operator's global Git config or writable Dolt home in the fixture.
                config = Path(scratch) / 'git.config'
                config.write_text('[core]\n\tlongpaths = true\n', encoding='ascii')
                fixture.env.update(GIT_CONFIG_GLOBAL=str(config), DOLT_ROOT_PATH=str(Path(scratch) / 'dolt-home'))
                (Path(scratch) / 'dolt-home').mkdir()
                fixture.run_local(args.commit, args.previous_commit, result)
            else:
                fixture.run(args.commit, result)
        finally:
            if (Path(scratch) / 'host' / 'cycle-supervision.sqlite').is_file():
                sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
                from cycle_supervisor import request_stop
                from resource_manager import singleton
                from time import sleep

                host = Path(scratch) / 'host'
                request_stop(host)
                deadline = monotonic() + 20
                while True:
                    try:
                        with singleton('cycle-supervisor', host):
                            break
                    except BlockingIOError:
                        if monotonic() >= deadline:
                            raise RuntimeError('The isolated architecture supervisor did not stop')
                        sleep(0.2)


if __name__ == '__main__':
    main()

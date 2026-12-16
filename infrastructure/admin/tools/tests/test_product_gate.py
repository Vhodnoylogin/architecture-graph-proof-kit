"""Product Git checkpoints and explicitly checked implementation trees are independent."""
from contextlib import ExitStack
from importlib import import_module
from io import StringIO
from types import SimpleNamespace
import os
from contextlib import redirect_stderr
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
gate = import_module('product-gate')
controls = import_module('product_controls')
plan_tool = import_module('product_plan')
test_runner = import_module('product_test_run')
sources = import_module('federated_graph_sources')
dolt_runtime = import_module('dolt_runtime')
DOLT = os.environ.get('DOLT_TEST_BINARY') or dolt_runtime.binary(Path(__file__).resolve().parents[5] / 'local')
ORIGIN = 'https://github.com/example/demo.git'
PRODUCT = 'demo'
PROJECT = 'testing'
ACCEPTANCE = {'status': 'required', 'scenario': 'Open the demo', 'criteria': ['The demo reports ready']}
LFS = ('#!/bin/sh\n'
       'command -v git-lfs >/dev/null 2>&1 || { printf >&2 "\\n%s\\n\\n" '
       '"This repository is configured for Git LFS but \'git-lfs\' was not found on your path. '
       'If you no longer wish to use Git LFS, remove this hook by deleting the \'pre-push\' file in the hooks '
       'directory (set by \'core.hookspath\'; usually \'.git/hooks\')."; exit 2; }\n'
       'git lfs pre-push "$@"\n')


class DevelopmentBranchPolicyTest(unittest.TestCase):
    def test_only_explicit_short_development_branch_names_are_accepted(self):
        def check(branches, **options):
            rule = {'requiredChecks': ['test'], 'developmentBranches': branches, **options}
            return controls.check_policy({'version': 1, 'products': {PRODUCT: rule}})[PRODUCT]

        names = ['develop', 'draft/integration']
        for options in ({}, {'workflow': 4}):
            self.assertEqual(check(names, **options)['developmentBranches'], names)
        for invalid in (None, 'develop', [], [''], [False], ['HEAD'], ['main'], ['master'],
                        ['develop', 'develop'], ['refs/heads/develop'], ['refs/tags/develop'],
                        ['draft/*'], ['draft//name'], ['draft/../main'], ['draft/name.lock'],
                        ['draft name'], ['develop:main'], ['draft@{0}']):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check(invalid)


class ProductGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.host = self.root / 'host'
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.host)}))
        self.product = self.root / 'product with spaces'
        self.journal = self.root / 'journal'
        self.disabled = self.root / 'empty-hooks'
        self.product.mkdir()
        self.journal.mkdir()
        self.disabled.mkdir()
        self.git(self.product, 'init', '-q', '-b', 'main')
        self.git(self.product, 'remote', 'add', 'origin', ORIGIN)
        self.git(self.journal, 'init', '-q', '-b', f'projects/{PROJECT}')
        self.file = self.product / 'src.txt'
        self.file.write_text('baseline\n')
        self.commit(self.product, 'baseline', skip=True)
        self.checkout = gate.Checkout(self.product)
        self.baseline = self.checkout.head()
        self.git(self.product, 'update-ref', 'refs/remotes/origin/main', self.baseline)
        self.project = self.journal / 'projects' / PROJECT
        self.project.mkdir(parents=True)
        self.plan = self.project / 'knowledge/product-plans/next.json'
        self.plan.parent.mkdir(parents=True)
        gate.write_metadata(self.plan, {'id': 'next'})
        self.proof_input = self.plan.parent / 'model.smt2'
        self.proof_input.write_bytes(b'(assert true)\n')
        self.commit(self.journal, 'seed journal', skip=True)
        self.receipt = self.plan.with_suffix('.receipt.json')
        gate.write_metadata(self.receipt, {'id': 'next', 'product': PRODUCT, 'productCommit': self.baseline,
                                           'planSha256': gate.graph.digest(self.plan.read_bytes()),
                                           'journalCommit': gate.Checkout(self.journal).head(),
                                           'inputs': {'files': {
                                               self.proof_input.relative_to(self.journal).as_posix():
                                                   gate.graph.digest(self.proof_input.read_bytes())}},
                                           'checks': [{'candidate': {'status': 'covers'},
                                                       'negative': {'status': 'weaker'}}]})

    def git(self, path, *args, check=True):
        # Avoid user-level Git settings affecting disposable fixture repositories.
        return subprocess.run(['git', '-C', str(path), '-c', 'user.name=Product Gate',
                               '-c', 'user.email=gate@example.invalid', '-c', 'commit.gpgsign=false',
                               '-c', 'core.autocrlf=false', *args], capture_output=True, check=check, timeout=20)

    def commit(self, path, message, *, skip=False, check=True):
        config = ('-c', f'core.hooksPath={self.disabled}') if skip else ()
        self.git(path, 'add', '-A')
        return self.git(path, *config, 'commit', '-qm', message, check=check)

    def install(self, dry_run=False):
        return gate.install(self.checkout, self.journal, PRODUCT, read_only=dry_run)

    def available_journal(self, *, development_branches=None):
        nodes = {PRODUCT: {'id': PRODUCT, 'kind': 'product', 'payload': {'repository': ORIGIN}}}
        rule = {'requiredChecks': ['test']}
        if development_branches is not None:
            rule['developmentBranches'] = development_branches
        mocks = ExitStack()
        mocks.enter_context(patch.object(gate.graph_cli, 'active_project', return_value=(PROJECT, {})))
        mocks.enter_context(patch.object(gate, 'saved_graph', return_value=('x', 'y', nodes, [])))
        mocks.enter_context(patch.object(gate, 'policy_at', return_value={PRODUCT: rule}))
        return mocks

    def mock_proof(self):
        mocks = self.available_journal()
        mocks.enter_context(patch.object(plan_tool, 'read_plan', return_value={'id': 'next'}))
        mocks.enter_context(patch.object(plan_tool, 'read_receipt', return_value=gate.read_metadata(self.receipt)))
        store = mocks.enter_context(patch.object(gate, 'ProjectStore')).return_value
        store.local = self.root / 'local'
        store.native.graph_snapshot.return_value = ([], [])
        mocks.enter_context(patch.object(plan_tool, 'check_scope'))
        mocks.enter_context(patch.object(plan_tool, 'check_plan', side_effect=AssertionError('Git must not run the solver')))
        return mocks

    def enroll_workflow2(self):
        gate.write_metadata(self.project / 'knowledge/product-controls.json',
                            {'version': 1, 'products': {PRODUCT: {'requiredChecks': ['test'], 'workflow': 2}}})

    def write_workflow2_plan(self):
        gate.write_metadata(self.plan, {
            'version': 2, 'id': 'next', 'product': PRODUCT, 'summary': 'Implement demo',
            'features': ['demo-feature'], 'decisions': [1], 'requirements': ['demo-requirement'],
            'impact': {'nodes': [], 'edges': [], 'removeEdges': []},
            'models': [{'obligation': 'demo-obligation', 'contract': 'knowledge/contract.json',
                        'candidate': 'knowledge/candidate.smt2', 'negative': 'knowledge/negative.smt2',
                        'evidence': []}],
            'productAcceptance': ACCEPTANCE,
        })
        receipt = gate.read_metadata(self.receipt)
        receipt['checks'][0]['obligation'] = 'demo-obligation'
        receipt.update({'version': 1, 'doltRevision': '1' * 32, 'impactSha256': '2' * 64,
                        'planSha256': gate.graph.digest(self.plan.read_bytes())})
        gate.write_metadata(self.receipt, receipt)
        return gate.plan_reference(self.journal, PROJECT, self.plan, self.receipt)

    def write_saved_record(self, filename, record):
        path = f'knowledge/product-changes/{filename}.json'
        gate.write_metadata(self.project / path, record)
        return {'payload': {'path': path, 'record': gate.graph.digest(gate.graph.compact(record).encode('utf-8'))}}

    def check_saved(self, commit, node):
        revision = gate.Checkout(self.journal).head()
        gate.check_saved_record(self.journal, PROJECT, revision, self.checkout, commit, PRODUCT, node, ['test'])

    def test_dry_run_and_real_commit_without_a_plan(self):
        script = self.journal / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        script.parent.mkdir(parents=True)
        script.write_text('pass\n')
        client_config = self.root / '.codex/hooks.json'
        with self.available_journal(), patch.object(gate.graph_cli, 'active_project',
                                                    return_value=(PROJECT, {'aiAdapter': 'codex'})):
            preview = self.install(dry_run=True)
            self.assertEqual(preview['status'], 'ready')
            self.assertEqual(preview['clientHooks'], 'unchecked')
            self.assertFalse(self.checkout.binding_path.exists())
            self.assertFalse(client_config.exists())
            self.assertFalse(self.host.exists())
            self.assertEqual(set(gate.hook_states(self.checkout).values()), {'missing'})
            installed = self.install()
            self.assertEqual(installed['status'], 'installed')
            self.assertEqual(installed['clientHooks'], 'requires-client-trust')
        self.assertIn(b'cycle-client-hook.py', client_config.read_bytes())
        self.assertNotIn(b'codex_autosave.py', client_config.read_bytes())
        with gate.supervisor.database(self.host) as db:
            target = db.execute('SELECT product, required_test FROM targets').fetchone()
            self.assertEqual(tuple(target), (PRODUCT, 1))
        self.assertIsNone(gate.supervisor.status(self.journal, PROJECT, root=self.host)['watcherPid'])
        self.file.write_bytes(b'change without plan\n')
        self.commit(self.product, 'local checkpoint')
        self.assertNotEqual(self.checkout.head(), self.baseline)
        self.assertEqual(self.checkout.run('show', 'HEAD:src.txt').stdout, b'change without plan\n')
        self.assertFalse(self.checkout.plan_path.exists())
        self.assertFalse((self.checkout.common / gate.STATE / 'staged').exists())

    def test_custom_hooks_are_preserved(self):
        existing = self.checkout.hooks_path() / 'pre-push'
        existing.write_bytes(b'#!/bin/sh\nexit 42\n')
        with self.assertRaisesRegex(ValueError, 'Existing Git hooks were preserved'):
            self.install()
        self.assertEqual(existing.read_bytes(), b'#!/bin/sh\nexit 42\n')
        self.assertFalse(self.checkout.binding_path.exists())
        self.git(self.product, 'config', 'core.hooksPath', str(self.disabled))
        with self.assertRaisesRegex(ValueError, 'Existing core.hooksPath'):
            self.install()

    def test_pinned_hooks_preserve_private_guards_and_complete_push_input(self):
        hooks = self.checkout.hooks_path()
        originals = {
            'pre-commit': b'#!/bin/sh\necho "prior private commit guard" >&2\nexit 42\n',
            'pre-push': (b'#!/bin/sh\ncat > preserved-push-input\nprintf "%s\\n" "$@" > preserved-push-args\n'
                         b'if test -f reject-push; then exit 42; fi\n'),
            'reference-transaction': b'#!/bin/sh\nexit 0\n',
        }
        for hook, content in originals.items():
            path = hooks / hook
            path.write_bytes(content)
            path.chmod(path.stat().st_mode | 0o111)
        pins = {hook: gate.graph.digest(content) for hook, content in originals.items()}
        manifest = self.root / 'preservation.json'
        gate.write_metadata(manifest, {'version': 1, 'hooks': {**pins, 'pre-commit': '0' * 64}})
        with self.available_journal(development_branches=['develop']):
            with self.assertRaisesRegex(ValueError, 'Pinned existing Git hook bytes changed'):
                gate.install(self.checkout, self.journal, PRODUCT, preserve=manifest)
            self.assertFalse(self.checkout.binding_path.exists())
            gate.write_metadata(manifest, {'version': 1, 'hooks': pins})
            dry = gate.install(self.checkout, self.journal, PRODUCT, read_only=True, preserve=manifest)
            self.assertEqual(dry['preservedHooks'], pins)
            self.assertFalse(self.checkout.binding_path.exists())
            installed = gate.install(self.checkout, self.journal, PRODUCT, preserve=manifest)
            self.assertEqual(installed['preservedHooks'], pins)
        for hook, content in originals.items():
            self.assertEqual((hooks / gate.preserved_hook_name(hook)).read_bytes(), content)
        refused = self.git(self.product, 'commit', '--allow-empty', '-qm', 'Exercise prior guard', check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b'prior private commit guard', refused.stderr)
        self.assertEqual(self.checkout.head(), self.baseline)
        refs = f'refs/heads/main {self.baseline} refs/heads/main {self.baseline}\n'.encode()
        with patch.object(gate, 'verify_saved', side_effect=ValueError('AGPK delivery check refused')) as verify:
            with redirect_stderr(StringIO()) as warning:
                gate.pre_push(self.checkout, 'origin', ORIGIN, refs)
            self.assertIn('AGPK delivery check refused', warning.getvalue())
            verify.assert_called_once()
        self.assertEqual((self.product / 'preserved-push-input').read_bytes(), refs)
        self.assertEqual((self.product / 'preserved-push-args').read_text().splitlines(), ['origin', ORIGIN])
        draft = f'HEAD {self.baseline} refs/heads/develop {"0" * len(self.baseline)}\n'.encode()
        (self.product / 'reject-push').touch()
        with patch.object(gate, 'verify_saved') as verify:
            with self.assertRaisesRegex(ValueError, 'Preserved Git hook pre-push rejected'):
                gate.pre_push(self.checkout, 'origin', ORIGIN, draft)
            verify.assert_not_called()
        self.assertEqual((self.product / 'preserved-push-input').read_bytes(), draft)
        (hooks / 'reference-transaction').write_bytes(b'#!/bin/sh\nexit 1\n')
        with self.assertRaisesRegex(ValueError, 'Pinned existing Git hook bytes changed'):
            gate.binding(self.checkout)

    def test_standard_lfs_is_preserved_and_called_only_after_checks(self):
        existing = self.checkout.hooks_path() / 'pre-push'
        existing.write_bytes(LFS.encode())
        existing.chmod(existing.stat().st_mode | 0o111)
        self.assertTrue(gate.is_lfs_hook(existing))
        with self.available_journal(development_branches=['develop']):
            self.assertTrue(self.install(dry_run=True)['gitLfs'])
            self.assertTrue(self.install()['gitLfs'])
            self.assertTrue(self.install()['gitLfs'])
        preserved = self.checkout.hooks_path() / gate.LFS_HOOK
        self.assertEqual(preserved.read_bytes(), LFS.encode())
        raw = f'refs/heads/main {self.baseline} refs/heads/main {"0" * 40}\n'.encode()
        data = gate.binding(self.checkout)
        with patch.object(gate, 'binding', return_value=data), \
                patch.object(gate, 'push_commits', return_value={self.baseline}), \
                patch.object(gate, 'verify_saved', return_value=('a' * 40, {self.baseline: self.baseline}),
                             side_effect=ValueError('missing record')) as verify, \
                patch.object(gate.subprocess, 'run', return_value=Mock(returncode=0)) as runner:
            with redirect_stderr(StringIO()) as warning:
                gate.pre_push(self.checkout, 'origin', ORIGIN, raw)
            self.assertIn('missing record', warning.getvalue())
            runner.assert_called_once_with(['git', 'lfs', 'pre-push', 'origin', ORIGIN],
                                           input=raw, cwd=self.product)
            runner.reset_mock()
            verify.side_effect = None
            gate.pre_push(self.checkout, 'origin', ORIGIN, raw)
            runner.assert_called_once_with(['git', 'lfs', 'pre-push', 'origin', ORIGIN],
                                           input=raw, cwd=self.product)
        draft = f'HEAD {self.baseline} refs/heads/develop {"0" * len(self.baseline)}\n'.encode()
        run = subprocess.run
        lfs = Mock(return_value=Mock(returncode=1))

        def dispatch(command, *args, **kwargs):
            if command[:3] == ['git', 'lfs', 'pre-push']:
                return lfs(command, *args, **kwargs)
            return run(command, *args, **kwargs)

        with patch.object(gate.subprocess, 'run', side_effect=dispatch), \
                patch.object(gate, 'verify_saved') as verify:
            with self.assertRaisesRegex(ValueError, 'Git LFS pre-push check failed'):
                gate.pre_push(self.checkout, 'origin', ORIGIN, draft)
            verify.assert_not_called()
            lfs.assert_called_once_with(['git', 'lfs', 'pre-push', 'origin', ORIGIN],
                                        input=draft, cwd=self.product)
        preserved.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'preserved Git LFS'):
            gate.binding(self.checkout)

    @unittest.skipUnless(os.name == 'nt', 'Win32 staged seal path limit')
    def test_staged_seal_creation_and_readback_on_long_session_paths(self):
        common = self.root / 'session-workspaces' / ('a' * 64) / 'product' / '.git'
        while len(str(common)) < 192:
            common = common / 'nested-project'
        checkout = SimpleNamespace(common=common)
        reference = {'receiptSha256': 'c' * 64}
        path = gate.seal_path(checkout, 'a' * 40, 'b' * 40, reference)
        self.assertGreater(len(str(path)), 260)
        gate.write_metadata(path, reference)
        self.addCleanup(path.unlink)
        same = gate.seal_path(checkout, 'a' * 40, 'b' * 40, reference)
        self.assertTrue(same.is_file())
        self.assertEqual(gate.read_metadata(same), reference)
        self.assertFalse(gate.seal_path(checkout, 'a' * 40, 'd' * 40, reference).exists())

    def test_preparation_and_commit_seal_bind_worktree_baseline_and_tree(self):
        with self.mock_proof():
            self.install()
            self.file.write_text('unplanned work\n')
            with self.assertRaisesRegex(ValueError, 'exact clean product baseline'):
                gate.prepare_plan(self.journal, PROJECT, self.product, self.plan, self.receipt)
            self.git(self.product, 'restore', 'src.txt')
            ref = gate.prepare_plan(self.journal, PROJECT, self.product, self.plan, self.receipt)
            sibling = self.root / 'linked checkout'
            self.git(self.product, 'worktree', 'add', '-q', '--detach', str(sibling))
            alternate = gate.Checkout(sibling)
            self.assertEqual(alternate.common, self.checkout.common)
            self.assertNotEqual(alternate.private, self.checkout.private)
            self.assertFalse(alternate.plan_path.exists())
            with self.assertRaisesRegex(ValueError, 'Run product-development.py start'):
                gate.check_staged(alternate)
            self.file.write_text('staged with a valid plan\n')
            self.git(self.product, 'add', 'src.txt')
            workflow = self.product / '.github/workflows/check.yml'
            workflow.parent.mkdir(parents=True)
            workflow.write_text('name: hosted checks\n')
            self.git(self.product, 'add', str(workflow))
            with self.assertRaisesRegex(ValueError, 'contains hosted workflows'):
                gate.check_staged(self.checkout)
            self.git(self.product, 'rm', '-f', str(workflow))
            gate.check_staged(self.checkout)
            tree = self.checkout.text('write-tree')
            self.assertTrue(gate.seal_path(self.checkout, self.baseline, tree, ref).is_file())
            self.commit(self.product, 'accepted sealed tree')
            gate.check_commit_plan(self.journal, PROJECT, self.product, self.checkout.head(), ref)
            with self.assertRaisesRegex(ValueError, 'does not apply'):
                gate.check_staged(self.checkout)
        self.file.write_text('unsealed altered tree\n')
        self.commit(self.product, 'different commit')
        with self.assertRaisesRegex(ValueError, 'lacks an explicit AGPK implementation check'):
            gate.check_commit_plan(self.journal, PROJECT, self.product, self.checkout.head(), ref)

    def test_enrolled_start_validates_binding_before_context_or_marker(self):
        command = import_module('product-development')
        same_project_clone = self.root / 'separate journal clone'
        self.git(self.root, 'clone', '-q', str(self.journal), str(same_project_clone))
        marker = self.checkout.private / 'product-gate/context.json'
        args = SimpleNamespace(product=PRODUCT, product_checkout=self.product)
        product = {'id': PRODUCT, 'kind': 'product', 'payload': {'repository': ORIGIN}}
        with (self.available_journal(),
              patch.object(command.development, 'inspect', return_value={'product': product, 'changes': []}),
              patch.object(import_module('product_validation'), 'annotate_start'),
              patch.object(command, 'context', return_value=({}, 0)) as context):
            self.install()
            with self.assertRaisesRegex(ValueError, 'bound to .*selected .*independent product clone'):
                command.start(same_project_clone, PROJECT, {}, [], args)
            self.assertFalse(marker.exists())
            context.assert_not_called()
            self.assertEqual(command.start(self.journal, PROJECT, {}, [], args)[1], 0)
            initial = marker.read_bytes()
            (self.checkout.hooks_path() / 'pre-push').unlink()
            with self.assertRaisesRegex(ValueError, 'hooks are inactive.*pre-push=missing'):
                command.start(self.journal, PROJECT, {}, [], args)
            self.assertEqual(marker.read_bytes(), initial)
            context.assert_called_once()

    def test_workflow2_requires_source_graph_before_sealing_exact_tree(self):
        self.enroll_workflow2()
        import_module('dolt_project').mark(self.project, direct=True)
        reference = self.write_workflow2_plan()
        self.commit(self.journal, 'enroll workflow and pin the approved plan', skip=True)
        product = {'id': PRODUCT, 'kind': 'product', 'payload': {'title': 'Demo', 'repository': ORIGIN}}
        # Use real Git trees with fixture native data and an existing proof.
        with (patch.object(gate, 'ProjectStore') as store_factory,
              patch.object(plan_tool, 'check_scope'),
              patch.object(plan_tool, 'check_plan', side_effect=AssertionError('Git must not run the solver'))):
            store = store_factory.return_value
            store.local = self.root / 'local'
            store.point_at.return_value = '1' * 32
            store.native.graph_snapshot.return_value = ([gate.graph.node_row(product)], [])
            self.install()
            self.assertEqual(gate.prepare_plan(self.journal, PROJECT, self.product, self.plan, self.receipt), reference)
            self.file.write_bytes(b'candidate\n')
            self.git(self.product, 'add', 'src.txt')
            source_only = self.checkout.text('write-tree')
            with self.assertRaisesRegex(ValueError, 'Stage the product graph fragment'):
                gate.check_staged(self.checkout)
            self.assertFalse(gate.seal_path(self.checkout, self.baseline, source_only, reference).exists())
            fragment = gate.write_source_graph(self.checkout, self.journal, PROJECT)
            self.git(self.product, 'add', '--', fragment)
            gate.check_staged(self.checkout)
            tree = self.checkout.text('write-tree')
            self.assertTrue(gate.seal_path(self.checkout, self.baseline, tree, reference).is_file())
            self.commit(self.product, 'implementation and source graph')
            gate.check_commit_plan(self.journal, PROJECT, self.product, self.checkout.head(), reference,
                                   source_graph_plan=gate.read_metadata(self.plan))

    def test_pre_push_selects_the_exact_final_commit_of_each_branch_and_annotated_tag(self):
        self.file.write_text('first\n')
        self.commit(self.product, 'first', skip=True)
        first = self.checkout.head()
        self.file.write_text('second\n')
        self.commit(self.product, 'second', skip=True)
        second = self.checkout.head()
        self.git(self.product, 'tag', '-a', '-m', 'release', 'release', first)
        tag = self.checkout.text('rev-parse', 'refs/tags/release')
        refs = [f'refs/heads/main {second} refs/heads/main {self.baseline}',
                f'refs/tags/release {tag} refs/tags/release {"0" * 40}']
        self.assertEqual(gate.push_commits(self.checkout, refs), {first, second})
        self.git(self.product, 'update-ref', 'refs/remotes/origin/earlier', first)
        self.assertEqual(gate.push_commits(self.checkout, refs[:1]), {second})
        self.assertEqual(gate.push_commits(self.checkout, refs[1:]), {first})
        checked = []
        mixed = [*refs, f'HEAD {self.baseline} refs/heads/develop {second}',
                 f'(delete) {"0" * len(second)} refs/heads/old {first}']
        self.assertEqual(gate.push_commits(self.checkout, mixed, verify_tip=checked.append), {first, second})
        self.assertEqual(checked, [second, first, self.baseline])

    def test_promotion_checks_the_requested_tip_regardless_of_remote_tracking_refs(self):
        self.file.write_text('candidate\n')
        self.commit(self.product, 'implementation')
        source = self.checkout.head()
        snapshot = self.product / 'docs/development/graph-snapshot.json'
        snapshot.parent.mkdir(parents=True)
        snapshot.write_text('{}\n')
        self.commit(self.product, 'graph only')
        tip = self.checkout.head()
        self.git(self.product, 'update-ref', 'refs/remotes/origin/develop', tip)
        self.git(self.product, 'tag', '-a', '-m', 'explicit release', 'develop', tip)
        tag = self.checkout.text('rev-parse', 'refs/tags/develop')
        zero = '0' * len(tip)

        def strict(*refs):
            return gate.push_commits(self.checkout, refs, development_branches=['develop', 'draft/integration'])

        draft = f'refs/heads/main {tip} refs/heads/develop {self.baseline}'
        promote = f'refs/heads/develop {tip} refs/heads/main {self.baseline}'
        publish = f'refs/tags/develop {tag} refs/tags/develop {zero}'
        self.assertEqual(strict(draft, f'HEAD {tip} refs/heads/draft/integration {zero}'), set())
        self.assertEqual(strict(draft, promote), {tip})
        self.assertEqual(strict(draft, publish), {tip})
        self.assertEqual(strict(f'HEAD {tip} refs/heads/develop-old {zero}'), {tip})
        self.assertEqual(strict(f'HEAD {tip} refs/heads/stable {source}'), {tip})
        self.assertEqual(strict(draft, promote, f'HEAD {source} refs/heads/stable {zero}'), {source, tip})
        self.git(self.product, 'update-ref', 'refs/remotes/origin/main', tip)
        self.assertEqual(strict(promote), {tip})
        self.assertEqual(strict(publish), {tip})
        self.git(self.product, 'update-ref', '-d', 'refs/remotes/origin/main')
        self.assertEqual(strict(publish), {tip})
        self.git(self.product, 'tag', 'refs/remotes/origin/main', tip)
        self.assertEqual(strict(publish), {tip})
        self.git(self.product, 'symbolic-ref', 'refs/remotes/origin/main', 'refs/remotes/origin/develop')
        self.assertEqual(strict(publish), {tip})

    def test_development_push_uses_only_installed_saved_policy_and_never_attests_the_draft(self):
        policy = self.project / 'knowledge/product-controls.json'
        gate.write_metadata(policy, {'version': 1, 'products': {
            PRODUCT: {'requiredChecks': ['test'], 'workflow': 4, 'developmentBranches': ['develop']}}})
        self.commit(self.journal, 'select development branch')
        revision = gate.Checkout(self.journal).head()
        # The working policy must not silently delegate another branch.
        gate.write_metadata(policy, {'version': 1, 'products': {
            PRODUCT: {'requiredChecks': ['test'], 'workflow': 4, 'developmentBranches': ['stable']}}})
        nodes = {PRODUCT: {'id': PRODUCT, 'kind': 'product', 'payload': {'repository': ORIGIN}}}
        with patch.object(gate.graph_cli, 'active_project', return_value=(PROJECT, {})), \
                patch.object(gate, 'saved_graph', return_value=(revision, 'y', nodes, [])):
            self.install()
        self.assertEqual(gate.binding(self.checkout)['developmentBranches'], ['develop'])
        self.file.write_text('unattested\n')
        self.commit(self.product, 'draft')
        tip = self.checkout.head()
        draft = f'HEAD {tip} refs/heads/develop {self.baseline}\n'.encode()
        strict = f'refs/heads/develop {self.baseline} refs/heads/stable {"0" * len(tip)}\n'.encode()
        # Run the installed hook without a transport. This fixture has no live journal database.
        stream = self.root / 'draft-refs'
        stream.write_bytes(draft)
        hook = self.git(self.product, 'hook', 'run', '--to-stdin=' + str(stream), 'pre-push', '--',
                        'origin', ORIGIN, check=False)
        self.assertEqual(hook.returncode, 0, hook.stderr)
        with patch.object(gate, 'verify_saved', side_effect=ValueError('missing record')) as verify, \
                patch.object(gate.supervisor, 'record') as record:
            gate.pre_push(self.checkout, 'origin', ORIGIN, draft)
            with self.assertRaises(ValueError):
                gate.pre_push(self.checkout, 'origin', 'https://github.com/example/other.git', draft)
            verify.assert_not_called()
            with redirect_stderr(StringIO()) as warning:
                gate.pre_push(self.checkout, 'origin', ORIGIN, draft + strict)
            self.assertIn('missing record', warning.getvalue())
            verify.assert_called_once_with(self.checkout, self.journal, PROJECT, PRODUCT, {self.baseline})
            self.assertFalse(any(call.args[4:6] in (('saved', 'passed'), ('delivery-gate', 'passed'))
                                 for call in record.call_args_list))
            # The separate verification command always needs an exact saved change.
            with patch.object(gate.graph_cli, 'active_project', return_value=(PROJECT, {})), \
                    self.assertRaisesRegex(ValueError, 'missing record'):
                gate.verify(self.checkout, self.journal, PRODUCT, tip)

    def test_unavailable_journal_preserves_other_tip_verification(self):
        with self.available_journal():
            self.install()
        self.file.write_text('unattested\n')
        self.commit(self.product, 'draft')
        tips = sorted([self.baseline, self.checkout.head()])
        refs = ''.join(f'HEAD {tip} refs/heads/{branch} {"0"*40}\n'
                       for tip, branch in zip(tips, ('main', 'master'))).encode()
        with patch.object(gate, 'verify_saved', side_effect=[
                OSError('journal unavailable'), ('a'*40, {tips[1]: tips[1]})]), \
                patch.object(gate.supervisor, 'record') as record, redirect_stderr(StringIO()):
            gate.pre_push(self.checkout, 'origin', ORIGIN, refs)
        self.assertEqual([(c.kwargs['revision'], c.args[5]) for c in record.call_args_list
                          if c.args[4]=='delivery-gate'], [(tips[0], 'pending'), (tips[1], 'passed')])

    def test_draft_matching_preserves_unicode_in_the_destination_ref(self):
        with self.available_journal(development_branches=['develop']):
            self.install()
        for suffix in ('\u00a0', '\u2028', '\u3000'):
            destination = 'refs/heads/develop' + suffix
            self.git(self.product, 'check-ref-format', destination)
            refs = f'HEAD {self.baseline} {destination} {"0" * 40}\n'.encode()
            with patch.object(gate, 'verify_saved', side_effect=ValueError('strict destination')) as verify:
                with redirect_stderr(StringIO()) as warning:
                    gate.pre_push(self.checkout, 'origin', ORIGIN, refs)
                self.assertIn('strict destination', warning.getvalue())
                verify.assert_called_once()

    def test_draft_destination_preserves_the_local_execution_contract(self):
        with self.available_journal(development_branches=['develop']):
            self.install()
        location = self.product / '.github/workflows/example.yml'
        location.parent.mkdir(parents=True)
        location.write_text('name: probe\n')
        self.commit(self.product, 'non-passive tree')
        raw = f'HEAD {self.checkout.head()} refs/heads/develop {self.baseline}\n'.encode()
        with patch.object(gate, 'verify_saved') as verify, self.assertRaisesRegex(ValueError, 'hosted workflows'):
            gate.pre_push(self.checkout, 'origin', ORIGIN, raw)
        verify.assert_not_called()

    def test_legacy_binding_allows_drafts_and_checks_each_protected_destination(self):
        with self.available_journal():
            self.install()
        self.assertNotIn('developmentBranches', gate.binding(self.checkout))
        draft = (f'HEAD {self.baseline} refs/heads/develop {"0" * 40}\n'
                 f'HEAD {self.baseline} refs/heads/feature/work {"0" * 40}\n').encode()
        with patch.object(gate, 'verify_saved', side_effect=ValueError('legacy delivery refused')) as verify:
            gate.pre_push(self.checkout, 'origin', ORIGIN, draft)
            verify.assert_not_called()
            for destination in ('refs/heads/main', 'refs/heads/master', 'refs/heads/MAIN', 'refs/tags/develop'):
                with self.subTest(destination=destination):
                    strict = f'HEAD {self.baseline} {destination} {"0" * 40}\n'.encode()
                    with redirect_stderr(StringIO()) as warning:
                        gate.pre_push(self.checkout, 'origin', ORIGIN, draft + strict)
                    self.assertIn('legacy delivery refused', warning.getvalue())
                    verify.assert_called_once_with(self.checkout, self.journal, PROJECT, PRODUCT, {self.baseline})
                    verify.reset_mock()
        old = gate.binding(self.checkout)
        with self.available_journal(development_branches=['develop']):
            self.install(dry_run=True)
            self.assertEqual(gate.binding(self.checkout), old)
            with self.assertRaisesRegex(ValueError, 'already bound'):
                gate.install(self.checkout, self.root / 'different journal', PRODUCT)
            self.assertEqual(gate.binding(self.checkout), old)
            self.install()
        self.assertEqual(gate.binding(self.checkout), {**old, 'developmentBranches': ['develop']})
        with patch.object(sys, 'stdout', new_callable=StringIO) as output:
            self.assertEqual(gate.main(['audit', '--product-checkout', str(self.product)]), 0)
        self.assertEqual(gate.graph.parse(output.getvalue().encode())['developmentBranches'], ['develop'])
        with self.available_journal():
            self.install()
        self.assertEqual(gate.binding(self.checkout), old)
        gate.write_metadata(self.checkout.binding_path, {**old, 'developmentBranches': ['main']})
        with self.assertRaises(ValueError):
            gate.binding(self.checkout)

    def test_development_branch_changes_preserve_the_selected_plan_and_checked_tree(self):
        with self.mock_proof():
            self.install()
            reference = gate.prepare_plan(self.journal, PROJECT, self.product, self.plan, self.receipt)
            original = self.checkout.plan_path.read_bytes()
            self.file.write_text('reviewed change\n')
            self.git(self.product, 'add', 'src.txt')
            _, tree = gate.check_staged(self.checkout)
            seal = gate.seal_path(self.checkout, self.baseline, tree, reference)
            checked = seal.read_bytes()
            with patch.object(gate, 'policy_at', return_value={
                    PRODUCT: {'requiredChecks': ['test'], 'developmentBranches': ['develop']}}):
                self.install()
            self.assertEqual(self.checkout.plan_path.read_bytes(), original)
            self.assertEqual(seal.read_bytes(), checked)
            binding = gate.binding(self.checkout)
            self.assertEqual(binding['developmentBranches'], ['develop'])
            self.assertEqual(gate.read_selector(self.checkout, binding)['plan'], reference)
            with self.assertRaises(ValueError):
                gate.read_selector(self.checkout, {**binding, 'project': 'another'})
            self.commit(self.product, 'checked implementation')
            gate.check_commit_plan(self.journal, PROJECT, self.product, self.checkout.head(), reference)
            self.assertEqual(seal.read_bytes(), checked)

    def test_saved_record_requires_exact_implementation_commit_and_git_evidence(self):
        self.file.write_text('candidate\n')
        self.commit(self.product, 'candidate', skip=True)
        commit = self.checkout.head()
        path = 'knowledge/product-evidence/result.txt'
        location = self.project / path
        location.parent.mkdir(parents=True)
        location.write_bytes(b'test output\n')
        record_path = 'knowledge/product-changes/candidate.json'
        record = {'version': 2, 'product': PRODUCT, 'commit': commit,
                  'plan': gate.plan_reference(self.journal, PROJECT, self.plan, self.receipt),
                  'checks': [{'method': 'test', 'outcome': 'passed', 'evidence': [path],
                              'evidenceSha256': {path: gate.graph.digest(location.read_bytes())}}]}
        gate.write_metadata(self.project / record_path, record)
        self.commit(self.journal, 'saved exact evidence', skip=True)
        revision = gate.Checkout(self.journal).head()
        node = {'payload': {'path': record_path,
                            'record': gate.graph.digest(gate.graph.compact(record).encode('utf-8'))}}
        args = (self.journal, PROJECT, revision, self.checkout, commit, PRODUCT, node)
        gate.check_saved_record(*args, ['test'])
        with self.assertRaisesRegex(ValueError, 'Missing required passed check evidence: review'):
            gate.check_saved_record(*args, ['test', 'review'])
        location.write_bytes(b'changed working bytes are outside the saved revision\n')
        gate.check_saved_record(*args, ['test'])
        self.git(self.journal, 'add', str(location))
        self.git(self.journal, 'commit', '--amend', '--no-edit')
        changed = gate.Checkout(self.journal).head()
        with self.assertRaisesRegex(ValueError, 'recorded check evidence digest differs'):
            gate.check_saved_record(self.journal, PROJECT, changed, *args[3:], ['test'])
        location.write_bytes(b'test output\n')
        self.proof_input.write_bytes(b'(assert false)\n')
        self.git(self.journal, 'add', str(location), str(self.proof_input))
        self.git(self.journal, 'commit', '--amend', '--no-edit')
        changed = gate.Checkout(self.journal).head()
        with self.assertRaisesRegex(ValueError, 'Saved product plan input differs'):
            gate.check_saved_record(self.journal, PROJECT, changed, *args[3:], ['test'])
        self.git(self.journal, 'switch', '--detach', revision)
        location.write_bytes(b'later evidence for a different scope\n')
        self.proof_input.write_bytes(b'(assert false)\n')
        self.commit(self.journal, 'later scoped source and evidence changes', skip=True)
        later = gate.Checkout(self.journal).head()
        gate.check_saved_record(self.journal, PROJECT, later, *args[3:], ['test'])
        self.git(self.journal, 'switch', '--detach', revision + '^')
        self.proof_input.write_bytes(b'(assert false)\n')
        self.commit(self.journal, 'new requirement review from the other machine', skip=True)
        self.git(self.journal, 'merge', '--no-edit', revision)
        merged = gate.Checkout(self.journal).head()
        gate.check_saved_record(self.journal, PROJECT, merged, *args[3:], ['test'])

    def workflow2_result(self):
        self.enroll_workflow2()
        reference = self.write_workflow2_plan()
        self.file.write_bytes(b'candidate\n')
        self.git(self.product, 'add', 'src.txt')
        fragment = gate.product_source_graph.write(self.checkout, self.baseline, self.checkout.text('write-tree'),
                                                   gate.read_metadata(self.plan), reference)
        self.assertTrue((self.product / fragment).is_file())
        self.commit(self.product, 'implementation and product graph', skip=True)
        commit = self.checkout.head()

        runner_path = 'knowledge/product-evidence/check-receipt.json'
        runner_file = self.project / runner_path
        command = [sys.executable, '-c',
                   'from pathlib import Path; assert Path("src.txt").read_text().strip() == "candidate"']
        logs = self.root / 'local/logs'
        result = test_runner.run(self.checkout, command, runner_file, logs, project_id=PROJECT, product=PRODUCT)
        self.assertEqual(result['receipt']['exitCode'], 0)
        test_hash = gate.graph.digest(runner_file.read_bytes())
        acceptance_path = 'knowledge/product-evidence/acceptance.json'
        acceptance_file = self.project / acceptance_path
        accepted = test_runner.run(self.checkout, command, acceptance_file, logs, project_id=PROJECT,
                                   product=PRODUCT, stage='acceptance', after_tests={runner_path: test_hash})
        self.assertEqual(accepted['receipt']['exitCode'], 0)
        return {
            'version': 3, 'id': 'candidate', 'product': PRODUCT, 'commit': commit, 'summary': 'Implement demo',
            'features': ['demo-feature'], 'graph': {'version': 1}, 'plan': reference,
            'checks': [{'method': 'test', 'outcome': 'passed', 'evidence': [runner_path],
                        'evidenceSha256': {runner_path: test_hash},
                        'execution': {'commit': commit, 'command': command, 'exitCode': 0, 'receipt': runner_path}}],
            'productAcceptance': {
                'status': 'passed', 'reason': 'Scenario reached its criterion', 'commit': commit,
                'scenario': ACCEPTANCE['scenario'], 'criteria': ACCEPTANCE['criteria'],
                'artifactSha256': gate.graph.digest(self.file.read_bytes()), 'environment': {'demo': 'demo-fixture'},
                'authority': 'Test fixture scope',
                'executionReceipt': acceptance_path,
                'evidence': {acceptance_path: gate.graph.digest(acceptance_file.read_bytes())},
            },
        }

    def test_saved_workflow2_replays_runner_receipt_acceptance_and_exact_product_graph(self):
        record = self.workflow2_result()
        commit = record['commit']
        node = self.write_saved_record('candidate', record)
        self.commit(self.journal, 'register workflow 2 result', skip=True)
        self.check_saved(commit, node)

        record['graph']['nodes'] = [{'id': 'different-feature', 'kind': 'feature'}]
        node = self.write_saved_record('candidate', record)
        self.git(self.journal, 'add', '--', 'projects')
        self.git(self.journal, 'commit', '--amend', '--no-edit')
        with self.assertRaisesRegex(ValueError, 'exceeds or omits planned features or graph operations'):
            self.check_saved(commit, node)

        del record['graph']['nodes']
        runner_path = record['checks'][0]['execution']['receipt']
        runner_file = self.project / runner_path
        receipt = gate.read_metadata(runner_file)
        receipt['command'] = ['different-runner']
        gate.write_metadata(runner_file, receipt)
        record['checks'][0]['evidenceSha256'][runner_path] = gate.graph.digest(runner_file.read_bytes())
        node = self.write_saved_record('candidate', record)
        self.git(self.journal, 'add', '--', 'projects')
        self.git(self.journal, 'commit', '--amend', '--no-edit')
        with self.assertRaisesRegex(ValueError, 'runner receipt differs'):
            self.check_saved(commit, node)

    def pin_snapshot(self, tip, implementation):
        pin = {'id': PRODUCT, 'commit': tip, 'mode': 'snapshot'}
        if implementation is not None:
            pin['implementationCommit'] = implementation
        gate.write_metadata(self.project / sources.MANIFEST,
                            {'version': 1, 'project': PROJECT, 'products': [pin], 'links': []})
        self.commit(self.journal, 'Pin graph snapshot and implementation', skip=True)
        return gate.graph_cli.commit_sha(self.journal, 'HEAD')

    def registered_snapshot(self, *, blocked=False):
        """Register a real implementation and its receipts in a private Git and Dolt journal."""
        self.enterContext(patch.object(dolt_runtime, 'binary', return_value=Path(DOLT)))
        import_module('dolt_project').mark(self.project, direct=True)
        store = gate.ProjectStore(self.journal, PROJECT)
        store.bootstrap()
        feature = {'id': 'demo-feature', 'kind': 'feature', 'payload': {'title': 'Demo', 'state': 'implemented'}}
        owns = gate.development.edge('belongs-to', feature['id'], PRODUCT)
        gate.graph_cli.apply(store, {'version': 1, 'nodes': [
            {'id': PRODUCT, 'kind': 'product', 'payload': {'title': 'Demo', 'repository': ORIGIN}},
            feature], 'edges': [owns]})
        record = self.workflow2_result()
        record['id'] = self.plan.stem
        if blocked:
            path = 'knowledge/product-evidence/restriction.txt'
            restriction = self.project / path
            restriction.write_bytes(b'Owner withheld delivery pending an additional scenario.\n')
            record['productAcceptance'] = {'status': 'blocked', 'reason': 'Additional scenario pending',
                                           'authority': 'Fixture owner',
                                           'evidence': {path: gate.graph.digest(restriction.read_bytes())}}
        self.write_saved_record(record['id'], record)
        path = self.project / 'knowledge/product-changes' / (record['id'] + '.json')
        saved = gate.development.read_record(self.journal, PROJECT, path)
        edit = gate.development.edit_for(saved)
        gate.graph_cli.apply(store, edit, validate_edit=lambda *args:
                             gate.development.validate_record_edit(saved, edit, *args))
        store.write_pointer(store.stage('Register checked implementation'))
        self.commit(self.journal, 'Save test receipts and exact change record', skip=True)
        implementation = record['commit']
        gate.write_metadata(self.product / sources.SNAPSHOT, {'version': 1, 'product': PRODUCT,
                                                             'nodes': [feature], 'edges': [owns]})
        self.commit(self.product, 'Update only the canonical graph', skip=True)
        tip = self.checkout.head()
        revision = self.pin_snapshot(tip, implementation)
        return implementation, tip, revision

    @unittest.skipUnless(DOLT, 'pinned Dolt runtime required')
    def test_registered_snapshot_delivers_only_the_pinned_implementation_and_graph(self):
        source, tip, revision = self.registered_snapshot()
        self.install()
        refs = (f'HEAD {self.baseline} refs/heads/develop {"0" * len(tip)}\n'
                f'HEAD {tip} refs/heads/main {self.baseline}\n').encode()
        gate.pre_push(self.checkout, 'origin', ORIGIN, refs)
        with gate.supervisor.database(self.host) as db:
            events = db.execute('SELECT step, revision, evidence FROM events ORDER BY seq')
            self.assertEqual([tuple(row) for row in events],
                             [('saved', source, revision), ('delivery-gate', tip, revision)])
        result = gate.verify(self.checkout, self.journal, PRODUCT, tip, base=self.baseline)
        self.assertEqual(result['journal'], revision)
        self.assertEqual(result['commits'], sorted([source, tip]))
        self.assertEqual(result['implementations'], {source: source, tip: source})

        def reject(candidate, expected):
            with self.assertRaisesRegex(ValueError, expected):
                gate.verify_saved(self.checkout, self.journal, PROJECT, PRODUCT, {candidate})

        self.pin_snapshot(tip, None)
        reject(tip, 'No exact change record')
        self.pin_snapshot(tip, self.baseline)
        reject(tip, 'directly follow')
        # Keep the same parent and snapshot, but include a change to the tested source.
        self.file.write_bytes(b'untested implementation\n')
        self.git(self.product, 'add', 'src.txt')
        self.git(self.product, 'commit', '--amend', '--no-edit')
        changed = self.checkout.head()
        self.assertEqual(self.checkout.text('rev-parse', 'HEAD^'), source)
        self.pin_snapshot(changed, source)
        reject(changed, 'changes implementation files')

    @unittest.skipUnless(DOLT, 'pinned Dolt runtime required')
    def test_registered_snapshot_cannot_promote_blocked_acceptance(self):
        source, tip, _ = self.registered_snapshot(blocked=True)
        for commit in (source, tip):
            with self.subTest(commit=commit), self.assertRaisesRegex(ValueError, 'Blocked product acceptance'):
                gate.verify_saved(self.checkout, self.journal, PROJECT, PRODUCT, {commit})

    def test_workflow2_registration_keeps_earlier_v2_records_readable(self):
        self.file.write_text('candidate\n')
        self.commit(self.product, 'candidate', skip=True)
        commit = self.checkout.head()
        path = 'knowledge/product-evidence/result.txt'
        location = self.project / path
        location.parent.mkdir(parents=True)
        location.write_bytes(b'test output\n')
        record = {'version': 2, 'product': PRODUCT, 'commit': commit,
                  'plan': gate.plan_reference(self.journal, PROJECT, self.plan, self.receipt),
                  'checks': [{'method': 'test', 'outcome': 'passed', 'evidence': [path],
                              'evidenceSha256': {path: gate.graph.digest(location.read_bytes())}}]}
        earlier = self.write_saved_record('earlier', record)
        self.commit(self.journal, 'register original workflow result', skip=True)
        before_enrollment = gate.Checkout(self.journal).head()
        self.enroll_workflow2()
        incompatible = self.write_saved_record('incompatible', record)
        self.commit(self.journal, 'enroll workflow 2 and try the obsolete record shape', skip=True)
        self.check_saved(commit, earlier)
        with self.assertRaisesRegex(ValueError, 'workflow required at its registration'):
            self.check_saved(commit, incompatible)

        self.git(self.journal, 'switch', '-c', 'stale-project-fork', before_enrollment)
        imported = self.write_saved_record('from-stale-fork', record)
        self.commit(self.journal, 'register a v2 result on stale project history', skip=True)
        self.git(self.journal, 'switch', f'projects/{PROJECT}')
        self.git(self.journal, 'merge', '--no-edit', 'stale-project-fork')
        self.check_saved(commit, earlier)
        with self.assertRaisesRegex(ValueError, 'required when the legacy product record entered'):
            self.check_saved(commit, imported)

    def test_git_hook_context_does_not_leak_into_journal_commands(self):
        injected = {'GIT_INDEX_FILE': str(self.checkout.private / 'index'), 'GIT_DIR': str(self.checkout.private)}
        original = {key: os.environ.get(key) for key in injected}
        os.environ.update(injected)
        try:
            with gate.journal_environment(self.checkout):
                self.assertNotIn('GIT_INDEX_FILE', os.environ)
                self.assertNotIn('GIT_DIR', os.environ)
                self.assertEqual(self.git(self.journal, 'branch', '--show-current').stdout.strip(),
                                 f'projects/{PROJECT}'.encode())
            self.assertEqual(os.environ['GIT_INDEX_FILE'], injected['GIT_INDEX_FILE'])
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key)
                else:
                    os.environ[key] = value


if __name__ == '__main__':
    unittest.main()

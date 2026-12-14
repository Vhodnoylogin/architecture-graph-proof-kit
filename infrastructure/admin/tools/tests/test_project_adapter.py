"""Exercise an independent project package, actual hook, worker and local Git."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import guard_commit
import package_runtime as packages
import product_bootstrap
import project_adapter
import project_module


def git(repo, *args):
    return packages.git(repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        '-c', 'core.autocrlf=false', *args).stdout


def commit(repo):
    git(repo, 'add', '--all')
    git(repo, 'commit', '-qm', 'Pin project input')


class ProjectAdapterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(AGPK_HOST_STATE=str(self.root / 'host'), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.archives = self.root / 'archives'
        self.repo = self.root / 'journal'
        self.source = self.root / 'source'
        self.repo.mkdir()
        self.source.mkdir()
        git(self.source, 'init', '-q', '-b', 'main')
        (self.source / 'README.md').write_text('Shared toolkit')
        commit(self.source)
        self.core = packages.build_release(self.source, 'HEAD', self.archives)
        self.folder = self.source / 'projects/ledger/tools/agpk'
        self.folder.mkdir(parents=True)
        (self.folder / 'adapter.py').write_text(
            'import os, json\n'
            'def execute(repo, project, session, request):\n'
            '    with (repo.parent / "attempts").open("a") as f: f.write("1")\n'
            '    if request[0] == "ledger-interrupt": os._exit(7)\n'
            '    return json.dumps([project, request[1]])\n', encoding='utf8')
        self.manifest = {'version': 1, 'projectId': 'ledger', 'procedures': {},
                         'operations': {op: {'route': 'source', 'timeout': 5}
                                        for op in ('ledger-status', 'ledger-interrupt', 'graph-current', 'save')}}
        git(self.repo, 'init', '-q', '-b', 'projects/ledger')
        (self.repo / 'architecture-lock.json').write_text(packages.encode(self.core))
        (self.repo / '.gitignore').write_text('/README.md\n')
        self.project = self.repo / 'projects/ledger'
        project_module.lay_journal(self.project, detached=True)
        (self.project / 'AI.md').write_text('Ledger journal')
        commit(self.repo)
        spec = importlib.util.spec_from_file_location('adapter_hook', TOOLS / 'hooks/cycle-client-hook.py')
        self.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.hook)

    def install(self):
        (self.folder / 'adapter.json').write_text(json.dumps(self.manifest))
        commit(self.source)
        pin = packages.build_release(self.source, 'HEAD', self.archives, 'ledger')
        packages.update_checkout(self.repo, self.core, self.archives, 'ledger', pin)
        git(self.repo, 'commit', '-qm', 'Install project extension')
        packages.install_projection(self.repo, 'ledger', self.archives)
        return pin

    def request(self, name, *args):
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'session_id': 'test',
                 'tool_input': {'command': 'AGPK ' + json.dumps([name, *args])}}
        return self.hook.handle(self.repo, 'ledger', 'codex', event)['hookSpecificOutput']['permissionDecisionReason']

    def test_pinned_worker_and_unavailable_result_do_not_repeat(self):
        pin = self.install()
        self.assertEqual(json.loads(self.request('ledger-status', 'invoice')), ['ledger', 'invoice'])
        self.assertEqual(self.request('ledger-interrupt'), project_adapter.UNKNOWN)
        self.assertEqual((self.root / 'attempts').read_text(), '11')
        records = [json.loads(file.read_bytes()) for file in
                   (self.root / 'local/project-operations/ledger').glob('*.json')]
        self.assertCountEqual([row['outcome'] for row in records], ['returned', 'unknown'])
        self.assertEqual({row['extensionSha256'] for row in records}, {pin['sha256']})

    def test_foreign_identity_is_rejected_and_the_core_remains_available(self):
        self.manifest['projectId'] = 'foreign'
        self.install()
        self.assertIn('manifest', self.request('ledger-status', 'invoice'))
        self.assertIn('ledger', self.request('graph-current'))
        self.assertFalse((self.root / 'attempts').exists())

    def test_absent_changed_and_corrupt_extension_leave_local_facts_available(self):
        self.assertIn('No project adapter', self.request('ledger-status', 'invoice'))
        pin = self.install()
        self.assertIn('declared', self.request('ledger-missing'))
        with self.assertRaisesRegex(ValueError, 'core operation'):
            project_adapter.dispatch(self.repo, 'ledger', 'test', ['save'])
        with patch.object(project_adapter, 'read', side_effect=AssertionError('Unexpected extension access')):
            self.assertTrue(product_bootstrap.core_operation('commit'))
            self.assertIn('ledger', self.request('graph-current'))
        (self.project / 'tools/agpk/adapter.py').write_text('raise AssertionError')
        self.assertIn('differs', self.request('ledger-status', 'invoice'))
        (self.archives / (pin['sha256'] + '.zip')).write_bytes(b'invalid')
        self.assertIn('mismatch', self.request('ledger-status', 'invoice'))
        self.assertFalse((self.root / 'attempts').exists())
        with packages.snapshot_members(self.repo, 'HEAD', 'ledger') as read:
            self.assertEqual(read('README.md', 256), b'Shared toolkit')
            self.assertIsNone(read('projects/ledger/knowledge/draft.md', 256))
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                read('projects/ledger/tools/agpk/adapter.py', 256)
        note = self.project / 'knowledge/draft.md'
        note.write_text('retain this')
        git(self.repo, 'add', '--', 'projects/ledger/knowledge/draft.md')
        self.assertEqual(guard_commit.check(self.repo), 0)
        git(self.repo, 'commit', '-qm', 'Preserve local work without the adapter')
        self.assertEqual(note.read_text(), 'retain this')

    def test_roster_is_project_owned_and_reinstall_keeps_work(self):
        path = self.project / 'index/graph-sources.json'
        self.assertEqual(json.loads(path.read_bytes()), {'version': 1, 'project': 'ledger', 'products': []})
        path.write_text('draft')
        project_module.lay_journal(self.project, detached=True)
        self.assertEqual(path.read_text(), 'draft')
        self.assertFalse((self.project / 'tools').exists())

    def test_unrelated_pin_cannot_be_staged(self):
        self.manifest['projectId'] = 'other'
        (self.folder / 'adapter.json').write_text(json.dumps(self.manifest))
        commit(self.source)
        pin = packages.build_release(self.source, 'HEAD', self.archives, 'ledger')
        with self.assertRaisesRegex(ValueError, 'pin'):
            packages.update_checkout(self.repo, self.core, self.archives, 'ledger', dict(pin, projectId='other'))
        self.assertEqual(git(self.repo, 'status', '--porcelain'), b'')

    def test_private_operations_never_fall_back_to_source(self):
        import experimental_session_router as router
        import experimental_partial_lfs as lfs

        for mode in ('bound', 'checked', 'full'):
            self.manifest['operations']['ledger-' + mode] = {'route': mode, 'timeout': 5}
        self.install()
        for mode in ('bound', 'checked', 'full'):
            op = 'ledger-' + mode
            self.assertIn('bound workspace', self.request(op, 'invoice'))
            with self.assertRaisesRegex(ValueError, 'bound workspace'):
                product_bootstrap.execute(self.repo, 'ledger', 'test', [op, 'invoice'])
        self.assertFalse((self.root / 'attempts').exists())
        selection = {'journal': str(self.repo), 'checkout': str(self.source)}
        with (patch.object(router, 'resolve_binding', return_value=selection) as binding,
              patch.object(router, 'resolve', return_value=selection) as checked,
              patch.object(lfs, 'require_scope', side_effect=ValueError('missing bytes')) as scope):
            self.assertIn('invoice', self.request('ledger-bound', 'invoice'))
            binding.assert_called_once()
            checked.assert_not_called()
            self.assertIn('invoice', self.request('ledger-checked', 'invoice'))
            checked.assert_called_once()
            scope.assert_not_called()
            self.assertIn('missing bytes', self.request('ledger-full', 'invoice'))
            scope.assert_called_once_with(self.repo, 'ledger', str(self.source), [], unknown_dependencies=True)
            self.assertEqual((self.root / 'attempts').read_text(), '11')
            scope.side_effect = None
            self.assertIn('invoice', self.request('ledger-full', 'invoice'))
            self.assertEqual((self.root / 'attempts').read_text(), '111')
            selected = project_adapter.operation(self.repo, 'ledger', ['ledger-full'])
            changed = project_adapter.Operation('f' * 64, 'full', 5)
            with patch.object(project_adapter, 'operation', side_effect=[selected, changed]):
                self.assertIn('changed before dispatch', self.request('ledger-full', 'invoice'))
            self.assertEqual((self.root / 'attempts').read_text(), '111')

    def test_private_gate_uses_only_core_projection(self):
        (self.repo / '.gitignore').write_text('/README.md\n/infrastructure/\n')
        commit(self.repo)
        gate = self.source / 'infrastructure/deploy/tools/product-gate.py'
        gate.parent.mkdir(parents=True)
        gate.write_text('verified_core = True\n', encoding='utf8')
        git(self.source, 'add', '--', 'infrastructure')
        git(self.source, 'commit', '-qm', 'Package a core gate')
        self.core = packages.build_release(self.source, 'HEAD', self.archives)
        self.install()
        (self.project / 'tools/agpk/adapter.py').write_text('raise AssertionError')
        self.assertTrue(product_bootstrap._gate_for(self.repo, 'ledger').verified_core)
        (self.repo / gate.relative_to(self.source)).write_text('raise AssertionError')
        with self.assertRaisesRegex(ValueError, 'changed'):
            product_bootstrap._gate_for(self.repo, 'ledger')

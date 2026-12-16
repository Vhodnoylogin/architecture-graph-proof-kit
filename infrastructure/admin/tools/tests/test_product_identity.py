"""Verify portable local product IDs with real, disconnected Git repositories."""
from functools import partial
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy' / 'tools'))
import dependency_graph as graph
import product_identity

gate = import_module('product-gate')
development = import_module('product-development')
LOCAL = 'agpk-local:1234567890abcdef1234567890abcdef'


class LocalProductIdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.checkout = self.root / 'source code'
        self.checkout.mkdir()
        self.journal = self.root / 'journal'
        self.journal.mkdir()
        self.origin = self.root / 'local origin.git'
        self.git(self.checkout, 'init', '-q', '-b', 'main')
        self.git(self.checkout, 'commit', '-qm', 'Approved source baseline', '--allow-empty')
        self.anchor = self.git(self.checkout, 'rev-parse', 'HEAD').stdout.decode().strip()
        self.git(self.root, 'clone', '-q', '--bare', str(self.checkout), str(self.origin))
        self.git(self.checkout, 'remote', 'add', 'origin', self.origin.as_uri())
        self.settings = self.root / 'local' / 'product-identities' / (LOCAL.split(':')[1] + '.json')
        self.settings.parent.mkdir(parents=True)
        self.write_binding()

    def git(self, cwd, *args, check=True):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                   AGPK_HOST_STATE=str(self.root / 'host'), PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=Product Identity',
                               '-c', 'user.email=identity@example.invalid', *args],
                              env=env, capture_output=True, check=check, timeout=20,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def write_binding(self, **changes):
        self.settings.write_text(json.dumps({'version': 1, 'origin': str(self.origin),
                                              'anchor': self.anchor, **changes}), encoding='utf-8')

    def verify(self):
        product_identity.verify_local_origin(LOCAL, self.journal, self.checkout, partial(self.git, self.checkout))

    def test_explicit_network_migration_keeps_identity_and_anchor(self):
        url='https://example.invalid/group/product.git'
        args=(LOCAL,self.journal,self.checkout,url)
        with patch('resource_manager.host_state',return_value=self.root/'host'), \
                patch.object(product_identity,'_remote_tip',return_value='b'*40) as remote:
            self.assertEqual(product_identity.promote(*args)['status'],'preview')
            remote.assert_not_called()
            with self.assertRaisesRegex(ValueError,'Remote history'):
                product_identity.promote(*args,apply=True)
            self.verify()
            remote.return_value=self.anchor
            self.assertEqual(product_identity.promote(*args,apply=True)['status'],'bound')
            self.origin.rename(self.root/'archived.git')
            self.verify()
            self.assertEqual(product_identity.promote(*args,apply=True)['anchor'],self.anchor)
            product_identity.verify_push_target(LOCAL,self.journal,url)
            with self.assertRaises(ValueError):
                product_identity.verify_push_target(LOCAL,self.journal,url+'other')
            self.git(self.checkout,'remote','set-url','--push','origin',url+'other')
            with self.assertRaises(ValueError):
                self.verify()

    def test_exact_local_identity_allows_start_and_gate_metadata(self):
        product = {'payload': {'repository': LOCAL}}
        self.assertTrue(graph._repository(LOCAL))
        self.assertFalse(graph._repository(self.origin.as_uri()))
        self.assertFalse(graph._repository(str(self.origin)))
        self.verify()
        self.assertEqual(development.checkout_info(self.checkout, product, journal=self.journal),
                         {'commit': self.anchor, 'dirty': False})
        gate.Checkout(self.checkout).verify_origin(LOCAL, self.journal)
        self.git(self.checkout, 'remote', 'set-url', '--push', 'origin', str(self.origin))
        self.verify()

    def test_capability_identity_carries_no_host_path(self):
        payload = {'title': 'Demo result', 'key': 'demo-result', 'version': '1',
                   'commit': self.anchor, 'contract': '1' * 64}
        self.assertEqual(graph.capability_key(LOCAL, payload)[0], LOCAL)
        provider = json.dumps({'version': 1, 'repository': LOCAL, 'capability': payload}).encode()
        consumer_id = 'agpk-local:fedcba0987654321fedcba0987654321'
        consumer = json.dumps({'version': 1, 'consumer': consumer_id,
                               'feature': {'id': 'review', 'title': 'Review', 'state': 'implemented'},
                               'uses': [{'role': 'uses-test', 'provider': LOCAL, 'capability': payload}]}).encode()
        result = graph.portfolio_impact(provider, [consumer])
        self.assertEqual(result['matches'][0]['consumer'], consumer_id)
        self.assertNotIn(str(self.root), json.dumps(result))
        with self.assertRaises(ValueError):
            graph.capability_key(self.origin.as_uri(), payload)

    def test_remote_or_alternate_local_origin_is_refused(self):
        self.git(self.checkout, 'remote', 'set-url', '--push', 'origin', 'https://example.invalid/private/product')
        with self.assertRaises(ValueError):
            self.verify()
        self.git(self.checkout, 'config', '--unset-all', 'remote.origin.pushurl')
        other = self.root / 'same objects.git'
        self.git(self.root, 'clone', '-q', '--bare', str(self.checkout), str(other))
        self.git(self.checkout, 'remote', 'set-url', 'origin', other.as_uri())
        with self.assertRaisesRegex(ValueError, 'differs from'):
            self.verify()

    def test_configured_local_origin_cannot_rewrite_to_a_remote(self):
        self.git(self.checkout, 'config', 'url.https://example.invalid/.insteadOf', self.origin.as_uri())
        with self.assertRaises(ValueError):
            self.verify()

    def test_bare_origin_needs_existing_anchor_and_product_derivation(self):
        self.write_binding(anchor='a' * 40)
        with self.assertRaisesRegex(ValueError, 'lacks the exact'):
            self.verify()
        self.write_binding()
        self.git(self.checkout, 'checkout', '-q', '--orphan', 'unrelated')
        self.git(self.checkout, 'commit', '-qm', 'Unrelated snapshot', '--allow-empty')
        with self.assertRaisesRegex(ValueError, 'does not descend'):
            self.verify()

    def test_historical_origin_checks_the_selected_revision_instead_of_the_working_head(self):
        self.git(self.checkout, 'checkout', '-q', '--orphan', 'unrelated')
        self.git(self.checkout, 'commit', '--allow-empty', '-qm', 'Unrelated root')
        unrelated = self.git(self.checkout, 'rev-parse', 'HEAD').stdout.decode().strip()
        runner = partial(self.git, self.checkout)
        product_identity.verify_local_origin(LOCAL, self.journal, self.checkout, runner, revision=self.anchor)
        self.git(self.checkout, 'checkout', '-q', '--detach', self.anchor)
        with self.assertRaisesRegex(ValueError, 'does not descend'):
            product_identity.verify_local_origin(LOCAL, self.journal, self.checkout, runner, revision=unrelated)

    def install_gate(self):
        checkout = gate.Checkout(self.checkout)
        product = {'id': 'demo', 'kind': 'product', 'payload': {'title': 'Demo', 'repository': LOCAL}}
        graph_view = (self.anchor, '1' * 32, {'demo': product}, [])
        with (patch.object(gate.supervisor, 'host_state', return_value=self.root / 'host'),
              patch.object(gate.graph_cli, 'active_project', return_value=('test', {})),
              patch.object(gate, 'saved_graph', return_value=graph_view),
              patch.object(gate, 'policy_at', return_value={'demo': {'workflow': 2, 'requiredChecks': ['test']}})):
            gate.install(checkout, self.journal, 'demo')
        return checkout

    def test_installed_hook_allows_local_product_to_commit_without_a_plan(self):
        checkout = self.install_gate()
        self.git(self.checkout, 'commit', '-qm', 'No approved plan', '--allow-empty')
        self.assertEqual(checkout.text('rev-parse', 'HEAD^'), self.anchor)
        self.assertFalse(checkout.plan_path.exists())

    def test_installed_hook_saves_to_origin_and_named_backup_without_changing_identity(self):
        checkout = self.install_gate()
        before = (self.settings.read_bytes(), checkout.binding_path.read_bytes())
        backup = self.root / 'backup with spaces.git'
        self.git(self.root, 'clone', '-q', '--bare', str(self.origin), str(backup))
        self.git(self.checkout, 'remote', 'add', 'backup', backup.as_uri())
        content = b'Work in progress\n'
        (self.checkout / 'draft.txt').write_bytes(content)
        self.git(self.checkout, 'add', 'draft.txt')
        self.git(self.checkout, 'commit', '-qm', 'Unpublished changes')
        tip = checkout.head()
        for name, target in [('origin', self.origin), ('backup', backup)]:
            self.git(self.checkout, 'push', name, 'HEAD:refs/heads/develop')
            self.assertEqual(self.git(target, 'rev-parse', 'refs/heads/develop').stdout.strip(), tip.encode())
            self.assertEqual(self.git(target, 'show', 'refs/heads/develop:draft.txt').stdout, content)
            self.assertEqual(self.git(target, 'rev-parse', 'refs/heads/main').stdout.strip(), self.anchor.encode())
        self.assertEqual((self.settings.read_bytes(), checkout.binding_path.read_bytes()), before)
        self.assertFalse(checkout.plan_path.exists())
        self.verify()

    def test_real_main_push_reports_missing_verification_without_rejection(self):
        self.install_gate()
        self.git(self.checkout, 'commit', '-qm', 'Test transport only', '--allow-empty')
        pushed = self.git(self.checkout, 'push', 'origin', 'HEAD:refs/heads/main')
        tip = self.git(self.checkout, 'rev-parse', 'HEAD').stdout.strip()
        self.assertIn(b'AGPK: unverified delivery ' + tip, pushed.stderr)
        self.assertEqual(self.git(self.origin, 'rev-parse', 'refs/heads/main').stdout.strip(), tip)

    def test_local_identity_never_grants_delivery_evidence(self):
        checkout = self.install_gate()
        for remote, destination, ref in [('origin', self.origin.as_uri(), 'refs/heads/main'),
                                         ('origin', self.origin.as_uri(), 'refs/heads/master'),
                                         ('https://example.invalid/demo', 'https://example.invalid/demo', 'refs/tags/v1')]:
            refs = f'HEAD {self.anchor} {ref} {"0" * len(self.anchor)}\n'.encode()
            with patch.object(gate, 'verify_saved', side_effect=ValueError('missing evidence')) as verify:
                with patch.object(gate.supervisor, 'record') as record:
                    gate.pre_push(checkout, remote, destination, refs)
                self.assertEqual([c.args[4:6] for c in record.call_args_list],
                                 [('delivery-gate','pending')])
                verify.assert_called_once_with(checkout, self.journal, 'test', 'demo', {self.anchor})

    def test_installed_hook_refuses_rewritten_or_substituted_destination(self):
        self.install_gate()
        other = self.root / 'unselected.git'
        self.git(self.root, 'clone', '-q', '--bare', str(self.origin), str(other))
        self.git(self.checkout, 'remote', 'add', 'backup', self.origin.as_uri())
        self.git(self.checkout, 'commit', '-qm', 'Draft', '--allow-empty')
        for name in ('origin', 'backup'):
            self.git(self.checkout, 'remote', 'set-url', '--push', name, other.as_uri())
            result = self.git(self.checkout, 'push', name, 'HEAD:refs/heads/develop', check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'Product gate:', result.stderr)
            self.git(self.checkout, 'config', '--unset-all', 'remote.' + name + '.pushurl')
        # Only file transport is enabled. Even the rewritten URL stays inside the fixture.
        requested = 'https://example.invalid/team/product.git'
        self.git(self.checkout, 'remote', 'set-url', 'backup', requested)
        self.git(self.checkout, 'config', 'url.' + other.as_uri() + '.insteadOf', requested)
        for name in ('backup', requested):
            result = self.git(self.checkout, 'push', name, 'HEAD:refs/heads/develop', check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'Product gate:', result.stderr)
        self.assertNotEqual(self.git(other, 'show-ref', '--verify', 'refs/heads/develop', check=False).returncode, 0)

    def test_network_selection_is_checked_without_transport(self):
        self.install_gate()
        chosen = 'https://example.invalid/team/product.git'
        self.git(self.checkout, 'remote', 'add', 'publish', chosen)
        refs = self.root / 'push-input'
        refs.write_bytes(f'HEAD {self.anchor} refs/heads/develop {"0" * len(self.anchor)}\n'.encode())

        def hook(remote, destination):
            return self.git(self.checkout, 'hook', 'run', '--to-stdin=' + str(refs),
                            'pre-push', '--', remote, destination, check=False)

        for destination in (chosen, 'ssh://git@example.invalid/team/product', 'git@example.invalid:team/product'):
            result = hook(destination, destination)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = hook('publish', chosen)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ('origin', 'publish', chosen):
            self.assertNotEqual(hook(name, 'https://example.invalid/other.git').returncode, 0)
        self.git(self.checkout, 'remote', 'set-url', '--add', 'publish', 'https://example.invalid/other.git')
        self.assertNotEqual(hook('publish', chosen).returncode, 0)

    def test_pushed_ref_must_descend_from_anchor_even_when_head_is_valid(self):
        checkout = self.install_gate()
        unrelated = checkout.text('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                                  'commit-tree', 'HEAD^{tree}', '-m', 'Unrelated root')
        self.assertEqual(checkout.head(), self.anchor)
        result = self.git(self.checkout, 'push', 'origin', unrelated + ':refs/heads/develop', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'does not descend', result.stderr)
        self.assertNotEqual(self.git(self.origin, 'show-ref', '--verify', 'refs/heads/develop', check=False).returncode, 0)


if __name__ == '__main__':
    unittest.main()

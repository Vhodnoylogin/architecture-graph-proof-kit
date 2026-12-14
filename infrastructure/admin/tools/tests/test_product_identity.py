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
        env.update(GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=Product Identity',
                               '-c', 'user.email=identity@example.invalid', *args],
                              env=env, capture_output=True, check=check, timeout=15)

    def write_binding(self, **changes):
        self.settings.write_text(json.dumps({'version': 1, 'origin': str(self.origin),
                                              'anchor': self.anchor, **changes}), encoding='utf-8')

    def verify(self):
        product_identity.verify_local_origin(LOCAL, self.journal, self.checkout, partial(self.git, self.checkout))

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

    def test_local_product_cannot_publish_even_to_the_configured_origin(self):
        checkout = gate.Checkout(self.checkout)
        gate.write_metadata(checkout.binding_path, {'version': 1, 'journal': str(self.journal), 'project': 'test',
                                                    'product': 'demo', 'repository': LOCAL, 'gitLfs': False})
        with self.assertRaisesRegex(ValueError, 'Publication is disabled'):
            gate.pre_push(checkout, 'origin', self.origin.as_uri(), b'')

    def test_installed_hook_allows_local_only_product_to_commit_without_a_plan(self):
        checkout = gate.Checkout(self.checkout)
        product = {'id': 'demo', 'kind': 'product', 'payload': {'title': 'Demo', 'repository': LOCAL}}
        graph_view = (self.anchor, '1' * 32, {'demo': product}, [])
        with (patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')}),
              patch.object(gate.graph_cli, 'active_project', return_value=('test', {})),
              patch.object(gate, 'saved_graph', return_value=graph_view),
              patch.object(gate, 'policy_at', return_value={'demo': {'workflow': 2, 'requiredChecks': ['test']}}),
              patch.object(gate.supervisor, 'ensure_watcher')):
            gate.install(checkout, self.journal, 'demo')
            self.git(self.checkout, 'commit', '-qm', 'No approved plan', '--allow-empty')
        self.assertEqual(checkout.text('rev-parse', 'HEAD^'), self.anchor)
        self.assertFalse(checkout.plan_path.exists())


if __name__ == '__main__':
    unittest.main()

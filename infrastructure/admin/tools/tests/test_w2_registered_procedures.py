"""Ordinary W2 dispatch, local source materialization and native profile checks."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import cycle_supervisor as supervisor
import experimental_session_router as router
import experimental_w2_native as native
import experimental_w2_standard as standard
import product_bootstrap as bootstrap
import product_test_run as runner
import w2_native_toolchain as toolchain


class RegisteredProcedures(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.journal = self.root / 'journal'
        self.checkout = self.root / 'product'
        self.journal.mkdir()
        self.checkout.mkdir()
        self.repo = supervisor._path(self.journal)
        self.product = supervisor._path(self.checkout)
        self.target = {'id': 'aa', 'repo': self.repo, 'project': 'demo', 'product': 'counter',
                       'checkout': self.product}
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(AGPK_HOST_STATE=str(self.root / 'host'), AGPK_W2_DISPOSABLE_FIXTURE='',
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(patch.object(supervisor, 'enabled', return_value=True))
        self.enterContext(patch.object(supervisor, 'protected_targets', return_value=[self.target]))
        self.gate = Mock()
        self.gate.policy_at.return_value = {'counter': {'workflow': 2}}
        self.enterContext(patch.object(bootstrap, '_gate_for', return_value=self.gate))

    def test_standard_test_selects_the_registered_workflow(self):
        result = subprocess.CompletedProcess([], 0, b'{}', b'')
        with patch.object(bootstrap, '_invoke', return_value=result) as invoke:
            for mode, expected in ((2, '--w2-procedure'), (4, '--test-id')):
                self.gate.policy_at.return_value = {'counter': {'workflow': mode}}
                bootstrap.execute(self.journal, 'demo', 'session',
                                  ['test', 'counter', self.product, 'plan', 'test-id', 'result'])
                self.assertIn(expected, invoke.call_args.args[0])

    def test_workspace_checks_the_host_route_and_saved_workflow(self):
        args = self.journal, 'demo', 'counter', self.checkout, 'one'
        with self.assertRaisesRegex(ValueError, 'isolate'):
            standard.require_registered(*args)
        (self.root / 'intent.json').write_text(json.dumps({'session': 'one', 'project': 'demo',
                                                          'source': str(self.root / 'original')}))
        route = {'journal': self.repo, 'product': 'counter', 'checkout': self.product}
        with patch.object(router, 'resolve', return_value=route) as resolve:
            standard.require_registered(*args)
            with self.assertRaisesRegex(ValueError, 'different session'):
                standard.require_registered(*args[:-1], 'two')
            resolve.return_value = {**route, 'product': 'other'}
            with self.assertRaisesRegex(ValueError, 'registered journal'):
                standard.require_registered(*args)
            resolve.return_value = route
            self.gate.policy_at.return_value = {'counter': {'workflow': 4}}
            with self.assertRaisesRegex(ValueError, 'not enrolled in Workflow 2'):
                standard.require_registered(*args)

    def test_native_receipt_uses_compiler_and_linker_from_the_plan(self):
        tool = {'family': 'msvc-x64', 'compilerSha256': 'a' * 64, 'linkerSha256': 'b' * 64}
        kind = 'native-counter'
        files = ['tests/runner.py', 'tests/counter.c']
        bundle = {'sha256': 'b' * 64}, {'procedures': {kind: files}}, {'procedure.py': b'pass'}
        self.enterContext(patch.object(native.project_adapter, 'read', return_value=bundle))
        self.enterContext(patch.object(native.packages, 'read_git_pin', return_value=bundle[0]))
        scope = {'repo': self.journal, 'project': 'demo', 'product': 'counter', 'registered': True,
                 'journal_commit': 'd' * 40}
        spec = {'version': 2, 'product': 'counter', 'stage': 'test', 'kind': kind,
                'toolchain': tool, 'runnerPins': {name: sha256(name.encode()).hexdigest()
                                                 for name in files}}
        checkout = Mock()
        checkout.run.side_effect = lambda _, __, ref: SimpleNamespace(stdout=ref.split(':', 1)[1].encode())
        with patch.object(toolchain, 'resolve', return_value=(tool, {})):
            command = native.command(spec, checkout, '1' * 40, stage='test', **scope)
            self.assertEqual(json.loads(command[-1]), tool)
            for changed in ('compilerSha256', 'linkerSha256'):
                with self.assertRaisesRegex(ValueError, 'differs'):
                    native.command({**spec, 'toolchain': {**tool, changed: 'c' * 64}}, checkout,
                                   '1' * 40, stage='test', **scope)
            scenario = {'status': 'required', 'scenario': 'native', 'criteria': ['Expected output']}
            acceptance = {**spec, 'stage': 'acceptance', 'acceptance': scenario}
            native.command(acceptance, checkout, '1' * 40, stage='acceptance', **scope, acceptance=scenario)
            with self.assertRaises(ValueError):
                native.command(acceptance, checkout, '1' * 40, stage='acceptance', **scope, acceptance={**scenario, 'scenario': 'another'})

    def test_only_the_local_lfs_bytes_named_by_git_are_used(self):
        def git(*args):
            return subprocess.run(['git', '-C', str(self.checkout), *args], check=True, capture_output=True)
        git('init', '-q')
        git('config', 'user.name', 'Test')
        git('config', 'user.email', 'test@example.invalid')
        content = b'local exact byte content'
        oid = sha256(content).hexdigest()
        pointer = f'version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(content)}\n'
        (self.checkout / 'asset.bin').write_bytes(pointer.encode('ascii'))
        git('add', 'asset.bin')
        git('commit', '-qm', 'Synthetic asset pointer')
        commit = git('rev-parse', 'HEAD').stdout.decode().strip()
        checkout = SimpleNamespace(path=self.checkout, run=git)
        obj = self.checkout / '.git/lfs/objects' / oid[:2] / oid[2:4] / oid
        obj.parent.mkdir(parents=True)
        for state, data in (('missing', None), ('corrupt', b'x' * len(content)), ('valid', content)):
            if data is not None:
                obj.write_bytes(data)
            target = self.root / state
            target.mkdir()
            if state != 'valid':
                with self.assertRaisesRegex(ValueError, 'missing or corrupt'):
                    runner._snapshot(checkout, commit, target, materialize_local_lfs=True)
            else:
                self.assertEqual(runner._snapshot(checkout, commit, target, materialize_local_lfs=True),
                                 {'asset.bin': oid})
                self.assertEqual((target / 'asset.bin').read_bytes(), content)

"""Toolchain storage is shared between jobs and keeps legacy installations readable."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import dolt_runtime
import formal_runtime
from product_architecture import load_binding
from resource_manager import host_state


class HostToolchainTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name).resolve()
        self.host = self.root / 'host'
        environment = patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.host)})
        environment.start()
        self.addCleanup(environment.stop)
        self.first = self.root / 'first' / 'repo'
        self.second = self.root / 'second' / 'repo'

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_session_uses_its_registered_source_legacy_z3(self):
        repo = self.first.parent / 'agpk-session-workspaces/session-key/journal'
        repo.mkdir(parents=True)
        self.first.mkdir()
        source = formal_runtime.environment(self.first)
        python = self.write(formal_runtime.interpreter(source), b'interpreter fixture')
        self.write(source / 'ready', formal_runtime.lock_digest().encode('ascii'))
        record = {'session': 'one', 'project': 'demo', 'source': str(self.first)}
        self.write(repo.parent / 'intent.json', json.dumps(record).encode('utf8'))
        with patch.dict(os.environ, AGPK_CHAT_ID='one'), patch('experimental_session_router.resolve') as resolve:
            resolve.return_value = {'journal': str(repo)}
            self.assertEqual(formal_runtime.installed(repo), python)
            resolve.assert_called_once_with(self.first, 'demo', 'one')
            resolve.return_value = {'journal': str(self.second)}
            self.assertIsNone(formal_runtime.installed(repo))
            with patch.dict(os.environ, AGPK_CHAT_ID='two'):
                resolve.reset_mock()
                self.assertIsNone(formal_runtime.installed(repo))
                resolve.assert_not_called()

    def test_shared_z3_marker_and_legacy_installation(self):
        folder = formal_runtime.shared_environment()
        python = self.write(formal_runtime.interpreter(folder), b'interpreter fixture')
        marker = self.write(folder / 'ready', formal_runtime.lock_digest().encode())
        self.assertEqual(formal_runtime.installed(self.first), python)
        self.assertEqual(formal_runtime.installed(self.second), python)
        marker.write_text('incomplete install', encoding='ascii')
        self.assertIsNone(formal_runtime.installed(self.second))
        legacy = formal_runtime.environment(self.first)
        old_python = self.write(formal_runtime.interpreter(legacy), b'legacy fixture')
        self.write(legacy / 'ready', formal_runtime.lock_digest().encode())
        self.assertEqual(formal_runtime.installed(self.first), old_python)

    def test_both_projects_can_use_the_same_versioned_lean_binding(self):
        facts = {'path': 'fixture', 'sha256': 'a' * 64}
        shared = self.host / 'toolchains/lean/4.29.1.json'
        self.write(shared, json.dumps(facts).encode())
        self.assertEqual(load_binding(self.first / 'local', '4.29.1'), facts)
        self.assertEqual(load_binding(self.second / 'local', '4.29.1'), facts)
        with self.assertRaisesRegex(ValueError, 'Bind the pinned Lean'):
            load_binding(self.second / 'local', '4.30.0')

    def test_dolt_validates_cached_binary_without_moving_legacy_projects(self):
        payload = b'isolated executable fixture'
        architecture = platform.machine().lower()
        if architecture in {'amd64', 'x86_64'}:
            architecture = 'amd64'
        system = f'{platform.system().lower()}-{architecture}'
        lock = self.write(self.root / 'dolt-lock.json', json.dumps({
            'version': 'test', 'platforms': {system: {'binarySize': len(payload),
                                                    'binarySha256': sha256(payload).hexdigest()}},
        }).encode())
        with patch.object(dolt_runtime, 'LOCK', lock):
            _, _, cache = dolt_runtime._release(host_state() / 'toolchains', shared=True)
            self.write(cache, payload).chmod(0o755)
            self.assertEqual(dolt_runtime.binary(self.first / 'local'), cache)
            self.assertEqual(dolt_runtime.install(self.second / 'local'), cache)
            self.assertFalse((self.second / 'local').exists())
            _, _, legacy = dolt_runtime._release(self.first / 'local')
            self.write(legacy, payload).chmod(0o755)
            cache.write_bytes(b'bad bytes')
            self.assertEqual(dolt_runtime.binary(self.first / 'local'), legacy)
            self.assertIsNone(dolt_runtime.binary(self.second / 'local'))

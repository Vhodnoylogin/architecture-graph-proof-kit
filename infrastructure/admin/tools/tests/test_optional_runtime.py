"""Optional runtimes cannot replace ordinary host execution or persist worker files."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'infrastructure/deploy/tools'))
from optional_runtime import Runtime, configured, run_worker


class OptionalRuntimeTests(unittest.TestCase):
    def test_disabled_selection_uses_no_configured_binding(self):
        with patch.dict(os.environ, {'AI_TOOL_RUNTIME_CONFIG': 'off'}):
            self.assertIsNone(configured('z3'))

    def test_guest_binding_rejects_explicit_project_mounts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'binding.json'
            with patch.dict(os.environ, {'AI_TOOL_RUNTIME_CONFIG': str(path)}):
                binding = {'version': 1, 'z3': {'distribution': 'Ubuntu', 'python': '/home/user/venv/bin/python'}}
                path.write_text(json.dumps(binding), encoding='utf-8')
                self.assertEqual(configured('z3').platform, 'wsl')
                self.assertIsNone(configured('hyperon'))
                for invalid in ('/mnt/d/venv/bin/python', '/home/user/../../mnt/d/python', 'venv/bin/python'):
                    binding['z3']['python'] = invalid
                    path.write_text(json.dumps(binding), encoding='utf-8')
                    with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                        configured('z3')

    def test_unknown_wsl_has_explicit_unavailable_path(self):
        with patch('optional_runtime.shutil.which', return_value=None), self.assertRaises(FileNotFoundError):
            run_worker(b'raise AssertionError', b'', runtime=Runtime('/home/u/venv/python', 'Ubuntu'), timeout=1)

    def test_native_input_output_and_failed_worker_leave_no_artifacts(self):
        worker = b'import sys; print(__file__); print(sys.stdin.read()); sys.exit(8)'
        result = run_worker(worker, b'fixture', runtime=Runtime(sys.executable), timeout=3)
        path, text = result.stdout.decode().splitlines()
        self.assertEqual(result.returncode, 8)
        self.assertEqual(text, 'fixture')
        self.assertFalse(Path(path).exists())
        with self.assertRaises(subprocess.TimeoutExpired):
            run_worker(b'import time; time.sleep(10)', b'', runtime=Runtime(sys.executable), timeout=0.1)

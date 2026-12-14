"""Verify isolated version routing and explicit request scope."""
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import private_verifier_dispatch as dispatch
import package_runtime


class PrivateVerifierTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / 'source'
        self.target = self.root / 'private'
        self.checkout = self.root / 'product'
        self.route = {'session': 'chat', 'project': 'demo', 'product': 'counter',
                      'checkout': dispatch._canonical(self.checkout),
                      'journal': dispatch._canonical(self.target), 'source': dispatch._canonical(self.source)}
        self.pins = [{'sha256': '1' * 64}]

    def test_same_pin_ordinary_route_and_global_operations_are_unchanged(self):
        with patch.object(package_runtime, 'read_pin', return_value=self.pins[0]), \
             patch.object(package_runtime, 'package_pins', return_value=self.pins+[{'kind': 'extension'}]):
            self.assertIsNone(dispatch.selected_pins(self.source, 'demo', self.route))
            self.assertIsNone(dispatch.request(self.source, 'demo', 'chat', self.route, ['stage', 'counter', str(self.checkout)]))
        with patch.object(dispatch, 'selected_pins') as lookup:
            for op in ('graph-origin', 'session-save-stop', 'save', 'recover-checkout', 'isolate', 'enrolled-products'):
                self.assertIsNone(dispatch.request(self.source, 'demo', 'chat', self.route, [op]))
            lookup.assert_not_called()

    def test_mixed_dispatch_rejects_another_checkout_chat_or_operation(self):
        args = ['reassess', 'counter', str(self.checkout), 'unchanged']
        with patch.object(dispatch, 'selected_pins', return_value=self.pins), \
             patch.object(dispatch, '_run', return_value='verified by private') as run:
            self.assertEqual(dispatch.request(self.source, 'demo', 'chat', self.route, args), 'verified by private')
            for project, session, request in [('demo', 'other', args), ('other', 'chat', args),
                    ('demo', 'chat', ['stage', 'counter', str(self.source)]), ('demo', 'chat', ['stage', 'other', str(self.checkout)]),
                    ('demo', 'chat', ['stage', 'counter', 'relative']), ('demo', 'chat', ['stage'])]:
                with self.assertRaises(ValueError):
                    dispatch.request(self.source, project, session, self.route, request)
            run.assert_called_once()
            with self.assertRaises(ValueError):
                dispatch.admission(self.source, 'demo', 'chat', self.route, self.pins,
                                   {'checkout': str(self.source), 'product': 'counter'})
            run.assert_called_once()

    def test_private_call_needs_trusted_installed_origin_dispatcher(self):
        with patch.object(package_runtime, 'verify_projection', return_value={}), \
             patch.object(subprocess, 'run') as spawn:
            with self.assertRaisesRegex(ValueError, 'verified source package'):
                dispatch._run(self.source, 'demo', 'chat', self.route, self.pins, 'admission', None)
            spawn.assert_not_called()

    def test_isolated_worker_refuses_unprotected_or_unbound_cli_selection(self):
        args = {'route': self.route, 'project': 'demo', 'session': 'chat', 'pins': self.pins,
                'action': 'admission', 'request': None}
        with self.assertRaisesRegex(ValueError, 'outside its selected session'):
            dispatch._selected(args)
        self.target.mkdir()
        child = subprocess.run([sys.executable, '-I', '-B', '-S', str(TOOLS / 'private_verifier_dispatch.py'), '--selected'],
                               cwd=self.target, env={**os.environ, 'AGPK_CHAT_ID': 'other'},
                               input=json.dumps(args).encode(), capture_output=True, check=True)
        reply = json.loads(child.stdout)
        self.assertFalse(reply['ok'])
        self.assertIn('outside its selected session', reply['text'])

    def test_timeout_reaps_selected_child_and_preserves_existing_worker_record(self):
        from host_resources import process_identity
        receipt = self.root / 'receipt.json'
        fixture = self.root / 'fixture.py'
        fixture.write_text(
            "from pathlib import Path\nimport subprocess,sys,time\n"
            "sys.stdin.buffer.read()\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            "Path('receipt.json').write_text(str(child.pid))\n"
            "time.sleep(60)\n", encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'result is unknown'):
            dispatch._bounded_worker([sys.executable, str(fixture)], self.root, os.environ.copy(), b'begin', timeout=1.5)
        self.assertTrue(receipt.is_file())
        self.assertIsNone(process_identity(int(receipt.read_text())))

    @unittest.skipUnless(os.name == 'nt', 'Windows console inheritance')
    def test_background_worker_and_unflagged_grandchild_share_hidden_console(self):
        inspect = (
            "import ctypes\n"
            "from ctypes import wintypes\n"
            "kernel = ctypes.WinDLL('kernel32')\n"
            "kernel.GetConsoleWindow.restype = wintypes.HWND\n"
            "window = kernel.GetConsoleWindow()\n"
            "assert window and not ctypes.windll.user32.IsWindowVisible(wintypes.HWND(window))\n"
            "print(window)\n"
        )
        fixture = self.root / 'console.py'
        fixture.write_text(
            inspect + "import subprocess,sys\n"
            "subprocess.run([sys.executable, '-c', " + repr(inspect) + "], check=True)\n",
            encoding='utf8')
        output = dispatch._bounded_worker([sys.executable, str(fixture)], self.root, os.environ.copy(), b'', timeout=15)
        worker_window, child_window = output.splitlines()
        self.assertEqual(int(worker_window), int(child_window))


if __name__ == '__main__':
    unittest.main()

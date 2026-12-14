"""A lost worker result must end one request with no retry or false rejection."""
from hashlib import sha256
import json
from time import monotonic, sleep
import unittest
from unittest.mock import patch

import test_project_adapter as fixture
import project_adapter


class ProjectResponseTests(unittest.TestCase):
    setUp = fixture.ProjectAdapterTests.setUp
    install = fixture.ProjectAdapterTests.install
    request = fixture.ProjectAdapterTests.request

    def worker(self, body, timeout=5):
        self.manifest['operations']['ledger-status']['timeout'] = timeout
        (self.folder / 'adapter.py').write_text(
            'import subprocess, sys, time\n'
            'def execute(repo, project, session, request):\n'
            '    with (repo.parent / "attempts").open("a") as f: f.write("1")\n'
            + body, encoding='utf-8')
        self.install()

    def assert_unknown(self, output):
        self.assertEqual((self.root / 'attempts').read_text(), '1')
        self.assertEqual(output, project_adapter.UNKNOWN)
        (receipt,) = (self.root / 'local/project-operations/ledger').glob('*.json')
        record = json.loads(receipt.read_bytes())
        self.assertEqual(record['outcome'], 'unknown')
        self.assertEqual(record['responseSha256'], sha256(output.encode()).hexdigest())

    def test_timeout_does_not_wait_for_descendant_to_close_standard_handles(self):
        child = """
from pathlib import Path
import time
Path('started').touch()
for _ in range(200):
    if Path('stop').exists():
        break
    time.sleep(.05)
Path('finished').touch()
"""
        self.worker(
            f'    subprocess.Popen([sys.executable, "-I", "-c", {child!r}], cwd=repo.parent)\n'
            '    time.sleep(20)\n', timeout=2)
        try:
            result = self.request('ledger-status')
            self.assertTrue((self.root / 'started').exists())
            self.assertFalse((self.root / 'finished').exists(), 'waited for the sleeping descendant')
            self.assert_unknown(result)
        finally:
            (self.root / 'stop').touch()
            deadline = monotonic() + 3
            while not (self.root / 'finished').exists() and monotonic() < deadline:
                sleep(.05)

    def test_unpaired_surrogate_records_unknown_after_one_effect(self):
        self.worker('    return "\\ud800"\n')
        self.assert_unknown(self.request('ledger-status'))

    def test_receipt_write_failure_does_not_suggest_retry(self):
        self.worker('    return "completed"\n')
        with patch.object(project_adapter, 'atomic_write', side_effect=OSError('disk unavailable')):
            self.assertEqual(self.request('ledger-status'), project_adapter.UNKNOWN)
        self.assertEqual((self.root / 'attempts').read_text(), '1')

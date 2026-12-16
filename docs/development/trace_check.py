"""Independent fault controls for local trace accounting."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import trace_receipt as receipt


class Receipt(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = self.root/'u00'
        self.base.mkdir()
        self.commit = 'a'*40
        self.counts(1)
        (self.base/'actual.jsonl').write_bytes(b'fixture')
        self.worker = self.base/'actual.json'
        self.worker.write_bytes(json.dumps(dict(traceReceipt=receipt.binding(
            self.commit, receipt.payload(self.base)))).encode())
        self.run = dict(actual='u00/actual.json', actualSha256=sha256(self.worker.read_bytes()).hexdigest())

    def counts(self, n):
        for name in ('atoms', 'controls'):
            (self.base/('actual.'+name)).write_text(str(n))

    def test_original(self):
        _, parts = receipt.checked(self.root, self.run, self.commit)
        self.assertEqual(parts['atoms'], b'1')

    def test_correlated_change(self):
        self.counts(10)
        with self.assertRaisesRegex(ValueError, 'trace receipt'):
            receipt.checked(self.root, self.run, self.commit)

    def test_other_commit(self):
        with self.assertRaisesRegex(ValueError, 'trace receipt'):
            receipt.checked(self.root, self.run, 'b'*40)

    def test_stale_worker(self):
        self.worker.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'worker result'):
            receipt.checked(self.root, self.run, self.commit)

    def test_changed_checkout(self):
        with patch.object(receipt, 'revision', return_value='b'*40):
            with self.assertRaisesRegex(ValueError, 'checkout'):
                receipt.finish(self.base, self.commit)

    def test_unbound_trace(self):
        self.worker.write_bytes(b'{}')
        self.run['actualSha256'] = sha256(b'{}').hexdigest()
        with self.assertRaisesRegex(ValueError, 'trace receipt'):
            receipt.checked(self.root, self.run, self.commit)


if __name__ == '__main__':
    unittest.main()

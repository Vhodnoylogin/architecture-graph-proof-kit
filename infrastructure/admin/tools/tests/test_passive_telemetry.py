"""Passive observations cannot replace or interrupt verified operations."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import test_agent_workflow as worker_tests

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import cycle_supervisor as supervisor


class PassiveTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.host = self.root / 'host'
        self.host.mkdir()
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.host)}))
        self.database = self.host / 'cycle-supervision.sqlite'

    def test_corrupt_database_does_not_turn_worker_failure_into_a_running_attempt(self):
        self.case = worker_tests.WorkflowTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.database.write_bytes(b'not a database' * 80)

        def failed(*args):
            raise ValueError('inference unavailable')

        result = self.case.evaluate(infer=failed)
        self.assertEqual(result['status'], 'blocked')
        path = Path(result['receiptPath'])
        self.assertEqual(json.loads(path.read_bytes())['status'], 'blocked')
        self.assertEqual(json.loads(path.with_name('diagnostic.json').read_bytes())['detail'],
                         'inference unavailable')
        self.assertEqual(self.case.evaluate()['status'], 'pending-review')
        supervisor.record(self.case.root, 'demo', 'example', self.case.checkout, 'test', 'passed')
        supervisor.confirmed_save(self.case.root, 'demo', self.case.baseline)
        with self.assertRaises(sqlite3.DatabaseError):
            supervisor.protected_targets()

    def test_locked_observer_drops_event_without_claiming_success_or_waiting_for_writer(self):
        checkout = self.root / 'product'
        checkout.mkdir()
        baseline = '1' * 40
        supervisor.enable(self.root, 'demo')
        supervisor.register(self.root, 'demo', 'example', checkout, baseline, True)
        with supervisor.database() as db:
            db.execute('BEGIN EXCLUSIVE')
            started = time.monotonic()
            supervisor.record(self.root, 'demo', 'example', checkout, 'test', 'passed')
            supervisor.record_agent('example', checkout, 'run', 'lean', 'passed', baseline)
            supervisor.confirmed_save(self.root, 'demo', baseline)
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], 0)
        supervisor.record_agent('example', checkout, 'run', 'lean', 'passed', baseline)
        with supervisor.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], 1)

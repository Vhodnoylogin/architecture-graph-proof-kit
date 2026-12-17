"""Exercise automatic publication against synthetic journal nodes and probe receipts."""
import json
from pathlib import Path
import sys
import unittest
from uuid import UUID, uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import graph_mirror as mirror


class Discovery(unittest.TestCase):
    def discover(self, kind='assignment', baseline=(), **fields):
        node = dict(id='task-01', kind=kind, title='Internal title 871', **fields)
        graph = dict(project='demo', nodes=[node], edges=[])
        return list(mirror.discover(graph, set(baseline), 'kit'))

    def test_new_assignment(self):
        atom, = self.discover()
        self.assertEqual(atom['kind'], 'issue')

    def test_new_defect(self):
        atom, = self.discover('defect')
        self.assertEqual(atom['kind'], 'issue')

    def test_identity_stable_across_replay(self):
        self.assertEqual(UUID(self.discover()[0]['uuid']), UUID(self.discover()[0]['uuid']))

    def test_no_raw_title_in_projection(self):
        self.assertNotIn('Internal title 871', json.dumps(self.discover()))

    def test_private_assignment(self):
        self.assertEqual(self.discover(private=True), [])

    def test_private_payload(self):
        self.assertEqual(self.discover(payload=dict(visibility='private')), [])

    def test_existing_defect(self):
        self.assertEqual(self.discover('defect', ['task-01']), [])

    def test_stage(self):
        self.assertEqual(self.discover('stage'), [])

    def test_obligation(self):
        self.assertEqual(self.discover('obligation'), [])


class ProbeAcceptance(unittest.TestCase):
    def setUp(self):
        self.sha = 'a' * 40
        self.atom = dict(uuid=str(uuid4()), project='demo', product='kit',
                         kind='issue', revision=1)
        self.rows = [dict(kind=kind, uuid=self.atom['uuid'], commit=self.sha,
                          status='passed', commandHash=command * 64, outputHash=output * 64)
                     for kind, command, output in [('synthetic', 'b', 'c'), ('field', 'd', 'e')]]

    def accept(self):
        return mirror.accept_probes(self.atom, self.sha, self.rows)

    def test_independent_successes(self):
        self.assertRegex(self.accept(), r'^[0-9a-f]{64}$')

    def test_two_synthetic_checks(self):
        self.rows[1]['kind'] = 'synthetic'
        with self.assertRaises(ValueError):
            self.accept()

    def test_two_field_checks(self):
        self.rows[0]['kind'] = 'field'
        with self.assertRaises(ValueError):
            self.accept()

    def test_same_command_under_two_names(self):
        self.rows[1]['commandHash'] = self.rows[0]['commandHash']
        with self.assertRaises(ValueError):
            self.accept()

    def test_unrelated_task(self):
        self.rows[0]['uuid'] = str(uuid4())
        with self.assertRaises(ValueError):
            self.accept()

    def test_other_commit(self):
        self.rows[1]['commit'] = 'f' * 40
        with self.assertRaises(ValueError):
            self.accept()

    def test_failed_probe(self):
        self.rows[1]['status'] = 'failed'
        with self.assertRaises(ValueError):
            self.accept()

    def test_invalid_output_digest(self):
        self.rows[0]['outputHash'] = 'z' * 64
        with self.assertRaises(ValueError):
            self.accept()

    def test_truncated_command_digest(self):
        self.rows[0]['commandHash'] = 'b' * 63
        with self.assertRaises(ValueError):
            self.accept()

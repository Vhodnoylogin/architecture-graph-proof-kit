"""Offline historical task checks remain bound to exact observed and saved data."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import experimental_split_plan as split


class AttestedDecisionTest(unittest.TestCase):
    def setUp(self):
        self.source = {'thread': 'thread', 'message': 'message', 'quote': 'task quote'}
        self.consumer = {'session': 'thread', 'project': 'demo', 'product': 'counter', 'checkout': 'checkout',
                         'taskSha256': sha256(json.dumps({'id': 'plan', 'text': 'task'}, sort_keys=True,
                                                       separators=(',', ':')).encode()).hexdigest(),
                         'productCommit': 'a' * 40}
        unsigned = {'version': 1, 'source': {'thread': 'thread', 'message': 'message',
                    'quoteSha256': sha256(b'task quote').hexdigest(), 'messageSha256': 'b' * 64},
                    'consumer': self.consumer}
        digest = sha256(json.dumps(unsigned, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        self.binding = {**unsigned, 'bindingSha256': digest}
        marker = 'codex:thread:message\nAGPK task binding: ' + digest
        self.saved = {'decisions': [{'id': 1, 'scope': 'counter', 'goal': 'plan', 'text': 'task quote',
                                    'status': 'accepted', 'ref': marker}],
                      'decision_events': [{'decisionId': 1, 'actor': 'primary-model', 'ref': marker}]}
        self.kwargs = {'source': self.source, 'project': 'demo', 'product': 'counter', 'checkout': 'checkout',
                       'base': 'a' * 40, 'task_id': 'plan', 'task_text': 'task', 'session': 'thread'}

    def call(self):
        with patch.object(split.product_plan, '_decision_inputs'):
            return split._attested_decision({'decisions': [1]}, self.saved, {'binding': self.binding}, **self.kwargs)

    def test_exact_attested_task_replays(self):
        self.assertEqual(self.call()['decisionId'], 1)

    def test_modified_task_and_decision_fail(self):
        self.kwargs['task_text'] = 'other'
        with self.assertRaisesRegex(ValueError, 'not bound'):
            self.call()
        self.kwargs['task_text'] = 'task'; self.saved['decisions'][0]['text'] = 'changed'
        with self.assertRaisesRegex(ValueError, 'saved task decision differs'):
            self.call()

    def test_other_session_and_modified_digest_fail(self):
        self.kwargs['session'] = 'different'
        with self.assertRaisesRegex(ValueError, 'not bound'):
            self.call()
        self.kwargs['session'] = 'thread'; self.binding['bindingSha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'digest changed'):
            self.call()


if __name__ == '__main__':
    unittest.main()

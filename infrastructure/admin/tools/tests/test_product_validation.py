"""Keep exact dependency observations independent of provider pin and release approval."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'infrastructure/deploy/tools'))

import dependency_graph as graph
from product_development import edge
import product_validation as validation


def node(identifier, kind, **payload):
    return {'id': identifier, 'kind': kind, 'payload': payload}


class ProductValidationTests(unittest.TestCase):
    def setUp(self):
        self.prefix = 'projects/demo/'
        self.name = self.prefix + 'knowledge/product-checks/replay.json'
        self.provider = '2' * 40
        self.consumer = '3' * 40
        self.runner = 'knowledge/product-evidence/runner.json'
        self.runner_bytes = json.dumps({
            'version': 1, 'commit': self.consumer, 'command': ['python', 'replay.py'], 'exitCode': 0,
            'stdoutSha256': 'a' * 64, 'stderrSha256': 'b' * 64,
        }).encode()
        self.files = {self.prefix + self.runner: self.runner_bytes}
        self.record = {
            'version': 1, 'id': 'replay', 'kind': 'dependency-review', 'scope': 'offline',
            'product': 'billing', 'feature': 'consumer', 'commit': self.consumer,
            'scenario': 'admission', 'environment': 'test-se', 'outcome': 'blocked',
            'title': 'Archived admission refused the candidate',
            'evidence': {self.runner: graph.digest(self.runner_bytes)},
            'dependency': {'role': 'uses-test', 'previous': 'tool-v1', 'candidate': 'tool-v2',
                           'providerCommit': self.provider, 'runner': self.runner},
        }
        self.rows, self.edges = graph.patch([], [], {'version': 1, 'nodes': [
            node('billing', 'product', title='Billing', repository='https://github.com/example/billing'),
            node('tool', 'product', title='Tool', repository='https://github.com/example/tool'),
            node('consumer', 'feature', title='Play a scenario', state='implemented'),
            node('tool-v1', 'capability', title='Tool v1', key='runner', version='v1',
                 commit='1' * 40, contract='a' * 64),
            node('tool-v2', 'capability', title='Tool v2', key='runner', version='v2',
                 commit=self.provider, contract='a' * 64),
        ], 'edges': [
            edge('belongs-to', 'consumer', 'billing'), edge('belongs-to', 'tool-v1', 'tool'),
            edge('belongs-to', 'tool-v2', 'tool'), edge('uses-test', 'consumer', 'tool-v1'),
            edge('supersedes', 'tool-v2', 'tool-v1'),
        ]})

    def read_record(self):
        self.files[self.name] = json.dumps(self.record).encode()
        return validation.read_record(self.files.__getitem__, 'demo', self.name)

    def test_blocked_consumer_review_keeps_dependency_pin(self):
        record, digest = self.read_record()
        rows, edges = graph.patch(self.rows, self.edges, validation.edit_for(record, digest))
        validation.check_records(None, 'demo', rows, edges, [self.name], read=self.files.__getitem__)
        self.assertEqual(graph.links(edges, 'consumer', 'uses-test'), ['tool-v1'])
        self.assertEqual(graph.links(edges, 'replay', 'observed-with'), ['tool-v2'])
        checks = validation.summaries(self.files.__getitem__, 'demo', graph.validate(rows, edges), edges,
                                      'billing', self.consumer)
        self.assertEqual([check['outcome'] for check in checks], ['blocked'])
        self.assertEqual(validation.summaries(self.files.__getitem__, 'demo', graph.validate(rows, edges), edges,
                                              'billing', '9' * 40), [])

    def test_successful_review_does_not_rewrite_the_declared_version_range(self):
        from unittest.mock import patch
        import product_development

        self.record['outcome'] = 'passed'
        record, digest = self.read_record()
        rows, edges = graph.patch(self.rows, self.edges, validation.edit_for(record, digest))
        rows, edges = graph.patch(rows, edges, {
            'version': 1, 'nodes': [node('limit', 'compatibility', key='runner', role='uses-test', range='<2')],
            'edges': [edge('allows', 'consumer', 'limit'), edge('from-provider', 'limit', 'tool')]})
        nodes = graph.validate(rows, edges)
        result = product_development.inspect(nodes, edges, 'billing')
        checked = validation.summaries(self.files.__getitem__, 'demo', nodes, edges, 'billing', self.consumer)
        with patch.object(validation, 'ProjectStore'), patch.object(validation, 'saved_checks',
                                                                     return_value={'checks': checked}):
            validation.annotate_start(None, 'demo', result, nodes, edges, self.consumer)
        change, = result['incomingChanges']
        self.assertEqual(change['status'], 'review-recorded')
        self.assertEqual(change['range'], '<2')
        self.assertIs(change['inRange'], False)

    def test_rejects_incorrect_provider_and_changed_evidence(self):
        self.record['dependency']['providerCommit'] = '9' * 40
        record, _ = self.read_record()
        with self.assertRaisesRegex(ValueError, 'provider identity'):
            validation.check_scope(record, graph.validate(self.rows, self.edges), self.edges,
                                   require_current_pin=True)
        self.files[self.prefix + self.runner] = b'{}'
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            self.read_record()

    def test_prevents_unregistered_or_mislinked_graph_evidence(self):
        self.read_record()
        with self.assertRaisesRegex(ValueError, 'in the Dolt graph'):
            validation.check_records(None, 'demo', self.rows, self.edges, [self.name],
                                     read=self.files.__getitem__)

    def test_scope_and_every_environment_must_match(self):
        template = {'kind': 'qualification', 'feature': 'consumer', 'scenario': 'gameplay'}
        checks = [{**template, 'scope': 'offline', 'environment': 'test-se', 'outcome': 'passed'},
                  {**template, 'scope': 'live', 'environment': 'test-vr', 'outcome': 'failed'}]
        result = validation.qualification_status(checks, 'consumer', 'gameplay', 'live', ['test-se', 'test-vr'])
        self.assertEqual(result['environments'], {'test-se': 'pending', 'test-vr': 'failed'})
        self.assertFalse(result['ready'])
        checks += [{**template, 'scope': 'live', 'environment': 'test-se', 'outcome': 'passed'},
                   {**template, 'scope': 'live', 'environment': 'test-vr', 'outcome': 'passed'}]
        self.assertEqual(validation.qualification_status(checks, 'consumer', 'gameplay', 'live',
                                                         ['test-se', 'test-vr'])['environments']['test-vr'], 'mixed')


if __name__ == '__main__':
    unittest.main()

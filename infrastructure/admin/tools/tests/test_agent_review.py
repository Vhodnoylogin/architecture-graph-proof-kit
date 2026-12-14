"""An independent review is bound to the complete tested candidate."""
from copy import deepcopy
from importlib import import_module
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
import agent_review as review
import dependency_graph as graph
from product_test_run import _write_new


class IndependentReview(unittest.TestCase):
    def setUp(self):
        disk = TemporaryDirectory(prefix='agpk-agent-review-')
        self.addCleanup(disk.cleanup)
        self.root = Path(disk.name).resolve()
        self.product = self.root / 'product'
        self.product.mkdir()
        self.git('init', '-q', '-b', 'main')
        source = self.product / 'counter.py'
        source.write_text('def increment(value):\n    return value\n', encoding='utf-8')
        self.git('add', 'counter.py')
        self.git('commit', '-qm', 'baseline')
        source.write_text('def increment(value):\n    return value + 1\n', encoding='utf-8')
        fragment = self.product / 'docs/development/graph/change.json'
        fragment.parent.mkdir(parents=True)
        fragment.write_text('{}\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', 'tested implementation')
        self.checkout = import_module('product-gate').Checkout(self.product)
        self.record = {'version': 4, 'id': 'change', 'product': 'counter', 'commit': self.checkout.head(),
                       'plan': {'path': 'knowledge/product-plans/change.json',
                                'receipt': 'knowledge/product-plans/change.receipt.json',
                                'sha256': '2' * 64, 'receiptSha256': '3' * 64},
                       'checks': [{'method': 'test', 'outcome': 'passed',
                                   'evidenceSha256': {'knowledge/test.json': '4' * 64}}]}
        roles = {'developer': {'model': 'Qwen/Qwen4', 'revision': '5' * 40, 'runtime': 'b1', 'effort': 'low',
                               'endedAt': '2026-12-09T10:00:00+00:00'},
                 'critic': {'model': 'Muse/Glimmer', 'revision': '6' * 40, 'runtime': 'b1', 'effort': 'low',
                            'endedAt': '2026-12-09T10:01:00+00:00'}}
        self.evidence = {'version': 1, 'request': '7' * 32, 'requestSha256': '8' * 64, 'project': 'demo',
                         'subject': {**review._subject(self.record), **review._tree_subject(self.checkout, self.record)},
                         'localAttempt': {'id': '9' * 32, 'recipe': 'example', 'receiptSha256': 'a' * 64,
                                          'taskSha256': 'b' * 64, 'orderedStages': list(review.workflow.STAGES),
                                          **roles},
                         'reviewer': {'id': '/root/independent', 'model': 'Codex primary',
                                      'coordinator': 'coordinator', 'provenance': review.TRANSPORT},
                         'issuedAt': '2026-12-09T10:02:00+00:00',
                         'completedAt': '2026-12-09T10:03:00+00:00',
                         'response': {'version': 1, 'requestSha256': '8' * 64, 'reviewer': '/root/independent',
                                      'verdict': 'ready', 'summary': 'Independently checked the proof and run',
                                      'findings': []}}

    def git(self, *argv):
        subprocess.run(['git', '-C', str(self.product), '-c', 'user.name=Review Test',
                        '-c', 'user.email=review@example.invalid', '-c', 'commit.gpgsign=false',
                        '-c', 'core.autocrlf=false', *argv], check=True, capture_output=True, timeout=20)

    @staticmethod
    def encode(value):
        return (graph.compact(value) + '\n').encode('utf-8')

    def test_exact_candidate_and_local_issuance(self):
        raw = self.encode(self.evidence)
        local = self.root / 'local'
        with self.assertRaisesRegex(ValueError, 'not issued'):
            review.validate_delivery(self.record, raw, checkout=self.checkout, local=local, project='demo')
        destination = review._local_path(local, self.evidence['request'], 'result.json')
        _write_new(destination, self.evidence)
        self.assertEqual(review.validate_delivery(self.record, raw, checkout=self.checkout, local=local,
                                                  project='demo'), self.evidence)

    def test_stale_evidence_or_approval_is_refused(self):
        changed = deepcopy(self.record)
        changed['checks'][0]['evidenceSha256']['knowledge/test.json'] = 'f' * 64
        with self.assertRaisesRegex(ValueError, 'exact commit, approved plan and passing test evidence'):
            review.validate_delivery(changed, self.encode(self.evidence), checkout=self.checkout)
        self.evidence['subject']['files']['counter.py']['afterSha256'] = '1' * 64
        with self.assertRaisesRegex(ValueError, 'source tree differs'):
            review.validate_delivery(self.record, self.encode(self.evidence), checkout=self.checkout)

    def test_each_composed_member_requires_complete_independent_ordered_roles(self):
        original = self.evidence['localAttempt']
        second = {**deepcopy(original), 'id': '5' * 32}
        self.evidence['localAttempt'] = {'id': 'f' * 32, 'compositionSha256': 'f' * 64,
                                         'members': [original, second]}
        self.assertEqual(review.validate_delivery(self.record, self.encode(self.evidence)), self.evidence)
        for edit in (lambda value: value.update(id=original['id']),
                     lambda value: value['critic'].update(model=value['developer']['model']),
                     lambda value: value['critic'].update(endedAt='2026-12-09T10:04:00+00:00'),
                     lambda value: value['orderedStages'].remove('lean')):
            data = deepcopy(self.evidence)
            edit(data['localAttempt']['members'][1])
            with self.assertRaises(ValueError):
                review.validate_delivery(self.record, self.encode(data))

    def test_review_order_actor_and_blocking_findings(self):
        def self_review(value):
            value['reviewer']['coordinator'] = value['reviewer']['id']

        def out_of_order(value):
            value['issuedAt'] = '2026-12-09T09:55:00+00:00'

        def skipped_worker(value):
            value['localAttempt']['orderedStages'].remove('critic')

        def blocking(value):
            value['response'].update(verdict='revise',
                                     findings=[{'path': 'counter.py', 'severity': 'blocking', 'detail': 'Wrong case'}])

        for mutation, message in ((self_review, 'separate primary-model'), (out_of_order, 'out of order'),
                                  (skipped_worker, 'requires successful local'), (blocking, 'requested revisions')):
            with self.subTest(mutation=mutation.__name__):
                wrong = deepcopy(self.evidence)
                mutation(wrong)
                with self.assertRaisesRegex(ValueError, message):
                    review.validate_delivery(self.record, self.encode(wrong), checkout=self.checkout)


if __name__ == '__main__':
    unittest.main()

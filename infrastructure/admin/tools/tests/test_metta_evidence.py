"""Applicability boundaries and independent results from the optional MeTTa runtime."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))

import metta_evidence as evidence


def route(identifier, *, kind='test', approved=True, relevance='required',
          outcome='passed', wanted_provider='v2', seen_provider='v1',
          wanted_commit='a' * 40, seen_commit='a' * 40):
    common = {'contractDigest': 'b' * 64, 'scenario': 'typed data: (looks-like-code $variable)'}
    expected = {**common, 'consumerIdentity': wanted_commit}
    observed = {**common, 'consumerIdentity': seen_commit}
    if relevance == 'required':
        expected['provider'] = wanted_provider
        observed['provider'] = seen_provider
    return {'id': identifier, 'kind': kind, 'approved': approved, 'providerRelevance': relevance,
            'outcome': outcome, 'expected': expected, 'observed': observed}


def case(identifier, *routes, coverage='complete'):
    return {'id': identifier, 'coverage': coverage, 'routes': list(routes)}


def packet(*cases):
    return {'version': 1, 'cases': list(cases)}


def scenarios():
    independent = route('formal', kind='proof', relevance='independent', outcome='proved')
    return packet(
        case('prior', route('recorded', wanted_provider='v1')),
        case('required-update', route('recorded')),
        case('approved-alternative', route('recorded'), independent),
        case('incomplete-portfolio', route('recorded'), coverage='partial'),
        case('missing-provider-pin', route('recorded', seen_provider=None)),
        case('mismatch-with-missing-pin', route('recorded', seen_provider=None, seen_commit='c' * 40)),
        case('rejected-alternative', route('recorded', approved=False)),
        case('pending-approval', route('recorded', approved=None)),
        case('unknown-relevance', route('recorded', relevance='unknown')),
        case('unknown-outcome', route('recorded', wanted_provider='v1', outcome='unknown')),
        case('valid-counterexample', route('refuted', kind='proof', relevance='independent', outcome='counterexample')),
        case('historical-observation', route('observed', kind='observation', relevance='independent',
                                             outcome='observed')),
        case('no-receipts'),
    )


class EvidenceTests(unittest.TestCase):
    def test_scope_and_receipt_kind(self):
        result = evidence.evaluate(scenarios())
        cases = {item['id']: item for item in result['cases']}
        self.assertEqual({key: info['status'] for key, info in cases.items()}, {
            'prior': 'applicable',
            'required-update': 'stale',
            'approved-alternative': 'applicable',
            'incomplete-portfolio': 'unknown',
            'missing-provider-pin': 'unknown',
            'mismatch-with-missing-pin': 'stale',
            'rejected-alternative': 'unknown',
            'pending-approval': 'unknown',
            'unknown-relevance': 'unknown',
            'unknown-outcome': 'unknown',
            'valid-counterexample': 'failed',
            'historical-observation': 'applicable',
            'no-receipts': 'unknown',
        })
        stale, alternative = cases['approved-alternative']['routes']
        self.assertEqual(stale['kind'], 'test')
        self.assertEqual(stale['outcome'], 'passed')
        self.assertEqual(stale['mismatches'], ['provider'])
        self.assertEqual(stale['scopes']['provider'], {'expected': 'v2', 'observed': 'v1'})
        self.assertEqual(alternative['kind'], 'proof')
        self.assertEqual(alternative['outcome'], 'proved')
        self.assertEqual(alternative['status'], 'applicable')
        self.assertEqual(cases['missing-provider-pin']['routes'][0]['missing'], ['provider'])
        self.assertEqual(cases['rejected-alternative']['routes'][0]['status'], 'rejected')

    def test_invalid_assumptions(self):
        missing_contract = route('missing')
        for field in ('expected', 'observed'):
            del missing_contract[field]['contractDigest']
        self.assertRaises(ValueError, evidence.evaluate, packet(case('scope', missing_contract)))
        self.assertRaises(ValueError, evidence.evaluate, packet(case('unsupported', route('test', outcome='proved'))))
        self.assertRaises(ValueError, evidence.evaluate, packet(case('duplicates', route('same'), route('same'))))

    def test_python_is_independent_and_explicit_metta_failure_is_visible(self):
        with patch('resource_manager.run') as run:
            evidence.evaluate(scenarios())
            run.assert_not_called()
        with patch('resource_manager.run', side_effect=FileNotFoundError):
            with self.assertRaises(evidence.BackendUnavailable):
                evidence.evaluate(scenarios(), backend='metta')
        with patch('resource_manager.run', side_effect=subprocess.TimeoutExpired('metta worker', 1)):
            with self.assertRaisesRegex(RuntimeError, 'time budget'):
                evidence.evaluate(scenarios(), backend='metta', timeout=1)

    def test_metta_case_limit_is_explicit(self):
        many = packet(case('dense', *(route(f'route-{i}') for i in range(evidence.METTA_ROUTES_PER_CASE + 1))))
        self.assertEqual(evidence.evaluate(many)['cases'][0]['status'], 'stale')
        with patch('resource_manager.run') as run:
            with self.assertRaisesRegex(evidence.BackendUnavailable, 'exceeds the engine limit'):
                evidence.evaluate(many, backend='metta')
            run.assert_not_called()

    def test_same_scope_conflict_preserves_the_proof_and_counterexample(self):
        proved = route('proved', kind='proof', relevance='independent', outcome='proved')
        refuted = route('refuted', kind='proof', relevance='independent', outcome='counterexample')
        different = route('different', kind='proof', relevance='independent', outcome='counterexample',
                          wanted_commit='c' * 40, seen_commit='c' * 40)
        stale = route('stale', kind='proof', outcome='counterexample')
        first, second = evidence.evaluate(packet(case('conflict', proved, refuted),
                                                 case('separate', proved, different, stale)))['cases']
        self.assertEqual(first['status'], 'conflict')
        self.assertEqual([route['status'] for route in first['routes']], ['applicable', 'failed'])
        self.assertEqual(first['conflicts'][0]['proofs'], ['proved'])
        self.assertEqual(first['conflicts'][0]['counterexamples'], ['refuted'])
        self.assertEqual(second['status'], 'applicable')
        self.assertNotIn('conflicts', second)

    def test_worker_response_is_bound_to_input_rules_and_complete_results(self):
        data = scenarios()
        reference = evidence.evaluate(data)

        def runner(worker, raw, *, timeout, args):
            self.assertEqual(args, ('--worker',))
            self.assertEqual(timeout, 10.0)
            self.assertEqual(evidence._read_json(raw), data)
            reply = evidence._reply(worker, raw, reference['cases'])
            return subprocess.CompletedProcess(args, 0, evidence._json(reply), b'')

        self.assertEqual(evidence.evaluate(data, backend='metta', runner=runner), reference)

        for field, value in {'version': True, 'inputSha256': '0' * 64, 'workerSha256': '0' * 64,
                             'rulesSha256': '0' * 64, 'hyperon': 'other', 'cases': []}.items():
            with self.subTest(field=field):
                def wrong_runner(*args, **kwargs):
                    result = runner(*args, **kwargs)
                    reply = evidence._read_json(result.stdout)
                    reply[field] = value
                    result.stdout = evidence._json(reply)
                    return result

                with self.assertRaisesRegex(RuntimeError, 'response differs'):
                    evidence.evaluate(data, backend='metta', runner=wrong_runner)

        with self.assertRaisesRegex(RuntimeError, 'structured results'):
            evidence.evaluate(data, backend='metta', runner=lambda *a, **kw: subprocess.CompletedProcess(
                [], 0, b'{"version":2,"version":1}', b''))

    @unittest.skipUnless(os.environ.get('METTA_PYTHON'), 'Set METTA_PYTHON to the pinned Hyperon environment')
    def test_actual_metta_parity(self):
        probe = packet(*scenarios()['cases'], case(
            'maximum-routes-and-fields',
            *(route(f'route-{i}') for i in range(evidence.METTA_ROUTES_PER_CASE)),
        ))
        self.assertEqual(evidence.evaluate(probe), evidence.evaluate(
            probe, backend='metta', python_executable=os.environ['METTA_PYTHON']))
        self.assertEqual(evidence.evaluate(packet()), evidence.evaluate(
            packet(), backend='metta', python_executable=os.environ['METTA_PYTHON']))


if __name__ == '__main__':
    unittest.main()

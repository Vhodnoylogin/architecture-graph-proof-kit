"""Narrow checks for primary-model W4 provenance; no live activation."""
from copy import deepcopy
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import primary_model_plan as primary


class PrimaryModelPlanTest(unittest.TestCase):
    def setUp(self):
        self.receipt = {'id': 'plan', 'product': 'counter', 'inputs': {'files': {}, 'experimentalSplit': {
            'version': 1, 'technicalCommit': 'a' * 40, 'authorityEvidence': {'ownerBaseline': {'commit': 'b' * 40}},
            'task': {'binding': {'consumer': {'session': 'session-a', 'checkout': 'checkout-a'}}},
            'userHistory': {'digest': 'history'}, 'promptGeneration': {'turn': 'turn'},
            'semanticAuthorization': 'not-established', 'admission': False}}}

    def test_normal_receipt_has_distinct_owner_and_coordinator_provenance(self):
        normal = primary._normal(deepcopy(self.receipt))
        provenance = normal['inputs']['primaryModel']
        self.assertNotIn('experimentalSplit', normal['inputs'])
        self.assertNotIn('admission', provenance)
        self.assertEqual(provenance['interpretation'], 'coordinator-assessed')
        self.assertEqual(provenance['authorityEvidence']['ownerBaseline']['commit'], 'b' * 40)
        self.assertEqual(primary._split(normal), self.receipt)

    def test_forged_or_incomplete_provenance_fails_closed(self):
        normal = primary._normal(deepcopy(self.receipt))
        normal['inputs']['primaryModel']['interpretation'] = 'owner-approved'
        with self.assertRaisesRegex(ValueError, 'Invalid primary-model'):
            primary._split(normal)
        with self.assertRaisesRegex(ValueError, 'binding is incomplete'):
            primary._context(Path.cwd(), 'demo', {'inputs': {'primaryModel': {}}}, 'wrong')

    def test_valid_provenance_from_another_session_is_rejected(self):
        import cycle_supervisor
        normal = primary._normal(deepcopy(self.receipt))
        with self.assertRaisesRegex(ValueError, 'another chat'):
            primary._context(Path.cwd(), 'demo', normal, cycle_supervisor._session('session-b'))

    def test_missing_owner_or_proof_data_cannot_be_invented(self):
        normal = primary._normal(deepcopy(self.receipt))
        del normal['inputs']['primaryModel']['authorityEvidence']
        with self.assertRaisesRegex(ValueError, 'Invalid primary-model'):
            primary._split(normal)

    def test_historical_recovery_uses_only_authenticated_host_observation(self):
        from unittest.mock import Mock
        import primary_w4_observation
        normal = primary._normal(deepcopy(self.receipt))
        raw = json.dumps(normal, sort_keys=True).encode('utf8')
        session_hash = primary.receipt_session_hash(normal)
        observation = {'status': 'verified-host-observation', 'session': 'session-a',
                       'source': {'thread': 'session-a', 'message': 'msg', 'quote': 'quote'}, 'task': 'task'}
        cli = Mock(); cli.blob.return_value = raw
        with patch.object(primary, '_context', side_effect=ValueError('workspace removed')), \
             patch('importlib.import_module', return_value=cli), \
             patch.object(primary_w4_observation, 'verify', return_value=observation), \
             patch.object(primary.split, 'verify_saved_for_gate', return_value={'status': 'integrity-checked'}) as check:
            result = primary.verify_saved(Path.cwd(), 'demo', 'a' * 40, {'id': 'plan'}, normal,
                                          session_hash=session_hash)
            self.assertEqual(result['status'], 'integrity-checked')
            self.assertEqual(check.call_args.kwargs['host_observation'], observation)
        with patch.object(primary, '_context', side_effect=ValueError('workspace removed')), \
             patch('importlib.import_module', return_value=cli), \
             patch.object(primary_w4_observation, 'verify', return_value={'status': 'unavailable-anchor'}):
            with self.assertRaisesRegex(ValueError, 'host anchor is unavailable'):
                primary.verify_saved(Path.cwd(), 'demo', 'a' * 40, {'id': 'plan'}, normal, session_hash=session_hash)
        with self.assertRaisesRegex(ValueError, 'another chat'):
            primary.verify_saved(Path.cwd(), 'demo', 'a' * 40, {'id': 'plan'}, normal, session_hash='wrong')

    def test_primary_flag_is_exact_and_default_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); repo = root / 'journal'; repo.mkdir()
            self.assertFalse(primary.enabled(repo, 'demo'))
            flag = root / 'local/agpk-experiments/primary-w4.json'; flag.parent.mkdir(parents=True)
            flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'verified-primary-w4'}), encoding='utf8')
            self.assertTrue(primary.enabled(repo, 'demo'))
            self.assertFalse(primary.enabled(repo, 'other'))
            flag.write_text(json.dumps({'version': True, 'project': 'demo', 'mode': 'verified-primary-w4'}))
            self.assertFalse(primary.enabled(repo, 'demo'))

    def test_primary_route_never_requires_experimental_edit_flag(self):
        import experimental_session_router
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); source = root / 'source' / 'journal'; session = root / 'session' / 'journal'
            source.mkdir(parents=True); session.mkdir(parents=True)
            for folder in (source.parent, session.parent):
                f = folder / 'local/agpk-experiments/primary-w4.json'; f.parent.mkdir(parents=True)
                f.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'verified-primary-w4'}), encoding='utf8')
            (session.parent / 'intent.json').write_text(json.dumps({'session': 'session-a', 'project': 'demo',
                                                                    'source': str(source)}), encoding='utf8')
            route = {'journal': primary.supervisor._path(session)}
            with patch.object(experimental_session_router, 'resolve', return_value=route):
                self.assertEqual(primary._trusted_route(session, 'demo', 'session-a'), route)
                with self.assertRaisesRegex(ValueError, 'another chat'):
                    primary._trusted_route(session, 'demo', 'session-b')

    def test_task_session_and_plan_cannot_be_substituted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); repo = root / 'journal'; repo.mkdir()
            folder = root / 'local/agpk-experiments'; folder.mkdir(parents=True)
            (folder / 'primary-w4.json').write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'verified-primary-w4'}), encoding='utf8')
            context = {'session': 'session-a', 'product': 'counter', 'checkout': str(root / 'product'),
                       'task_id': 'plan', 'task_text': 'task', 'source': {'quote': 'quote'}}
            decision = {'decisionId': 1, 'taskBinding': {}}
            primary.remember(repo, 'demo', context, decision)
            self.assertEqual(primary.task(repo, 'demo', 'session-a', 'counter', context['checkout'], 'plan')['decisionId'], 1)
            for session, product, plan in [('session-b', 'counter', 'plan'), ('session-a', 'other', 'plan'),
                                           ('session-a', 'counter', 'other')]:
                with self.assertRaisesRegex(ValueError, 'different session'):
                    primary.task(repo, 'demo', session, product, context['checkout'], plan)


if __name__ == '__main__':
    unittest.main()

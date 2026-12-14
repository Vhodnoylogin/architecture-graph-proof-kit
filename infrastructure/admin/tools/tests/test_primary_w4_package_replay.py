"""A package upgrade can replay the same selected plan only from unchanged inputs and native proofs."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import primary_model_plan as primary
import primary_w4_package_replay as replay
import package_runtime as packages


class PackageReplayTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.patch_environment = patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')})
        self.patch_environment.start()
        self.addCleanup(self.patch_environment.stop)
        self.scope = 'projects/demo/knowledge/contract.json'
        self.tool = 'infrastructure/deploy/tools/product_plan.py'
        self.context = {'session': 'chat-a', 'checkout': str(self.root / 'product'), 'product': 'product',
                        'plan_id': 'plan', 'sessions': self.root / 'history', 'source': {}, 'task_id': 'plan',
                        'task_text': 'test task'}
        self.original = {
            'id': 'plan', 'product': 'product', 'productCommit': 'b' * 40, 'planSha256': 'd' * 64,
            'journalCommit': 'a' * 40, 'doltRevision': '1' * 32, 'impactSha256': '1' * 64,
            'inputs': {'files': {self.scope: 'c' * 64, self.tool: 'e' * 64},
                       'decisions': {'id': 7}, 'experimentalSplit': {'task': {'decision': 'accepted'},
                       'authorityEvidence': {'binding': 'same'}, 'technicalCommit': 'a' * 40,
                       'userHistory': {'hash': 'old'}, 'promptGeneration': {'turn': 'old'}}}}
        self.current = deepcopy(self.original)
        self.current['journalCommit'] = 'f' * 40
        self.current['inputs']['files'][self.tool] = 'f' * 64
        self.current['inputs']['files'][replay.COMPOSITION] = '3' * 64
        self.current['inputs']['experimentalSplit'].update(technicalCommit='f' * 40, userHistory={'hash': 'current'},
                                                          promptGeneration={'turn': 'current'})
        self.proof = {'checks': [{'candidate': {'status': 'covers'}, 'negative': {'status': 'weaker'}}],
                      'architecture': {'axioms': {'negative': []}, 'leanExecutableSha256': '1' * 64},
                      'testProofs': {'t': {'sha': 'proved'}}}
        self.receipt = {**deepcopy(self.original), **self.proof}
        self.digest = 'c' * 64
        self.plan = {'id': 'plan'}

    def basis(self):
        return replay.basis(self.repo, 'demo', self.plan, self.receipt, self.original, self.current, self.context,
                            self.digest)

    def test_transport_is_separate_from_w4_scope_and_cannot_change_required_checks(self):
        from importlib import import_module
        from unittest.mock import Mock

        cli = import_module('dependency-graph')
        gate = Mock()
        gate.Checkout.return_value.head.return_value = self.receipt['productCommit']
        gate.Checkout.return_value.branch.return_value = 'refs/heads/dev'
        gate.require_binding.return_value = {'product': 'product', 'developmentBranches': ['develop']}
        raw = json.dumps(self.receipt).encode()
        digest = sha256(raw).hexdigest()
        saved = self.repo / 'projects/demo/knowledge/product-plans/plan.receipt.json'
        saved.parent.mkdir(parents=True)
        saved.write_bytes(raw)
        ref = {'sha256': self.receipt['planSha256'], 'receiptSha256': digest}
        gate.plan_reference.return_value = ref
        gate.selected_documents.return_value = (self.plan, self.receipt)
        gate.read_selector.return_value = {'plan': ref}
        old = {'workflow': 4, 'requiredChecks': ['test']}
        current = {**old, 'developmentBranches': ['develop']}

        def selection():
            gate.policy_at.side_effect = [{'product': old}, {'product': current}]
            return replay._selection(self.repo, 'demo', self.plan, self.receipt,
                                     self.context, 'f' * 40, digest)

        with (patch.object(cli, 'git', return_value=Mock(returncode=0)),
              patch.object(cli, 'blob', return_value=raw),
              patch('product_bootstrap._gate_for', return_value=gate)):
            selected = selection()
            self.assertEqual(selected['policy'], old)
            self.assertEqual(selected['binding'], {'product': 'product'})
            current['requiredChecks'] = ['test', 'review']
            with self.assertRaisesRegex(ValueError, 'policy changed'):
                selection()

    def test_non_verifier_changes_never_reach_package_or_solver(self):
        for mutate in (lambda s: s['inputs']['files'].update({self.scope: '4' * 64}),
                       lambda s: s['inputs']['files'].pop(self.scope), lambda s: s.update(productCommit='4' * 40),
                       lambda s: s.update(planSha256='4' * 64), lambda s: s.update(impactSha256='4' * 64),
                       lambda s: s['inputs'].update(decisions={'id': 8}),
                       lambda s: s['inputs']['experimentalSplit'].update(task={}),
                       lambda s: s['inputs']['experimentalSplit'].update(authorityEvidence={'binding': 'changed'})):
            original = deepcopy(self.current)
            mutate(self.current)
            with self.assertRaisesRegex(ValueError, 'non-verifier'):
                self.basis()
            self.current = original

    def package(self, name, content, revision):
        from zipfile import ZipFile
        files = {path: {'sha256': sha256(raw).hexdigest(), 'executable': False} for path, raw in content.items()}
        meta = {'version': 1, 'kind': 'architecture', 'sourceCommit': revision}
        with ZipFile(self.root / name, 'w') as archive:
            archive.writestr(packages.MANIFEST, json.dumps({**meta, 'files': files}))
            for path, raw in content.items():
                archive.writestr(path, raw)
        digest = sha256((self.root / name).read_bytes()).hexdigest()
        (self.root / name).rename(self.root / (digest + '.zip'))
        return {**meta, 'sha256': digest}

    def test_original_and_current_fingerprints_must_come_from_real_pinned_archives(self):
        old = self.package('first', {self.tool: b'old'}, 'a' * 40)
        new = self.package('next', {self.tool: b'new', replay.COMPOSITION: b'compose'}, 'f' * 40)
        before = self.original['inputs']['files']
        after = self.current['inputs']['files']
        before[self.tool] = sha256(b'old').hexdigest()
        after.update({self.tool: sha256(b'new').hexdigest(), replay.COMPOSITION: sha256(b'compose').hexdigest()})
        with patch.object(packages, 'state_release_dir', return_value=(self.root, {})), \
             patch.object(packages, 'package_pins', side_effect=lambda r, c, p: [old if c == 'a' * 40 else new]), \
             patch.object(replay, '_runtime'), patch.object(replay, '_selection', return_value={'branch': 'main'}):
            binding = self.basis()
            self.assertEqual(binding['currentPackage'], new)
            self.assertEqual(binding['originalVerifiers'], {self.tool: sha256(b'old').hexdigest()})
            for table, name in ((before, self.tool), (after, self.tool), (after, replay.COMPOSITION)):
                keep = table[name]
                table[name] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'immutable'):
                    self.basis()
                table[name] = keep
            after.pop(replay.COMPOSITION)
            with self.assertRaisesRegex(ValueError, 'composition verifier set'):
                self.basis()

    def test_executing_other_package_cannot_issue_or_consume_replay(self):
        with patch.object(packages, 'verify_projection', return_value={}), \
             patch.object(packages, 'read_pin', return_value={'sha256': 'other'}):
            with self.assertRaisesRegex(ValueError, 'executing and selected'):
                replay._runtime(self.repo, 'demo', [{'sha256': 'expected'}])

    def test_proof_must_rerun_and_all_results_and_frozen_inputs_must_match(self):
        prepared = (self.current, ['SMT'], ['Lean model', 'terms'], {'sha256': '1' * 64}, ['declared test'])
        def run(previous=None):
            return replay.rerun(self.repo, 'demo', self.plan, self.receipt, self.original, prepared, self.context,
                                self.digest, previous)
        with patch.object(replay, 'basis', return_value={'pins': 'both'}) as bind, \
             patch.object(replay.split, 'verify_saved_for_gate') as old, \
             patch.object(replay.product_plan, 'prove_prepared', return_value={**self.current, **self.proof}) as proof, \
             patch.object(replay.split, 'prepare', return_value=deepcopy(prepared)) as collect:
            self.assertEqual(run(), {'pins': 'both'})
            self.assertEqual(bind.call_count, 2)
            old.assert_called_once()
            proof.assert_called_once_with(self.repo, 'demo', prepared)
            collect.assert_called_once()
            self.assertEqual(run({'packageReplay': {'pins': 'both'}}), {'pins': 'both'})
            proof.assert_called_once()
            with patch.dict(prepared[3], {'sha256': '2' * 64}), self.assertRaisesRegex(ValueError, 'Lean binding'):
                run({'packageReplay': {'pins': 'both'}})
            for name in self.proof:
                proof.return_value = {**self.proof, name: {}}
                with self.assertRaisesRegex(ValueError, 'differs from the original result'):
                    run()
            proof.return_value = self.proof
            collect.return_value[0]['impactSha256'] = '5' * 64
            with self.assertRaisesRegex(ValueError, 'changed during package replay'):
                run()

    def test_copied_local_json_has_no_authority_and_host_record_is_scoped(self):
        value = {'version': 2, 'assessment': 'coordinator-same-task', 'formalProofRerun': True,
                 'planId': 'plan', 'product': 'product', 'receiptSha256': self.digest, 'session': 'chat-a',
                 'checkout': self.context['checkout'], 'implementationCommit': None,
                 'packageReplay': {'currentPackage': {'sha256': 'f' * 64}}}
        receipt = {**self.receipt, 'inputs': {'primaryModel': {'version': 1}}}
        path = primary._rebind_path(self.repo)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(value), encoding='utf8')
        with patch.object(packages, 'read_pin', return_value={'sha256': 'f' * 64}), \
             self.assertRaisesRegex(ValueError, 'reassessment record is invalid'):
            primary._assessed(self.repo, 'demo', receipt, self.context, self.digest)
        def publish(document, previous=None):
            replay.publish(self.repo, 'demo', receipt, self.context, document, previous)
        with patch.object(replay.context_delivery, 'require_confirmed'), \
             patch.object(packages, 'read_pin', return_value={'sha256': 'f' * 64}) as pin:
            with self.assertRaisesRegex(ValueError, 'approved W4 selection'):
                publish(value)
            target = replay._key(self.repo, 'demo', receipt, self.context, self.digest)[0]
            with replay.supervisor.database() as db:
                replay.supervisor._record(db, target, 'coordinator', 'plan', 'passed', receipt['productCommit'],
                                          self.digest, None, session_id=self.context['session'])
            publish(value)
            with self.assertRaisesRegex(ValueError, 'newer verifier reassessment'):
                publish(value)
            path.write_text('{"version": 2, "implementationCommit": "forged"}', encoding='utf8')
            self.assertEqual(primary._assessed(self.repo, 'demo', receipt, self.context, self.digest), value)
            self.assertIsNone(replay.observed(self.repo, 'demo', receipt, {**self.context, 'session': 'other'}, self.digest))
            self.assertIsNone(replay.observed(self.repo, 'demo', receipt, self.context, 'd' * 64))
            pin.return_value = {'sha256': 'b' * 64}
            self.assertIsNone(replay.observed(self.repo, 'demo', receipt, self.context, self.digest))
            pin.return_value = {'sha256': 'f' * 64}
            self.assertEqual(replay.observed(self.repo, 'demo', receipt, self.context, self.digest), value)
            sealed = {**value, 'implementationCommit': '9' * 40}
            publish(sealed, previous=value)
            with self.assertRaisesRegex(ValueError, 'different implementation'):
                primary._assessed(self.repo, 'demo', receipt, self.context, self.digest, commit='8' * 40)
            self.assertEqual(primary._assessed(self.repo, 'demo', receipt, self.context, self.digest,
                                               commit='9' * 40), sealed)

    def test_sealed_implementation_rejects_missing_host_evidence_after_upgrade(self):
        old = self.package('old', {self.tool: b'old'}, 'a' * 40)
        equal = self.package('equal', {self.tool: b'old'}, 'b' * 40)
        new = self.package('new', {self.tool: b'changed'}, 'f' * 40)
        self.receipt['inputs']['files'][self.tool] = sha256(b'old').hexdigest()
        with patch.object(packages, 'state_release_dir', return_value=(self.root, {})), \
             patch.object(packages, 'read_pin') as pin:
            for current in (old, equal):
                pin.side_effect = [old, current]
                replay.require_sealed_witness(self.repo, 'demo', self.receipt, {'version': 1})
            for prior in ({}, {'version': 1, 'formalProofRerun': True}):
                pin.side_effect = [old, new]
                with self.assertRaisesRegex(ValueError, 'no host-verified W4 replay'):
                    replay.require_sealed_witness(self.repo, 'demo', self.receipt, prior)


if __name__ == '__main__':
    unittest.main()

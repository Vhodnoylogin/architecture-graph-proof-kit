"""Synthetic typed handoff obligation, no production admission or real authority."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import origin_handoff_contract as contract


class OriginHandoffContractTest(unittest.TestCase):
    def setUp(self):
        self.target = contract.Target('C:/fixture/journal','demo','counter','C:/fixture/product','1'*40,'2'*64)
        self.descriptor = {'version':1,'provenance':'primary-model-technical-plan','taskSha256':'3'*64,
            'ownerBaselineCommit':'4'*40,'planSha256':'5'*64,
            'target':{'repo':self.target.repo,'project':self.target.project,'product':self.target.product,
                      'checkout':self.target.checkout,'revision':self.target.revision,'sessionSha256':self.target.session_sha256},
            'executor':'synthetic-origin-a','mode':'reversible',
            'writes':[{'path':'C:/fixture/install/file.bin','beforeSha256':'6'*64,'afterSha256':'7'*64}]}
        obligation=sha256((REPO/'infrastructure/deploy/tools/origin_handoff_obligation.json').read_bytes()).hexdigest()
        self.context=contract.CheckedContext(self.target,'3'*64,'4'*40,'5'*64,'8'*64,
            sha256(contract.canonical(self.descriptor)).hexdigest(),obligation,(),(),('synthetic-origin-a',),True,True,True)

    def check_changed(self, **updates):
        value={**self.descriptor,**updates}
        checked=replace(self.context,descriptor_sha256=sha256(contract.canonical(value)).hexdigest())
        return contract.validate(value,checked)

    def test_high_level_task_can_cover_model_supplied_technical_paths(self):
        result=contract.validate(self.descriptor,self.context)
        self.assertEqual(result['status'],'technical-scope-matches')
        self.assertEqual(result['provenance'],'primary-model-technical-plan')
        self.assertNotIn('ownerApproval',result)

    def test_unverified_receipt_scope_and_obligation_never_admit(self):
        for bad in (replace(self.context,receipt_replayed=False),
                    replace(self.context,semantic_obligation_replayed=False),
                    replace(self.context,task_scope_reviewed=False),
                    replace(self.context,obligation_sha256='0'*64),
                    replace(self.context,descriptor_sha256='0'*64)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):contract.validate(self.descriptor,bad)

    def test_task_baseline_session_and_plan_cannot_be_reassigned(self):
        for field,value in [('taskSha256','a'*64),('ownerBaselineCommit','b'*40),('planSha256','c'*64),
                            ('target',{**self.descriptor['target'],'sessionSha256':'d'*64}),
                            ('target',{**self.descriptor['target'],'checkout':'C:/other'})]:
            with self.subTest(field=field),self.assertRaises(ValueError):self.check_changed(**{field:value})

    def test_forbidden_mode_executor_and_nested_owner_path_are_rejected(self):
        for changes in ({'mode':'irreversible'},{'executor':'cmd /c arbitrary'},
                        {'provenance':'owner-approved'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.check_changed(**changes)
        constrained=replace(self.context,forbidden_paths=('c:/FIXTURE/install',))
        with self.assertRaises(ValueError):contract.validate(self.descriptor,constrained)
        constrained=replace(self.context,forbidden_modes=('reversible',))
        with self.assertRaises(ValueError):contract.validate(self.descriptor,constrained)

    def test_undeclared_or_ambiguous_write_is_rejected(self):
        for writes in ([],[self.descriptor['writes'][0]]*2,
                       [self.descriptor['writes'][0],{**self.descriptor['writes'][0],'path':'c:/FIXTURE/INSTALL/FILE.BIN'}],
                       [{'path':'relative/file','beforeSha256':'6'*64,'afterSha256':'7'*64}],
                       [{'path':'C:/fixture/file','beforeSha256':'bad','afterSha256':'7'*64}]):
            with self.subTest(writes=writes),self.assertRaises(ValueError):self.check_changed(writes=writes)


if __name__ == '__main__':
    unittest.main()

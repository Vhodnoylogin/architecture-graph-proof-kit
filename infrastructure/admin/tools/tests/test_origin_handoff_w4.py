"""Synthetic structural tests for the read-only standard-W4 origin bridge."""
from hashlib import sha256
import json
from pathlib import Path
import io,sys,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch

REPO=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(REPO/'infrastructure/deploy/tools'))
import origin_handoff_w4 as w4
import origin_handoff_ipc as ipc

class W4OriginBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.repo=Path(self.tmp.name).resolve()
        folder=self.repo/'projects/demo/knowledge';folder.mkdir(parents=True)
        self.spec=json.loads((REPO/'infrastructure/deploy/tools/origin_handoff_obligation.json').read_bytes())
        self.contract=folder/'origin-contract.json';self.desc=folder/'origin-descriptor.json'
        self.contract.write_text(json.dumps({'version':1,'requirement':'fixture','obligation':self.spec['id'],
            'observable':'Synthetic obligation',**{k:self.spec[k] for k in ('assumptions','approved','witness')}}),encoding='utf8')
        self.desc.write_text(json.dumps({'version':1,'mode':'reversible'}),encoding='utf8')
        self.candidate=folder/'origin-candidate.smt2';self.candidate.write_text(self.spec['candidate'],encoding='utf8')
        self.negative=folder/'origin-negative.smt2';self.negative.write_text(self.spec['negativeCandidate'],encoding='utf8')
        self.plan={'version':4,'models':[{'obligation':self.spec['id'],'contract':'knowledge/origin-contract.json',
            'candidate':'knowledge/origin-candidate.smt2','negative':'knowledge/origin-negative.smt2',
            'evidence':['knowledge/origin-descriptor.json']}]}
        checks=lambda weakness:{k:{'status':v} for k,v in {'domain':'sat','witness':'sat','sensitivity':'sat','weakness':weakness}.items()}
        inputs={k:sha256(self.spec[k].encode('utf8')).hexdigest() for k in ('approved','assumptions','witness')}
        tools={name:sha256(name.encode()).hexdigest() for name in ('contract_correspondence.py','formal-requirements.txt',
               'formal_runtime.py','formal_solver.py','optional_runtime.py')}
        self.receipt={'inputs':{'files':{'projects/demo/knowledge/origin-contract.json':sha256(self.contract.read_bytes()).hexdigest(),
             'projects/demo/knowledge/origin-descriptor.json':sha256(self.desc.read_bytes()).hexdigest(),
             'projects/demo/knowledge/origin-candidate.smt2':sha256(self.candidate.read_bytes()).hexdigest(),
             'projects/demo/knowledge/origin-negative.smt2':sha256(self.negative.read_bytes()).hexdigest(),
             **{'infrastructure/deploy/tools/'+key:value for key,value in tools.items()}}},
             'checks':[{'obligation':self.spec['id'],
                       'candidate':{'status':'covers','inputs':{**inputs,'candidate':sha256(self.candidate.read_bytes()).hexdigest()},'checks':checks('unsat'),'tools':tools},
                       'negative':{'status':'weaker','inputs':{**inputs,'candidate':sha256(self.negative.read_bytes()).hexdigest()},'checks':checks('sat'),'tools':tools}}]}
    def check(self):return w4.check_model_inputs(self.repo,'demo',self.plan,self.receipt,'knowledge/origin-descriptor.json')
    def test_positive_is_only_structural_fixture(self):
        value,digest=self.check();self.assertEqual(value['mode'],'reversible');self.assertEqual(digest,sha256(self.desc.read_bytes()).hexdigest())
        self.plan['version']=2
        self.assertEqual(self.check()[0]['mode'],'reversible')
    def test_receipt_pins_and_model_membership_are_required(self):
        self.desc.write_text('{"changed":true}',encoding='utf8')
        with self.assertRaises(ValueError):self.check()
    def test_owner_contract_must_match_pinned_semantics_even_if_receipt_hash_is_updated(self):
        data=json.loads(self.contract.read_bytes());data['approved']='true';self.contract.write_text(json.dumps(data),encoding='utf8')
        self.receipt['inputs']['files']['projects/demo/knowledge/origin-contract.json']=sha256(self.contract.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):self.check()
    def test_changed_candidate_or_verifier_cannot_reuse_a_proof(self):
        self.candidate.write_text('(and true)',encoding='utf8')
        self.receipt['inputs']['files']['projects/demo/knowledge/origin-candidate.smt2']=sha256(self.candidate.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):self.check()
        self.candidate.write_text(self.spec['candidate'],encoding='utf8')
        self.receipt['inputs']['files']['projects/demo/knowledge/origin-candidate.smt2']=sha256(self.candidate.read_bytes()).hexdigest()
        self.receipt['inputs']['files']['infrastructure/deploy/tools/formal_solver.py']='0'*64
        with self.assertRaises(ValueError):self.check()

    def test_missing_descriptor_and_negative_control_fail(self):
        self.plan['models'][0]['evidence']=[]
        with self.assertRaises(ValueError):self.check()
        self.plan['models'][0]['evidence']=['knowledge/origin-descriptor.json']
        self.receipt['checks'][0]['negative']['checks']['weakness']['status']='unsat'
        with self.assertRaises(ValueError):self.check()
    def test_session_gate_and_selector_are_rechecked_before_return(self):
        selector={'plan':{'sha256':'a'*64,'receiptSha256':'b'*64}}
        gate=SimpleNamespace(Checkout=lambda path:object(),require_binding=lambda *args:{},
            read_selector=lambda *args:selector,selected_documents=lambda *args:(self.plan,self.receipt))
        target={'id':'target-a','repo':w4.supervisor._path(self.repo),'project':'demo',
                'checkout':str(self.repo),'product':'counter'}
        db=SimpleNamespace(execute=lambda *args:SimpleNamespace(fetchone=lambda: (1,)))
        from contextlib import nullcontext
        with patch.object(w4.supervisor,'database',return_value=nullcontext(db)), \
             patch.object(w4.supervisor,'import_module',return_value=gate), \
             patch.object(w4.supervisor,'plan_admission',return_value='') as admitted:
            result=w4.verify_standard_w4(self.repo,'demo',target,'synthetic-thread','knowledge/origin-descriptor.json')
        self.assertEqual(result['taskScope'],'unverified')
        self.assertEqual(admitted.call_count,1)
        with patch.object(w4.supervisor,'database',return_value=nullcontext(db)), \
             patch.object(w4.supervisor,'import_module',return_value=gate), \
             patch.object(w4.supervisor,'plan_admission',return_value='foreign session has no plan'):
            with self.assertRaisesRegex(ValueError,'foreign session'):
                w4.verify_standard_w4(self.repo,'demo',target,'other-thread','knowledge/origin-descriptor.json')
        states=iter([selector,{'plan':{'sha256':'c'*64,'receiptSha256':'d'*64}}])
        gate.read_selector=lambda *args:next(states)
        with patch.object(w4.supervisor,'database',return_value=nullcontext(db)), \
             patch.object(w4.supervisor,'import_module',return_value=gate), \
             patch.object(w4.supervisor,'plan_admission',return_value=''):
            with self.assertRaisesRegex(ValueError,'changed during'):
                w4.verify_standard_w4(self.repo,'demo',target,'synthetic-thread','knowledge/origin-descriptor.json')

    def test_fixed_ipc_detects_changed_receipt_and_rejects_other_targets(self):
        target={'id':'target-a','repo':w4.supervisor._path(self.repo),'project':'demo',
                'product':'counter','checkout':str(self.repo)}
        init={'repo':str(self.repo),'project':'demo','targetId':'target-a',
              'session':'synthetic-thread','descriptor':'knowledge/origin-descriptor.json',
              'planSha256':'a'*64,'receiptSha256':'b'*64,'descriptorSha256':'c'*64}
        first={'planSha256':'a'*64,'receiptSha256':'b'*64,'descriptorSha256':'c'*64,'taskScope':'unverified'}
        second={**first,'receiptSha256':'d'*64}
        lines='\n'.join(map(json.dumps,[init,{'op':'verify'},{'op':'verify'},{'op':'shell','cmd':'bad'}]))+'\n'
        output=io.StringIO()
        with patch.object(ipc.supervisor,'protected_targets',return_value=[target]), \
             patch.object(ipc.w4,'verify_standard_w4',side_effect=[first,second]):
            self.assertEqual(ipc.serve(io.StringIO(lines),output),0)
        results=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(results[0]['status'],'evidence-current')
        self.assertEqual(results[0]['taskScope'],'unverified')
        self.assertEqual([x['status'] for x in results[1:]],['unknown','unknown'])
        init['targetId']='foreign'
        output=io.StringIO()
        with patch.object(ipc.supervisor,'protected_targets',return_value=[target]):
            self.assertEqual(ipc.serve(io.StringIO(json.dumps(init)+'\n'),output),1)
        self.assertEqual(json.loads(output.getvalue())['status'],'unknown')

    def test_wrong_w4_or_indirect_input_fails(self):
        self.plan['version']=3
        with self.assertRaises(ValueError):self.check()
        self.plan['version']=4
        with self.assertRaises(ValueError):w4.check_model_inputs(self.repo,'demo',self.plan,self.receipt,'../foreign.json')

if __name__=='__main__':unittest.main()

"""Disposable installed-package exercise. Requires local Dolt, Lean and pinned Z3 Python."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'infrastructure/admin/tools'),str(ROOT/'infrastructure/deploy/tools')]
from package_selftest import Fixture,build_release,project_files,TOOLS
from product_workflow_selftest import seed,ACCEPTANCE,write,GATE,write_json
from workspace_layout import Layout,digest
import federated_graph


def check(name,condition,detail=None):
    if not condition:
        raise AssertionError((name,detail))
    print('PASS',name,flush=True)


def exercise(root,args):
    fixture=Fixture(root,args.dolt.resolve(),args.z3.resolve(),args.lean.resolve())
    pin=build_release(ROOT,fixture.git(ROOT,'rev-parse','HEAD'),root/'release')
    launcher=root/'launcher'
    launcher.mkdir()
    project_files(launcher,[pin],root/'release',install=True)
    write_json(root/'architecture.json',pin)
    repo=fixture.create_packaged(launcher,root/'release',pin,project='demo')
    scope=repo/'projects/demo'
    product=repo.parent/'Code'
    product.mkdir()
    base,decision,_,architecture=seed(fixture,repo,product,scope)
    reader=repo.parent/'Reader'
    reader.mkdir()
    fixture.git(reader,'init','-b','develop')
    fixture.git(reader,'remote','add','origin','https://example.invalid/acceptance/counter-reader')
    fixture.git(reader,'commit','--allow-empty','-m','reader')
    write_json(scope/'knowledge/product-controls.json',dict(version=1,products={
        'counter':dict(workflow=4,requiredChecks=['test']),
        'counter-reader':dict(workflow=2,requiredChecks=['test'])}))
    write_json(scope/'index/graph-sources.json',federated_graph.manifest_template('demo',[
        ('counter','fragments',base),('counter-reader','fragments',fixture.git(reader,'rev-parse','HEAD'))]))
    if os.environ.get('AGPK_INTAKE_TEST'):
        write_json(scope/'knowledge/product-defaults.json',dict(workflow=4))
    fixture.python(repo,TOOLS/'save.py','--local-only','Select workflows')
    if os.environ.get('AGPK_TEST_SIGNED_COUNTER')=='1':
        from product_baselines_check import single
        os.environ.update(fixture.env)
        single(root,repo)
    fixture.python(repo,GATE,'install','counter','--product-checkout',product)
    env=dict(fixture.env,AI_TOOL_RUNTIME_CONFIG=str(repo.parent/'local/z3.json'),CODEX_THREAD_ID='one')
    os.environ.update(env)
    manifest=dict(project='demo',version=1,products=['counter','counter-reader'],cacheBytes=0,
        paths={'journal':repo.name,'counter':'Code','counter-reader':'Reader','tmp':'Run/temp','state':'Run/state',
               'cache':'Run/cache','recovery':'Run/recovery','graph':'Run/view','tools':'Tools'})
    machine=dict(root=str(repo.parent),version=1,checks={},entrypoints=['client'],
        sharedGit=[fixture.git(repo,'rev-parse','--path-format=absolute',option).replace('/',os.sep)
                   for option in ('--git-common-dir','--git-dir')])
    layout=Layout(manifest,machine)
    paths=layout.deploy()
    client=paths['tools']/'client'
    client.write_bytes(b'v1')
    machine['checks']['client']=dict(role='tools',file='client',sha256=digest(client))
    store=federated_graph.local_store(repo,'demo',paths['graph'])
    head=fixture.git(repo,'rev-parse','HEAD')
    gen=federated_graph.build(repo,'demo',head,{'counter':str(product),'counter-reader':str(reader)},store)['generation']
    store.switch(gen,None,repo)
    layout.activate(clients={'one':'counter','two':'counter-reader'})
    def command(op,data,session='one',task='alpha',apply=False):
        write_json(root/'request.json',data)
        return json.loads(fixture.python(repo,TOOLS/'workspace.py','--project','demo',op,'--session',session,
                         '--task',task,'--input',root/'request.json',*(['--apply'] if apply else []),env=env))
    if os.environ.get('AGPK_TEST_SIGNED_COUNTER')=='1':
        from product_baselines_check import installed
        installed(root,repo,command)
    def hook(event,session='one',**kw):
        packet=dict(hook_event_name=event,session_id=session,turn_id='turn',cwd=str(repo.parent),**kw)
        run=subprocess.run([sys.executable,repo/TOOLS/'hooks/cycle-client-hook.py','--journal',repo,
            '--project','demo','--client','codex'],cwd=repo.parent,env=env,capture_output=True,
            input=json.dumps(packet).encode(),check=True,timeout=120)
        return json.loads(run.stdout).get('hookSpecificOutput',{})
    def patch(name='Code/counter.py',session='one'):
        return hook('PreToolUse',session,tool_name='apply_patch',
                    tool_input=dict(patch='*** Begin Patch\n*** Update File: '+name+'\n@@\n-x\n+y\n*** End Patch'))
    if os.environ.get('AGPK_INTAKE_TEST'):
        import re
        new=repo.parent/'New'
        new.mkdir()
        fixture.git(new,'init','-b','develop')
        fixture.git(new,'remote','add','origin','https://example.invalid/acceptance/new')
        fixture.git(new,'commit','--allow-empty','-m','New project')
        env['CODEX_THREAD_ID']='new-chat'
        message=hook('UserPromptSubmit','new-chat',prompt='Develop the New application')['additionalContext']
        token=re.search(r'with request ([0-9a-f]{64})',message)
        check('prompt intake',token,message)
        spec=dict(product='new',title='New',intent='develop',request=token[1],objective='Develop New',checkout='New')
        result=command('enroll-product',spec,'new-chat','new-task',apply=True)
        check('new registration',result['status']=='registered' and result['planNeeded'] and not result['approval'],result)
        check('new W4 pending',result['readiness']['products']['new']['reason']=='requirements-missing',result)
        check('no implicit approval',patch('New/new.py','new-chat').get('permissionDecision')=='deny')
        return
    prompt=hook('UserPromptSubmit',prompt='internal refactor')
    note=prompt.get('additionalContext','')
    check('automatic graph and W4',base in note and 'Workflow 4' in note,note)
    check('diagnostic',not hook('PreToolUse',tool_name='Bash',tool_input=dict(command='git status')).get('permissionDecision'))
    check('before task',patch().get('permissionDecision')=='deny')
    state=command('start',dict(products=['counter'],objective='refactor',plan='draft'))
    check('workflow from journal',state['workflows'][0]['workflow']==4)
    assignment=dict(id='request',title='Refactor',origin='owner',steps=[
        dict(id='change',title='Preserve the contract',products=['counter'],checks={'proof':'Verify the model'})])
    write_json(root/'request.json',assignment)
    fixture.python(repo,TOOLS/'workspace.py','--project','demo','assignment','--session','one','--task','alpha',
                   '--input',root/'request.json','--apply',env=env)
    check('ordinary assignment denied',patch().get('permissionDecision')=='deny')
    def shell(command):
        return hook('PreToolUse',tool_name='Bash',tool_input=dict(command=command))
    check('shell draft denied',shell('Set-Content Code/counter.py draft').get('permissionDecision')=='deny')
    check('shell W2','permissionDecision' not in shell('Set-Content Reader/index.py draft'))
    check('test preparation','permissionDecision' not in patch('Code/tests/test_counter.py'))
    check('model preparation','permissionDecision' not in patch(repo.name+'/projects/demo/knowledge/model.json'))
    command('start',dict(products=['counter-reader'],objective='read'),'two','beta')
    check('parallel W2','permissionDecision' not in patch('Reader/index.py','two'))
    check('cross product',patch(session='two').get('permissionDecision')=='deny')
    candidate=write(scope/'knowledge/candidate.smt2','(>= y x)\n')
    write(scope/'knowledge/negative.smt2','(>= y x)\n')
    spec=dict(id='test-increment',locator=dict(path='tests/test_counter.py',symbol='test_increment'),
        functions=['increment-function'],target='increment-req',obligation='increment-obligation',
        efficacy=dict(cases=[dict(args=[0],expected=1,violating=0),dict(args=[5],expected=6,violating=5)]))
    plan=dict(version=4,id='increment',product='counter',summary='internal refactor',features=['counter-api'],
        decisions=[decision],requirements=['increment'],impact=dict(nodes=[],edges=[],removeEdges=[]),
        models=[dict(obligation='increment-obligation',contract='knowledge/counter-contract.json',
                     candidate='knowledge/candidate.smt2',negative='knowledge/negative.smt2',evidence=[])],
        productAcceptance=ACCEPTANCE,architecture=architecture,tests=[spec])
    write_json(scope/'knowledge/product-plans/increment.json',plan)
    request=dict(product='counter',plan='increment')
    # Simulate inventory only. Use native Git, Dolt, hook and solver execution.
    def simulated(stage):
        script = """
from pathlib import Path
import sys,json
sys.path.insert(0,'infrastructure/deploy/tools')
import workflow_entry as entry
from workspace_task import Task
from workspace_layout import active
from unittest.mock import patch
layout=active('demo')
task=Task(layout,'alpha','one')
absent=('absent',None)
stage=sys.argv[1]
tools={'lean':absent,'z3':absent}
if stage=='partial':
    tools['z3']=('available',None)
with patch.object(entry,'probe',return_value=tools):
    if stage=='resume':
        result=entry.validate(layout,task.load(),'counter',layout.paths['counter'],['counter.py'])
    else:
        result=entry.preflight(task,'counter','increment')
print(json.dumps(result))
"""
        return json.loads(fixture.checked(repo,sys.executable,'-c',script,stage,env=env))
    debt=simulated('missing')
    check('missing only',debt['status']=='unverified',debt)
    check('no false proof',not (scope/'knowledge/product-plans/increment.receipt.json').exists())
    for rel in [debt['debt'],'projects/demo/knowledge/product-plans/increment.json',
                'projects/demo/knowledge/candidate.smt2','projects/demo/knowledge/negative.smt2']:
        fixture.git(repo,'add','--',rel)
    fixture.git(repo,'commit','-m','Retain unresolved workflow obligations')
    check('portable debt',command('proof-debt',{},'two','beta')[0]['baseline']==base)
    check('unverified path',simulated('resume')=='unverified')
    check('other machine recheck',patch().get('permissionDecision')=='deny')
    partial=simulated('partial')
    check('partial counterexample',partial['tools']['z3']=='counterexample' and partial['status']=='prepare',partial)
    damaged=dict(env,AI_TOOL_RUNTIME_CONFIG=str(root/'broken.json'))
    write_json(root/'broken.json',dict(version=1,z3=dict(python=str(Path(sys.executable).resolve()))))
    write_json(root/'request.json',request)
    if subprocess.run([sys.executable,'-I','-c','import z3'],capture_output=True).returncode:
        failed=json.loads(fixture.python(repo,TOOLS/'workspace.py','--project','demo','preflight','--session','one',
                 '--task','alpha','--input',root/'request.json',env=damaged))
        check('installed interpreter without solver',failed['tools']=={'lean':'passed','z3':'broken'},failed)
    bad=command('preflight',request)
    check('counterexample',bad['tools']==dict(lean='passed',z3='counterexample'),bad)
    check('failed proof denied',patch().get('permissionDecision')=='deny')
    write(candidate,'(= y (+ x 1))\n')
    ok=command('preflight',request)
    check('real Lean and Z3',ok['status']=='model-checked',ok)
    response=patch()
    check('modeled edit','permissionDecision' not in response,response)
    check('different source',patch('Code/other.py').get('permissionDecision')=='deny')
    check('different session',patch(session='two').get('permissionDecision')=='deny')
    report=json.loads(fixture.python(repo,TOOLS/'architecture-supervisor.py','status','--journal',repo,'--project','demo',env=env))
    check('supervisor',any(e['step']=='plan' and e['outcome']=='passed' for p in report['products'] for e in p['events']),report)
    fixture.git(repo,'commit','--allow-empty','-m','Unrelated journal advancement')
    response=patch()
    check('unrelated journal advancement','permissionDecision' not in response,response)
    write(candidate,'(>= y x)\n')
    check('stale model',patch().get('permissionDecision')=='deny')
    write(candidate,'(= y (+ x 1))\n')
    write(product/'counter.py','import sys\n\ndef increment(value):\n    return value + 1\n\n'
          'if __name__ == "__main__":\n    print(increment(int(sys.argv[1])))\n')
    write(product/'tests/test_counter.py','from counter import increment\n\ndef test_increment():\n'
          '    observed = increment(0)\n    assert type(observed) is int and observed == 1\n'
          '    observed = increment(5)\n    assert type(observed) is int\n    assert observed == 6\n')
    fixture.git(product,'add','counter.py','tests/test_counter.py')
    develop=TOOLS/'product-development.py'
    def cli(script,*args):
        return json.loads(fixture.python(repo,script,*args,'--product-checkout',product,env=env))
    fragment=cli(develop,'graph')['sourceGraph']
    fixture.git(product,'add','--',fragment)
    tree=cli(GATE,'check-staged')['tree']
    fixture.git(product,'commit','-m','Implement proved counter')
    check('verified staged correspondence',fixture.git(product,'rev-parse','HEAD^{tree}')==tree)
    tests=cli(develop,'test','--product','counter','--verified-plan','increment','--test-id','test-increment',
              '--evidence','knowledge/product-evidence/test.json')
    check('exact implementation and negative controls',tests['status']=='passed',tests)
    hook('Stop')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('lean','dolt','z3'):
        parser.add_argument('--'+name,type=Path,required=True)
    opts=parser.parse_args()
    with TemporaryDirectory(prefix='wf-') as tmp:
        exercise(Path(tmp).resolve(),opts)

"""Disposable owner keys and real Git/Dolt deployments. No network."""
from workflow_entry_check import *
from product_workflow_selftest import DEPENDENCY,node,edge
import product_baselines as pb


def denied(label,fn):
    try:
        fn()
    except pb.ERRORS:
        return check(label,True)
    raise AssertionError(label)


def sign(root,review,key='owner'):
    path = Path(review['review'])
    subprocess.run(['ssh-keygen','-Y','sign','-f',str(root/key),'-n',pb.DOMAIN,str(path)],
                   capture_output=True,check=True)


def keys(root,repo):
    for key in ('owner','agent'):
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(root/key)],check=True)
    write(pb.signer(repo,'demo'),'project-owner '+(root/'owner.pub').read_text())


def single(root,repo):
    os.environ['AI_TOOL_RUNTIME_CONFIG']=str(repo.parent/'local/z3.json')
    keys(root,repo)
    report = pb.inspect(repo,'demo')
    check('runtime smoke',report['products']['counter']['status']=='ready',report)
    check('legacy',report['products']['counter']['source']=='legacy')
    import upgrade_rehearsal
    inputs=upgrade_rehearsal._inputs(repo.parent/'local','demo')
    check('rehersal copies enrollment',Path('product-authority/demo.json') in inputs and
          Path('product-authority/demo.products.allowed-signers') in inputs)


def installed(root,repo,command):
    request=command('owner-review',dict(products=['counter']))
    sign(root,request)
    result=command('owner-register',dict(review=request['token']),apply=True)
    check('single W4',result['readiness']['products']['counter']['source']=='signed-product' and
          result.get('generation'),result)
    check('installed readback',command('workflow-readiness',{})['status']=='ready')



def many(root,args):
    f=Fixture(root,args.dolt.resolve(),args.z3.resolve(),args.lean.resolve())
    pin=build_release(ROOT,f.git(ROOT,'rev-parse','HEAD'),root/'release')
    launcher=root/'launcher'
    launcher.mkdir()
    project_files(launcher,[pin],root/'release',install=True)
    write_json(root/'architecture.json',pin)
    repo=f.create_packaged(launcher,root/'release',pin,project='demo')
    scope=repo/'projects/demo'
    knowledge=scope/'knowledge'
    product=repo.parent/'Code'
    product.mkdir()
    seed(f,repo,product,scope)
    os.environ.update(f.env)
    os.environ['AI_TOOL_RUNTIME_CONFIG']=str(repo.parent/'local/z3.json')
    keys(root,repo)
    legacy=repo.parent/'local/product-authority/demo.json'
    old=legacy.read_bytes()
    model=(knowledge/'product-architecture/counter-model.json').read_text()
    req=json.loads((knowledge/'requirements.json').read_bytes())
    contract=(knowledge/'counter-contract.json').read_text()
    nodes,edges=[],[]
    formal=['counter','second','third','fourth']
    basic=['counter-reader',*['reader-'+str(i) for i in range(6)]]
    policy={p:dict(workflow=4 if p in formal else 2,requiredChecks=['test']) for p in formal+basic}
    for p in formal[1:]+basic[1:]:
        nodes.append(node(p,'product',title=p,repository='https://example.invalid/acceptance/'+p))
        if p not in formal:
            continue
        feat=p+'-api'
        nodes.append(node(feat,'feature',title=feat,state='implemented'))
        edges.append(edge('belongs-to',feat,p))
        if p=='second':
            edges.append(edge('specifies','increment-requirement',feat))
            write(knowledge/('product-architecture/'+p+'.json'),model.replace('"counter"','"second"'))
            continue
        ob=p+'-obligation'
        nodes.extend([node(p+'-req','requirement',entry=p),node(p+'-contract','contract',title=p,
                      path='knowledge/'+p+'.json'),node(ob,'obligation',entry=ob)])
        edges.extend([edge('specifies',p+'-req',feat),edge('defines',p+'-req',p+'-contract'),
                      edge('checked-by',p+'-contract',ob)])
        req['entries'].extend([dict(id=p,kind='requirement',document='knowledge/'+p+'.md'),
                               dict(id=ob,kind='obligation',document='knowledge/'+p+'.md',dependsOn=[p])])
        write(knowledge/(p+'.md'),'Increment '+p)
        write(knowledge/(p+'.json'),contract.replace('increment',p))
        write(knowledge/('product-architecture/'+p+'.json'),model.replace('"counter"','"'+p+'"')
              .replace('"increment"','"'+p+'"').replace('increment-obligation',ob))
    write_json(knowledge/'requirements.json',req)
    write_json(knowledge/'product-controls.json',dict(version=1,products=policy))
    f.python(repo,DEPENDENCY,'apply',write_json(root/'graph.json',dict(version=1,nodes=nodes,edges=edges)))
    def save():
        f.python(repo,TOOLS/'save.py','--local-only','Save isolated requirements')
    save()
    def status():
        return pb.inspect(repo,'demo')['products']
    def request(names):
        return pb.prepare(pb.current(repo,'demo'),names)
    def register(review):
        return pb.register(repo,'demo',review['token'])['readiness']['products']
    rows=status()
    check('11 products',len(rows)==11 and all(rows[p]['status']=='ready' for p in basic),rows)
    check('no legacy expansion',all(rows[p]['approval']!='approved' for p in formal[1:]),rows)
    check('original enrollment preserved',old==legacy.read_bytes())
    legacy.rename(root/'legacy')
    batch=request(formal)
    sign(root,batch,'agent')
    denied('agent signature',lambda:register(batch))
    Path(batch['signature']).rename(root/'invalid')
    sign(root,batch)
    draft=knowledge/'parallel-draft.md'
    write(draft,'staged')
    f.git(repo,'add',draft)
    write(draft,'working')
    from dolt_project import ProjectStore
    native=ProjectStore(repo,'demo').native
    f.python(repo,DEPENDENCY,'apply',write_json(root/'draft.json',dict(version=1,nodes=[
        node('later','product',title='Later',repository='https://example.invalid/acceptance/later')],edges=[])))
    before=native.retained_position()
    rows=register(batch)
    check('Dolt draft',before==native.retained_position())
    check('Git draft',draft.read_text()=='working' and f.git(repo,'show',':projects/demo/knowledge/parallel-draft.md')=='staged')
    check('one batch',all(rows[p]['commit']==batch['commit'] for p in formal),rows)
    first=request(['third'])
    second=request(['fourth'])
    sign(root,first)
    sign(root,second)
    f.git(repo,'restore','--staged','--',draft)
    write(knowledge/'third.md','Updated third')
    save()
    denied('stale concurrent signature',lambda:register(first))
    rows=register(second)
    check('only third stale',rows['third']['approval']=='approval-stale' and
          rows['counter']['commit']==batch['commit'] and rows['fourth']['commit']==second['commit'],rows)
    third=request(['third'])
    sign(root,third)
    rows=register(third)
    check('three distinct pins',len({rows[p]['commit'] for p in formal})==3,rows)
    write(knowledge/'counter-contract.json',contract.replace('CLI result','API result'))
    save()
    rows=status()
    check('two consumers',all(rows[p]['approval']=='dependencies-changed' for p in formal[:2])
          and all(rows[p]['approval']=='approved' for p in formal[2:]),rows)
    key=pb.signer(repo,'demo')
    key.rename(root/'trust')
    check('no trust after restore',status()['third']['approval']=='invalid')
    (root/'trust').rename(key)
    check('trusted readback',status()['third']['commit']==third['commit'])
    policy[basic[-1]]['workflow']=4
    write_json(knowledge/'product-controls.json',dict(version=1,products=policy))
    check('new product detected',status()['later']['status']=='prepare')
    save()
    rows=status()
    check('new and promoted pending',rows['later']['status']=='prepare' and
          rows[basic[-1]]['reason']=='requirements-missing',rows)
    check('historical batch',pb.Snapshot(repo,'demo',rows['fourth']['commit']).approved('third')['commit']==batch['commit'])
    from unittest.mock import patch
    with patch('workflow_entry.probe',return_value={'lean':('absent',None),'z3':('absent',None)}):
        check('unverified only',status()['third']['status']=='unverified-only')
    key.write_text('invalid')
    check('invalid enrollment',status()['third']['approval']=='invalid')
    check('clean journal',not f.git(repo,'status','--porcelain'))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('lean','dolt','z3'):
        parser.add_argument('--'+name,type=Path,required=True)
    with TemporaryDirectory(prefix='pb-') as tmp:
        many(Path(tmp).resolve(),parser.parse_args())

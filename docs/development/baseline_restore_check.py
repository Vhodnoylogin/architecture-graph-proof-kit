"""Cold recovery from a second root with a fresh host state and two Git releases."""
from product_baselines_check import Fixture, ROOT, TOOLS, build_release, project_files, write_json, seed
from product_baselines_check import keys, sign, pb, check
from pathlib import Path
import os
import json
from tempfile import TemporaryDirectory
import argparse


def exercise(root,args):
    f=Fixture(root,args.dolt.resolve(),args.z3.resolve(),args.lean.resolve())
    current=build_release(ROOT,f.git(ROOT,'rev-parse','HEAD'),root/'release')
    old=build_release(ROOT,f.git(ROOT,'rev-parse','1ddb462'),root/'release')
    launcher=root/'launcher'
    launcher.mkdir()
    project_files(launcher,[old],root/'release',install=True)
    write_json(root/'architecture.json',old)
    write_json(root/'next.json',current)
    repo=f.create_packaged(launcher,root/'release',old,project='demo')
    product=repo.parent/'Code'
    product.mkdir()
    seed(f,repo,product,repo/'projects/demo')
    os.environ.update(f.env)
    os.environ['AI_TOOL_RUNTIME_CONFIG']=str(repo.parent/'local/z3.json')
    keys(root,repo)
    source=pb.current(repo,'demo')
    output=root/'rehearsal'
    report=json.loads(f.python(ROOT,TOOLS/'upgrade_rehearsal.py','--repo',repo,'--project','demo',
        '--architecture',root/'next.json','--release-dir',root/'release','--output',output,env=dict(os.environ)))
    check('legacy upgrade and rollback',report['workflowReadiness']['products']['counter']['commit']==source.head,report)
    candidate=output/'candidate/journal'
    old_key=pb.signer(candidate,'demo')
    check('same public key',old_key.read_bytes()==pb.signer(repo,'demo').read_bytes())
    check('same Dolt',report['stages']['before']['checked']['dolt']==report['stages']['candidate']['checked']['dolt'])
    selected=pb.prepare(pb.current(candidate,'demo'),['counter'])
    sign(root,selected)
    registered=pb.register(candidate,'demo',selected['token'])
    check('signed transition',registered['approved']==selected['commit'])
    os.environ['AGPK_HOST_STATE']=str(root/'another-host')
    restored=root/'another'
    second=json.loads(f.python(ROOT,TOOLS/'upgrade_rehearsal.py','--repo',candidate,'--project','demo',
        '--architecture',root/'next.json','--release-dir',root/'release','--output',restored,'--relocate',env=dict(os.environ)))
    row=second['workflowReadiness']['products']['counter']
    check('signed cold restore',row['source']=='signed-product' and row['commit']==selected['commit'],row)
    check('source stays clean',not f.git(repo,'status','--porcelain'))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('lean','dolt','z3'):
        parser.add_argument('--'+name,type=Path,required=True)
    with TemporaryDirectory(prefix='cold-') as tmp:
        exercise(Path(tmp).resolve(),parser.parse_args())

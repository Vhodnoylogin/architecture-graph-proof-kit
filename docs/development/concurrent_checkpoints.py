"""Run nine concurrent local workspace sessions on an installed package."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier

p = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(p/'infrastructure/deploy/tools'),str(p/'infrastructure/admin/tools')]
from package_selftest import Fixture, TOOLS, write_json, build_release
from workspace_layout import digest, write
from local_execution import require_local_execution
from federated_graph_sources import SNAPSHOT, MANIFEST
import temporary_directory


def test(box,dolt,z3,with_drafts=False):
    fix=Fixture(box,dolt,z3)
    commit=fix.git(p,'rev-parse','HEAD')
    pin=build_release(p,commit,box/'releases')
    write_json(box/'architecture.json',pin)
    (box/'git.config').write_text('[core]\n\tlongpaths = true\n\tautocrlf = false\n')
    (box/'dolt-home').mkdir()
    fix.env.update(GIT_CONFIG_GLOBAL=str(box/'git.config'),DOLT_ROOT_PATH=str(box/'dolt-home'),PYTHONDONTWRITEBYTECODE='1')
    book=fix.create_packaged(p,box/'releases',pin,project='demo')
    return dict(run(box,book,fix,with_drafts),package=pin)


def run(box,book,fix,with_drafts):
    root=book.parent
    project=book/'projects/demo'
    products=['app'+str(i) for i in range(8)]
    entries=[]
    bindings={}
    for role in products:
        repo=root/role
        repo.mkdir()
        fix.git(repo,'init','-q','-b','develop')
        fix.git(repo,'remote','add','origin','https://example.org/demo/'+role)
        write(repo/SNAPSHOT,dict(version=1,product=role,nodes=[
            dict(id=role+'-feature',kind='feature',payload=dict(title='A',state='implemented'))],
            edges=[dict(source_id=role+'-feature',target_id=role,relation='belongs-to')]))
        fix.git(repo,'add','.')
        fix.git(repo,'commit','-qm','seed')
        entries.append(dict(id=role,mode='snapshot',commit=fix.git(repo,'rev-parse','HEAD')))
        bindings[role]=str(repo)
    write(box/'patch.json',dict(version=1,nodes=[dict(id=r,kind='product',payload=dict(title=r,repository='https://example.org/demo/'+r)) for r in products],edges=[]))
    fix.python(book,TOOLS/'dependency-graph.py','apply',box/'patch.json')
    write(project/MANIFEST,dict(project='demo',version=1,products=entries))
    write(project/'index/journal-graph.json',dict(project='demo',version=1,nodes=[dict(id='demo',kind='project',title='Demo',source=dict(path='AI.md',sha256=digest(project/'AI.md')))],edges=[]))
    write(root/'local/graph-bindings/demo.json',bindings)
    fix.python(book,TOOLS/'save.py','--local-only','Seed independent products')
    fix.python(book,TOOLS/'federated-graph.py','refresh')
    policy=dict(version=1,project='demo',products=products,cacheBytes=1024,paths=dict(journal=book.name,state='local/state',tmp='local/tmp',cache='local/cache',recovery='local/recovery',**{r:r for r in products}))
    machine=dict(version=1,root=str(root),entrypoints=['client'],checks=dict(client=dict(role='journal',file='architecture-lock.json',sha256=digest(book/'architecture-lock.json'))))
    machine['sharedGit']=[str(Path(fix.git(book,'rev-parse','--path-format=absolute',arg))) for arg in ('--git-common-dir','--absolute-git-dir')]
    write(box/'policy.json',policy)
    write(box/'binding.json',machine)
    def call(op,i=0,data=None,apply=False):
        args=['--manifest',box/'policy.json','--machine',box/'binding.json','--session','test-session-'+str(i),'--task','case-'+str(i)]
        if data is not None:
            path=box/(str(i)+'-'+op+'.json')
            write(path,data)
            args+=['--input',path]
        if apply:args+=['--apply']
        cp=subprocess.run([sys.executable,'-B',book/TOOLS/'workspace.py',*args,op],cwd=book,env=fix.env,capture_output=True,timeout=680)
        if cp.returncode:
            print(i,op,cp.returncode,cp.stderr[-750:],cp.stdout[-200:],flush=True)
            return None
        return json.loads(cp.stdout)
    assert call('deploy',apply=True)
    assert call('activate',apply=True)
    before=fix.git(book,'rev-parse','HEAD')
    pin=fix.pinned_dolt(book,'demo')
    code = """import sys,json
from pathlib import Path
sys.path.insert(0,'infrastructure/deploy/tools')
from chat_graph_result import record
from dolt_project import ProjectStore
native=ProjectStore(Path.cwd(),'demo').native
if len(sys.argv)==1 or sys.argv[1]=='stage':
 if len(sys.argv)>1:
  native._run('sql',script="CALL DOLT_ADD('dependency_nodes');")
 pos=native.retained_position()
 nodes,edges=native.graph_snapshot()
 old,prior=native.graph_snapshot(pos['base'])
 assert all(n in nodes for n in old) and all(e in edges for e in prior)
 print(json.dumps(dict(**pos,added=[n['id'] for n in nodes if n not in old],edges=[e for e in edges if e not in prior])))
else:
 print(json.dumps(record(Path.cwd(),'demo',['graph-result',sys.argv[1],sys.argv[2],'Unfinished '+sys.argv[1]],checkout=sys.argv[3])))
"""
    def db(*args):
        return json.loads(fix.checked(book,sys.executable,'-B','-c',code,*args))
    def pending(i):
        return db(products[i],entries[i]['commit'],bindings[products[i]])
    drafts,roots=[],None
    if with_drafts:
        with ThreadPoolExecutor(max_workers=3) as pool:
            drafts=list(pool.map(pending,range(3)))
        unstaged=db()
        roots=db('stage')
        ids={v['observation'] for v in drafts}
        assert len(ids)==3 and ids|{v['feature'] for v in drafts}==set(roots['added'])
        assert all(v['persistence']=='working' for v in drafts)
        for v in drafts:
            assert dict(source_id=v['observation'],target_id=v['feature'],relation='observed-on') in roots['edges']
        assert roots['base']==pin and roots['working']!=roots['staged']!=unstaged['staged']
        assert roots['working']==unstaged['working'] and roots['edges']
    barrier=Barrier(9)
    def worker(i):
        roles=products[i:i+1]
        task=call('start',i,dict(products=roles,objective='Read subject '+str(i)))
        barrier.wait(timeout=120)
        if task is None:return None
        out=call('end',i,dict(summary='Observation '+str(i),features={r:r+'-feature' for r in roles},files=[]),True)
        print('end',i,bool(out),flush=True)
        return out
    with ThreadPoolExecutor(max_workers=9) as pool:
        results=list(pool.map(worker,range(9)))
    if with_drafts:
        assert db()==roots
    assert all(results)
    commits=fix.git(book,'rev-list',before+'..HEAD').splitlines()
    assert len(commits)==9
    notes={}
    for commit in commits:
        paths=fix.git(book,'diff','--name-only',commit+'^',commit).splitlines()
        reports=[x for x in paths if '/task-results/' in x]
        assert len(reports)==1 and set(paths)-set(reports)<={'projects/demo/index/graph-sources.json','projects/demo/index/journal-graph.json'},paths
        note=json.loads(fix.git(book,'show',commit+':'+reports[0]))
        i=int(note['task'].split('-')[-1])
        assert i in range(9)
        assert results[i]['graph']['journal']==commit
        assert results[i]['results']['journal']=='@journal/'+Path(reports[0]).stem
        assert i not in notes and set(note['products'])==set(products[i:i+1]) and note['summary']=='Observation '+str(i)
        notes[i]=commit
    for i,r in enumerate(products):
        repo=root/r
        assert fix.git(repo,'rev-parse','HEAD^')==entries[i]['commit']
        value=json.loads(fix.python(book,TOOLS/'graph-chat.py','graph-context',r,results[i]['results']['journal'],env=dict(fix.env,CODEX_THREAD_ID='reader-'+r)))
        assert results[i]['results']['journal'] in value['journalLinks']
    assert fix.pinned_dolt(book,'demo')==pin==fix.dolt_head(root,'demo')
    leaf = results[8]['results']['journal']
    evidence = json.loads(fix.python(book,TOOLS/'graph-chat.py','graph-context',leaf,
                          env=dict(fix.env,CODEX_THREAD_ID='journal-reader')))
    assert evidence['product']==leaf and evidence['sourceStatus']=='verified'
    assert not fix.git(book,'status','--porcelain')
    print('verified',len(commits),pin,flush=True)
    return dict(journal=notes,results=results,pin=pin,drafts=drafts,roots=roots)



if __name__ == '__main__':
    require_local_execution()
    if not __debug__:
        raise RuntimeError('Keep fixture assertions enabled')
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('dolt', 'z3-python', 'scratch-root', 'result'):
        cli.add_argument('--'+name,type=Path,required=True)
    cli.add_argument("--drafts",action="store_true")
    args = cli.parse_args()
    destination = args.result.resolve()
    if destination.exists() or destination.is_relative_to(p):
        raise ValueError('Choose a fresh external result path')
    with temporary_directory.TemporaryDirectory(dir=str(args.scratch_root.resolve(strict=True)),prefix='nine-') as tmp:
        box=Path(tmp).resolve()
        data=test(box,args.dolt.resolve(strict=True),args.z3_python.resolve(strict=True),args.drafts)
    assert not box.exists()
    with destination.open('x',encoding='utf-8') as stream:
        json.dump(dict(data,removed=True),stream,indent=2)

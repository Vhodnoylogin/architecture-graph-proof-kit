"""Offline test with a real packaged journal and two products. Run with a new scratch path."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

source = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(source/'infrastructure/deploy/tools'))
import package_runtime as package
import dolt_runtime
from dolt_project import ProjectStore, mark
from workspace_layout import write, Layout, digest, git
from workspace_task import Task
from project_module import lay_journal
from federated_graph import build, local_store, manifest_template
from save_lock import SaveLock


def setup(root):
    binary = dolt_runtime.binary(root/'local')
    assert binary
    root.mkdir()
    os.environ.update(AGPK_HOST_STATE=str(root/'host'),GIT_ALLOW_PROTOCOL='file',
                      GIT_AUTHOR_NAME='Test',GIT_COMMITTER_NAME='Test',
                      GIT_AUTHOR_EMAIL='test@example.invalid',GIT_COMMITTER_EMAIL='test@example.invalid')
    target = dolt_runtime._release(root/'local')[2]
    target.parent.mkdir(parents=True)
    shutil.copyfile(binary,target)
    journal=root/'Journal'
    journal.mkdir()
    git(journal,'init','-q','-b','projects/demo')
    p=journal/'projects/demo'
    lay_journal(p,detached=True)
    mark(p,direct=True)
    (p/'AI.md').write_text('Demo')
    roles=['alpha','beta']
    bindings={}
    pins=[]
    nodes=[]
    for name in roles:
        repo=root/name
        repo.mkdir()
        git(repo,'init','-q','-b','develop')
        url='https://example.invalid/team/'+name+'.git'
        git(repo,'remote','add','origin',url)
        git(repo,'commit','--allow-empty','-qm','Base')
        pins.append((name,'fragments',git(repo,'rev-parse','HEAD')))
        bindings[name]=str(repo)
        nodes.append(dict(id=name,kind='product',payload=dict(title=name,repository=url)))
        nodes.append(dict(id='alpha-api',kind='feature',payload=dict(title='API',state='declared')))
    write(p/'index/graph-sources.json',manifest_template('demo',pins))
    write(p/'knowledge/product-controls.json',dict(version=1,products={
        'alpha':dict(workflow=4,requiredChecks=['test']),'beta':dict(workflow=2,requiredChecks=['test'])}))
    write(root/'local/paths.json',dict(projectId='demo',idPrefix=3373098153514,formalVerification='off'))
    write(root/'local/graph-bindings/demo.json',bindings)
    git(journal,'add','.')
    git(journal,'commit','-qm','Create project')
    pin=package.build_release(source,'HEAD',root/'release')
    package.convert_checkout(journal,pin,root/'release','demo')
    git(journal,'commit','-qm','Pin architecture')
    package.install_projection(journal,'demo',root/'release')
    tools=journal/'infrastructure/deploy/tools'
    store=ProjectStore(journal,'demo')
    store.bootstrap()
    with SaveLock(root/'local/save.lock',report=False):
        store.enable_dependency_graph()
        store.write_pointer(store.native.head())
    git(journal,'add','.')
    git(journal,'commit','-qm','Initialize Dolt')
    write(root/'edit.json',dict(version=1,nodes=nodes,edges=[dict(relation='belongs-to',source_id='alpha-api',target_id='alpha')]))
    subprocess.run([sys.executable,tools/'dependency-graph.py','apply',root/'edit.json'],cwd=journal,check=True)
    store.write_pointer(store.stage('Enroll'))
    git(journal,'add','.')
    git(journal,'commit','-qm','Enroll')
    git(journal,'config','core.hooksPath',str(tools/'hooks'))
    manifest=dict(version=1,project='demo',products=roles,cacheBytes=0,
                  paths=dict(journal='Journal',alpha='alpha',beta='beta',tmp='local/tmp',state='local/state',
                             cache='local/cache',recovery='local/recovery',graph='local/graph'))
    machine=dict(version=1,root=str(root),entrypoints=['client'],checks={
        'client':dict(role='journal',file='infrastructure/deploy/tools/workspace.py',sha256=digest(tools/'workspace.py'))})
    layout=Layout(manifest,machine)
    layout.deploy()
    view=local_store(journal,'demo',layout.paths['graph'])
    gen=build(journal,'demo',git(journal,'rev-parse','HEAD'),bindings,view)['generation']
    view.switch(gen,None,journal)
    layout.activate(clients={r:r for r in roles})
    for r in roles:
        Task(layout,r,r).start([r],'Test proposal and observation')
        write(root/(r+'.json'),dict(id='one',product=r,proposal=dict(goal='test',text=r,source='fixture'),
            observation=dict(subject=r,commit=git(root/r,'rev-parse','HEAD'),summary='Checked '+r)))
    print('ready',root,flush=True)


def exercise(root):
    journal=root/'Journal'
    tools=journal/'infrastructure/deploy/tools'
    db=ProjectStore(journal,'demo')
    foreign=journal/'projects/demo/foreign.txt'
    foreign.write_text('staged')
    git(journal,'add','projects/demo/foreign.txt')
    foreign.write_text('draft')
    extra=foreign.with_name('unknown')
    extra.write_text('unknown')
    def run(name, spec, apply=True, crash=''):
        request=root/(name+'-request.json')
        write(request,spec)
        env=dict(os.environ,CODEX_THREAD_ID=name)
        if crash:
            script="""import sys,os,json
sys.path.insert(0,sys.argv[1])
from task_journal import owner,transact
from pathlib import Path
t=owner(Path.cwd(),'demo',sys.argv[2])
def fail(stage):
    if stage==sys.argv[4]:
        if stage=='before-compare' and not Path('advance.flag').exists():
            Path('advance.flag').write_text('advanced')
            import subprocess
            subprocess.run(['git','commit','--only','--allow-empty','-qm','Concurrent Git advance'],check=True)
        elif stage!='before-compare': os._exit(73)
transact(t,json.loads(Path(sys.argv[3]).read_bytes()),True,fail)
"""
            return subprocess.run([sys.executable,'-c',script,tools,name,request,crash],cwd=journal,env=env)
        return subprocess.run([sys.executable,tools/'workspace.py','--project','demo','--task',name,
                               '--input',request,*(['--apply'] if apply else []),'transaction'],
                              cwd=journal,env=env,capture_output=True,text=True)
    def check(proc):
        assert proc.returncode==0, (proc.stdout,proc.stderr)
        return json.loads(proc.stdout)
    def saved():
        revision=db.point_at('HEAD')
        assert db.native.head()==revision
        data=db.native.snapshot(revision)
        assert len(data['decisions'])==len(data['decision_events'])
        assert all(row['status']=='proposed' for row in data['decisions'])
        assert all(row['statusTo']=='proposed' for row in data['decision_events'])
        assert not git(journal,'ls-tree','HEAD','projects/demo/foreign.txt')
        assert git(journal,'show',':projects/demo/foreign.txt')=='staged'
        assert foreign.read_text()=='draft' and extra.read_text()=='unknown'
        return data['decisions']
    a,b=[json.loads((root/(name+'.json')).read_bytes()) for name in ('alpha','beta')]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as pool:
        futures=[pool.submit(run,name,spec,False) for name,spec in [('alpha',a),('beta',b)]]
        for f in futures: assert check(f.result())['status']=='prepared'
    assert saved()==[]
    check(run('beta',b))
    assert [r['text'] for r in saved()]==['beta']
    check(run('alpha',a))
    assert len(saved())==2
    print('PASS reverse order with two private drafts',flush=True)
    for phase in ['after-dolt','after-git']:
        spec=dict(a,id=phase)
        assert run('alpha',spec,crash=phase).returncode==73
        result=check(run('alpha',spec))
        head=git(journal,'rev-parse','HEAD')
        assert check(run('alpha',spec))['decisionId']==result['decisionId']
        assert git(journal,'rev-parse','HEAD')==head
        print('PASS crash and retry',phase,flush=True)
    assert len(saved())==4
    assert run('alpha',dict(a,proposal=dict(a['proposal'],text='collision'))).returncode!=0
    assert run('alpha',dict(a,proposal=dict(a['proposal'],status='accepted'))).returncode!=0
    assert run('alpha',b).returncode!=0
    with ThreadPoolExecutor(2) as pool:
        futures=[pool.submit(run,name,dict(spec,id='parallel')) for name,spec in [('alpha',a),('beta',b)]]
        for f in futures: check(f.result())
    assert len(saved())==6
    print('PASS parallel commits and collision controls',flush=True)
    # Simulate legacy writers with no task route and the same open Dolt root.
    admin=journal/'infrastructure/admin/tools'
    env={k:v for k,v in os.environ.items() if k!='CODEX_THREAD_ID'}
    for role in ('alpha','beta'):
        subprocess.run([sys.executable,admin/'ledger.py','decision','propose','legacy',role,'chat',role,'old'],
                       env=env,cwd=journal,check=True)
        edit=dict(version=1,nodes=[dict(id=role+'-legacy',kind='observation',payload=dict(
            title='Old result',commit=git(root/role,'rev-parse','HEAD'),artifact='1'*64,locator='prior'))],
            edges=[dict(relation='observed-on',source_id=role+'-legacy',target_id=role+'-chat-work-results')])
        write(root/'old.json',edit)
        subprocess.run([sys.executable,tools/'dependency-graph.py','apply',root/'old.json'],env=env,cwd=journal,check=True)
    assert all(len(w)-len(s)==2 for w,s in zip(db.native.graph_snapshot(),db.native.graph_snapshot(db.native.head())))
    mixed=db.native.retained_position()
    assert len(db.native.working_snapshot()['decisions'])==8
    assert len(saved())==6
    print('REPRO two decisions sharing the same working root',flush=True)
    fresh=check(run('alpha',dict(a,id='migration')))
    assert type(fresh['decisionId']) is str and int(fresh['decisionId'])==3373098153514000009
    assert len(saved())==7
    from retained_journal import inventory
    [(copy,info,path)]=list(inventory(db))
    assert copy.retained_position()==mixed
    assert all(len(w)-len(s)==2 for w,s in zip(copy.graph_snapshot(),db.native.graph_snapshot()))
    assert len(copy.working_snapshot()['decisions'])==8
    assert all(r['goal']!='legacy' for r in saved())
    print('PASS mixed recovery',flush=True)
    from workspace_layout import active
    layout=active('demo')
    for name in ('first','second'):
        Task(layout,name,name).start(['alpha'],'Title update')
    change=dict(product='alpha',id='change',title=dict(feature='alpha-api',value='First title'))
    check(run('first',change))
    loser=run('second',dict(change,title=dict(change['title'],value='Second title')))
    assert loser.returncode and 'Conflicting feature revision' in loser.stderr,loser.stderr
    print('PASS same feature race',flush=True)
    token=check(run('second',dict(change,title=dict(change['title'],value='Second title')),False))['token']
    assert check(run('second',dict(product='alpha',withdraw=token,reason='Keep first')))['status']=='withdrawn'
    Task(layout,'second','second')._check(Task(layout,'second','second').load())
    print('PASS withdrawal and cleanup preconditions',flush=True)
    assert run('alpha',dict(a,id='advance'),crash='before-compare').returncode==0
    assert len(saved())==8
    print('PASS advance retry',flush=True)
    assert run('beta',dict(b,id='refresh'),crash='before-refresh').returncode==73
    Task(layout,'next','next').start(['beta'],'Fresh client after crash')
    assert len(saved())==9 and not layout.audit()['issues']
    print('PASS new task resumes graph publication',flush=True)

if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    setup(root)
    exercise(root)

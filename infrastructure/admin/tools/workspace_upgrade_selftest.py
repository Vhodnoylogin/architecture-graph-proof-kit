"""Local package switch and rollback with an enrolled product and live draft layers."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(REPO/'infrastructure/deploy/tools'))
from package_selftest import Fixture, TOOLS, write_json, build_release, project_files
from local_execution import require_local_execution
from temporary_directory import TemporaryDirectory
from workspace_layout import Layout, active, session_issue, digest, write, read
import cycle_supervisor as monitor
from dolt_project import ProjectStore


def test(box, args):
    p = REPO
    fix = Fixture(box,args.dolt.resolve(),args.z3_python.resolve())
    commit=fix.git(p,'rev-parse','HEAD')
    candidate=build_release(p,commit,box/'releases')
    pin = candidate if args.relocate else build_release(p,fix.git(p,'rev-parse','--verify','--end-of-options',
                                  args.previous_commit+'^{commit}'),box/'releases')
    if not args.relocate and pin==candidate:
        raise ValueError('Select a different earlier route-aware package')
    launcher = box/'launcher'
    launcher.mkdir()
    project_files(launcher,[candidate],box/'releases',install=True)
    write_json(box/'architecture.json',pin)
    (box/'git.config').write_text('[core]\n\tlongpaths = true\n\tautocrlf = false\n')
    (box/'dolt-home').mkdir()
    fix.env.update(GIT_CONFIG_GLOBAL=str(box/'git.config'),DOLT_ROOT_PATH=str(box/'dolt-home'),PYTHONDONTWRITEBYTECODE='1')
    book=fix.create_packaged(p,box/'releases',pin,project='demo')
    print('genesis',fix.steps,flush=True)
    root=book.parent
    os.environ.clear()
    os.environ.update(fix.env)
    app=root/'Repo'
    product='architecture-toolkit'
    url='https://github.com/Vhodnoylogin/architecture-graph-proof-kit'
    fix.git(box,'clone','-q','--no-local','--single-branch','--no-checkout',str(p),str(app))
    fix.git(app,'checkout','-q','--detach',commit)
    assert not fix.git(app,'status','--porcelain')
    fix.git(app,'remote','set-url','origin',url)
    initial=fix.git(app,'rev-parse','HEAD')
    assert initial==commit
    project=book/'projects/demo'
    write(box/'patch.json',dict(version=1,nodes=[dict(id=product,kind='product',payload=dict(title='AGPK',repository=url))],edges=[]))
    fix.python(book,TOOLS/'dependency-graph.py','apply',box/'patch.json')
    write(project/'index/graph-sources.json',dict(project='demo',version=1,products=[dict(id=product,mode='snapshot',commit=initial)]))
    write(root/'local/graph-bindings/demo.json',{product:str(app)})
    fix.python(book,TOOLS/'save.py','--local-only','Enroll the toolkit before upgrade')
    fix.python(book,TOOLS/'federated-graph.py','refresh')
    native=ProjectStore(book,'demo').native
    native._run('sql','-q', "INSERT INTO dependency_nodes VALUES ('draft-feature','feature','{\"title\":\"Draft\",\"state\":\"planned\"}')")
    assert native.has_author_changes()

    def draft(repo):
        (repo/'note').write_bytes(b'staged')
        fix.git(repo,'add','note')
        (repo/'note').write_bytes(b'unsaved')
        (repo/'other').write_bytes(b'untracked')
    draft(book)
    def layout(repo):
        policy=dict(version=1,migrationSlots=True,project='demo',products=[product],cacheBytes=1024,paths=dict(journal=repo.name,**{product:'Repo'},state='local/state',tmp='local/tmp',cache='local/cache',recovery='local/recovery',tools='tools'))
        entry = 'workspace.py' if (repo/TOOLS/'workspace.py').is_file() else 'hooks/cycle-client-hook.py'
        binding=dict(version=1,root=str(repo.parent),entrypoints=['client'],checks=dict(client=dict(role='journal',file=(TOOLS/entry).as_posix(),sha256=digest(repo/TOOLS/entry))))
        binding['sharedGit']=[str(Path(fix.git(repo,'rev-parse','--path-format=absolute',arg))) for arg in ('--git-common-dir','--absolute-git-dir')]
        x=Layout(policy,binding)
        x.deploy()
        return x
    monitor.enable(book,'demo')
    monitor.configure_client(book,'demo','codex')
    orig=layout(book)
    clients = {'upgrade-reader':product}
    orig.activate(clients=clients if args.relocate else None)
    assert monitor.enabled(book,'demo')
    print('source',orig.audit()['issues'],flush=True)
    write(box/'candidate.json',candidate)
    dest=root/'local/recovery/rehearsals/trial'
    cmd = [sys.executable,'-B',str(launcher/TOOLS/'upgrade_rehearsal.py'),
           '--repo',str(book),'--project','demo','--architecture',str(box/'candidate.json'),
           '--release-dir',str(box/'releases'),'--output',str(dest)]
    if args.relocate:
        cmd.append('--relocate')
    proc=subprocess.run(cmd,cwd=launcher,env=fix.env,capture_output=True,timeout=480)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors='replace')[-1100:])
    receipt=dest/'receipt.json'
    r=read(receipt)
    print('rehearsed',r['publishedGenerationMatches'],r['pendingGitPaths'],flush=True)
    target=(box/'promoted' if args.relocate else root/'migration-slots/next')/book.name
    productCopy=target.parent/'Repo'
    fix.git(box,'clone','-q','--no-local','--no-checkout',str(app),str(productCopy))
    fix.git(productCopy,'checkout','-q','--detach',commit)
    fix.git(productCopy,'remote','set-url','origin',url)
    for member in [productCopy,app]:
        draft(member)

    other=Layout(orig.manifest,dict(orig.machine,root=str(target.parent),sharedGit=[],
        checks=dict(client=dict(role='journal',file='infrastructure/deploy/tools/workspace.py',
                               sha256=digest(dest/'candidate/journal'/TOOLS/'workspace.py')))))
    spec=dict(originalMachine=orig.machine,originalManifest=orig.manifest,receipt=str(receipt),sha256=digest(receipt))
    write(box/'policy.json',other.manifest)
    write(box/'machine.json',other.machine)
    def request(args,apply=False,ok=True,operation='switch'):
        write(box/'spec.json',args)
        cmd = [sys.executable,'-B',str(launcher/TOOLS/'workspace.py'),'--manifest',
               str(box/'policy.json'),'--machine',str(box/'machine.json'),'--input',str(box/'spec.json')]
        if operation=='migration-status':
            cmd = cmd[:3]+['--project','demo']
        if apply:
            cmd.append('--apply')
        proc=subprocess.run(cmd+[operation],cwd=launcher,env=fix.env,capture_output=True,timeout=360)
        if ok is not True:
            assert proc.returncode and (b'draft changed' if ok is False else ok) in proc.stderr,proc.stderr
            return proc.stderr.decode()
        if proc.returncode:
            raise RuntimeError(proc.stderr.decode(errors='replace')[-1100:])
        return json.loads(proc.stdout)
    assert request(spec,operation='stage-relocation' if args.relocate else 'stage-upgrade')['status']=='preview' and not target.exists()
    staged=request(spec,True,operation='stage-relocation' if args.relocate else 'stage-upgrade')
    print('staged',staged,flush=True)
    request({},True,operation='deploy')
    assert ProjectStore(target,'demo').native.retained_position()==native.retained_position()
    from workspace_upgrade import compare_destination
    comparison=compare_destination(orig,other)
    assert comparison['history']['journal']==('same' if args.relocate else 'destination-ahead')
    assert comparison['source']['dolt']==comparison['destination']['dolt']
    assert comparison['source']['repos'][product]['index']==comparison['destination']['repos'][product]['index']
    assert not comparison['applied']
    print('occupied destination comparison passed',flush=True)
    assert (target/'AI.md').as_posix() in (target.parent/'AGENTS.md').read_text(encoding='utf8')
    assert Path(fix.git(target,'rev-parse','--path-format=absolute','--git-path','hooks'))==target/TOOLS/'hooks'

    assert active('demo').root==root
    if args.relocate:
        assert fix.git(book,'rev-parse','HEAD')==fix.git(target,'rev-parse','HEAD')
    alias = productCopy/'other'
    original = alias.read_bytes()
    alias.unlink()
    os.link(app/'other',alias)
    report = request(spec,operation='inspect-links')
    assert any(Path(row['destination'])==alias for row in report['paths'])
    request(dict(spec,direction='relocate' if args.relocate else 'upgrade'), ok=b'Shared migration files')
    assert active('demo').root==root
    alias.unlink()
    alias.write_bytes(original)
    assert not request(spec,operation='inspect-links')['sharedFiles']
    spec.update(direction='relocate' if args.relocate else 'upgrade')
    if not args.relocate:
        spec.update(clients=clients)
    preview=request(spec)
    assert preview['clientCount']==1
    spec.update(preview=preview['preview'])
    print('preview',preview,flush=True)
    (book/'note').write_bytes(b'changed')
    failure=request(spec,True,False)
    assert active('demo').root==root
    (book/'note').write_bytes(b'unsaved')
    def preserved():
        return dict(drafts=[(digest(repo/'note'),fix.git(repo,'show',':note'),digest(repo/'other'))
                            for repo in (book,target,app,productCopy)],
                    bindings=[digest(directory/path) for directory in (root,other.root)
                              for path in ('AGENTS.md','.codex/hooks.json','local/paths.json')],
                    dolt=[ProjectStore(repo,'demo').native.retained_position() for repo in (book,target)])

    expected = preserved()
    activation = orig.paths['state']/'activation.json'
    before = digest(activation)
    registry = box/'host/workspaces/demo.json'
    previous = read(registry)
    switched=request(spec,True)
    assert digest(activation)==before and preserved()==expected
    assert read(registry.parent/'switches'/(spec['preview']+'.json'))['previous']==previous
    assert active('demo').root==other.root and request(spec,True)['recovered']
    assert digest(activation)==before and preserved()==expected
    assert monitor.enabled(target,'demo') and not switched.get('observationWarning')
    assert session_issue(book,'demo') and not session_issue(target,'demo')
    assert not monitor.status(target,'demo')['watcherPid']
    print('upgrade',switched,flush=True)
    context=json.loads(fix.python(target,TOOLS/'graph-chat.py','graph-context',product,env=dict(fix.env,CODEX_THREAD_ID='upgrade-reader')))
    assert context['pinnedProductCommit']==commit
    assert context['journalCommit']==fix.git(target,'rev-parse','HEAD')

    def prompt(repo, cwd, turn):
        event = dict(hook_event_name='UserPromptSubmit',session_id='upgrade-reader',
                     turn_id=turn,cwd=str(cwd),prompt='Read this project')
        result = subprocess.run([sys.executable,'-B',str(repo/TOOLS/'hooks/cycle-client-hook.py'),
                                 '--journal',str(repo),'--project','demo','--client','codex'],
                                input=json.dumps(event).encode(),capture_output=True,check=True,
                                env=fix.env,cwd=cwd,timeout=30)
        return json.loads(result.stdout)['hookSpecificOutput']['additionalContext']

    if args.relocate:
        retired = prompt(book,root,'retired')
        assert 'Stale journal' in retired and context['generation'] not in retired, retired
        wrong = prompt(target,root,'wrong-directory')
        assert 'outside active workspace' in wrong, wrong
    assert request({},operation='migration-status')['status']=='awaiting-prompts'
    assert 'outside active workspace' in prompt(target,root,'old-cwd')
    assert 'outside active workspace' in request({},operation='migration-status')['clients'][0]['reasons'][0]
    delivered = prompt(target,other.root,'destination')
    assert context['generation'] in delivered and context['journalCommit'] in delivered, delivered
    assert context['pinnedProductCommit'] in delivered, delivered

    assert request({},operation='migration-status')['status']=='observed'
    print('hook readback',request({},operation='migration-status')['status'],flush=True)
    assert request(spec,True)['recovered']
    assert request({},operation='migration-status')['status']=='observed'
    spec.pop('clients',None)
    spec.update(direction='rollback')
    spec.update(preview=request(spec)['preview'])
    (target/'note').write_bytes(b'changed')
    late=request(spec,True,False)
    assert active('demo').root==other.root
    (target/'note').write_bytes(b'unsaved')
    back=request(spec,True)
    assert active('demo').root==root
    assert read(registry)['expectedClients']==read(registry.parent/'switches'/(spec['preview']+'.json'))['previous']['expectedClients']
    assert request({},operation='migration-status')['status']=='awaiting-prompts'
    assert preserved()==expected and read(registry)['pins']==previous['pins']
    print('hook readback',request({},operation='migration-status')['status'],flush=True)
    assert request(spec,True)['recovered'] and preserved()==expected
    for repo in [book,target,app,productCopy]:
        assert (repo/'note').read_bytes()==b'unsaved' and fix.git(repo,'show',':note')=='staged' and (repo/'other').read_bytes()==b'untracked'
    assert session_issue(target,'demo') and not session_issue(book,'demo')
    assert not monitor.status(book,'demo')['watcherPid']
    print('rollback',back,flush=True)
    return dict(context=context,promptVerified=True,staged=staged,commit=commit,rehearsal=r,preview=preview,
                activation=switched,rollback=back,lateSource=failure,lateCandidate=late,
                tool=digest(launcher/TOOLS/'workspace_upgrade.py'),commands=fix.commands,
                originalPackage=pin,candidatePackage=candidate,passiveObservation=True,
                preserved=expected,sourceActivation=before)


def main():
    require_local_execution()
    if not __debug__:
        raise RuntimeError('Run acceptance with assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--relocate',action='store_true')
    parser.add_argument('--previous-commit',default='HEAD')
    for name in ('dolt','z3-python','scratch-root','result'):
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    args.result = Path(os.path.abspath(args.result))
    if args.result.exists():
        raise FileExistsError('Use a fresh result path')
    with TemporaryDirectory(dir=str(args.scratch_root.resolve()),prefix='switch-') as tmp:
        box = Path(tmp).resolve()
        result = test(box,args)
    assert not box.exists()
    write(args.result.absolute(),dict(result,removed=True))


if __name__=='__main__':
    main()

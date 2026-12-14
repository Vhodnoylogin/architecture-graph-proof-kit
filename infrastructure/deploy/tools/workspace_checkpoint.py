"""Publish only reviewed, create-only task files. No remote operations."""
from hashlib import sha256
import json
import subprocess
import sys

from durable_file import durable_bytes
from federated_graph import graph_request
from federated_graph_sources import SNAPSHOT, MANIFEST, GitTree
from resource_manager import singleton
from workspace_layout import child, git, write
from workspace_storage import stamp, PERSISTENT
from workspace_task import fingerprint


def _blob(repo, path):
    return GitTree(repo,git(repo,'rev-parse','HEAD')).blob(path,optional=True)


def _apply(repo, updates):
    for name, data in updates.items():
        path = child(repo,name)
        old = _blob(repo,name)
        if path.exists():
            if path.read_bytes()==data:
                continue
            if old is None or path.read_bytes()!=old:
                raise ValueError('Preserve unrelated draft: '+name)
        elif old is not None:
            raise ValueError('Preserve local deletion: '+name)
        durable_bytes(path,data)


def _checkpoint(task,role,updates):
    repo = task.layout.paths[role]
    paths = [name for name,data in updates.items() if _blob(repo,name)!=data]
    if paths:
        staged = git(repo,'diff','--cached','--name-only','-z').split('\0')[:-1]
        for name in staged:
            if (role=='journal' or name not in paths or
                    git(repo,'rev-parse',':'+name) != git(repo,'hash-object','--no-filters','--',name)
                    or child(repo,name).read_bytes() != updates[name]):
                raise ValueError('Leave the existing index intact')
        if any(name.startswith('-') or ':' in name for name in paths):
            raise ValueError('Use literal destination paths')
        _apply(repo,updates)
        message = 'Checkpoint workspace task '+task.id
        if role=='journal':
            scope = child(task.layout.paths['state'],'scopes/'+task.id+'.json')
            write(scope,dict(version=1,gitHead=git(repo,'rev-parse','HEAD'),paths=paths))
            # Reuse the installed local Git and Dolt transaction.
            script = child(repo,'infrastructure/deploy/tools/save.py')
            subprocess.run([sys.executable,'-B',str(script),'--local-only','--scope='+str(scope),message],
                           check=True,cwd=repo,capture_output=True,timeout=300,
                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        else:
            git(repo,'--literal-pathspecs','add','--',*paths)
            git(repo,'--literal-pathspecs','commit','--only','-m',message,'--',*paths)
    for name,data in updates.items():
        if _blob(repo,name)!=data:
            raise ValueError('Read back the saved bytes before cleanup: '+name)
    return git(repo,'rev-parse','HEAD')


def _encode(data):
    return (json.dumps(data,ensure_ascii=True,indent=2)+'\n').encode()


def _insert(entries,row):
    if row in entries:
        return
    if 'id' in row and any(e['id']==row['id'] for e in entries):
        raise ValueError('A result with this identity has different content')
    entries.append(row)


def checkpoint(task,spec):
    """The model supplies the meaning, scope, exact outputs and applicable product features."""
    with task.locked(), singleton('checkpoint-'+task.layout.project):
        t = task.load()
        if t['phase'] != 'active':
            raise ValueError('Cannot change a sealed result')
        if 'request' in t and t['request'] != spec:
            raise ValueError('Resume the pending checkpoint before changing its scope')
        root = task.root(t)
        paths = task.layout.paths
        project = task.layout.project
        prefix = 'projects/'+project+'/'
        title = spec['summary']
        if not isinstance(title,str) or not title.strip() or len(title)>500:
            raise ValueError('Supply a concise factual summary')
        if set(spec['features']) != set(t['products']):
            raise ValueError('Every affected product needs an owned feature')
        key = 'task-'+t['instance']
        packets = {role:{} for role in ['journal',*t['products']]}
        durable = {}
        for file in spec.get('files',[]):
            role,src,dst = file['role'],file['from'],file['to']
            group, = [g for g in t['groups'].values() if src in g['files']]
            if group['category'] not in PERSISTENT or role not in packets:
                raise ValueError('Classify persistent outputs first')
            allowed = task.layout.manifest['destinations'][group['category']]
            if role not in allowed or not any(dst.startswith(d+'/') for d in allowed[role]):
                raise ValueError('Destination outside storage policy')
            path = child(root,src)
            if stamp(path)!=group['files'][src]:
                raise ValueError('Source changed after classification')
            data = path.read_bytes()
            if sha256(data).hexdigest()!=group['files'][src][-1]:
                raise ValueError('Source changed during read')
            name = (prefix if role=='journal' else '')+dst
            target = child(paths[role],name)
            if name in packets[role] or name in (SNAPSHOT,prefix+MANIFEST,prefix+'index/journal-graph.json'):
                raise ValueError('Duplicate or reserved output')
            if target.exists() and target.read_bytes()!=data:
                raise ValueError('Refusing to replace existing output')
            packets[role][name] = data
            durable[src] = dict(role=role,path=name,sha256=sha256(data).hexdigest())
        if 'request' not in t:
            if any(git(paths[r],'status','--porcelain=v1') for r in packets if r!='journal'):
                raise ValueError('Save pre-existing drafts or use an isolated checkout')
            t.update(request=spec,base={r:git(paths[r],'rev-parse','HEAD') for r in packets})
            task.save(t)
        pins = {}
        for role, feature in spec['features'].items():
            repo = paths[role]
            graph = json.loads(_blob(repo,SNAPSHOT))
            if not any(n['id']==feature and n['kind']=='feature' for n in graph['nodes']):
                raise ValueError('Target must be a feature')
            if graph['product'] != role or not any(e['relation']=='belongs-to' and e['source_id']==feature
                    and e['target_id']==role for e in graph['edges']):
                raise ValueError('Select an owned feature')
            node = key+'-'+fingerprint(role)[:8]
            _insert(graph['nodes'],dict(id=node,kind='observation',payload=dict(title=title,
                commit=t['base'][role],artifact=fingerprint(spec),locator='workspace/'+key)))
            _insert(graph['edges'],dict(relation='observed-on',source_id=node,target_id=feature))
            packets[role][SNAPSHOT]=_encode(graph)
            pins[role]=_checkpoint(task,role,packets[role])
        manifest = json.loads(_blob(paths['journal'],prefix+MANIFEST))
        index = json.loads(_blob(paths['journal'],prefix+'index/journal-graph.json'))
        for role,pin in pins.items():
            item, = [r for r in manifest['products'] if r['id']==role]
            if item['mode']!='snapshot' or item['commit'] not in (pin,t['base'][role]):
                raise ValueError('Reconcile the graph pin for '+role)
            if len(packets[role])>1:
                item.pop('implementationCommit',None)
            item['commit']=pin
            _insert(index['edges'],dict(source=key,relation='references',target='@graph/'+role))
        report = 'knowledge/task-results/'+key+'.json'
        body = _encode(dict(task=task.id,summary=title,products=pins,artifacts=durable,
                            context=t['context'],features=spec['features']))
        _insert(index['nodes'],dict(id=key,kind='evidence',title=title,
                source=dict(path=report,sha256=sha256(body).hexdigest())))
        _insert(index['edges'],dict(source=project,relation='contains',target=key))
        packets['journal'].update({prefix+report:body,prefix+MANIFEST:_encode(manifest),
                                   prefix+'index/journal-graph.json':_encode(index)})
        revision = _checkpoint(task,'journal',packets['journal'])
        if 'graph' in paths:
            from federated_graph import local_store,build
            store = local_store(paths['journal'],project,paths['graph'])
            generation,serial = store.refresh_token()
            bindings = {r:str(paths[r]) for r in task.layout.manifest['products']}
            refreshed = build(paths['journal'],project,revision,bindings,store)
            store.switch(refreshed['generation'],generation,paths['journal'],refresh_serial=serial)
        else:
            refreshed = graph_request(paths['journal'],project,['graph-refresh'])
        if refreshed['journalCommit']!=revision:
            raise ValueError('Journal advanced, repeat the checkpoint for readback')
        t.update(preserved=durable,verified=dict(journal='@journal/'+key,products=spec['features']),
                 savedJournal=revision)
        task.save(t)
        return t['verified']

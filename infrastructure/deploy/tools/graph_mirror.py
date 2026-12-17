"""One-shot, append-only publication outbox. No credentials in project files."""
import argparse
import hmac
import json
import os
import re
import subprocess
from pathlib import Path
from uuid import UUID

from durable_file import durable_bytes
from graph_publication import confidence, digest, encode, permitted
from save_lock import SaveLock
from workspace_layout import direct


def sign(key, data):
    if len(key) < 32:
        raise ValueError('Use a private random key of at least 32 bytes')
    return hmac.digest(key, encode(data), 'sha256').hex()


def release_manifest(tag, main, commit, assets):
    if main != commit or not re.fullmatch('[0-9a-f]{40,64}', commit):
        raise ValueError('Release must match verified main')
    return dict(tag=tag, commit=commit, assets={name:digest_bytes(raw)
                for name,raw in assets.items()})


def digest_bytes(raw):
    from hashlib import sha256
    return sha256(raw).hexdigest()


def validate(atom):
    UUID(atom['uuid'])
    if atom['kind'] not in ('issue','release') or not all(atom.get(k) for k in
            ('project','product','title','criterion','revision','event')):
        raise ValueError('Incomplete atom')
    if not permitted(atom) or atom.get('publish') is not True:
        raise ValueError('Public projection not selected')
    if atom['event'] == 'done' and not re.fullmatch('[a-f0-9]{64}', atom.get('receipt','')):
        raise ValueError('Missing accepted result digest')
    return {k:atom[k] for k in ('project','product','uuid','kind','revision','title',
            'criterion','event','receipt','previous','manifest','note') if k in atom}


def sync(folder, scope, atom, key, remote=None, accepted=None, *, assets=None, publish=False):
    """Persist before POST. After ambiguous delivery search only, never blindly retry."""
    atom = validate(atom)
    folder = direct(Path(folder).absolute())
    folder.mkdir(parents=True,exist_ok=True)
    identity = [scope, atom['project'],atom['product'],atom['uuid'],atom['kind']]
    base = folder/digest(identity)
    path = direct(base.with_suffix('.json'))
    with SaveLock(direct(base.with_suffix('.lock')), report=False):
        state = json.loads(path.read_bytes()) if path.exists() else dict(identity=identity, events=[])
        if state['identity'] != identity:
            raise ValueError('Binding changed')

        def save():
            durable_bytes(path, encode(state))

        if atom['event']=='done' and (not accepted or accepted != dict(
                uuid=atom['uuid'], project=atom['project'], product=atom['product'],
                revision=atom['revision'], status='accepted', receipt=atom['receipt'])):
            raise ValueError('No matching acceptance in trusted graph')
        event = digest(atom)
        if state.get('pending',atom) != atom:
            raise ValueError('Reconcile pending event first')
        last = state['events'][-1] if state['events'] else None
        replay = last == event
        if not replay and atom.get('previous') != last:
            raise ValueError('Stale event')
        if not replay:
            state['pending'] = atom
            save()
        state.pop('published',None)
        state.pop('confidence',None)
        save()
        if remote is None:
            return state
        if remote.scope() != scope:
            raise ValueError('Repository changed')
        token = sign(key, [identity,'create'])
        marker = '<!-- agpk:'+token+' -->'
        obj = remote.find(atom, marker)
        if obj is None:
            if state.get('creating') or state.get('object'):
                raise ValueError('Missing or uncertain delivery')
            remote.precheck(atom)
            state['creator']=remote.creator()
            state['creating'] = True
            save()
            obj = remote.create(atom,marker)
            state['object'] = obj['node_id']
            save()
            obj = remote.read_created(atom,obj,marker)
        if obj and state.get('creating'):
            author=obj.get('user') or obj.get('author') or {}
            if state.get('creator')!=author.get('node_id'):
                raise ValueError('Unexpected creator')
            if (obj.get('title',obj.get('name'))!=atom['title']
                    or obj['body'] != encode(atom).decode()+'\n'+marker):
                raise ValueError('Lost response cannot be reconciled')
            state.setdefault('object',obj['node_id'])
            save()
        if not obj or state.get('object') != obj['node_id']:
            raise ValueError('Unbound or replaced object, reconcile by immutable ID')
        if 'bodyHash' in state and digest(obj['body'])!=state['bodyHash']:
            raise ValueError('External body changed')
        state['url']=obj.get('html_url')
        state['bodyHash']=digest(obj['body'])
        save()
        if atom['kind']=='release':
            if obj['body'] != encode(atom).decode()+'\n'+marker:
                raise ValueError('Release manifest differs')
            if remote.scope()!=scope:
                raise ValueError('Changed release repository')
            if assets is not None:
                remote.release_assets(obj,atom['manifest'],assets)
            remote.verify(obj,atom['manifest'])
            if publish:
                remote.publish(obj,atom['manifest'])
                current=remote.read_created(atom,obj,marker)
                if not current or current['node_id']!=state['object'] or current['draft'] or current['body']!=obj['body']:
                    raise ValueError('Publication readback failed')
                remote.verify(current,atom['manifest'])
                state['url']=current['html_url']
                state['published']=True
        else:
            body = encode(atom).decode()
            proof = sign(key,[identity,state['object'],atom])
            message = body+'\n<!-- agpk-event:'+proof+' -->'
            comments = remote.comments(obj)
            if message not in comments:
                if replay or state.get('posting') or obj['state']!='open':
                    raise ValueError('Missing signed progress or unexpected closure')
                state['posting'] = True
                save()
                remote.comment(obj,message)
                if message not in remote.comments(obj):
                    raise ValueError('Unconfirmed comment')
            if atom['event']=='done':
                if obj['state']=='open' and not replay:
                    remote.close(obj)
                    obj = remote.read_created(atom,obj,marker)
                if not obj or obj['node_id']!=state['object'] or obj['state']!='closed' or obj.get('state_reason')!='completed':
                    raise ValueError('Completion mismatch')
                state['confidence']='confirmed'
            elif obj['state']!='open':
                state['confidence']=confidence(obj.get('state_reason'),False)
                save()
                raise ValueError('Unexpected closure')
        if not replay:
            state['events'].append(event)
        for k in ('posting','creating','pending'):
            state.pop(k,None)
        save()
        return state


class GitHub:
    def __init__(self, repo):
        if not re.fullmatch(r'[\w.-]+/[\w.-]+',repo):
            raise ValueError('Expected owner/repository')
        self.repository = repo
        self.root = 'repos/'+repo

    def creator(self):
        if type(self).api is not GitHub.api:
            return None
        return json.loads(subprocess.check_output(
            ['gh','api','--hostname','github.com','user']))['node_id']

    def precheck(self,a):
        if a['kind']=='release':
            self.check_tag(a['manifest'])
            if self.api('/git/ref/heads/main')['object']['sha']!=a['manifest']['commit']:
                raise ValueError('Not current main')

    def release_assets(self, obj, manifest, folder):
        self.check_tag(manifest)
        current=self.api('/releases/%d'%obj['id'])
        if (current['node_id']!=obj['node_id'] or current['body']!=obj['body']
                or current['tag_name']!=manifest['tag'] or current['draft']!=obj['draft']
                or self.api('/git/ref/heads/main')['object']['sha']!=manifest['commit']):
            raise ValueError('Changed release target')
        existing = {a['name']:a for a in self.api('/releases/%d/assets'%obj['id'],pages=True)}
        if set(existing)-set(manifest['assets']):
            raise ValueError('Unexpected assets')
        for name, checksum in manifest['assets'].items():
            if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*',name):
                raise ValueError('Bad asset name')
            if name in existing:
                if existing[name].get('digest')!='sha256:'+checksum:
                    raise ValueError('Wrong existing asset')
                continue
            raw=direct(Path(folder).absolute()/name).read_bytes()
            if not obj['draft'] or digest_bytes(raw)!=checksum:
                raise ValueError('Unverified upload')
            # gh release upload sends a sized file. A pipe to gh api uses
            # chunked transfer, which the GitHub upload endpoint rejects.
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as tmp:
                staged=Path(tmp)/name
                staged.write_bytes(raw)
                subprocess.run(['gh','release','upload','--repo','github.com/'+self.repository,
                                '--',manifest['tag'],str(staged)],check=True)
        self.verify(obj,manifest)

    def publish(self,obj,m):
        self.verify(obj,m)
        if self.api('/git/ref/heads/main')['object']['sha']!=m['commit']:
            raise ValueError('Moved main')
        if obj['draft']:
            obj=self.api('/releases/%d'%obj['id'],'PATCH',dict(draft=False))
        if obj['draft']:
            raise ValueError('Release still a draft')
        self.verify(obj,m)


    def api(self,path='',method='GET',data=None,pages=False):
        args=['gh','api','--hostname','github.com',self.root+path,'-X',method]
        if data is not None:
            args += ['--input','-']
        if pages:
            args += ['--paginate','--slurp']
        result=json.loads(subprocess.check_output(args,input=encode(data) if data else None))
        return [x for page in result for x in page] if pages else result

    def scope(self):
        return ['github.com',self.api()['node_id']]

    def read_created(self,atom,obj,marker):
        if type(self).api is not GitHub.api:
            return self.find(atom,marker)
        path=('/issues/%d'%obj['number'] if atom['kind']=='issue'
              else '/releases/%d'%obj['id'])
        return self.api(path)

    def find(self,a,marker):
        issue=a['kind']=='issue'
        rows=self.api('/issues?state=all' if issue else '/releases',pages=True)
        found=[x for x in rows if 'pull_request' not in x and marker in (x.get('body') or '')]
        if len(found)>1:
            raise ValueError('Duplicate external marker')
        return found[0] if found else None

    def create(self,a,marker):
        text=encode(a).decode()+'\n'+marker
        if a['kind']=='issue':
            return self.api('/issues','POST',dict(title=a['title'],body=text))
        m=a['manifest']
        self.check_tag(m)
        if self.api('/git/ref/heads/main')['object']['sha'] != m['commit']:
            raise ValueError('Not current main')
        return self.api('/releases','POST',dict(name=a['title'],tag_name=m['tag'],
                        body=text,draft=True,target_commitish=m['commit']))

    def check_tag(self,m):
        from urllib.parse import quote
        ref=self.api('/git/ref/tags/'+quote(m['tag'],safe='/'))['object']
        if ref['type']=='tag':
            ref=self.api('/git/tags/'+ref['sha'])['object']
        if ref['type']!='commit' or ref['sha']!=m['commit']:
            raise ValueError('Tag changed')

    def verify(self,obj,m):
        self.check_tag(m)
        assets={x['name']:x.get('digest') for x in self.api('/releases/%d/assets'%obj['id'],pages=True)}
        if obj['tag_name']!=m['tag'] or assets!={k:'sha256:'+v for k,v in m['assets'].items()}:
            raise ValueError('Release assets or tag differ')

    def comments(self,obj):
        return [x['body'] for x in self.api('/issues/%d/comments'%obj['number'],pages=True)]

    def comment(self,obj,text):
        self.api('/issues/%d/comments'%obj['number'],'POST',dict(body=text))

    def close(self,obj):
        self.api('/issues/%d'%obj['number'],'PATCH',dict(state='closed',state_reason='completed'))


def journal_events(graph, registry):
    """Project-owned UUIDs survive provider and checkout changes."""
    tasks = {n['id']:n for n in graph['nodes'] if n['kind'] in ('assignment','defect')}
    seen=set()
    for name, item in registry.items():
        task=tasks[name]
        if item['uuid'] in seen or not permitted(task) or not permitted(item):
            raise ValueError('Duplicate identity or private task')
        seen.add(item['uuid'])
        yield dict(item,project=graph['project'],title=task['title'],kind='issue')


def dispatch(layout):
    """Only a machine grant may activate previously reviewed journal bytes."""
    from graph_publication import git_snapshot, render, progress
    root=layout.paths['state']
    grant=direct(root/'publication-grant.json')
    if not grant.exists():
        return {}
    cfg=json.loads(grant.read_bytes())
    if cfg['project']!=layout.project or cfg['mode'] not in ('local-queue','required-when-available'):
        raise ValueError('Invalid machine grant')
    journal=layout.paths['journal']
    prefix='projects/'+layout.project+'/'
    revision=cfg['commit']
    def read(name):
        return git_snapshot(journal,revision,prefix+name)
    graph=read('index/journal-graph.json')
    config=read('architecture/publications.json')
    if graph['project']!=layout.project or digest(config)!=cfg['configDigest']:
        raise ValueError('Changed projection')
    head=subprocess.check_output(['git','-C',str(journal),'rev-parse','HEAD'],text=True).strip()
    current=git_snapshot(journal,head,prefix+'index/journal-graph.json')
    if (config!=git_snapshot(journal,head,prefix+'architecture/publications.json')
            or list(journal_events(graph,config['registry']))!=list(journal_events(current,config['registry']))):
        raise ValueError('Reviewed projection is stale')
    render(progress(current,config),direct(root/'publication-docs'))
    online=cfg['mode']=='required-when-available' and config.get('enabled') is True
    remote=GitHub(config['repository']) if online else None
    result={}
    for atom in journal_events(graph,config['registry']):
        try:
            result[atom['uuid']]=deliver(root/'outbox',config['scope'],atom,remote,
                                         config.get('accepted',{}).get(atom['uuid']))
        except (ValueError,KeyError,OSError,subprocess.SubprocessError) as exc:
            result[atom['uuid']]=dict(status='pending',error=type(exc).__name__)
    return result


def deliver(queue,scope,atom,remote,accepted=None):
    key=os.getenv('AGPK_MIRROR_KEY','')
    sync(queue,scope,atom,b'',accepted=accepted)
    if not remote or not key:
        return dict(status='queued')
    state=sync(queue,scope,atom,bytes.fromhex(key),remote,accepted)
    return dict(status='confirmed',url=state['url'],object=state['object'],event=state['events'][-1])


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('config',type=Path)
    cli.add_argument('atom',type=Path)
    cli.add_argument('queue',type=Path)
    cli.add_argument('--assets',type=Path)
    cli.add_argument('--publish',action='store_true')
    opts=cli.parse_args()
    config=json.loads(opts.config.read_bytes())
    api=GitHub(config['repository']) if config.get('enabled') is True else None
    data=json.loads(opts.atom.read_bytes())
    events=journal_events(data,config['registry']) if 'registry' in config else [data]
    for atom in events:
        accepted=None
        if api and atom['event']=='done' and 'accepted' in config:
            accepted=config['accepted'][atom['uuid']]
        elif api and atom['event']=='done':
            graph=json.loads(Path(config['acceptanceGraph']).read_bytes())
            matches=[n for n in graph['nodes'] if n.get('uuid')==atom['uuid']]
            if len(matches)!=1:
                raise ValueError('Expected one accepted node')
            accepted={k:matches[0][k] for k in ('uuid','project','product','revision','status','receipt')}
        print(json.dumps(sync(opts.queue,config['scope'],atom,
                              bytes.fromhex(os.environ['AGPK_MIRROR_KEY']) if api else b'',api,accepted,assets=opts.assets,publish=opts.publish)))

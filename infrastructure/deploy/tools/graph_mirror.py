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
from graph_publication import confidence, digest, encode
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
    if atom.get('private') or atom.get('publish') is not True:
        raise ValueError('Public projection not selected')
    if atom['event'] == 'done' and not re.fullmatch('[a-f0-9]{64}', atom.get('receipt','')):
        raise ValueError('Missing accepted result digest')
    return {k:atom[k] for k in ('project','product','uuid','kind','revision','title',
            'criterion','event','receipt','previous','manifest','note') if k in atom}


def sync(folder, scope, atom, key, remote=None, accepted=None):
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
        state.pop('confidence',None)
        save()
        if remote is None:
            return state
        if atom['event']=='done' and (not accepted or accepted != dict(
                uuid=atom['uuid'], project=atom['project'], product=atom['product'],
                revision=atom['revision'], status='accepted', receipt=atom['receipt'])):
            raise ValueError('No matching acceptance in trusted graph')
        if remote.scope() != scope:
            raise ValueError('Repository changed')
        token = sign(key, [identity,'create'])
        marker = '<!-- agpk:'+token+' -->'
        obj = remote.find(atom, marker)
        if obj is None:
            if state.get('creating') or state.get('object'):
                raise ValueError('Missing or uncertain delivery')
            state['creating'] = True
            save()
            obj = remote.create(atom,marker)
            state['object'] = obj['node_id']
            save()
            obj = remote.find(atom,marker)
        if not obj or state.get('object') != obj['node_id']:
            raise ValueError('Unbound or replaced object, reconcile by immutable ID')
        if 'bodyHash' in state and digest(obj['body'])!=state['bodyHash']:
            raise ValueError('External body changed')
        state['bodyHash']=digest(obj['body'])
        save()
        if atom['kind']=='release':
            if obj['body'] != encode(atom).decode()+'\n'+marker:
                raise ValueError('Release manifest differs')
            remote.verify(obj,atom['manifest'])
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
                    obj = remote.find(atom,marker)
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
        self.root = 'repos/'+repo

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
        if item['uuid'] in seen or task.get('private'):
            raise ValueError('Duplicate identity or private task')
        seen.add(item['uuid'])
        yield dict(item,project=graph['project'],title=task['title'],kind='issue')


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('config',type=Path)
    cli.add_argument('atom',type=Path)
    cli.add_argument('queue',type=Path)
    opts=cli.parse_args()
    config=json.loads(opts.config.read_bytes())
    api=GitHub(config['repository']) if config.get('enabled') is True else None
    data=json.loads(opts.atom.read_bytes())
    events=journal_events(data,config['registry']) if 'registry' in config else [data]
    for atom in events:
        accepted=None
        if api and atom['event']=='done':
            graph=json.loads(Path(config['acceptanceGraph']).read_bytes())
            matches=[n for n in graph['nodes'] if n.get('uuid')==atom['uuid']]
            if len(matches)!=1:
                raise ValueError('Expected one accepted node')
            accepted={k:matches[0][k] for k in ('uuid','project','product','revision','status','receipt')}
        print(json.dumps(sync(opts.queue,config['scope'],atom,
                              bytes.fromhex(os.environ['AGPK_MIRROR_KEY']) if api else b'',api,accepted)))

"""Portable publication views. No API writes or edits of canonical graphs here."""
import argparse
import gzip
import html
import json
import re
from hashlib import sha256
from pathlib import Path

from durable_file import durable_bytes
from workspace_layout import direct


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode()


def digest(obj):
    return sha256(encode(obj)).hexdigest()


def confidence(reason, independent):
    if reason != 'completed':
        return 'none'
    return 'high' if independent else 'signal'


def pack(graph, ids, folder, keep=3):
    """Archive an exact snapshot. Never run reachability on aggregate vertices."""
    ids = set(ids)
    nodes = {n['id']: n for n in graph['nodes']}
    if (len(ids) < 2 or not ids <= nodes.keys() or len(nodes) != len(graph['nodes'])
            or 'archive' in graph or type(keep) is not int or keep < 1):
        raise ValueError('Invalid selection')
    if len({nodes[k].get('product') for k in ids}) != 1:
        raise ValueError('Select one product')
    protected = {k for k,n in nodes.items() if n.get('status') != 'done'
                 or n.get('active') or n.get('public') or n.get('kind') in
                 ('contract', 'proof', 'requirement', 'axiom') or
                 type(n.get('release')) is not int or n['release'] > graph['release'] - keep}
    edges = graph['edges']
    while True:
        old = len(protected)
        protected.update(e['target'] for e in edges if e['source'] in protected and
                         (e.get('relation') != 'history'))
        if len(protected) == old:
            break
    if ids & protected:
        raise ValueError('Protected history')
    folder = direct(Path(folder).absolute())
    folder.mkdir(parents=True, exist_ok=True)
    key = digest(graph)
    path = direct(folder / (key + '.json.gz'))
    durable_bytes(path, gzip.compress(encode(graph), mtime=0))
    boundary = [e for e in edges if (e['source'] in ids) != (e['target'] in ids)]
    summary = dict(id='archive-' + key, kind='archive', status='done',
                   title=f'{len(ids)} completed items', members=sorted(ids),
                   boundary=boundary, private=any(nodes[k].get('private') for k in ids))
    if summary['id'] in nodes:
        raise ValueError('Archive identity collision')
    view = dict(graph, nodes=[n for k,n in nodes.items() if k not in ids]+[summary],
                edges=[e for e in edges if not ids.intersection((e['source'], e['target']))],
                archive=key)
    view['viewDigest'] = digest(view)
    if expand(view, folder) != graph:
        raise ValueError('Lossy archive')
    return view


def git_snapshot(repo, commit, path):
    import subprocess
    if (not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit)
            or any(part in ('', '.', '..') for part in path.split('/'))
            or ':' in path or chr(92) in path):
        raise ValueError('Expected exact revision and repository-relative path')
    git = ['git','--no-replace-objects','-C',str(repo)]
    if subprocess.check_output(git+['cat-file','-t',commit]).strip()!=b'commit':
        raise ValueError('Not a commit')
    return json.loads(subprocess.check_output(git+['cat-file','blob',commit+':'+path]))


def pin(view, repo, commit, path):
    result = dict(view)
    if result.pop('viewDigest')!=digest(result) or digest(git_snapshot(repo,commit,path))!=view['archive']:
        raise ValueError('Wrong source revision')
    result['git'] = dict(commit=commit,path=path)
    result['viewDigest'] = digest(result)
    return result


def expand(view, folder, repo=None):
    key = view['archive']
    if not re.fullmatch('[0-9a-f]{64}', key) or view.get('viewDigest') != digest(
            {k:v for k,v in view.items() if k != 'viewDigest'}):
        raise ValueError('Changed view')
    path = direct(Path(folder).absolute() / (key + '.json.gz'))
    try:
        data = gzip.decompress(path.read_bytes())
    except FileNotFoundError as exc:
        if repo is None or 'git' not in view:
            raise ValueError('Archive unavailable') from exc
        data = encode(git_snapshot(repo, **view['git']))
    except (OSError, EOFError) as exc:
        raise ValueError('Archive unavailable') from exc
    if sha256(data).hexdigest() != key:
        raise ValueError('Wrong archive')
    return json.loads(data)


def safe(value):
    return html.escape(' '.join(str(value).split())).replace('`', '&#96;').replace('[', '&#91;')


def archive_review(snapshot, review, folder):
    from federated_graph_view import build_view
    view = build_view(snapshot['graph'], review)
    if not view['groups']:
        raise ValueError('No approved groups')
    key = digest(snapshot)
    folder = direct(Path(folder).absolute())
    folder.mkdir(parents=True,exist_ok=True)
    durable_bytes(direct(folder/(key+'.json.gz')),gzip.compress(encode(snapshot),mtime=0))
    result = dict(view,archive=key)
    result['viewDigest'] = digest(result)
    if expand(result,folder)!=snapshot:
        raise ValueError('Invalid snapshot')
    return result


def permitted(record):
    return all(not x.get('private') and x.get('visibility','public')=='public'
               for x in (record,record.get('payload',{})))


def progress(graph, config):
    nodes=[]
    for n in graph['nodes']:
        item=config['registry'].get(n['id'])
        if item:
            receipt=config.get('accepted',{}).get(item['uuid'])
            status=item['event']
            if status=='done' and (not receipt or receipt!=dict(
                    uuid=item['uuid'],project=graph['project'],product=item['product'],
                    revision=item['revision'],status='accepted',receipt=item.get('receipt'))
                    or not re.fullmatch('[a-f0-9]{64}',item.get('receipt',''))):
                status='pending'
            n=dict(n,status=status)
        nodes.append(n)
    return dict(graph,nodes=nodes)


def markdown(graph):
    snapshot = digest(graph)
    graph = graph.get('graph', graph)
    journal=graph.get('journalGraph') or {}
    graph=dict(graph,nodes=graph['nodes']+journal.get('nodes',[]),
               edges=graph['edges']+journal.get('edges',[]))
    docs = {}
    for name, heading in [('OVERVIEW','Описание проекта'), ('STATUS','Состояние разработки')]:
        lines = ['# '+heading, '', 'SHA-256 `'+snapshot+'`', '']
        visible = set()
        for n in sorted(graph['nodes'], key=lambda n:n['id']):
            if not permitted(n):
                continue
            payload=n.get('payload',{})
            kind = n.get('kind','task')
            if name == 'OVERVIEW' and kind in ('task','assignment','defect','evidence'):
                continue
            visible.add(n['id'])
            lines.append('- `{}` **{}** {} — {}'.format(safe(n['id']), safe(kind),
                         safe(n.get('title',payload.get('title',payload.get('entry','')))), safe(n.get('status',payload.get('state',n.get('sourceStatus','статус не указан'))))))
        lines.extend(['', '## Связи', ''])
        for e in sorted(graph['edges'], key=encode):
            if 'source_id' in e:
                e=dict(e,source=e['source_id'],target=e['target_id'])
            if permitted(e) and e['source'] in visible and e['target'] in visible:
                lines.append('- {} → {} ({})'.format(*map(safe, (
                    e['source'], e['target'], e.get('relation','link')))))
        docs[name+'.md'] = '\n'.join(lines)+'\n'
    return docs


def render(graph, folder, check=False):
    folder = direct(Path(folder).absolute())
    if not check:
        folder.mkdir(parents=True, exist_ok=True)
    begin, end = '<!-- AGPK begin -->', '<!-- AGPK end -->'
    changed = []
    for name, text in markdown(graph).items():
        path = direct(folder / name)
        old = path.read_bytes().decode() if path.exists() else ''
        if old and (old.count(begin)!=1 or old.count(end)!=1 or old.index(end)<old.index(begin)):
            raise ValueError('Ambiguous manual sections in '+name)
        before, _, rest = old.partition(begin)
        new = before + begin+'\n'+text+end + (rest.partition(end)[2] if old else '\n')
        if old != new:
            changed.append(name)
            if not check:
                durable_bytes(path, new.encode())
    return changed


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=['render','check','pack','expand','review'])
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('ids', nargs='*')
    parser.add_argument('--progress',type=Path)
    parser.add_argument('--repo',type=Path)
    parser.add_argument('--pin',nargs=2)
    args = parser.parse_args()
    data = json.loads(args.snapshot.read_bytes())
    if args.operation in ('render','check'):
        if args.progress:
            data=progress(data,json.loads(args.progress.read_bytes()))
        changed = render(data,args.folder,args.operation=='check')
        print(json.dumps(changed))
        raise SystemExit(int(bool(changed) and args.operation=='check'))
    if args.operation=='review':
        result = archive_review(data,json.loads(Path(args.ids[0]).read_bytes()),args.folder)
    else:
        result = pack(data,args.ids,args.folder) if args.operation=='pack' else expand(data,args.folder,args.repo)
    if args.pin:
        result = pin(result,args.repo,*args.pin)
    print(json.dumps(result, sort_keys=True))

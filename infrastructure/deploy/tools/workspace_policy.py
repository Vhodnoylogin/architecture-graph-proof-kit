"""Read the versioned project policy without importing project code."""
from hashlib import sha256
import json
from workspace_layout import git
from federated_graph_sources import GitTree

DEFAULT = dict(media='private', successors=3, cleanup=[], review={}, products={})
EVENTS = {'start','end','defect-closed','release','manual'}
KINDS = {'temporary','build','diagnostic','qualification','dump','operation-backup'}


def unique(pairs):
    result = {}
    for k,v in pairs:
        if k in result:
            raise ValueError('Conflicting policy key '+k)
        result[k] = v
    return result


def rules(data, products, *, product=False):
    if not isinstance(data,dict) or not isinstance(data.get('review',{}),dict) or data.keys()-DEFAULT.keys() or product and 'products' in data:
        raise ValueError('Unknown policy or nested product rule')
    if data.get('media','private') not in ('git','git-lfs','private'):
        raise ValueError('Unsupported media strategy')
    n = data.get('successors',3)
    if type(n)!=int or n<1:
        raise ValueError('Expected positive published successor count')
    cleanup = data.get('cleanup',[])
    if not isinstance(cleanup,list) or not all(isinstance(k,str) for k in cleanup) or set(cleanup)-KINDS or len(set(cleanup))!=len(cleanup):
        raise ValueError('Cleanup is restricted to distinct disposable classes')
    for kind,event in data.get('review',{}).items():
        if kind not in KINDS or event not in EVENTS:
            raise ValueError('Invalid review trigger')
    for role,item in data.get('products',{}).items():
        if role not in products:
            raise ValueError('Unknown product '+role)
        rules(item,products,product=True)


def effective(layout, revision=None):
    from package_runtime import package_pins
    repo, pid = layout.paths['journal'], layout.project
    head = git(repo,'rev-parse','HEAD') if revision is None else revision
    tree = GitTree(repo,head)
    prefix = 'projects/'+pid+'/'
    name = prefix+'knowledge/lifecycle.json'
    body = tree.blob(name,optional=True)
    pointer = tree.blob(prefix+'index/dolt-head.json',optional=True)
    pins = package_pins(repo,head,pid)
    raw = {}
    oid = None
    if body is not None:
        doc = json.loads(body,object_pairs_hook=unique)
        if (set(doc)!={'version','project','api','rules'} or doc['project']!=pid
                or type(doc['version'])!=int or doc['version']<1 or type(doc['api'])!=int or doc['api']!=1):
            raise ValueError('Review project identity and lifecycle API version')
        raw = doc['rules']
        if not isinstance(raw,dict) or any(not isinstance(raw.get(k,{}),dict) for k in ['review','products']):
            raise ValueError('Expected policy mappings')
        rules(raw,layout.manifest['products'])
        oid = sha256(body).hexdigest()
    defaults = dict(DEFAULT,successors=layout.manifest.get('retention',{}).get('releases',3))
    resolved = {}
    for role in ['journal',*layout.manifest['products']]:
        overrides = raw.get('products',{}).get(role,{})
        values = {k:overrides.get(k,raw.get(k,v)) for k,v in defaults.items() if k!='products'}
        origins = {k: name+'#rules/products/'+role if k in overrides else name+'#rules' if k in raw
                   else 'manifest/retention' if k=='successors' and 'releases' in layout.manifest.get('retention',{})
                   else 'core' for k in values}
        resolved[role]=dict(values=values,origins=origins)
    approval = layout.machine.get('acceptedPolicy')
    if approval and approval!=oid:
        conflict='approved-policy-differs'
    elif oid and not approval:
        conflict='policy-not-reviewed'
    elif not pins:
        conflict='no-package-pin'
    else:
        conflict=None
    return dict(project=pid,commit=head,dolt=json.loads(pointer)['commit'] if pointer else None,
                packages=pins,policy=oid,conflict=conflict,version=doc['version'] if body else None,roles=resolved,
                accepted=bool(oid and approval==oid and pins and git(repo,'branch','--show-current')=='projects/'+pid
                              and git(repo,'rev-parse','HEAD')==head and not git(repo,'status','--porcelain','--',name)),
                repair='Restore the pinned journal and packages, review policy changes and activate the reviewed digest')


def published(history):
    """The project supplies an ordered, reviewed publication ledger."""
    seen = set()
    for item in history:
        if item['status']!='published' or item.get('prerelease',False) is not False or item.get('draft',False) is not False:
            continue
        label = item['release']
        if not isinstance(label,str) or not label.strip() or label in seen or not item.get('evidence'):
            raise ValueError('A published release needs a distinct label and supporting evidence')
        seen.add(label)
        yield label

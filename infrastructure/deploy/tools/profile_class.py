"""Deployment compiler. Clients replay the immutable wire document without compilation."""
from hashlib import sha256
import json
from workspace_layout import key

from role_contract import BASE

# Explicit defaults for substantive tasks. Concrete host limits and program names stay local.
CATALOG = {
    'everyday': ('small', {}, {'graph':['independent-tasks']}),
    'indie': ('small', {'critic':1,'utility':1}, {'utility':['regression-test']}),
    'enterprise': ('host', {'critic':2,'utility':1},
                   {'critic':['documentation-review','license-review'],
                    'history':['audit-trail'], 'utility':['provenance-inventory']}),
    'shrapnel': ('host', {'critic':1,'utility':1},
                 {'graph':['shared-platform','product-boundaries'],
                  'utility':['compatibility-matrix']}),
    'creative': ('host', {}, {'brain':['creative-direction'],'history':['variants']}),
    'writer': ('host', {'critic':1}, {'critic':['continuity'],'graph':['canon','chronology']}),
    'management': ('host', {'utility':1}, {'brain':['preserve-baseline'],
                   'utility':['detect-drift'],'history':['rollback']}),
}
PARENTS = {'writer':'creative'}
DOMAINS = {'writer':'writing'}


def plan(names):
    if not isinstance(names,list) or not names or not all(isinstance(n,str) and n in CATALOG for n in names):
        raise ValueError('Select known project profiles')
    names = sorted(set(names) | {PARENTS[n] for n in names if n in PARENTS})
    roles = {}
    for role,(floor,positions,capability) in BASE.items():
        caps = {capability}
        for name in names:
            _,minimum,extra = CATALOG[name]
            caps.update(extra.get(role,[]))
            floor = max(floor,minimum.get(role,0))
        roles[role] = dict(minimum=floor,positions=list(positions),capabilities=sorted(caps))
    return dict(version=1, profiles=names, roles=roles,
                resources='small' if any(CATALOG[n][0]=='small' for n in names) else 'host',
                domains=sorted({DOMAINS[n] for n in names if n in DOMAINS}))


def proposal(project,names):
    policy = plan(names)
    return dict(project=key(project), state='proposed', policy=policy,
                digest=sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest())



def configure(project, names, changes):
    doc = proposal(project,names)
    policy = doc['policy']
    for role,change in changes.items():
        if not {'reason','add'} <= set(change) <= {'reason','add','minimum'} or not isinstance(change['reason'],str) or not change['reason'].strip():
            raise ValueError('Explain each local capability extension')
        if not isinstance(change['add'],list) or not (change['add'] or change.get('minimum')):
            raise ValueError('List added capabilities')
        rule = policy['roles'][role]
        minimum = change.get('minimum',rule['minimum'])
        if type(minimum) != int or minimum < rule['minimum']:
            raise ValueError('Only strengthen defaults')
        rule['minimum'] = minimum
        rule['capabilities'] = sorted(set(rule['capabilities']) | {key(c) for c in change['add']})
    doc['digest'] = sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()
    from role_profiles import parse
    return parse(json.dumps(doc),project)

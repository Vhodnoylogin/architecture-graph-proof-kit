"""Portable deployment requirements. Assignment is a proposal, never an execution grant."""
from hashlib import sha256
import json
from workspace_layout import key
from workspace_policy import unique

FILE = 'architecture/role-plan.json'
from role_contract import BASE

# Compatibility API. A client reading a pinned profile needs no catalog.
def __getattr__(name):
    if name in ('CATALOG','PARENTS','DOMAINS','proposal','plan'):
        import profile_class
        return getattr(profile_class,name)
    raise AttributeError(name)


def parse(raw,project):
    doc = json.loads(raw,object_pairs_hook=unique)
    policy = doc['policy']
    if (set(doc) != {'policy','project','state','digest'} or doc['project'] != project
            or doc['state'] not in ('adopted','proposed')
            or doc['digest'] != sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()
            or set(policy) != {'version','profiles','resources','roles','domains'}
            or type(policy['version']) is not int or policy['version'] != 1
            or policy['resources'] not in ('small','host') or not policy['profiles']
            or set(policy['roles']) != set(BASE)):
        raise ValueError('Review role policy version, identity or drift')
    # Version 1 wire contract is independent of the current template catalog.
    def identifiers(values):
        return (isinstance(values,list) and len(values) <= 64
                and values == sorted({key(v) for v in values}))
    if not identifiers(policy['profiles']) or not identifiers(policy['domains']):
        raise ValueError('Invalid profile list')
    for role,(floor,positions,_) in BASE.items():
        rule = policy['roles'][role]
        limit = 0 if role == 'free' else (1 if floor else 64)
        if (set(rule) != {'positions','minimum','capabilities'}
                or rule['positions'] != positions or type(rule['minimum']) is not int
                or not floor <= rule['minimum'] <= limit or not rule['capabilities']
                or not identifiers(rule['capabilities']) or BASE[role][2] not in rule['capabilities']):
            raise ValueError('Invalid role contract: '+role)
    return doc


def assign(policy,candidates,*,delegate=False):
    """Maximum matching of mandatory seats, keeping the lead ahead of optional delegation."""
    pool = {}
    for item in candidates:
        name = key(item['id'])
        caps = item['capabilities']
        if name in pool or not isinstance(caps,list) or not all(isinstance(c,str) for c in caps):
            raise ValueError('Require unique candidate identities and explicit capabilities')
        pool[name] = item
    roles = policy['roles']
    held = {}

    def fill(seat,seen):
        rule = roles[seat[0]]
        for pos in rule['positions']:
            for name,item in pool.items():
                if (name in seen or item['position'] != pos or
                        not set(rule['capabilities']).issubset(item['capabilities'])):
                    continue
                seen.add(name)
                if name not in held or fill(held[name],seen):
                    held[name] = seat
                    return True
        return False

    result = {role:[] for role in BASE}
    for role in BASE:
        if role != 'free' or delegate is True:
            for i in range(roles[role]['minimum']):
                fill((role,i),set())
    for name,(role,_) in held.items():
        result[role].append(name)
    return result


def assess(policy,candidates,required=()):
    from copy import deepcopy
    policy = deepcopy(policy)
    for name in required:
        if name not in BASE or name == 'free':
            raise ValueError('Unknown or explicitly delegated role')
        rule = policy['roles'][name]
        rule['minimum'] = max(1,rule['minimum'])
    allocation = assign(policy,candidates)
    missing = {name:rule['minimum']-len(allocation[name]) for name,rule in policy['roles'].items()
               if len(allocation[name]) < rule['minimum']}
    return dict(status='proposal',allocation=allocation,missing=missing)

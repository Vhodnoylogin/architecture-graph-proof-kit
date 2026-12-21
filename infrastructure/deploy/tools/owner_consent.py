"""Owner consent levels (feature) of the architecture toolkit (product).

The trusted host port is injected by the runtime and owns atomicity: it
authenticates the event binding, enforces scope and revocation, preserves
provenance, rechecks authorization at CAS even if commit_epoch is called
directly, invalidates grants on transition, and rejects replay and rollback.
"""

import re


def consent_errors(a, b, c, d):
    total = 0
    for x in (a, b, c, d):
        if type(x) is not int or x < 0:
            raise ValueError('consent_errors: strict nonnegative int required')
        total += x
    return total


def validate_policy(p):
    if type(p) is not dict:
        raise ValueError('policy must be a dict')
    keys = {'instance', 'product', 'owner', 'profile', 'scope',
            'digest', 'level', 'epoch', 'workflow'}
    if set(p) != keys:
        raise ValueError('policy keys must match exactly')
    for field in ('instance', 'product', 'owner', 'profile', 'scope'):
        v = p[field]
        if type(v) is not str or v == '' or v != v.strip():
            raise ValueError('policy %s must be a strict nonblank string' % field)
    if type(p['digest']) is not str or re.fullmatch(r'[0-9a-f]{64}', p['digest']) is None:
        raise ValueError('digest must be lowercase hex64')
    if type(p['level']) is not int or not (1 <= p['level'] <= 3):
        raise ValueError('level must be a strict int 1..3')
    if type(p['epoch']) is not int or p['epoch'] < 0:
        raise ValueError('epoch must be a strict int >= 0')
    if type(p['workflow']) is not int or p['workflow'] != 4:
        raise ValueError('workflow must be the strict int 4')
    return p


def enforce_floor(p, floor):
    validate_policy(p)
    if type(floor) is not int or not (1 <= floor <= p['level']):
        raise ValueError('floor must be a strict int within 1..level')


def verify_owner(host, p):
    if host.owner(p) is not True:
        raise ValueError('verify_owner: owner check failed')


def read_epoch(host):
    p = host.read()
    enforce_floor(p, host.floor())
    verify_owner(host, p)
    return p


def preview(old, new):
    validate_policy(old)
    validate_policy(new)
    identityErrors = int(old['owner'] != new['owner'])
    scopeErrors = int(old['instance'] != new['instance']) + int(old['product'] != new['product'])
    policyErrors = int(old['workflow'] != new['workflow'])
    epochErrors = int(new['epoch'] != old['epoch'] + 1)
    total = consent_errors(identityErrors, scopeErrors, policyErrors, epochErrors)
    if total != 0:
        raise ValueError('preview: %d consent error(s)' % total)
    if new['level'] == 2:
        return 'mandate'
    if new['level'] == 3:
        return 'baseline'
    return 'chat' if old['level'] == 1 else 'exit'


def verify_event(host, event, p, action):
    if host.direct(event, p, action) is not True:
        raise ValueError('verify_event: direct binding required')


def verify_envelope(host, event, old, new, kind):
    if host.signed(event, old, new, kind) is not True:
        raise ValueError('verify_envelope: signed envelope required')


def validate_mandate(host, event, p, action):
    if host.permitted(event, p, action) is not True:
        raise ValueError('validate_mandate: mandate not permitted')


def record_request(event):
    if type(event) is not dict:
        raise ValueError('record_request: event must be a dict')
    rid = event.get('id')
    if type(rid) is not str or re.fullmatch(r'[0-9a-f]{64}', rid) is None:
        raise ValueError('record_request: id must be lowercase hex64')
    return rid


def commit_epoch(host, event, old, new):
    current = host.read()
    validate_policy(current)
    verify_owner(host, current)
    validate_policy(old)
    if current != old:
        raise ValueError('commit_epoch: current epoch differs from old')
    kind = preview(old, new)
    floor = host.floor()
    enforce_floor(new, floor)
    verify_owner(host, new)
    record_request(event)
    legacy = host.legacy(old)
    if legacy is True:
        enforce_floor(old, floor)
        if old['epoch'] != 0 or old['level'] != 3 or kind != 'exit':
            raise ValueError('Invalid legacy migration')
        verify_event(host, event, old, 'migrate')
        verify_envelope(host, event, old, new, kind)
        if host.qualified(event, old, new) is not True:
            raise ValueError('Legacy migration requires qualification')
    elif legacy is False:
        if old['level'] < floor and kind not in ('mandate', 'baseline'):
            raise ValueError('Recovery requires mandate or baseline')
        if kind == 'chat':
            verify_event(host, event, new, 'transition')
        else:
            verify_envelope(host, event, old, new, kind)
        if kind == 'mandate':
            validate_mandate(host, event, new, 'transition')
    else:
        raise ValueError('Unknown legacy status')
    if host.cas(old, new, event) is not True:
        raise ValueError('commit_epoch: CAS rejected')
    return new


def transition(host, event, new):
    with host.lock():
        p = host.read()
        validate_policy(p)
        verify_owner(host, p)
        enforce_floor(new, host.floor())
        record_request(event)
        if host.legacy(p) is not False:
            raise ValueError('transition: legacy must be False')
        k = preview(p, new)
        if k == 'chat':
            verify_event(host, event, new, 'transition')
        else:
            verify_envelope(host, event, p, new, k)
        if k == 'mandate':
            validate_mandate(host, event, new, 'transition')
        return commit_epoch(host, event, p, new)


def migrate_legacy(host, event, new):
    with host.lock():
        p = read_epoch(host)
        record_request(event)
        if host.legacy(p) is not True:
            raise ValueError('migrate_legacy: legacy must be True')
        if p['epoch'] != 0 or p['level'] != 3 or preview(p, new) != 'exit':
            raise ValueError('migrate_legacy: epoch0 level3 exit migration required')
        verify_event(host, event, p, 'migrate')
        verify_envelope(host, event, p, new, 'exit')
        if host.qualified(event, p, new) is not True:
            raise ValueError('migrate_legacy: host qualification required')
        return commit_epoch(host, event, p, new)


def authorize(host, event, action):
    with host.lock():
        p = read_epoch(host)
        record_request(event)
        if action not in ('develop', 'document'):
            raise ValueError('authorize: action not allowed')
        if p['level'] == 1:
            verify_event(host, event, p, action)
        elif p['level'] == 2:
            validate_mandate(host, event, p, action)
        else:
            verify_envelope(host, event, p, p, 'baseline')
        if host.issue(p, event, action) is not True:
            raise ValueError('authorize: issue rejected')
        return p


def current_grant(host, task, action, *, selection=None):
    """Admit against the current protected selection; scope is a 64-char lowercase hex digest."""
    with host.lock():
        p = read_epoch(host)
        if type(task) is not str or not task or task != task.strip():
            raise ValueError('current_grant: invalid task')
        if action not in ('develop', 'document'):
            raise ValueError('current_grant: action not allowed')
        if host.current(p, task, action) is not True:
            raise ValueError('current_grant: no current grant')
        if selection is not None:
            if type(selection) is not dict:
                raise ValueError('current_grant: invalid selection')
            if set(selection) != {'instance', 'product', 'owner', 'epoch', 'workflow', 'scope'}:
                raise ValueError('current_grant: invalid selection fields')
            for k in ('instance', 'product', 'owner', 'epoch', 'workflow'):
                if type(selection[k]) is not type(p[k]) or selection[k] != p[k]:
                    raise ValueError('current_grant: selection mismatch')
            scope = selection['scope']
            if type(scope) is not str or re.fullmatch(r'[0-9a-f]{64}', scope) is None:
                raise ValueError('current_grant: invalid scope')
            if host.bound(p, task, action, selection) is not True:
                raise ValueError('current_grant: no current binding')
        return p


def revoke(host, event):
    with host.lock():
        p = read_epoch(host)
        record_request(event)
        verify_envelope(host, event, p, p, 'revoke')
        if host.revoke(p, event) is not True:
            raise ValueError('revoke: revocation rejected')
        return p

"""Observe output from the selected project hook. No background task or chat control."""
from hashlib import sha256
from pathlib import Path
import re
import uuid

from resource_manager import host_state
from workspace_layout import active, child, direct, git, read, session_issue, write


def identity(value):
    if not isinstance(value,str) or not value.strip() or len(value)>256:
        raise ValueError('Use a nonempty session ID')
    return sha256(value.encode()).hexdigest()


def transition(layout, current, clients):
    """Inherit hashed session keys unless the caller supplies a replacement."""
    if clients is not None:
        return expected(layout, clients)
    saved = current.get('expectedClients', {})
    if not isinstance(saved, dict) or any(
            not isinstance(k, str) or not re.fullmatch('[0-9a-f]{64}', k) for k in saved):
        raise ValueError('Invalid session digest. Supply a replacement clients map')
    return _validated(layout, saved, lambda digest: digest)


def expected(layout, clients):
    return _validated(layout, clients, identity)


def _validated(layout, clients, encode):
    if not isinstance(clients,dict):
        raise ValueError('Map each client session to its product or journal subject')
    result = {}
    for session, subject in clients.items():
        if not isinstance(subject,str) or not (subject in layout.manifest['products']
                or subject.startswith('@journal/') and len(subject)>9):
            raise ValueError('Unknown migration subject. Review the destination and supply a replacement clients map')
        result[encode(session)] = subject
    return result


def registry(project):
    return read(direct(host_state()/'workspaces'/(project+'.json')))


def receipt(layout, route, key):
    epoch = str(uuid.UUID(route['activationId']))
    return child(layout.paths['state'],'client-prompts/'+epoch+'/'+key+'.json')


def observe(repo, project, data, context):
    """Called only for rendered prompt context under the shared route lease."""
    if not data.get('cwd') or not data.get('session_id') or not context:
        return
    layout = active(project)
    if not layout or layout.paths['journal']!=Path(repo).resolve():
        return
    route = registry(project)
    key = identity(data['session_id'])
    if key not in route.get('expectedClients',{}):
        return
    subject = route['expectedClients'][key]
    if context['product']!=subject or session_issue(repo,project,cwd=data['cwd']):
        return
    path = receipt(layout,route,key)
    write(path,dict(activation=route['activationId'],session=key,subject=subject,
                    journal=context['journalCommit'],generation=context['generation'],
                    product=context.get('pinnedProductCommit')))


def status(layout):
    from workspace_storage import route_lease
    from federated_graph import local_store
    with route_lease(layout.project):
        layout.require_current()
        route = registry(layout.project)
        roster = route.get('expectedClients',{})
        repo = layout.paths['journal']
        head = git(repo,'rev-parse','HEAD')
        store = local_store(repo,layout.project,layout.paths.get('graph'))
        generation = store.current()
        saved = store.get(generation) if generation else {}
        pins = {r['id']:r['commit'] for r in saved.get('graph',{}).get('sources',{}).get('products',[])}
        rows = []
        for key,subject in sorted(roster.items()):
            path = receipt(layout,route,key)
            value = read(path) if path.is_file() else None
            pin = None if subject.startswith('@journal/') else git(layout.paths[subject],'rev-parse','HEAD')
            match = (value == dict(activation=route['activationId'],session=key,subject=subject,
                                   journal=head,generation=generation,product=pin)
                     and saved.get('journalCommit')==head and (pin is None or pins.get(subject)==pin))
            rows.append(dict(session=key,subject=subject,
                             state='observed' if match else 'pending' if value is None else 'stale'))
        return dict(project=layout.project,root=str(layout.root),clients=rows,
                    status='unconfigured' if not rows else 'observed' if all(
                        row['state']=='observed' for row in rows) else 'awaiting-prompts',
                    evidence='prompt-hook-output-only',clientTrust='verify-in-client')

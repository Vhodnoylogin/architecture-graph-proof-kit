"""Run local proposal checks for a task without executing or approving the returned code."""
from argparse import Namespace
from importlib import import_module
import subprocess
from uuid import uuid4

from workspace_layout import child,digest,direct,git,read,write


def profiles(layout):
    cli = import_module('local-agents')
    config = layout.machine['agents']
    host = direct(config['host'])
    if digest(host)!=config['sha256']:
        raise ValueError('Review the updated machine agent binding')
    policy = layout.manifest.get('agents',{})
    recipe = cli.RECIPE_FILE
    if 'recipe' in policy:
        recipe = child(layout.paths['journal'],'projects/'+layout.project+'/'+policy['recipe'])
        if digest(recipe)!=policy['sha256']:
            raise ValueError('Review the updated portable recipe')
    return cli,recipe,host


def doctor(layout):
    cli,recipe,host = profiles(layout)
    return dict(kind='availability',inference=False,report=cli.doctor_report(recipe,host))


def inspect(directory,request):
    file = child(directory,'receipt.json')
    doc = read(file)
    if (doc['id']!=directory.name or doc['taskSha256']!=digest(request)
            or doc['baseline']!=read(request)['baseline'] or doc['product']!=read(request)['product']):
        raise ValueError('Local agent receipt belongs to a different task or revision')
    if any(digest(child(directory,k))!=v for k,v in doc['artifacts'].items()):
        raise ValueError('Local agent artifact hash mismatch')
    state = doc['status']
    stages = {k:v['status'] for k,v in doc['stages'].items()}
    if state in ('pending-review','revision-requested'):
        if not {'critic-response.json','lean-receipt.json','development-proposal.json',
                'researcher-response.json','developer-response.json','task.json'} <= doc['artifacts'].keys():
            raise ValueError('Missing role evidence')
        execution = read(child(directory,'execution.json'))
        proof = read(child(directory,'lean-receipt.json'))
        critique = read(child(directory,'critic-response.json'))
        if (execution['receiptSha256']!=digest(file) or proof['status']!='verified'
                or proof.get('negativeControlRejected') is not True
                or critique['verdict']!=('ready' if state=='pending-review' else 'revise')
                or stages!={k:'completed' for k in ('researcher','lean','developer','critic')}):
            raise ValueError('Incomplete local review chain')
    return dict(id=doc['id'],status=state,stages=stages,product=doc['product'],commit=doc['baseline'],
                receipt=digest(file),request=doc['taskSha256'],acceptance=False)


def review(task,request,*,retry=False):
    """Persist intent first. Explicit retry never overwrites an incomplete attempt."""
    with task.locked():
        state = task.load()
        if state['phase']!='active' or state.get('request'):
            raise ValueError('Use an active unsealed task')
        role = request['product']
        if role not in state['products']:
            raise ValueError('Read context for the assigned product')
        layout = task.layout
        checkout = layout.paths[role]
        pin = state['context']['contexts'][role]['commit']
        if request['baseline']!=pin or git(checkout,'rev-parse','HEAD')!=pin:
            raise ValueError('Refresh the task source pin first')
        from workspace_task import fingerprint
        token = fingerprint(request)
        prior = state.setdefault('reviews',{}).get(token)
        if prior and not retry:
            return recover(task,state,token)
        uid = uuid4().hex
        base = child(layout.paths['recovery'],'agent-runs/'+state['instance']+'/'+uid)
        source = child(base,'request.json')
        write(source,request)
        if prior:
            state.setdefault('previousReviews',[]).append(prior)
        state['reviews'][token]=dict(attempt=uid,product=role,status='starting',acceptance=False)
        task.save(state)
        try:
            cli,recipe,host = profiles(layout)
            cli.run(Namespace(task=source,checkout=checkout,runs=base,recipe=recipe,host=host))
        except (ValueError,RuntimeError,KeyError,OSError,subprocess.SubprocessError) as exc:
            state['reviews'][token].update(status='unavailable',reason=type(exc).__name__)
            task.save(state)
            raise
        return recover(task,state,token)


def recover(task,state,token):
    item = state['reviews'][token]
    base = child(task.layout.paths['recovery'],'agent-runs/'+state['instance']+'/'+item['attempt'])
    request = child(base,'request.json')
    from workspace_task import fingerprint
    if fingerprint(read(request))!=token:
        raise ValueError('Review request changed')
    candidates = list(child(base,read(request)['id']).glob('*/receipt.json'))
    if len(candidates)!=1:
        return dict(item,repair='Review configuration and retry explicitly')
    info = inspect(direct(candidates[0].parent),request)
    if item.get('receipt') and item['receipt']!=info['receipt'] and item['status']!='running':
        raise ValueError('Terminal receipt changed')
    item.update(info)
    task.save(state)
    return item

"""Run local proposal checks for a task without executing or approving the returned code."""
from argparse import Namespace
from importlib import import_module
import subprocess
from uuid import uuid4
from storage_io import filesystem_path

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
    fields = {}
    if 'criticRetry' in doc:
        fields['criticRetry']=doc['criticRetry']
    if state in ('pending-review','revision-requested'):
        from agent_capture import checked_receipt
        cli=import_module('local-agents')
        execution=cli.read_object(child(directory,'execution.json'))
        recipe=cli.portable_recipe(execution['recipe'])
        if execution['receiptSha256']!=digest(file) or checked_receipt(file,recipe=recipe,require_journal=False)!=doc:
            raise ValueError('Incomplete local review chain')
    if (state in ('interrupted','blocked') and stages.get('critic')=='blocked'
            and all(stages.get(k)=='completed' for k in ('researcher','lean','developer'))):
        fields['repair']='Repeat review with the same request and retry set to critic'
    return dict(id=doc['id'],status=state,stages=stages,product=doc['product'],commit=doc['baseline'],
                receipt=digest(file),request=doc['taskSha256'],acceptance=False,**fields)


def review(task,request,*,retry=False):
    """Persist intent first. Explicit retry never overwrites an incomplete attempt."""
    if type(retry) is not bool and retry!='critic':
        raise ValueError('Select a boolean retry or critic')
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
        from workflow_entry import policies,validate
        from product_source_graph import _supporting_path
        from pathlib import PurePosixPath
        names=[n for n in request.get('allowedChanges',[]) if not _supporting_path(PurePosixPath(n))]
        if names and policies(layout.paths['journal'],layout.project).get(role,{}).get('workflow',1)>=3:
            validate(layout,state,role,checkout,names)
        token = fingerprint(request)
        prior = state.setdefault('reviews',{}).get(token)
        if prior and not retry:
            return recover(task,state,token)
        options = {}
        if retry=='critic':
            if not prior:
                raise ValueError('No retained attempt for this exact request')
            prior = recover(task,state,token)
            if prior['status'] not in ('blocked','interrupted') or prior.get('stages',{}).get('critic')!='blocked':
                raise ValueError('Only an attempt stopped at the critic can resume')
            previous = _base(task,state,prior['attempt'])
            receipt = child(previous,request['id']+'/'+prior['id']+'/receipt.json')
            options = dict(retry_critic=receipt,receipt_sha256=prior['receipt'])
        uid = uuid4().hex
        base = _base(task,state,uid)
        source = child(base,'request.json')
        write(source,request)
        if prior:
            state.setdefault('previousReviews',[]).append(prior)
        state['reviews'][token]=dict(attempt=uid,product=role,status='starting',acceptance=False)
        if options:
            state['reviews'][token]['retryOf']=prior['receipt']
        task.save(state)
        try:
            cli,recipe,host = profiles(layout)
            cli.run(Namespace(task=source,checkout=checkout,runs=base,recipe=recipe,host=host,**options))
        except (ValueError,RuntimeError,KeyError,OSError,subprocess.SubprocessError) as exc:
            state['reviews'][token].update(status='unavailable',reason=type(exc).__name__)
            if options:
                failed = state['reviews'][token]
                state['reviews'][token] = state['previousReviews'].pop()
                state['previousReviews'].append(failed)
            task.save(state)
            raise
        return recover(task,state,token)


def _base(task,state,attempt):
    root=filesystem_path(task.layout.paths['recovery'])
    return child(root,'agent-runs/'+state['instance']+'/'+attempt)


def recover(task,state,token):
    item = state['reviews'][token]
    base = _base(task,state,item['attempt'])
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
    if info['status'] in ('pending-review','revision-requested'):
        if item.get('retryOf')!=info.get('criticRetry',{}).get('receiptSha256'):
            raise ValueError('Review result came from another attempt')
    item.update(info)
    if (item.get('retryOf') and 'criticRetry' not in info
            and info['status'] in ('blocked','interrupted','stale')):
        # A stale checkout or an incompatible contract prevented the new
        # critique. Keep the last usable attempt selected for recovery.
        prior=state['previousReviews'][-1]
        if prior.get('receipt')!=item['retryOf']:
            raise ValueError('Original review is missing')
        state['reviews'][token]=prior
        state['previousReviews'][-1]=item
    task.save(state)
    return item

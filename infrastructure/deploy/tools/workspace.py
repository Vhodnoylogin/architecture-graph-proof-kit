"""Deploy, inspect and run a configured workspace. All operations are local."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from local_execution import require_local_execution
from workspace_layout import Layout, direct, read
from workspace_monitor import report
from workspace_storage import grouped_history, release_view, trim_cache
from workspace_task import Task


def notify(task, session, operation, result, before):
    """Telemetry uses the actual Codex session and call, never an arbitrary --session."""
    import chat_activity
    import sqlite3
    from contextlib import suppress
    if session != os.getenv('CODEX_THREAD_ID') or not os.getenv('CODEX_TOOL_CALL_ID'):
        return
    data = dict(session_id=session,turn_id=os.getenv('CODEX_TURN_ID'),
                tool_use_id=os.getenv('CODEX_TOOL_CALL_ID'))
    journal = task.layout.paths['journal']
    project = task.layout.project
    with suppress(OSError,ValueError,KeyError,TypeError,RuntimeError,sqlite3.Error):
        def event(kind,**values):
            chat_activity.observe(journal,project,'codex',data,kind,result=values)
        state = task.load()
        if state['phase']=='starting':
            return
        event('workspace',task=task.id,event=operation if operation!='end' or state['phase']=='done' else 'retained')
        if operation in ('start','resume') and state['phase']=='active':
            context = state['context']
            for role,view in context['contexts'].items():
                event('context',product=view['product'] if role=='journal' else role,
                      generation=context['generation'],journalCommit=context['journal'],
                      pinnedProductCommit=view.get('commit'))
        if operation in ('checkpoint','end') and state.get('verified') and not before.get('verified'):
            from workspace_task import fingerprint
            for role,pin in state.get('applied',{}).items():
                event('result',product=role,productCommit=state['base'][role],
                      observation='task-'+state['instance']+'-'+fingerprint(role)[:8],
                      status='checkpoint-written' if role not in before.get('applied',{}) else 'readback',
                      persistence='saved',journalCommit=state['savedJournal'])
            if not state['products']:
                event('result',product='@journal/'+project,observation=state['verified']['journal'],
                      status='readback',persistence='saved',journalCommit=state['savedJournal'])


def command(args):
    require_local_execution()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--project')
    cli.add_argument('--manifest',type=Path)
    cli.add_argument('--machine',type=Path)
    cli.add_argument('--session',default=os.getenv('CODEX_THREAD_ID'))
    cli.add_argument('--task')
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--all-sessions',action='store_true')
    cli.add_argument('--input',type=Path)
    cli.add_argument('operation',choices=['bootstrap','description','tool-roles','transaction','questionnaire','role-run','project-architecture','enroll-product','claim','workflow-readiness','owner-review','owner-register','retain-revision','proof-debt','preflight','objects','retention-review','effective','import-local','operation','inspect-links','deploy','audit','activate','stage-upgrade','stage-relocation','switch','replace-client','client-context','migration-status','assignment','test-design','test-create','test-author','test-return','test-review','test-vectors','test-history','test-code','start','resume','status','register','run','resource','recheck','checkpoint','end',
                                         'monitor','doctor','review','transport','promote','pool','cache','fold','media','temporary'])
    opts = cli.parse_args(args)
    if opts.all_sessions and (opts.operation!='temporary' or not opts.project):
        raise ValueError('Use --all-sessions with --project <id> temporary')
    if opts.operation == 'bootstrap':
        from workspace_layout import bootstrap
        if not opts.project or not opts.input or not opts.apply:
            raise ValueError('Provide project, input with root and products, and --apply')
        spec = read(opts.input.absolute())
        return bootstrap(spec['root'],opts.project,spec.get('products',[]))
    if opts.project:
        from workspace_layout import active
        if opts.manifest or opts.machine or opts.operation not in ('description','tool-roles','transaction','questionnaire','role-run','project-architecture','enroll-product','claim','workflow-readiness','owner-review','owner-register','assignment','retain-revision','proof-debt','preflight','start','resume','status','end','checkpoint','objects','retention-review','effective','temporary','media','monitor','replace-client','client-context','migration-status'):
            raise ValueError('Use a supported active project operation or provide manifest and machine')
        layout = active(opts.project)
        if not layout:
            raise ValueError('No active workspace. Read the project map and deployment settings')
    elif opts.manifest and opts.machine:
        layout = Layout(read(opts.manifest.absolute()),read(opts.machine.absolute()))
    else:
        raise ValueError('Use --project for inventory or provide --manifest and --machine')
    op = opts.operation
    spec = read(opts.input.absolute()) if opts.input else {}
    if op=='client-context':
        from workspace_clients import registered_context
        if not opts.project or opts.session != os.getenv('CODEX_THREAD_ID') or spec or opts.apply:
            raise ValueError('Use the current registered Codex session and active project')
        return registered_context(layout, opts.session)
    if op=='questionnaire':
        from questionnaire import questionnaire
        if not opts.project or os.getenv('CODEX_THREAD_ID',opts.session)!=opts.session:
            raise ValueError('Use the active project and current session')
        return questionnaire(Task(layout,opts.task,opts.session),spec,opts.apply)
    if op=='role-run':
        from role_runtime import dispatch
        if not opts.project or not os.getenv('CODEX_THREAD_ID',opts.session) == opts.session:
            raise ValueError('Use the active project and current session')
        return dispatch(Task(layout,opts.task,opts.session),spec,opts.apply)
    if op=='tool-roles':
        from tool_roles import qualify,report
        return qualify(layout,spec,opts.apply) if spec else report(layout)
    if op == 'transaction':
        from task_journal import owner, transact
        task = owner(layout.paths['journal'],layout.project,spec['product'],opts.task)
        if not task or task.session != opts.session:
            raise ValueError('Use the current managed client session')
        if 'withdraw' in spec and opts.apply:
            from task_journal import withdraw
            return withdraw(task,spec['withdraw'],spec['reason'])
        return transact(task,spec,opts.apply)
    if op == 'project-architecture':
        from project_architecture import resolve
        from workspace_layout import git
        repo = layout.paths['journal']
        result = resolve(repo, layout.project, git(repo, 'rev-parse', 'HEAD'))
        if spec and 'candidates' in spec:
            from role_profiles import assess
            if not result.get('rolePlan'):
                raise ValueError('Prepare a project role plan before assessment')
            result['assessment'] = assess(result['rolePlan']['policy'],spec['candidates'],spec.get('required',[]))
        return result
    if op == 'enroll-product':
        from product_intake import enroll
        return enroll(layout,opts.session,opts.task,spec,opts.apply)
    if op == 'claim':
        from workspace_claims import reserve
        if not opts.task or not spec.get('paths'):
            raise ValueError('Supply the task and paths')
        with Task(layout,opts.task,opts.session).locked():
            return reserve(layout,opts.session,[layout.root/path for path in spec['paths']],
                           task=opts.task,release=spec.get('release',False))
    if op in ('workflow-readiness','owner-review','owner-register'):
        from product_baselines import operation
        result = operation(layout,op,spec,opts.apply)
        if op == 'workflow-readiness' and spec:
            if opts.apply:
                raise ValueError('workflow-readiness preview is read-only')
            if not isinstance(spec, dict):
                raise ValueError('workflow-readiness preview requires an object spec')
            if set(spec) != {'product','target'}:
                raise ValueError('workflow-readiness preview requires exactly product and target')
            product = spec['product']
            target = spec['target']
            if not isinstance(product, str):
                raise ValueError('product must be a string')
            if isinstance(target, bool) or not isinstance(target, int) or target not in (1,2,3):
                raise ValueError('target must be an integer in 1..3')
            products = result.get('products') if isinstance(result, dict) else None
            entry = products.get(product) if isinstance(products, dict) else None
            if not isinstance(entry, dict):
                raise ValueError('unknown product')
            if (entry.get('status') != 'ready'
                    or entry.get('source') != 'signed-product'
                    or entry.get('workflow') != 4
                    or entry.get('approval') != 'approved'):
                raise ValueError('product is not an approved active legacy signed baseline')
            consent = entry.get('consent')
            if not isinstance(consent, dict):
                raise ValueError('product consent is missing')
            if (consent.get('mode') != 'signed-baseline'
                    or type(consent.get('level')) is not int
                    or consent.get('level') != 3
                    or consent.get('technicalWorkflow') != 4):
                raise ValueError('product consent is not a signed legacy baseline level 3')
            source_level = consent['level']
            required_evidence = {1:'signed-exit',2:None,3:'signed-baseline'}
            route = {1:'migration-needs-trusted-host',2:'no-direct-legacy-route',3:'keep-signed-baseline'}[target]
            return dict(result, consentPreview=dict(
                product=product,
                sourceLevel=source_level,
                targetLevel=target,
                requiredEvidence=required_evidence[target],
                route=route,
                signatureRequested=False,
                workflow=entry['workflow'],
                activation=False,
                affectedProducts=[product],
                authorized=False,
                reportFloor=None,
                revokedGrants=None,
                outstandingTasks=None,
                unchecked=['profile-floor','authenticated-owner','scope','epoch','qualification','revoked-grants','outstanding-tasks','installation'],
            ))
        return result
    if op == 'proof-debt':
        from workflow_entry import deferred
        return [row for p in layout.manifest['products'] for row in deferred(layout,p)]
    if op == 'objects':
        from workspace_objects import objects
        return objects(layout,apply=opts.apply,**spec)
    if op == 'retention-review':
        from workspace_operations import review
        return review(layout,apply=opts.apply,**spec)
    if op == 'effective':
        from workspace_policy import effective
        try:
            return effective(layout,**spec)
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
            return dict(status='pending',conflict=str(exc),repair='Restore the journal pin and review the lifecycle rules')
    if op == 'inspect-links':
        from workspace_isolation import inspect_links
        from workspace_upgrade import _independent
        original = Layout(spec.get('originalManifest', layout.manifest), spec['originalMachine'])
        _independent(original,layout)
        return inspect_links(original,layout,report=True)
    if op in ('deploy','audit','activate','switch','migration-status','stage-upgrade','stage-relocation'):
        from product_baselines import inspect
        def observed(result):
            if not isinstance(result,dict):
                return result
            from tool_roles import report
            roles=report(layout)
            if roles:
                result=dict(result,toolRoles=roles)
            return dict(result,workflowReadiness=inspect(layout.paths['journal'],layout.project,
                                                        layout.manifest['products']))
    if op == 'deploy':
        return observed(layout.deploy()) if opts.apply else layout.paths
    if op == 'audit':
        return observed(layout.audit())
    if op in ('stage-upgrade','stage-relocation'):
        from workspace_upgrade import stage
        return observed(stage(layout,apply=opts.apply,relocate=op=='stage-relocation',**spec))
    if op == 'replace-client':
        from workspace_clients import replace_client
        return replace_client(layout,apply=opts.apply,**spec)
    if op == 'migration-status':
        from workspace_clients import status
        return observed(status(layout,**spec))
    if op == 'switch':
        from workspace_upgrade import switch
        result = switch(layout,apply=opts.apply,**spec)
        if spec.get('direction')=='rollback':
            layout = Layout(spec.get('originalManifest',layout.manifest),spec['originalMachine'])
        return observed(result)
    if op == 'activate':
        if 'clients' in spec:
            from workspace_clients import expected
            if set(spec)-{'clients','previous'}:
                raise ValueError('Use clients and an optional previous activation')
            roster = expected(layout,spec['clients'])
            if not opts.apply:
                return dict(layout.audit(),expectedClients=roster)
            return observed(layout.activate(spec.get('previous'),clients=spec['clients']))
        return observed(layout.activate(spec) if opts.apply else layout.audit())
    if op == 'doctor':
        from workspace_review import doctor
        return doctor(layout)
    if op in ('transport','promote','cache'):
        from workspace_storage import route_lease
        with route_lease(layout.project,exclusive=opts.apply and op!='cache'):
            if opts.apply:
                layout.require_current()
            return storage_command(layout,op,spec,opts.apply)
    if op == 'temporary':
        from workspace_inventory import inventory
        return inventory(layout,opts.session,apply=opts.apply,selected=opts.task,project=opts.all_sessions)
    if op == 'media':
        from workspace_media import maintenance
        return maintenance(layout,opts.apply)
    if op == 'pool':
        from workspace_pool import Pool
        pool=Pool(layout,spec['product'])
        if 'retire' in spec:
            from workspace_storage import route_lease
            from workspace_checkpoint import writer
            with route_lease(layout.project,exclusive=True),writer(layout.project):
                layout.require_current()
                if any(read(f)['phase']!='done' for f in direct(layout.paths['state']/'tasks').glob('*.json')):
                    raise ValueError('Wait for project tasks')
                from workspace_task import scope
                from federated_graph import local_store
                from workspace_storage import reference_index
                view=scope(layout,[spec['product']])
                graph=local_store(layout.paths['journal'],layout.project,layout.paths.get('graph')).get(view['generation'])['graph']
                if spec['retire'].casefold() in reference_index(graph)[1] or layout.audit()['issues']:
                    raise ValueError('Review checkout references or stale bindings')
                return pool.retire(spec['retire'],apply=opts.apply,preview=spec.get('preview'))
        return pool.report()
    if op == 'monitor':
        return report(layout,opts.session)
    if op == 'fold':
        project = grouped_history if spec.get('group') else release_view
        return project(spec['releases'],layout.manifest.get('retention',{}).get('releases',3),
                            spec.get('protected',[]))
    task = Task(layout,opts.task,opts.session)
    if op == 'description':
        from product_description import operation
        return operation(task,spec,opts.apply)
    before = task.load() if op in ('end','checkpoint') else {}
    result = task_command(task,op,spec,opts)
    if op in ('start','resume','checkpoint','run','review') or (op=='end' and opts.apply):
        notify(task,opts.session,op,result,before)
        if op=='start' or (op=='end' and task.load()['phase']=='done'):
            try:
                from graph_mirror import dispatch
                delivery=dispatch(layout)
                if delivery:
                    result['publications']=delivery
            except (ValueError,KeyError,OSError,TypeError,RuntimeError,subprocess.SubprocessError) as exc:
                result['publications']=dict(status='pending',error=type(exc).__name__)
    return result


def storage_command(layout,op,spec,apply):
    if op == 'promote':
        from product_identity import promote
        role = spec['product']
        if role not in layout.manifest['products']:
            raise ValueError('Select a configured product')
        from federated_graph import local_store
        store = local_store(layout.paths['journal'],layout.project,layout.paths.get('graph'))
        generation = store.current()
        if not generation:
            raise ValueError('Refresh the journal before changing a product binding')
        snapshot = store.get(generation)
        from workspace_layout import git
        if snapshot['journalCommit']!=git(layout.paths['journal'],'rev-parse','HEAD'):
            raise ValueError('Refresh the journal before changing a product binding')
        node, = [item for item in snapshot['graph']['nodes'] if item['id']==role and item['kind']=='product']
        if node['payload']['repository']!=spec['repository']:
            raise ValueError('Check the registered product identifier')
        return promote(spec['repository'],layout.paths['journal'],layout.paths[role],spec['url'],apply=apply)
    if op == 'transport':
        from workspace_transport import reconcile
        return reconcile(layout.paths['journal'],layout.project,apply=apply,**spec)
    if op == 'cache':
        return trim_cache(layout,apply=apply,**spec)


def task_command(task,op,spec,opts):
    if op == 'retain-revision':
        from workflow_entry import retain_revision
        return retain_revision(task,**spec)
    if op == 'preflight':
        from workflow_entry import preflight
        return preflight(task,**spec)
    if op == 'review':
        from workspace_review import review
        return review(task,**spec)
    if op in ('test-author','test-return','test-review'):
        from test_create import follow_up
        return follow_up(task,op,spec)
    if op == 'test-create':
        from test_design import export
        return export(task,spec['assignment'],spec['sha256'],creation=spec['creation'])
    if op == 'test-design':
        from journal_assignment import record
        return record(task,None,apply=opts.apply,test_request=spec.get('request',{}),expected=spec.get('sha256'))
    if op in ('test-vectors','test-history','test-code'):
        from test_design import export
        if set(spec)!={'assignment','sha256'}:
            raise ValueError('Identify the assignment and saved design digest')
        return export(task,**spec,code=op=='test-code',history=op=='test-history')
    if op == 'assignment':
        from journal_assignment import record
        result=record(task,spec,apply=opts.apply)
        if opts.apply:
            try:
                from graph_mirror import dispatch
                delivery=dispatch(task.layout)
                if delivery:
                    result['publications']=delivery
            except (ValueError,KeyError,OSError,TypeError,RuntimeError,subprocess.SubprocessError) as exc:
                result['publications']=dict(status='pending',error=type(exc).__name__)
        return result
    if op in ('start','resume'):
        retry = spec.pop('retryPlan',False) if op=='resume' else False
        waiting = op in ('start','resume') and task.path.exists() and task.load()['phase']=='starting'
        if (waiting or spec.get('plan')) and opts and opts.project and os.getenv('CODEX_THREAD_ID',opts.session) != opts.session:
            raise ValueError('Use the current session')
        state = task.start(**spec) if op=='start' else task.resume(**spec)
        if state['phase']=='starting':
            return dict(state,status='starting',repair='Inspect pool, then resume after a compatible checkout is available')
        if waiting and spec.get('plan') and state.get('plan')!=spec['plan']:
            state = task.resume(plan=spec['plan'])
        plan = spec.get('plan') or (state.get('plan') if waiting else None)
        if plan and opts and opts.project and state['phase']=='active':
            from role_runtime import after_plan
            batch = after_plan(task,plan,retry=retry)
            if batch:
                state = dict(state,roleRun=batch)
                if batch['status'] in ('failed','blocked') or batch.get('previousStatus','complete')!='complete':
                    state.update(returnCode=2)
        from test_design import workflow
        from workflow_entry import policies,guidance
        policy=policies(task.layout.paths['journal'],task.layout.project)
        return dict(state,testing=workflow(),workflows=[guidance(policy[p],p) for p in state['products'] if p in policy],
                    planner='primary-model',nextPlan='Create or revise a distinct plan per product. Preserve verified predecessors.')
    if op == 'recheck':
        return task.recheck()
    if op == 'status':
        return task.load()
    if op == 'import-local':
        from workspace_operations import register_external
        return register_external(task,apply=opts.apply,**spec)
    if op == 'operation':
        from workspace_operations import operate
        return operate(task,apply=opts.apply,**spec)
    if op == 'register':
        return task.register(**spec)
    if op == 'resource':
        return task.resource(**spec)
    if op == 'checkpoint':
        from workspace_checkpoint import checkpoint
        return checkpoint(task,spec)
    if op == 'run':
        return dict(returnCode=task.execute(**spec))
    outcome = task.end(spec,apply=opts.apply)
    if opts.apply and outcome.get('retained'):
        return dict(outcome,status='pending',repair='Classify or preserve retained files, then repeat end')
    return outcome


def error_report(exc):
    from test_design import StaleTestInputs
    if isinstance(exc,StaleTestInputs):
        return dict(status='stale',detail=str(exc),code='test-inputs-changed',
                    repair='Refresh graph context and repeat the preview')
    return dict(status='pending',detail=str(exc))


if __name__ == '__main__':
    try:
        result = command(sys.argv[1:])
        print(json.dumps(result,default=str))
        if isinstance(result,dict) and result.get('status') in ('pending','starting','unavailable','blocked','interrupted','stale','revision-requested'):
            sys.exit(2)
        if isinstance(result,dict) and result.get('returnCode'):
            sys.exit(result['returnCode'])
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,subprocess.SubprocessError) as exc:
        print(json.dumps(error_report(exc)),file=sys.stderr)
        sys.exit(1)

"""Model-first workspace entry. Formal debt never has the shape of a proof receipt."""
from importlib import import_module
import os
from pathlib import Path
import subprocess

import cycle_supervisor as supervisor
import product_architecture as architecture
import product_controls as controls
import product_plan as plans
from layout import project_path
from save_lock import SaveLock
from workspace_layout import child, git, key, read, write, digest
from workspace_task import fingerprint
from tool_hub import probe

ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError)


def decide(current, lean, z3):
    if not current or {lean, z3} - {'passed', 'absent'}:
        return 'prepare'
    return 'unverified' if 'absent' in (lean, z3) else 'model-checked'


def policies(repo, project):
    from layout import project_relative
    name=project_relative(project)+'/'+controls.POLICY
    head=git(repo,'rev-parse','HEAD')
    if git(repo,'branch','--show-current')!='projects/'+project:
        raise ValueError('Restore the active project journal branch before editing')
    item=git(repo,'ls-tree','-z',head,'--',name)
    if not item:
        if (repo/name).exists():
            raise ValueError('Save or restore the assigned workflow in the active journal')
        return {}
    if not item.startswith(('100644 blob ','100755 blob ')):
        raise ValueError('Expected a saved regular product control policy')
    return controls.check_policy(plans.graph.parse(git(repo,'show',head+':'+name)))


def guidance(policy, product):
    wf = policy.get('workflow', 1)
    result = dict(product=product, workflow=wf, requiredChecks=policy['requiredChecks'])
    if wf >= 3:
        result.update(next='Lead model must write the product plan. Run workspace.py workflow-readiness. Prepare missing requirements, decisions, dependency impact, model and negative controls. Only the owner signs owner-review. '
                      'Use workspace.py preflight with product and plan ID before implementation, including drafts '
                      'and internal refactors. Missing requirements mean prepare. Assignment is not proof.',
                      after='Check staged source correspondence, tests, independent reviews and exact saved change.',
                      formal=['lean','z3'])
        result['next'] = result['next'] + ' Reuse a current signed baseline across journal saves. A requested consent transition takes effect only after qualification and authenticated activation. Technical checks stay mandatory.'
    return result


def _bounded(details, name, action, *args, **kwargs):
    for attempt in range(2):
        try:
            return action(*args, **kwargs)
        except (subprocess.TimeoutExpired, TimeoutError) as error:
            details.setdefault('timeouts', []).append(dict(check=name, attempt=attempt+1, error=str(error)[:600]))
            if attempt:
                raise


def run_checks(repo, pid, plan, prepared, tools):
    fields, source, (model, terms) = prepared
    result = dict(fields)
    states = {k:v[0] for k,v in tools.items()}
    details = {}
    if states['lean'] == 'available':
        binding = tools['lean'][1]
        try:
            result['architecture'] = _bounded(details, 'lean', architecture.verify, model, terms, binding, project_id=pid)
            if plan.get('tests'):
                from product_test_efficacy import verify
                result['testProofs'] = {item['id']:_bounded(details, item['id'], verify, item, plan['architecture']['topology'],
                    model, binding, project_id=pid) for item in plan['tests']}
            states['lean'] = 'passed'
        except ERRORS as exc:
            states['lean'] = ('timeout' if isinstance(exc,(subprocess.TimeoutExpired,TimeoutError)) else
                              'inaccessible' if isinstance(exc, PermissionError) or 'version' in str(exc)
                              else 'broken' if isinstance(exc, (OSError, subprocess.SubprocessError))
                              else 'failed')
            details['lean'] = str(exc)[:600]
    if states['z3'] == 'available':
        states['z3'] = 'passed'
        result['checks'] = []
        for obligation, approved, sides in source:
            row = {'obligation':obligation}
            for variant, expected in [('candidate','covers'), ('negative','weaker')]:
                try:
                    report = _bounded(details, obligation+"/"+variant, plans.compare, repo, approved['assumptions'], approved['approved'],
                                           sides[variant], approved['witness'], mode='auto')
                    status = report['status']
                    if report.get('timeouts'):
                        details.setdefault('timeouts', []).extend(dict(check=obligation+'/'+variant, **x)
                                                                  for x in report['timeouts'])
                    if status != expected:
                        if states['z3'] != 'counterexample':
                            states['z3'] = ('counterexample' if variant=='candidate' and status=='weaker'
                                else 'timeout' if status=='unknown' and report.get('timeouts')
                                else 'broken' if status=='unavailable' else 'failed')
                        details[obligation+'/'+variant] = report
                    else:
                        row[variant] = {k:report[k] for k in ('status','solverVersion','inputs','checks','tools')}
                except ERRORS as exc:
                    if states['z3'] != 'counterexample':
                        states['z3'] = ('timeout' if isinstance(exc,(subprocess.TimeoutExpired,TimeoutError))
                                        else 'inaccessible' if isinstance(exc,PermissionError) else 'broken')
                    details[obligation+'/'+variant] = str(exc)[:500]
            result['checks'].append(row)
    return states, details, result


def checkout_for(layout, task, product):
    if product == task.get('worktreeRole'):
        return Path(task['checkout']['path'])
    return layout.paths[product]


def snapshot(repo, pid, store, plan, checkout, base, *, original=None):
    """Caller holds the journal writer lock. Reuse the actual product-plan validator."""
    gate = import_module('product-gate')
    store.require_readable()
    selected, settings=gate.graph_cli.active_project(repo)
    if selected!=pid or settings.get('formalVerification')=='off' or os.getenv('AI_FORMAL_VERIFICATION')=='off':
        raise ValueError('Restore the project and enable formal verification. Disabled is not absent')
    if git(repo,'branch','--show-current') != 'projects/'+pid:
        raise ValueError('Restore the project journal branch')
    policy = policies(repo,pid)[plan['product']]
    controls.require_plan(policy, plan)
    if policy.get('workflow',1) < 3:
        raise ValueError('Use the assigned product workflow')
    view = gate.Checkout(checkout)
    gate.require_binding(view,repo,pid,plan['product'])
    if view.head()!=base:
        raise ValueError('Product baseline changed')
    rows, edges = store.native.graph_snapshot()
    revision = original or git(repo,'rev-parse','HEAD')
    fields, source, model = plans._fingerprint(repo,pid,store,plan,rows,edges,revision,base,
                                               check_impact=True, scoped_manifest=True)
    return (fields,source,model), controls.verification_inputs(policy)


def record_path(repo,pid,product,token):
    return child(project_path(repo,pid),'knowledge/workflow-debt/'+key(product)+'/'+key(token)+'.json')


def preflight(task, product, plan):
    from dolt_project import ProjectStore
    gate = import_module('product-gate')
    with task.locked():
        state = task.load()
        if state['phase'] != 'active' or state.get('request') or product not in state['products']:
            raise ValueError('Start a task for the affected product')
        repo, pid = task.layout.paths['journal'],task.layout.project
        checkout = checkout_for(task.layout,state,product)
        base = state['context']['contexts'][product]['commit']
        if product in state.get('descriptions',{}):
            from product_description import gate as description_gate
            description_gate(task.layout,dict(state,descriptions={product:state['descriptions'][product]}),[])
        attempts = state.setdefault('workflowEntry',{})
        if attempts.get(product):
            state.setdefault('workflowHistory',[]).append(dict(product=product,entry=attempts[product]))
        attempts[product] = dict(status='prepare',proof='pending',baseline=base,plan=plan)
        task.save(state)
        path = child(project_path(repo,pid),plans.DIRECTORY+'/'+key(plan)+'.json')
        doc = plans.read_plan(repo,pid,path)
        if doc['product']!=product:
            raise ValueError('Select the plan of this product')
        store = ProjectStore(repo,pid)
        with SaveLock(store.local/'save.lock',report=False):
            prepared, policy = snapshot(repo,pid,store,doc,checkout,base)
            if not gate.Checkout(checkout).clean():
                raise ValueError('Keep existing drafts. Prepare the model from a clean baseline')
            controls.remember_start(repo,pid,product,checkout,base)
            supervisor.register(repo,pid,product,checkout,base,True,verified_tests=policy.get('workflow')==4)
            supervisor.record(repo,pid,product,checkout,'start','passed',revision=base)
        fields, source, (model,terms) = prepared
        if doc.get('tests'):
            from product_test_efficacy import parent_imports
            from uuid import uuid4
            folder = store.local/'recovery'/'parent-imports'/state['instance']/uuid4().hex
            try:
                attempts[product]['parentImports'] = parent_imports(gate.Checkout(checkout),base,doc,folder,pid)
            except ERRORS as exc:
                attempts[product].update(stage='parent-import', reason=str(exc)[:1000])
                task.save(state)
                raise
        version = model['lean']['version']
        tools = probe(repo,version)
        states, details, result = run_checks(repo,pid,doc,prepared,tools)
        status = decide(True,states['lean'],states['z3'])
        prior=next((x['entry'] for x in reversed(state.get('workflowHistory',[]))
                    if x['product']==product and x['entry'].get('fields') and x['entry'].get('plan')!=plan),None)
        entry = dict(status=status,baseline=base,plan=plan,tools=states,fields=fields,policy=policy,
                     requirements=doc['requirements'],decisions=doc['decisions'],leanVersion=version,
                     paths=sorted({n['locator']['path'] for n in doc['architecture']['topology']['nodes']
                                   if n['kind']=='function'}))
        if 'parentImports' in attempts[product]:
            entry['parentImports']=attempts[product]['parentImports']
        if prior:
            entry['previousPlan']=dict(id=prior['plan'],sha256=prior['fields']['planSha256'])
        with SaveLock(store.local/'save.lock',report=False):
            current, now = snapshot(repo,pid,store,doc,checkout,base,original=fields['journalCommit'])
            if current!=prepared or policy!=now or not gate.Checkout(checkout).clean():
                raise ValueError('Preflight inputs changed during verification')
            if status=='model-checked':
                plans.check_scope(repo,pid,store,doc,result,*store.native.graph_snapshot(),base)
                receipt = path.with_suffix('.receipt.json')
                raw = (plans.graph.compact(result)+'\n').encode()
                if receipt.is_symlink() or receipt.exists() and receipt.read_bytes()!=raw:
                    raise ValueError('Keep existing evidence. Use a fresh plan ID')
                if not receipt.exists():
                    from storage_io import atomic_write
                    atomic_write(receipt,raw.decode())
                entry['reference'] = gate.prepare_plan(repo,pid,checkout,path,receipt)
            elif status=='unverified':
                missing = sorted(k for k,v in states.items() if v=='absent')
                debt = dict(entry,reason='No installation found in supported machine inventory',
                            missing=missing,obligations=[m['obligation'] for m in doc['models']],
                            tests=[m['id'] for m in doc.get('tests',[])],partial=result)
                dest = record_path(repo,pid,product,fingerprint(debt))
                if dest.exists() and read(dest)!=debt:
                    raise ValueError('Retain conflicting debt and investigate')
                write(dest,debt)
                entry.update(debt=dest.relative_to(repo).as_posix(),sha256=digest(dest))
            if details:
                entry['diagnostics']=details
            if status=='prepare':
                entry['failureDigest']=fingerprint(details)
            attempts[product] = entry
            task.save(state)
            supervisor.record(repo,pid,product,checkout,'plan',
                              {'model-checked':'passed','unverified':'pending','prepare':'failed'}[status],
                              revision=base,evidence=entry.get('reference',{}).get('receiptSha256'))
        return dict(entry,details=details,implementation='not-verified',
                    next='Save debt and all plan inputs in the journal before editing' if status=='unverified'
                    else 'Resolve failed checks and rerun preflight' if status=='prepare'
                    else 'Implement modeled paths, check staged correspondence and run assigned reviews')


def validate(layout,state,product,checkout,names):
    from dolt_project import ProjectStore
    repo,pid = layout.paths['journal'],layout.project
    entry = state.get('workflowEntry',{}).get(product,{})
    if entry.get('status') not in ('model-checked','unverified'):
        raise ValueError('Run workspace.py preflight. A draft or assignment cannot replace a checked model')
    if (product not in state['products'] or entry['fields']['product']!=product
            or state['context']['contexts'][product]['commit']!=entry['baseline']
            or checkout_for(layout,state,product).resolve()!=checkout.resolve() or not set(names)<=set(entry['paths'])):
        raise ValueError('Extend the model to the actual checkout and changed source paths')
    path = child(project_path(repo,pid),plans.DIRECTORY+'/'+key(entry['plan'])+'.json')
    plan = plans.read_plan(repo,pid,path)
    store = ProjectStore(repo,pid)
    with SaveLock(store.local/'save.lock',report=False):
        current,policy = snapshot(repo,pid,store,plan,checkout,entry['baseline'],
                                  original=entry['fields']['journalCommit'])
        if current[0]!=entry['fields'] or policy!=entry['policy'] or plan['product']!=product:
            raise ValueError('Stale model. Check affected requirements and dependencies and repeat preflight')
        if entry['status']=='model-checked':
            gate=import_module('product-gate')
            view=gate.Checkout(checkout)
            if gate.read_selector(view,gate.binding(view))['plan']!=entry['reference']:
                raise ValueError('Stale checkout selection')
            selected,receipt=gate.selected_documents(repo,pid,entry['reference'])
            plans.check_scope(repo,pid,store,selected,receipt,*store.native.graph_snapshot(),entry['baseline'])
        else:
            debt=child(repo,entry['debt'])
            saved=read(debt)
            if (digest(debt)!=entry['sha256'] or saved['fields']!=entry['fields']
                    or saved['tools']!=entry['tools'] or saved['status']!='unverified'):
                raise ValueError('Stale debt record')
            inventory=probe(repo,entry['leanVersion'])
            if decide(True,entry['tools']['lean'],entry['tools']['z3'])!='unverified':
                raise ValueError('Invalid unverified tool states')
            if any(v=='absent' and inventory[k][0]!='absent' for k,v in entry['tools'].items()):
                raise ValueError('Machine inventory changed. Retry deferred checks')
            for f in [debt,path,*plans.input_files(repo,pid,entry['fields'])]:
                name=f.relative_to(repo).as_posix()
                if git(repo,'rev-parse','HEAD:'+name)!=git(repo,'hash-object','--path='+name,'--',name):
                    raise ValueError('Save the unverified plan and debt in the project journal first')
    return entry['status']


def deferred(layout,product):
    """Portable records come from saved journal Git, never from local task cache."""
    from layout import project_relative
    repo=layout.paths['journal']
    prefix=project_relative(layout.project)+'/knowledge/workflow-debt/'+key(product)+'/'
    head=git(repo,'rev-parse','HEAD')
    records=[]
    for name in git(repo,'ls-tree','-r','-z','--name-only',head,'--',prefix).split(chr(0)):
        if not name or not name.endswith('.json'):
            continue
        record=plans.graph.parse(git(repo,'show',head+':'+name))
        if (record.get('status')!='unverified' or record['fields']['product']!=product
                or fingerprint(record)!=Path(name).stem):
            raise ValueError('Invalid saved workflow debt '+name)
        records.append(dict(path=name,product=product,status='unverified',baseline=record['baseline'],
                            plan=record['plan'],requirements=record['requirements'],missing=record['missing'],
                            implementationCommit=record.get('implementationCommit'),
                            obligations=record['obligations'],tests=record['tests']))
    return records


def retain_revision(task, product):
    """Register the exact descendant as debt, never as a successful implementation."""
    with task.locked():
        state=task.load()
        entry=state.get('workflowEntry',{}).get(product,{})
        if state['phase']!='active' or entry.get('status')!='unverified':
            raise ValueError('Select the active unverified product')
        repo=task.layout.paths['journal']
        checkout=checkout_for(task.layout,state,product)
        decision=child(repo,entry['debt'])
        saved=read(decision)
        if digest(decision)!=entry['sha256'] or not any(item['path']==entry['debt']
                for item in deferred(task.layout,product)):
            raise ValueError('Save the original workflow debt first')
        head=git(checkout,'rev-parse','HEAD')
        if git(checkout,'status','--porcelain') or head==entry['baseline']:
            raise ValueError('Save the exact draft as a local commit first')
        git(checkout,'merge-base','--is-ancestor',entry['baseline'],head)
        change=dict(saved,implementationCommit=head,originalDebt=entry['debt'])
        dest=record_path(repo,task.layout.project,product,fingerprint(change))
        if dest.exists() and read(dest)!=change:
            raise ValueError('Preserve conflicting revision debt')
        write(dest,change)
        entry.update(implementationCommit=head,revisionDebt=dest.relative_to(repo).as_posix())
        task.save(state)
        return dict(status='unverified',commit=head,path=entry['revisionDebt'],
                    next='Save the journal file and refresh the product graph before end')

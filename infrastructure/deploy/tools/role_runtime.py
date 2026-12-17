"""Role dispatch. Only the local operator registry can supply executable commands."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import role_profiles as rp
from workspace_layout import direct, child, digest, git, key, read, write


def select(policy, candidates, required=(), delegate=False):
    seats = deepcopy(policy)
    for role in required:
        if role not in rp.BASE or (role == 'free' and delegate is not True):
            raise ValueError('Unknown role or missing explicit delegation')
        rule = seats['roles'][role]
        rule['minimum'] = max(1, rule['minimum'])
    seen = set()
    ids = set()
    pool = []
    for item in candidates:
        if key(item['id']) in ids:
            raise ValueError('Duplicate executor')
        ids.add(item['id'])
        identity = item['identity']
        if not isinstance(identity,str) or not identity.strip() or identity in seen:
            raise ValueError('Require distinct executor identities')
        seen.add(identity)
        if item['fits'] is True:
            pool.append(item)
    if policy['resources'] == 'small':
        pool.sort(key=lambda c:c['cost'])
    allocation = rp.assign(seats,pool,delegate=delegate)
    missing = {k:v['minimum']-len(allocation[k]) for k,v in seats['roles'].items()
               if len(allocation[k]) < v['minimum']}
    return dict(allocation=allocation,missing=missing)


def execute(doc,candidates,jobs,launch,delegate=False):
    rp.parse(json.dumps(doc),doc['project'])
    if doc['state'] != 'adopted' or not isinstance(jobs,dict) or not jobs or not all(
            isinstance(x,str) and x.strip() for x in jobs.values()):
        raise ValueError('Adopt a profile and supply named tasks')
    result = select(doc['policy'],candidates,jobs,delegate)
    if result['missing']:
        return dict(result,status='blocked')
    pool = {c['id']:c for c in candidates}
    outputs = {}
    for role,text in jobs.items():
        for name in result['allocation'][role]:
            try:
                outputs[name] = launch(pool[name],role,text)
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                return dict(result,status='failed',returnCode=1,outputs=outputs,
                            executor=name,error=str(exc))
    return dict(result,status='complete',outputs=outputs)


def fits(b,cap):
    gpu = cap.gpu_indices.get(b.gpu or '0',b.gpu or '0')
    return (b.cpu_slots <= cap.cpu.total and b.ram_mib <= cap.ram.total
            and (not b.vram_mib or gpu in cap.gpus and b.vram_mib <= cap.gpus[gpu].total)
            and (not b.disk_bytes or shutil.disk_usage(b.disk_path).free >= b.disk_bytes))


def host_binding(layout,entry):
    """Use the queue budget and probe receipt of an already qualified hub profile."""
    if 'toolRole' not in entry:
        return entry
    import tool_roles
    import tool_hub
    from dataclasses import asdict
    name = key(entry['toolRole'])
    item = tool_roles.selected(layout,tool_roles.roles(layout)[name])
    exe,resources = tool_hub.resolve(item['profile'])
    if not set(entry['capabilities']) <= set(item['capabilities']):
        raise ValueError('Adapter needs a new capability probe')
    return dict(entry,path=str(exe),resources=asdict(resources),sha256=item['sha256'],
                qualification=tool_roles.fingerprint(item))


def registration(path):
    from workspace_policy import unique
    return json.loads(direct(path).read_bytes(),object_pairs_hook=unique)


def canonical(value):
    return json.dumps(value,sort_keys=True,allow_nan=False)


def dispatch(task,spec,apply):
    with task.locked():
        return _dispatch(task,spec,apply)


def _dispatch(task,spec,apply,expected=None):
    import ai_executor
    from resource_manager import Resources,run,snapshot
    from project_architecture import resolve
    layout = task.layout
    repo = layout.paths['journal']
    layout.require_current()
    state = task.load()
    if state['phase'] != 'active' or not state.get('plan'):
        raise ValueError('Resume an active planned task')
    rev = git(repo,'rev-parse','HEAD')
    doc = resolve(repo,layout.project,rev).get('rolePlan')
    if not doc:
        raise ValueError('Stage and adopt a profile using profile_bundle.py')
    path = child(layout.paths['state'],'role-executors.json')
    registry = registration(path) if path.exists() else dict(project=layout.project,digest=doc['digest'],executors=[])
    if (registry['project'] != layout.project or registry['digest'] != doc['digest']
            or doc['state'] != 'adopted'):
        raise ValueError('Review host bindings for this exact adopted profile')
    if expected is not None and canonical(registry) != canonical(expected):
        raise ValueError('Changed local dispatch consent')
    cap = snapshot(query_gpus=True)
    pool = []
    bindings = {}
    for raw in registry['executors']:
        entry = host_binding(layout,raw)
        name = key(entry['id'])
        if name in bindings:
            raise ValueError('Duplicate executor')
        bindings[name] = entry
        if entry.get('currentLead') is True:
            if entry['position'] != 'lead-model' or entry['capabilities'] != ['decide']:
                raise ValueError('Only reserve the current decision maker')
            entry = dict(entry,sessionOwner=state['owner'],instance=state['instance'])
        if 'sessionOwner' in entry:
            if entry['position'] not in ('lead-model','provider-agent'):
                raise ValueError('Only live client roles can be reserved')
            pool.append(dict(id=name,identity=entry['identity'],position=entry['position'],
                             capabilities=entry['capabilities'],cost=0,
                             fits=entry['sessionOwner']==state['owner'] and
                             entry['instance']==state['instance'] and
                             not any(rp.BASE[role][2] in entry['capabilities'] for role in spec['jobs'])))
            continue
        budget = Resources(**entry['resources'])
        exe = direct(Path(entry['path']))
        args = entry['args']
        if (not isinstance(args,list) or not all(isinstance(x,str) for x in args)
                or exe.suffix.lower() in ('.cmd','.bat') or not entry['qualification'].strip()):
            raise ValueError('Use qualified native adapters and fixed arguments')
        if entry['position'] in ('provider-agent','local-agent','lead-model'):
            ai_executor.validate(entry)
        files = entry.get('files',{})
        valid = (all(direct(Path(k)).is_file() and digest(direct(Path(k)))==v for k,v in files.items())
                 and exe.is_file() and os.access(exe,os.X_OK) and digest(exe)==entry['sha256']
                 and fits(budget,cap))
        pool.append(dict(id=name,identity=entry['identity'],position=entry['position'],
                         capabilities=entry['capabilities'],fits=valid,
                         cost=budget.ram_mib+budget.vram_mib+128*budget.cpu_slots))
    jobs = spec['jobs']
    if not isinstance(jobs,dict) or not jobs:
        raise ValueError('Specify jobs')
    delegate = spec.get('delegate') is True
    if not apply:
        return dict(status='preview',**select(doc['policy'],pool,jobs,delegate))
    token = uuid4().hex
    receipt = child(layout.paths['state'],'role-runs/'+state['instance']+'/'+token+'.json')
    record = dict(task=task.id,instance=state['instance'],project=layout.project,revision=rev,
                  policy=doc['digest'],registry=digest(path) if path.exists() else None,events=[])

    def launch(candidate,role,text):
        name = candidate['id']
        entry = bindings[name]
        exe = direct(Path(entry['path']))
        def check():
            original = next(e for e in registry['executors'] if e['id']==name)
            if host_binding(layout,original)!=entry:
                raise ValueError('Requalify changed hub binding')
            layout.require_current()
            current = task.load()
            if (current['phase'] != 'active' or current['instance'] != state['instance']
                    or current['plan'] != state['plan'] or canonical(registration(path))!=canonical(registry)
                    or any(digest(direct(Path(k)))!=v for k,v in entry.get('files',{}).items())
                    or digest(direct(exe)) != entry['sha256']
                    or resolve(repo,layout.project,git(repo,'rev-parse','HEAD')).get('rolePlan')!=doc):
                raise ValueError('Task, role plan or executable changed in queue')
        ai = role in ('brain','critic','routine','free')
        cwd = layout.root
        if ai:
            text = ai_executor.prompt(role,text)
            cwd = child(task.root(state),'ai-'+uuid4().hex)
            cwd.mkdir(exist_ok=False)
        event = dict(id=name,role=role,binary=entry['sha256'],identity=entry['identity'],
                     input=sha256(text.encode()).hexdigest(),status='requested')
        record['events'].append(event)
        write(receipt,record)
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','LANG','HOME','USERPROFILE')}
        try:
            proc = run(name,[str(exe),*entry['args']],resources=Resources(**entry['resources']),
                   project_id=layout.project,prelaunch=check,cwd=cwd,env=env,
                   input=text.encode(),capture_output=True,timeout=entry.get('timeout',120))
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            event.update(status='failed')
            write(receipt,record)
            raise
        finally:
            if ai:
                try:
                    cwd.rmdir()
                except OSError:
                    event['retained'] = str(cwd)
        event.update(ticket=proc.resource_ticket,code=proc.returncode,status='failed' if proc.returncode else ('decoding' if ai else 'returned'),
                     output=sha256(proc.stdout).hexdigest(),stderr=sha256(proc.stderr).hexdigest())
        write(receipt,record)
        proc.check_returncode()
        if ai:
            try:
                output = ai_executor.answer(entry.get('protocol','text-utf8'),proc.stdout)
            except ValueError:
                event.update(status='invalid-response')
                write(receipt,record)
                raise
            if entry.get('protocol') == 'codex-jsonl':
                stream = proc.stdout.decode().strip().splitlines()
                session = sha256(json.loads(stream[0])['thread_id'].encode()).hexdigest()
                if any(x.get('threadDigest')==session for x in record['events']):
                    event.update(status='duplicate-session')
                    write(receipt,record)
                    raise ValueError('Repeated provider session')
                event.update(threadDigest=session)
            event.update(status='returned',answer=sha256(output.encode()).hexdigest())
            write(receipt,record)
            return output
        return proc.stdout.decode('utf8',errors='replace')

    result = execute(doc,pool,jobs,launch,delegate)
    write(receipt,dict(record,status=result['status'],missing=result['missing']))
    return dict(result,receipt=str(receipt))

def after_plan(task,plan,*,retry=False):
    """Only local registration can opt a project into plan transmission."""
    path = child(task.layout.paths['state'],'role-executors.json')
    if not path.exists():
        return None
    with task.locked():
        registry = registration(path)
        roles = registry.get('autoPlan',[])
        if not roles:
            return None
        if (not isinstance(roles,list) or len(set(roles)) != len(roles)
                or not set(roles) <= {'critic','routine'}):
            raise ValueError('Select critic and/or routine for automatic plans')
        state = task.load()
        if not isinstance(plan,str) or state['plan'] != plan:
            raise ValueError('Changed or invalid plan')
        keyhash = sha256(json.dumps([plan,registry],sort_keys=True).encode()).hexdigest()
        marker = child(task.layout.paths['state'],'role-runs/'+state['instance']+'/'+keyhash+'.json')
        if marker.exists():
            # Even a cached answer needs the same adopted journal policy.
            from project_architecture import resolve
            repo = task.layout.paths['journal']
            doc = resolve(repo,task.layout.project,git(repo,'rev-parse','HEAD')).get('rolePlan')
            if not doc or doc['state']!='adopted' or doc['digest']!=registry['digest']:
                raise ValueError('Changed role plan')
            old = read(marker)
            if retry is not True or old['status']=='complete':
                return dict(status='previous',previousStatus=old['status'],record=str(marker))
            write(marker.with_name(uuid4().hex+'.json'),old)
        spec = dict(jobs={r:plan for r in roles})
        preview = _dispatch(task,spec,False,registry)
        if preview['missing']:
            return dict(preview,status='blocked')
        write(marker,dict(status='started'))
        result = _dispatch(task,spec,True,registry)
        write(marker,result)
        return result

"""Task-bound local questionnaire. No authority changes or remote delivery."""
import json
from pathlib import Path
import shutil
import subprocess
from workspace_layout import child, direct, read, write


def questionnaire(task,spec,apply):
    from resource_manager import run, Resources, acquire
    node = shutil.which('node')
    if not node:
        raise ValueError('Install Node.js 18+ for the optional questionnaire')
    script = Path(__file__).resolve().parent/'otklik/tools/agpk.cjs'
    argv = [node,str(script)]
    layout = task.layout
    budget = Resources(cpu_slots=1,ram_mib=256)
    action = spec['operation']
    if action not in ('prepare','serve','collect'):
        raise ValueError('Select prepare, serve or collect')
    with task.locked():
        state = task.load()
        if state['phase']!='active':
            raise ValueError('Use an active task')
        from workspace_layout import key
        key(spec['id'])
        folder = child(layout.paths['state'],'questionnaires/'+state['instance']+'/'+spec['id'])
        if direct(folder/'responses.json').is_file() and (folder/'responses.json').stat().st_nlink != 1:
            raise ValueError('Shared response file')
        file = child(folder,'request.json')
        scope = dict(project=layout.project,task=task.id,instance=state['instance'],form=spec['id'])
        if action=='prepare':
            request = dict(scope,node=spec['node'],definition=spec['definition'])
            from federated_graph import local_store
            graph = local_store(layout.paths['journal'],layout.project,layout.paths['graph'])
            snapshot = graph.get(state['context']['generation'])['graph']
            if not any(n['id']==spec['node'] for group in (snapshot,snapshot.get('journalGraph',{}))
                       for n in group.get('nodes',[])):
                raise ValueError('Choose a node in the task graph')
        else:
            request = read(file)
            if any(request[k]!=v for k,v in scope.items()):
                raise ValueError('Wrong task')
        payload = dict(operation='compile' if action=='prepare' else action,request=request)
        if action=='collect':
            data = child(folder,'responses.json')
            if not data.exists():
                return dict(status='pending',reason='Open the local form first')
            payload.update(data=read(data))
        raw = json.dumps(payload).encode()
        if action!='serve':
            proc = run('questionnaire',argv,resources=budget,project_id=layout.project,
                       input=raw,capture_output=True,timeout=30)
            if proc.returncode:
                raise ValueError(proc.stderr.decode('utf8',errors='replace'))
            result = json.loads(proc.stdout)
            if action=='prepare' and apply:
                if file.exists() and read(file)!=request:
                    raise ValueError('Use a new id for changed questions')
                write(file,request)
            return result
        if not apply:
            return dict(status='preview',folder=str(folder))
        direct(folder/'responses.json')
    # No task lock while a human is answering. Ctrl+C ends the foreground server.
    with acquire('questionnaire',budget,project_id=layout.project):
        with task.locked():
            current = task.load()
            if (current['phase']!='active' or current['instance']!=state['instance']
                    or read(file)!=request):
                raise ValueError('Task or questionnaire changed in queue')
            path = direct(folder/'responses.json')
            if path.exists() and path.stat().st_nlink != 1:
                raise ValueError('Shared response file')
            proc = subprocess.Popen(argv,stdin=subprocess.PIPE,cwd=folder)
        with proc:
            try:
                proc.communicate(raw)
            except BaseException:
                proc.terminate()
                raise
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode,argv)
    return dict(status='stopped')

"""One host catalogue and one existing queue. No resident service or periodic scan."""
import argparse
from dataclasses import asdict
from importlib import import_module, util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

import dolt_runtime
import formal_runtime
from host_resources import snapshot
from resource_manager import Resources, host_state, run, tickets
from workspace_layout import child, digest, direct, key, read, write
from local_execution import require_local_execution
import product_architecture as architecture

ERRORS = (OSError,ValueError,RuntimeError,TypeError,KeyError,subprocess.SubprocessError)


def probe(repo, version):
    """Inventory supported machine locations. Never equate a failed binding with absence."""
    local = repo.parent / 'local'
    found = {}
    try:
        host = formal_runtime.host_state() / 'toolchains/lean'
        from re import fullmatch
        if not fullmatch(r'[0-9]+(?:[.][0-9]+){2}(?:-[a-zA-Z0-9.-]+)?',version):
            raise ValueError('Invalid Lean version')
        if (local/'architecture-lean.json').exists() or (host/(version+'.json')).exists():
            binding = architecture.load_binding(local, version)
            import_module('local-agents').checked_file(binding['path'], binding['sha256'])
            found['lean'] = ('available', binding)
        elif shutil.which('lean') or any(host.glob('*.json')) or (Path.home()/'.elan/bin').exists():
            found['lean'] = ('inaccessible', None)
        else:
            found['lean'] = ('absent', None)
    except ERRORS:
        found['lean'] = ('inaccessible', None)
    try:
        runtime=formal_runtime.solver(repo)
        if runtime:
            if not runtime.distro and not Path(runtime.python).is_file():
                raise ValueError('Missing configured Z3 interpreter')
            found['z3'] = ('available', None)
        elif (shutil.which('z3') or util.find_spec('z3') or formal_runtime.environment(repo).exists()
              or formal_runtime.shared_environment().exists()
              or os.environ.get('AI_TOOL_RUNTIME_CONFIG') == 'off'
              and (Path.home()/'.ai-project-meta/tool-runtimes.json').exists()):
            found['z3'] = ('inaccessible', None)
        else:
            found['z3'] = ('absent', None)
    except ERRORS:
        found['z3'] = ('inaccessible', None)
    return found


def catalogue():
    return direct(host_state()/'toolchains')


def profile(name):
    return child(catalogue(),'profiles/'+key(name)+'.json')


def resolve(name):
    item=read(profile(name))
    exe=direct(Path(item['path']))
    if not exe.is_relative_to(catalogue()) or not exe.is_file() or digest(exe)!=item['sha256']:
        raise ValueError('Review changed tool identity before launch')
    return exe,Resources(**item['resources'])


def bind(name,path,sha256,resources,lean_version=None):
    """Explicit operator binding. No discovery result is trusted automatically."""
    exe=direct(path)
    if not exe.is_relative_to(catalogue()) or not exe.is_file() or digest(exe)!=sha256:
        raise ValueError('Supply the reviewed binary and its exact SHA256 under the host toolchains root')
    if not os.access(exe,os.X_OK) or exe.suffix.lower() in ('.cmd','.bat'):
        raise ValueError('Bind a native executable')
    item=dict(path=str(exe),sha256=sha256,resources=asdict(Resources(**resources)))
    target=profile(name)
    if target.exists() and read(target)!=item:
        raise ValueError('Use a distinct instance name for a changed tool or resource budget')
    if lean_version:
        if not re.fullmatch(r'[0-9]+(?:[.][0-9]+){2}(?:-[a-zA-Z0-9.-]+)?',lean_version):
            raise ValueError('Expected an exact Lean version')
        lean=child(catalogue(),'lean/'+lean_version+'.json')
        binding=dict(path=str(exe),sha256=sha256)
        if lean.exists() and read(lean)!=binding:
            raise ValueError('Preserve the previous Lean binding')
        result=run('lean',[str(exe),'--version'],resources=Resources(**resources),check=True,capture_output=True)
        if not re.match(r'Lean \(version '+re.escape(lean_version)+r'[, )]',result.stdout.decode()):
            raise ValueError('The selected Lean version differs')
        write(lean,binding)
    write(target,item)
    return item


def launch(name,args,project,**kwargs):
    initial=read(profile(name))
    exe,budget=resolve(name)
    def verify():
        if read(profile(name))!=initial or resolve(name)!=(exe,budget):
            raise ValueError('Tool changed while queued')
    return run(name,[str(exe),*args],resources=budget,project_id=project,prelaunch=verify,**kwargs)


def survey():
    root=catalogue()
    volume=next(p for p in (root,*root.parents) if p.is_dir())
    space=shutil.disk_usage(volume)
    cap=snapshot(query_gpus=True)
    profiles={}
    for file in sorted(direct(root/'profiles').glob('*.json')):
        try:
            exe,budget=resolve(file.stem)
            profiles[file.stem]=dict(path=str(exe),budget=asdict(budget),
                fits=budget.cpu_slots<=cap.cpu.total and budget.ram_mib<=cap.ram.total and
                (not budget.vram_mib or any(g.total>=budget.vram_mib for g in cap.gpus.values())))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            profiles[file.stem]=dict(issue=str(exc))
    suggestions={}
    try:
        version,pin,target=dolt_runtime._release(root,shared=True)
        suggestions['dolt']=dict(version=version,target=str(target),installed=dolt_runtime._installed(target,pin))
    except dolt_runtime.UnsupportedDoltPlatform as exc:
        suggestions['dolt']=dict(issue=str(exc))
    z3=formal_runtime.shared_environment()
    suggestions['z3']=dict(version=formal_runtime.package_version(),target=str(z3),
                           installed=bool(formal_runtime.installation_at(z3)),installer='formal-install.py')
    for name in ('lean','java','llama-server','git','ssh-keygen'):
        suggestions[name]=dict(target=str(root/name),candidate=shutil.which(name),
            instances=[k for k in profiles if k==name or k.startswith(name+'-')])
    return dict(root=str(root),system=platform.platform(),capacity=asdict(cap),diskFree=space.free,
                profiles=profiles,tools=suggestions,queue=tickets(limit=20))


def main():
    require_local_execution()
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest='action',required=True)
    sub.add_parser('survey')
    setup=sub.add_parser('bind')
    setup.add_argument('name')
    setup.add_argument('path',type=Path)
    setup.add_argument('sha256')
    setup.add_argument('--lean-version')
    for name in ('cpu-slots','ram-mib','vram-mib','disk-bytes'):
        setup.add_argument('--'+name,type=int,required=name in ('cpu-slots','ram-mib'),default=0)
    setup.add_argument('--gpu')
    setup.add_argument('--disk-path')
    role=sub.add_parser('run-role')
    role.add_argument('--project',required=True)
    role.add_argument('name')
    role.add_argument('args',nargs=argparse.REMAINDER)
    job=sub.add_parser('run')
    job.add_argument('--project',required=True)
    job.add_argument('name')
    job.add_argument('args',nargs=argparse.REMAINDER)
    a=cli.parse_args()
    if a.action=='run-role':
        from tool_roles import launch as run_role
        from workspace_layout import active
        return run_role(active(key(a.project)),a.name,a.args).returncode
    if a.action=='run':
        return launch(a.name,a.args,key(a.project)).returncode
    if a.action=='survey':
        result=survey()
    else:
        resources={k:v for k,v in vars(a).items() if k in Resources.__dataclass_fields__}
        result=bind(a.name,a.path,a.sha256,resources,a.lean_version)
    print(json.dumps(result,indent=2))
    return 0


if __name__=='__main__':
    sys.exit(main())

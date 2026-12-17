"""Portable capability requests. Candidates and execution grants stay on the host."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen

import tool_hub as hub
from workspace_layout import child, digest, key, read, write


def fingerprint(data):
    return sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()


def https(url):
    parsed=urlsplit(url)
    return parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password


def covers(role,item):
    for k in ('capabilities','formats'):
        values=role.get(k,[])
        offered=item.get(k,[])
        if not isinstance(values,list) or not isinstance(offered,list) or not set(values)<=set(offered):
            return False
    return bool(role.get('capabilities') and https(item.get('source',''))
                and all(str(item.get(k) or '').strip() for k in ('reason','version'))
                and re.fullmatch('[a-f0-9]{64}',item.get('sha256','')))


def choose(role,candidates,profiles):
    for item in candidates:
        p=profiles.get(item['profile'],{})
        if (covers(role,item) and p.get('fits') is True and p.get('passed') is True
                and p.get('sha256')==item['sha256']):
            return item


def roles(layout):
    path=child(layout.paths['journal'],'projects/'+layout.project+'/architecture/tool-roles.json')
    if not path.exists():
        return {}
    data=read(path)
    result={key(r['id']):r for r in data['roles']}
    if data['project']!=layout.project or len(result)!=len(data['roles']):
        raise ValueError('Check project and unique role IDs')
    for r in result.values():
        if not r.get('capabilities'):
            raise ValueError('Specify measurable capabilities')
        for k in ('capabilities','formats'):
            if not isinstance(r.get(k,[]),list) or not all(isinstance(x,str) and x.strip() for x in r.get(k,[])):
                raise ValueError('Use explicit capabilities and formats')
    return result


def receipt(layout,name):
    return child(layout.paths['state'],'tool-roles/'+key(name)+'.json')


def selected(layout,role):
    state=read(receipt(layout,role['id']))
    item=state['candidate']
    if (state['project']!=layout.project or state['role']!=role or not covers(role,item)
            or state['profileHash']!=fingerprint(read(hub.profile(item['profile'])))
            or digest(hub.resolve(item['profile'])[0])!=item['sha256']):
        raise ValueError('Requalify changed role or profile')
    return item


def report(layout):
    result={}
    for name,role in roles(layout).items():
        try:
            item=selected(layout,role)
            result[name]=dict(status='bound',profile=item['profile'],version=item['version'])
        except (ValueError,KeyError,TypeError,OSError):
            result[name]=dict(status='research',request=role,
                action='Survey this host and research current upstream releases. Rank compatible candidates, review installation with owner when needed and qualify using tool-roles --apply.')
    return result


def install(item):
    """Only explicit, hash-pinned standalone binaries. No downloaded shell commands."""
    spec=item['install']
    url=spec['url']
    size=spec['bytes']
    if not https(url) or type(size)!=int or size<=0:
        raise ValueError('Require HTTPS and exact size')
    target=child(hub.catalogue(),'native/'+item['sha256']+('.exe' if os.name=='nt' else ''))
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            temp=Path(folder)/'binary'
            with urlopen(url,timeout=60) as response, temp.open('xb') as stream:
                if not https(response.geturl()):
                    raise ValueError('Insecure redirect')
                remaining=size
                while remaining:
                    chunk=response.read(min(remaining,1048576))
                    if not chunk:
                        raise ValueError('Incomplete binary')
                    remaining-=len(chunk)
                    stream.write(chunk)
                if response.read(1):
                    raise ValueError('Binary too large')
            if digest(temp)!=item['sha256']:
                raise ValueError('Tool digest mismatch')
            temp.chmod(0o700)
            os.link(temp,target)
    hub.bind(item['profile'],target,item['sha256'],spec['resources'])


def qualify(layout,spec,apply=False):
    name=key(spec['role'])
    role=roles(layout)[name]
    inventory=hub.survey()
    if not apply:
        return dict(request=role,host=inventory)
    errors=[]
    for item in spec['candidates']:
        profile=key(item['profile'])
        try:
            if not covers(role,item):
                raise ValueError('Review source, capabilities, version, formats and rationale')
            probe=item['probe']
            if (not isinstance(probe['args'],list) or not all(isinstance(x,str) for x in probe['args'])
                    or not re.fullmatch('[a-f0-9]{64}',probe['outputSha256'])):
                raise ValueError('Provide a known-answer probe')
            if 'install' in item and not hub.profile(profile).exists():
                install(item)
                inventory=hub.survey()
            p=inventory['profiles'][profile]
            before=read(hub.profile(profile))
            if not p.get('fits') or digest(hub.resolve(profile)[0])!=item['sha256']:
                raise ValueError('Incompatible host or changed executable')
            result=hub.launch(profile,probe['args'],layout.project,capture_output=True,
                              timeout=60,check=True,input=probe.get('stdin','').encode())
            p.update(passed=sha256(result.stdout).hexdigest()==probe['outputSha256'],sha256=item['sha256'])
            if not choose(role,[item],inventory['profiles']) or before!=read(hub.profile(profile)):
                raise ValueError('Probe or identity failed')
            write(receipt(layout,name),dict(project=layout.project,role=role,candidate=item,
                                          profileHash=fingerprint(before)))
            return dict(status='bound',profile=selected(layout,role)['profile'],rejected=errors)
        except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            errors.append(dict(profile=profile,reason=type(exc).__name__))
    return dict(status='pending',rejected=errors)


def launch(layout,name,args,**kwargs):
    item=selected(layout,roles(layout)[key(name)])
    return hub.launch(item['profile'],args,layout.project,**kwargs)

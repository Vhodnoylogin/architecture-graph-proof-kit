"""Portable, project-defined roles. Machine paths and activation receipts stay local."""
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess

from durable_file import durable_bytes


def key(value):
    if not isinstance(value, str) or PureWindowsPath(value).is_reserved() or not re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', value):
        raise ValueError('Expected a portable identifier')
    return value


def direct(path):
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Absolute direct path required')
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
            raise ValueError('Linked path: ' + str(part))
    # Resolve only the deepest existing prefix. A parent may have been
    # created concurrently while Windows resolves a previously absent leaf.
    parent = path
    while not parent.exists():
        if parent == parent.parent:
            raise ValueError('Missing filesystem root')
        parent = parent.parent
    if parent.resolve(strict=True) != parent:
        raise ValueError('Redirected path')
    return path


def child(root, name):
    if not isinstance(name, str) or not name or '\\' in name or any(
            not s or s in ('.', '..') or s.endswith((' ', '.')) or ':' in s or
            PureWindowsPath(s).is_reserved() or s.lower() == '.git' for s in name.split('/')):
        raise ValueError('Unsafe relative path')
    target = direct(root / name)
    if not target.is_relative_to(root) or target == root:
        raise ValueError('Outside configured root')
    return target


def digest(path):
    with direct(path).open('rb') as f:
        from hashlib import file_digest
        return file_digest(f, 'sha256').hexdigest()


def read(path):
    return json.loads(direct(path).read_bytes())


def write(path, obj):
    raw = (json.dumps(obj, sort_keys=True, ensure_ascii=True, indent=2) + '\n').encode()
    direct(path.parent).mkdir(parents=True,exist_ok=True)
    durable_bytes(direct(path), raw)
    if path.read_bytes() != raw:
        raise OSError('Readback differs')


def git(repo, *args):
    from experimental_checkpoint_lfs import status_options
    options = status_options(repo) if args[:1]==('status',) else []
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    if options:
        env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
    return subprocess.run(['git', *options, '--no-optional-locks', '--no-replace-objects', '-C', str(repo), *args],
        env=dict(env,
                 GIT_ALLOW_PROTOCOL='file',GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0'),
        capture_output=True, check=True, timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.decode('utf8').rstrip('\n')


def hook_hashes(folder):
    results = {}
    def visit(parent):
        for path in direct(parent).iterdir():
            direct(path)
            if path.is_dir():
                visit(path)
            elif path.is_file():
                results[path.relative_to(folder).as_posix()] = digest(path)
            else:
                raise ValueError('Unsupported hook object')
    if folder.exists():
        visit(folder)
    return results


def identity(repo):
    if Path(git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo:
        raise ValueError('Unexpected Git root')
    common = direct(Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')))
    local = direct(Path(git(repo, 'rev-parse', '--absolute-git-dir')))
    hooks = direct(Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks')))
    paths = [line[9:] for line in git(repo, 'worktree', 'list', '--porcelain', '-z').split(chr(0))
             if line.startswith('worktree ')]
    if repo not in [Path(p).resolve() for p in paths]:
        raise ValueError('Unregistered checkout')
    remotes = {}
    for name in git(repo, 'remote').splitlines():
        for op in ([], ['--push']):
            url = git(repo, 'remote', 'get-url', *op, '--all', name)
            for u in url.splitlines():
                if u.startswith('file:'):
                    from urllib.request import url2pathname
                    from urllib.parse import urlsplit
                    u = url2pathname(urlsplit(u).path)
                if '://' not in u and not re.match(r'^[^/]+@[^:]+:', u):
                    direct((repo / u).absolute()).resolve(strict=True)
            remotes[name + ('/push' if op else '/fetch')] = sha256(url.encode()).hexdigest()
    return dict(head=git(repo,'rev-parse','HEAD'), branch=git(repo,'rev-parse','--abbrev-ref','HEAD'),
                gitDir=str(local), common=str(common), worktrees=paths, remotes=remotes,
                hooks=str(hooks), hookHashes=hook_hashes(hooks),
                changes=git(repo,'status','--porcelain=v1','-z','--untracked-files=all').split('\0')[:-1])


def bootstrap(root, project, products=()):
    """Seed once. On later runs the versioned journal owns all paths."""
    root = direct(Path(root).absolute())
    manifest = root/'Journal'/'projects'/key(project)/'architecture'/'workspace.json'
    direct(manifest)
    if manifest.exists():
        data = read(manifest)
        if data['project'] != project:
            raise ValueError('Different project manifest')
    else:
        paths = dict(journal='Journal',graph='Graph',tools='Tools',state='local/state',
                     tmp='local/tmp',cache='local/cache',recovery='local/recovery',
                     worktrees='local/worktrees')
        for role in products:
            if key(role) in paths:
                raise ValueError('Reserved role')
            paths[role]='Repositories/'+role
        data=dict(version=1,project=project,products=list(products),paths=paths,cacheBytes=2**30)
    layout=Layout(data,dict(version=1,root=str(root)))
    if not manifest.exists():
        direct(manifest.parent).mkdir(parents=True,exist_ok=True)
        with manifest.open('x',encoding='utf8') as f:
            json.dump(data,f,indent=2)
            f.write(chr(10))
    layout.deploy()
    return data


class Layout:
    def __init__(self, manifest, machine):
        if manifest['version'] != 1 or machine['version'] != 1:
            raise ValueError('Unsupported layout')
        self.project = key(manifest['project'])
        self.root = direct(machine['root'])
        self.machine, self.manifest = machine, manifest
        self.paths = {key(k):child(self.root,v) for k,v in manifest['paths'].items()}
        self.paths.update({key(k):direct(v) for k,v in machine.get('external', {}).items()
                           if k not in self.paths})
        if set(machine.get('external', {})) & manifest['paths'].keys():
            raise ValueError('A role cannot be rebound externally')
        self.repos = ['journal', *manifest['products']]
        roles = ['state','tmp','cache','recovery', *self.repos]
        if 'operations' in self.paths:
            if 'operations' not in manifest['paths']:
                raise ValueError('Operations must stay inside the project')
            roles.append('operations')
        if 'media' in self.paths:
            roles.append('media')
        if 'worktrees' in self.paths:
            if 'worktrees' not in manifest['paths']:
                raise ValueError('Use a dedicated managed worktree root')
            roles.append('worktrees')
        for name in roles:
            if name not in manifest['paths'] or any(
                    other != name and (p.is_relative_to(self.paths[name]) or self.paths[name].is_relative_to(p))
                    for other,p in self.paths.items()):
                raise ValueError('Missing or overlapping role: ' + name)
        if len(roles) != len(set(roles)) or len(set(self.paths.values())) != len(self.paths):
            raise ValueError('Role collision')
        if type(manifest['cacheBytes']) is not int or manifest['cacheBytes'] < 0:
            raise ValueError('Invalid cache budget')

    def require_current(self):
        live = active(self.project)
        if live is None:
            if direct(self.paths['state']/'activation.json').exists():
                raise ValueError('Missing host route. Audit the selected workspace and repeat activation')
            return
        if live.machine != self.machine or live.manifest != self.manifest:
            raise ValueError('Stale workspace binding. Reopen '+str(live.root)+' and use the activated policy')
        issue = session_issue(self.paths['journal'],self.project)
        if issue:
            raise ValueError(issue)

    def deploy(self):
        for role in self.manifest['paths']:
            if role not in self.repos:
                direct(self.paths[role]).mkdir(parents=True, exist_ok=True)
        from graph_layout import ensure
        for product in self.manifest['products']:
            path = self.paths[product]
            if path.is_dir() and (path/'.git').exists() and product in self.manifest['paths']:
                ensure(path)
        return self.paths

    def audit(self, products=None):
        selected = self.repos if products is None else ['journal',*products]
        facts = {k:identity(direct(self.paths[k])) for k in selected}
        issues = []
        if facts['journal']['branch'] != 'projects/' + self.project:
            issues.append('wrong-journal-branch')
        from graph_layout import ensure
        for product in self.manifest['products']:
            if product in selected:
                try:
                    ensure(self.paths[product], create=False)
                except (OSError,ValueError):
                    issues.append('graph-layout:'+product)
        pins = {}
        for role, path in self.paths.items():
            if role in self.repos and role not in selected:
                continue
            if not direct(path).exists():
                issues.append('missing:' + role)
            for name, fact in facts.items():
                if role in ('tmp','cache','state','recovery','media','operations'):
                    for other in [fact['common'],fact['gitDir'],*fact['worktrees']]:
                        if Path(other).is_relative_to(path) or path.is_relative_to(Path(other)):
                            issues.append('git-overlap:' + name)
        # A deployment supplies exact hashes and optional root-specific tokens for
        # hooks, agent configs, instructions, bindings, local services and scripts.
        for name, spec in self.machine['checks'].items():
            file = child(self.paths[spec['role']], spec['file'])
            if not file.is_file() or digest(file) != spec['sha256']:
                issues.append('stale:' + name)
                continue
            pins[name] = digest(file)
            for token in spec.get('contains', []):
                if token.replace('{root}', self.root.as_posix()) not in file.read_text(encoding='utf8'):
                    issues.append('binding:' + name)
        for role in self.manifest.get('requiredChecks', []):
            if role not in pins:
                issues.append('unchecked:' + role)
        entries = self.machine['entrypoints']
        declared = {k for k,v in self.machine['checks'].items() if v.get('entrypoint')}
        if (len(entries) != 1 or entries[0] not in pins or (declared and declared != set(entries))):
            issues.append('entrypoint-count-or-version')
        journal = self.paths['journal']
        for role in selected:
            fact = facts[role]
            for field in ('common','gitDir','hooks'):
                target = Path(fact[field])
                if not target.is_relative_to(self.root) and str(target) not in self.machine.get('sharedGit',[]):
                    issues.append('external-'+field+':'+role)
            for candidate in fact['worktrees']:
                if not Path(candidate).is_dir():
                    issues.append('lost-worktree:'+role)
        for role,expected in self.machine.get('remoteHashes',{}).items():
            if role in selected and facts[role]['remotes'] != expected:
                issues.append('remote:'+role)
        from federated_graph import local_store
        store = local_store(journal,self.project,self.paths.get('graph'))
        generation = store.current()
        if generation:
            view = store.get(generation)
            if view['journalCommit'] != facts['journal']['head']:
                issues.append('refresh-graph')
            for source in view['graph']['sources']['products']:
                if products is not None and source['id'] not in products:
                    continue
                if source['id'] not in facts or source['commit'] != facts[source['id']]['head']:
                    issues.append('source-pin:'+source['id'])
        pointer = journal/'projects'/self.project/'index/dolt-head.json'
        dolt = read(pointer)['commit'] if pointer.exists() else None
        if dolt:
            from dolt_project import ProjectStore
            database = ProjectStore(journal,self.project)
            database.require_checkpoint()
            if database.point_at(facts['journal']['head'])!=dolt or database.native.head()!=dolt:
                issues.append('dolt-pin')
        lock = journal/'architecture-lock.json'
        package = digest(lock) if lock.is_file() else None
        if self.machine.get('packageDigest',package) != package:
            issues.append('stale-package')
        for name,service in self.machine.get('services',{}).items():
            from host_resources import process_identity
            if service['identity'] in ('?',None) or process_identity(service['pid']) != service['identity']:
                issues.append('service:'+name)
        return dict(project=self.project, root=str(self.root), repos=facts, pins=pins, package=package,
                    generation=generation, dolt=dolt,
                    entrypoints=self.machine['entrypoints'],issues=issues)

    def activate(self, previous=None, *, clients=None):
        """Publish a routing receipt after staging. Never rewrite an old checkout."""
        from workspace_storage import route_lease
        with route_lease(self.project,exclusive=True):
            snapshot = self.audit()
            if snapshot['generation'] is None:
                raise ValueError('Refresh the project graph before activation')
            if snapshot['issues']:
                raise ValueError(snapshot['issues'])
            if previous:
                if any(previous[k]!=snapshot[k] for k in ('generation','dolt')):
                    raise ValueError('Rebuild the exact graph and Dolt pair before relocation')
                if previous['package'] != snapshot['package']:
                    raise ValueError('Rehearse a package update separately from relocation')
                if previous['issues']:
                    raise ValueError('Resolve previous workspace diagnostics first')
                if previous['project'] != self.project or previous['repos'].keys() != snapshot['repos'].keys():
                    raise ValueError('Project inventory changed')
                for role, old in previous['repos'].items():
                    current = snapshot['repos'][role]
                    if old['changes'] or current['changes'] or any(
                            old[k] != current[k] for k in ('head','branch','remotes','hookHashes')):
                        raise ValueError('Reconcile checkout, drafts or remote before relocation')
                if any(previous['pins'].get(k) != snapshot['pins'].get(k) for k in ('graph','dolt')):
                    raise ValueError('Graph or database changed')
            from resource_manager import host_state
            registry = direct(host_state()/'workspaces'/(self.project+'.json'))
            old = read(registry) if registry.exists() else None
            if old and old['root'] != str(self.root) and (not previous or old['root'] != previous['root']):
                raise ValueError('Inspect the active workspace before replacing its route')
            if old and (old['machine'] != self.machine or old['manifest'] != self.manifest):
                source = Layout(old['manifest'],old['machine'])
                for path in direct(source.paths['state']/'tasks').glob('*.json'):
                    if read(path)['phase'] != 'done':
                        raise ValueError('Resume and finish outstanding tasks or keep their original binding')
                if old['root'] != str(self.root):
                    fresh = source.audit()
                    if any(previous[k]!=fresh[k] for k in ('project','repos','generation','dolt','package','pins')):
                        raise ValueError('Previous root changed. Refresh the relocation snapshot')
            from workspace_clients import transition
            from uuid import uuid4
            roster = transition(self, old or {}, clients)
            if previous and previous['root'] != str(self.root):
                from workspace_isolation import require_separate
                if not old:
                    raise ValueError('Activate the original root before relocating it')
                if previous['root'] != old['root']:
                    raise ValueError('Check the active root before relocation')
                require_separate(Layout(old['manifest'],old['machine']),self)
            mark_managed(self)
            write(self.paths['state'] / 'activation.json', snapshot)
            write(registry,dict(project=self.project,root=str(self.root),journal=str(self.paths['journal']),
                                package=snapshot['package'],pins=snapshot['pins'],
                                manifest=self.manifest,machine=self.machine,
                                activationId=str(uuid4()),expectedClients=roster))
            # An older installation may still be polling this host. Do not
            # invalidate a successful route switch if telemetry is unavailable.
            import sqlite3
            import cycle_supervisor
            try:
                cycle_supervisor.upgrade_observation()
            except (OSError, sqlite3.Error) as error:
                snapshot['observationWarning'] = str(error)
            return snapshot


def active(project):
    from resource_manager import host_state
    path = direct(host_state()/'workspaces'/(key(project)+'.json'))
    if not path.is_file():
        return None
    binding = read(path)
    layout = Layout(binding['manifest'],binding['machine'])
    if (layout.project != project or binding['project'] != project or layout.root != Path(binding['root'])
            or layout.paths['journal'] != Path(binding['journal'])):
        raise ValueError('Inconsistent active project route')
    receipt = read(child(layout.paths['state'],'activation.json'))
    if any(receipt[k]!=binding[k] for k in ('project','root','package','pins')):
        raise ValueError('Activation receipt and host route differ. Audit and repeat activation')
    return layout


def route_marker(repo, project):
    return Path(repo).resolve().parent/'local'/'managed-workspaces'/(key(project)+'.json')


def mark_managed(layout):
    repo = layout.paths['journal']
    write(direct(route_marker(repo,layout.project)), dict(project=layout.project,journal=str(repo)))


_ADMIN = object()


def session_issue(repo,project,*,cwd=_ADMIN):
    layout = active(project)
    if layout is None:
        if route_marker(repo,project).exists():
            from resource_manager import host_state
            return ('Missing host route for managed journal. Check the client host location '
                    +str(host_state())+' and sandbox LOCALAPPDATA before reactivation. '
                    'Use the configured AGPK_HOST_STATE when available.')
        return None
    if Path(repo).resolve() != layout.paths['journal']:
        return 'Stale journal. Reopen ' + str(layout.root) + ' and verify the workspace activation.'
    if cwd is not _ADMIN:
        if not cwd or not isinstance(cwd,(str,Path)):
            return 'Missing client cwd. Reopen '+str(layout.root)
        directory = Path(cwd)
        if (not directory.is_absolute() or not directory.is_dir() or not directory.resolve().is_relative_to(layout.root)
                or layout.manifest.get('migrationSlots') is True and
                directory.resolve().is_relative_to(layout.root/'migration-slots')):
            return 'Client directory outside active workspace. Reopen ' + str(layout.root)
    saved = read(layout.paths['state']/'activation.json')
    if 'clientFiles' in saved:
        from workspace_upgrade import _client_files
        try:
            if _client_files(Path(repo),project)!=saved['clientFiles']:
                return 'Client bindings changed. Verify project instructions and regenerate client hooks.'
        except (ValueError,KeyError,TypeError,OSError) as error:
            return 'Review the client bindings for this journal. '+str(error)
    lock = Path(repo)/'architecture-lock.json'
    if saved['package'] != (digest(lock) if lock.is_file() else None):
        return 'AGPK package changed. Run workspace audit and revalidate this session.'
    for name,spec in layout.machine['checks'].items():
        path = child(layout.paths[spec['role']],spec['file'])
        if not path.is_file() or digest(path)!=saved['pins'].get(name):
            return 'AGPK binding changed: '+name+'. Run workspace audit and revalidate this session.'
    return None

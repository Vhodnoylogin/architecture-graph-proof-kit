"""Bind a portable local product ID to an owner-selected Git origin."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from urllib.request import url2pathname


LOCAL_ID = re.compile(r'agpk-local:([0-9a-f]{32})')
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def is_local(repository):
    return isinstance(repository, str) and LOCAL_ID.fullmatch(repository) is not None


def _path(value):
    if not isinstance(value, str) or not value or any(ord(char) < 32 for char in value):
        raise ValueError('A local product origin needs a valid path')
    if value.startswith('file:'):
        uri = urlsplit(value)
        if uri.netloc or uri.query or uri.fragment:
            raise ValueError('Use a hostless local file URL for a local product')
        value = url2pathname(uri.path)
    path = Path(value)
    if not path.is_absolute() or value.startswith(('//', '\\\\')):
        raise ValueError('A local product origin needs an absolute path on this machine')
    if os.name == 'nt':
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4:
            raise ValueError('A local product origin cannot use a network drive')
    return path


def _observe_git(repo, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1', GIT_OPTIONAL_LOCKS='0',
               GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.run(['git', '--no-replace-objects', '-C', str(repo), *args],
                          env=env, capture_output=True, timeout=15,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _binding(journal, repository):
    if journal is None or not is_local(repository):
        raise ValueError('Select the owner journal and local product identity')
    identifier = LOCAL_ID.fullmatch(repository)[1]
    path = Path(journal).resolve().parent / 'local' / 'product-identities' / f'{identifier}.json'
    if path.resolve() != path:
        raise ValueError('Use a direct local product identity file')
    try:
        with path.open('rb') as stream:
            raw = stream.read(4097)
        value = json.loads(raw) if len(raw) <= 4096 else None
    except (FileNotFoundError, ValueError) as error:
        raise ValueError('Configure the owner local product identity before enrollment') from error
    if (isinstance(value,dict) and set(value)=={'version','origin','anchor','verifiedHead'}
            and type(value['version']) is int and value['version']==2
            and all(isinstance(value[k],str) and COMMIT.fullmatch(value[k]) for k in ('anchor','verifiedHead'))):
        return _network_origin(value['origin']), value['anchor']
    if (not isinstance(value, dict) or value.keys() != {'version', 'origin', 'anchor'}
            or type(value['version']) is not int or value['version'] != 1
            or not isinstance(value['anchor'], str) or not COMMIT.fullmatch(value['anchor'])):
        raise ValueError('A local product identity needs an exact Git anchor and a local bare origin')
    origin = _path(value['origin'])
    if not origin.is_dir() or origin.resolve() != origin:
        raise ValueError('The owner product origin must be a direct local bare repository')
    return origin, value['anchor']


def _network_url(value):
    """Recognize ordinary Git network URLs and the SCP spelling of SSH."""
    if '://' in value:
        url = urlsplit(value)
        return url.scheme in {'http', 'https', 'ssh', 'git'} and bool(url.hostname and url.path)
    if value.startswith('file:') or re.match(r'^[A-Za-z]:', value):
        return False
    return bool(re.fullmatch(r'(?:[^@/:\s]+@)?(?:[\w.-]+|\[[0-9a-fA-F:]+\]):[^:].*', value))


def verify_push_target(repository, journal, destination, *, remote='origin', git=None):
    """Compare Git's requested and effective destinations without contacting a remote."""
    origin, _ = _binding(journal, repository)
    if any(not isinstance(item, str) or not item or any(ord(c) < 32 for c in item)
           for item in (remote, destination)):
        raise ValueError('Invalid Git push destination')
    if remote == 'origin':
        if isinstance(origin,str):
            if destination != origin:
                raise ValueError('The network origin differs from its verified binding')
            return
        if _path(destination) != origin:
            raise ValueError('The push destination differs from the owner local origin')
        return
    network = _network_url(destination)
    if remote == destination:
        if not network and _path(destination) != origin:
            raise ValueError('Choose a named remote for an additional local destination')
        return
    if git is None:
        raise ValueError('A named destination requires the product checkout')
    # Compare the raw configuration and both effective URLs with the exact hook
    # argument. Multiple URLs, divergent pushurl and URL rewrites cannot opt in.
    expected = destination.encode('utf-8')
    for key in ('url', 'pushurl'):
        result = git('config', '--local', '--null', '--get-all', f'remote.{remote}.{key}', check=False)
        if key == 'pushurl' and result.returncode == 1 and not result.stdout:
            continue
        if result.returncode or result.stdout != expected + b'\0':
            raise ValueError('The push destination differs from the single configured remote URL')
    for options in ((), ('--push',)):
        result = git('remote', 'get-url', *options, '--all', '--', remote, check=False)
        if result.returncode or result.stdout != expected + b'\n':
            raise ValueError('The effective remote URL differs from the selected destination')
    if not network:
        target = _path(destination)
        if target.resolve() != target:
            raise ValueError('Use a direct local path for an additional Git remote')


def verify_push_revision(repository, journal, checkout_path, revision):
    """A pushed ref can name a different history from the working HEAD."""
    if not isinstance(revision, str) or not COMMIT.fullmatch(revision):
        raise ValueError('Use the full product commit for the pushed revision')
    _, anchor = _binding(journal, repository)
    if _observe_git(checkout_path, 'merge-base', '--is-ancestor', anchor, revision).returncode:
        raise ValueError('The pushed revision does not descend from the owner Git anchor')


def verify_local_origin(repository, journal, checkout, git, *, revision='HEAD'):
    """Use only Git metadata and the owner binding to verify an exact local product."""
    if revision != 'HEAD' and (not isinstance(revision, str) or not COMMIT.fullmatch(revision)):
        raise ValueError('Use the product working HEAD or a full Git commit for the origin check')
    origin, anchor = _binding(journal, repository)
    fetch_key = ('config', '--local', '--get-all', 'remote.origin.url')
    push_key = ('config', '--local', '--get-all', 'remote.origin.pushurl')
    fetch = ('remote', 'get-url', '--all', 'origin')
    push = ('remote', 'get-url', '--push', '--all', 'origin')
    for command in (fetch_key, push_key, fetch, push):
        result = git(*command, check=False)
        urls = result.stdout.decode('utf-8').removesuffix('\n').split('\n') if result.stdout else []
        if command == push_key and result.returncode == 1 and not urls:
            continue  # Git defaults the push URL to the configured fetch origin.
        if result.returncode or len(urls) != 1 or (
                urls[0]!=origin if isinstance(origin,str) else _path(urls[0]).resolve()!=origin):
            raise ValueError('The product checkout origin or push URL differs from the owner local origin')
    if isinstance(origin,str):
        verify_push_revision(repository,journal,checkout,
            _observe_git(checkout,'rev-parse','HEAD').stdout.decode().strip() if revision=='HEAD' else revision)
        return
    bare = _observe_git(origin, 'rev-parse', '--is-bare-repository', '--absolute-git-dir')
    details = bare.stdout.decode('utf-8').splitlines()
    approved = _observe_git(origin, 'rev-parse', '--verify', f'{anchor}^{{commit}}')
    if (bare.returncode or len(details) != 2 or details[0] != 'true' or Path(details[1]).resolve() != origin
            or approved.returncode
            or approved.stdout.strip() != anchor.encode('ascii')):
        raise ValueError('The owner bare origin lacks the exact approved Git anchor')
    if _observe_git(checkout, 'merge-base', '--is-ancestor', anchor, revision).returncode:
        raise ValueError('The product checkout revision does not descend from the owner Git anchor')


def _network_origin(url):
    from dolt_native import git_remote_url
    if not isinstance(url,str) or not _network_url(url) or url.startswith('git+'):
        raise ValueError('Choose a reviewed HTTPS or SSH product repository')
    try:
        git_remote_url(url)
    except RuntimeError as exc:
        raise ValueError('Use a credential-free HTTPS or SSH remote') from exc
    return url


def _remote_tip(checkout,url,branch):
    ref = 'refs/heads/'+branch
    env = dict(os.environ,GIT_NO_LAZY_FETCH='1',GIT_TERMINAL_PROMPT='0')
    from package_runtime import restrict_transport
    restrict_transport('https' if url.startswith('https://') else 'ssh',env)
    args = ['git','--no-optional-locks','-C',str(checkout),'ls-remote']
    def query(*values):
        return subprocess.run([*args,*values],env=env,capture_output=True,check=True,
            timeout=45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout.decode().splitlines()
    if query('--get-url',url)!=[url]:
        raise ValueError('Unexpected Git URL rewriting')
    line, = query('--exit-code','--heads',url,ref)
    head,name = line.split()
    if name!=ref or not COMMIT.fullmatch(head):
        raise ValueError('Review the exact remote branch')
    return head


def promote(repository,journal,checkout,url,*,apply=False):
    """Retain the portable product id. No push, branch move or removal of old objects."""
    from workspace_layout import child,direct,git,read,write
    from resource_manager import singleton
    checkout = direct(checkout)
    journal = direct(journal)
    url = _network_origin(url)
    if not is_local(repository):
        raise ValueError('Use an enrolled local product ID')
    key = LOCAL_ID.fullmatch(repository)[1]
    path = child(journal.parent,'local/product-identities/'+key+'.json')
    recovery = child(journal.parent,'local/recovery/product-origin/'+key+'.json')
    def observe(*args,check=False):
        return _observe_git(checkout,*args)
    with singleton('product-origin-'+key):
        origin,anchor = _binding(journal,repository)
        head = git(checkout,'rev-parse','HEAD')
        branch = git(checkout,'branch','--show-current')
        if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._/-]*',branch):
            raise ValueError('Select a named product branch')
        if isinstance(origin,str):
            if origin!=url:
                raise ValueError('Review the previously selected network binding')
            verify_local_origin(repository,journal,checkout,observe)
            return dict(status='bound',commit=head,anchor=anchor)
        previous = read(path)
        planned = dict(version=2,anchor=anchor,verifiedHead=head,origin=url)
        intent = dict(previous=previous,proposed=planned,checkout=str(checkout),branch=branch)
        resume = recovery.exists() and read(recovery)==intent
        if not resume:
            verify_local_origin(repository,journal,checkout,observe)
        if git(checkout,'status','--porcelain') or _observe_git(checkout,'config','--get-all','remote.origin.pushurl').returncode!=1:
            raise ValueError('Preserve drafts and review explicit push URLs first')
        if not apply:
            return dict(status='preview',branch=branch,commit=head,anchor=anchor,remote=url)
        if _remote_tip(checkout,url,branch)!=head:
            raise ValueError('Remote history differs from local branch. Reconcile before rebinding')
        if recovery.exists() and not resume:
            raise ValueError('Review the previous migration intent')
        current = git(checkout,'remote','get-url','origin')
        if (current!=url or not resume) and _path(current).resolve()!=origin:
            raise ValueError('Unexpected intermediate origin')
        if git(checkout,'rev-parse','HEAD')!=head or git(checkout,'branch','--show-current')!=branch:
            raise ValueError('Product changed while verifying remote')
        write(recovery,intent)
        if current!=url:
            git(checkout,'remote','set-url','origin',url)
        if any(git(checkout,'remote','get-url',*options,'--all','origin')!=url
               for options in ([],['--push'])):
            raise ValueError('Check effective fetch and push destinations before retry')
        write(path,planned)
        verify_local_origin(repository,journal,checkout,observe)
        return dict(status='bound',commit=head,anchor=anchor)

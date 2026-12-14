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
    if journal is None:
        raise ValueError('Select the owner journal for a local-only product')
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
    if (not isinstance(value, dict) or value.keys() != {'version', 'origin', 'anchor'}
            or type(value['version']) is not int or value['version'] != 1
            or not isinstance(value['anchor'], str) or not COMMIT.fullmatch(value['anchor'])):
        raise ValueError('A local product identity needs an exact Git anchor and a local bare origin')
    origin = _path(value['origin'])
    if not origin.is_dir() or origin.resolve() != origin:
        raise ValueError('The owner product origin must be a direct local bare repository')
    return origin, value['anchor']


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
        urls = result.stdout.decode('utf-8').splitlines()
        if command == push_key and result.returncode == 1 and not urls:
            continue  # Git defaults the push URL to the configured fetch origin.
        if result.returncode or len(urls) != 1 or _path(urls[0]).resolve() != origin:
            raise ValueError('The product checkout origin or push URL differs from the owner local origin')
    bare = _observe_git(origin, 'rev-parse', '--is-bare-repository', '--absolute-git-dir')
    details = bare.stdout.decode('utf-8').splitlines()
    approved = _observe_git(origin, 'rev-parse', '--verify', f'{anchor}^{{commit}}')
    if (bare.returncode or len(details) != 2 or details[0] != 'true' or Path(details[1]).resolve() != origin
            or approved.returncode
            or approved.stdout.strip() != anchor.encode('ascii')):
        raise ValueError('The owner bare origin lacks the exact approved Git anchor')
    if _observe_git(checkout, 'merge-base', '--is-ancestor', anchor, revision).returncode:
        raise ValueError('The product checkout revision does not descend from the owner Git anchor')

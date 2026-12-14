"""Per-product verification policy and checkout-local development context."""
from pathlib import Path
import re
import subprocess

import dependency_graph as graph
from layout import project_path, project_relative
from product_development import ids, read_json
from storage_io import atomic_write


POLICY = 'knowledge/product-controls.json'
CHECK_METHODS = {'test', 'review', 'measurement'}


def minimum_record_version(policy):
    workflow = policy.get('workflow', 1) if policy else 1
    return max(3, workflow) if workflow >= 2 else 2


def require_plan(policy, plan):
    workflow = policy.get('workflow', 1) if policy else 1
    if plan['version'] < workflow:
        raise ValueError(f'Workflow {workflow} requires plan version {workflow} or later')


def development_branches(settings):
    """Return exact short names from the installed transport policy."""
    if 'developmentBranches' not in settings:
        return ()
    names = settings['developmentBranches']
    if (not isinstance(names, list) or not names
            or any(not isinstance(name, str) or name.casefold() in {'main', 'master', 'head'}
                   or name.casefold().startswith('refs/') or '..' in name
                   or any(not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*', part)
                          or part.lower().endswith(('.', '.lock')) for part in name.split('/'))
                   for name in names) or len(names) != len(set(names))):
        raise ValueError('Declare distinct short development branch names outside main, master and HEAD')
    return tuple(names)


def verification_inputs(settings):
    """Transport destinations are neither proof inputs nor part of a tested tree."""
    return {key: value for key, value in settings.items() if key != 'developmentBranches'}


def check_policy(data):
    if (not isinstance(data, dict) or data.keys() != {'version', 'products'}
            or type(data['version']) is not int or data['version'] != 1
            or not isinstance(data['products'], dict) or not ids(list(data['products']))):
        raise ValueError('Invalid product control policy')
    for product, policy in data['products'].items():
        if (not isinstance(policy, dict) or 'requiredChecks' not in policy
                or policy.keys() - {'requiredChecks', 'workflow', 'developmentBranches'}
                or not ids(policy['requiredChecks']) or not policy['requiredChecks']
                or not set(policy['requiredChecks']) <= CHECK_METHODS
                or ('workflow' in policy and (type(policy['workflow']) is not int or policy['workflow'] not in (2, 3, 4)
                                              or 'test' not in policy['requiredChecks']))):
            raise ValueError(f'{product}: declare the required implementation checks')
        development_branches(policy)
    return data['products']


def read_policy(repo, pid):
    path = project_path(repo, pid) / POLICY
    if path.is_symlink():
        raise ValueError('Product control policy must be a regular journal file')
    return check_policy(read_json(path)[1]) if path.is_file() else {}


def enrolled(repo, pid, product):
    return read_policy(repo, pid).get(product)


def preserve_policy(repo, pid):
    """An ordinary journal commit cannot turn off an enrolled check."""
    name = f'{project_relative(pid)}/{POLICY}'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    old = subprocess.run(['git', '-C', str(repo), 'show', f'HEAD:{name}'], capture_output=True, timeout=15,
                         creationflags=flags)
    old_products = check_policy(graph.parse(old.stdout)) if old.returncode == 0 else {}
    staged = subprocess.run(['git', '-C', str(repo), 'show', ':' + name], capture_output=True, timeout=15,
                            creationflags=flags)
    new_products = check_policy(graph.parse(staged.stdout)) if staged.returncode == 0 else {}
    if any(product not in new_products
           or not set(policy['requiredChecks']) <= set(new_products[product]['requiredChecks'])
           or policy.get('workflow', 1) > new_products[product].get('workflow', 1)
           for product, policy in old_products.items()):
        raise ValueError('An enrolled product, implementation check or workflow cannot be removed by an ordinary save')


def _context_file(checkout):
    result = subprocess.run(['git', '-C', str(checkout), 'rev-parse', '--absolute-git-dir'],
                            capture_output=True, check=True, timeout=15,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return Path(result.stdout.decode('utf-8').strip()) / 'product-gate' / 'context.json'


def _start_value(repo, pid, product, commit):
    return {'version': 1, 'journal': repo.resolve().as_posix(), 'project': pid, 'product': product, 'commit': commit}


def remember_start(repo, pid, product, checkout, commit):
    atomic_write(_context_file(checkout), graph.compact(_start_value(repo, pid, product, commit)) + '\n')


def require_start(repo, pid, product, checkout, commit):
    path = _context_file(checkout)
    if not path.is_file() or read_json(path)[1] != _start_value(repo, pid, product, commit):
        raise ValueError('Run product-development.py start with --product-checkout for this checkout and revision')

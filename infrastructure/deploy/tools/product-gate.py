"""Verify explicit implementation checkpoints and product publication against reviewed plans."""
import argparse
from contextlib import contextmanager
from importlib import import_module
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

import cycle_supervisor as supervisor
import dependency_graph as graph
from dolt_project import ProjectStore
from layout import project_path, project_relative
import product_development as development
import product_identity
import product_source_graph
from product_controls import development_branches, minimum_record_version, require_plan, verification_inputs
from product_local_git import HEADER, LOCAL_HOOKS, PRIOR_COMMIT_HOOK, is_legacy_hook, local_hook_source, migrate
from save_lock import SaveLock
from storage_io import atomic_write


graph_cli = import_module('dependency-graph')
REPO = Path(__file__).resolve().parents[3]
STATE = 'ai-product-gate'
HOOKS = (*LOCAL_HOOKS, 'pre-push')
REFERENCE = {'path', 'sha256', 'receipt', 'receiptSha256'}
LFS_HOOK = 'pre-push.ai-product-gate-git-lfs'
LFS_HOOK_SHA256 = 'a52d0510d0f8c75e27852156ec6f7791f0d8ed65fc58fcc368dd1de0a60a1d74'
CHAINED_HOOKS = ('pre-commit', 'pre-push')
PRESERVABLE_HOOKS = (*CHAINED_HOOKS, 'reference-transaction')


class Checkout:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if Path(self.text('rev-parse', '--show-toplevel')).resolve() != self.path:
            raise ValueError('Use the root of the product checkout')
        self.private = Path(self.text('rev-parse', '--absolute-git-dir')).resolve()
        self.common = Path(self.text('rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()

    def run(self, *args, check=True):
        return graph_cli.git(self.path, *args, check=check)

    def text(self, *args, check=True):
        return self.run(*args, check=check).stdout.decode('utf-8').strip()

    def head(self):
        return self.text('rev-parse', '--verify', 'HEAD^{commit}')

    def branch(self):
        return self.text('symbolic-ref', '--quiet', 'HEAD', check=False)

    def clean(self):
        return not self.run('status', '--porcelain=v1', '-z', '--untracked-files=all').stdout

    @property
    def binding_path(self):
        return self.common / STATE / 'project.json'

    @property
    def plan_path(self):
        return self.private / STATE / 'plan.json'

    def hooks_path(self):
        configured = self.text('config', '--path', '--get', 'core.hooksPath', check=False)
        default = self.common / 'hooks'
        if (configured and (self.path / configured).resolve() != default) or default.resolve() != default:
            raise ValueError('Existing core.hooksPath or hooks symlink requires a reviewed hook installation')
        return default

    def verify_origin(self, repository, journal=None):
        if product_identity.is_local(repository):
            product_identity.verify_local_origin(repository, journal, self.path, self.run)
            return
        expected = development.repository_identity(repository)
        fetch = self.text('remote', 'get-url', '--all', 'origin').splitlines()
        push = self.text('remote', 'get-url', '--push', '--all', 'origin').splitlines()
        if any(len(urls) != 1 or development.repository_identity(urls[0]) != expected for urls in (fetch, push)):
            raise ValueError('The product checkout origin or push URL differs from the enrolled repository')


@contextmanager
def journal_environment(checkout):
    """Git hooks export repository-local variables. Keep them out of the journal's Git commands."""
    names = checkout.text('rev-parse', '--local-env-vars').splitlines()
    saved = {name: os.environ.pop(name) for name in names if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def read_metadata(path):
    if path.is_symlink():
        raise ValueError(f'Product gate metadata may not be a symlink: {path.name}')
    return development.read_json(path)[1]


def write_metadata(path, value):
    atomic_write(path, graph.compact(value) + '\n')


def hook_source(hook):
    if hook in LOCAL_HOOKS:
        return local_hook_source(hook)
    command = ' '.join(shlex.quote(value) for value in (Path(sys.executable).as_posix(),
                         Path(__file__).resolve().as_posix(), hook))
    return '#!/bin/sh\n' + HEADER + 'exec ' + command + ' "$@"\n'


def is_lfs_hook(path):
    return (not path.is_symlink() and path.is_file()
            and graph.digest(path.read_bytes().replace(b'\r\n', b'\n')) == LFS_HOOK_SHA256)


def hook_states(checkout, journal=None):
    path = checkout.hooks_path()
    states = {}
    for hook in HOOKS:
        current = path / hook
        if current.is_symlink() or (current.exists() and not current.is_file()):
            states[hook] = 'foreign'
        elif not current.exists():
            states[hook] = 'missing'
        elif hook == 'pre-push' and is_lfs_hook(current) and os.access(current, os.X_OK):
            states[hook] = 'git-lfs'
        else:
            data = current.read_bytes()
            if data == hook_source(hook).encode('utf-8') and os.access(current, os.X_OK):
                states[hook] = 'active'
            elif (hook in LOCAL_HOOKS and journal is not None and os.access(current, os.X_OK)
                  and is_legacy_hook(data, hook, journal)):
                states[hook] = 'legacy'
            else:
                owned_push = hook == 'pre-push' and HEADER.encode('utf-8') in data[:120]
                states[hook] = 'owned' if owned_push else 'foreign'
    return states


def preservation_pins(value):
    if (not isinstance(value, dict) or not value or set(value) - set(PRESERVABLE_HOOKS)
            or any(not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                   for digest in value.values())):
        raise ValueError('Preserve only named existing Git hooks with their exact SHA-256 hashes')
    return value


def preservation_manifest(path):
    manifest = read_metadata(path)
    if (not isinstance(manifest, dict) or set(manifest) != {'version', 'hooks'}
            or type(manifest['version']) is not int or manifest['version'] != 1):
        raise ValueError('Invalid existing Git hook preservation manifest')
    return preservation_pins(manifest['hooks'])


def preserved_hook_name(hook):
    return hook + '.ai-product-gate-prior' if hook in CHAINED_HOOKS else hook


def verified_hook_bytes(path, digest):
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f'Pinned existing Git hook is missing or not executable: {path.name}')
    content = path.read_bytes()
    if graph.digest(content) != digest:
        raise ValueError(f'Pinned existing Git hook bytes changed: {path.name}')
    return content


def verify_preserved_hooks(checkout, pins, pending=()):
    hooks = checkout.hooks_path()
    for name in PRESERVABLE_HOOKS:
        path = hooks / preserved_hook_name(name)
        if name not in pins:
            if name in CHAINED_HOOKS and (path.exists() or path.is_symlink()):
                raise ValueError(f'Unexpected unpinned Git hook companion: {path.name}')
            continue
        if name not in pending or path.exists() or path.is_symlink():
            verified_hook_bytes(path, pins[name])


def save_preserved_hook(path, content):
    if path.exists() or path.is_symlink():
        verified_hook_bytes(path, graph.digest(content))
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(temporary.stat().st_mode | 0o111)
        # Create the companion only if the name is still free.
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run_preserved_hook(checkout, data, hook, args=(), input_bytes=None):
    digest = data.get('preservedHooks', {}).get(hook)
    if digest is None:
        return
    name = preserved_hook_name(hook)
    path = checkout.hooks_path() / name
    verified_hook_bytes(path, digest)
    command = ['git', 'hook', 'run']
    if input_bytes is None:
        result = subprocess.run([*command, name, '--', *args], cwd=checkout.path)
    else:
        # Both hook implementations must see the same complete pre-push ref stream.
        state = checkout.common / STATE
        if state.resolve() != state:
            raise ValueError('Refusing redirected product hook state')
        with tempfile.TemporaryDirectory(dir=state) as directory:
            stdin = Path(directory) / 'refs'
            stdin.write_bytes(input_bytes)
            result = subprocess.run([*command, '--to-stdin=' + str(stdin), name, '--', *args],
                                    cwd=checkout.path)
    verified_hook_bytes(path, digest)
    if result.returncode:
        raise ValueError(f'Preserved Git hook {hook} rejected the operation (exit {result.returncode})')


def binding(checkout):
    if not checkout.binding_path.is_file():
        raise ValueError('Install the product gate for this product checkout')
    data = read_metadata(checkout.binding_path)
    fields = {'version', 'journal', 'project', 'product', 'repository', 'gitLfs'}
    if (not isinstance(data, dict) or not fields <= set(data)
            or set(data) - fields - {'preservedHooks', 'developmentBranches'}
            or type(data['version']) is not int or data['version'] != 1 or not isinstance(data['journal'], str)
            or not isinstance(data['repository'], str) or type(data['gitLfs']) is not bool
            or not all(development.ids([data[key]]) for key in ('product', 'project'))):
        raise ValueError('Invalid product gate binding')
    development_branches(data)
    checkout.verify_origin(data['repository'], Path(data['journal']))
    preserved = checkout.hooks_path() / LFS_HOOK
    if data['gitLfs'] and not is_lfs_hook(preserved):
        raise ValueError('The preserved Git LFS pre-push hook is missing or changed')
    pins = preservation_pins(data['preservedHooks']) if 'preservedHooks' in data else {}
    verify_preserved_hooks(checkout, pins)
    return data


def require_binding(checkout, repo, project, product=None):
    data = binding(checkout)
    selected = Path(repo).resolve()
    bound = Path(data['journal']).resolve()
    product = product or data['product']
    if (bound, data['project'], data['product']) != (selected, project, product):
        raise ValueError(
            f'Product checkout is bound to {bound} ({data["project"]}/{data["product"]}); '
            f'selected {selected} ({project}/{product}). Use the bound journal or install the gate '
            'on an independent product clone for the selected journal.'
        )
    inactive = [f'{hook}={state}' for hook, state in hook_states(checkout, bound).items()
                if state not in {'active', 'legacy'}]
    if inactive:
        raise ValueError('Product Git hooks are inactive for the bound journal: ' + ', '.join(inactive)
                         + '. Run product-gate.py audit and reinstall from the bound journal.')
    return data


def saved_graph(repo, project):
    active, _ = graph_cli.active_project(repo)
    if active != project:
        raise ValueError('The bound product gate journal is not on its active project branch')
    store = ProjectStore(repo, project)
    commit = graph_cli.commit_sha(repo, 'HEAD')
    revision = store.point_at(commit)
    if not revision:
        raise ValueError('The bound product gate journal needs a saved Git and Dolt pair')
    rows, edges = store.native.graph_snapshot(revision)
    return commit, revision, graph.validate(rows, edges), edges


def policy_at(repo, project, revision):
    controls = import_module('product_controls')
    path = f'{project_relative(project)}/knowledge/product-controls.json'
    entry = graph_cli.git(repo, 'ls-tree', '-z', revision, '--', path).stdout
    return controls.check_policy(graph.parse(graph_cli.blob(repo, revision, path))) if entry else {}


def required_checks(policy, product):
    if product not in policy:
        raise ValueError('Product is no longer enrolled in the saved journal policy')
    return policy[product]['requiredChecks']


def install(checkout, repo, product, read_only=False, preserve=None):
    previous = binding(checkout) if checkout.binding_path.exists() else None
    states = hook_states(checkout, Path(previous['journal']) if previous else None)
    current_pins = previous.get('preservedHooks', {}) if previous else {}
    pins = preservation_manifest(preserve) if preserve is not None else current_pins
    if previous and pins != current_pins:
        raise ValueError('The existing product binding has a different Git hook preservation manifest')
    path = checkout.hooks_path()
    pending = {name: verified_hook_bytes(path / name, pins[name]) for name in CHAINED_HOOKS
               if name in pins and states[name] == 'foreign'}
    occupied = [name for name, state in states.items() if state == 'foreign' and name not in pending]
    if occupied:
        raise ValueError('Existing Git hooks were preserved: ' + ', '.join(occupied))
    verify_preserved_hooks(checkout, pins, pending)
    with journal_environment(checkout):
        project, settings = graph_cli.active_project(repo)
        revision, _, nodes, _ = saved_graph(repo, project)
        policies = policy_at(repo, project, revision)
        checks = required_checks(policies, product)
        development.product_id(nodes, product)
        repository = nodes[product]['payload']['repository']
    checkout.verify_origin(repository, repo)
    preserved = path / LFS_HOOK
    lfs = states['pre-push'] == 'git-lfs' or bool(previous and previous['gitLfs'])
    if preserved.exists() or preserved.is_symlink():
        if not lfs or not is_lfs_hook(preserved):
            raise ValueError('Existing Git LFS hook companion was preserved')
        if states['pre-push'] == 'git-lfs' and (path / 'pre-push').read_bytes() != preserved.read_bytes():
            raise ValueError('Existing Git LFS hook differs from the preserved companion')
    proposed = {'version': 1, 'journal': str(repo), 'project': project, 'product': product,
                'repository': repository, 'gitLfs': lfs}
    if pins:
        proposed['preservedHooks'] = pins
    branches = development_branches(policies[product])
    if branches:
        proposed['developmentBranches'] = list(branches)
    if previous and verification_inputs(previous) != verification_inputs(proposed):
        raise ValueError('This repository is already bound to a different product journal')
    client_hooks = 'unchecked'
    if not read_only:
        supervisor.enable(repo, project)
        if supervisor.configure_client(repo, project, settings.get('aiAdapter')):
            client_hooks = 'requires-client-trust'
        else:
            client_hooks = 'no-supported-adapter'
        if lfs and not preserved.is_file():
            atomic_write(preserved, (path / 'pre-push').read_bytes().decode('utf-8'))
        for name, contents in pending.items():
            save_preserved_hook(path / preserved_hook_name(name), contents)
        verify_preserved_hooks(checkout, pins)
        write_metadata(checkout.binding_path, proposed)
        for hook, state in states.items():
            if state != 'active':
                target = path / hook
                if hook in pending:
                    verified_hook_bytes(target, pins[hook])
                atomic_write(target, hook_source(hook))
                target.chmod(target.stat().st_mode | 0o111)
        states = hook_states(checkout)
        if set(states.values()) != {'active'}:
            raise ValueError('Could not confirm every installed product Git hook')
        if not supervisor.register(repo, project, product, checkout.path, checkout.head(), 'test' in checks,
                                   verified_tests=policies[product].get('workflow', 1) >= 4):
            raise ValueError('Could not register the checkout for AGPK product edit checks')
    result = {'status': 'ready' if read_only else 'installed', 'product': product, 'hooks': states, 'gitLfs': lfs,
              'clientHooks': client_hooks}
    if pins:
        result['preservedHooks'] = pins
    if branches:
        result['developmentBranches'] = list(branches)
    return result


def plan_reference(repo, project, plan_path, receipt_path):
    journal = project_path(repo, project)
    plan_path = Path(plan_path)
    receipt_path = Path(receipt_path)
    plan, receipt = (path.relative_to(journal).as_posix() for path in (plan_path, receipt_path))
    return {'path': plan, 'sha256': graph.digest(plan_path.read_bytes()),
            'receipt': receipt, 'receiptSha256': graph.digest(receipt_path.read_bytes())}


def prepare_plan(project_repo, pid, product_checkout, plan_path, receipt_path):
    """Attach a plan already proved by the journal workflow to its exact clean product baseline."""
    repo = Path(project_repo).resolve()
    checkout = Checkout(product_checkout)
    data = require_binding(checkout, repo, pid)
    product_plan = import_module('product_plan')
    plan = product_plan.read_plan(repo, pid, plan_path)
    receipt = product_plan.read_receipt(repo, pid, receipt_path)
    head = checkout.head()
    if receipt['product'] != data['product'] or head != receipt['productCommit'] or not checkout.clean():
        raise ValueError('Record the proved plan from its exact clean product baseline before editing')
    if plan.get('tests'):
        from product_test_efficacy import parent_imports
        from uuid import uuid4
        folder = repo.parent/'local'/'recovery'/'parent-imports'/uuid4().hex
        parent_imports(checkout,head,plan,folder,pid)
        if (checkout.head()!=head or not checkout.clean() or product_plan.read_plan(repo,pid,plan_path)!=plan
                or product_plan.read_receipt(repo,pid,receipt_path)!=receipt):
            raise ValueError('Plan, proof or product changed during import checks')
    reference = plan_reference(repo, pid, plan_path, receipt_path)
    write_metadata(checkout.plan_path, {'version': 1, 'baseline': head, 'branch': checkout.branch(),
                                       'binding': verification_inputs(data), 'plan': reference})
    return reference


def prepare_experimental_plan(project_repo, pid, product_checkout, plan_path, receipt_path, session):
    """Select an experimental receipt only for its trusted isolated checkout."""
    import experimental_session_admission as session_admission
    import product_bootstrap
    import product_plan
    repo = Path(supervisor._path(project_repo))
    checkout = Checkout(product_checkout)
    data = require_binding(checkout, repo, pid)
    target = product_bootstrap._product(repo, pid, supervisor.protected_targets(), data['product'], Path(supervisor._path(checkout.path)))
    session_admission.require_admission(repo, pid, target, session, require_plan=False)
    receipt = product_plan.read_experimental_receipt(repo, pid, receipt_path)
    plan = product_plan.read_plan(repo, pid, plan_path)
    head = checkout.head()
    if (receipt['product'] != data['product'] or plan['id'] != receipt['id']
            or head != receipt['productCommit'] or not checkout.clean()):
        raise ValueError('Select the experimental plan at its clean product baseline')
    reference = plan_reference(repo, pid, plan_path, receipt_path)
    write_metadata(checkout.plan_path, {'version': 1, 'baseline': head, 'branch': checkout.branch(),
                                       'binding': verification_inputs(data), 'plan': reference})
    return reference


def seal_path(checkout, parent, tree, reference):
    key = graph.digest(graph.compact({'parent': parent, 'tree': tree, 'plan': reference}).encode('utf-8'))
    path = checkout.common / STATE / 'staged' / (key + '.json')
    # Git supplies the absolute common directory; all remaining components are generated here.
    # Creation, existence checks and later verification need the same Win32 path spelling.
    if os.name == 'nt':
        native = str(path)
        if native.startswith('\\\\?\\'):
            return path
        if native.startswith('\\\\'):
            return Path('\\\\?\\UNC\\' + native[2:])
        return Path('\\\\?\\' + native)
    return path


def read_selector(checkout, data):
    if not checkout.plan_path.is_file():
        raise ValueError('Run product-development.py start and prove a plan before checking an implementation')
    selector = read_metadata(checkout.plan_path)
    if (not isinstance(selector, dict) or selector.keys() != {'version', 'baseline', 'branch', 'binding', 'plan'}
            or type(selector['version']) is not int or selector['version'] != 1
            or selector['binding'] != verification_inputs(data)
            or selector['baseline'] != checkout.head() or selector['branch'] != checkout.branch()
            or not isinstance(selector['plan'], dict) or selector['plan'].keys() != REFERENCE):
        raise ValueError('The saved product plan does not apply to this baseline and worktree branch')
    return selector


def selected_documents(repo, pid, reference):
    journal = project_path(repo, pid)
    plan_path = development.evidence_file(journal, reference['path'])
    receipt_path = development.evidence_file(journal, reference['receipt'])
    if plan_reference(repo, pid, plan_path, receipt_path) != reference:
        raise ValueError('The saved plan or proof bytes changed after preparation')
    product_plan = import_module('product_plan')
    if reference['receipt'].endswith('.experimental-receipt.json'):
        receipt = product_plan.read_experimental_receipt(repo, pid, receipt_path)
    else:
        receipt = product_plan.read_receipt(repo, pid, receipt_path)
    return product_plan.read_plan(repo, pid, plan_path), receipt


def write_source_graph(checkout, repo, project):
    data = require_binding(checkout, repo, project)
    selector = read_selector(checkout, data)
    reference = selector['plan']
    with journal_environment(checkout):
        policy = policy_at(repo, project, graph_cli.commit_sha(repo, 'HEAD'))
        product_policy = policy.get(data['product'])
        if minimum_record_version(product_policy) < 3:
            raise ValueError('The product must be enrolled in workflow 2')
        plan, _ = selected_documents(repo, project, reference)
        require_plan(product_policy, plan)
    fragment = product_source_graph.write(checkout, selector['baseline'], checkout.text('write-tree'), plan, reference)
    supervisor.record(repo, project, data['product'], checkout.path, 'source-graph', 'passed',
                      revision=selector['baseline'])
    return fragment


def require_passive_tree(checkout, tree):
    if checkout.run('ls-tree', '-r', '-z', '--name-only', tree, '--', '.github/workflows/').stdout:
        raise ValueError('Run all product computations locally. The product tree contains hosted workflows')


def check_staged(checkout, *, session=None):
    """Check and record the exact staged implementation for an explicit AGPK operation."""
    data = binding(checkout)
    selector = read_selector(checkout, data)
    if (checkout.private / 'MERGE_HEAD').exists():
        raise ValueError('Product plans apply to one baseline parent. Prepare a linear product change')
    reference = selector['plan']
    repo, pid = Path(data['journal']), data['project']
    experimental = reference['receipt'].endswith('.experimental-receipt.json')
    def check_experiment():
        import experimental_session_admission as session_admission
        import product_bootstrap
        if not session:
            raise ValueError('Use this chat’s typed AGPK implementation commit operation')
        target = product_bootstrap._product(repo, pid, supervisor.protected_targets(), data['product'], Path(supervisor._path(checkout.path)))
        session_admission.require_admission(repo, pid, target, session)
    session_key = supervisor._session(session)
    baseline = selector['baseline']
    tree = checkout.text('write-tree')
    with journal_environment(checkout):
        if experimental:
            check_experiment()
        plan, receipt = selected_documents(repo, pid, reference)
        product_plan = import_module('product_plan')
        primary = isinstance(receipt.get('inputs'), dict) and 'primaryModel' in receipt['inputs']
        if primary:
            product_plan.check_scope(repo, pid, ProjectStore(repo, pid), plan, receipt, [], [], baseline,
                                     session_hash=session_key)
        active, _ = graph_cli.active_project(repo)
        if active != pid:
            raise ValueError('The enrolled product journal is not on its active branch')
        store = ProjectStore(repo, pid)
        with SaveLock(store.local / 'save.lock', report=False):
            store.require_readable()
            policy = policy_at(repo, pid, graph_cli.commit_sha(repo, 'HEAD'))
            required_checks(policy, data['product'])
            rows, edges = store.native.graph_snapshot()
            if not experimental and not primary:
                product_plan.check_scope(repo, pid, store, plan, receipt, rows, edges, baseline)
        if experimental:
            check_experiment()
        if primary:
            product_plan.check_scope(repo, pid, store, plan, receipt, [], [], baseline, session_hash=session_key)
    if read_selector(checkout, data) != selector or checkout.text('write-tree') != tree:
        raise ValueError('The checkout plan changed while validating the staged commit')
    require_passive_tree(checkout, tree)
    product_policy = policy[data['product']]
    if minimum_record_version(product_policy) >= 3:
        require_plan(product_policy, plan)
        product_source_graph.check(checkout, baseline, tree, plan, reference)
    write_metadata(seal_path(checkout, baseline, tree, reference),
                   {'binding': verification_inputs(data), 'parent': baseline, 'tree': tree, 'plan': reference})
    supervisor.record(repo, pid, data['product'], checkout.path, 'commit-gate', 'passed',
                      revision=baseline, evidence=tree)
    return baseline, tree


def commit_parent_and_tree(checkout, commit):
    fields = checkout.text('show', '-s', '--format=%P %T', commit, '--').split()
    if len(fields) != 2 or not all(graph.COMMIT.fullmatch(item) for item in fields):
        raise ValueError('The enrolled product change requires exactly one baseline parent')
    return fields


def check_commit_plan(project_repo, pid, product_checkout, commit, reference, *, source_graph_plan=None):
    """Require the original staged tree validation when first recording a product commit."""
    repo = Path(project_repo).resolve()
    checkout = Checkout(product_checkout)
    data = binding(checkout)
    if Path(data['journal']) != repo or data['project'] != pid:
        raise ValueError('The commit belongs to a different bound product journal')
    parent, tree = commit_parent_and_tree(checkout, commit)
    expected = {'binding': verification_inputs(data), 'parent': parent, 'tree': tree, 'plan': reference}
    seal = seal_path(checkout, parent, tree, reference)
    if not seal.is_file() or read_metadata(seal) != expected:
        raise ValueError('The exact commit tree lacks an explicit AGPK implementation check')
    if source_graph_plan is not None:
        product_source_graph.check(checkout, parent, tree, source_graph_plan, reference)


def push_commits(checkout, refs, development_branches=(), *, verify_tip=None):
    """Classify destinations separately. Each delivery needs its own final tree."""
    drafts = {'refs/heads/' + name for name in development_branches}
    commits = set()
    for line in refs:
        # Unicode whitespace can be part of a Git ref. Only ASCII space separates fields.
        fields = line.split(' ')
        if len(fields) != 4 or not all(fields):
            raise ValueError('Invalid Git pre-push ref input')
        _, local, destination, remote = fields
        if not graph.COMMIT.fullmatch(local) or not graph.COMMIT.fullmatch(remote):
            raise ValueError('Invalid Git pre-push object ID')
        if not local.strip('0'):
            continue
        if not destination.startswith(('refs/heads/', 'refs/tags/')):
            raise ValueError('Product publishing supports branch and tag refs')
        tip = checkout.text('rev-parse', '--verify', local + '^{commit}')
        if verify_tip is not None:
            verify_tip(tip)
        protected = (destination.startswith('refs/tags/')
                     or destination.casefold() in {'refs/heads/main', 'refs/heads/master'})
        if protected or (drafts and destination not in drafts):
            commits.add(tip)
        else:
            require_passive_tree(checkout, tip)
    return commits


def saved_digest(repo, revision, path):
    entry = graph_cli.git(repo, 'ls-tree', '-z', revision, '--', path).stdout
    match = re.fullmatch(rb'100(?:644|755) blob ([a-f0-9]+)\t' + re.escape(path.encode()) + rb'\0', entry)
    if not match:
        raise ValueError(f'Missing saved evidence: {path}')
    return graph.digest(graph_cli.git(repo, 'cat-file', 'blob', match[1].decode('ascii')).stdout)


def introduction_policy(repo, project, revision, path, raw_record, product):
    introduced = graph_cli.git(repo, 'log', '-1', '--first-parent', '--diff-merges=first-parent', '--no-patch',
                               '--no-renames', '--diff-filter=A', '--format=%H', revision, '--',
                               path).stdout.decode('ascii').strip()
    if not graph.COMMIT.fullmatch(introduced) or graph_cli.blob(repo, introduced, path) != raw_record:
        raise ValueError('The product record differs from its introduction to this journal')
    return policy_at(repo, project, introduced).get(product)


def check_saved_record(repo, project, revision, checkout, commit, product, node, required):
    journal = project_relative(project)
    payload = node['payload']
    record_name = f'{journal}/{payload["path"]}'
    raw_record = graph_cli.blob(repo, revision, record_name)
    record = graph.parse(raw_record)
    if (not isinstance(record, dict) or type(record.get('version')) is not int or record['version'] not in (2, 3, 4)
            or record.get('product') != product
            or record.get('commit') != commit or not isinstance(record.get('plan'), dict)
            or record['plan'].keys() != REFERENCE
            or graph.digest(graph.compact(record).encode('utf-8')) != payload['record']):
        raise ValueError('No matching controlled product change and proved plan in the saved graph')
    # Follow both histories so a merge that imports the record can also change a later requirement.
    registration = graph_cli.git(repo, 'log', '-1', '--full-history', '--no-renames', '--diff-filter=A',
                                 '--format=%H', revision, '--', record_name).stdout.decode('ascii').strip()
    if not graph.COMMIT.fullmatch(registration) or graph_cli.blob(repo, registration, record_name) != raw_record:
        raise ValueError('The product record differs from its original journal registration')
    registered_policy = policy_at(repo, project, registration).get(product)
    if record['version'] < minimum_record_version(registered_policy):
        raise ValueError('The product record predates the workflow required at its registration')
    if record['version'] == 2:
        # A legacy record imported from a stale fork must also predate enrollment on this history.
        if minimum_record_version(introduction_policy(repo, project, revision, record_name, raw_record, product)) > 2:
            raise ValueError('Workflow 2 was required when the legacy product record entered this journal')
    reference = record['plan']
    blobs = {}
    for path_key, digest_key in (('path', 'sha256'), ('receipt', 'receiptSha256')):
        path = reference[path_key]
        if not isinstance(path, str) or not graph.KNOWLEDGE.fullmatch(path):
            raise ValueError('Invalid saved product plan path')
        raw = graph_cli.blob(repo, registration, f'{journal}/{path}')
        if graph.digest(raw) != reference[digest_key]:
            raise ValueError('Saved product plan or receipt digest differs from its graph record')
        blobs[path_key] = graph.parse(raw)
    receipt = blobs['receipt']
    parent, tree = commit_parent_and_tree(checkout, commit)
    if (not isinstance(receipt, dict) or not isinstance(blobs['path'], dict)
            or receipt.get('productCommit') != parent or receipt.get('product') != product
            or receipt.get('id') != blobs['path'].get('id') or receipt.get('planSha256') != reference['sha256']
            or not isinstance(receipt.get('checks'), list) or not receipt['checks']
            or any(item['candidate']['status'] != 'covers'
                   or item['negative']['status'] != 'weaker' for item in receipt['checks'])):
        raise ValueError('Saved proof does not pin the parent of this exact product commit')
    product_plan = import_module('product_plan')
    product_plan.verify_saved_inputs(repo, project, registration, receipt)
    if record['version'] >= 3:
        import product_acceptance

        require_passive_tree(checkout, tree)
        product_plan.validate_plan(blobs['path'], Path(reference['path']).stem)
        require_plan(registered_policy, blobs['path'])
        if blobs['path']['version'] < 4:
            require_plan(introduction_policy(repo, project, revision, record_name, raw_record, product), blobs['path'])
        product_plan.verify_saved_architecture(repo, project, registration, blobs['path'], receipt)
        product_acceptance.validate(record, delivery=True)
        if record['productAcceptance']['status'] == 'blocked':
            raise ValueError('Blocked product acceptance cannot establish a verified delivery')
        product_plan.check_record(blobs['path'], record)
        product_source_graph.check(checkout, parent, tree, blobs['path'], reference)
        for path, expected in product_acceptance.evidence(record).items():
            if saved_digest(repo, registration, f'{journal}/{path}') != expected:
                raise ValueError('A saved product acceptance evidence digest differs')
        development.check_execution_receipts(
            record, lambda path: graph_cli.blob(repo, registration, f'{journal}/{path}'), checkout=checkout, project=project)
    passed = set()
    for check in record['checks']:
        if check['method'] == 'pending':
            continue
        if not check['evidence']:
            raise ValueError('Performed checks need saved evidence')
        stamps = check['evidenceSha256']
        for path in check['evidence']:
            if (not graph.KNOWLEDGE.fullmatch(path)
                    or saved_digest(repo, registration, f'{journal}/{path}') != stamps.get(path)):
                raise ValueError('A recorded check evidence digest differs from the saved Git file')
        if check['outcome'] == 'passed':
            passed.add(check['method'])
    if missing := set(required) - passed:
        raise ValueError('Missing required passed check evidence: ' + ', '.join(sorted(missing)))


def snapshot_implementation(checkout, repo, project, revision, product, tip):
    """Resolve only the saved journal's explicit implementation-to-snapshot pairing."""
    import federated_graph_sources as sources

    journal = sources.GitTree(repo, revision)
    raw = journal.blob(project_relative(project) + '/' + sources.MANIFEST, optional=True)
    if raw is None:
        return None
    manifest = graph.parse(raw)
    roster = sources.validate_manifest(manifest, project)
    pin = next((item for item in manifest['products']
                if item['id'] == product and item['commit'] == tip), None)
    if not pin or 'implementationCommit' not in pin:
        return None
    implementation = pin['implementationCommit']
    tree = sources.GitTree(checkout.path, tip)
    if single_parent(tree) != implementation:
        raise ValueError('The graph-only snapshot must directly follow its checked implementation')
    snapshot_path = sources.select(tree.entry)[0]
    snapshot = tree.entry(snapshot_path)
    if not snapshot or snapshot[:2] != ('100644', 'blob'):
        raise ValueError('Expected a regular canonical graph snapshot at the proposed tip')
    if sources.GitTree(checkout.path, implementation).entry(snapshot_path) == snapshot:
        raise ValueError('The graph-only snapshot must actually update the canonical graph')
    sources._verify_implementation_commit(tree, implementation)
    # Use the same versioned union checks as a rebuild. No active pointer is changed.
    bindings = {}
    if roster - {product}:
        config = Path(repo).parent / 'local/graph-bindings' / (project + '.json')
        if config.resolve() != config or not config.is_file():
            raise ValueError('Configure the linked product checkouts to validate this graph snapshot')
        configured = graph.parse(config.read_bytes())
        if not isinstance(configured, dict):
            raise ValueError('Expected a product binding map')
        bindings = {key: configured[key] for key in roster - {product} if key in configured}
    bindings[product] = str(checkout.path)
    sources.load_sources(repo, project, revision, manifest, bindings)
    return implementation


def single_parent(tree):
    parents = tree.run('rev-list', '--parents', '-n', '1', tree.commit).stdout.decode('ascii').split()
    if len(parents) != 2 or parents[0] != tree.commit:
        raise ValueError('The graph-only snapshot must have one implementation parent')
    return parents[1]


def verify_saved(checkout, repo, project, product, commits):
    with journal_environment(checkout):
        revision, _, nodes, edges = saved_graph(repo, project)
        development.product_id(nodes, product)
        checkout.verify_origin(nodes[product]['payload']['repository'], repo)
        required = required_checks(policy_at(repo, project, revision), product)
        saved = development.inspect(nodes, edges, product)['changes']
        sources = {}
        for tip in sorted(commits):
            commit = tip
            candidates = [node for node in saved if node['payload']['commit'] == commit]
            if not candidates:
                commit = snapshot_implementation(checkout, repo, project, revision, product, tip) or tip
                candidates = [node for node in saved if node['payload']['commit'] == commit]
            reason = 'No exact change record in the saved journal graph'
            for candidate in candidates:
                try:
                    check_saved_record(repo, project, revision, checkout, commit, product, candidate, required)
                    sources[tip] = commit
                    break
                except (ValueError, KeyError, TypeError, AttributeError) as error:
                    reason = str(error)
            else:
                raise ValueError(f'{commit}: {reason}. Register and save the tested implementation for delivery. '
                                 'Development checkpoints do not attest a release.')
    return revision, sources


def pre_push(checkout, remote, remote_url, raw_refs):
    data = binding(checkout)
    repo = Path(data['journal'])
    verify_tip = None
    if product_identity.is_local(data['repository']):
        product_identity.verify_push_target(data['repository'], repo, remote_url,
                                            remote=remote, git=checkout.run)

        def verify_tip(tip):
            product_identity.verify_push_revision(data['repository'], repo, checkout.path, tip)
    elif development.repository_identity(remote_url) != development.repository_identity(data['repository']):
        raise ValueError('Product publication target differs from its enrolled origin')
    run_preserved_hook(checkout, data, 'pre-push', (remote, remote_url), raw_refs)
    commits = push_commits(checkout, (line.decode('utf-8') for line in raw_refs.splitlines()),
                           development_branches=development_branches(data), verify_tip=verify_tip)
    for tip in sorted(commits):
        try:
            revision, sources = verify_saved(checkout, repo, data['project'], data['product'], {tip})
            source = sources[tip]
        except Exception as error:
            # Only the evidence lookup is advisory. Never convert an unavailable
            # journal into a verified release or swallow a transport rejection.
            reason = ' '.join(str(error).split())[:360]
            print(f'AGPK: unverified delivery {tip} ({type(error).__name__}): {reason}. '
                  'Inspect product-gate.py verify for the exact revision.', file=sys.stderr)
            supervisor.record(repo, data['project'], data['product'], checkout.path, 'delivery-gate',
                              'pending', revision=tip)
        else:
            supervisor.record(repo, data['project'], data['product'], checkout.path, 'saved', 'passed',
                              revision=source, evidence=revision)
            supervisor.record(repo, data['project'], data['product'], checkout.path, 'delivery-gate', 'passed',
                              revision=tip, evidence=revision)
    if data['gitLfs']:
        # The preserved standard shell wrapper calls this command with the original hook arguments.
        process = subprocess.run(['git', 'lfs', 'pre-push', remote, remote_url], input=raw_refs, cwd=checkout.path)
        if process.returncode:
            raise ValueError('The existing Git LFS pre-push check failed')


def verify(checkout, repo, product, commit, base=None):
    tip = graph_cli.commit_sha(checkout.path, commit)
    if tip != commit:
        raise ValueError('Verify an exact product commit SHA')
    commits = {commit}
    if base is not None:
        if (graph_cli.commit_sha(checkout.path, base) != base
                or checkout.run('merge-base', '--is-ancestor', base, tip, check=False).returncode):
            raise ValueError('Verify a range from an exact ancestor commit SHA')
        commits.update(checkout.text('rev-list', tip, '^' + base).splitlines())
    with journal_environment(checkout):
        project, _ = graph_cli.active_project(repo)
    revision, sources = verify_saved(checkout, repo, project, product, commits)
    for checked in set(sources.values()):
        supervisor.record(repo, project, product, checkout.path, 'saved', 'passed',
                          revision=checked, evidence=revision)
    return {'status': 'verified', 'product': product, 'commits': sorted(commits), 'journal': revision,
            'implementations': sources}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('install', help='install product Git hooks and prepare client edit checks')
    setup.add_argument('product')
    setup.add_argument('--product-checkout', type=Path, required=True)
    setup.add_argument('--check', action='store_true', help='inspect the install without writing files')
    setup.add_argument('--preserve-hooks', type=Path, help='reviewed manifest of existing hook file SHA-256 pins')
    audit = commands.add_parser('audit', help='report the hook and selector state without changes')
    audit.add_argument('--product-checkout', type=Path, required=True)
    upgrade = commands.add_parser('migrate-local-hooks', help='remove plan checks from legacy local Git hooks')
    upgrade.add_argument('--product-checkout', type=Path, required=True)
    staged = commands.add_parser('check-staged', help='explicitly validate the staged implementation tree')
    staged.add_argument('--product-checkout', type=Path, required=True)
    verification = commands.add_parser('verify', help='check an exact product commit against saved Git and Dolt')
    verification.add_argument('commit')
    verification.add_argument('--base')
    verification.add_argument('--product', required=True)
    verification.add_argument('--product-checkout', type=Path, required=True)
    for hook in HOOKS:
        sub = commands.add_parser(hook)
        if hook == 'pre-push':
            sub.add_argument('remote')
            sub.add_argument('url')
    args = parser.parse_args(argv)
    try:
        checkout = Checkout(getattr(args, 'product_checkout', Path.cwd()))
        if args.command == 'install':
            print(graph.compact(install(checkout, REPO, args.product, read_only=args.check,
                                        preserve=args.preserve_hooks)))
        elif args.command == 'audit':
            data = binding(checkout) if checkout.binding_path.is_file() else None
            result = {'hooks': hook_states(checkout, Path(data['journal']) if data else None), 'bound': data is not None,
                      'gitLfs': bool(data and data['gitLfs']), 'hasPlan': checkout.plan_path.is_file()}
            if data and 'preservedHooks' in data:
                result['preservedHooks'] = data['preservedHooks']
            if data and 'developmentBranches' in data:
                result['developmentBranches'] = data['developmentBranches']
            print(graph.compact(result))
        elif args.command == 'migrate-local-hooks':
            print(graph.compact(migrate(checkout)))
        elif args.command == 'check-staged':
            baseline, tree = check_staged(checkout, session=os.environ.get('AGPK_CHAT_ID'))
            print(graph.compact({'status': 'checked', 'baseline': baseline, 'tree': tree}))
        elif args.command == 'verify':
            print(graph.compact(verify(checkout, REPO, args.product, args.commit, args.base)))
        elif args.command == 'pre-push':
            pre_push(checkout, args.remote, args.url, sys.stdin.buffer.read())
        else:
            # A legacy wrapper may still point here after the common package is upgraded.
            return subprocess.run(['git', 'hook', 'run', '--ignore-missing', PRIOR_COMMIT_HOOK, '--'],
                                  cwd=checkout.path).returncode
        return 0
    except (ValueError, RuntimeError, KeyError, OSError, subprocess.SubprocessError) as error:
        reason = 'A required Git operation failed' if isinstance(error, subprocess.CalledProcessError) else str(error)
        print(f'Product gate: {reason}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

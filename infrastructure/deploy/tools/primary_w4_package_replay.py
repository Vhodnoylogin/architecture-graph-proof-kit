"""Replay the same admitted W4 plan after an installed architecture package upgrade."""
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path

import context_delivery
import cycle_supervisor as supervisor
import experimental_split_plan as split
import package_runtime as packages
import product_plan
from product_controls import verification_inputs
from layout import project_relative


PROOF_FIELDS = ('checks', 'architecture', 'testProofs')
COMPOSITION = 'infrastructure/deploy/tools/agent_composition.py'


def _key(repo, project, receipt, context, digest):
    pin = packages.read_pin(repo)
    return (supervisor._target(repo, project, receipt['product'], context['checkout']),
            supervisor._session(context['session']), digest, pin['sha256'] if pin else '')


def _prior(db, key):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='w4_package_replays'").fetchone():
        return None
    row = db.execute('SELECT document FROM w4_package_replays WHERE target=? AND session=? AND receipt=? AND package=?',
                     key).fetchone()
    return json.loads(row[0]) if row else None


def observed(repo, project, receipt, context, digest):
    with supervisor.database() as db:
        return _prior(db, _key(repo, project, receipt, context, digest))


def publish(repo, project, receipt, context, value, previous):
    """Publish only after the current host selection still names the original admitted receipt."""
    key = _key(repo, project, receipt, context, value['receiptSha256'])
    baseline = receipt['productCommit']
    context_delivery.require_confirmed(key[0], key[1], baseline, require_plan=True, expected_evidence=key[2])
    with supervisor.database() as db:
        db.execute('BEGIN IMMEDIATE')
        event = db.execute("SELECT outcome,revision,evidence FROM events WHERE target=? AND session=? "
                           "AND actor='coordinator' AND step='plan' ORDER BY seq DESC LIMIT 1", key[:2]).fetchone()
        if not event or tuple(event) != ('passed', baseline, key[2]):
            raise ValueError('The original approved W4 selection changed during replay')
        if key[3] != value['packageReplay']['currentPackage']['sha256']:
            raise ValueError('The selected W4 package changed during replay')
        db.execute('CREATE TABLE IF NOT EXISTS w4_package_replays (target TEXT, session TEXT, receipt TEXT, '
                   'package TEXT, document TEXT NOT NULL, PRIMARY KEY(target,session,receipt,package))')
        if _prior(db, key) != previous:
            raise ValueError('A newer verifier reassessment was already published')
        db.execute('INSERT OR REPLACE INTO w4_package_replays VALUES (?,?,?,?,?)',
                   (*key, json.dumps(value, ensure_ascii=False, sort_keys=True)))


def proof_results(receipt):
    return {key: receipt[key] for key in PROOF_FIELDS if key in receipt}


def _verifiers(state):
    return {name: value for name, value in state['inputs']['files'].items() if name in product_plan.VERIFIER_PATHS}


def changed_after_seal(repo, project, receipt):
    original = packages.read_pin(repo, receipt['journalCommit'])
    current = packages.read_pin(repo)
    if original == current:
        return False
    if not original or not current:
        raise ValueError('The installed architecture package or recorded W4 package is unavailable')
    release, _ = packages.state_release_dir(repo)
    with packages.package(current, release) as (_, members):
        before = _verifiers(receipt)
        return (any(members.get(name, {}).get('sha256') != expected for name, expected in before.items())
                or (COMPOSITION in before) != (COMPOSITION in members))


def require_sealed_witness(repo, project, receipt, assessed):
    if assessed.get('version') != 2 and changed_after_seal(repo, project, receipt):
        raise ValueError('The active implementation has no host-verified W4 replay for this package. '
                         'Use the previously verified package to finish this sealed implementation')


def _scope(state):
    value = split._stable_proof_inputs(state)
    value['inputs']['files'] = {name: value for name, value in value['inputs']['files'].items()
                               if name not in product_plan.VERIFIER_PATHS}
    return value


def _pin_and_members(repo, project, state, release):
    pins = packages.package_pins(repo, state['journalCommit'], project)
    if not pins:
        raise ValueError('A verifier replay requires the original and current pinned architecture packages')
    with packages.package(pins[0], release) as (_, members):
        files = _verifiers(state)
        if not files or any(members.get(name, {}).get('sha256') != digest for name, digest in files.items()):
            raise ValueError('A W4 verifier fingerprint differs from its immutable architecture package')
        # Module presence is significant. A new or missing evidence input cannot be relabeled as a verifier.
        if (COMPOSITION in files) != (COMPOSITION in members):
            raise ValueError('The W4 composition verifier set differs from its immutable package')
    return pins, files


def _runtime(repo, project, pins):
    # The primary hook may execute in the source journal on behalf of a different private journal.
    # Attestation is restricted to matching installed shared packages and verified executable bytes.
    import primary_model_plan
    roots = {Path(module.__file__).resolve().parents[3]
             for module in (primary_model_plan, product_plan, split, packages, import_module(__name__))}
    installed = packages.verify_projection(repo, project)
    for root in roots:
        if packages.read_pin(root) != pins[0]:
            raise ValueError('The executing and selected W4 verifier packages differ')
        if root != Path(repo).resolve():
            release, _ = packages.state_release_dir(root)
            with packages.package(pins[0], release) as (_, members):
                for name, entry in members.items():
                    if name.startswith('infrastructure/') and name.endswith('.py'):
                        if packages.file_digest(packages.destination(root, name)) != entry['sha256']:
                            raise ValueError('The executing W4 verifier bytes differ from the selected package')
    for module in (primary_model_plan, import_module(__name__)):
        name = 'infrastructure/deploy/tools/' + Path(module.__file__).name
        if installed.get(name) != packages.file_digest(Path(module.__file__)):
            raise ValueError('The W4 replay entry point is outside the selected package')


def _selection(repo, project, plan, receipt, context, revision, digest, *, implementation=None):
    import product_bootstrap
    cli = import_module('dependency-graph')
    if cli.git(repo, 'merge-base', '--is-ancestor', receipt['journalCommit'], revision, check=False).returncode:
        raise ValueError('The original W4 journal history is unavailable')
    directory = project_relative(project) + '/' + product_plan.DIRECTORY + '/'
    name = directory + receipt['id'] + '.receipt.json'
    raw = cli.blob(repo, revision, name)
    if (sha256(raw).hexdigest() != digest or json.loads(raw) != receipt
            or cli.git(repo, 'diff', '--cached', '--quiet', revision, '--', name, check=False).returncode
            or (Path(repo) / name).read_bytes() != raw):
        raise ValueError('The original W4 receipt must have identical saved, indexed and working bytes')
    gate = product_bootstrap._gate_for(repo, project)
    checkout = gate.Checkout(context['checkout'])
    binding = gate.require_binding(checkout, repo, project, receipt['product'])
    reference = gate.plan_reference(repo, project, Path(repo) / (directory + plan['id'] + '.json'), Path(repo) / name)
    if (reference['sha256'] != receipt['planSha256'] or reference['receiptSha256'] != digest
            or gate.selected_documents(repo, project, reference) != (plan, receipt)):
        raise ValueError('The selected W4 plan or its original receipt changed')
    if implementation is None:
        if gate.read_selector(checkout, binding)['plan'] != reference or checkout.head() != receipt['productCommit']:
            raise ValueError('The W4 replay requires the original selected plan and baseline')
    else:
        if checkout.head() != implementation or gate.commit_parent_and_tree(checkout, implementation)[0] != receipt['productCommit']:
            raise ValueError('The sealed implementation must descend directly from the original W4 baseline')
        gate.check_commit_plan(repo, project, context['checkout'], implementation, reference, source_graph_plan=plan)
    old_policy = gate.policy_at(repo, project, receipt['journalCommit'])
    policy = gate.policy_at(repo, project, revision)
    gate.required_checks(policy, receipt['product'])
    current_policy = verification_inputs(policy[receipt['product']])
    if current_policy != verification_inputs(old_policy.get(receipt['product'], {})):
        raise ValueError('The enrolled product policy changed since W4 admission')
    return {'branch': checkout.branch(), 'binding': verification_inputs(binding),
            'plan': reference, 'policy': current_policy}


def basis(repo, project, plan, receipt, original, current, context, digest):
    if _scope(original) != _scope(current):
        raise ValueError('The W4 task or a non-verifier proof input changed; prepare a new plan')
    release, _ = packages.state_release_dir(repo)
    old, before = _pin_and_members(repo, project, original, release)
    new, after = _pin_and_members(repo, project, current, release)
    # Existing verifier inputs must remain present. Only the known versioned addition is supported.
    if (old[0] == new[0] or old[1:] != new[1:] or before == after
            or not before.keys() <= after.keys() or after.keys() - before.keys() - {COMPOSITION}):
        raise ValueError('The W4 verifier change is outside a supported architecture package upgrade')
    _runtime(repo, project, new)
    selection = _selection(repo, project, plan, receipt, context, current['journalCommit'], digest)
    return {'originalPackage': old[0], 'currentPackage': new[0], 'extensions': new[1:],
            'originalVerifiers': before, 'currentVerifiers': after, 'selection': selection,
            'scopeSha256': product_plan.sha(_scope(original)), 'proofSha256': product_plan.sha(proof_results(receipt))}


def rerun(repo, project, plan, receipt, original, prepared, context, digest, previous=None):
    before = basis(repo, project, plan, receipt, original, prepared[0], context, digest)
    if prepared[3]['sha256'] != receipt['architecture']['leanExecutableSha256']:
        raise ValueError('The selected Lean binding differs from the original W4 proof')
    split.verify_saved_for_gate(repo, project, prepared[0]['journalCommit'], plan, original,
                               sessions=context['sessions'], source=context['source'],
                               task_id=context['task_id'], task_text=context['task_text'])
    if previous is None or previous['packageReplay'] != before:
        checked = product_plan.prove_prepared(repo, project, prepared)
        if proof_results(checked) != proof_results(receipt):
            raise ValueError('The W4 solver, control or Lean test evidence differs from the original result')
    latest = split.prepare(repo, project, **context)
    if latest != prepared or basis(repo, project, plan, receipt, original, latest[0], context, digest) != before:
        raise ValueError('The W4 inputs changed during package replay')
    return before


def verify_sealed(repo, project, plan, receipt, context, revision, digest, current_head, witness):
    pins = packages.package_pins(repo, revision, project)
    if pins != [witness['currentPackage'], *witness['extensions']]:
        raise ValueError('The sealed W4 implementation belongs to a different verifier package')
    _runtime(repo, project, pins)
    selection = _selection(repo, project, plan, receipt, context, revision, digest, implementation=current_head)
    if selection != witness['selection'] or product_plan.sha(proof_results(receipt)) != witness['proofSha256']:
        raise ValueError('The W4 selection or historical proof changed after implementation')

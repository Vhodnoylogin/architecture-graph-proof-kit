"""Experimental read-only bridge from a real standard W4 plan to an origin obligation.

Not connected to origin handoff. Trusted callers must supply the exact hook
session and independently assess the original task against owner constraints.
Experimental session-split receipts need their own reviewed admission adapter.
"""
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath

import cycle_supervisor as supervisor
import origin_handoff_contract as obligation


def _sha(data):
    return sha256(data).hexdigest()


def _knowledge(repo, project, relative):
    name = PurePosixPath(relative) if isinstance(relative, str) else PurePosixPath('')
    if (name.is_absolute() or '..' in name.parts or len(name.parts) < 2 or name.parts[0] != 'knowledge'):
        raise ValueError('Use a direct project knowledge input')
    path = Path(repo) / 'projects' / project / Path(*name.parts)
    if path.resolve() != path or not path.is_file():
        raise ValueError('The W4 origin input is missing or indirect')
    return path


def check_model_inputs(repo, project, plan, receipt, descriptor_relative):
    """Check the semantic contract and descriptor inside an already-verified receipt."""
    if not isinstance(plan, dict) or plan.get('version') not in (2, 4) or not isinstance(receipt, dict):
        raise ValueError('An exact standard W2 or W4 receipt is required')
    spec = json.loads(Path(obligation.__file__).with_name('origin_handoff_obligation.json').read_bytes())
    if spec.get('id') != 'origin-handoff-scope-v1':
        raise ValueError('Unsupported package obligation')
    models = [m for m in plan.get('models', []) if isinstance(m, dict)
              and m.get('obligation') == spec['id']]
    if len(models) != 1 or descriptor_relative not in models[0].get('evidence', []):
        raise ValueError('The checked product-plan model does not include the origin descriptor')
    model = models[0]
    contract_path = _knowledge(repo, project, model.get('contract'))
    descriptor_path = _knowledge(repo, project, descriptor_relative)
    contract_raw, descriptor_raw = contract_path.read_bytes(), descriptor_path.read_bytes()
    contract = json.loads(contract_raw)
    if (not isinstance(contract, dict) or contract.get('version') != 1 or contract.get('obligation') != spec['id']
            or any(contract.get(k) != spec[k] for k in ('assumptions', 'approved', 'witness'))):
        raise ValueError('The checked owner contract differs from the pinned origin obligation')
    inputs = receipt.get('inputs')
    files = inputs.get('files', {}) if isinstance(inputs, dict) else {}
    prefix = 'projects/' + project + '/'
    if (not isinstance(files, dict) or files.get(prefix + model['contract']) != _sha(contract_raw)
            or files.get(prefix + descriptor_relative) != _sha(descriptor_raw)):
        raise ValueError('The receipt does not bind exact origin contract and descriptor bytes')
    checks = [row for row in receipt.get('checks', []) if isinstance(row, dict) and row.get('obligation') == spec['id']]
    if len(checks) != 1:
        raise ValueError('The origin obligation result is missing or ambiguous')
    for variant, status, weakening in (('candidate', 'covers', 'unsat'), ('negative', 'weaker', 'sat')):
        report = checks[0].get(variant, {})
        if not isinstance(report, dict):
            raise ValueError('The checked origin obligation result is invalid')
        queries = report.get('checks', {})
        expected = {'domain':'sat', 'witness':'sat', 'sensitivity':'sat', 'weakness':weakening}
        source_path = _knowledge(repo, project, model[variant])
        source_raw = source_path.read_bytes()
        tools = report.get('tools')
        required_tools = {'contract_correspondence.py', 'formal-requirements.txt', 'formal_runtime.py',
                          'formal_solver.py', 'optional_runtime.py'}
        if (report.get('status') != status or any(queries.get(key, {}).get('status') != value for key, value in expected.items())
                or report.get('inputs', {}).get('approved') != _sha(spec['approved'].encode('utf8'))
                or report.get('inputs', {}).get('assumptions') != _sha(spec['assumptions'].encode('utf8'))
                or report.get('inputs', {}).get('witness') != _sha(spec['witness'].encode('utf8'))
                or report.get('inputs', {}).get('candidate') != _sha(source_raw)
                or files.get(prefix + model[variant]) != _sha(source_raw)
                or not isinstance(tools, dict) or set(tools) != required_tools
                or any(files.get('infrastructure/deploy/tools/' + name) != digest for name, digest in tools.items())):
            raise ValueError('The checked origin obligation result is incomplete or different')
    return json.loads(descriptor_raw), _sha(descriptor_raw)


def verify_standard_w4(repo, project, target, session, descriptor_relative):
    """Use actual supervisor/selector admission; return evidence, not authorization."""
    session_key = supervisor._session(session)
    if not session_key or (target.get('repo'), target.get('project')) != (supervisor._path(repo), project):
        raise ValueError('The current chat is not bound to this product journal')
    with supervisor.database() as db:
        observed = db.execute("SELECT 1 FROM events WHERE target=? AND session=? AND step='start' LIMIT 1",
                              (target['id'], session_key)).fetchone()
    if not observed:
        raise ValueError('The current chat has no product start')
    gate = supervisor.import_module('product-gate')
    checkout = gate.Checkout(target['checkout'])
    binding = gate.require_binding(checkout, repo, project, target['product'])
    selector = gate.read_selector(checkout, binding)
    plan, receipt = gate.selected_documents(repo, project, selector['plan'])
    descriptor, descriptor_sha = check_model_inputs(repo, project, plan, receipt, descriptor_relative)
    # One full admission validates session, owner and Git/Dolt scope. Re-read
    # the exact selector/receipt/evidence afterwards; repeated IPC checks reuse
    # the previously proved receipt rather than rerunning the Z3 solver.
    if reason := supervisor.plan_admission(repo, project, target, session_key):
        raise ValueError(reason)
    if gate.read_selector(checkout, binding) != selector:
        raise ValueError('The selected product plan changed during origin verification')
    fresh_plan, fresh_receipt = gate.selected_documents(repo, project, selector['plan'])
    fresh_descriptor, fresh_sha = check_model_inputs(repo, project, fresh_plan, fresh_receipt, descriptor_relative)
    if fresh_descriptor != descriptor or fresh_sha != descriptor_sha:
        raise ValueError('The product-plan origin evidence changed during verification')
    return {'status': 'product-plan-origin-evidence-matches', 'descriptor': descriptor,
            'descriptorSha256': descriptor_sha, 'planSha256': selector['plan']['sha256'],
            'receiptSha256': selector['plan']['receiptSha256'], 'taskScope': 'unverified'}

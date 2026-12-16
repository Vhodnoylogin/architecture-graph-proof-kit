"""Select owner approval or a distinctly attributed primary-model baseline."""
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import dependency_graph as graph
from layout import project_relative


MANIFEST = 'knowledge/owner-baseline.json'
SIGNATURE = MANIFEST + '.sig'
REQUIREMENTS = 'knowledge/requirements.json'
NAMESPACE = 'agpk-owner-baseline-v1'
ASSIGNMENT = re.compile(r'codex:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def _read(repo, ref, name):
    output = subprocess.run(['git', '--no-replace-objects', '-C', str(repo), 'show', f'{ref}:{name}'],
                            capture_output=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return output.stdout if output.returncode == 0 else None


def _signer(repo, pid):
    return repo.parent / 'local' / 'product-authority' / (pid + '.allowed-signers')


def configured(repo, pid):
    path = _signer(repo, pid).with_suffix('.json')
    if path.resolve() != path:
        raise ValueError('Use a direct local owner requirements authority file')
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        # An existing workstation enrollment is an explicit opt-in from older releases.
        signer = _signer(repo, pid)
        if signer.exists() or signer.is_symlink():
            return {'version': 1, 'mode': 'signed'}
        return {'version': 1}
    value = graph.parse(raw)
    if isinstance(value, dict) and type(value.get('version')) is int and value['version'] == 1:
        if (value.keys() == {'version', 'commit'} and isinstance(value['commit'], str)
                and graph.COMMIT.fullmatch(value['commit'])):
            return value
        if value == {'version': 1, 'mode': 'signed'}:
            return value
        if (value.keys() in ({'version', 'commit', 'primaryAssignments'}, {'version', 'primaryAssignments'})
                and ('commit' not in value or isinstance(value['commit'], str) and graph.COMMIT.fullmatch(value['commit']))
                and isinstance(value['primaryAssignments'], dict) and 1 <= len(value['primaryAssignments']) <= 64
                and all(isinstance(product, str) and graph.ID.fullmatch(product)
                        and isinstance(source, str) and ASSIGNMENT.fullmatch(source)
                        for product, source in value['primaryAssignments'].items())):
            signer = _signer(repo, pid)
            if signer.exists() or signer.is_symlink():
                raise ValueError('Remove the signed enrollment only through an explicit owner-controlled migration')
            return value
    raise ValueError('Invalid local owner requirements authority: expected an exact Git commit or signed mode')


def enroll_primary(repo, pid, product, assignment):
    """Do not enroll unverified references or product-wide standing authority."""
    raise ValueError('Primary-model authority enrollment is unavailable until the user message '
                     'and this task scope can be verified')


def _files(raw, pid):
    value = graph.parse(raw)
    if (not isinstance(value, dict) or value.keys() != {'version', 'project', 'files', 'replaces'}
            or type(value['version']) is not int or value['version'] != 1 or value['project'] != pid
            or (value['replaces'] is not None and (not isinstance(value['replaces'], str)
                                                  or not graph.DIGEST.fullmatch(value['replaces'])))
            or not isinstance(value['files'], dict) or REQUIREMENTS not in value['files']
            or any((not graph.KNOWLEDGE.fullmatch(path) or path in {MANIFEST, SIGNATURE}
                    or not isinstance(digest, str) or not graph.DIGEST.fullmatch(digest))
                   for path, digest in value['files'].items())):
        raise ValueError('Invalid signed owner requirements baseline')
    return value['files']


def verify_signed(repo, pid, ref, *, required=()):
    prefix = project_relative(pid) + '/'
    raw = _read(repo, ref, prefix + MANIFEST)
    signature = _read(repo, ref, prefix + SIGNATURE)
    signer = _signer(repo, pid)
    if not (raw and signature and signer.is_file() and signer.resolve() == signer):
        raise ValueError('Require the signed owner baseline and a locally enrolled owner verification key')
    files = _files(raw, pid)
    if not set(required) <= files.keys():
        raise ValueError('Owner baseline must approve the selected requirements, contract and admissible model domain')
    for name, expected in files.items():
        blob = _read(repo, ref, prefix + name)
        if blob is None or graph.digest(blob) != expected:
            raise ValueError(f'Owner-approved baseline input changed without a matching signature: {name}')
    with TemporaryDirectory(prefix='agpk-approval-') as folder:
        signature_path = Path(folder) / 'owner.sig'
        signature_path.write_bytes(signature)
        verified = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signer), '-I', 'project-owner',
                                   '-n', NAMESPACE, '-s', str(signature_path)], input=raw, capture_output=True,
                                  timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if verified.returncode:
        raise ValueError('Owner baseline signature does not match the locally enrolled project owner')
    return files


def preserve(repo, pid, staged):
    prefix = project_relative(pid) + '/'
    changed = {name.removeprefix(prefix) for name in staged if name.startswith(prefix)}
    if any(name.startswith('knowledge/owner-approvals/') for name in changed):
        from product_baselines import preserve as preserve_products
        preserve_products(repo,pid,changed)
    if not changed or configured(repo, pid).get('mode') != 'signed':
        return
    old = _read(repo, 'HEAD', prefix + MANIFEST)
    policy = _read(repo, '', prefix + 'knowledge/product-controls.json')
    from product_controls import check_policy

    workflow = any(item.get('workflow', 1) >= 3 for item in check_policy(graph.parse(policy)).values()) if policy else False
    if (changed.intersection({MANIFEST, SIGNATURE})
            or old is not None and changed.intersection(_files(old, pid))
            or workflow and REQUIREMENTS in changed):
        verify_signed(repo, pid, '')
        staged_manifest = _read(repo, '', prefix + MANIFEST)
        if staged_manifest != old:
            previous = graph.digest(old) if old is not None else None
            if graph.parse(staged_manifest)['replaces'] != previous:
                raise ValueError('The owner signature must identify the immediately preceding approved baseline')

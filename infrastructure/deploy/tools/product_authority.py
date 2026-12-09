"""Owner-approved requirement baselines, verified locally with an enrolled SSH signer."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import dependency_graph as graph
from layout import project_relative


MANIFEST = 'knowledge/owner-baseline.json'
SIGNATURE = MANIFEST + '.sig'
REQUIREMENTS = 'knowledge/requirements.json'
NAMESPACE = 'agpk-owner-baseline-v1'


def _read(repo, ref, name):
    output = subprocess.run(['git', '--no-replace-objects', '-C', str(repo), 'show', f'{ref}:{name}'],
                            capture_output=True, timeout=15)
    return output.stdout if output.returncode == 0 else None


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


def verify(repo, pid, ref, *, required=()):
    prefix = project_relative(pid) + '/'
    raw = _read(repo, ref, prefix + MANIFEST)
    signature = _read(repo, ref, prefix + SIGNATURE)
    signer = repo.parent / 'local' / 'product-authority' / (pid + '.allowed-signers')
    if not (raw and signature and signer.is_file() and not signer.is_symlink()):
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
                                  timeout=15)
    if verified.returncode:
        raise ValueError('Owner baseline signature does not match the locally enrolled project owner')
    return files


def preserve(repo, pid, staged):
    prefix = project_relative(pid) + '/'
    changed = {name.removeprefix(prefix) for name in staged if name.startswith(prefix)}
    if not changed:
        return
    old = _read(repo, 'HEAD', prefix + MANIFEST)
    policy = _read(repo, '', prefix + 'knowledge/product-controls.json')
    from product_controls import check_policy

    workflow = any(item.get('workflow', 1) >= 3 for item in check_policy(graph.parse(policy)).values()) if policy else False
    if (changed.intersection({MANIFEST, SIGNATURE})
            or old is not None and changed.intersection(_files(old, pid))
            or workflow and REQUIREMENTS in changed):
        verify(repo, pid, '')
        staged_manifest = _read(repo, '', prefix + MANIFEST)
        if staged_manifest != old:
            previous = graph.digest(old) if old is not None else None
            if graph.parse(staged_manifest)['replaces'] != previous:
                raise ValueError('The owner signature must identify the immediately preceding approved baseline')

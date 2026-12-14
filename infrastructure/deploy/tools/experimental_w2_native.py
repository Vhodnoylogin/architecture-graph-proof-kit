"""Fixed native project procedures with commit-bound source and toolchain identity."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from dependency_graph import COMMIT
import package_runtime as packages
import project_adapter


def command(spec, checkout, commit, *, repo, journal_commit, project, product, stage, registered=False, acceptance=None):
    if not isinstance(journal_commit, str) or not COMMIT.fullmatch(journal_commit):
        raise ValueError('An exact proved journal commit is required')
    proved_pin = packages.read_git_pin(repo, journal_commit, packages.extension_pin_path(project), 'extension', project)
    pin, manifest, files = project_adapter.read(repo, project)
    if pin != proved_pin:
        raise ValueError('The native procedure package differs from the proved journal. '
                         'Use the proved package or generate a new plan proof for the current package.')
    profiles = manifest['procedures']
    fields = {'version', 'kind', 'product', 'stage', 'runnerPins'}
    if registered:
        fields.add('toolchain')
        if stage == 'acceptance':
            fields.add('acceptance')
    if (not isinstance(spec, dict) or set(spec) != fields
            or type(spec['version']) is not int or spec['version'] != (2 if registered else 1)
            or spec['product'] != product or stage not in ('test', 'acceptance') or spec['stage'] != stage
            or (stage == 'acceptance' and (not registered or not isinstance(acceptance, dict)
                or acceptance.get('status') != 'required' or spec['acceptance'] != acceptance))
            or not isinstance(spec['kind'], str) or spec['kind'] not in profiles or 'procedure.py' not in files):
        raise ValueError('Invalid fixed native procedure descriptor')
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError('An exact product commit is required')
    pins = spec['runnerPins']
    paths = profiles[spec['kind']]
    if (not isinstance(paths, list) or not paths or not all(isinstance(name, str) for name in paths)
            or not isinstance(pins, dict) or sorted(pins) != sorted(paths)):
        raise ValueError('The fixed native fixture requires all runner files pinned')
    for name, digest in pins.items():
        if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
            raise ValueError('Invalid native fixture digest')
        if sha256(checkout.run('cat-file', 'blob', commit + ':' + name).stdout).hexdigest() != digest:
            raise ValueError('A native fixture runner differs from the proved plan')
    import w2_native_toolchain
    if registered:
        w2_native_toolchain.checked(spec['toolchain'])
    return [sys.executable, '-I', '-B', str(Path(w2_native_toolchain.__file__).resolve()),
            str(Path(repo).resolve()), project, pin['sha256'], spec['kind'],
            json.dumps(spec.get('toolchain'), sort_keys=True, separators=(',', ':'))]

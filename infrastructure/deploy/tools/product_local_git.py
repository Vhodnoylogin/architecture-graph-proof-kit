"""Keep native local Git saves independent of AGPK's journal and plans."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import stat
import tempfile


LOCAL_HOOKS = ('pre-commit', 'pre-merge-commit', 'pre-applypatch')
HEADER = '# Managed by ai-project-meta product-gate.py\n'
PREAMBLE = '#!/bin/sh\n' + HEADER
PRIOR_COMMIT_HOOK = 'pre-commit.ai-product-gate-prior'


def local_hook_source(name):
    if name not in LOCAL_HOOKS:
        raise ValueError(f'Not a local product Git hook: {name}')
    return (PREAMBLE + f'prior="${{0%/*}}/{PRIOR_COMMIT_HOOK}"\n'
            'if test -x "$prior"; then\n'
            '    exec "$prior" "$@"\n'
            'fi\n')


def _binding(checkout):
    binding = checkout.binding_path
    if binding.is_symlink() or binding.resolve() != binding or not binding.is_file():
        raise ValueError('Migration requires a regular installed product gate binding')
    data = json.loads(binding.read_bytes())
    if (not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1
            or not isinstance(data.get('journal'), str) or not Path(data['journal']).is_absolute()):
        raise ValueError('Migration requires an absolute journal in the installed product gate binding')
    return data


def _verify_prior_hook(hook_dir, data):
    pins = data.get('preservedHooks', {})
    if not isinstance(pins, dict):
        raise ValueError('Invalid existing Git hook preservation pins')
    expected = pins.get('pre-commit')
    path = hook_dir / PRIOR_COMMIT_HOOK
    if expected is None and not path.exists() and not path.is_symlink():
        return
    if (path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK)
            or sha256(path.read_bytes()).hexdigest() != expected):
        raise ValueError('The installed prior Git pre-commit hook differs from its preservation pin')


def is_legacy_hook(raw, name, journal):
    try:
        source = raw.decode('utf-8')
        if not source.startswith(PREAMBLE):
            return False
        tokens = shlex.split(source[len(PREAMBLE):])
    except (UnicodeError, ValueError):
        return False
    if len(tokens) != 5 or tokens[0] != 'exec' or tokens[3:] != [name, '$@']:
        return False
    interpreter, script = tokens[1:3]
    gate = journal / 'infrastructure/deploy/tools/product-gate.py'
    if not Path(interpreter).is_absolute() or Path(script) != gate:
        return False
    command = ' '.join(shlex.quote(token) for token in (interpreter, script, name))
    return source == PREAMBLE + 'exec ' + command + ' "$@"\n'


def _replace_hook(path, original, source):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        if path.is_symlink() or path.read_bytes() != original:
            raise ValueError(f'Product Git hook changed during migration: {path.name}')
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def migrate(checkout):
    """Change only native local hooks that match the prior installer and binding."""
    hook_dir = checkout.hooks_path()
    data = _binding(checkout)
    journal = Path(data['journal'])
    _verify_prior_hook(hook_dir, data)
    states = {}
    for name in LOCAL_HOOKS:
        path = hook_dir / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            states[name] = 'foreign'
        elif not path.exists():
            states[name] = 'missing'
        else:
            original = path.read_bytes()
            source = local_hook_source(name).encode('utf-8')
            if original == source:
                states[name] = 'active'
            elif is_legacy_hook(original, name, journal):
                _replace_hook(path, original, source)
                states[name] = 'migrated'
            else:
                states[name] = 'foreign'
    return {'status': 'migrated' if 'migrated' in states.values() else 'unchanged', 'hooks': states}

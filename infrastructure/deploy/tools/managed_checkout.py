"""Recover a missing enrolled product from its locally registered Git base."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

import cycle_supervisor as supervisor
from save_lock import SaveLock


def recover(repo, project, product, missing, *, worktrees=None):
    from product_bootstrap import _gate_for, _restore_target
    from package_runtime import verify_projection
    import product_development as development

    repo = Path(supervisor._path(repo))
    missing = Path(missing)
    if not isinstance(product, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,119}', product):
        raise ValueError('Use the exact registered product identifier')
    if missing.exists() or missing.is_symlink():
        raise ValueError('Recovery requires the path of an absent registered checkout')
    verify_projection(repo, project)
    gate = _gate_for(repo, project)
    journal_head, _, nodes, _ = gate.saved_graph(repo, project)
    gate.required_checks(gate.policy_at(repo, project, journal_head), product)
    identity = nodes[development.product_id(nodes, product)]['payload']['repository']
    with supervisor.database() as db:
        rows = db.execute('SELECT checkout,initial FROM targets WHERE repo=? AND project=? AND product=? '
                          'ORDER BY checkout', (str(repo), project, product)).fetchall()
    base = next((row['initial'] for row in rows if row['checkout'] == supervisor._path(missing)), '')
    if not supervisor.COMMIT.fullmatch(base):
        raise ValueError('The missing checkout has no enrolled local revision')
    root = (worktrees or Path.home() / '.codex/worktrees').absolute()
    key = sha256(json.dumps([str(repo), project, product, base]).encode()).hexdigest()[:24]
    area = root / ('agpk-recovered-' + key)
    dest = area / product
    if dest.resolve() != dest or dest.is_symlink():
        raise ValueError('The managed recovery directory is redirected')
    with SaveLock(supervisor.host_state() / 'checkout-recovery' / (key + '.lock'), report=False):
        source = None
        for row in rows:
            original = Path(row['checkout'])
            if not original.is_dir() or original.resolve() != original:
                continue
            try:
                item = gate.Checkout(original)
                binding = gate.require_binding(item, repo, project, product)
                if binding['repository'] != identity:
                    continue
                item.verify_origin(identity, repo)
                if item.head() == base and item.clean():
                    return {'status': 'ready', 'checkout': str(original), 'base': base, 'reused': True}
                if source is None and item.text('rev-parse', '--verify', base+'^{commit}', check=False) == base:
                    source = item
            except (ValueError, OSError, subprocess.SubprocessError):
                continue
        if source is None:
            raise ValueError('No enrolled local checkout contains the exact recovery revision and repository identity')
        existed = dest.exists()
        if not existed:
            area.mkdir(parents=True, exist_ok=True)
            # The source's index, branch and pending files stay in their original worktree.
            env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            env.update(GIT_ALLOW_PROTOCOL='file', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
            subprocess.run(['git', '--no-replace-objects', '-c', 'core.longpaths=true', '-C', str(source.path),
                            'worktree', 'add', '--detach', '--lock', '--', str(dest), base],
                           env=env, capture_output=True, check=True, timeout=180)
        restored = gate.Checkout(dest)
        gate.require_binding(restored, repo, project, product)
        restored.verify_origin(identity, repo)
        if restored.common != source.common or restored.head() != base or not restored.clean():
            raise ValueError('The recovery destination differs from the exact clean registered worktree')
        _restore_target(repo, project, product, dest)
        return {'status': 'ready', 'checkout': str(dest), 'base': base, 'reused': existed}

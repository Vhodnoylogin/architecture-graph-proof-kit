"""Disabled prototype: compare a complete owner baseline with three supplied views.

This pure checker does not read Git, attest who selected a commit, or grant authority.
The caller must independently materialize the complete pinned, committed, indexed and
working bytes (including verified package members), and recheck them before use.
"""
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sys

import dependency_graph as graph


def _manifest(repo, project, raw):
    if not isinstance(raw, bytes):
        raise ValueError('Supply complete requirements manifest bytes')
    admin = Path(__file__).resolve().parents[2] / 'admin/tools'
    if str(admin) not in sys.path:
        sys.path.insert(0, str(admin))
    requirements = import_module('requirements_graph')
    parsed = graph.parse(raw)
    normalized = requirements.load_entries(repo, project, raw)
    entries = {item['id']: item for item in parsed['entries']}
    paths = {identifier: {item['document'], *item['sources']} for identifier, item in normalized.items()}
    return entries, paths


def verify(repo, project, baseline_manifest, baseline_files, views):
    """Check all owner entries and exact files across commit, index and working states."""
    old, old_paths = _manifest(repo, project, baseline_manifest)
    paths = set().union(*old_paths.values()) if old_paths else set()
    if (not isinstance(baseline_files, dict) or set(baseline_files) != paths
            or any(not isinstance(content, bytes) for content in baseline_files.values())):
        raise ValueError('Supply every exact file referenced by the owner baseline')
    if not isinstance(views, dict) or set(views) != {'commit', 'index', 'working'}:
        raise ValueError('Supply committed, indexed and working views')
    additions, new_inputs = {}, {}
    for name in ('commit', 'index', 'working'):
        view = views[name]
        if not isinstance(view, dict) or set(view) != {'manifest', 'files'} or not isinstance(view['files'], dict):
            raise ValueError(f'Invalid {name} baseline view')
        current, current_paths = _manifest(repo, project, view['manifest'])
        for identifier, entry in old.items():
            if current.get(identifier) != entry:
                raise ValueError(f'{name}: owner baseline entry changed or was removed: {identifier}')
        for path in sorted(paths):
            if view['files'].get(path) != baseline_files[path]:
                raise ValueError(f'{name}: owner baseline file changed or was removed: {path}')
        additions[name] = sorted(current.keys() - old.keys())
        new_paths = set().union(*(current_paths[key] for key in additions[name])) if additions[name] else set()
        if any(path not in view['files'] or not isinstance(view['files'][path], bytes) for path in new_paths):
            raise ValueError(f'{name}: a new technical entry source is missing')
        new_data = {'entries': {key: current[key] for key in additions[name]},
                    'files': {path: sha256(view['files'][path]).hexdigest() for path in sorted(new_paths)}}
        raw = json.dumps(new_data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')
        new_inputs[name] = sha256(raw).hexdigest()
    record = {'entries': old, 'files': {path: sha256(data).hexdigest()
                                      for path, data in sorted(baseline_files.items())}}
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    return {'ownerBaselineSha256': sha256(canonical).hexdigest(), 'ownerEntries': len(old),
            'ownerFiles': len(paths), 'newEntriesByView': additions, 'newInputsSha256ByView': new_inputs}

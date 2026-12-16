"""Read-only comparison of writable deployment trees on quiescent local filesystems."""
from pathlib import Path
import os
import stat

from workspace_layout import direct


def _managed(layout):
    # Excludes unrelated directories such as external package managers and media.
    parent = layout.paths['journal'].parent
    roots = {layout.paths[k] for k in (*layout.repos, 'state', 'graph', 'worktrees', 'tools')
             if k in layout.paths and k in layout.manifest['paths']}
    roots.update(parent / name for name in ('local', 'AGENTS.md', '.agents', '.codex', '.claude'))
    for check in layout.machine.get('checks', {}).values():
        role = check['role']
        if role in layout.manifest['paths']:
            from workspace_layout import child
            roots.add(child(layout.paths[role], check['file']))
    return sorted(p for p in roots if not any(q in roots for q in p.parents))


def _linked(layout):
    for root in _managed(layout):
        direct(root)
        try:
            root.lstat()
        except FileNotFoundError:
            continue
        stack = [root]
        while stack:
            path = stack.pop()
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
                raise ValueError('Reconcile redirected migration path: ' + str(path))
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as entries:
                    stack.extend(Path(e.path) for e in entries)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                if not info.st_ino:
                    raise ValueError('Missing file identity: ' + str(path))
                yield (info.st_dev, info.st_ino), path


def inspect_links(source, destination):
    owners = {}
    for key, path in _linked(source):
        owners.setdefault(key, []).append(str(path))
    hits = []
    for key, path in _linked(destination):
        if key in owners:
            names = sorted(owners[key])
            hits.append(dict(source=names[0], sources=names, destination=str(path)))
    return dict(sharedFiles=len(hits), paths=sorted(hits, key=lambda row: row['destination']))


def require_separate(source, destination):
    result = inspect_links(source, destination)
    if result['sharedFiles']:
        item = result['paths'][0]
        raise ValueError(f"Shared migration files: {result['sharedFiles']}. "
                         f"{item['source']} and {item['destination']}. "
                         "Run inspect-links, restore independent copies and preview again")

"""Read-only comparison of writable deployment trees on quiescent local filesystems."""
from pathlib import Path
import os
import stat

from workspace_layout import direct


def _managed(layout):
    # Excludes unrelated directories such as external package managers and media.
    parent = layout.paths['journal'].parent
    roots = {layout.paths[k] for k in (*layout.repos, 'state', 'graph', 'worktrees', 'tools', 'tmp', 'cache', 'recovery', 'operations')
             if k in layout.paths and k in layout.manifest['paths']}
    roots.update(parent / name for name in ('local', 'AGENTS.md', '.agents', '.codex', '.claude'))
    for check in layout.machine.get('checks', {}).values():
        role = check['role']
        if role in layout.manifest['paths']:
            from workspace_layout import child
            roots.add(child(layout.paths[role], check['file']))
    return sorted(p for p in roots if not any(q in roots for q in p.parents))


def _extended(path):
    name = str(path)
    if os.name!='nt' or name.startswith('\\\\?\\'):
        return path
    return Path('\\\\?\\UNC\\'+name[2:] if name.startswith('\\\\') else '\\\\?\\'+name)


def _linked(layout, report=None):
    if report is None:
        report = {}
    report.update(files=0,directories=0,roots=[],absent=[],errors=[],skipped=[])
    seen = []
    def failure(path,reason):
        report['errors'].append(dict(path=str(path),reason=str(reason)))
        report['skipped'].append(str(path))
    def stamp(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_nlink,info.st_size,info.st_mtime_ns,
                getattr(info,'st_file_attributes',0))
    for root in _managed(layout):
        report['roots'].append(str(root))
        try:
            direct(root.parent)
            _extended(root).lstat()
        except FileNotFoundError:
            report['absent'].append(str(root))
            continue
        except (ValueError,OSError) as exc:
            failure(root,exc)
            continue
        stack = [root]
        while stack:
            path = stack.pop()
            try:
                native = _extended(path)
                info = native.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&1024:
                    failure(path,'redirected migration path')
                    continue
                seen.append((path,stamp(info)))
                if stat.S_ISDIR(info.st_mode):
                    report['directories']+=1
                    with os.scandir(native) as entries:
                        stack.extend(path/e.name for e in entries)
                elif stat.S_ISREG(info.st_mode):
                    report['files']+=1
                    if not info.st_ino or not info.st_nlink:
                        failure(path,'missing file identity')
                    elif info.st_nlink>1:
                        yield (info.st_dev,info.st_ino),path
                else:
                    failure(path,'unsupported file type')
            except OSError as exc:
                failure(path,exc)
    for path,previous in seen:
        try:
            if stamp(_extended(path).lstat())!=previous:
                failure(path,'changed during inspection')
        except OSError as exc:
            failure(path,exc)


def inspect_links(source, destination, *, report=False):
    coverage = dict(source={},destination={})
    owners = {}
    for key, path in _linked(source,coverage['source']):
        owners.setdefault(key, []).append(str(path))
    hits = []
    for key, path in _linked(destination,coverage['destination']):
        if key in owners:
            names = sorted(owners[key])
            hits.append(dict(source=names[0], sources=names, destination=str(path)))
    errors = [e for side in coverage.values() for e in side.get('errors',[])]
    if errors and not report:
        raise ValueError('Incomplete inspect-links: '+str(errors[0]))
    return dict(coverage=coverage,complete=not errors,status='pending' if errors else 'complete',
                sharedFiles=len(hits), paths=sorted(hits, key=lambda row: row['destination']))


def require_separate(source, destination):
    result = inspect_links(source, destination)
    if result['sharedFiles']:
        item = result['paths'][0]
        raise ValueError(f"Shared migration files: {result['sharedFiles']}. "
                         f"{item['source']} and {item['destination']}. "
                         "Run inspect-links, restore independent copies and preview again")

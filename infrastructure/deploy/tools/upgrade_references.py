"""Advisory audit of journal references in an already validated federated graph.

Count each node field, even when many observations use the same source. Presence
means a regular Git file or a matching ledger entry. A historical reference only
identifies an earlier source. Neither classification confers acceptance.
"""
from pathlib import Path
import re

import dependency_graph as graph
from federated_graph_sources import GitTree
from layout import project_relative


def _records(tree, prefix, filename, key):
    """An absent optional index has no hints. A malformed index is unknown."""
    try:
        raw = tree.blob(prefix + 'knowledge/' + filename, optional=True)
        if raw is None:
            return {}
        doc = graph.parse(raw)
        if (not isinstance(doc, dict) or type(doc.get('version')) is not int or doc['version'] != 1
                or not isinstance(doc.get(key), list)):
            return None
        if key == 'files' and project_relative(doc.get('project')) + '/' != prefix:
            return None
        result = {}
        for row in doc[key]:
            name = row.get('path' if key == 'files' else 'id') if isinstance(row, dict) else None
            if not isinstance(name, str) or name in result:
                return None
            result[name] = row.get('kind')
        return result
    except (ValueError, RecursionError):
        return None


def audit(repo: Path, project: str, revision: str, nodes: list[dict], *,
          archive: tuple[Path, str] | None = None) -> dict:
    """Check the current tree and optionally one explicit local Git archive.

    A locator's repository label never selects a checkout. An explicit historical
    commit must match the archive exactly, even for a path also present today.
    The archive counters cover readable Git blobs, excluding index-only hints.
    """
    prefix = project_relative(project) + '/'
    tree = GitTree(repo, revision)
    old = GitTree(*archive) if archive is not None else None
    if old is not None and old.run('rev-parse', '--verify', old.commit).stdout.strip() != old.commit.encode('ascii'):
        raise ValueError('Select the full archive commit')
    active = _records(tree, prefix, 'requirements.json', 'entries')
    history = _records(tree, prefix, 'requirements-history.json', 'entries')
    archived = _records(tree, prefix, 'migration-history.json', 'files')
    counts = dict(present=0, historical=0, missing=0, unknown=0)
    issues = []
    diagnostics = []
    matched = set()
    hits = 0

    def file_status(path, *, pinned=None):
        nonlocal hits
        if pinned is not None and (old is None or pinned != old.commit):
            return 'unknown'
        # Apply the same portable component rules under the two journal roots.
        check = 'knowledge/' + path.removeprefix('chats/') if path.startswith('chats/') else path
        if not graph.KNOWLEDGE.fullmatch(check):
            return 'unknown'
        name = prefix + path
        try:
            if pinned is None:
                item = tree.entry(name)
                if item is not None:
                    return 'present' if item[0] in ('100644', '100755') and item[1] == 'blob' else 'unknown'
            if old is not None:
                if name not in matched:
                    item = old.entry(name)
                    if item is not None:
                        mode, kind, oid = item
                        if (mode not in ('100644', '100755') or kind != 'blob'
                                or old.run('cat-file', '-t', oid).stdout.strip() != b'blob'):
                            return 'unknown'
                        matched.add(name)
                if name in matched:
                    hits += 1
                    return 'historical'
                if pinned is not None:
                    return 'missing'
        except ValueError:
            return 'unknown'
        if archived is None:
            return 'unknown'
        return 'historical' if name in archived else 'missing'

    def entry_status(name, kind):
        for index, status in ((active, 'present'), (history, 'historical')):
            if index is None:
                return 'unknown'
            if name in index:
                return status if index[name] == kind else 'unknown'
        return 'missing'

    def record(node, field, status):
        raw = node['payload'][field].removeprefix('journal:').partition('#')[0]
        reason = None
        if field!='entry':
            if raw.startswith(('local/','Local/','file:','/')) or re.match(r'^[A-Za-z]:',raw):
                reason = 'local-artifact-unverified'
            elif '@' in raw and ':projects/' in raw:
                pin = raw.split('@',1)[1].split(':',1)[0]
                if old is None:
                    reason = 'archive-not-supplied'
                elif old.commit!=pin:
                    reason = 'different-revision'
                elif status=='missing':
                    reason = 'absent-at-pinned-revision'
            elif status=='missing':
                reason = 'absent-in-checked-trees' if old else 'absent-current-archive-not-checked'
            elif raw.startswith(prefix):
                reason = 'project-relative'
            elif status=='historical':
                reason = 'archive-or-history-index'
        if reason:
            diagnostics.append(dict(id=node['id'],field=field,reason=reason))
        counts[status] += 1
        if status != 'present':
            issues.append({'id': node['id'], 'field': field, 'status': status})

    for node in sorted(nodes, key=lambda n: n['id']):
        payload = node['payload']
        if 'entry' in payload:
            record(node, 'entry', entry_status(payload['entry'], node['kind']))
        if 'path' in payload:
            record(node, 'path', file_status(payload['path'].removeprefix(prefix)))
        # An adoption candidate is a capability ID, not an obligation's proof file.
        if node['kind'] == 'obligation' and 'candidate' in payload:
            record(node, 'candidate', file_status(payload['candidate'].removeprefix(prefix)))
        locator = payload.get('locator', '')
        path = locator.removeprefix('journal:').partition('#')[0]
        if '@' in path and ':projects/' in path:
            pin = re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_./-]*@([^:]+):(.+)', path)
            if pin and graph.COMMIT.fullmatch(pin[1]) and pin[2].startswith(prefix):
                status = file_status(pin[2].removeprefix(prefix), pinned=pin[1])
            else:
                status = 'unknown'
            record(node, 'locator', status)
        elif locator.startswith('journal:') or (node['kind'] == 'observation'
                                                 and path.startswith(('knowledge/', 'chats/', 'projects/', 'local/', 'Local/', 'file:'))):
            record(node, 'locator', file_status(path.removeprefix(prefix)))
    result = {'counts': counts, 'issues': issues, 'diagnostics': diagnostics}
    if old is not None:
        result['archive'] = dict(revision=old.commit, matchedFields=hits, distinctFiles=len(matched))
    return result

"""Single layout decision for product graph readers, writers and deployment."""
from pathlib import Path

SNAPSHOT = 'Graph/graph-snapshot.json'
FRAGMENTS = 'Graph/fragments'
OLD_SNAPSHOT = 'docs/development/graph-snapshot.json'
OLD_FRAGMENTS = 'docs/development/graph'


def select(entry):
    """Select exactly one generation from the tree being read, never from cwd."""
    current = entry(SNAPSHOT) is not None or entry(FRAGMENTS) is not None
    legacy = entry(OLD_SNAPSHOT) is not None or entry(OLD_FRAGMENTS) is not None
    if current and legacy:
        raise ValueError('Mixed product graph roots. Migrate snapshot and fragments together')
    return (OLD_SNAPSHOT, OLD_FRAGMENTS) if legacy else (SNAPSHOT, FRAGMENTS)


def ensure(root, *, create=True):
    from workspace_layout import direct, child
    root = direct(Path(root))
    if not root.is_dir():
        raise ValueError('Expected an existing product directory')
    def entry(name):
        parent = root
        for part in name.split('/'):
            if parent.is_dir():
                names = {p.name for p in parent.iterdir() if p.name.casefold()==part.casefold()}
                if names - {part}:
                    raise ValueError('Ambiguous product graph path: '+name)
            parent = direct(parent/part)
        return parent if parent.exists() else None
    snapshot, fragments = select(entry)
    path = child(root,fragments)
    file = child(root,snapshot)
    if (file.exists() and not file.is_file()) or (path.exists() and not path.is_dir()):
        raise ValueError('Invalid product graph layout')
    if create and fragments == FRAGMENTS:
        path.mkdir(parents=True,exist_ok=True)
    return snapshot,fragments

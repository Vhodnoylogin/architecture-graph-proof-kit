"""Remote Git reservation for the first native project snapshot."""
import re


def project_ref(pid):
    return f'refs/heads/projects/{pid}'


def reservation_ref(pid):
    return f'refs/tags/project-genesis/{pid}'


def observe(git, pid):
    """Read the project and reservation refs together. An error is not absence."""
    project, reservation = project_ref(pid), reservation_ref(pid)
    result = git('ls-remote', '--refs', 'origin', project, reservation, check=False)
    if result.returncode:
        raise RuntimeError(f'Cannot read the project publication refs for {pid}: {result.stderr.strip()}')
    refs = {}
    for line in result.stdout.splitlines():
        revision, _, ref = line.partition('\t')
        if (ref not in (project, reservation) or ref in refs
                or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', revision)):
            raise RuntimeError(f'Invalid project publication refs for {pid}')
        refs[ref] = revision
    return refs.get(project), refs.get(reservation)


def create_ref(git, ref, revision):
    return git('push', '-q', f'--force-with-lease={ref}:', 'origin',
               f'{revision}:{ref}', check=False)


def require_lineage(git, store, reservation):
    if git('merge-base', '--is-ancestor', reservation, 'HEAD', check=False).returncode:
        raise ValueError('Another checkout reserved the first snapshot for this project ID. '
                         'Preserve local work and resume the reserved snapshot or attach after publication.')
    pin = store.point_at(reservation)
    if not pin or not store.native.contains(pin):
        raise ValueError('The local Dolt history does not contain the reserved project checkpoint')
    return pin

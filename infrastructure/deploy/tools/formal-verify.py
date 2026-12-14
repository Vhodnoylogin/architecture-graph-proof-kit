"""Check declared knowledge claims with Z3. Emit a JSON receipt without writing to Git or SQLite."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time
from uuid import uuid4

from formal_runtime import REPO, TOOLS, solver, package_version
from layout import project_relative
from optional_runtime import run_worker
from storage_io import atomic_write

TOOL_FILES = ('formal-verify.py', 'formal_solver.py', 'formal_runtime.py', 'formal-requirements.txt', 'optional_runtime.py',
              'layout.py', 'storage_io.py')
TOOL_DIR = 'infrastructure/deploy/tools'
SHARED_CLAIM = 'decision-transitions'
SHARED_NOTE = 'infrastructure/admin/knowledge/decisions-and-context.md'
SHARED_SOURCE = 'infrastructure/admin/tools/decision_store.py'
CLAIM_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
RELATIVE = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*')
MAX_INPUT = 65536
MAX_KNOWLEDGE = 1048576
MAX_CLAIMS = 64
MAX_SOURCES = 8
SOLVER_MS = 1500
RUN_SECONDS = 20


def digest(data):
    return sha256(data).hexdigest()


def git(repo, *args, check=True):
    return subprocess.run(['git', '--no-replace-objects', '--literal-pathspecs', '-C', str(repo), *args],
                          check=check, capture_output=True, timeout=5,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


class Snapshot:
    def __init__(self, repo, revision):
        self.repo = repo
        self.commit = None
        self.package = None
        if revision is not None:
            if revision != 'HEAD' and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', revision):
                raise ValueError('--commit accepts HEAD or a full Git commit SHA')
            self.commit = git(repo, 'rev-parse', '--verify', revision + '^{commit}').stdout.decode('ascii').strip()

    def read(self, rel, limit=MAX_INPUT, *, optional=False):
        if self.package and (not self.commit or rel.startswith('infrastructure/')):
            packaged = self.package(rel, limit)
            if packaged is not None:
                return packaged
            if rel.startswith('infrastructure/'):
                if optional:
                    return None
                raise ValueError(f'Missing file in locked architecture package: {rel}')
        if not self.commit:
            return self.read_file(self.repo, rel, limit, optional=optional)
        entry = git(self.repo, 'ls-tree', '-z', self.commit, '--', rel).stdout
        if not entry and self.package and rel.startswith('projects/'):
            packaged = self.package(rel, limit)
            if packaged is not None:
                return packaged
        if not entry and optional:
            return None
        match = re.fullmatch(rb'100(?:644|755) blob ([0-9a-f]+)\t' + re.escape(rel.encode('ascii')) + rb'\0',
                             entry)
        if not match:
            raise ValueError(f'Missing or non-regular file in {self.commit}: {rel}')
        oid = match[1].decode('ascii')
        if int(git(self.repo, 'cat-file', '-s', oid).stdout) <= limit:
            return git(self.repo, 'cat-file', 'blob', oid).stdout
        raise ValueError(f'Input exceeds {limit} bytes: {rel}')

    @staticmethod
    def read_file(root, rel, limit, *, optional):
        path = root / rel
        if path.resolve() != path or path.is_symlink():
            raise ValueError(f'Input must stay in the checkout or verified package without symlinks: {rel}')
        if not path.exists() and optional:
            return None
        if not path.is_file():
            raise ValueError(f'Missing or non-regular working file: {rel}')
        with path.open('rb') as stream:
            data = stream.read(limit + 1)
        if len(data) <= limit:
            return data
        raise ValueError(f'Input exceeds {limit} bytes: {rel}')


@contextmanager
def package_inputs(snapshot, report, pid):
    revision = snapshot.commit
    if revision is None and (snapshot.repo / '.git').exists():
        head = git(snapshot.repo, 'rev-parse', '--verify', 'HEAD^{commit}', check=False)
        if head.returncode == 0:
            revision = head.stdout.decode('ascii').strip()
    if revision is not None:
        from package_runtime import read_pin, snapshot_members

        pin = read_pin(snapshot.repo, revision)
        if pin is not None:
            report['architecturePackage'] = pin
            with snapshot_members(snapshot.repo, revision, pid=pid) as package:
                if package is None:
                    raise ValueError('The locked architecture package is unavailable')
                snapshot.package = package
                yield
            return
    yield


def settings(repo):
    settings = repo.parent / 'local/paths.json'
    cfg = json.loads(settings.read_text(encoding='utf-8-sig')) if settings.is_file() else {}
    if not isinstance(cfg, dict):
        raise ValueError('local/paths.json must contain an object')
    return cfg


def own_project(repo, cfg, explicit=None):
    result = git(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD', check=False)
    if result.returncode not in (0, 1):
        raise ValueError('Read the active project from a valid Git checkout')
    branch = result.stdout.decode('utf-8').strip()
    branch_id = branch.split('/', 1)[1] if branch.startswith('projects/') else ''
    project = cfg.get('projectId') or branch_id
    if project and branch_id and project != branch_id:
        raise ValueError('Active project differs between local/paths.json and the branch')
    if explicit and project and explicit != project:
        raise ValueError('Requested project differs from the active project')
    project = project or explicit
    return project_relative(project) if project else None


def safe_relative(value, suffix=''):
    if (not isinstance(value, str) or not RELATIVE.fullmatch(value)
            or (suffix and PurePosixPath(value).suffix != suffix)):
        raise ValueError(f'Expected a relative {suffix + " " if suffix else ""}file name')
    # Disallow path aliases and reserved DOS device names across supported worktrees.
    if any(part.endswith('.') or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])', part.split('.')[0])
           for part in value.split('/')):
        raise ValueError(f'Invalid path component in {value}')
    return value


def claim_sources(raw, project, automatic_inputs):
    if not isinstance(raw, list) or len(raw) > MAX_SOURCES:
        raise ValueError(f'Expected at most {MAX_SOURCES} additional source files per claim')
    sources = []
    seen = {path.casefold() for path in automatic_inputs}
    for value in raw:
        source = safe_relative(value)
        if not source.startswith(('infrastructure/', project + '/')):
            raise ValueError(f'Claim source must be under infrastructure or the active project: {source}')
        key = source.casefold()
        if key in seen:
            raise ValueError(f'Duplicate claim input: {source}')
        seen.add(key)
        sources.append(source)
    return sources


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f'Duplicate JSON field: {key}')
        fields[key] = value
    return fields


def claims(snapshot, project, selected):
    if not project:
        return [], {}
    directory = project + '/knowledge/formal'
    manifest = directory + '/claims.json'
    raw = snapshot.read(manifest, optional=True)
    if raw is None:
        return [], {}
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_fields)
    if (not isinstance(data, dict) or set(data) != {'version', 'claims'}
            or type(data['version']) is not int or data['version'] != 1
            or not isinstance(data['claims'], list) or len(data['claims']) > MAX_CLAIMS):
        raise ValueError(f'Expected version 1, at most {MAX_CLAIMS} claims, in {manifest}')
    declared, seen = [], set()
    for claim in data['claims']:
        if not isinstance(claim, dict) or set(claim) - {'sources'} != {'id', 'knowledge', 'model'}:
            raise ValueError('Expected id, knowledge and model for each claim, with optional sources')
        claim_id = claim['id']
        if not isinstance(claim_id, str) or not CLAIM_ID.fullmatch(claim_id) or claim_id in seen:
            raise ValueError(f'Invalid or duplicate claim ID: {claim_id!r}')
        seen.add(claim_id)
        note = safe_relative(claim['knowledge'], '.md')
        if not note.startswith('knowledge/'):
            raise ValueError('Claim knowledge must be under the active project knowledge directory')
        model = directory + '/' + safe_relative(claim['model'], '.smt2')
        note = project + '/' + note
        sources = claim_sources(claim.get('sources', []), project, (note, model, manifest))
        if not selected or claim_id in selected:
            declared.append((claim_id, note, model, 'source', sources))
    return declared, {manifest: digest(raw)}


def solve(runtime, worker, key, source, wall_time):
    request = json.dumps({key: source.decode('utf-8-sig'), 'timeoutMs': SOLVER_MS}).encode('ascii')
    try:
        result = run_worker(worker, request, runtime=runtime, timeout=wall_time)
    except subprocess.TimeoutExpired:
        return {'status': 'unknown', 'detail': 'Solver process reached its wall-clock limit'}
    except OSError:
        return {'status': 'unavailable', 'detail': 'Solver interpreter could not start'}
    if result.returncode:
        return {'status': 'unavailable' if result.returncode == 3 else 'invalid',
                'detail': 'Solver worker could not complete'}
    receipt = json.loads(result.stdout, object_pairs_hook=unique_fields)
    if (not isinstance(receipt, dict) or receipt.keys() != {'status', 'detail', 'solverVersion'}
            or not all(isinstance(value, str) for value in receipt.values())
            or receipt['status'] not in {'proved', 'counterexample', 'inconsistent', 'unknown', 'invalid'}):
        raise ValueError('Unexpected response from the solver worker')
    solver_version = package_version().rsplit('.', 1)[0]
    if receipt.get('solverVersion') != solver_version:
        return {'status': 'unavailable', 'detail': 'Installed solver version differs from the pinned version'}
    return receipt


def verify(repo, *, shared=False, selected=None, revision=None, mode=None, strict=False, project_id=None):
    report = {'version': 1, 'mode': mode, 'strict': strict, 'scope': 'shared' if shared else 'project',
              'commit': None, 'results': []}
    try:
        cfg = settings(repo) if mode is None or (mode != 'off' and not shared) else {}
        mode = cfg.get('formalVerification', 'auto') if mode is None else mode
        report['mode'] = mode
        if mode not in ('auto', 'off'):
            raise ValueError('Formal verification mode must be auto or off')
        if mode == 'off':
            return {**report, 'status': 'disabled'}, int(strict)
        if selected is not None:
            identifiers = (selected,) if isinstance(selected, str) else selected
            if (not identifiers or not all(isinstance(value, str) and CLAIM_ID.fullmatch(value)
                                           for value in identifiers)
                    or len(identifiers) != len(set(identifiers))):
                raise ValueError('--claim requires distinct lowercase claim IDs')
            selected = set(identifiers)
        snapshot = Snapshot(repo, revision)
        report['commit'] = snapshot.commit
        project = None if shared else own_project(repo, cfg, project_id)
        pid = project.removeprefix('projects/') if project else None
        if not shared:
            report['project'] = pid
        with package_inputs(snapshot, report, pid):
            return verify_inputs(snapshot, report, project, shared, selected, strict)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        return {**report, 'status': 'invalid', 'detail': str(error)}, 1


def verify_inputs(snapshot, report, project, shared, selected, strict):
    # Verify the project-scope resolver before relying on it for an immutable replay.
    policy = snapshot.read(TOOL_DIR + '/layout.py') if snapshot.commit or snapshot.package else None
    if policy is not None:
        if policy != (TOOLS / 'layout.py').read_bytes():
            raise ValueError('Use the verifier for the requested snapshot to replay its project layout policy')
    if shared:
        declared = [(SHARED_CLAIM, SHARED_NOTE, SHARED_SOURCE, 'decisionSource', [])]
        if selected and SHARED_CLAIM not in selected:
            declared = []
        inputs = {}
    else:
        declared, inputs = claims(snapshot, project, selected)
    if selected:
        missing = selected - {claim[0] for claim in declared}
        if missing:
            return {**report, 'status': 'no-claims',
                    'detail': 'Unknown claim IDs: ' + ', '.join(sorted(missing))}, 1
    if not declared:
        return {**report, 'status': 'no-claims'}, int(strict or bool(selected))
    tool_data = {}
    tool_names = (*TOOL_FILES, 'package_runtime.py') if snapshot.package else TOOL_FILES
    for name in tool_names:
        rel = TOOL_DIR + '/' + name
        data = policy if name == 'layout.py' and policy is not None else snapshot.read(rel)
        if (snapshot.commit or snapshot.package) and data != (TOOLS / name).read_bytes():
            raise ValueError(f'Use the verifier for the requested snapshot to replay: {rel}')
        inputs[rel] = digest(data)
        tool_data[name] = data
    runtime = solver(snapshot.repo)
    report['inputs'] = inputs
    if runtime is not None:
        report['runtime'] = runtime.platform
    deadline = time.monotonic() + RUN_SECONDS
    source_digests = {}
    for claim_id, note, model, source_key, sources in declared:
        model_data = snapshot.read(model)
        detail = {'id': claim_id, 'knowledge': note, 'model': model,
                  'inputs': {note: digest(snapshot.read(note, MAX_KNOWLEDGE)), model: digest(model_data)}}
        for path in sources:
            if path not in source_digests:
                source_digests[path] = digest(snapshot.read(path, MAX_KNOWLEDGE))
            detail['inputs'][path] = source_digests[path]
        remaining = deadline - time.monotonic()
        if runtime is None:
            outcome = {'status': 'unavailable', 'detail': 'Run formal-install.py to install pinned Z3'}
        elif remaining <= 0:
            outcome = {'status': 'unknown', 'detail': 'Verification run reached its time budget'}
        else:
            outcome = solve(runtime, tool_data['formal_solver.py'], source_key, model_data, min(remaining, 5))
        report['results'].append({**detail, **outcome})
    statuses = {result['status'] for result in report['results']}
    status = next(iter(statuses)) if len(statuses) == 1 else 'mixed'
    return {**report, 'status': status}, int(bool(statuses - ({'proved'} if strict else {'proved', 'unavailable'})))


def save_receipt(repo, report):
    directory = repo.parent / 'local/formal-verification/receipts'
    if directory.resolve() != directory:
        raise ValueError('Receipt directory must remain inside project-local storage')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    path = directory / f'{stamp}-{uuid4().hex}.json'
    saved = {**report, 'receipt': path.relative_to(repo.parent).as_posix()}
    atomic_write(path, json.dumps(saved, indent=2, sort_keys=True) + '\n')
    return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared', action='store_true', help='Check the shared decision transition pilot')
    parser.add_argument('--claim', action='append', help='Check this declared claim ID. Repeat for a selected batch.')
    parser.add_argument('--commit', help='Read regular Git blobs from HEAD or a full commit SHA')
    parser.add_argument('--project-id', help='Identify the owning project in an isolated checkout for replay')
    parser.add_argument('--mode', choices=('auto', 'off'), help='Override AI_FORMAL_VERIFICATION for this check')
    parser.add_argument('--strict', action='store_true', help='Require at least one declared claim, all proved')
    parser.add_argument('--save-receipt', action='store_true', help='Record the result in local/formal-verification/receipts')
    args = parser.parse_args()
    if args.project_id is not None:
        if not args.project_id or args.shared or not args.commit:
            parser.error('--project-id requires an ID and --commit and cannot be combined with --shared')
    mode = args.mode if args.mode is not None else os.environ.get('AI_FORMAL_VERIFICATION')
    report, code = verify(REPO, shared=args.shared, selected=args.claim, revision=args.commit,
                          mode=mode, strict=args.strict, project_id=args.project_id)
    if args.save_receipt:
        try:
            report = save_receipt(REPO, report)
        except (ValueError, OSError) as error:
            report['receiptError'] = str(error)
            code = 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())

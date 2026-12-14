"""Typed experimental origin-handoff obligation; not an admission API.

Only a trusted adapter may supply CheckedContext after replaying actual W4/W2
receipt and verifying the owner baseline and task provenance. This module does
not interpret natural language, authenticate a user, or establish that its
caller constructed that context honestly. No production route imports it.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

HEX64 = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')


@dataclass(frozen=True)
class Target:
    repo: str
    project: str
    product: str
    checkout: str
    revision: str
    session_sha256: str


@dataclass(frozen=True)
class CheckedContext:
    """Inputs already verified by a trusted caller; no authority is created here."""
    target: Target
    task_sha256: str
    owner_baseline_commit: str
    plan_sha256: str
    receipt_sha256: str
    descriptor_sha256: str
    obligation_sha256: str
    forbidden_modes: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    executable_allowlist: tuple[str, ...]
    # These facts are obtained by replaying the actual W4/W2 artifact and the
    # explicit task/owner-scope review, not by taking booleans from the model.
    receipt_replayed: bool
    semantic_obligation_replayed: bool
    task_scope_reviewed: bool


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')


def validate(descriptor, context):
    """Check agreement; return technical provenance, never owner approval."""
    obligation_sha256 = sha256(Path(__file__).with_name('origin_handoff_obligation.json').read_bytes()).hexdigest()
    if not isinstance(context, CheckedContext) or not isinstance(context.target, Target):
        raise ValueError('A trusted checked context is required')
    t = context.target
    if (not all(isinstance(x, str) and x for x in (t.repo, t.project, t.product, t.checkout))
            or not isinstance(t.revision, str) or not COMMIT.fullmatch(t.revision)
            or not isinstance(t.session_sha256, str) or not HEX64.fullmatch(t.session_sha256)
            or not isinstance(context.owner_baseline_commit, str) or not COMMIT.fullmatch(context.owner_baseline_commit)
            or not all(isinstance(x, tuple) and all(isinstance(y, str) for y in x) for x in
                       (context.forbidden_modes, context.forbidden_paths, context.executable_allowlist))
            or any(not isinstance(x, str) or not HEX64.fullmatch(x) for x in
                   (context.task_sha256, context.plan_sha256, context.receipt_sha256,
                    context.descriptor_sha256, context.obligation_sha256))):
        raise ValueError('The checked context is incomplete')
    if not (context.receipt_replayed is True and context.semantic_obligation_replayed is True
            and context.task_scope_reviewed is True and context.obligation_sha256 == obligation_sha256):
        raise ValueError('The receipt, semantic obligation and task scope must be checked')
    fields = {'version', 'provenance', 'taskSha256', 'ownerBaselineCommit', 'planSha256', 'target',
              'executor', 'mode', 'writes'}
    if (not isinstance(descriptor, dict) or set(descriptor) != fields or descriptor['version'] != 1
            or type(descriptor['version']) is not int or descriptor['provenance'] != 'primary-model-technical-plan'):
        raise ValueError('A primary-model technical descriptor is required')
    expected_target = {'repo': t.repo, 'project': t.project, 'product': t.product, 'checkout': t.checkout,
                       'revision': t.revision, 'sessionSha256': t.session_sha256}
    if (descriptor['target'] != expected_target or descriptor['taskSha256'] != context.task_sha256
            or descriptor['ownerBaselineCommit'] != context.owner_baseline_commit
            or descriptor['planSha256'] != context.plan_sha256
            or sha256(canonical(descriptor)).hexdigest() != context.descriptor_sha256):
        raise ValueError('The technical descriptor differs from its checked provenance')
    mode, executor = descriptor['mode'], descriptor['executor']
    if (mode != 'reversible' or mode in context.forbidden_modes or not isinstance(executor, str)
            or executor not in context.executable_allowlist):
        raise ValueError('The technical mode or origin executor is unavailable or prohibited')
    writes = descriptor['writes']
    if not isinstance(writes, list) or not writes:
        raise ValueError('The technical plan must declare its exact writes')
    def canonical_path(path):
        windows = bool(re.match(r'^[A-Za-z]:[\\/]', path))
        concrete = PureWindowsPath(path) if windows else PurePosixPath(path)
        if not concrete.is_absolute() or '..' in concrete.parts:
            raise ValueError('A declared path must be canonical and absolute')
        return concrete

    def forbidden(path):
        # The trusted adapter must resolve links and provide canonical absolute
        # paths; compare descendants too, including Windows case folding.
        concrete = canonical_path(path)
        for item in context.forbidden_paths:
            if not isinstance(item, str):
                raise ValueError('An owner constraint path is invalid')
            candidate = canonical_path(item)
            if type(candidate) is type(concrete) and concrete.is_relative_to(candidate):
                return True
        return False
    seen = set()
    for item in writes:
        if (not isinstance(item, dict) or set(item) != {'path', 'beforeSha256', 'afterSha256'}
                or not isinstance(item['path'], str) or not item['path'] or canonical_path(item['path']) in seen
                or forbidden(item['path'])
                or any(not isinstance(item[k], str) or not HEX64.fullmatch(item[k])
                       for k in ('beforeSha256', 'afterSha256'))):
            raise ValueError('A declared write is invalid or conflicts with an owner constraint')
        seen.add(canonical_path(item['path']))
    return {'status': 'technical-scope-matches', 'provenance': descriptor['provenance'],
            'descriptorSha256': context.descriptor_sha256, 'receiptSha256': context.receipt_sha256}

"""Fixture-only primary-model decision, bound to exact W2 acceptance inputs.

This records a primary model's explicit judgment, not a proof of adequacy or
an independent review. The caller must first verify the plan and prior test.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import cycle_supervisor as supervisor
import experimental_host_witness as witness
from save_lock import SaveLock


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def verify_portable(raw, host_root):
    """Verify an attributed assertion; this never grants live edit authority."""
    if not isinstance(raw, bytes) or len(raw) > 16384:
        raise ValueError('The review evidence is invalid or too large')
    envelope = json.loads(raw)
    if not isinstance(envelope, dict) or set(envelope) != {'payload', 'witness'}:
        raise ValueError('The review evidence envelope is malformed')
    doc = envelope['payload']
    if (not isinstance(doc, dict) or set(doc) != {'version', 'decision', 'subject', 'rationale', 'sessionId', 'evidence'}
            or type(doc['version']) is not int or doc['version'] != 2 or doc['decision'] != 'procedure-covers-criteria'
            or not isinstance(doc['subject'], dict) or not isinstance(doc['sessionId'], str)
            or doc['subject'].get('session') != supervisor._session(doc['sessionId'])
            or not isinstance(doc['rationale'], str) or not 40 <= len(doc['rationale']) <= 2000
            or not isinstance(doc['evidence'], str)
            or not re.fullmatch(r'knowledge/product-evidence/w2-review-[A-Za-z0-9_.-]+\.json', doc['evidence'])):
        raise ValueError('The review evidence payload is malformed')
    status = witness.verify('w2-primary-review', doc['sessionId'], _canonical(doc), envelope['witness'], host_root)
    return {'status': status, 'payload': doc}


def _read_existing(path):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise ValueError('Review evidence is unavailable or redirected')
    with path.open('rb') as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError('Review evidence is too large')
    return raw


def _publish_exact(path, raw):
    """Publish complete bytes without replacing any existing file."""
    fd, temporary = tempfile.mkstemp(prefix='.w2-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if _read_existing(path) != raw:
                raise ValueError('Review evidence already contains different bytes')
    finally:
        Path(temporary).unlink(missing_ok=True)


def binding(target, session, product, commit, plan, procedure, after_tests):
    if not session or not after_tests:
        raise ValueError('Review requires this session and its passing test evidence')
    return {'target': target, 'session': supervisor._session(session), 'product': product,
            'commit': commit, 'plan': plan, 'procedure': procedure, 'afterTests': after_tests}


def _folder(local):
    folder = Path(local) / 'w2-acceptance-reviews'
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError('Review storage is redirected')
    return folder


def record(local, target, session, subject, rationale, *, journal, evidence_id, host_root, _after_stage=lambda _stage: None):
    if not isinstance(rationale, str) or not 40 <= len(rationale.strip()) <= 2000 or '\0' in rationale:
        raise ValueError('Give the primary model’s explicit assessment of the scenario and each criterion')
    if subject['target'] != target or subject['session'] != supervisor._session(session):
        raise ValueError('Review belongs to another target or session')
    if not isinstance(evidence_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', evidence_id):
        raise ValueError('Use an exact new review evidence identifier')
    evidence = 'knowledge/product-evidence/w2-review-' + evidence_id + '.json'
    file = Path(journal) / evidence
    if file.is_symlink() or file.parent.resolve() != file.parent or not file.parent.is_dir():
        raise ValueError('The review evidence directory is unavailable or indirect')
    doc = {'version': 2, 'decision': 'procedure-covers-criteria', 'subject': subject,
           'rationale': rationale.strip(), 'sessionId': session, 'evidence': evidence}
    folder = _folder(local)
    host = Path(host_root)
    if (not host.is_absolute() or host.is_symlink() or host.resolve() != host
            or host != Path(supervisor.host_state()).resolve()):
        raise ValueError('Review witness and supervisor must use the same direct host state')
    locks = host / 'w2-review-locks'
    locks.mkdir(parents=True, exist_ok=True)
    if locks.is_symlink() or locks.resolve() != locks:
        raise ValueError('Review lock storage is redirected')
    lock_name = sha256(os.path.normcase(str(file.resolve())).encode('utf8')).hexdigest()[:32] + '.lock'
    with SaveLock(locks / lock_name, report=False):
        if file.exists() or file.is_symlink():
            raw = _read_existing(file)
            verified = verify_portable(raw, host_root)
            if verified['status'] != 'verified' or verified['payload'] != doc:
                raise ValueError('Review evidence already belongs to different or unverifiable input')
        else:
            envelope = {'payload': doc, 'witness': witness.sign('w2-primary-review', session, _canonical(doc), host_root)}
            raw = _canonical(envelope) + b'\n'
            _publish_exact(file, raw)
        _after_stage('evidence')
        digest = sha256(raw).hexdigest()
        # Older releases used random tokens. A fully recorded identical review
        # remains idempotent and keeps that original token on retry.
        with supervisor.database() as db:
            prior_tokens = [row['run'] for row in db.execute(
                "SELECT run FROM events WHERE target=? AND actor='coordinator' "
                "AND step='w2-acceptance-review' AND outcome='passed' AND revision=? "
                "AND evidence=? AND session=? ORDER BY seq DESC LIMIT 128",
                (target, subject['commit'], digest, supervisor._session(session))).fetchall()]
        for previous in prior_tokens:
            if not isinstance(previous, str) or not re.fullmatch(r'[0-9a-f]{32}', previous):
                continue
            # The DB event and verified journal bytes identify the legacy
            # record. Restore its missing local copy without replacing one.
            _publish_exact(folder / (previous + '.json'), raw)
            return {'status': 'recorded', 'review': previous, 'evidence': evidence, 'sha256': digest}
        token = digest[:32]
        path = folder / (token + '.json')
        _publish_exact(path, raw)
        _after_stage('host-file')
        with supervisor.database() as db:
            prior = db.execute("SELECT 1 FROM events WHERE target=? AND actor='coordinator' "
                "AND step='w2-acceptance-review' AND outcome='passed' AND revision=? "
                "AND evidence=? AND run=? AND session=? LIMIT 1",
                (target, subject['commit'], digest, token, supervisor._session(session))).fetchone()
            if not prior:
                supervisor._record(db, target, 'coordinator', 'w2-acceptance-review', 'passed', subject['commit'],
                                   digest, token, session_id=session)
        _after_stage('event')
        return {'status': 'recorded', 'review': token, 'evidence': evidence, 'sha256': digest}


def require(local, target, session, subject, *, journal, host_root):
    with supervisor.database() as db:
        rows = db.execute("SELECT evidence,run FROM events WHERE target=? AND session=? "
                          "AND step='w2-acceptance-review' AND outcome='passed' AND revision=? ORDER BY seq DESC",
                          (target, supervisor._session(session), subject['commit'])).fetchall()
    for row in rows:
        token = row['run']
        if not isinstance(token, str) or len(token) != 32 or any(c not in '0123456789abcdef' for c in token):
            continue
        path = _folder(local) / (token + '.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            continue
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != row['evidence']:
            continue
        try:
            verified = verify_portable(raw, host_root)
        except (ValueError, UnicodeDecodeError):
            continue
        doc = verified['payload']
        if verified['status'] != 'verified' or doc['sessionId'] != session or doc['subject'] != subject:
            continue
        evidence_path = Path(journal) / doc['evidence']
        if (evidence_path.is_symlink() or not evidence_path.is_file()
                or evidence_path.resolve() != evidence_path or evidence_path.read_bytes() != raw):
            continue
        return {'review': token, 'sha256': row['evidence'], 'evidence': doc['evidence']}
    raise ValueError('The primary model must record its assessment of these exact acceptance criteria and procedure')

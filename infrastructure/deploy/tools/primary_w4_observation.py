"""Host-held observations for historical primary W4 replay, never edit authority.

The HMAC authenticates what this same-account host checked at issuance. It is
not a user signature or proof of semantic consent. Lost anchors make only the
corresponding historical observation unverifiable; new sessions get their own.
"""
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import secrets

import assignment_source
import cycle_supervisor as supervisor
import experimental_chat_history as history
from save_lock import SaveLock
from storage_io import atomic_write


def _bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf8')


def _root(root=None):
    path = Path(root if root is not None else supervisor.host_state()) / 'primary-w4-observations'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The host observation directory is indirect')
    path.mkdir(parents=True, exist_ok=True)
    return path


def _session_dir(root, session):
    if not assignment_source._bounded(session, assignment_source.THREAD):
        raise ValueError('Use the exact trusted session identity')
    path = root / sha256(session.encode('utf8')).hexdigest()
    if path.resolve() != path or path.is_symlink():
        raise ValueError('The host session observation directory is indirect')
    path.mkdir(exist_ok=True)
    return path


def _key(directory):
    pointer = directory / 'current-key.json'
    lock = SaveLock(directory / 'anchor.lock', report=False)
    lock.WAIT_SEC = 3
    with lock:
        if pointer.exists():
            if pointer.is_symlink() or not pointer.is_file() or pointer.stat().st_size > 4096:
                raise ValueError('The host observation key pointer is invalid')
            current = json.loads(pointer.read_bytes())
            key_id = current.get('keyId') if isinstance(current, dict) else None
            if not assignment_source._bounded(key_id, assignment_source.HASH):
                raise ValueError('The host observation key identity is invalid')
            key_path = directory / (key_id + '.key')
            if key_path.is_symlink():
                raise ValueError('The host observation key is indirect')
            if key_path.is_file():
                secret = key_path.read_bytes()
                if len(secret) != 32 or sha256(secret).hexdigest() != key_id:
                    raise ValueError('The host observation key changed')
                return key_id, secret
            # Missing secret: retain old evidence as unverifiable, rotate only
            # this session's future observations; never affect other chats.
        secret = secrets.token_bytes(32)
        key_id = sha256(secret).hexdigest()
        path = directory / (key_id + '.key')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(secret); stream.flush(); os.fsync(stream.fileno())
        atomic_write(pointer, json.dumps({'version': 1, 'keyId': key_id}, sort_keys=True) + '\n')
        return key_id, secret


def attest(repo, project, receipt, raw, item, source, *, root=None, sessions=None):
    """Verify direct local source and snapshot before recording a host observation."""
    evidence = receipt['inputs']['primaryModel']
    session = item['session']
    if source['thread'] != session or item['quote'] != source['quote']:
        raise ValueError('The observed source does not belong to this session')
    sessions = Path(sessions) if sessions is not None else Path.home() / '.codex/sessions'
    direct = history.find_direct_quote(sessions, session, item['quote'])
    if direct != source:
        raise ValueError('The observed direct user message changed')
    plan_binding = evidence['authorityEvidence']['binding']
    assignment_source.verify(plan_binding, sessions, thread=source['thread'], message=source['message'],
        quote=source['quote'], session=session, project=project, product=item['product'], checkout=item['checkout'],
        plan_sha256=receipt['planSha256'], product_commit=receipt['productCommit'])
    task_binding = assignment_source.bind_task(sessions, thread=source['thread'], message=source['message'],
        quote=source['quote'], session=session, project=project, product=item['product'], checkout=item['checkout'],
        task_id=item['planId'], task_text=item['task'], product_commit=receipt['productCommit'])
    if task_binding != evidence['task']['binding'] or task_binding != item['binding']:
        raise ValueError('The observed task binding changed')
    if (history.snapshot(sessions, session) != evidence['userHistory']
            or history.prompt_generation(repo, project, session) != evidence['promptGeneration']):
        raise ValueError('The user history changed before recording the host observation')
    directory = _session_dir(_root(root), session)
    key_id, secret = _key(directory)
    body = {'version': 1, 'project': project, 'receiptSha256': sha256(raw).hexdigest(),
            'session': session, 'product': item['product'], 'checkout': item['checkout'],
            'planId': item['planId'], 'source': source, 'task': item['task'],
            'userHistory': evidence['userHistory'], 'promptGeneration': evidence['promptGeneration'],
            'ownerCommit': evidence['authorityEvidence']['ownerBaseline']['commit'], 'keyId': key_id}
    document = {**body, 'mac': hmac.new(secret, _bytes(body), sha256).hexdigest()}
    path = directory / (body['receiptSha256'] + '.json')
    if path.exists():
        if path.is_symlink() or json.loads(path.read_bytes()) != document:
            raise ValueError('The existing host observation differs')
    else:
        atomic_write(path, json.dumps(document, ensure_ascii=False, sort_keys=True) + '\n')
    if (history.snapshot(sessions, session) != evidence['userHistory']
            or history.prompt_generation(repo, project, session) != evidence['promptGeneration']):
        raise ValueError('The user history changed while recording the host observation')
    return {'status': 'host-observed', 'receiptSha256': body['receiptSha256'], 'keyId': key_id}


def verify(project, receipt, raw, *, root=None):
    """Verify a prior host observation without treating it as live edit permission."""
    try:
        evidence = receipt['inputs']['primaryModel']
        consumer = evidence['task']['binding']['consumer']
        session = consumer['session']
        digest = sha256(raw).hexdigest()
        directory = _session_dir(_root(root), session)
        path = directory / (digest + '.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            return {'status': 'unavailable-observation'}
        document = json.loads(path.read_bytes())
        fields = {'version','project','receiptSha256','session','product','checkout','planId','source','task',
                  'userHistory','promptGeneration','ownerCommit','keyId','mac'}
        if not isinstance(document, dict) or set(document) != fields or document['version'] != 1:
            raise ValueError('The host observation is malformed')
        key_id = document['keyId']
        if not assignment_source._bounded(key_id, assignment_source.HASH):
            raise ValueError('The host observation key identity is invalid')
        key_path = directory / (key_id + '.key')
        if not key_path.exists():
            return {'status': 'unavailable-anchor'}
        if key_path.is_symlink() or not key_path.is_file():
            raise ValueError('The host observation key is indirect')
        secret = key_path.read_bytes()
        body = {k: v for k, v in document.items() if k != 'mac'}
        if (len(secret) != 32 or sha256(secret).hexdigest() != key_id or not isinstance(document['mac'], str)
                or not hmac.compare_digest(hmac.new(secret, _bytes(body), sha256).hexdigest(), document['mac'])):
            raise ValueError('The host observation authentication failed')
        source = document['source']
        if (document['project'] != project or document['receiptSha256'] != digest
                or document['session'] != session or document['product'] != receipt['product']
                or document['checkout'] != consumer['checkout'] or document['planId'] != receipt['id']
                or document['userHistory'] != evidence['userHistory']
                or document['promptGeneration'] != evidence['promptGeneration']
                or document['ownerCommit'] != evidence['authorityEvidence']['ownerBaseline']['commit']
                or not isinstance(source, dict) or source.keys() != {'thread','message','quote'}
                or source['thread'] != session or not isinstance(source['quote'], str)
                or sha256(source['quote'].encode('utf8')).hexdigest() != evidence['task']['binding']['source']['quoteSha256']):
            raise ValueError('The host observation does not match the W4 receipt')
        return {'status': 'verified-host-observation', 'source': source, 'task': document['task'],
                'session': session, 'keyId': key_id}
    except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError('The host observation is invalid') from error

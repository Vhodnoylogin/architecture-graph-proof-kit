"""Disabled, same-user Windows backup of one existing W4 v1 observation.

DPAPI does not make this portable to another machine or protect from another
process running as the same account. The original v1 HMAC is retained; it is
not a user signature or proof of task semantics.
"""
import base64
import ctypes
from ctypes import wintypes
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import secrets

import assignment_source
import primary_w4_observation as observation
from save_lock import SaveLock


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(raw, entropy, *, decrypt):
    if os.name != 'nt':
        raise RuntimeError('This fixture backup requires Windows user DPAPI')
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.restype = wintypes.BOOL
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    src_buffer, entropy_buffer = ctypes.create_string_buffer(raw), ctypes.create_string_buffer(entropy)
    src = _Blob(len(raw), ctypes.cast(src_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    extra = _Blob(len(entropy), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    out = _Blob()
    if not function(ctypes.byref(src), None, ctypes.byref(extra), None, None, 1, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), 'Primary W4 witness backup protection unavailable')
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel.LocalFree(out.pbData)


def _entropy(session, receipt_sha):
    return sha256(b'AGPK-W4-V1-OBSERVATION-BACKUP\0' + session.encode('utf8') + b'\0'
                  + receipt_sha.encode('ascii')).digest()


def _publish(path, data):
    tmp = path.parent/('.w4backup-' + secrets.token_hex(8) + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != data:
                raise ValueError('The existing witness file differs')
    finally:
        tmp.unlink(missing_ok=True)


def _unpack(source, session, digest):
    if source.is_symlink() or not source.is_file() or source.resolve() != source or source.stat().st_size > 1_000_000:
        raise ValueError('The encrypted observation backup is unavailable or redirected')
    envelope = json.loads(source.read_bytes())
    if (not isinstance(envelope, dict) or set(envelope) != {'version', 'kind', 'ciphertext'}
            or type(envelope['version']) is not int or envelope['version'] != 1
            or envelope['kind'] != 'w4-v1-dpapi-user'):
        raise ValueError('The encrypted observation backup is malformed')
    encrypted = base64.b64decode(envelope['ciphertext'], validate=True)
    data = json.loads(_crypt(encrypted, _entropy(session, digest), decrypt=True))
    if not isinstance(data, dict) or set(data) != {'version','session','receiptSha256','observation','key'}:
        raise ValueError('The decrypted observation backup is malformed')
    if data['version'] != 1 or data['session'] != session or data['receiptSha256'] != digest:
        raise ValueError('The encrypted observation belongs to another session or receipt')
    return data


def create(project, receipt, raw, destination, *, root=None):
    """Back up the exact observation and key already verified by v1."""
    if not isinstance(raw, bytes) or len(raw) > 8_000_000 or json.loads(raw) != receipt:
        raise ValueError('The receipt bytes do not match their parsed content')
    session = receipt['inputs']['primaryModel']['task']['binding']['consumer']['session']
    digest = sha256(raw).hexdigest()
    directory = observation._session_dir(observation._root(root), session)
    destination = Path(destination)
    host = observation._root(root).parent
    if (not destination.is_absolute() or destination.parent.resolve() != destination.parent
            or not destination.parent.is_relative_to(host) or destination.is_symlink()):
        raise ValueError('The encrypted backup must be in the direct host-managed area')
    lock = SaveLock(directory/'anchor.lock', report=False); lock.WAIT_SEC = 3
    with lock:
        verified = observation.verify(project, receipt, raw, root=root)
        if verified['status'] != 'verified-host-observation':
            raise ValueError('The exact W4 host observation or anchor is unavailable')
        key_id = verified['keyId']; key_path = directory/(key_id+'.key'); doc_path = directory/(digest+'.json')
        if (key_path.is_symlink() or doc_path.is_symlink() or not key_path.is_file()
                or not doc_path.is_file() or doc_path.stat().st_size > 65536):
            raise ValueError('The verified W4 observation files are unavailable')
        secret, document = key_path.read_bytes(), doc_path.read_bytes()
        payload = {'version': 1, 'session': session, 'receiptSha256': digest,
                   'observation': base64.b64encode(document).decode('ascii'), 'key': secret.hex()}
        _, _, checked_key = _validate(project, receipt, raw, payload)
        if checked_key != key_id:
            raise ValueError('The observation changed while preparing the backup')
        if destination.exists():
            if _unpack(destination, session, digest) != payload:
                raise ValueError('The existing observation backup differs')
            return {'status': 'already-backed-up', 'receiptSha256': digest, 'keyId': key_id}
        raw_payload = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf8')
        encrypted = _crypt(raw_payload, _entropy(session, digest), decrypt=False)
        envelope = {'version': 1, 'kind': 'w4-v1-dpapi-user',
                    'ciphertext': base64.b64encode(encrypted).decode('ascii')}
        _publish(destination, (json.dumps(envelope, sort_keys=True)+'\n').encode('ascii'))
        return {'status': 'backed-up', 'receiptSha256': digest, 'keyId': key_id}


def _validate(project, receipt, raw, data):
    if not isinstance(raw, bytes) or len(raw) > 8_000_000 or json.loads(raw) != receipt:
        raise ValueError('The receipt bytes do not match their parsed content')
    evidence = receipt['inputs']['primaryModel']; consumer = evidence['task']['binding']['consumer']
    session = consumer['session']; digest = sha256(raw).hexdigest()
    if (not assignment_source._bounded(session, assignment_source.THREAD) or data.get('version') != 1
            or data.get('session') != session or data.get('receiptSha256') != digest):
        raise ValueError('The saved W4 observation identity differs')
    try:
        secret = bytes.fromhex(data['key']); document_raw = base64.b64decode(data['observation'], validate=True)
        if len(document_raw) > 65536:
            raise ValueError('The saved observation is too large')
        document = json.loads(document_raw)
        fields = {'version','project','receiptSha256','session','product','checkout','planId','source','task',
                  'userHistory','promptGeneration','ownerCommit','keyId','mac'}
        if not isinstance(document, dict) or set(document) != fields or document['version'] != 1:
            raise ValueError('The saved W4 observation is malformed')
        key_id = document['keyId']; body = {k: v for k, v in document.items() if k != 'mac'}
        if (not assignment_source._bounded(key_id, assignment_source.HASH) or len(secret) != 32
                or sha256(secret).hexdigest() != key_id or not isinstance(document['mac'], str)
                or not hmac.compare_digest(hmac.new(secret, observation._bytes(body), sha256).hexdigest(), document['mac'])):
            raise ValueError('The saved W4 observation authentication failed')
        source_value = document['source']
        if (document['project'] != project or document['receiptSha256'] != digest
                or document['session'] != session or document['product'] != receipt['product']
                or document['checkout'] != consumer['checkout'] or document['planId'] != receipt['id']
                or document['userHistory'] != evidence['userHistory']
                or document['promptGeneration'] != evidence['promptGeneration']
                or document['ownerCommit'] != evidence['authorityEvidence']['ownerBaseline']['commit']
                or not isinstance(source_value, dict) or source_value.keys() != {'thread','message','quote'}
                or source_value['thread'] != session or not isinstance(source_value['quote'], str)
                or sha256(source_value['quote'].encode('utf8')).hexdigest() != evidence['task']['binding']['source']['quoteSha256']):
            raise ValueError('The saved W4 observation does not match the receipt')
    except (KeyError, TypeError, AttributeError, UnicodeError) as error:
        raise ValueError('The saved W4 observation is invalid') from error
    return secret, document_raw, key_id


def restore(project, receipt, raw, source, *, root=None, _after_stage=lambda _stage: None):
    """Restore the original v1 bytes without changing the current signing key."""
    if not isinstance(raw, bytes) or len(raw) > 8_000_000 or json.loads(raw) != receipt:
        raise ValueError('The receipt bytes do not match their parsed content')
    session = receipt['inputs']['primaryModel']['task']['binding']['consumer']['session']
    if not assignment_source._bounded(session, assignment_source.THREAD):
        raise ValueError('The W4 session identity is invalid')
    digest = sha256(raw).hexdigest()
    data = _unpack(Path(source), session, digest)
    secret, document_raw, key_id = _validate(project, receipt, raw, data)
    directory = observation._session_dir(observation._root(root), session)
    key_path, doc_path = directory/(key_id+'.key'), directory/(digest+'.json')
    lock = SaveLock(directory/'anchor.lock', report=False); lock.WAIT_SEC = 3
    with lock:
        for path, expected in ((key_path, secret), (doc_path, document_raw)):
            if path.is_symlink() or (path.exists() and (not path.is_file() or path.read_bytes() != expected)):
                raise ValueError('An existing W4 witness file differs; preserve it')
        _publish(key_path, secret); _after_stage('key')
        _publish(doc_path, document_raw); _after_stage('observation')
    verified = observation.verify(project, receipt, raw, root=root)
    if verified['status'] != 'verified-host-observation' or verified['keyId'] != key_id:
        raise ValueError('The restored W4 witness did not verify')
    return {'status': 'restored-v1-observation', 'receiptSha256': digest, 'keyId': key_id}

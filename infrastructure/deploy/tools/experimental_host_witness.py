"""Disabled shared W2/W4 witness primitive; neither authority nor portable backup.

The caller checks the meaning and identity of its own payload. HMAC authenticates
only a previously recorded claim on a host with the same trusted session key.
The trust model excludes malicious processes running as the same OS account.
"""
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets

from save_lock import SaveLock
from storage_io import atomic_write


_DOMAIN = re.compile(r'[a-z][a-z0-9-]{0,63}\Z')
_HASH = re.compile(r'[a-f0-9]{64}\Z')


def _directory(root, session, create):
    if not isinstance(session, str) or not session or len(session) > 512 or '\0' in session:
        raise ValueError('Use an exact bounded session identity')
    base = Path(root)
    if not base.is_absolute() or base.resolve() != base or base.is_symlink():
        raise ValueError('Witness root is redirected')
    registry = base / 'host-witness-v2'
    if registry.is_symlink() or (registry.exists() and registry.resolve() != registry):
        raise ValueError('Witness registry is redirected')
    if create:
        registry.mkdir(parents=True, exist_ok=True)
    path = registry / sha256(session.encode('utf-8')).hexdigest()
    if path.is_symlink() or (path.exists() and path.resolve() != path):
        raise ValueError('Witness storage is redirected')
    if create:
        path.mkdir(exist_ok=True)
    if path.is_symlink() or (path.exists() and path.resolve() != path):
        raise ValueError('Witness storage is redirected')
    return path


def _message(domain, session, payload):
    if not isinstance(domain, str) or not _DOMAIN.fullmatch(domain):
        raise ValueError('Invalid witness domain')
    if not isinstance(payload, bytes) or len(payload) > 1048576:
        raise ValueError('Use canonical witness bytes up to 1 MiB')
    identity = sha256(session.encode('utf-8')).hexdigest().encode('ascii')
    return b'AGPK-HOST-WITNESS\x00v2\x00' + domain.encode('ascii') + b'\x00' + identity + b'\x00' + payload


def _native(path):
    if os.name=='nt':
        from workspace_isolation import _extended
        return _extended(path)
    return path


def _read_key(path, key_id):
    path=_native(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 32:
        raise ValueError('Witness key is invalid or redirected')
    key = path.read_bytes()
    if len(key) != 32 or sha256(key).hexdigest() != key_id:
        raise ValueError('Witness key integrity failed')
    return key


def _publish_key(path, key):
    path=_native(path)
    temporary = path.parent / ('.k-' + secrets.token_hex(8) + '.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(key); stream.flush(); os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _signing_key(directory):
    lock = SaveLock(directory / 'anchor.lock', report=False)
    lock.WAIT_SEC = 3
    with lock:
        pointer = directory / 'current-key.json'
        if pointer.exists() or pointer.is_symlink():
            if pointer.is_symlink() or not pointer.is_file() or pointer.stat().st_size > 4096:
                raise ValueError('Witness key pointer is invalid')
            current = json.loads(pointer.read_bytes())
            if (not isinstance(current, dict) or set(current) != {'version', 'keyId'}
                    or type(current['version']) is not int or current['version'] != 1):
                raise ValueError('Witness key pointer is malformed')
            key_id = current['keyId']
            if not isinstance(key_id, str) or not _HASH.fullmatch(key_id):
                raise ValueError('Witness key identity is malformed')
            key_path = _native(directory / (key_id + '.key'))
            if key_path.exists() or key_path.is_symlink():
                return key_id, _read_key(key_path, key_id)
            # A missing key leaves old observations unverifiable, without
            # preventing this session's future independent observations.
        key = secrets.token_bytes(32)
        key_id = sha256(key).hexdigest()
        _publish_key(directory / (key_id + '.key'), key)
        atomic_write(pointer, json.dumps({'version': 1, 'keyId': key_id}, sort_keys=True) + '\n')
        return key_id, key


def sign(domain, session, canonical_payload, host_root):
    directory = _directory(host_root, session, True)
    message = _message(domain, session, canonical_payload)
    key_id, key = _signing_key(directory)
    return {'version': 2, 'keyId': key_id, 'mac': hmac.new(key, message, sha256).hexdigest()}


def verify(domain, session, canonical_payload, envelope, host_root):
    directory = _directory(host_root, session, False)
    message = _message(domain, session, canonical_payload)
    if (not isinstance(envelope, dict) or set(envelope) != {'version', 'keyId', 'mac'}
            or type(envelope['version']) is not int or envelope['version'] != 2
            or not isinstance(envelope['keyId'], str) or not _HASH.fullmatch(envelope['keyId'])
            or not isinstance(envelope['mac'], str) or not _HASH.fullmatch(envelope['mac'])):
        raise ValueError('Witness envelope is malformed')
    key_path = _native(directory / (envelope['keyId'] + '.key'))
    if not key_path.exists() and not key_path.is_symlink():
        return 'unavailable-anchor'
    key = _read_key(key_path, envelope['keyId'])
    expected = hmac.new(key, message, sha256).hexdigest()
    if not hmac.compare_digest(expected, envelope['mac']):
        raise ValueError('Witness authentication failed')
    return 'verified'

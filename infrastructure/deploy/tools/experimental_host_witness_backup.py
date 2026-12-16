"""Disabled same-account Windows backup of v2 witness keys; not journal backup.

Windows DPAPI ties decryption to the current user and usually this machine.
This does not provide a portable cross-host trust anchor or protect against a
malicious process running as this user. Review payloads are backed up separately.
"""
import base64
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets

import experimental_host_witness as witness
from save_lock import SaveLock


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(raw, entropy, *, decrypt):
    if os.name != 'nt':
        raise RuntimeError('This experimental backup requires Windows user DPAPI')
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.restype = wintypes.BOOL
    func.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    source_buffer = ctypes.create_string_buffer(raw)
    entropy_buffer = ctypes.create_string_buffer(entropy)
    source = _Blob(len(raw), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    extra = _Blob(len(entropy), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = _Blob()
    if not func(ctypes.byref(source), None, ctypes.byref(extra), None, None, 1, ctypes.byref(output)):
        raise OSError(ctypes.get_last_error(), 'Witness backup protection unavailable')
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel.LocalFree(output.pbData)


def _entropy(session):
    return sha256(b'AGPK-WITNESS-BACKUP\x00v1\x00' + session.encode('utf-8')).digest()


def create(session, host_root, destination, *, required_key_ids=()):
    directory = witness._directory(host_root, session, False)
    if not directory.is_dir():
        raise ValueError('There are no witness keys for this session')
    destination = Path(destination)
    if (not destination.is_absolute() or destination.parent.resolve() != destination.parent
            or destination.is_symlink() or destination.exists()
            or destination.resolve().is_relative_to(Path(host_root).resolve())):
        raise ValueError('Use a new backup file outside the host witness store')
    lock = SaveLock(directory / 'anchor.lock', report=False); lock.WAIT_SEC = 3
    with lock:
        paths = sorted(witness._native(directory).glob('*.key'))
        if not paths or len(paths) > 256:
            raise ValueError('Witness key inventory is empty or too large')
        keys = {p.stem: witness._read_key(p, p.stem).hex() for p in paths if witness._HASH.fullmatch(p.stem)}
        if len(keys) != len(paths):
            raise ValueError('Witness key inventory has an invalid name')
        if (not isinstance(required_key_ids, (list, tuple, set))
                or any(not isinstance(value, str) or not witness._HASH.fullmatch(value) for value in required_key_ids)
                or not set(required_key_ids).issubset(keys)):
            raise ValueError('The backup does not contain every required witness key')
        plain = json.dumps({'version': 1, 'sessionHash': sha256(session.encode()).hexdigest(), 'keys': keys},
                           sort_keys=True, separators=(',', ':')).encode()
        encrypted = _crypt(plain, _entropy(session), decrypt=False)
    envelope = json.dumps({'version': 1, 'kind': 'windows-dpapi-user',
                           'ciphertext': base64.b64encode(encrypted).decode()}, sort_keys=True).encode() + b'\n'
    temporary = destination.parent / ('.backup-' + secrets.token_hex(8) + '.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(envelope); stream.flush(); os.fsync(stream.fileno())
        os.link(witness._native(temporary), witness._native(destination))
    finally:
        temporary.unlink(missing_ok=True)
    return {'status': 'created', 'sha256': sha256(envelope).hexdigest(), 'keyCount': len(keys),
            'keyIds': sorted(keys), 'coverage': 'snapshot-at-inventory'}


def restore(session, host_root, source):
    directory = witness._directory(host_root, session, True)
    source = Path(source)
    if (not source.is_absolute() or source.is_symlink() or not source.is_file()
            or source.resolve() != source or source.stat().st_size > 1048576):
        raise ValueError('Use one bounded regular witness backup file')
    envelope = json.loads(source.read_bytes())
    if (not isinstance(envelope, dict) or set(envelope) != {'version', 'kind', 'ciphertext'}
            or type(envelope['version']) is not int or envelope['version'] != 1 or envelope['kind'] != 'windows-dpapi-user'):
        raise ValueError('Invalid witness backup envelope')
    encrypted = base64.b64decode(envelope['ciphertext'], validate=True)
    plain = _crypt(encrypted, _entropy(session), decrypt=True)
    document = json.loads(plain)
    if (not isinstance(document, dict) or set(document) != {'version', 'sessionHash', 'keys'}
            or type(document['version']) is not int or document['version'] != 1
            or document['sessionHash'] != sha256(session.encode()).hexdigest()
            or not isinstance(document['keys'], dict) or not 1 <= len(document['keys']) <= 256):
        raise ValueError('The witness backup belongs to another session or is malformed')
    keys = {}
    for key_id, encoded in document['keys'].items():
        if not isinstance(key_id, str) or not witness._HASH.fullmatch(key_id) or not isinstance(encoded, str):
            raise ValueError('The witness backup key identity is malformed')
        try:
            key = bytes.fromhex(encoded)
        except ValueError as error:
            raise ValueError('The witness backup key is malformed') from error
        if len(key) != 32 or sha256(key).hexdigest() != key_id:
            raise ValueError('The witness backup key integrity failed')
        keys[key_id] = key
    lock = SaveLock(directory / 'anchor.lock', report=False); lock.WAIT_SEC = 3
    with lock:
        # Preflight every existing key before adding any. Restoring is monotone
        # and a crash can be retried; no active pointer or old key is replaced.
        for key_id, key in keys.items():
            path = witness._native(directory / (key_id + '.key'))
            if path.exists() or path.is_symlink():
                if witness._read_key(path, key_id) != key:
                    raise ValueError('Existing witness key differs')
        for key_id, key in keys.items():
            path = witness._native(directory / (key_id + '.key'))
            if not path.exists():
                witness._publish_key(path, key)
    return {'status': 'restored', 'keyCount': len(keys)}

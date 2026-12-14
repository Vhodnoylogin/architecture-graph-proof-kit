"""Read the ordered, identity-checked segments of one local Codex thread."""
from collections import OrderedDict
import ctypes
from ctypes.util import find_library
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat


UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
MAX_LINE_BYTES = 64 * 1024 * 1024


def _segments(root, thread):
    if not re.fullmatch(UUID, thread):
        raise ValueError('Use the exact Codex source thread identifier')
    root = Path(root).absolute()
    if not root.is_dir() or root.resolve() != root:
        raise ValueError('The trusted Codex sessions directory must not contain links')
    segment_pattern = re.compile(r'rollout-.+-' + thread + r'(?:_(' + UUID + r'))?\.jsonl(?:\.zst)?')
    parts = []
    ids = set()
    for path in sorted(root.glob('????/??/??/rollout-*-' + thread + '*')):
        match = segment_pattern.fullmatch(path.name)
        if not match:
            continue
        part = match[1]
        if part in ids or (part is None and parts):
            raise ValueError('The exact source session is ambiguous')
        if path.resolve() != path or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('The source session must be a regular direct file')
        ids.add(part)
        parts.append(path)
    if not parts or None not in ids:
        raise ValueError('The exact source session is unavailable or ambiguous')
    return parts


class _Buffer(ctypes.Structure):
    _fields_ = [('data', ctypes.c_void_p), ('size', ctypes.c_size_t), ('pos', ctypes.c_size_t)]


@lru_cache(maxsize=1)
def _zstd():
    # Python 3.12 has no zstd reader. Git for Windows ships libzstd beside
    # its own binaries. Do not look for a DLL in a product or journal.
    if os.name == 'nt':
        location = Path(os.environ['ProgramFiles']) / 'Git/mingw64/bin/libzstd.dll'
    else:
        location = find_library('zstd')
    if not location:
        raise ValueError('Reading archived Codex history requires libzstd')
    try:
        lib = ctypes.CDLL(str(location))
    except OSError as error:
        raise ValueError('Reading archived Codex history requires libzstd') from error
    pointer, size = ctypes.c_void_p, ctypes.c_size_t
    for name, result, args in (
        ('ZSTD_createDStream', pointer, []), ('ZSTD_initDStream', size, [pointer]),
        ('ZSTD_freeDStream', size, [pointer]), ('ZSTD_isError', ctypes.c_uint, [size]),
        ('ZSTD_DCtx_setMaxWindowSize', size, [pointer, size]),
        ('ZSTD_decompressStream', size, [pointer, ctypes.POINTER(_Buffer), ctypes.POINTER(_Buffer)]),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, args
    return lib


def _decoded_chunks(stream, size, compressed):
    if not compressed:
        remaining = size
        while remaining:
            data = stream.read(min(1024 * 1024, remaining))
            if not data:
                raise ValueError('The source session was truncated while reading')
            remaining -= len(data)
            yield data
        return
    lib = _zstd()
    decoder = lib.ZSTD_createDStream()
    if not decoder:
        raise ValueError('The archived Codex history decoder is unavailable')
    try:
        if (lib.ZSTD_isError(lib.ZSTD_initDStream(decoder))
                or lib.ZSTD_isError(lib.ZSTD_DCtx_setMaxWindowSize(decoder, 128 * 1024 * 1024))):
            raise ValueError('The archived Codex history decoder could not start')
        buffer = ctypes.create_string_buffer(1024 * 1024)
        hint = 1
        for data in _decoded_chunks(stream, size, False):
            incoming = _Buffer(ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p), len(data), 0)
            while True:
                outgoing = _Buffer(ctypes.addressof(buffer), len(buffer), 0)
                hint = lib.ZSTD_decompressStream(decoder, ctypes.byref(outgoing), ctypes.byref(incoming))
                if lib.ZSTD_isError(hint):
                    raise ValueError('The archived Codex history contains an invalid frame')
                if outgoing.pos:
                    yield ctypes.string_at(buffer, outgoing.pos)
                if incoming.pos == incoming.size and (outgoing.pos < outgoing.size or hint == 0):
                    break
        if hint != 0:
            raise ValueError('The archived Codex history has an unfinished frame')
    finally:
        lib.ZSTD_freeDStream(decoder)


def _lines(chunks, allow_partial):
    pending = bytearray()
    for chunk in chunks:
        start = 0
        while start < len(chunk):
            newline = chunk.find(b'\n', start)
            end = len(chunk) if newline < 0 else newline + 1
            if len(pending) + end - start > MAX_LINE_BYTES:
                raise ValueError('The current Codex session contains an oversized record')
            if pending or newline < 0:
                pending.extend(chunk[start:end])
                if newline >= 0:
                    yield bytes(pending)
                    pending.clear()
            else:
                yield chunk[start:end]
            start = end
    if pending and not allow_partial:
        raise ValueError('The current Codex session has an unfinished record')


# Rechecks in a hook hash the actual bytes again. Retain only the indices of
# relevant JSON rows, never message text. A changed batch is parsed anew.
_batches = OrderedDict()


def _records(lines):
    batch, length, digest = [], 0, sha256()
    for line in lines:
        batch.append(line)
        digest.update(line)
        length += len(line)
        if length >= 4 * 1024 * 1024:
            yield from _batch_records(batch, digest.digest())
            batch, length, digest = [], 0, sha256()
    if batch:
        yield from _batch_records(batch, digest.digest())


def _batch_records(batch, key):
    cached = _batches.get(key)
    if cached is not None:
        for index in cached:
            yield json.loads(batch[index])
        return
    found = []
    for index, raw in enumerate(batch):
        row = json.loads(raw)
        if not isinstance(row, dict) or not isinstance(row.get('payload'), dict):
            continue
        value = row['payload']
        if row.get('type') == 'session_meta' or (row.get('type') == 'response_item' and
                (value.get('role') == 'user' or str(value.get('id', '')).startswith('msg_'))):
            found.append(index)
            yield row
    _batches[key] = tuple(found)
    if len(_batches) > 4096:
        _batches.popitem(last=False)


def responses(root, thread, *, allow_partial=False):
    """Yield response items, verifying every segment before a completed traversal."""
    paths = _segments(root, thread)
    observed = []
    for path in paths:
        archived = path.suffix == '.zst'
        with path.open('rb') as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise ValueError('The source session must be a regular direct file')
            chunks = _decoded_chunks(stream, opened.st_size, archived)
            meta_count = 0
            for row in _records(_lines(chunks, allow_partial and not archived and path == paths[-1])):
                value = row['payload']
                if row['type'] == 'session_meta':
                    meta_count += 1
                    if value.get('id') != thread or value.get('session_id') != thread:
                        raise ValueError('The Codex session identity differs')
                else:
                    yield value
            if meta_count != 1:
                raise ValueError('The Codex session identity differs')
            observed.append((path, opened))
    if paths != _segments(root, thread):
        raise ValueError('The Codex session segments changed while reading')
    for path, opened in observed:
        current = path.stat()
        appendable = path == paths[-1] and path.suffix == '.jsonl'
        unchanged = (current.st_size, current.st_mtime_ns) == (opened.st_size, opened.st_mtime_ns)
        if ((current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
                or not (unchanged or appendable and current.st_size > opened.st_size)):
            raise ValueError('The Codex session changed while reading')

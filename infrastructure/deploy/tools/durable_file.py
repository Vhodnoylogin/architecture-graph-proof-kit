"""Durably publish host-local state and verified bytes."""
import os
import tempfile
from pathlib import Path


def flush_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def durable_directory(path):
    """Create missing directory entries and persist each containing directory."""
    if path.is_dir():
        return
    durable_directory(path.parent)
    path.mkdir(exist_ok=True)
    flush_directory(path.parent)


def durable_replace(temp, target):
    """Commit the rename before acknowledging publication."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        move = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
        move.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
        move.restype = wintypes.BOOL
        if not move(str(temp), str(target), 0x1 | 0x8):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(temp, target)
        flush_directory(target.parent)


def durable_bytes(path, raw):
    durable_directory(path.parent)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.pending-', delete=False) as stream:
            temp = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        durable_replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)

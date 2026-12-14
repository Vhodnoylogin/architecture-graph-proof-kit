"""Fixture-only bounded process claims for per-session checkpoint jobs."""
import json
import heapq
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from threading import Thread

from save_lock import SaveLock, pid_alive
from storage_io import atomic_write


def _lock(path):
    # Allow one short retry after SaveLock removes a dead owner's marker.
    lock = SaveLock(path, report=False); lock.WAIT_SEC = .3
    return lock


def recent_directories(base, *, limit, skip=(), predicate=None):
    """Keep only a bounded newest set; never load an entire session history."""
    base = Path(base); heap = []; count = 0
    with os.scandir(base) as stream:
        for entry in stream:
            try:
                if not entry.is_dir(follow_symlinks=False): continue
                directory = base/entry.name
                if any((directory/name).exists() for name in skip): continue
                if predicate is not None and not predicate(directory): continue
                item = (entry.stat(follow_symlinks=False).st_mtime_ns, entry.name)
            except (OSError, ValueError, TypeError):
                continue
            count += 1
            if len(heap) < limit: heapq.heappush(heap, item)
            elif item > heap[0]: heapq.heapreplace(heap, item)
    return [base/name for _, name in sorted(heap, reverse=True)], count


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError('The checkpoint process claim is unavailable or indirect')
    value = json.loads(path.read_bytes())
    if (not isinstance(value, dict) or set(value) != {'version','token','pid','created'}
            or value['version'] != 1 or not isinstance(value['token'], str)
            or not re.fullmatch(r'[a-f0-9]{32}', value['token'])
            or type(value['pid']) is not int or value['pid'] <= 0
            or type(value['created']) not in (int, float)):
        raise ValueError('The checkpoint process claim is invalid')
    return value


def spawn(folder, worker, cwd, env):
    """Start at most one claimed worker, without waiting for its work."""
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir() or folder.resolve() != folder:
        raise ValueError('The checkpoint process directory is indirect')
    claim = folder/'process-claim.json'
    try:
        with _lock(folder/'claim.lock'):
            if claim.exists() or claim.is_symlink():
                try:
                    previous = _read(claim)
                    age = time.time() - previous['created']
                    fresh = 0 <= age < 90 and pid_alive(previous['pid'])
                except (ValueError, OSError, json.JSONDecodeError):
                    fresh = False
                if fresh:
                    return False
                try:
                    with _lock(folder/'process.lock'):
                        if claim.is_symlink() or not claim.is_file():
                            raise ValueError('The checkpoint process claim is indirect or invalid')
                        retired = folder/('retired-claim-' + secrets.token_hex(8) + '.json')
                        os.rename(claim, retired)
                except SystemExit:
                    return False  # A live worker still holds its exact process lock.
            token = secrets.token_hex(16)
            value = {'version': 1, 'token': token, 'pid': os.getpid(), 'created': time.time()}
            atomic_write(claim, json.dumps(value, sort_keys=True)+'\n')
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            try:
                child = subprocess.Popen([sys.executable, str(worker), str(folder), token], cwd=cwd, env=env,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=flags)
            except OSError:
                if _read(claim)['token'] == token: claim.unlink(missing_ok=True)
                raise
            Thread(target=child.wait, daemon=True).start()
            value['pid'] = child.pid
            atomic_write(claim, json.dumps(value, sort_keys=True)+'\n')
            return True
    except SystemExit:
        return False


def run(folder, token, action):
    """Run one claimed action; never release a different process's claim."""
    folder = Path(folder); claim = folder/'process-claim.json'
    if not re.fullmatch(r'[a-f0-9]{32}', token):
        raise ValueError('Invalid checkpoint process token')
    try:
        with _lock(folder/'process.lock'):
            with _lock(folder/'claim.lock'):
                value = _read(claim)
                if value['token'] != token: raise ValueError('The checkpoint process claim changed')
                value['pid'] = os.getpid()
                atomic_write(claim, json.dumps(value, sort_keys=True)+'\n')
            try:
                return action()
            finally:
                with _lock(folder/'claim.lock'):
                    if claim.exists() and not claim.is_symlink() and _read(claim)['token'] == token:
                        claim.unlink()
    except SystemExit:
        return None

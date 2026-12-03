"""Результат сохранения, включая сбой до коммита. Теги: хранилище, журнал"""
import json
import time
from storage_io import atomic_write

SYNC_STATUS = "save-state.json"
LOCAL_STATUS = "save-local-state.json"


def read(local, *, local_only=False):
    filename = LOCAL_STATUS if local_only else SYNC_STATUS
    try:
        return json.loads((local / filename).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update(local, ok, ahead=0, reason="", notes=(), *, local_only=False):
    old = read(local, local_only=local_only)
    state = {"ok": bool(ok), "since": old.get("since") if old.get("ok") is False and not ok else time.time(),
             "ahead": int(ahead or 0), "reason": str(reason)[:500], "notes": old.get("notes", []) + list(notes)}
    filename = LOCAL_STATUS if local_only else SYNC_STATUS
    atomic_write(local / filename, json.dumps(state, ensure_ascii=False))
    return state


def fail(local, reason, *, local_only=False):
    return update(local, False, read(local, local_only=local_only).get("ahead", 0), reason, local_only=local_only)

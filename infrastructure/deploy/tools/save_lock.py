"""Блокировка сохранения ОС: живой хозяин не теряет замок по таймеру. Теги: хранилище, инструменты"""
import json
import os
import threading
import time
from storage_io import atomic_write


def pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = k.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5  # отказ доступа не доказывает смерть процесса
        try:
            code = wintypes.DWORD()
            return not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            k.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


class SaveLock:
    WAIT_SEC = 90

    def __init__(self, path, report=True):
        self.path, self.report, self.file = path, report, None
        self.stop = threading.Event()
        self.heartbeat = None
        self.heartbeat_error = None

    def _claim_marker(self):
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            try:
                text = self.path.read_text(encoding="utf-8")
                parts = text.split()
                pid = int(parts[0]) if len(parts) == 2 and parts[0].isdigit() else int(json.loads(text)["pid"])
            except (ValueError, KeyError, OSError, TypeError):
                # Старый процесс мог только что создать файл и ещё не записать pid.
                if self.path.exists() and time.time() - self.path.stat().st_mtime < 2:
                    raise BlockingIOError("маркер только что создан")
                pid = 0
            if pid_alive(pid):
                raise BlockingIOError("замок удерживает живой процесс")
            self.path.unlink(missing_ok=True)
            raise BlockingIOError("мёртвый маркер снят; повторить захват")
        with os.fdopen(fd, "w", encoding="ascii") as marker:
            marker.write("%d %.6f\n" % (os.getpid(), time.time()))

    def _refresh(self):
        # Прежний save.py понимает pid/time и считает файл старым через 300 с.
        # Обновление маркера сохраняет взаимное исключение с ещё работающей прежней версией.
        while not self.stop.wait(15):
            try:
                atomic_write(self.path, "%d %.6f\n" % (os.getpid(), time.time()))
            except OSError as exc:
                self.heartbeat_error = exc
                return

    def _unlock(self, f):
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.WAIT_SEC
        while True:
            # ОС держит отдельный постоянный файл; совместимый маркер можно убрать при выходе.
            f = open(self.path.with_name(self.path.name + ".kernel"), "a+b")
            acquired = False
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                self._claim_marker()
                self.file = f
                self.stop.clear()
                self.heartbeat = threading.Thread(target=self._refresh, daemon=True)
                self.heartbeat.start()
                return self
            except (OSError, BlockingIOError):
                if acquired:
                    self._unlock(f)
                f.close()
                if time.monotonic() >= deadline:
                    reason = "замок сохранения занят дольше %d с: %s" % (self.WAIT_SEC, self.path)
                    self.on_timeout(reason)
                    raise SystemExit(reason)
                time.sleep(0.1)

    def on_timeout(self, reason):
        pass

    def __exit__(self, *exc):
        if self.file:
            self.stop.set()
            if self.heartbeat:
                self.heartbeat.join()
            try:
                self.path.unlink(missing_ok=True)
            finally:
                self._unlock(self.file)
                self.file.close()
                self.file = None
            if self.heartbeat_error and not exc[0]:
                raise self.heartbeat_error
        # .kernel остаётся: удаление открытого inode позволило бы создать независимый замок.
        return False

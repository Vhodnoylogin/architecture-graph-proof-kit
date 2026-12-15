"""Блокировка сохранения ОС: живой хозяин не теряет замок по таймеру. Теги: хранилище, инструменты"""
import json
import os
import time
import tempfile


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

    def _claim_marker(self):
        # Publish the PID as a single no-replace operation while holding the OS lock.
        # An incomplete legacy marker cannot establish that its owner is dead.
        marker = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=self.path.name+'.',
                                             delete=False, mode='w', encoding='ascii')
        moved = False
        try:
            with marker:
                marker.write("%d %.6f\n" % (os.getpid(), time.time()))
            if os.name == "nt":
                os.rename(marker.name, self.path)
                moved = True
            else:
                os.link(marker.name, self.path)
            return
        except FileExistsError:
            pass
        finally:
            if not moved:
                os.unlink(marker.name)
        try:
            text = self.path.read_text(encoding="utf-8")
            parts = text.split()
            pid = int(parts[0]) if len(parts) == 2 and parts[0].isdigit() else int(json.loads(text)["pid"])
            if not 0 < pid <= 0xffffffff:
                raise ValueError()
        except (ValueError, KeyError, OSError, TypeError) as exc:
            raise BlockingIOError("не удалось проверить владельца маркера") from exc
        if pid_alive(pid):
            raise BlockingIOError("замок удерживает живой процесс")
        self.path.unlink(missing_ok=True)
        raise BlockingIOError("мёртвый маркер снят; повторить захват")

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
                return self
            except OSError as exc:
                if acquired:
                    self._unlock(f)
                f.close()
                if time.monotonic() >= deadline:
                    reason = "замок сохранения занят дольше %d с: %s" % (self.WAIT_SEC, self.path)
                    if acquired:
                        reason += " (" + str(exc) + ")"
                    self.on_timeout(reason)
                    raise SystemExit(reason)
                time.sleep(0.1)

    def on_timeout(self, reason):
        pass

    def __exit__(self, *exc):
        if self.file:
            try:
                self.path.unlink(missing_ok=True)
            finally:
                self._unlock(self.file)
                self.file.close()
                self.file = None
        # .kernel остаётся: удаление открытого inode позволило бы создать независимый замок.
        return False

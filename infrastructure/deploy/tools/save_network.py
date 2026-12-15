"""Сетевые пределы и восстановление связи Git. Теги: хранилище, облако"""
import os
import subprocess
from paths import P

NET = {"fetch", "push", "ls-remote", "pull", "clone"}
NET_STALL, NET_CAP = 25, 120
os.environ.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1000")
os.environ.setdefault("GIT_HTTP_LOW_SPEED_TIME", str(NET_STALL))

def net_down():
    """Only an explicit offline selection applies. Old numeric deadlines are inert."""
    try:
        return (P.local / "net-down").read_text(encoding="utf-8").strip() == "offline"
    except (OSError, UnicodeError):
        return False


def run_net(cmd, cwd, skip=False):
    """Run one bounded transport. No wall-clock retry state survives the command."""
    if skip and net_down():
        return subprocess.CompletedProcess(cmd, 124, "", "fatal: сеть не трогаю по явному выбору offline")
    return run_net_once(cmd, cwd)


def run_net_once(cmd, cwd):
    win = os.name == "nt"
    pr = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace", start_new_session=not win,
                          creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if win else 0)
    try:
        out, err = pr.communicate(timeout=NET_CAP)
        return subprocess.CompletedProcess(cmd, pr.returncode, out, err)
    except subprocess.TimeoutExpired:
        if win:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pr.pid)], capture_output=True)
        else:
            import signal
            os.killpg(pr.pid, signal.SIGKILL)
        pr.communicate()
        return subprocess.CompletedProcess(cmd, 124, "", "fatal: сервер не ответил за %d с" % NET_CAP)

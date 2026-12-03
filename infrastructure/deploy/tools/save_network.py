"""Сетевые пределы и восстановление связи Git. Теги: хранилище, облако"""
import os
import subprocess
import time
from paths import P
from storage_io import atomic_write

NET = {"fetch", "push", "ls-remote", "pull", "clone"}
NET_STALL, NET_CAP = 25, 120
NET_PAUSE = 300
os.environ.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1000")
os.environ.setdefault("GIT_HTTP_LOW_SPEED_TIME", str(NET_STALL))

def net_down():
    """До какого времени сеть считается лежащей (local/net-down), 0 - не лежит."""
    try:
        until = float((P.local / "net-down").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return 0
    return until if until > time.time() else 0


def run_net(cmd, cwd, skip=False):
    """git по сети с пределом NET_CAP; по истечении убивается вся группа (git и его remote-https).
    Сервер молчал - сеть помечается лежащей на NET_PAUSE, и хуки это время в неё не ходят."""
    until = net_down()
    if skip and until:
        return subprocess.CompletedProcess(cmd, 124, "", "fatal: сервер не отвечал - сеть не трогаю до %s"
                                           % time.strftime("%H:%M", time.localtime(until)))
    t0 = time.time()
    r = run_net_once(cmd, cwd)
    mark = P.local / "net-down"
    if r.returncode and time.time() - t0 >= NET_STALL - 2:
        atomic_write(mark, "%d\n" % (time.time() + NET_PAUSE))
    elif not r.returncode and until:
        try:
            mark.unlink()
        except OSError:
            pass
    return r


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

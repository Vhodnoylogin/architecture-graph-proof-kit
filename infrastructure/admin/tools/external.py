"""Запуск внешних программ по переносимым профилям; результат и артефакты остаются в local.

Теги: инструменты, архитектура

    python infrastructure/admin/tools/external.py list
    python infrastructure/admin/tools/external.py check
    python infrastructure/admin/tools/external.py plan audio-normalize --param input=recording.mp3 --param output=local/audio.wav
    python infrastructure/admin/tools/external.py run audio-normalize --param input=recording.mp3 --param output=local/audio.wav

Профили: общий external-profiles.json плюс projects/<id>/tools/external-profiles.json.
Пути программ: local/external.json {"executables": {"ffmpeg": "..."}}; иначе PATH.
Это конечные вызовы программ, не сервис наблюдения. Поток обрабатывается ограниченными порциями.
Команда передаётся списком аргументов без оболочки. plan ничего не запускает и не создаёт.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import tempfile
import hashlib
import string
import subprocess
import sys
import time
import uuid
from pathlib import Path

from paths import P
sys.path.insert(0, str(P.deploy_tools))
from resource_manager import Resources, acquire, run as managed_run
from storage_io import atomic_write
from timestamps import now


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


def profiles():
    result = {}
    for path in (Path(__file__).with_name("external-profiles.json"), P.tools / "external-profiles.json"):
        doc = read(path)
        if doc and doc.get("version") != 1:
            raise ValueError("неподдерживаемая версия профилей: " + str(path))
        result.update(doc.get("profiles", {}))
    from extensions import enabled
    extra = enabled(P.repo_project, P.local, "tool-profile")
    if set(extra) & set(result):
        raise ValueError("расширение не подменяет существующий профиль")
    result.update(extra)
    return result


def executable(name, machine=None):
    machine = machine if machine is not None else read(P.local / "external.json")
    value = machine.get("executables", {}).get(name, sys.executable if name == "python" else name)
    return shutil.which(value)


def check(profile):
    exe = executable(profile["executable"])
    if not exe:
        return False, "программа не установлена"
    module = profile.get("requiresModule")
    if module:
        probe = managed_run("external-probe", [exe, "-c", "import importlib.util,sys;sys.exit(0 if importlib.util.find_spec(sys.argv[1]) else 1)", module],
                               capture_output=True, timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if probe.returncode:
            return False, "нужен модуль " + module + "; Python: " + exe
    return True, exe


def prepare(profile, params, root, machine=None):
    exe = executable(profile["executable"], machine)
    if not exe:
        raise ValueError("программа не найдена: " + profile["executable"])
    argv = profile.get("argv", [])
    if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
        raise ValueError("argv — список строк")
    needed = {name for arg in argv for _, name, _, _ in string.Formatter().parse(arg) if name}
    # Некоторые CLI выводят файл с суффиксом (whisper -of PREFIX -> PREFIX.json).
    # Проверяем также явно объявленные артефакты, даже если их путь не подставляется в argv.
    needed.update(profile.get("inputs", []) + profile.get("outputs", []))
    if needed - params.keys():
        raise ValueError("нужны параметры: " + ", ".join(sorted(needed - params.keys())))
    if params.keys() - needed:
        raise ValueError("неизвестные параметры: " + ", ".join(sorted(params.keys() - needed)))
    values = dict(params)
    for name in profile.get("inputs", []) + profile.get("outputs", []):
        path = Path(values[name])
        values[name] = str((root / path).resolve() if not path.is_absolute() else path.resolve())
        if name in profile.get("inputs", []) and not Path(values[name]).is_file():
            raise ValueError("нет входного файла: " + values[name])
    timeout = float(profile.get("timeout", 120))
    if not 0 < timeout <= 3600:
        raise ValueError("предел запуска: от 0 до 3600 секунд")
    return [exe] + [arg.format_map(values) for arg in argv], values, timeout


def kill_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def execute(name, profile, params, root, local, machine=None):
    cmd, values, timeout = prepare(profile, params, root, machine)
    folder = local / "external-runs" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    result = {"version": 1, "profile": name, "startedAt": now(), "status": "running",
              "stdout": "stdout.txt", "stderr": "stderr.txt", "artifacts": []}
    atomic_write(folder / "result.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    start = time.monotonic()
    process = None
    try:
        destinations = {key: Path(values[key]) for key in profile.get("outputs", [])}
        staged_params = dict(params)
        for key, destination in destinations.items():
            if destination.exists():
                raise ValueError("результат уже существует; выбери новый путь: " + str(destination))
            staged = folder / "artifacts" / key / destination.name
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged_params[key] = str(staged)
            binding = profile.get("outputBindings", {}).get(key)
            if binding:
                suffix, parameter = binding["suffix"], binding["parameter"]
                if not suffix or not staged.name.endswith(suffix) or parameter not in params:
                    raise ValueError("неверная привязка выходного файла")
                staged_params[parameter] = str(staged)[:-len(suffix)]
        cmd, values, timeout = prepare(profile, staged_params, root, machine)
        resources = Resources(**profile.get("resources", {}))
        with (acquire("external-tool", resources, project_id=P.project_id) as lease,
              open(folder / "stdout.txt", "wb") as out, open(folder / "stderr.txt", "wb") as err):
            result["resourceTicket"] = lease.ticket
            atomic_write(folder / "result.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            process = subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                       shell=False, start_new_session=os.name != "nt",
                                       creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0)
            try:
                lease.record_process(process.pid)
                result["exitCode"] = process.wait(timeout=timeout)
                lease.return_code = process.returncode
                result["status"] = "ok" if process.returncode == 0 else "error"
            except subprocess.TimeoutExpired:
                kill_tree(process)
                process.wait()
                lease.return_code = 124
                result.update(status="timeout", exitCode=124)
            finally:
                if process.poll() is None:
                    kill_tree(process)
                    process.wait()
        for key in profile.get("outputs", []):
            path = Path(values[key])
            if path.is_file():
                result["artifacts"].append({"path": str(path), "bytes": path.stat().st_size,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "publishedPath": str(destinations[key])})
            elif result["status"] == "ok":
                result.update(status="error", exitCode=1, error="программа не создала результат: " + str(path))
        if result["status"] == "ok":
            for artifact in result["artifacts"]:
                target = Path(artifact["publishedPath"])
                if target.exists():
                    raise ValueError("путь результата занят другим запуском")
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
                    temporary.write(Path(artifact["path"]).read_bytes())
                    temporary.flush(); os.fsync(temporary.fileno())
                    name = temporary.name
                try:
                    os.link(name, target)  # publish without overwriting a concurrent writer
                finally:
                    Path(name).unlink(missing_ok=True)
    except BaseException as exc:
        if process is not None:
            kill_tree(process)
            process.wait()
        result.update(status="error", exitCode=1, error=str(exc) or type(exc).__name__)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
    finally:
        result.update(finishedAt=now(), seconds=round(time.monotonic() - start, 3))
        atomic_write(folder / "result.json", json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result, folder


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("list", "check", "plan", "run"))
    ap.add_argument("profile", nargs="?")
    ap.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    args = ap.parse_args()
    try:
        available = profiles()
        if args.action in ("list", "check"):
            missing = False
            for name, profile in sorted(available.items()):
                if args.action == "check":
                    found, detail = check(profile)
                else:
                    detail = executable(profile["executable"]) or "программа не установлена"
                    found = bool(executable(profile["executable"]))
                missing |= not found
                print("%s: %s; %s" % (name, profile.get("summary", ""), detail))
            return int(missing and args.action == "check")
        if args.profile not in available:
            raise ValueError("неизвестный профиль; список: external.py list")
        params = {}
        for item in args.param:
            key, sep, value = item.partition("=")
            if not sep or not key or key in params:
                raise ValueError("параметр один раз, NAME=VALUE: " + item)
            params[key] = value
        profile = available[args.profile]
        if args.action == "plan":
            cmd, _, timeout = prepare(profile, params, P.project)
            print(json.dumps({"argv": cmd, "cwd": str(P.project), "timeout": timeout}, ensure_ascii=False, indent=2))
            return 0
        result, folder = execute(args.profile, profile, params, P.project, P.local)
        print("%s: %s; результат: %s" % (args.profile, result["status"], folder / "result.json"))
        return 0 if result["status"] == "ok" else result["exitCode"] or 1
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print("внешний инструмент: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

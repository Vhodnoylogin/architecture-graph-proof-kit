#!/usr/bin/env python3
"""Автосохранение сессии хуками Claude Code: журнал сессии, коммит, напоминание о цели - без токенов модели.

Теги: хранилище, журнал, токены, инструменты

    хук SessionStart      claude_autosave.py start     цели проекта и состояние ручной синхронизации
    хук UserPromptSubmit  claude_autosave.py prompt    состояние ручной синхронизации и совет /compact
    хук Stop              claude_autosave.py stop      в конце каждого ответа: журнал сессии и локальное сохранение;
                                                цель отстала от работы - напоминание
    руками            claude_autosave.py log [<журнал.jsonl>]   записать журнал сессии сейчас

Беседа Claude Code лежит только на машине, где шла, и в git не идёт. Журнал сессии - история предложений
и действий на них (решение владельца 30.09.2026), projects\\<id>\\sessions\\<ГГММДД>-<сессия>.md: по каждой реплике
владельца - выжимка запроса (цитаты ответа - началом, до 1000 символов), что сделано (файлы, сохранения, решения ledger.py decide) и что сессия
предложила дальше (абзац «Дальше:» ответа); в шапке - цели сессии, машина, время, расход. Ключи вида
sk-..., ghp_..., password=... скрыты. Журнал находит ledger.py search (после знания), а session-open
читает его на другой машине, когда файла цели мало.

Цель сессии - та, которую сессия последней правила или назвала навыку session-open или session-save,
иначе последняя прочитанная. Если цель отстала от работы на goalNudgeMinutes (30), хук напоминает
обновить «Состояние» и «Следующий шаг». Сессия без цели после
заметной работы получает одно напоминание её завести. 0 в local\\paths.json выключает.

Контекст последнего вызова выше contextWarnK тысяч токенов (200) - перед запросом строка модели: в конце
ответа предложить владельцу /compact. Раз на каждые 50k роста, после сжатия - снова с порога; 0 выключает.
Владелец ведёт сессию по смыслу, новая сессия рвёт преемственность, а /compact её держит (П30, 30.09.2026).

Сохраняют конец каждого ответа. Синхронизацию запускают явно через save.py --pull или --push.
PreCompact и SessionEnd оставлены для совместимости со старыми определениями хуков.

Облако - хуки из .claude/settings.json клона с --if-remote; ПК - <корень>\\.claude\\settings.json,
его ставит claude_harness.py. Ошибка хука работе не мешает: код 0 и строка в local\\hooks\\autosave.log.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from paths import P  # noqa: E402
from storage_io import atomic_write
import save_state as saved_state

DEFAULTS = {"goalNudgeMinutes": 30, "contextWarnK": 200}
EDITS = ("Edit", "Write", "NotebookEdit", "MultiEdit")
GOAL_RE = re.compile(r"goals[/\\]+([a-z0-9][a-z0-9._-]*)[/\\]+goal\.md")
# сообщение save.py и решение ledger.py decide - в двойных или одинарных кавычках, после ключей
SAVE_RE = re.compile(r"save\.py[\"']?(?:\s+--[\w-]+)*\s+([\"'])(.+?)\1")
DECIDE_RE = re.compile(r"ledger\.py[\"']?\s+decide\s+\S+\s+([\"'])(.+?)\1")
NEXT_RE = re.compile(r"(?m)^[-*>•_ ]*Дальше[*_ ]*:[*_ ]*(.+(?:\n.+)*)")
QUOTE_RE = re.compile(r"\"([^\"\n]{30,})\"|«([^»\n]{30,})»")
SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "«ключ скрыт»"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}"
                r"|xox[abprs]-[A-Za-z0-9-]{10,})"), "«ключ скрыт»"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)(\s*[:=]\s*)(\S+)"), r"\1\2«скрыто»"),
)


def config() -> dict:
    try:
        cfg = json.loads((P.local / "paths.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        cfg = {}
    return {k: cfg.get(k, v) for k, v in DEFAULTS.items()}


def note(msg: str) -> None:
    try:
        (P.local / "hooks").mkdir(parents=True, exist_ok=True)
        with open(P.local / "hooks" / "autosave.log", "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%d.%m %H:%M"), msg))
    except OSError:
        pass


class State(dict):
    """Что хук помнит о сессии между вызовами: local\\hooks\\<сессия>.json."""

    def __init__(self, sid: str):
        self.path = P.local / "hooks" / ("%s.json" % sid[:8])
        try:
            super().__init__(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            super().__init__()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(self))


def epoch(ts: str) -> float:
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def local(t: float, fmt: str = "%d.%m.%Y %H:%M") -> str:
    return datetime.fromtimestamp(t).strftime(fmt) if t else "?"


def short(p: str) -> str:
    """Путь от репозитория: так его пишут в журнале и в картах."""
    p = p.replace("\\", "/")
    for mark in ("/%s/" % P.repo.name, "/wt-ai-project-meta/", "/ai-project-meta/"):
        if mark in p:
            return p.split(mark, 1)[1]
    return "/".join(p.split("/")[-2:])


def user_text(c):
    """Текст реплики владельца; None - не реплика: результат инструмента или служебное."""
    if isinstance(c, str):
        parts = [c]
    elif isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return None
        parts = [b.get("text", "") if b.get("type") == "text" else "[картинка]" if b.get("type") == "image" else ""
                 for b in c if isinstance(b, dict)]
    else:
        return None
    text = re.sub(r"<(system-reminder|task-notification)>.*?</\1>", "", "\n".join(parts), flags=re.S)
    if text.lstrip().startswith("[SYSTEM NOTIFICATION"):        # события фоновых задач - не реплика
        return None
    cmd = re.search(r"<command-name>(.*?)</command-name>", text)
    if cmd:
        arg = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        return ("команда %s %s" % (cmd.group(1), arg.group(1) if arg else "")).strip()
    return re.sub(r"<(local-command-\w+)>.*?</\1>", "", text, flags=re.S).strip() or None


def parse(path: Path) -> dict:
    """Журнал Claude Code (.jsonl) -> реплики, цели, правки и расход сессии."""
    turns, strong, weak, edits, calls = [], [], [], [], {}
    cur, cost, first, last, compacted = None, 0.0, 0.0, 0.0, 0
    with path.open(encoding="utf-8", errors="replace") as transcript:
        for line in transcript:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = e.get("type")
            if t == "cost-state":
                cost = max(cost, float(e.get("totalCostUSD") or 0))
            elif t == "system" and e.get("subtype") == "compact_boundary":
                compacted += 1
            if t not in ("user", "assistant") or e.get("isSidechain"):
                continue
            at = epoch(e.get("timestamp", ""))
            first, last = first or at, at or last
            m = e.get("message") or {}
            c = m.get("content")
            if t == "user":
                text = None if e.get("isMeta") or e.get("isCompactSummary") else user_text(c)
                if text and text.startswith("[Request interrupted by user"):
                    if cur:
                        cur["notes"].add("прервано владельцем")
                elif text:
                    cur = {"at": at, "user": text, "texts": [], "files": [], "saves": [], "decided": [], "skills": [],
                           "bash": 0, "notes": set()}
                    turns.append(cur)
                continue
            u = m.get("usage") or {}
            if m.get("id") and u:
                calls[m["id"]] = (sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                               "cache_read_input_tokens")), u.get("output_tokens") or 0)
            for b in c if isinstance(c, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and cur is not None and b.get("text", "").strip():
                    cur["texts"].append(b["text"].strip())
                if b.get("type") != "tool_use":
                    continue
                name, inp = b.get("name", ""), b.get("input") or {}
                named = (inp.get("args") or "").split() if inp.get("skill") in ("session-open", "session-save") else []
                for g in named[:1] + GOAL_RE.findall(json.dumps(inp, ensure_ascii=False)):
                    bag = strong if named or name in EDITS else weak
                    if g in bag:
                        bag.remove(g)
                    bag.append(g)
                if name in EDITS:
                    f = short(inp.get("file_path") or inp.get("notebook_path") or "")
                    edits.append((at, f))
                    if cur is not None and f and f not in cur["files"]:
                        cur["files"].append(f)
                elif cur is not None and name == "Bash":
                    cur["bash"] += 1
                    cur["saves"] += [m[1] for m in SAVE_RE.findall(inp.get("command", ""))]
                    cur["decided"] += [m[1] for m in DECIDE_RE.findall(inp.get("command", ""))]
                elif cur is not None and name == "Skill":
                    cur["skills"].append(inp.get("skill", ""))
    # цель - только существующая в проекте: иначе путь из команды (goals/g1/goal.md в опыте) попадал в «Цели»
    real = lambda g: (P.repo_project / "goals" / g / "goal.md").is_file()
    strong, weak = [g for g in strong if real(g)], [g for g in weak if real(g)]
    goals = [g for g in weak if g not in strong] + strong
    return {"turns": turns, "goals": goals, "goal": (strong or weak or [""])[-1], "edits": edits, "calls": calls,
            "cost": cost, "first": first, "last": last, "compacted": compacted}


def machine() -> str:
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        b = subprocess.run(["git", "-C", str(P.repo), "branch", "--show-current"], capture_output=True,
                           text=True, check=False).stdout.strip()
        return "облако, ветка %s" % (b or "?")
    return "ПК %s" % socket.gethostname()


def one_line(text: str, n: int = 240) -> str:
    s = " ".join(text.split())
    return s if len(s) <= n else s[:n - 1] + "…"


def digest(text: str, n: int = 1000) -> str:
    """Выжимка реплики владельца: его слова остаются, цитаты ответа (в кавычках, от 30 символов) - началом в
    4 слова, а если не влезает - в 2 и в «…», вставки - пометкой, строки - через « / »; не длиннее n
    (решение владельца 30.09.2026: 240 мало, целиком не хранить)."""
    text = re.sub(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", "[вставка]", text, flags=re.S)
    for words in (4, 2, 0):
        short = QUOTE_RE.sub(lambda m: "«%s…»" % " ".join((m.group(1) or m.group(2)).split()[:words]), text)
        out = " / ".join(l.strip() for l in short.splitlines() if l.strip())
        if len(" ".join(out.split())) <= n:
            break
    return one_line(out, n)


def proposal(texts: list) -> str:
    """Что сессия предложила дальше: абзац «Дальше: …» в последнем тексте ответа (правило общей карты);
    «дальше» из середины хода - рассуждение, а не предложение."""
    found = NEXT_RE.findall(texts[-1]) if texts else []
    return one_line(found[-1].strip("*_ "), 400) if found else ""


def render(sid: str, d: dict) -> str:
    ins = [v[0] for v in d["calls"].values()]
    lines = ["# Сессия %s: %s" % (sid[:8], d["turns"][0]["user"].splitlines()[0][:80]), "",
             "Теги: сессия",
             "Цели: %s" % (", ".join(d["goals"]) or "нет"),
             "Машина: %s" % machine(),
             "Время: %s — %s (%s)" % (local(d["first"]), local(d["last"]), time.strftime("%z")),
             "Расход: вызовов API %d, пик контекста %dk, выход %dk токенов, $%.2f по учёту Claude Code%s" % (
                 len(ins), max(ins or [0]) // 1000, sum(v[1] for v in d["calls"].values()) // 1000, d["cost"],
                 ", сжатий контекста %d" % d["compacted"] if d["compacted"] else ""),
             "",
             "Пишет хук claude_autosave.py: история предложений и действий на них. По реплике владельца — выжимка запроса,",
             "сделанное и что сессия предложила дальше; текст беседы остаётся на машине, где она шла.", ""]
    for i, t in enumerate(d["turns"], 1):
        lines += ["## %d. %s" % (i, local(t["at"])), "", "- запрос: " + digest(t["user"])]
        acts = []
        if t["files"]:
            more = len(t["files"]) - 12
            acts.append("файлы: " + ", ".join(t["files"][:12]) + (" и ещё %d" % more if more > 0 else ""))
        if t["decided"]:
            acts.append("решено: " + "; ".join("«%s»" % one_line(s, 200) for s in t["decided"]))
        if t["saves"]:
            acts.append("сохранено: " + "; ".join("«%s»" % one_line(s, 200) for s in t["saves"]))
        if t["skills"]:
            acts.append("навыки: " + ", ".join(dict.fromkeys(t["skills"])))
        if t["bash"]:
            acts.append("команд: %d" % t["bash"])
        acts += sorted(t["notes"])
        if acts:
            lines.append("- сделано: " + "; ".join(acts))
        nxt = proposal(t["texts"])
        if nxt:
            lines.append("- предложено: " + nxt)
        lines.append("")
    text = "\n".join(lines)
    for rx, rep in SECRETS:
        text = rx.sub(rep, text)
    return text


def write_log(sid: str, d: dict):
    """projects\\<id>\\sessions\\<ГГММДД>-<сессия>.md; путь или None, если реплик нет."""
    if not d["turns"]:
        return None
    path = P.repo_project / "sessions" / ("%s-%s.md" % (local(d["first"], "%y%m%d"), sid[:8]))
    text = render(sid, d)
    if not path.exists() or path.read_text(encoding="utf-8", errors="replace") != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, text)
    return path


def run_save(message: str) -> tuple:
    cmd = [sys.executable, str(P.deploy_tools / "save.py"), "--auto", "--local-only", message]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run(cmd, cwd=str(P.project), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=170, env=env, check=False)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        saved_state.fail(P.local, str(e), local_only=True)
        return 1, str(e)


def nudge(d: dict, st: State, cfg: dict, now: float) -> str:
    """Строка модели, если цель отстала от работы; пусто - не напоминать."""
    every = float(cfg["goalNudgeMinutes"] or 0) * 60
    if not every or now - st.get("nudged", 0) < every:
        return ""
    gp = P.repo_project / "goals" / d["goal"] / "goal.md" if d["goal"] else None
    if gp and gp.is_file():
        since = gp.stat().st_mtime
        n = sum(1 for at, f in d["edits"] if at > since and not f.endswith("/goal.md"))
        if n < 3 or now - since < every:
            return ""
        st["nudged"] = now
        return ("claude_autosave.py: цель %s не обновлялась %d мин, а правки шли (%d). Обнови в %s «Состояние» и "
                "«Следующий шаг» (навык session-save, шаги 3–4)."
                % (d["goal"], (now - since) // 60, n, short(str(gp))))
    if st.get("nogoal") or len(d["edits"]) < 8:
        return ""
    st["nogoal"] = st["nudged"] = now
    return ("claude_autosave.py: у сессии нет цели, а правки идут (%d). Заведи её навыком session-save — тогда работу "
            "продолжит любая машина. Разовая задача без продолжения — просто закончи ответ." % len(d["edits"]))


def unchecked_msg(st: State) -> str:
    """Новое знание проекта без проверки и источника - модели, один раз на раздел (П34, 30.09.2026)."""
    try:
        r = subprocess.run([sys.executable, str(P.admin_tools / "ledger.py"), "verify", "--unchecked"],
                           cwd=str(P.project), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=30, env=dict(os.environ, PYTHONIOENCODING="utf-8"), check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    told = set(st.get("unchecked", []))
    new = [l.strip() for l in r.stdout.splitlines() if l.strip() and l.strip() not in told]
    if not new:
        return ""
    st["unchecked"] = sorted(told | set(new))[-200:]
    return ("claude_autosave.py: в знании проекта разделы без проверки и без источника:\n  " + "\n  ".join(new[:10])
            + "\nДопиши к фактам «Проверка: `команда` → `ожидание`» (если факт видно командой) или «Источник: "
            "<откуда>, <дата>» (решение владельца, сайт, документ) — навык entity-knowledge.")


def state_lines() -> list:
    """Перед запросом - только если есть что сказать: работа не ушла на сервер (строка на каждом запросе,
    пока не уйдёт) и что слияние решило само (один раз). П26, 30.09.2026."""
    s, lines = saved_state.read(P.local), []
    if s and not s.get("ok", True):
        lines.append("сохранение: не отправлено %d коммит(ов) с %s - %s. Работа есть только на этой машине; "
                     "скажи владельцу, если не пройдёт" % (s.get("ahead", 0), time.strftime("%d.%m %H:%M",
                     time.localtime(s.get("since", 0))), s.get("reason") or "причина в local/hooks/autosave.log"))
    if s.get("notes"):
        lines += s.pop("notes")
        atomic_write(P.local / "save-state.json", json.dumps(s, ensure_ascii=False))
    return lines


def context_k(tp: Path) -> int:
    """Контекст последнего вызова API, тысяч токенов; 0 - после сжатия вызовов ещё не было."""
    with open(tp, "rb") as f:
        f.seek(0, 2)
        f.seek(max(f.tell() - (4 << 20), 0))
        tail = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(tail):
        if '"usage"' not in line and "compact_boundary" not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "system" and e.get("subtype") == "compact_boundary":
            return 0
        u = (e.get("message") or {}).get("usage") if e.get("type") == "assistant" and not e.get("isSidechain") else None
        if u:
            return sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens")) // 1000
    return 0


def context_lines(inp: dict) -> list:
    """Контекст выше contextWarnK - строка модели: в конце ответа предложить владельцу /compact (П30)."""
    limit, tp = int(config()["contextWarnK"] or 0), Path(inp.get("transcript_path") or "")
    if not limit or not tp.is_file():
        return []
    k, st = context_k(tp), State(inp.get("session_id") or tp.stem)
    step = k // 50 if k >= limit else 0
    if step == st.get("ctx", 0) or (step and step < st.get("ctx", 0)):
        return []
    st["ctx"] = step
    st.save()
    if not step:
        return []
    return ["контекст %dk (порог %dk): каждый вызов отправляет его заново. Закончи ответ строкой владельцу "
            "«Контекст %dk — пора `/compact`»; цель отстала от работы — сначала обнови её (session-save)."
            % (k, limit, k)]


def start_lines() -> list:
    from claude_harness import goal_lines
    pid = P.project_id
    lines = goal_lines(P.repo, pid)
    return (["цели проекта %s — развернуть: /session-open <цель>" % pid] + lines if lines
            else ["целей в проекте %s нет — заведёт навык session-save" % pid])


def on_hook(event: str, inp: dict) -> int:
    # проект не развёрнут (id взят из имени папки корня, журнала нет) - не заводить в клоне мусорных
    # projects/<id>/sessions и не коммитить: pre-commit отказал бы каждому коммиту (30.09.2026)
    if not P.project_id or not P.repo_project.is_dir():
        return 0
    if event in ("compact", "end"):             # прежние хуки: всё сохранил Stop последнего ответа
        return 0
    if event in ("start", "prompt"):
        lines = state_lines() + (start_lines() if event == "start" else context_lines(inp))
        if lines:
            print("\n".join(lines))
        return 0
    tp = Path(inp.get("transcript_path") or "")
    if not tp.is_file():
        return 0
    sid = inp.get("session_id") or tp.stem
    st, cfg, now = State(sid), config(), time.time()
    d = parse(tp)
    messages = []
    if not inp.get("stop_hook_active") and now - st.get("checked", 0) >= 300:
        st["checked"] = now
        try:
            if advice := nudge(d, st, cfg, now) or unchecked_msg(st):
                messages.append(advice)
        except (OSError, ValueError) as error:
            note("advice: %s" % error)
    write_log(sid, d)
    rc, out = run_save("авто: сессия %s%s" % (sid[:8], ", цель " + d["goal"] if d["goal"] else ""))
    if rc:
        note("save.py %s: %s" % (rc, " | ".join(out.strip().splitlines()[-3:])))
        messages.append("Локальное автосохранение не завершено. Черновик остаётся в рабочей копии. "
                        "Подробности в local/save-local-state.json и local/hooks/autosave.log.")
    else:
        st["saved"] = now
    st.save()
    if messages:
        print(json.dumps({"systemMessage": "\n".join(messages)}, ensure_ascii=True))
    return 0


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    argv = sys.argv[1:]
    cmd = argv[0] if argv else ""
    if cmd == "log":
        from tokens import default_log
        tp = Path(argv[1]) if len(argv) > 1 else default_log()
        print(write_log(tp.stem, parse(tp)) or "реплик нет")
        return 0
    if cmd not in ("start", "prompt", "stop", "compact", "end"):
        print(__doc__)
        return 0
    if "--if-remote" in argv and os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        return 0
    try:
        raw = sys.stdin.buffer.read().decode("utf-8") if cmd != "start" or not sys.stdin.isatty() else ""
        return on_hook(cmd, json.loads(raw or "{}"))
    except Exception as e:      # хук работе не мешает
        note("%s: %r" % (cmd, e))
        if cmd == "stop":
            try:
                saved_state.fail(P.local, "ошибка автосохранения: %s" % e, local_only=True)
            except OSError as state_error:
                note("save-local-state: %r" % state_error)
            print(json.dumps({"systemMessage": "Автосохранение не завершено: %s" % e}, ensure_ascii=True))
        return 0


if __name__ == "__main__":
    sys.exit(main())

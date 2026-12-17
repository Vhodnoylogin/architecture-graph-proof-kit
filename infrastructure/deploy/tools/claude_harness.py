#!/usr/bin/env python3
"""Корень чат-проекта для Claude Code: копии навыков и подагентов, хук claude_guard.py, бюджет карт.

Теги: инструменты, хранилище, токены

    python infrastructure/deploy/tools/claude_harness.py        собрать <корень>\\.claude сейчас и проверить бюджет карт

Руками обычно не зовут: sync_root запускают init-project.py (развёртка, облако) и save.py (каждый
раз), map_budget - save.py.

Приложение берёт навыки и подагентов из .claude\\ папки, где открыта сессия, - корня чат-проекта,
а он не под git. Источники версионируются: общие - <репо>\\infrastructure\\adapters\\claude\\{skills,agents} (из main),
проектные - <репо>\\projects\\<id>\\.claude\\{skills,agents}; одноимённый проектный перекрывает общий.
sync_root кладёт в <корень>\\.claude\\ их копии, а не ссылки: ссылку на папку приложение может не
пройти, копию видит всегда. Свои копии помнит в .managed рядом и убирает, когда пропал источник;
чужое не трогает. В settings.json корня ставит хуки общего набора - claude_guard.py на Read, claude_autosave.py на
начало сессии, каждый запрос и конец каждого ответа - абсолютными путями (команду исполнит и cmd, и
bash) и не трогает остальное. В облаке корень сессии - сам клон, его .claude\\ работает напрямую; копии в /home/user/.claude - для сессии с несколькими
репозиториями.

map_budget: карта уходит в каждый вызов API, поэтому у неё бюджет - общая ~2k токенов, проекта
~1.5k. По-русски ~2.3 символа на токен (замер 26.09.2026), отсюда 4500 и 3500 символов. Файл цели
goal.md целиком читает каждая session-open и перечитывает каждая его правка - тоже 3500; прошлое цели
(сделанное, сессии) - в goals\\<цель>\\log.md, его читают поиском и по надобности.
"""
from __future__ import annotations

import json
import subprocess
import shutil
import sys
from pathlib import Path

import cycle_supervisor
from product_controls import read_policy
from storage_io import atomic_write

BUDGET = (("общая карта AI", "AI.md", 4500), ("адаптер карты", "CLAUDE.md", 4500), ("карта проекта", "projects/{pid}/CLAUDE.md", 3500))
GOAL_BUDGET = 3500      # goal.md: его целиком читает каждая session-open; хроника - в log.md рядом (30.09.2026)
CHARS_PER_TOKEN = 2.3


def snapshot(p: Path):
    """Содержимое файла или папки - сравнить копию с источником."""
    if p.is_file():
        return p.read_bytes()
    if p.is_dir():
        return {f.relative_to(p).as_posix(): f.read_bytes() for f in sorted(p.rglob("*")) if f.is_file()}
    return None


def drop(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    elif p.exists() or p.is_symlink():
        p.unlink()


def sync_copies(repo: Path, pid: str, target: Path, kind: str) -> list:
    """Копии skills (папки с SKILL.md) или agents (*.md) в target\\<kind>; строки о переменах."""
    src = {}
    for base in [repo / "infrastructure/adapters/claude" / kind] + ([repo / "projects" / pid / ".claude" / kind] if pid else []):
        if base.is_dir():
            for p in sorted(base.iterdir()):
                if (p / "SKILL.md").is_file() if kind == "skills" else p.suffix == ".md":
                    src[p.name] = p
    dst = target / kind
    note = dst / ".managed"
    try:
        old = set(json.loads(note.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        old = set()
    said = []
    for name, p in src.items():
        d = dst / name
        if snapshot(p) != snapshot(d):
            drop(d)
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(p, d) if p.is_dir() else shutil.copyfile(p, d)
            said.append("%s\\%s: копия обновлена" % (kind, name))
    for name in sorted(old - set(src)):
        drop(dst / name)
        said.append("%s\\%s: источника нет - копия убрана" % (kind, name))
    if src or old:
        dst.mkdir(parents=True, exist_ok=True)
        note.write_text(json.dumps(sorted(src), ensure_ascii=False), encoding="utf-8")
    return said


# Хуки корня ПК: (событие, отбор, скрипт в infrastructure\\admin\\tools\\hooks, ключ, timeout). Облако берёт свои из
# .claude/settings.json клона.
# Сохраняет ответ локально; начало запроса сообщает состояние без синхронизации. Прежние PreCompact и
# SessionEnd убираются из settings.json при следующей сверке.
HOOKS = (("PreToolUse", "Read", "claude_guard.py", "", None),
         ("SessionStart", "startup|resume", "claude_autosave.py", "start", 60),
         ("UserPromptSubmit", None, "claude_autosave.py", "prompt", 60),
         ("Stop", None, "claude_autosave.py", "stop", 180))


def set_hooks(repo: Path, target: Path, python: str, *, project=None) -> list:
    """Хуки общего набора в target\\settings.json: прежние записи о тех же скриптах заменяет, прочее не трогает.
    Переменные env общего .claude/settings.json (подагенты на Sonnet) - туда же, не перетирая своих: облако
    берёт их из клона, а ПК до 30.09.2026 их не получал."""
    path = target / "settings.json"
    supervise = project and (cycle_supervisor.enabled(repo, project) or bool(read_policy(repo, project)))
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except ValueError as error:
        if supervise:
            raise ValueError('Invalid Claude settings; AGPK command hooks were not installed') from error
        return ["%s не разобрать - хуки не поставлены" % path]
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError('Invalid Claude hooks configuration')
    before = json.dumps(data, sort_keys=True)
    try:
        common_env = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8-sig")).get("env") or {}
    except (OSError, ValueError, AttributeError):
        common_env = {}
    for k, v in common_env.items():
        data.setdefault("env", {}).setdefault(k, v)
    hooks = data.setdefault("hooks", {})
    scripts = {h[2] for h in HOOKS} | {"guard.py", "autosave.py"}
    for event in list(hooks):                   # свои записи - заново: событие могло уйти из HOOKS
        hooks[event] = [e for e in hooks[event] if not any(sc in json.dumps(e) for sc in scripts)]
    for event, matcher, script, arg, timeout in HOOKS:
        src = repo / "infrastructure" / "deploy" / "tools" / "hooks" / script
        if not src.exists():
            continue
        hook = {"type": "command", "command": ('"%s" "%s" %s' % (Path(python).as_posix(), src.absolute().as_posix(),
                                                                 arg)).strip()}
        if timeout:
            hook["timeout"] = timeout
        entry = dict({"matcher": matcher} if matcher else {}, hooks=[hook])
        hooks[event] = hooks.get(event, []) + [entry]
    if supervise:
        cycle_supervisor.add_client_hooks(hooks, repo, project, 'claude', python)
    for event in [e for e, lst in hooks.items() if not lst]:
        del hooks[event]
    if supervise:
        cycle_supervisor.enable(repo, project)
    if json.dumps(data, sort_keys=True) == before:
        return []
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
    messages = ["хуки и переменные общего набора: %s" % path]
    if supervise:
        messages.append('AGPK command hooks prepared. Confirm client trust and verify an explicit AGPK request in a new chat.')
    return messages


def goal_lines(repo, pid: str) -> list:
    """Незакрытые цели проекта строками «имя: статус - заглавие» - для начала сессии. Заглавие - суть цели;
    строки «Ведёт» больше нет (решение владельца 30.09.2026: по ней не понять, кто работает)."""
    out = []
    for g in sorted((Path(repo) / "projects" / pid / "goals").glob("*/goal.md")):
        head, title = {}, ""
        for line in g.read_text(encoding="utf-8", errors="replace").splitlines()[:12]:
            if line.startswith("# ") and not title:
                title = line[2:].strip()
            k, _, v = line.partition(":")
            head.setdefault(k.strip(), v.strip())
        status = head.get("Статус", "?")
        if not status.startswith(("достигнута", "снята")):
            out.append("  %s: %s - %s" % (g.parent.name, status, title[:100]))
    return out


def sync_root(root, repo, pid: str, python: str = "") -> list:
    """<корень>\\.claude: копии навыков и подагентов из общего набора и журнала, хуки общего набора."""
    root, repo = Path(root), Path(repo)
    target = root / ".claude"
    # Only generate the missing legacy import for the selected adapter.
    legacy = repo / "CLAUDE.md"
    source = root / "CLAUDE.md"
    if (source.is_file() and not legacy.exists() and (repo / "AI.md").is_file()
            and (repo / "infrastructure/adapters/claude/CLAUDE.md").is_file()
            and ("@" + repo.name + "/CLAUDE.md") in source.read_text(encoding="utf-8-sig").splitlines()):
        with legacy.open("x", encoding="utf-8") as stream:
            stream.write("@AI.md\n@infrastructure/adapters/claude/CLAUDE.md\n")
    said = []
    for kind in ("skills", "agents"):
        said += sync_copies(repo, pid, target, kind)
    return said + set_hooks(repo, target, python or sys.executable, project=pid)


def map_budget(repo, pid: str) -> list:
    """Предупреждения о картах сверх бюджета; пусто - обе в бюджете."""
    out = []
    for what, rel, limit in BUDGET:
        p = Path(repo) / rel.format(pid=pid)
        if pid or "{pid}" not in rel:
            n = len(p.read_text(encoding="utf-8-sig", errors="replace")) if p.is_file() else 0
            if n > limit:
                out.append("%s %s: %d символов, ~%.1fk токенов в каждом вызове при бюджете %d - сжать по навыку "
                           "map-edit" % (what, rel.format(pid=pid), n, n / CHARS_PER_TOKEN / 1000, limit))
    for g in sorted((Path(repo) / "projects" / pid / "goals").glob("*/goal.md")) if pid else []:
        n = len(g.read_text(encoding="utf-8-sig", errors="replace"))
        if n > GOAL_BUDGET:
            out.append("цель %s: %d символов при бюджете %d - прошлое в goals/%s/log.md (навык session-save, шаг 3)"
                       % (g.parent.name, n, GOAL_BUDGET, g.parent.name))
    return out


if __name__ == "__main__":
    if {"-h", "--help"} & set(sys.argv[1:]):   # --help не собирает .claude, а показывает шапку
        print(__doc__)
        sys.exit(0)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from paths import P  # noqa: E402
    for line in sync_root(P.project, P.repo, P.project_id) + map_budget(P.repo, P.project_id):
        print(line)
    print("сверено: %s" % (P.project / ".claude"))

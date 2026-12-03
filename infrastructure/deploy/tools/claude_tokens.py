#!/usr/bin/env python3
"""Расход токенов по журналу сессии Claude Code: во что обходится контекст и что его съело.

Теги: токены, инструменты

    python tokens.py [summary] [<журнал.jsonl>]          сводка: старт, пик, итоги, что пришло в контекст
    python tokens.py calls [<журнал.jsonl>] [--last N]   вызовы API подряд: контекст, прирост, выход

Журнал сессии - ~/.claude/projects/<папка>/<сессия>.jsonl (~/.claude меняет CLAUDE_CONFIG_DIR),
журналы её подагентов - в <сессия>/subagents/. Без аргумента берётся свежайший журнал папки текущего
каталога, а нет такой папки - свежайший вообще.

Каждый вызов API отправляет весь контекст заново, и у каждого ответа в журнале записано, сколько
токенов было на входе. Вход следующего вызова минус вход и выход этого - токены того, что пришло
между ними: результаты инструментов, напоминания, запрос. Отсюда цена любого текста: вывести его
отдельным вызовом (`cat файл`), затем `calls --last 3`: прирост в строке `cat` минус прирост
пустого `cat` - его токены.
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

INPUT = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
SQUEEZE = "сжатие"
SIDE = "журнал подагента: выход в нём записан не весь - прирост включает и сам ответ; вычитайте прирост пустого cat"


def fmt(n):
    n = int(n)
    return "%.2fM" % (n / 1e6) if abs(n) >= 1e6 else "%.1fk" % (n / 1e3) if abs(n) >= 1e4 else str(n)


def default_log():
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    for pattern in (re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd())) + "/*.jsonl", "*/*.jsonl"):
        logs = sorted(base.glob(pattern), key=lambda p: p.stat().st_mtime)
        if logs:
            return logs[-1]
    sys.exit("журналов сессий нет: %s" % base)


def text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(text(b.get("text", b.get("content", ""))) if isinstance(b, dict) else str(b) for b in c)
    return ""


def brief(name, inp):
    inp = inp if isinstance(inp, dict) else {}
    arg = next((inp[k] for k in ("command", "file_path", "pattern", "description", "query", "skill", "url")
                if inp.get(k)), "")
    arg = " ".join(str(arg).split())
    return "%s: %s" % (name, arg[:90]) if arg else str(name)


def load(path):
    """Вызовы API по порядку: usage ответа, его инструменты и всё, что пришло в контекст перед ним."""
    rows = []
    for line in open(path, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    side = all(r.get("isSidechain") for r in rows if r.get("type") == "assistant")
    calls, names, came, cost = [], {}, [], None
    for r in rows:
        kind = r.get("type")
        if r.get("isSidechain") and not side:
            continue
        if kind == "assistant" and r["message"].get("model") != "<synthetic>":
            m = r["message"]
            if not calls or calls[-1]["id"] != m.get("id"):
                calls.append({"id": m.get("id"), "ts": r.get("timestamp", ""), "model": m.get("model"),
                              "effort": r.get("effort"), "u": {}, "tools": [], "came": came})
                came = []
            if m.get("usage"):
                calls[-1]["u"] = m["usage"]
            for b in m.get("content") or []:
                if b.get("type") == "tool_use":
                    names[b.get("id")] = brief(b.get("name"), b.get("input"))
                    calls[-1]["tools"].append(names[b.get("id")])
        elif kind == "user":
            label = "сводка сжатия" if r.get("isCompactSummary") else "запрос"
            content = r["message"].get("content")
            for b in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
                if b.get("type") == "tool_result":
                    came.append((names.get(b.get("tool_use_id"), "?"), text(b.get("content"))))
                elif b.get("type") == "text":
                    came.append((label, b.get("text", "")))
        elif kind == "attachment" and "rendered" in r:     # без rendered в контекст не попадает
            came.append(("вложение " + str((r.get("attachment") or {}).get("type", "?")), text(r["rendered"])))
        elif kind == "system" and r.get("subtype") == "compact_boundary":
            came.append((SQUEEZE, ""))
        elif kind == "cost-state":
            cost = r
    return calls, cost, side


def tin(call):
    return sum(call["u"].get(k) or 0 for k in INPUT)


def out(call):
    return call["u"].get("output_tokens") or 0


def thinking(call):
    return (call["u"].get("output_tokens_details") or {}).get("thinking_tokens") or 0


def grows(calls):
    """(предыдущий вызов, вызов, прирост): вход вызова минус вход и выход предыдущего; через сжатие - нет."""
    for prev, call in zip(calls, calls[1:]):
        if not any(label == SQUEEZE for label, _ in call["came"]):
            yield prev, call, tin(call) - tin(prev) - out(prev)


def summary(path):
    calls, cost, side = load(path)
    if not calls:
        sys.exit("в журнале нет вызовов API: %s" % path)
    ins = [tin(c) for c in calls]

    def total(key):
        return sum(c["u"].get(key) or 0 for c in calls)

    print("журнал %s%s" % (path, "\n" + SIDE if side else ""))
    print("вызовов API %d; модель %s; усилие %s; %s .. %s" % (
        len(calls), ", ".join(sorted({str(c["model"]) for c in calls})),
        ", ".join(sorted({str(c["effort"]) for c in calls})), calls[0]["ts"][:16], calls[-1]["ts"][:16]))
    segments = [[]]
    for c in calls:
        if segments[-1] and any(label == SQUEEZE for label, _ in c["came"]):
            segments.append([])
        segments[-1].append(c)
    for n, seg in enumerate(segments, 1):
        s = [tin(c) for c in seg]
        print("  отрезок %d%s: вызовов %d, контекст %s -> пик %s, вход %s" % (
            n, " (после сжатия)" if n > 1 else "", len(seg), fmt(s[0]), fmt(max(s)), fmt(sum(s))))
    print("вход %s: из кеша %s, запись в кеш %s, без кеша %s" % (
        fmt(sum(ins)), fmt(total("cache_read_input_tokens")), fmt(total("cache_creation_input_tokens")),
        fmt(total("input_tokens"))))
    print("выход %s, из него размышления %s" % (fmt(total("output_tokens")), fmt(sum(map(thinking, calls)))))
    print("стартовый контекст x вызовы = %s, %d%% входа" % (
        fmt(ins[0] * len(calls)), 100 * ins[0] * len(calls) // max(sum(ins), 1)))
    if cost and cost.get("totalCostUSD") is not None:
        print("цена по учёту Claude Code: $%.2f" % cost["totalCostUSD"])
    subs = sorted(path.with_suffix("").glob("subagents/*.jsonl"))
    if subs:
        sub = [c for s in subs for c in load(s)[0]]
        print("подагенты: журналов %d, вызовов %d, вход %s, модель %s; выход в их журналах записан не весь" % (
            len(subs), len(sub), fmt(sum(map(tin, sub))), ", ".join(sorted({str(c["model"]) for c in sub}))))

    by, top, negative = defaultdict(lambda: [0, 0, 0.0]), [], 0
    for prev, call, g in grows(calls):
        if g < 0:
            negative += 1
            continue
        size = sum(len(t) for _, t in call["came"]) or 1
        for label, t in call["came"]:
            share = g * len(t) / size
            row = by[label.split(":")[0]]
            row[0] += 1
            row[1] += len(t)
            row[2] += share
            top.append((share, label, len(call["came"]) > 1))
    print("\nчто пришло в контекст (токены - оценка по приросту)")
    print("  %-34s %5s %9s %9s %6s" % ("", "раз", "символов", "токенов", "с/ток"))
    for label, (n, chars, tok) in sorted(by.items(), key=lambda kv: -kv[1][2])[:10]:
        print("  %-34s %5d %9s %9s %6s" % (
            label[:34], n, fmt(chars), fmt(tok), "%.1f" % (chars / tok) if tok >= 1 else "-"))
    print("\nкрупнейшее (~ - доля прироста, пришедшего не одним куском)")
    for share, label, shared in sorted(top, reverse=True)[:10]:
        print("  %7s %s %s" % (fmt(share), "~" if shared else " ", label[:100]))
    if negative:
        print("вызовов с отрицательным приростом: %d - их прирост не учтён" % negative)


def calls_table(path, last):
    calls, _, side = load(path)
    after = {id(prev): g for prev, _, g in grows(calls)}
    shown = calls[-last:] if last else calls
    print("   #  время  контекст  прирост  выход  размышл.  вызвано")
    for n, c in enumerate(shown, len(calls) - len(shown) + 1):
        g = after.get(id(c))
        print("%4d  %s  %8s  %7s  %5d  %8d  %s" % (
            n, c["ts"][11:16], fmt(tin(c)), "" if g is None else "%+d" % g, out(c), thinking(c),
            "; ".join(c["tools"])[:110] or "(ответ)"))
    print("прирост - токены результатов этого вызова: вход следующего минус вход и выход этого")
    if side:
        print(SIDE)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("args", nargs="*", help="[summary|calls] [журнал.jsonl]")
    ap.add_argument("--last", type=int, default=0, help="calls: только последние N вызовов")
    a = ap.parse_intermixed_args()
    cmd = a.args.pop(0) if a.args and a.args[0] in ("summary", "calls") else "summary"
    if len(a.args) > 1:
        ap.error("лишнее: %s" % " ".join(a.args[1:]))
    log = Path(a.args[0]) if a.args else default_log()
    calls_table(log, a.last) if cmd == "calls" else summary(log)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:     # вывод обрезали (| head) - не ошибка
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())

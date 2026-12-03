"""Явный экспорт собственного rollout Codex и измеренные метрики. Теги: сессия, токены

python infrastructure/deploy/tools/codex_sessions.py metrics --session FILE --output local/usage.json
python infrastructure/deploy/tools/codex_sessions.py export --session FILE --output local/conversation.md
Формат rollout внутренний: проверен на 0.159.0-alpha.12.1, не публичный контракт.
Без системных инструкций, reasoning, результатов программ и бинарных вложений.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from storage_io import atomic_write

COUNTERS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
            "output_tokens", "reasoning_output_tokens", "total_tokens")
LIMIT = 512 * 1024 * 1024


def usage(value):
    if not isinstance(value, dict) or any(k not in value for k in
                                             ("input_tokens", "output_tokens", "total_tokens")):
        raise ValueError("неполные счётчики usage")
    result = {k: value.get(k, 0) for k in COUNTERS}
    if any(type(n) is not int or n < 0 for n in result.values()):
        raise ValueError("usage: нужны целые неотрицательные счётчики")
    if result["cached_input_tokens"] > result["input_tokens"] or result["reasoning_output_tokens"] > result["output_tokens"]:
        raise ValueError("usage: вложенные счётчики превышают общий")
    if result["total_tokens"] != result["input_tokens"] + result["output_tokens"]:
        raise ValueError("usage: total != input + output")
    return result


def inspect_session(path: Path, turn_id=None):
    # Читаем конечный снимок: append следующего ответа не меняет уже взятые байты.
    with path.open("rb") as f:
        size = f.seek(0, 2)
        if size > LIMIT:
            raise ValueError("rollout превышает 512 MiB; разделить журнал")
        f.seek(0)
        raw = f.read(size)
    records, warnings = [], []
    lines = raw.splitlines()
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            if i == len(lines) - 1 and not raw.endswith(b"\n"):
                warnings.append("неполная последняя строка снимка")
                break
            raise ValueError("повреждён JSONL: строка %d" % (i + 1)) from None
        if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
            raise ValueError("неизвестная запись rollout: строка %d" % (i + 1))
        records.append(record)
    meta = next((r["payload"] for r in records if r.get("type") == "session_meta"), None)
    if not meta or not (meta.get("id") or meta.get("session_id")):
        raise ValueError("нет session_meta; это не поддерживаемый rollout Codex")
    session_id = meta.get("id") or meta["session_id"]
    messages, seen_messages, response_usage, snapshots, models, efforts = [], {}, {}, [], set(), set()
    compactions, active_turns, current_turn, final_counter = 0, set(), None, None
    for r in records:
        p, kind = r["payload"], r.get("type")
        if kind == "turn_context":
            current_turn = p.get("turn_id")
            if turn_id and current_turn != turn_id:
                continue
            if p.get("model"):
                models.add(p["model"])
            if p.get("effort"):
                efforts.add(p["effort"])
        if kind == "compacted":
            compactions += 1
        if kind == "event_msg":
            event = p.get("type")
            event_turn = p.get("turn_id") or current_turn
            if event == "task_started" and p.get("turn_id") and (not turn_id or event_turn == turn_id):
                active_turns.add(p["turn_id"])
            if event == "task_complete" and (not turn_id or event_turn == turn_id):
                active_turns.discard(p.get("turn_id"))
            if event == "token_count" and not turn_id and isinstance(p.get("info"), dict):
                if p["info"].get("total_token_usage"):
                    snapshots.append(usage(p["info"]["total_token_usage"]))
        # В новых клиентах это отдельный тип, в некоторых — event_msg.
        if kind == "token_usage_record" or (kind == "event_msg" and p.get("type") == "token_usage_record"):
            if turn_id and p.get("turn_id") != turn_id:
                continue
            rid = p.get("response_id")
            if not isinstance(rid, str) or not rid:
                raise ValueError("token_usage_record без response_id")
            if p.get("thread_id") not in (None, session_id):
                raise ValueError("usage другого thread в собственном rollout")
            counts = usage(p.get("usage"))
            if rid in response_usage and response_usage[rid] != counts:
                raise ValueError("конфликт usage для response_id " + rid)
            response_usage[rid] = counts
            accumulated = p.get("turn_token_usage" if turn_id else "thread_token_usage")
            if accumulated is not None:
                final_counter = usage(accumulated)
        if kind == "response_item" and p.get("type") == "message" and p.get("role") in ("user", "assistant"):
            if p["role"] == "assistant" and p.get("phase") not in (None, "commentary", "final_answer", "final"):
                continue
            content = p.get("content", [])
            if not isinstance(content, list):
                raise ValueError("неизвестный формат message.content")
            texts = [c["text"] for c in content if isinstance(c, dict) and
                     c.get("type") in ("input_text", "output_text", "text") and isinstance(c.get("text"), str)]
            message = {"role": p["role"], "phase": p.get("phase"), "text": "\n".join(texts),
                       "omittedParts": len(content) - len(texts)}
            mid = p.get("id")
            if mid and mid in seen_messages:
                if seen_messages[mid] != message:
                    raise ValueError("конфликт message id " + mid)
                continue
            if mid:
                seen_messages[mid] = message
            messages.append({"at": r.get("timestamp"), **message})
    totals, method = None, "unavailable"
    if response_usage:
        totals = {k: sum(v[k] for v in response_usage.values()) for k in COUNTERS}
        method = "unique-response-id"
        # Новые thread/turn counters авторитетнее старого token_count; не складываем форматы.
        if final_counter and any(totals[k] != final_counter[k] for k in COUNTERS):
            warnings.append("сумма response_id расходится с последним накопительным usage")
    elif snapshots:
        totals = dict(snapshots[0])
        previous = snapshots[0]
        for current in snapshots[1:]:
            if any(current[k] < previous[k] for k in COUNTERS):
                warnings.append("сброс накопительных счётчиков; расход неизвестен")
                totals = None
                break
            for k in COUNTERS:
                totals[k] += current[k] - previous[k]
            previous = current
        method = "cumulative-snapshot" if totals is not None else "unavailable"
    provenance = {"sessionId": session_id, "cliVersion": meta.get("cli_version"), "cwd": meta.get("cwd"),
                  "source": meta.get("source"), "turnId": turn_id, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    metrics = {"version": 1, "provider": "codex", "source": provenance, "method": method,
               "usage": totals, "responses": len(response_usage) or None, "models": sorted(models),
               "efforts": sorted(efforts), "messages": len(messages), "compactions": compactions,
               "complete": totals is not None and not warnings and not active_turns,
               "activeTurns": sorted(active_turns), "warnings": warnings}
    return {"version": 1, "source": provenance, "messages": messages, "metrics": metrics}


def markdown(doc):
    source = doc["source"]
    lines = ["# Экспорт беседы Codex", "", "Снимок: `%s`; SHA-256: `%s`." % (source["sessionId"], source["sha256"]),
             "", "Только текст user/assistant. Не полный резервный образ сессии; вложения и внутренние данные опущены.", ""]
    for m in doc["messages"]:
        lines += ["## %s · %s · %s" % (m["role"], m.get("phase") or "message", m.get("at") or ""), "", m["text"], ""]
        if m["omittedParts"]:
            lines += ["[Опущено частей: %d]" % m["omittedParts"], ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("metrics", "export"))
    ap.add_argument("--session", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--turn", help="метрики одного завершённого хода; экспорт текста остаётся всей беседой")
    args = ap.parse_args()
    try:
        from paths import P
        output = args.output.resolve()
        if not output.is_relative_to(P.local.resolve()):
            raise ValueError("экспорт разрешён только в local; публикация — отдельное решение владельца")
        if output.exists():
            raise ValueError("выходной файл уже существует")
        doc = inspect_session(args.session, args.turn)
        value = doc["metrics"] if args.action == "metrics" else doc
        text = markdown(doc) if args.action == "export" and output.suffix.lower() == ".md" else json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        atomic_write(output, text)
        print(json.dumps({"output": str(output), "messages": len(doc["messages"]),
                          "metricsComplete": doc["metrics"]["complete"]}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Хук PreToolUse на Read: большой файл целиком не читать - прочитанное едет в каждом следующем вызове.

Теги: инструменты, токены

    облако: .claude/settings.json репозитория; ПК: <корень>/.claude/settings.json (ставит claude_harness.py)
    {"PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "python claude_guard.py"}]}]}

Read без offset и limit по файлу длиннее 400 строк или 32 КБ отклоняется кодом 2, и модель получает
подсказку: читать диапазоном, взять шапку инструмента (ledger.py card), искать по знанию (ledger.py
search) или поручить обзор подагенту scout. Чтение с offset или limit, картинки, PDF и тетради
проходят. Любая ошибка самого хука чтению не мешает: код 0.

Почему: каждый вызов API отправляет весь контекст заново. Исходники общего набора, прочитанные
целиком в начале сессии, стоили 17% её цены (замер 25.09.2026, infrastructure\\deploy\\knowledge\\claude-code.md).
"""
import json
import os
import sys

MAX_LINES = 400
MAX_BYTES = 32000
SKIP = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf", ".ipynb")


def main() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        inp = data.get("tool_input") or {}
        path = inp.get("file_path") or ""
        if (data.get("tool_name") != "Read" or not path or inp.get("offset") is not None
                or inp.get("limit") is not None or path.lower().endswith(SKIP) or not os.path.isfile(path)):
            return 0
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            lines = f.read(8 << 20).count(b"\n")
    except Exception:
        return 0
    if lines <= MAX_LINES and size <= MAX_BYTES:
        return 0
    msg = ("claude_guard.py: %s - %d строк, %d КБ; целиком не читаю: прочитанное едет в каждом следующем вызове.\n"
           "Нужен кусок - Read с offset/limit (строки найдёт grep -n). Шапка инструмента - ledger.py card <имя>; "
           "знание - ledger.py search <слова>; обзор многих файлов - подагент scout. Весь файл правда нужен "
           "(правка по всему тексту) - читай частями по %d строк.\n" % (path, lines, size // 1024, MAX_LINES))
    sys.stderr.buffer.write(msg.encode("utf-8"))
    return 2


if __name__ == "__main__":
    sys.exit(main())

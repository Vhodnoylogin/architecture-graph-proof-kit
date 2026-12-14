"""Хуки Codex: JSON событий, локальная отметка ответа и общее сохранение.
Теги: инструменты, хранилище

Вход — JSON на stdin. По умолчанию сохранение локальное; --push включает отправку.
Текст беседы не выгружается; результат и следующий шаг заранее записывает чат.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_runtime import journal_git_environment, runtime_active
from paths import P
from save_lock import SaveLock
from save_state import LOCAL_STATUS, SYNC_STATUS
from storage_io import atomic_write
from timestamps import now


def handle(data, *, push=False, paths=None, runner=subprocess.run):
    p = paths or P
    event = data.get('hook_event_name')
    if event not in {'SessionStart', 'UserPromptSubmit', 'Stop'}:
        return {}
    if event != 'Stop':
        if not push:
            # An optional local hook must not start a network merge on every prompt.
            with journal_git_environment(offline=True):
                if runtime_active(p.repo):
                    return {}
        command = [sys.executable, str(p.repo / 'infrastructure/deploy/tools/save.py'), '--pull']
        result = runner(command, cwd=p.repo, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=150)
        if result.returncode:
            raise RuntimeError('актуализация Codex не завершена; см. local/save-state.json')
        return {'systemMessage': 'Чат-проект Codex актуализирован; прочитай свою цель и входящие. '
                'Перед завершением работы обновить свой отчёт и цель; карта — AGENTS.md.'}
    sid, turn = data.get('session_id'), data.get('turn_id')
    if not isinstance(sid, str) or not sid or not isinstance(turn, str) or not turn:
        raise ValueError('Stop требует session_id и turn_id')
    reply = data.get('last_assistant_message')
    if reply is not None and not isinstance(reply, str):
        raise ValueError('неверный last_assistant_message')
    key = hashlib.sha256((sid + '\0' + turn + '\0' + (reply or '')).encode()).hexdigest()
    state_dir = p.local / 'codex-hooks'
    state_dir.mkdir(parents=True, exist_ok=True)
    with SaveLock(state_dir / 'hook.lock', report=False):
        state_path = state_dir / (key + '.json')
        state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        if state.get('saved') and (not push or state.get('pushed')):
            return {}
        record = p.repo_project / 'sessions' / ('codex-' + hashlib.sha256(sid.encode()).hexdigest()[:24]) / (key + '.md')
        if not record.exists():
            atomic_write(record, '# Отметка ответа Codex\n\nТеги: сессия, журнал\n\n'
                         + 'Дата: ' + now() + '\nОтпечаток события: ' + key + '\n'
                         + 'Рабочие выводы и следующий шаг — в отчёте чата и цели; текст беседы сюда не копируется.\n')
        atomic_write(state_path, json.dumps({'saved': False, 'pushed': False, 'record': record.relative_to(p.repo).as_posix()}) + '\n')
        command = [sys.executable, str(p.repo / 'infrastructure/deploy/tools/save.py'),
                   '--auto', '--push' if push else '--local-only', 'Codex: сохранение ответа']
        result = runner(command, cwd=p.repo, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=150)
        if result.returncode:
            status = SYNC_STATUS if push else LOCAL_STATUS
            raise RuntimeError(f'сохранение Codex не завершено; см. local/{status}')
        atomic_write(state_path, json.dumps({'saved': True, 'pushed': push, 'record': record.relative_to(p.repo).as_posix()}) + '\n')
    return {}


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        if not isinstance(data, dict):
            raise ValueError('ожидается объект события')
        output = handle(data, push='--push' in sys.argv[1:])
    except Exception as error:
        output = {'systemMessage': 'Хук Codex: ' + str(error)[:500]}
    print(json.dumps(output, ensure_ascii=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

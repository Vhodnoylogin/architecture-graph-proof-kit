"""Explicit task scope for shared architecture; not OS access control."""
import json
import os
from pathlib import Path
import re

ENV = 'AI_ARCHITECTURE_TASK'

def require(repo):
    task = os.environ.get(ENV, '')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', task):
        raise ValueError('правка общего набора требует прямой архитектурной задачи и AI_ARCHITECTURE_TASK=<id>')
    record = Path(repo).resolve().parent / 'local/architecture-tasks' / (task + '.json')
    try:
        doc = json.loads(record.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('нет записи прямой задачи: ' + str(record)) from exc
    bound = doc.get('repo')
    if not isinstance(bound, str) or not Path(bound).is_absolute() or Path(bound).resolve() != Path(repo).resolve():
        raise ValueError('архитектурная задача принадлежит другой рабочей копии')
    if doc.get('version') != 1 or doc.get('taskId') != task or doc.get('status') != 'active' or not isinstance(doc.get('userRequest'), str) or not doc['userRequest'].strip():
        raise ValueError('неверная или завершённая архитектурная задача')
    return doc

"""UTC для новых записей; старое время без пояса не задаёт порядок конфликтов. Теги: хранилище, журнал"""
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def stamp(row):
    # Время изменения важнее старого времени создания. Заметки с датами не задают порядок.
    for name in ("updatedAt", "readAt", "at", "createdAt", "startedAt"):
        value = row.get(name)
        if not isinstance(value, str) or not value:
            continue
        try:
            at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            return ""
        return at.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return ""

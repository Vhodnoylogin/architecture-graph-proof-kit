"""Жизненный цикл архитектурных решений и история переходов. Теги: архитектура, журнал"""
from contextlib import contextmanager

STATUSES = ("legacy", "proposed", "accepted", "rejected", "superseded")
TRANSITIONS = {
    "legacy": {"proposed", "accepted", "rejected"},
    "proposed": {"accepted", "rejected"},
    "accepted": {"superseded"},
    "rejected": set(),
    "superseded": set(),
}


@contextmanager
def atomic(con):
    con.execute("SAVEPOINT decision_change")
    try:
        yield
        con.execute("RELEASE SAVEPOINT decision_change")
    except BaseException:
        con.execute("ROLLBACK TO SAVEPOINT decision_change")
        con.execute("RELEASE SAVEPOINT decision_change")
        raise


def event(con, insert, decision_id, at, actor, old, new, note, ref, replacement=None):
    insert(con, "decision_events",
           ("decisionId", "at", "actor", "statusFrom", "statusTo", "note", "ref", "replacementId"),
           (decision_id, at, actor, old, new, note, ref, replacement))


def audit(con, decision_id):
    """Проверить граф событий, не выбирая победителя по часам разных машин."""
    row = con.execute("SELECT status,supersededBy FROM decisions WHERE id=?", (decision_id,)).fetchone()
    if not row:
        return ["decision_missing"]
    status, replacement = row
    events = con.execute("SELECT statusFrom,statusTo,replacementId FROM decision_events WHERE decisionId=?", (decision_id,)).fetchall()
    return audit_rows(status, replacement, events)


def audit_rows(status, replacement, events):
    """Check one decision against its immutable event graph."""
    if status not in STATUSES:
        return ["unknown_status"]
    if not events:
        return [] if status == "legacy" else ["history_missing"]
    edges = {}
    for old, new, target in events:
        if old == "":
            valid = new in ("proposed", "accepted") and target is None
        else:
            valid = new in TRANSITIONS.get(old, set()) and (target is not None if new == "superseded" else target is None)
        if not valid:
            return ["invalid_event"]
        edges.setdefault(old, set()).add((new, target))
    if any(len(destinations) > 1 for destinations in edges.values()):
        return ["conflicting_history"]
    current = "" if "" in edges else "legacy"
    visited = set()
    last_replacement = None
    while current in edges:
        if current in visited:
            return ["history_cycle"]
        visited.add(current)
        current, last_replacement = next(iter(edges[current]))
    if set(edges) != visited:
        return ["disconnected_history"]
    if current != status or last_replacement != replacement:
        return ["state_history_mismatch"]
    return []


def create(con, insert, *, at, text, goal="", scope="", ref="", actor="", status="proposed"):
    if status not in ("proposed", "accepted"):
        raise ValueError("новая запись должна быть proposed или accepted")
    if not text.strip():
        raise ValueError("текст решения обязателен")
    if not actor.strip():
        raise ValueError("нужно указать автора записи; это атрибуция, а не проверка полномочий")
    with atomic(con):
        decision_id = insert(con, "decisions", ("at", "goal", "text", "ref", "status", "scope", "updatedAt"),
                             (at, goal, text, ref, status, scope, at))
        event(con, insert, decision_id, at, actor, "", status, "запись создана", ref)
    return decision_id


def transition(con, insert, decision_id, new, *, at, actor, ref, note="", replacement=None):
    if new not in STATUSES or new == "legacy":
        raise ValueError("неизвестный статус решения")
    if not actor.strip() or not ref.strip():
        raise ValueError("для перехода нужны автор записи и ссылка на основание решения владельца")
    with atomic(con):
        issues = audit(con, decision_id)
        if issues:
            raise ValueError("история решения требует разбора: " + ", ".join(issues))
        row = con.execute("SELECT status, scope FROM decisions WHERE id=?", (decision_id,)).fetchone()
        if not row:
            raise ValueError("решение не найдено")
        old, scope = row
        if new not in TRANSITIONS.get(old, set()):
            raise ValueError("переход %s -> %s не разрешён" % (old, new))
        if new == "superseded":
            if replacement is None or replacement == decision_id:
                raise ValueError("нужно другое принятое решение, которое заменяет это")
            target = con.execute("SELECT status, scope FROM decisions WHERE id=?", (replacement,)).fetchone()
            if not target or target[0] != "accepted" or target[1] != scope or audit(con, replacement):
                raise ValueError("заменяющее решение должно быть accepted в той же области")
        elif replacement is not None:
            raise ValueError("замена указывается только для superseded")
        changed = con.execute("UPDATE decisions SET status=?,updatedAt=?,supersededBy=? WHERE id=? AND status=?",
                              (new, at, replacement, decision_id, old)).rowcount
        if changed != 1:
            raise ValueError("решение изменилось параллельно: перечитай состояние")
        event(con, insert, decision_id, at, actor, old, new, note, ref, replacement)
    return old

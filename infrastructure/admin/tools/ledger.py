"""Registry for a чат-проект: change journal, task journal, handoff board, chats, mail and tag search.

Tags: журнал, хранилище, инструменты

Every чат-проект uses the same journal tables for records and messages. In direct Dolt
mode the commands write to the project's native working branch, and 'sql' is read-only.
Legacy deployments use local\\index\\index.db. Catalog commands read a derived index.

    python ledger.py init                                    check the configured journal
    python ledger.py journal-add <owner> <action> <subject> [note]   or @file.json
    python ledger.py journal [N]
    python ledger.py task <kind> <title> [owner] [rounds] [ok|fail] [note]
    python ledger.py tasks [N]  |  task-stats
    python ledger.py runs [chat]  |  run-set <folder> <status> [owner] [assignee] [subject] [note]
    python ledger.py chat start <name> "<task>"  |  chat list
    python ledger.py msg send <sender> <recipient> "<subject>" ["<body>"]  |  msg inbox <chat>  |  msg read <id> [chat]
    python ledger.py msg task <sender> <recipient> "<subject>" "<task>" ["<reference>"]
    python ledger.py msg reply <id> <sender> "<reply>" [info|accepted|result|error] ["<reference>"]
    python ledger.py msg thread <id>          task, acceptance, replies and results
    python ledger.py find <tag> [<tag>...] [--all]  |  tags [word]  |  tool "<word>"
    python ledger.py search <words>     knowledge, reports, maps, skills and headers (indexed by catalog.py)
    python ledger.py card <name>         complete tool header; read source when editing
    python ledger.py verify [<entity|file>...] [-v]   run legacy knowledge checks and identify mismatches
    python ledger.py verify --unchecked                 new or changed knowledge sections without checks or sources
    python ledger.py decide <goal|-> "<decision>" [<reference>]   record the owner's decision
    python ledger.py decisions [<goal>] [<words>] [-n N]      newest decisions first (also shown by search)
    python ledger.py decision propose <goal|-> "<text>" <actor> [<scope>] [<reference>]
    python ledger.py decision set <id> accepted|rejected|superseded <actor> <reference> [<replacement-id>]
    python ledger.py decision history <id>                    transition history
    python ledger.py sql "SELECT ..."

A chat's name describes its task (chat-restructure); it also identifies the owner
in the journal, tasks and board. Board statuses: ordered -> running -> reported -> closed.

Each machine allocates journal, task, board and mail IDs within its own range.
PCs deployed before 27.09.2026 use IDs below 10^12; other machines use idPrefix from
local\\paths.json (set by init-project.py for cloud sessions and PC deployments):
id = prefix * 10^6 + sequence. Records from two machines merge without ID collisions.
"""
from __future__ import annotations

import ast
from contextlib import closing
import io
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import P  # noqa: E402
sys.path.insert(0, str(P.deploy_tools))
from timestamps import now as utc_now

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

import schema as admin_schema
import decision_store
from dolt_project import ProjectStore, direct
from dolt_session import DoltSession, Row
from storage_io import atomic_write
SCHEMA = admin_schema.SCHEMA


RUN_STATUSES = ("ordered", "running", "reported", "closed")

# ID ranges. PC and cloud journals have separate AUTOINCREMENT counters;
# identical IDs with different contents used to overwrite one side during export merges.
# Allocate within each machine's range: a PC without a prefix (deployed before 27.09.2026)
# uses IDs below PC_TOP; prefixed cloud sessions/PC deployments start at prefix * ID_SPAN.
# The YYMMDDhhmmss session/deployment prefix identifies the record's origin and time.
ID_SPAN = 10 ** 6
PC_TOP = 10 ** 12


def now() -> str:
    return utc_now()


def id_range(local=None) -> tuple:
    try:
        cfg = json.loads(((P.local if local is None else Path(local)) / "paths.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        cfg = {}
    p = int(cfg.get("idPrefix") or 0)
    return (p * ID_SPAN, (p + 1) * ID_SPAN) if p > 0 else (0, PC_TOP)


def insert_row(c, table: str, cols: tuple, values: tuple, tail: str = "", *, local=None):
    """INSERT with a machine-specific ID: one above the largest in its range.
    One statement selects the ID and inserts under one write lock, preventing duplicate IDs."""
    lo, hi = id_range(local)
    if isinstance(c, DoltSession):
        if tail:
            raise ValueError('use native Dolt syntax for an upsert')
        # Direct sessions hold the project save lock throughout ID allocation and commit.
        last = c.execute(f'SELECT COALESCE(MAX(id), ?) AS last_id FROM {table} WHERE id > ? AND id < ?',
                         (lo, lo, hi)).fetchone()['last_id']
        row_id = last + 1
        if row_id >= hi:
            raise ValueError('the machine ID range is exhausted')
        c.execute(f'INSERT INTO {table} (id, {", ".join(cols)}) VALUES ({", ".join("?" * (len(cols) + 1))})',
                  (row_id, *values))
        return row_id
    return c.execute("INSERT INTO %s (id, %s) SELECT COALESCE(MAX(id), ?) + 1, %s FROM %s "
                     "WHERE id > ? AND id < ? %s"
                     % (table, ", ".join(cols), ", ".join("?" * len(cols)), table, tail),
                     (lo, *values, lo, hi)).lastrowid


def ensure(con: sqlite3.Connection) -> None:
    """Administrative tables exist in every database, regardless of the connection source."""
    admin_schema.ensure(con)


def connect(*, under_save_lock=False) -> sqlite3.Connection | DoltSession:
    if direct(P.repo_project):
        return DoltSession(ProjectStore(P.repo, P.project_id), under_save_lock=under_save_lock)
    if not P.db.is_file() and (P.repo_project / "index/db-storage.json").exists():
        raise ValueError("SQLite projection is missing. Restore the project's Dolt checkpoint through init-project.py.")
    P.db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(P.db), timeout=180)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    # SQLite LIKE folds only Latin case; tool searches used to miss Cyrillic catalog titles.
    # Fold case and normalize the legacy Cyrillic spelling (owner decision 30.09.2026).
    con.create_function("ulower", 1, lambda v: v.lower().replace("\u0451", "\u0435") if isinstance(v, str) else v,
                        deterministic=True)
    ensure(con)
    return con


def table(rows, limit: int = 200) -> None:
    rows = list(rows)
    if not rows:
        print('  (empty)'); return
    cols = rows[0].keys()
    # Keep paths intact so they can be opened; limit other values to 60 characters.
    data = [[("" if r[c] is None else str(r[c]))[:None if c == "\u043f\u0443\u0442\u044c" else 60] for c in cols] for r in rows[:limit]]
    width = [max(len(c), *(len(d[i]) for d in data)) for i, c in enumerate(cols)]
    print("  " + "  ".join(c.ljust(width[i]) for i, c in enumerate(cols)))
    print("  " + "  ".join("-" * w for w in width))
    for d in data:
        print("  " + "  ".join(v.ljust(width[i]) for i, v in enumerate(d)))
    print('  total: %d' % len(rows))


def load_json_arg(arg: str) -> dict:
    return json.load(io.open(arg[1:], encoding="utf-8-sig"))


# --- change journal and task journal ----------------------------------------

def cmd_journal_add(c, a):
    if a and a[0].startswith("@"):
        d = load_json_arg(a[0]); a = [d.get("owner", "chat"), d.get("action", "UPDATE"), d.get("subject", ""), d.get("note", "")]
    owner, action, subject = a[0], a[1], a[2]
    insert_row(c, "journal", ("at", "owner", "action", "subject", "note"),
               (now(), owner, action, subject, a[3] if len(a) > 3 else ""))
    c.commit(); print('recorded')


# Sort newest records by time, not ID: cloud IDs exceed every PC ID.
# Sorting by ID would promote older cloud rows. ltrim removes the BOM from
# a raw-import journal row (id 1), which would otherwise sort first.
def cmd_decide(c, a):
    """decide <goal|-> "<decision>" [<reference: file, record number>] - record the owner's decision."""
    if len(a) < 2:
        raise ValueError('decide <goal|-> "<decision>" [<reference: file, record number>] - record the owner\'s decision.')
    decision_id = decision_store.create(c, insert_row, at=now(), goal="" if a[0] == "-" else a[0],
                                       text=a[1], ref=a[2] if len(a) > 2 else "", actor="owner-record",
                                       status="accepted")
    c.commit(); print('decision recorded: %s (accepted)' % decision_id)


def cmd_decision(c, a):
    if not a:
        raise ValueError("decision propose|set|history")
    if a[0] == "propose":
        if len(a) < 4:
            raise ValueError('decision propose <goal|-> "<text>" <actor> [scope] [reference]')
        decision_id = decision_store.create(c, insert_row, at=now(), goal="" if a[1] == "-" else a[1],
                                           text=a[2], actor=a[3], scope=a[4] if len(a) > 4 else "",
                                           ref=a[5] if len(a) > 5 else "")
        c.commit(); print('proposal recorded: %s (proposed)' % decision_id)
    elif a[0] == "set":
        if len(a) < 5:
            raise ValueError('decision set <id> accepted|rejected|superseded <actor> <reference> [replacement-id]')
        old = decision_store.transition(c, insert_row, int(a[1]), a[2], at=now(), actor=a[3], ref=a[4],
                                        replacement=int(a[5]) if len(a) > 5 else None)
        c.commit(); print('decision %s: %s -> %s' % (a[1], old, a[2]))
    elif a[0] == "history":
        if len(a) != 2:
            raise ValueError("decision history <id>")
        table(c.execute("SELECT at,actor,statusFrom,statusTo,note,ref FROM decision_events WHERE decisionId=? ORDER BY at,id",
                        (int(a[1]),)))
    else:
        raise ValueError("decision propose|set|history")


def cmd_decisions(c, a):
    """decisions [<goal>] [<word>...] [-n N] - newest decisions first."""
    n = int(a[a.index("-n") + 1]) if "-n" in a else 20
    a = [x for i, x in enumerate(a) if x != "-n" and (i == 0 or a[i - 1] != "-n")]
    q, args = "SELECT id, at, goal, status, scope, text, ref, supersededBy FROM decisions WHERE 1", []
    if a and c.execute("SELECT 1 FROM decisions WHERE goal = ? LIMIT 1", (a[0],)).fetchone():
        q += " AND goal = ?"; args.append(a.pop(0))
    text_search = ("REPLACE(LOWER(CONCAT(text, ' ', ref)), CONVERT(X'd191' USING utf8mb4), CONVERT(X'd0b5' USING utf8mb4))"
                   if isinstance(c, DoltSession) else "ulower(text || ' ' || ref)")
    for w in a:
        q += f" AND {text_search} LIKE ?"; args.append("%" + stem(w.lower().replace("\u0451", "\u0435")) + "%")
    table(c.execute(q + _recent(c), args + [n]))


def _recent(c):
    at = "TRIM(LEADING CONVERT(X'efbbbf' USING utf8mb4) FROM at)" if isinstance(c, DoltSession) else 'ltrim(at, char(65279))'
    return f' ORDER BY {at} DESC, id DESC LIMIT ?'


def cmd_journal(c, a):
    n = int(a[0]) if a else 20
    table(c.execute("SELECT at, owner, action, subject, note FROM journal" + _recent(c), (n,)))


def cmd_task(c, a):
    kind, title = a[0], a[1]
    owner = a[2] if len(a) > 2 else "chat"
    rounds = int(a[3]) if len(a) > 3 and a[3].isdigit() else None
    outcome = a[4] if len(a) > 4 else "ok"
    insert_row(c, "tasks", ("at", "owner", "kind", "title", "rounds", "outcome", "note"),
               (now(), owner, kind, title, rounds, outcome, a[5] if len(a) > 5 else ""))
    c.commit(); print('task recorded')


def cmd_tasks(c, a):
    n = int(a[0]) if a else 20
    table(c.execute("SELECT at, owner, kind, title, rounds, outcome FROM tasks" + _recent(c), (n,)))


def cmd_task_stats(c, a):
    table(c.execute("SELECT kind AS `\u0442\u0438\u043f`, COUNT(*) AS `\u0440\u0430\u0437`, ROUND(AVG(rounds), 1) AS `\u0437\u0430\u0445\u043e\u0434\u043e\u0432 \u0432 \u0441\u0440\u0435\u0434\u043d\u0435\u043c`, "
                    "SUM(outcome = 'fail') AS `\u043d\u0435\u0443\u0434\u0430\u0447` FROM tasks GROUP BY kind ORDER BY 2 DESC"))


# --- handoff board ----------------------------------------------------------

def cmd_runs(c, a):
    if a:
        table(c.execute("SELECT folder, status, orderedBy, assignedTo, subject, updatedAt FROM runs "
                        "WHERE status <> 'closed' AND (assignedTo = ? OR orderedBy = ?) ORDER BY updatedAt DESC", (a[0], a[0])))
    else:
        table(c.execute("SELECT folder, status, orderedBy, assignedTo, subject, updatedAt FROM runs "
                        "WHERE status <> 'closed' ORDER BY updatedAt DESC"))


def cmd_run_set(c, a):
    folder, status = a[0], a[1]
    if status not in RUN_STATUSES:
        raise SystemExit('board status must be one of: %s' % " -> ".join(RUN_STATUSES))
    by, to = (a[2] if len(a) > 2 else ""), (a[3] if len(a) > 3 else "")
    subj, note = (a[4] if len(a) > 4 else ""), (a[5] if len(a) > 5 else "")
    t = now()
    fields = ("folder", "subject", "orderedBy", "assignedTo", "status", "createdAt", "updatedAt", "note")
    values = (folder, subj, by, to, status, t, t, note)
    if isinstance(c, DoltSession):
        if c.execute('SELECT id FROM runs WHERE folder = ?', (folder,)).fetchone():
            c.execute("UPDATE runs SET status = ?, updatedAt = ?, orderedBy = COALESCE(NULLIF(?, ''), orderedBy), "
                      "assignedTo = COALESCE(NULLIF(?, ''), assignedTo), subject = COALESCE(NULLIF(?, ''), subject), "
                      "note = COALESCE(NULLIF(?, ''), note) WHERE folder = ?", (status, t, by, to, subj, note, folder))
        else:
            insert_row(c, 'runs', fields, values)
    else:
        insert_row(c, 'runs', fields, values,
                   "ON CONFLICT(folder) DO UPDATE SET status = excluded.status, updatedAt = excluded.updatedAt, "
                   "orderedBy = COALESCE(NULLIF(excluded.orderedBy, ''), orderedBy), assignedTo = COALESCE(NULLIF(excluded.assignedTo, ''), assignedTo), "
                   "subject = COALESCE(NULLIF(excluded.subject, ''), subject), note = COALESCE(NULLIF(excluded.note, ''), note)")
    c.commit(); print("%s -> %s" % (folder, status))


# --- chats and mail ---------------------------------------------------------

def _chat_activity(c):
    path = c.native.repo.parent / 'chat-activity.json'
    return path, json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def cmd_chat(c, a):
    if not a or a[0] == "list":
        if isinstance(c, DoltSession):
            _, activity = _chat_activity(c)
            columns = ('name', 'subject', 'startedAt', 'lastSeen')
            rows = [dict(row) for row in c.execute('SELECT name, subject, startedAt FROM chats')]
            for row in rows:
                row['lastSeen'] = activity.get(row['name'], row['startedAt'])
            table(Row(row, columns) for row in sorted(rows, key=lambda row: row['lastSeen'] or '', reverse=True))
        else:
            table(c.execute("SELECT name, subject, startedAt, lastSeen FROM chats ORDER BY lastSeen DESC"))
        return
    if a[0] == "start":
        name, subject = a[1], (a[2] if len(a) > 2 else "")
        # A chat name is both a folder and owner ID. Without validation, ../x creates folders
        # outside the journal; Chat-A and chat-a create two rows for one Windows folder.
        if not re.match(r"^[a-z0-9][a-z0-9._-]*$", name):
            raise SystemExit('chat name: lowercase Latin letters, digits and hyphens (chat-restructure)')
        # The chat workspace separates its one-off report.md from reusable knowledge.
        # The catalog indexes knowledge\ alongside projects\<id>\knowledge;
        # move mature knowledge there. Frames and drafts stay in local.
        for d in (P.chats / name, P.chats / name / "knowledge", P.local_chats / name):
            d.mkdir(parents=True, exist_ok=True)
        rep = P.chats / name / "report.md"
        if not rep.exists():
            rep.write_text("# %s\n\nTags: отчёт\n\n%s\n" % (name, subject), encoding="utf-8")
        timestamp = now()
        if isinstance(c, DoltSession):
            path, activity = _chat_activity(c)
            c.execute("INSERT INTO chats (name, subject, startedAt) VALUES (?,?,?) ON DUPLICATE KEY UPDATE "
                      "subject = COALESCE(NULLIF(VALUES(subject), ''), chats.subject)", (name, subject, timestamp))
            c.commit()
            activity[name] = timestamp
            atomic_write(path, json.dumps(activity, ensure_ascii=False, sort_keys=True) + '\n')
        else:
            c.execute("INSERT INTO chats (name, subject, startedAt, lastSeen) VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                      "lastSeen = excluded.lastSeen, subject = COALESCE(NULLIF(excluded.subject, ''), subject)",
                      (name, subject, timestamp, timestamp))
            c.commit()
        print('workspace: %s\ndrafts:    %s' % (P.chats / name, P.local_chats / name))
        cmd_msg(c, ["inbox", name]); cmd_runs(c, [name]); return
    print(cmd_chat.__doc__ or 'chat start <name> "<task>" | chat list')


def cmd_msg(c, a):
    if not a:
        print('msg send|task <sender> <recipient> "<subject>" ["<body>"] ["<reference>"] | msg inbox <chat> | msg read <id> [chat] | msg reply <id> <sender> "<reply>" [kind] [reference] | msg thread <id>'); return
    payload = {}
    if a[0].startswith("@"):
        payload = load_json_arg(a[0]); a = ["send", payload.get("from", "chat"), payload.get("to", "*"), payload.get("subject", ""), payload.get("body", ""), payload.get("ref", "")]
    if a[0] in ("send", "task", "reply"):
        if len(a) < 4:
            raise SystemExit('a message requires recipients and text; help: ledger.py msg')
        reply_to, thread = None, None
        if a[0] == "reply":
            parent = c.execute("SELECT * FROM messages WHERE id=?", (int(a[1]),)).fetchone()
            if not parent:
                raise SystemExit('the message being replied to does not exist')
            sender, body = a[2:4]
            if parent["recipient"] != "*" and sender not in (parent["sender"], parent["recipient"]):
                raise SystemExit('a reply must come from a thread participant: sender or recipient')
            recipient = parent["recipient"] if sender == parent["sender"] else parent["sender"]
            subject = parent["subject"]
            kind, ref = (a[4] if len(a) > 4 else "result"), (a[5] if len(a) > 5 else "")
            reply_to, thread = parent["id"], parent["threadId"] or parent["id"]
        else:
            sender, recipient, subject = a[1:4]
            body, ref = (a[4] if len(a) > 4 else ""), (a[5] if len(a) > 5 else "")
            kind = "task" if a[0] == "task" else payload.get("kind", "info")
        if kind not in ("info", "task", "accepted", "result", "error"):
            raise SystemExit('message kind: info, task, accepted, result, error')
        mid = insert_row(c, "messages", ("at", "sender", "recipient", "subject", "body", "threadId", "replyTo", "kind", "ref"),
                         (now(), sender, recipient, subject, body, thread, reply_to, kind, ref))
        c.commit(); print('message %d: %s -> %s (%s)' % (mid, sender, recipient, kind))
    elif a[0] == "inbox":
        me = a[1] if len(a) > 1 else "*"
        table(c.execute("SELECT m.id, m.at, m.sender, m.kind, m.replyTo, m.subject, substr(m.body, 1, 80) AS body FROM messages m "
                        "WHERE (m.recipient = ? OR m.recipient = '*') AND m.readAt IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM message_reads r WHERE r.msgId = m.id AND r.chat = ?) "
                        "ORDER BY m.at, m.id", (me, me)))
    elif a[0] == "read":
        mid = int(a[1])
        who = a[2] if len(a) > 2 else ""
        r = c.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
        if not r:
            print('message not found'); return
        if who and r["recipient"] not in ("*", who):
            raise SystemExit('only the message recipient can mark it read')
        print("%s  %s -> %s (%s)\n%s\n\n%s%s" % (r["at"], r["sender"], r["recipient"], r["kind"], r["subject"], r["body"], '\nReference: ' + r["ref"] if r["ref"] else ""))
        if who:
            sql = ("INSERT INTO message_reads (msgId, chat, at) VALUES (?,?,?) ON DUPLICATE KEY UPDATE at = message_reads.at"
                   if isinstance(c, DoltSession) else "INSERT OR IGNORE INTO message_reads (msgId, chat, at) VALUES (?,?,?)")
            c.execute(sql, (mid, who, now()))
        if r["recipient"] != "*":
            c.execute("UPDATE messages SET readAt = ? WHERE id = ?", (now(), mid))
        elif not who:
            # A broadcast cannot be marked read for everyone; require the reader's name.
            print('(broadcast: remove it from your inbox with msg read %d <chat-name>)' % mid)
        c.commit()
    elif a[0] == "thread":
        row = c.execute("SELECT id, threadId FROM messages WHERE id=?", (int(a[1]),)).fetchone()
        if not row:
            raise SystemExit('message not found')
        root = row["threadId"] or row["id"]
        table(c.execute("SELECT id, at, sender, recipient, kind, replyTo, subject, body, ref FROM messages WHERE id=? OR threadId=? ORDER BY at,id", (root, root)))
    else:
        raise SystemExit('unknown mail command; help: ledger.py msg')


# --- search -----------------------------------------------------------------

def fresh_catalog() -> None:
    """Reuse only an identical scoped inventory; rebuild on deletions/config/content changes.

    A failed rebuild leaves the old database intact but does not serve stale search cards.
    """
    import catalog
    if catalog.uses_direct_catalog():
        return
    if not catalog.catalog_is_current(P.index_data / 'search.db'):
        r = subprocess.run([sys.executable, str(P.admin_tools / "catalog.py")], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError('catalog rebuild failed; stale search results withheld: ' + (r.stderr.strip().splitlines() or ['?'])[-1])
        if not catalog.catalog_is_current(P.index_data / 'search.db'):
            raise RuntimeError('source inventory changed while rebuilding catalog; retry')


def cmd_find(c, a):
    """find <tag> [<tag>...] [--all] - matching project entries in descending weight order.

    Tags provide selection weights. Describe the task with tags, find candidates,
    then read interfaces and descriptions for the selected entries. Partial matches
    are useful: a tool matching three of four tags can be the best candidate.
    The weight column counts matched tags; --all requires every requested tag.
    """
    if direct(P.repo_project):
        import catalog
        return catalog.query_catalog('find', a)
    fresh_catalog()
    strict = "--all" in a
    a = [x for x in a if x != "--all"]
    if not a:
        table(c.execute("SELECT tag, COUNT(*) AS n FROM tags GROUP BY tag ORDER BY 2 DESC"))
        return
    import catalog
    dictionary = catalog.tag_dictionary()
    wanted = []
    for raw in a:
        result = dictionary.resolve(raw)
        if result.status == 'ambiguous':
            raise ValueError('ambiguous tag: ' + json.dumps(result.to_dict(), ensure_ascii=False))
        wanted.append(result.canonical_id if result.status == 'resolved' else raw.strip().lower())
    wanted = list(dict.fromkeys(wanted))
    ph = ",".join("?" * len(wanted))
    having = ("HAVING COUNT(DISTINCT t.tag) = %d " % len(wanted)) if strict else ""
    # Use paths from the чат-проект root, as search does; read a hit directly (or use card for a tool).
    top = P.repo.name if P.repo.name.startswith("wt-") else "wt-" + P.repo.name
    table(c.execute(
        "SELECT t.kind, t.name, COUNT(DISTINCT t.tag) || '/' || ? AS \u0432\u0435\u0441, "
        "group_concat(DISTINCT t.tag) AS \u0441\u043e\u0432\u043f\u0430\u043b\u043e, "
        "COALESCE(? || '/' || replace(d.path, '\\', '/'), 'card ' || t.name) AS \u043f\u0443\u0442\u044c, "
        "COALESCE(x.summary, d.summary, '') AS summary "
        "FROM tags t "
        "LEFT JOIN tools x ON t.kind = '\u0438\u043d\u0441\u0442\u0440\u0443\u043c\u0435\u043d\u0442' AND x.name = t.name "
        "LEFT JOIN docs d ON d.kind = t.kind AND d.name = t.name "
        "WHERE t.tag IN (%s) GROUP BY t.kind, t.name %s"
        "ORDER BY COUNT(DISTINCT t.tag) DESC, t.kind, t.name" % (ph, having),
        (len(wanted), top, *wanted)), 60)


def cmd_tags(c, a):
    if direct(P.repo_project):
        import catalog
        return catalog.query_catalog('tags', a)
    fresh_catalog()
    where, params = "", ()
    if a:
        q = "%" + a[0].strip().lower().replace("\u0451", "\u0435") + "%"; where = "WHERE ulower(v.tag) LIKE ? OR ulower(v.meaning) LIKE ? OR ulower(v.stems) LIKE ?"; params = (q, q, q)
    table(c.execute("SELECT v.tag, v.meaning, COALESCE(u.n, 0) AS used, v.stems FROM tag_vocab v "
                    "LEFT JOIN (SELECT tag, COUNT(*) n FROM tags GROUP BY tag) u ON u.tag = v.tag " + where + " ORDER BY used DESC, v.tag", params))


def cmd_tag(c, a):
    """tag resolve <term> [--sense ID] [--parent ID]: JSON, without rebuilding or writing."""
    import argparse
    import catalog
    parser = argparse.ArgumentParser(prog='ledger.py tag')
    parser.add_argument('action', choices=['resolve'])
    parser.add_argument('term')
    parser.add_argument('--sense')
    parser.add_argument('--parent')
    args = parser.parse_args(a)
    dictionary = catalog.tag_dictionary()
    result = dictionary.resolve(args.term, sense_id=args.sense, parent=args.parent)
    print(json.dumps({**result.to_dict(), 'dictionaryFingerprint':dictionary.fingerprint,
                      'aliasConflicts':dictionary.alias_conflicts}, ensure_ascii=False))


def cmd_tool(c, a):
    fresh_catalog()
    if not a:
        if direct(P.repo_project):
            import catalog
            return catalog.query_catalog('tool', a)
        table(c.execute("SELECT name, kind, params, summary FROM tools WHERE deprecated=0 ORDER BY name LIMIT 30"))
        return
    import search_engine
    terms = search_engine.query_terms(' '.join(a))
    shown = 0
    def interface_path(path):
        return path.endswith(('.py', '.ps1', '.sh', 'external-profiles.json')) or 'SKILL.md' in path or '/extensions/' in path
    for path, line, head, body, snippet in search_rows(P.index_data / 'search.db', terms, body_limit=30, body_filter=interface_path):
        if interface_path(path):
            print('%s:%s  %s\n    %s' % (path, line, head, snippet))
            shown += 1
            if shown >= 30: break


def header_of(path: Path, text: str | None = None) -> str:
    """Tool header: the .py docstring or leading .ps1/.sh comments."""
    if text is None:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return ""
    if path.suffix == ".py":
        try:
            return (ast.get_docstring(ast.parse(text)) or "").strip()
        except (SyntaxError, ValueError):
            return ""
    lines, block = [], False
    for line in text.splitlines():
        s = line.strip()
        if block:
            if s.startswith("#>"):
                break
            lines.append(line.rstrip())
        elif s.startswith("<#"):
            block = True
            lines.append(s[2:].strip())
        elif s.startswith("#!") and not lines:
            continue
        elif s.startswith("#"):
            lines.append(re.sub(r"^\s*# ?", "", line.rstrip()))
        elif s:
            break
        elif lines:
            lines.append("")
    return "\n".join(lines).strip()


def tool_path(name: str) -> Path:
    """Catalog name -> file: infrastructure/admin/... is shared, index/... is the project index; otherwise use project tools."""
    for prefix, base in (("infrastructure/admin/", P.admin_tools), ("infrastructure/deploy/", P.deploy_tools), ("index/", P.index)):
        if name.startswith(prefix):
            return base / name[len(prefix):]
    return P.tools / name


def cmd_card(c, a):
    """card <name> - complete tool header: purpose, commands and pitfalls."""
    if direct(P.repo_project):
        import catalog
        return catalog.query_catalog('card', a)
    q = a[0].strip().lower().replace("\\", "/")
    names = [r[0] for r in c.execute("SELECT name FROM tools WHERE deprecated = 0 AND name LIKE ? ORDER BY name",
                                    ("%" + q + "%",))]
    return print_card(q, names)


def print_card(q, names):
    def base(s):
        return re.sub(r"\.(py|ps1|sh)$", "", s.lower().rsplit("/", 1)[-1])
    same = [n for n in names if n.lower() == q] or [n for n in names if base(n) == base(q)] or names
    if len(same) != 1:
        print('for "%s": %s' % (q, 'matches: ' + ", ".join(same) if same else 'no tools found: ledger.py tool <word>'))
        return
    path = tool_path(same[0])
    text = header_of(path)
    print(text or '(no header)')
    n = len(path.read_text(encoding="utf-8-sig", errors="replace").splitlines()) if path.exists() else 0
    try:
        where = "wt-ai-project-meta/" + path.relative_to(P.repo).as_posix()
    except ValueError:
        where = str(path)
    print('\n-- %s: source %s, %d lines; read it when editing' % (same[0], where, n))


# Query stop words (П33, 30.09.2026: a question about a rejected push matched only one section).
import search_engine
STOP = search_engine.STOP


def stem(w: str) -> str:
    """Compatibility facade; normalization is shared with the indexed document channel."""
    return search_engine.normalize(w)


def _search_rows(s, stems, *, hydrate=True, body_limit=None, body_filter=None):
    return search_engine.candidates(s, stems, hydrate=hydrate, body_limit=body_limit, body_filter=body_filter)


def search_snapshot(db: Path, stems: list[str], *, hydrate=True) -> tuple:
    """Read sections and fingerprints from one index version, even during a concurrent rebuild."""
    if direct(P.repo_project):
        import catalog
        return catalog.search_direct(stems, hydrate=hydrate)
    with closing(sqlite3.connect(str(db))) as s:
        s.execute("BEGIN")
        try:
            snapshots = dict(s.execute("SELECT path,sha256 FROM source_snapshots"))
        except sqlite3.OperationalError:
            snapshots = {}
        return snapshots, _search_rows(s, stems) if hydrate else _search_rows(s, stems, hydrate=False)


def search_rows(db: Path, stems: list[str], *, body_limit=None, body_filter=None) -> list:
    """One read query against the derived index; always close the connection."""
    if direct(P.repo_project):
        import catalog
        return catalog.search_direct(stems, body_limit=body_limit, body_filter=body_filter)[1]
    with closing(sqlite3.connect(str(db))) as s:
        s.execute('BEGIN')
        return _search_rows(s, stems, body_limit=body_limit, body_filter=body_filter)


def cmd_search(c, a):
    """Search scoped knowledge and static interfaces with multichannel ranking before output limits."""
    fresh_catalog()
    stems = search_engine.query_terms(' '.join(a))
    db = P.index_data / 'search.db'
    if not direct(P.repo_project) and not db.is_file():
        raise ValueError('search index missing; rebuild catalog')
    rows = search_rows(db, stems, body_limit=12)
    candidate_count = len(rows)
    hits = rows[:12]
    if c is None:
        with closing(connect()) as database:
            _search_decisions(database, stems)
    else:
        _search_decisions(c, stems)
    for path, line, head, body, snippet in hits:
        print('%s:%s  %s' % (path, line, head[:120]))
        print('    ' + snippet)
    print('found: %d; ranked candidates: %d; read exact source spans for detail' % (len(hits), candidate_count))


def _search_decisions(c, stems):
    try:                                        # Show owner decisions from the database before sections.
        query = "SELECT id, at, goal, text, status, ref FROM decisions WHERE status IN ('accepted','legacy') ORDER BY at DESC"
        decision_rows = c.execute(query).fetchall()
        import catalog
        dictionary = getattr(stems, 'dictionary', None) or catalog.tag_dictionary()
        expanded = search_engine.groups(stems, dictionary)
        aliases = search_engine.patterns(dictionary)
        scored_decisions = []
        for rank, (decision_id, at, goal, text, status, ref) in enumerate(decision_rows):
            normalized = {search_engine.normalize(w) for w in search_engine.words((text or '') + ' ' + (ref or ''))}
            normalized |= {'@word:' + w for w in search_engine.words((text or '') + ' ' + (ref or ''))}
            normalized |= search_engine.concepts((text or '') + ' ' + (ref or ''), aliases)
            coverage = sum(bool(group & normalized) for _, _, group in expanded)
            if coverage: scored_decisions.append((-coverage, rank, decision_id, at, goal, text, status))
        dec = [r[2:] for r in sorted(scored_decisions)[:5]]
    except sqlite3.Error:
        dec = []
    for decision_id, at, goal, text, status in dec:
        issues = decision_store.audit(c, decision_id)
        label = 'disputed record, review required' if issues else 'accepted decision' if status == "accepted" else 'historical record, status not verified'
        print("%s %s%s: %s" % (label, (at or "")[:10], " (" + goal + ")" if goal else "", text[:200]))


# verify accepts exact read-only command forms. Checks arrive from other machines/main without review;
# validate the entire form, not a word among arguments (30.09.2026 review: `git remote rename origin show`,
# `git sparse-checkout set list`, `git ls-remote --upload-pack=<program>`, `sort -ro`, `db-export.py --check
# --restore` used to pass).
GIT_READ = {"log", "show", "ls-tree", "ls-files", "grep", "status", "rev-list", "rev-parse", "diff", "cat-file",
            "merge-base", "ls-remote", "branch", "for-each-ref", "sparse-checkout", "config", "describe", "remote",
            "worktree"}
GIT_WRITE_FLAGS = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy", "--output", "--set-upstream-to",
                   "--unset-upstream", "--edit-description", "--track", "--force", "-f"}
# Flags that execute a program or write a file are forbidden in every subcommand.
GIT_RUN_FLAGS = ("--upload-pack", "--receive-pack", "--exec", "--output", "--open-files-in-pager", "--ext-diff",
                 "--textconv")
CONFIG_READ = {"--get", "--get-all", "--get-regexp", "--list", "-l", "--local", "--global", "--system",
               "--show-origin", "--show-scope", "--name-only", "--null", "-z", "--type", "--default"}
SCRIPT_READ = {"ledger.py": {"search", "find", "tool", "card", "tags", "runs", "journal", "tasks", "task-stats",
                             "decisions"},
               "tokens.py": None, "claude_tokens.py": None, "branches.py": {"status"}, "db-export.py": {"--check"},
               "paths.py": None}
SCRIPT_WRITE = {"--push", "--delete", "--restore", "--import", "--write", "--apply"}
PLAIN_READ = {"ls", "wc", "grep", "head", "tail", "cat", "test", "sort", "uniq"}
BRANCH_LIST = {"--list", "-l", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
CHECK_RE = re.compile(r"\u041f\u0440\u043e\u0432\u0435\u0440\u043a[\u0430\u0438][^:`]{0,40}:\s*")


def verify_refuse(argv: list) -> str:
    """Return the reason to refuse a command; an empty string means it only reads."""
    if not argv:
        return "empty"
    prog = Path(argv[0]).name.lower()
    if prog == "git":
        rest = argv[1:]
        while rest and rest[0] == "-C" and len(rest) > 1:
            rest = rest[2:]
        if rest and rest[0].startswith("-") and rest[0] != "--no-pager":
            return 'git option before the command (-c can configure programs)'
        rest = [x for x in rest if x != "--no-pager"]
        sub, args = (rest[0] if rest else ""), rest[1:]
        flags = {x.split("=", 1)[0] for x in args if x.startswith("-")}
        if sub not in GIT_READ:
            return 'git %s is not allowlisted' % sub
        if any(x.startswith(GIT_RUN_FLAGS) for x in args) or (sub == "ls-remote" and "-u" in flags):
            return 'git option executes a program or writes a file'
        if sub == "grep" and any(x.startswith("-O") for x in args):
            return 'git grep -O executes a program'
        if sub == "branch":
            if flags & GIT_WRITE_FLAGS or flags - {"-a", "-r", "-v", "-vv", "--all", "--remotes", "--show-current",
                                                   "--no-color", "--format", "--sort"} - BRANCH_LIST:
                return 'git branch is not a listing'
            if [x for x in args if not x.startswith("-")] and not BRANCH_LIST & flags:
                return 'git branch with a name creates a branch'
        if sub in ("sparse-checkout", "worktree") and args[:1] != ["list"] or sub == "sparse-checkout" and args[1:] \
                or sub == "worktree" and set(args[1:]) - {"--porcelain", "-v", "--verbose", "-z"}:
            return '%s - only list is allowed' % sub
        if sub == "remote" and not (set(args) <= {"-v", "--verbose"} or args[:1] == ["get-url"] and len(args) <= 3
                                    or args[:1] == ["show"] and len(args) <= 3 and set(args[1:]) - {"-n"}):
            return 'git remote - only -v, get-url, show <name>'
        if sub == "config" and (flags - CONFIG_READ or not flags & {"--get", "--get-all", "--get-regexp", "--list", "-l"}):
            return 'git config - read-only options (--get, --list)'
        return ""
    if prog in ("python", "python3", "py"):
        script = Path(argv[1]).name if len(argv) > 1 else ""
        if script not in SCRIPT_READ:
            return '%s is not allowlisted' % (script or 'python without a script')
        modes = SCRIPT_READ[script]
        if modes is not None and (argv[2] if len(argv) > 2 else "") not in modes:
            return '%s: mode is not read-only' % script
        if script == "db-export.py" and argv[2:] != ["--check"]:
            return 'db-export.py - only --check'
        if SCRIPT_WRITE & {x.split("=", 1)[0] for x in argv}:
            return 'write option'
        return ""
    if prog == "claude":
        return "" if argv[1:] == ["--version"] else 'claude - only --version'
    if prog == "sort" and any(x.startswith(("--output", "--compress-program", "--temporary-directory"))
                              or re.fullmatch(r"-[A-Za-z]*[oT][A-Za-z]*.*", x) and not x.startswith("--")
                              for x in argv[1:]):
        return 'sort -o writes a file; --compress-program executes a program'
    if prog == "uniq" and len([x for x in argv[1:] if not x.startswith("-")]) > 1:
        return 'uniq writes to its second file'
    if prog == "tail" and any(re.fullmatch(r"-[A-Za-z]*[fF].*", x) or x.startswith("--follow") for x in argv[1:]):
        return 'tail -f does not terminate'
    return "" if prog in PLAIN_READ else '%s is not allowlisted' % prog


def verify_checks(path: Path) -> list:
    """File checks: (line, command, expectations, machine). Legacy expectation kinds
    are retained as parser identifiers. The legacy input format names a check,
    a backtick-quoted command, an arrow and expected output, optional exclusions
    or an empty-output marker. PC/cloud annotations restrict the check to that machine."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out, i = [], 0
    while i < len(lines):
        m = CHECK_RE.search(lines[i])
        if not m:
            i += 1
            continue
        start, text, j = i + 1, lines[i][m.end():], i + 1
        while j < len(lines) and lines[j].strip() and not re.match(r"\s*(- |#|\||\d+\. )", lines[j]) \
                and not CHECK_RE.search(lines[j]):
            text += " " + lines[j].strip()
            j += 1
        for part in text.split(";"):
            ticks = re.findall(r"`([^`]+)`", part)
            if not ticks or part.strip().find("`") > 2:
                continue                        # Prose before the command is an explanation, not a check.
            want = []
            if "→" in part:
                tail = part.split("→", 1)[1].lstrip()
                if tail.startswith("\u043f\u0443\u0441\u0442\u043e"):
                    want.append(("\u043f\u0443\u0441\u0442\u043e", ""))
                while True:                     # Expectations follow the arrow; subsequent text is prose.
                    m2 = re.match(r"(\u0431\u0435\u0437\s+|\u043d\u0435\u0442\s+)?`([^`]+)`\s*(?:,\s*|\u0438\s+)?", tail)
                    if not m2:
                        break
                    want.append(("\u043d\u0435\u0442" if m2.group(1) else "\u0435\u0441\u0442\u044c", m2.group(2)))
                    tail = tail[m2.end():]
            where = "\u041f\u041a" if "(\u043d\u0430 \u041f\u041a)" in part else "\u043e\u0431\u043b\u0430\u043a\u043e" if "(\u0432 \u043e\u0431\u043b\u0430\u043a\u0435)" in part else ""
            out.append((start, ticks[0], [(k, t.replace("<id>", P.project_id or "<id>")) for k, t in want], where))
            if "→" in part and re.match(r"(\u043f\u0443\u0441\u0442\u043e)?\s*(\((\u043d\u0430 \u041f\u041a|\u0432 \u043e\u0431\u043b\u0430\u043a\u0435)\))?\s*\.(\s|$)", tail):
                break                           # A period after expectations ends the check; subsequent text is prose.
        i = j
    return out


def verify_argv(stage: str) -> tuple:
    """One check command -> (argv, refusal reason). A script without python
    (`tokens.py calls`) is resolved in infrastructure\\admin\\tools or project tools."""
    try:
        argv = shlex.split(stage.replace("<id>", P.project_id or "<id>"))
    except ValueError as e:
        return [], str(e)
    if argv and argv[0].endswith(".py") and not Path(argv[0]).is_absolute():
        where = next((d / Path(argv[0]).name for d in (P.admin_tools, P.deploy_tools, P.repo_project / "tools")
                      if (d / Path(argv[0]).name).is_file()), None)
        if not where:
            return [], '%s does not exist in this project' % argv[0]
        argv = ["python", str(where)] + argv[1:]
    why = verify_refuse(argv)
    if not why and Path(argv[0]).name.lower() in ("python", "python3", "py"):
        argv[0] = sys.executable
    return argv, why


def verify_run(cmd: str, want: list) -> tuple:
    """(result, explanation): + matches, x mismatches, ? has no expectation, - was not run.
    Allow `a | grep b` and `a && b` only if every command is allowlisted."""
    bare = cmd.replace("<id>", "")
    if "<" in bare or re.search(r"[;$>`]|(?<![&|])&(?!&)", bare):
        return "-", 'template or redirection'
    cwd = P.project if "wt-" in cmd else P.repo
    got = ""
    for link in cmd.split("&&"):
        data = None
        stages = link.split("|")
        for n, stage in enumerate(stages):
            argv, why = verify_argv(stage.strip())
            if why:
                return "-", why
            try:
                r = subprocess.run(argv, cwd=str(cwd), input=data, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=60)
            except (OSError, subprocess.TimeoutExpired) as e:
                return "x", 'command failed: %s' % e
            data = r.stdout + (r.stderr if n == len(stages) - 1 else "")
        got += (data or "")
    got = got.strip()
    if not want:
        return "?", (got.splitlines() or ['(empty)'])[0][:120]
    for kind, t in want:
        if (kind == "\u043f\u0443\u0441\u0442\u043e" and got) or (kind == "\u0435\u0441\u0442\u044c" and t not in got) or (kind == "\u043d\u0435\u0442" and t in got):
            return "x", 'expected %s%s; output: %s' % ({"\u0435\u0441\u0442\u044c": "", "\u043d\u0435\u0442": 'without ', "\u043f\u0443\u0441\u0442\u043e": "empty"}[kind],
                                                    "«%s»" % t if t else "", " ".join(got.split())[:160] or '(empty)')
    return "+", ""


def verify_targets(a: list) -> list:
    names = [x for x in a if not x.startswith("-")]
    if not names:
        return sorted((P.repo_project / "knowledge").glob("*.md")) + sorted(P.admin_knowledge.glob("*.md")) + sorted(P.deploy_knowledge.glob("*.md"))
    out = []
    for n in names:
        cands = [Path(n), P.project / n, P.repo / n, P.repo_project / "knowledge" / (n + ".md"),
                 P.admin_knowledge / (n + ".md"), P.deploy_knowledge / (n + ".md")]
        hit = next((c for c in cands if c.is_file()), None)
        if not hit:
            raise SystemExit('knowledge file not found: %s' % n)
        out.append(hit)
    return out


SOURCE_RE = re.compile(r"\u041f\u0440\u043e\u0432\u0435\u0440\u043a[\u0430\u0438][^:`]{0,40}:|\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a:|\u0412\u0438\u0434\u043d\u043e \u0431\u044b\u043b\u043e \u043f\u043e")


def unchecked() -> list:
    """Project knowledge sections (projects/<id>/knowledge/*.md except tags.md)
    added or changed since the last commit without a legacy check/source marker.
    Return file and section labels. The Stop hook tells the model these sections
    need checks alongside new knowledge in every project (П34, 30.09.2026)."""
    rel = "projects/%s/knowledge" % P.project_id
    git = lambda *x: subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(P.repo)] + list(x), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace").stdout
    new = set(git("ls-files", "--others", "--exclude-standard", "--", rel).split())
    changed = {}                                # File -> changed line numbers (None means a new file).
    for f in new:
        changed[f] = None
    cur = ""
    for line in git("diff", "-U0", "HEAD", "--", rel).splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else ""
        m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if cur and m:
            start, n = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            changed.setdefault(cur, set()).update(range(start, start + max(n, 1)))
    out = []
    for f, rows in sorted(changed.items()):
        path = P.repo / f
        if not f.endswith(".md") or path.name == "tags.md" or not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        heads = [i for i, l in enumerate(lines, 1) if l.startswith("## ")] + [len(lines) + 1]
        for h, nxt in zip(heads, heads[1:]):
            body = "\n".join(lines[h - 1:nxt - 1])
            if (rows is None or rows & set(range(h, nxt))) and not SOURCE_RE.search(body):
                out.append("%s «%s»" % (f, lines[h - 1][3:].strip()))
    return out


def cmd_verify(c, a):
    """verify [<entity|file>...] [-v] - run legacy knowledge checks and identify mismatches (30.09.2026, П25).
    verify --unchecked - new or changed project knowledge sections without checks or sources (П34)."""
    if "--unchecked" in a:
        for line in unchecked():
            print(line)
        return
    bad = 0
    for path in verify_targets(a):
        checks = verify_checks(path)
        # A malformed legacy check with a command is invisible to verify; counts excluding it overstated
        # coverage (30.09.2026 review).
        seen = {ln for ln, *_ in checks}
        loose = [i for i, l in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
                 if re.search(r"\u041f\u0440\u043e\u0432\u0435\u0440\u043a[\u0430\u0438]", l) and "`" in l and i not in seen]
        if not checks and not loose:
            continue
        cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
        res = [(ln, cmd) + (("-", 'only ' + where) if where and (where == "\u043e\u0431\u043b\u0430\u043a\u043e") != cloud else verify_run(cmd, want))
               for ln, cmd, want, where in checks]
        n = {k: sum(1 for r in res if r[2] == k) for k in "+x?-"}
        rel = ((P.repo.name if P.repo.name.startswith("wt-") else "wt-" + P.repo.name) + "/"
               + path.relative_to(P.repo).as_posix()) if P.repo in path.parents else str(path)
        print('%s: %d of %d checks with expectations match; without expectations %d; not run %d%s'
              % (rel, n["+"], n["+"] + n["x"], n["?"], n["-"],
                 '; malformed %d (lines %s)' % (len(loose), ", ".join(map(str, loose[:12]))) if loose else ""))
        for ln, cmd, mark, why in res:
            if mark == "x" or "-v" in a and mark != "+":
                print("  %s :%d `%s` - %s" % ({"x": 'MISMATCH', "?": 'no expectation', "-": 'not run'}[mark],
                                             ln, cmd[:80], why))
        bad += n["x"]
    if bad:
        print('mismatches: %d - correct the fact in its entity file (entity-knowledge skill) or its check' % bad)
        sys.exit(1)


def cmd_sql(c, a):
    if not a:
        raise SystemExit('sql "SELECT ..." - a query is required')
    cur = c.diagnostic(a[0]) if isinstance(c, DoltSession) else c.execute(a[0])
    if cur.description is not None:
        table(cur)
    else:
        # Without commit, closing silently rolled back writes while the zero-total message appeared successful.
        c.commit()
        print('rows changed: %d' % cur.rowcount)


def cmd_init(c, a):
    print('tables ready: %s' % (c.native.repo if isinstance(c, DoltSession) else P.db))


CMDS = {"init": cmd_init, "journal-add": cmd_journal_add, "journal": cmd_journal, "task": cmd_task, "tasks": cmd_tasks,
        "task-stats": cmd_task_stats, "runs": cmd_runs, "run-set": cmd_run_set, "chat": cmd_chat, "msg": cmd_msg,
        "find": cmd_find, "tags": cmd_tags, "tag": cmd_tag, "tool": cmd_tool, "card": cmd_card, "search": cmd_search,
        "sql": cmd_sql, "verify": cmd_verify,
        "decide": cmd_decide, "decisions": cmd_decisions, "decision": cmd_decision}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in CMDS:
        print(__doc__); sys.exit(1)
    try:
        cmd, args = sys.argv[1], sys.argv[2:]
        if cmd == 'decision' and args[:1]==['propose'] and len(args)>=4 and direct(P.repo_project):
            from task_journal import proposal
            result = proposal(P.repo,P.project_id,args[1],args[2],args[5] if len(args)>5 else '',
                              args[4] if len(args)>4 else None)
            if result:
                print('proposal recorded: %s (proposed)' % result['decisionId'])
                sys.exit(0)
        if cmd == 'tag' or direct(P.repo_project) and cmd in {'find', 'tags', 'tool', 'card', 'search', 'verify'}:
            CMDS[cmd](None, args)
        else:
            with closing(connect()) as database:
                CMDS[cmd](database, args)
    except (IndexError, ValueError, RuntimeError) as e:
        # Models call this tool; a traceback instead of usage guidance costs another attempt.
        print('missing or invalid argument (%s). Usage:\n%s' % (e, __doc__))
        sys.exit(2)

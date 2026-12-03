"""Авторские строки базы - текстом, чтобы их держал git.
Теги: хранилище, индекс, инструменты

Базу целиком в git класть нельзя: двоичный файл, переписываемый при каждой пересборке, даст
полную копию на каждый коммит и ни одного читаемого различия. Но в базе лежат две РАЗНЫЕ вещи,
и судьба у них разная:

  производное - то, что генератор соберёт из диска заново. Git тут не нужен;
  авторское   - решения и события: журнал правок, журнал задач, доска передач, реестр чатов,
                почта, каталог. Их не восстановит никакой генератор - и вот их git обязан хранить.

Наборы здесь - только административные, одинаковые в любом чат-проекте. Предметные проект
объявляет сам в projects/<id>/index/db-sets.json теми же ключами:

    "имя": {"sql": "SELECT ...", "key": ["колонка"], "restore": "таблица",
            "mode": "if-empty" | "update", "update": {"set": [...], "match": [...], "where": "..."}}

`restore` без `mode` заливает строки через INSERT OR REPLACE; `if-empty` - только в пустую
таблицу (историю, которую строит генератор, подменять вчерашним снимком нельзя); `update`
возвращает авторские колонки в живую строку, построенную заново, и сообщает, сколько не легло.

Запрос проекта, который не выполнился (нет таблицы, опечатка в колонке), пропускается со строкой
в stderr: иначе одна опечатка в db-sets.json запирает проекту и выгрузку, и коммит - хук зовёт
эту же проверку. Административные наборы при этом выгружаются как обычно.

    python infrastructure/deploy/tools/db-export.py              выгрузить в projects/<id>/index/db-text/
    python infrastructure/deploy/tools/db-export.py --check      проверить, что выгрузка совпадает с базой
    python infrastructure/deploy/tools/db-export.py --restore    залить выгрузку обратно в базу
    python infrastructure/deploy/tools/db-export.py --restore-new   восстановить базу без объектов схемы
                                                 код 4: существующая схема сохранена без восстановления
    python infrastructure/deploy/tools/db-export.py --restore <набор>   вернуть один набор (после пересборки индекса)
    python infrastructure/deploy/tools/db-export.py --restore-since <коммит>   вернуть в базу то, что принесло слияние
                                                 после <коммит> (save.py - после слияния с другой машиной):
                                                 построчно из базы слияния, своей и чужой версии
    python infrastructure/deploy/tools/db-export.py --restore-since <коммит> --preserve-live
                                                 код 5: локальные правки той же строки, восстановление отменено
    python infrastructure/deploy/tools/db-export.py --restore-since <коммит> --preserve-live-merge
                                                  слияние трёх версий с защитой живых строк (save.py)
    python infrastructure/deploy/tools/db-export.py --force      выгрузить, минуя защиту наборов keep (ниже)

Формат - JSON Lines: строка таблицы = строка файла, ключи отсортированы, перевод строки всегда
LF. Поэтому git показывает изменение построчно, а не "переписан весь файл". Схема выгружается
отдельно в schema.sql: по её различиям видно, когда и как менялись представления. Восстановление
начинает с неё: объекты, которых в базе нет, создаются по schema.sql, - иначе база свежей машины
(облачная сессия, восстановление) получала бы только административные таблицы, а первая же
выгрузка переписывала бы schema.sql без бизнес-таблиц и представлений.

Наборы с "keep": true - журналы и реестры, которые ведут и ПК, и облачная сессия: строка из
выгрузки не пропадает. Выгрузка сначала возвращает в базу строки, которые пришли в файл через git
(слияние, pull) и которых в базе нет, - иначе она молча стёрла бы чужую работу. А если таблица
набора в базе пуста, а в файле строки есть, выгрузка отказывает: база не восстановлена, и запись
поверх стёрла бы журнал целиком (--restore, в облаке - init-project.py --cloud).

Наборы if-empty в облачной сессии - копия, а не история. Их таблицы строит пересборка индекса,
а она идёт только на ПК; в облаке таблицу заливает из выгрузки init-project.py --cloud, и дальше
её никто не ведёт. Пропусти облако строки, пришедшие с ПК, - следующая выгрузка записала бы
вчерашнюю копию поверх них (25.09.2026 так пропали строки ПК в таблице одного проекта). Поэтому в облаке такая таблица
перечитывается из выгрузки целиком, когда та ушла вперёд: при --restore, --restore-since и перед
каждой выгрузкой (--check только сообщает). Облако узнаётся по CLAUDE_CODE_REMOTE=true - его ставит
сама облачная сессия. На ПК база - источник правды, там всё по-прежнему.

Читает:  local/index/index.db
Пишет:   projects/<id>/index/db-text/*.jsonl, projects/<id>/index/db-text/schema.sql
"""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import P  # noqa: E402
sys.path.insert(0, str(P.admin_tools))
import schema as admin_schema
from storage_io import atomic_write
from snapshot_io import Batch, verify as verify_snapshot
from extensions import data_sets as validate_data_sets
from timestamps import stamp as utc_stamp

DB = P.db
OUT = P.index / "db-text"
RESTORE_DESTINATION_IN_USE = 4
RESTORE_LIVE_CONFLICT = 5

# Выгружаемое. source - запрос, key - по чему восстанавливать строку.
SETS = {
    "meta_schema": {"sql": "SELECT * FROM _project_meta_schema ORDER BY component",
                    "key": ["component"], "restore": "_project_meta_schema"},
    "journal": {
        "sql": "SELECT * FROM journal ORDER BY id",
        "key": ["id"],
        "restore": "journal",
        "keep": True,
    },
    "tasks": {
        "sql": "SELECT * FROM tasks ORDER BY id",
        "key": ["id"],
        "restore": "tasks",
        "keep": True,
    },
    "runs": {
        "sql": "SELECT * FROM runs ORDER BY folder",
        "key": ["folder"],
        "restore": "runs",
        "keep": True,
    },
    # Реестр чатов и почта между ними: кто когда работал и что кому писал - не восстановит ничто.
    # lastSeen исключён намеренно: он меняется при каждом chat start и делал бы выгрузку
    # отставшей посреди чужого коммита, а восстановлению не нужен.
    "chats": {"sql": "SELECT name, subject, startedAt FROM chats ORDER BY name",
              "key": ["name"], "restore": "chats", "keep": True},
    "decisions": {"sql": "SELECT * FROM decisions ORDER BY id", "key": ["id"], "restore": "decisions", "keep": True},
    "decision_events": {"sql": "SELECT * FROM decision_events ORDER BY id", "key": ["id"], "restore": "decision_events", "keep": True},
    "messages": {"sql": "SELECT * FROM messages ORDER BY id", "key": ["id"], "restore": "messages",
                 "keep": True},
    # Кто какое письмо прочитал: без этого письмо «всем» пропадало у всех после первого читателя.
    "message_reads": {"sql": "SELECT * FROM message_reads ORDER BY msgId, chat",
                      "key": ["msgId", "chat"], "restore": "message_reads", "keep": True},
    # Каталог и теги - производные (их пересобирает tools/catalog.py), но загрузочные:
    # чтобы найти инструмент, который пересоберёт каталог, нужен каталог. Поэтому они
    # версионируются, и карточка инструмента ложится в тот же коммит, что и сам инструмент.
    "tools": {"sql": "SELECT * FROM tools ORDER BY name", "key": ["name"], "restore": "tools"},
    "docs":  {"sql": "SELECT * FROM docs ORDER BY kind, name", "key": ["kind", "name"], "restore": "docs"},
    "tags":  {"sql": "SELECT * FROM tags ORDER BY kind, name, tag", "key": ["kind", "name", "tag"],
              "restore": "tags"},
}


# Наборы предметной области проект объявляет сам, не правя admin: projects/<id>/index/db-sets.json
# с теми же ключами (sql, key, restore, mode). Так второй проект не тянет за собой чужие таблицы.
_extra = P.index / "db-sets.json"
PROJECT_SET_ERRORS = []
PROJECT_SETS: set[str] = set()   # наборы проекта; обязательная ошибка блокирует экспорт
if _extra.exists():
    try:
        # ключи с подчёркивания - пояснения для человека, а не наборы
        # набор с именем административного (journal, tools...) его не подменяет
        own = validate_data_sets(json.loads(_extra.read_text(encoding="utf-8-sig")))
        if set(own) & set(SETS):
            raise ValueError("проектный набор не подменяет административный")
        SETS.update(own)
        PROJECT_SETS.update(own)
    except (ValueError, AttributeError) as e:   # ошибка сохраняется и блокирует полный экспорт
        PROJECT_SET_ERRORS.append("db-sets.json не прочитан: " + str(e))

from extensions import enabled as enabled_extensions
extension_sets = enabled_extensions(P.repo_project, P.local, "data-set")
if set(extension_sets) & set(SETS):
    raise ValueError("расширение не подменяет существующий набор данных")
SETS.update(extension_sets)
PROJECT_SETS.update(extension_sets)

# Свободный текст уезжает в git навсегда: ключ, вставленный в письмо или заметку, оттуда
# уже не убрать. Проверка грубая, поэтому это предупреждение, а не отказ.
SECRET_SCAN = ("journal", "tasks", "runs", "messages", "decisions", "decision_events")
# Без слэша и дефиса (иначе путь history/REPORT-80-... считается ключом) и обязательно
# с цифрой: сплошной набор из 32 знаков с цифрами внутри - это ключ, а не слово.
SECRET_RE = re.compile(r"(?<![A-Za-z0-9+=])[A-Za-z0-9+=]{32,}(?![A-Za-z0-9+=])")


def connect() -> sqlite3.Connection:
    # as_uri() кодирует путь: «#» или «%» в имени папки корня обрезали сырой URI, и SQLite открывал
    # рядом новый пустой файл - выгрузка выходила пустой при зелёной проверке (30.09.2026)
    con = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True, timeout=180)
    con.row_factory = sqlite3.Row
    con.execute("BEGIN")  # одна согласованная версия всех таблиц и схемы
    return con


def dump_set(con: sqlite3.Connection, name: str) -> str | None:
    """None означает отсутствующий/ошибочный набор; export проверяет required.

    Обязательный набор блокирует всю новую выгрузку до первой замены файла.
    Допустимый пропуск должен быть явно объявлен required: false.
    """
    lines = []
    try:
        for row in con.execute(SETS[name]["sql"]):
            lines.append(json.dumps(dict(row), ensure_ascii=False, sort_keys=True))
    except sqlite3.Error as e:
        if isinstance(e, sqlite3.OperationalError) and "no such table" in str(e):
            return None
        if name in PROJECT_SETS:
            print("набор проекта %r не выгружен (%s: %s); почини запрос в %s"
                  % (name, e.__class__.__name__, e, _extra), file=sys.stderr)
            return None
        raise
    return "".join(s + "\n" for s in lines)


def dump_schema(con: sqlite3.Connection) -> str:
    rows = con.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
        "ORDER BY type, name")
    out = []
    for r in rows:
        out.append("-- %s %s\n%s;\n" % (r["type"], r["name"], r["sql"].strip()))
    return "\n".join(out)


def write_if_changed(path: Path, text: str) -> bool:
    old = None
    if path.exists():
        old = io.open(path, encoding="utf-8", newline="").read()
    if old == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text)
    return True


def read_rows(path: Path) -> list:
    if not path.exists():
        return []
    with io.open(path, encoding="utf-8") as source:
        return [json.loads(l) for l in source if l.strip()]


def has_table(con, table: str) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (table,)).fetchone())


def cloud_machine() -> bool:
    """Облачная сессия: CLAUDE_CODE_REMOTE=true - его ставит само облако, и по нему же узнают облако
    хуки (init-project.py --cloud --if-remote, claude_autosave.py). idPrefix в local/paths.json признаком не
    служит: с 27.09.2026 его получает и каждая развёртка ПК, и на ПК такая копия перед каждой
    выгрузкой стирала бы свежие строки пересборки."""
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


CLOUD = cloud_machine()


def mirror(name: str) -> bool:
    """Таблица набора на этой машине - только копия выгрузки: набор if-empty в облаке."""
    spec = SETS[name]
    return CLOUD and spec.get("mode") == "if-empty" and bool(spec.get("restore"))


def refresh_mirror(con: sqlite3.Connection, name: str, check_only: bool = False, *, exported=None) -> int:
    """Копию набора - вровень с выгрузкой: если файл ушёл вперёд (слияние, pull с ПК), таблица
    перечитывается из него целиком. Возвращает, сколько строк легло; 0 - трогать было нечего.

    Сравнение идёт той же выгрузкой набора, поэтому con нужен с row_factory = sqlite3.Row.
    Пустой файл копию не стирает: скорее сломана выгрузка, чем опустела таблица ПК.
    """
    path = OUT / (name + ".jsonl")
    table = SETS[name]["restore"]
    rows = read_rows(path) if exported is None else [json.loads(l) for l in exported.split("\n") if l.strip()]
    if not rows or not has_table(con, table):
        return 0
    now = dump_set(con, name)
    if exported is None:
        exported = path.read_bytes().decode("utf-8")
    if now is None or now == exported:
        return 0
    if check_only:
        print("в облаке %s - копия выгрузки, а %s.jsonl ушёл вперёд (пришло через git): "
              "копию перечитает save.py" % (table, name))
        return 0
    cols = list(rows[0].keys())
    con.execute("DELETE FROM %s" % table)
    con.executemany("INSERT INTO %s (%s) VALUES (%s)"
                    % (table, ", ".join(cols), ", ".join("?" * len(cols))),
                    [[r.get(c) for c in cols] for r in rows])
    print("в облаке %s - копия выгрузки ПК: перечитана из %s.jsonl (%d строк)" % (table, name, len(rows)))
    return len(rows)


def refresh_mirrors(check_only: bool) -> None:
    """Перед выгрузкой в облаке: копии наборов if-empty - вровень с файлами. Слияние через save.py
    их уже перечитало (restore), а после git pull мимо него выгрузка иначе записала бы вчерашнюю
    копию поверх строк ПК."""
    names = [n for n in SETS if mirror(n)]
    if not names or not DB.exists():
        return
    con = sqlite3.connect(str(DB), timeout=180)
    con.row_factory = sqlite3.Row
    try:
        for n in names:
            refresh_mirror(con, n, check_only)
        con.commit()
    finally:
        con.close()


def keep_rows(check_only: bool, force: bool) -> tuple:
    """Защита наборов keep. Возвращает (отказ, сколько строк не хватало в базе).

    Строки, которые есть в выгрузке и которых нет в базе, пришли через git - слиянием или pull
    с другой машины. Выгрузка без них стёрла бы чужую работу, поэтому они возвращаются в базу
    (INSERT OR IGNORE: живые строки базы не трогаются). Пустая таблица при непустом файле -
    другое дело: база не восстановлена, и возвращать по строке тут нечего - надо --restore.
    """
    if force or not DB.exists():
        return False, 0
    con = sqlite3.connect(str(DB), timeout=180)
    refused, missing_total = False, 0
    try:
        for name, spec in SETS.items():
            if not spec.get("keep") or not spec.get("restore"):
                continue
            rows = read_rows(OUT / (name + ".jsonl"))
            table = spec["restore"]
            if not rows or not has_table(con, table):
                continue
            if not con.execute("SELECT 1 FROM %s LIMIT 1" % table).fetchone():
                print("ОТКАЗ: в базе таблица %s пуста, а в выгрузке %s.jsonl %d строк - база не "
                      "восстановлена. Выгрузка поверх стёрла бы их: python infrastructure/deploy/tools/db-export.py "
                      "--restore (в облаке: python infrastructure/deploy/tools/init-project.py --cloud)"
                      % (table, name, len(rows)))
                refused = True
                continue
            key = spec["key"]
            have = set(con.execute("SELECT %s FROM %s" % (", ".join(key), table)).fetchall())
            missing = [r for r in rows if tuple(r.get(k) for k in key) not in have]
            if not missing:
                continue
            missing_total += len(missing)
            if check_only:
                print("в %s.jsonl %d строк, которых нет в базе (пришли через git): их вернёт в базу "
                      "save.py \"<что сделал>\"" % (name, len(missing)))
                continue
            cols = list(missing[0].keys())
            before = con.total_changes
            con.executemany("INSERT OR IGNORE INTO %s (%s) VALUES (%s)"
                            % (table, ", ".join(cols), ", ".join("?" * len(cols))),
                            [[r.get(c) for c in cols] for r in missing])
            put = con.total_changes - before
            print("в базу возвращено из выгрузки: %s %d (пришли через git)" % (name, put))
            if put < len(missing):
                print("  не легло %d: их id уже занят другой строкой - сверь %s.jsonl руками"
                      % (len(missing) - put, name))
        con.commit()
    finally:
        con.close()
    return refused, missing_total


def batch():
    work = P.local / "db-export" if DB == P.db and OUT == P.index / "db-text" else None
    return Batch(OUT, work)

def export(check_only: bool = False, force: bool = False) -> int:
    with batch() as transaction:
        return _export(check_only, force, transaction)

def _export(check_only, force, transaction):
    refused, _ = keep_rows(check_only, force)
    if refused and not check_only:
        return 3
    refresh_mirrors(check_only)
    if PROJECT_SET_ERRORS:
        print("INCOMPLETE: " + "; ".join(PROJECT_SET_ERRORS))
        return 3
    con = connect()
    try:
        planned = [(n, dump_set(con, n)) for n in SETS]
        schema_text = dump_schema(con)
    finally:
        con.close()
    missing = [n for n, text in planned if text is None and SETS[n].get("required", n not in {"tools", "docs", "tags"})]
    if missing:
        print("INCOMPLETE: обязательные наборы не выгружены: " + ", ".join(missing))
        return 3
    optional = [n for n, text in planned if text is None]
    if optional:
        print("пропущены необязательные/прежние наборы: " + ", ".join(optional))
    plan = [(OUT / (n + ".jsonl"), text) for n, text in planned if text is not None]
    plan.append((OUT / "schema.sql", schema_text))

    changed = []
    for path, text in plan:
        if check_only:
            old = io.open(path, encoding="utf-8", newline="").read() if path.exists() else None
            if old != text:
                changed.append(path.name)
    if not check_only:
        changed = transaction.write(plan, optional_skipped=optional)

    for path, text in plan:
        if path.stem not in SECRET_SCAN:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if any(any(c.isdigit() for c in t) and any(c.isalpha() for c in t)
                   for t in SECRET_RE.findall(line)):
                print("ВНИМАНИЕ: %s строка %d похожа на ключ или токен - в git это навсегда"
                      % (path.name, i))
                break
    orphans = sorted(p.stem for p in OUT.glob("*.jsonl") if p.stem not in SETS) if OUT.exists() else []
    if orphans:
        print("в выгрузке есть наборы, которых нет в описании (их никто не обновит и не вернёт): "
              + ", ".join(orphans))

    rows = sum(t.count("\n") for p, t in plan if p.suffix == ".jsonl")
    if check_only:
        if changed:
            print("STALE: " + ", ".join(changed))
            return 1
        print("db-text matches the database (%d rows)" % rows)
        return 0
    print("exported %d rows to %s" % (rows, OUT))
    print("changed: " + (", ".join(changed) if changed else "nothing"))
    return 0


def apply_schema(con: sqlite3.Connection, *, strict=False, exported=None) -> list:
    """Создать по schema.sql объекты, которых в базе нет. Существующие не трогаются.

    Выгрузка схемы - те самые тексты CREATE, которые хранит sqlite_master, поэтому созданная
    по ним база выгружает schema.sql байт в байт. Порядок: таблицы, индексы, представления,
    триггеры; представление над другим представлением доходит на следующем круге.
    Служебные sqlite_* не создаются руками: sqlite_sequence заводит AUTOINCREMENT,
    sqlite_stat1 - ANALYZE.
    """
    if exported is None:
        path = OUT / "schema.sql"
        if not path.exists():
            return []
        exported = path.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^-- (\w+) (\S+)\n", exported)[1:]
    objs = [(parts[i], parts[i + 1], parts[i + 2].strip().rstrip(";").strip())
            for i in range(0, len(parts) - 2, 3)]
    # кортежи, а не строки подключения: у restore() row_factory = sqlite3.Row, и Row с кортежем
    # не равен - тогда «нет в базе» выходило про всё, и каждое CREATE падало на «already exists»
    have = {(r[0], r[1]) for r in con.execute("SELECT type, name FROM sqlite_master")}
    order = {"table": 0, "index": 1, "view": 2, "trigger": 3}
    todo = [o for o in sorted(objs, key=lambda o: order.get(o[0], 9))
            if not o[1].startswith("sqlite_") and (o[0], o[1]) not in have]
    made = []
    while todo:
        left = []
        for kind, name, sql in todo:
            try:
                con.execute(sql)
                made.append("%s %s" % (kind, name))
            except sqlite3.Error as e:
                left.append((kind, name, sql, e))
        if len(left) == len(todo):
            for kind, name, _, e in left:
                error = "по schema.sql не создан %s %s: %s" % (kind, name, e)
                if strict:
                    raise RuntimeError(error) from e
                print("  " + error)
            break
        todo = [l[:3] for l in left]
    if any(o[1] == "sqlite_stat1" for o in objs) and ("table", "sqlite_stat1") not in have:
        con.execute("ANALYZE")
    return made


def rows_since(path: Path, since: str) -> list:
    """Строки выгрузки, которых не было в ней в коммите since: то, что принесло слияние."""
    rel = path.relative_to(P.repo).as_posix()
    r = subprocess.run(["git", "-C", str(P.repo), "show", "%s:%s" % (since, rel)],
                       capture_output=True)
    before = set(r.stdout.decode("utf-8").splitlines()) if r.returncode == 0 else set()
    return [json.loads(l) for l in io.open(path, encoding="utf-8")
            if l.strip() and l.rstrip("\n") not in before]


def git_out(*args) -> str:
    r = subprocess.run(["git", "-C", str(P.repo)] + list(args), capture_output=True)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def merge_sides(since: str):
    """(база, чужая сторона) того, что пришло после since: HEAD - слияние, среди родителей которого since
    (чужая - другой родитель), или since - предок HEAD (fast-forward, pull: чужая - HEAD). None - не узнать."""
    mine = git_out("rev-parse", "--verify", since + "^{commit}")
    parents = git_out("rev-list", "--parents", "-n", "1", "HEAD").split()
    if not mine:
        return None
    if len(parents) == 3 and mine in parents[1:]:
        theirs = parents[2] if parents[1] == mine else parents[1]
    elif subprocess.run(["git", "-C", str(P.repo), "merge-base", "--is-ancestor", mine, "HEAD"],
                        capture_output=True).returncode == 0:
        theirs = parents[0] if parents else ""
    else:
        return None
    base = git_out("merge-base", mine, theirs)
    return (base, theirs) if base and theirs else None


STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def stamp(row: dict) -> str:
    """Самая поздняя отметка времени в строке (updatedAt, readAt, at...): по ней видно, чья правка позже."""
    return utc_stamp(row)


def committed_rows(path: Path, key: list, ref: str) -> dict:
    rel = path.relative_to(P.repo).as_posix()
    rows = {}
    for line in git_out("show", "%s:%s" % (ref, rel)).split("\n"):
        if line.strip():
            row = json.loads(line)
            rows[tuple(row.get(k) for k in key)] = row
    return rows


def require_restore_base(since, head):
    if (not since or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", since)
            or git_out("merge-base", since, head) != since):
        raise ValueError("защищённое восстановление требует исходный SHA, который является предком HEAD")


def cloud_exports(since):
    """Pin the previous and incoming exports by immutable Git blob IDs."""
    head = git_out("rev-parse", "--verify", "HEAD^{commit}")
    require_restore_base(since, head)
    rel = OUT.relative_to(P.repo).as_posix()
    command = ["git", "-C", str(P.repo)]
    result = subprocess.run([*command, "status", "--porcelain", "--untracked-files=all", "--", rel],
                            check=True, capture_output=True)
    if result.stdout:
        raise ValueError("незакоммиченные изменения выгрузки; сверь %s с HEAD перед восстановлением" % rel)
    def blobs(ref):
        result = subprocess.run([*command, "ls-tree", "-r", "-z", ref, "--", rel],
                                check=True, capture_output=True)
        objects = {}
        for entry in result.stdout.split(b"\0"):
            if entry:
                metadata, path = entry.split(b"\t", 1)
                objects[path] = metadata.split()[-1].decode("ascii")
        return objects

    return blobs(since), blobs(head)


def exported_blob(oid):
    if oid is None:
        return ""
    result = subprocess.run(["git", "-C", str(P.repo), "cat-file", "blob", oid],
                            check=True, capture_output=True)
    return result.stdout.decode("utf-8")


def snapshot_rows(lines, key, path):
    rows = {}
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        row_key = tuple(row[column] for column in key)
        if row_key in rows:
            raise ValueError("повтор ключа в выгрузке %s: %s" % (path.stem, "/".join(map(str, row_key))))
        rows[row_key] = row
    return rows


def merged_rows(path: Path, key: list, since: str) -> tuple:
    """Строки набора, которые слияние после since должно вернуть в базу, - построчно из трёх версий выгрузки:
    база слияния, своя (since) и чужая. Чужая строка ложится, если своя с базы не менялась (или её нет); если
    правили обе - та, у которой позже отметка времени, при равенстве - своя, со строкой в выводе.

    Раньше брались строки файла, которых не было до слияния. Но merge=union при правке двух соседних строк
    оставляет в файле обе версии обеих, и старая версия своей строки возвращалась в базу поверх своей правки;
    при правке одной строки с обеих сторон побеждала чужая, а не более поздняя (30.09.2026, П23).
    Возвращает (строки, заметки); сторон не узнать - прежний способ."""
    sides = merge_sides(since)
    if not sides:
        return rows_since(path, since), []
    base, theirs = sides
    b, o, t = (committed_rows(path, key, ref) for ref in (base, since, theirs))
    put, notes = [], []
    for k, tr in t.items():
        orow, brow = o.get(k), b.get(k)
        if tr == orow or tr == brow:
            continue                            # то же самое или чужая сторона строку не меняла
        if orow is None or orow == brow:
            put.append(tr)                      # новая строка или правка только чужой стороны
        elif not stamp(tr) or not stamp(orow):
            notes.append("%s %s: правили обе машины - время без пояса или без отметки; оставлена своя, требуется решение; чужая: %s"
                         % (path.stem, "/".join(map(str, k)), json.dumps(tr, ensure_ascii=False)[:160]))
        elif stamp(tr) > stamp(orow):
            put.append(tr)
            notes.append("%s %s: правили обе машины - легла чужая, она позже (%s)" % (path.stem, "/".join(map(str, k)), stamp(tr)))
        else:
            notes.append("%s %s: правили обе машины - оставлена своя%s; чужая: %s"
                         % (path.stem, "/".join(map(str, k)), "" if stamp(orow) > stamp(tr) else " (время не различить)",
                            json.dumps(tr, ensure_ascii=False)[:160]))
    return put, notes


class LiveRowConflict(RuntimeError):
    pass


def live_matches(live, exported):
    if live is None or exported is None:
        return live is exported
    return all(column in live and live[column] == value for column, value in exported.items())


def check_live_rows(con, table, path, key, previous, incoming):
    """Return incoming rows safe to apply to the live database, omitting earlier applications."""
    select = "SELECT * FROM %s WHERE %s" % (table, " AND ".join("%s IS ?" % column for column in key))
    ready = []
    for row in incoming:
        row_key = tuple(row[column] for column in key)
        result = con.execute(select, row_key).fetchone()
        live = dict(result) if result is not None else None
        if live_matches(live, row):
            continue
        if not live_matches(live, previous.get(row_key)):
            raise LiveRowConflict("конфликт живой базы: %s, ключ %s; сравни локальную строку и выгрузку перед повтором"
                                  % (path.stem, "/".join(map(str, row_key))))
        ready.append(row)
    return ready


def restore(only=None, since=None, *, new_only=False, preserve_live=False, union_merge=False) -> int:
    with batch():
        return _restore(only, since, new_only=new_only, preserve_live=preserve_live, union_merge=union_merge)

def _restore(only=None, since=None, *, new_only=False, preserve_live=False, union_merge=False) -> int:
    """Залить выгрузку обратно. Нужно после пересборки базы с нуля.

    only - имя одного набора: `--restore <набор>` возвращает его уже ПОСЛЕ пересборки
    индекса предметной области, когда строки, на которые он ложится, снова существуют.
    since - коммит: вернуть только строки, появившиеся в выгрузке после него (слияние с другой
    машиной). Живые строки базы, которых слияние не касалось, так не перезаписываются.
    new_only - восстановить только в базу без объектов схемы. Проверка и запись идут
    в одной транзакции, чтобы параллельное создание таблиц не сделало проверку устаревшей.
    preserve_live - при обновлении облака отменить восстановление, если входящая строка
    авторского административного набора заменила бы несохранённое изменение той же строки.
    union_merge - применить защиту строк к слиянию save.py, которое ещё требует нормализации.
    """
    cloud_snapshot = preserve_live and not union_merge
    exported_schema = None
    if cloud_snapshot:
        old_exports, new_exports = cloud_exports(since)
        rel = OUT.relative_to(P.repo).as_posix().encode("utf-8")
        exported_schema = exported_blob(new_exports.get(rel + b"/schema.sql")).replace("\r\n", "\n")
        admin_schema.validate_dump_text(exported_blob(new_exports.get(rel + b"/meta_schema.jsonl")))
    else:
        if preserve_live:
            require_restore_base(since, "HEAD")
        admin_schema.validate_dump(OUT / "meta_schema.jsonl")
    con = sqlite3.connect(str(DB), timeout=180)
    con.row_factory = sqlite3.Row
    try:
        con.execute("BEGIN IMMEDIATE" if new_only or preserve_live else "BEGIN")
        if new_only and con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            print("существующая схема базы сохранена; восстановление пропущено")
            return RESTORE_DESTINATION_IN_USE
        made = apply_schema(con, strict=new_only or cloud_snapshot, exported=exported_schema)
        admin_schema.ensure(con)
        if made:
            print("по schema.sql создано объектов: %d (%s%s)"
                  % (len(made), ", ".join(made[:6]), " ..." if len(made) > 6 else ""))
        total, skipped = 0, []
        for name, spec in SETS.items():
            if only and name != only:
                continue
            target = spec.get("restore")
            if not target:
                continue
            path = OUT / (name + ".jsonl")
            previous = None
            exported = None
            if cloud_snapshot:
                blob_path = rel + b"/" + path.name.encode("utf-8")
                before, after = old_exports.get(blob_path), new_exports.get(blob_path)
                if after is None or before == after:
                    continue
                exported = exported_blob(after)
                old_lines = exported_blob(before).split("\n")
                new_lines = exported.split("\n")
                if spec.get("mode"):
                    existing = set(old_lines)
                    rows = [json.loads(line) for line in new_lines if line.strip() and line not in existing]
                else:
                    previous = snapshot_rows(old_lines, spec["key"], path)
                    incoming = snapshot_rows(new_lines, spec["key"], path)
                    rows = [row for key, row in incoming.items() if row != previous.get(key)]
            elif not path.exists():
                continue
            elif since and not spec.get("mode"):
                rows, why = merged_rows(path, spec["key"], since)
                if preserve_live:
                    previous = committed_rows(path, spec["key"], since)
                for line in why:
                    print("  " + line)
            else:
                rows = rows_since(path, since) if since else read_rows(path)
            if not rows:
                continue
            table = target
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                # бизнес-таблицы ещё не пересобраны: их набор восстановят после пересборки индекса
                skipped.append("%s: таблицы %s ещё нет" % (name, table))
                continue
            if spec.get("mode") == "update":
                # Набор возвращает АВТОРСКИЕ колонки в живую строку, которую пересборка построила
                # заново: это не подмена состояния, а возврат того, что генератор не знал.
                u = spec["update"]
                where = " AND ".join("%s = ?" % c for c in u["match"])
                if u.get("where"):
                    where += " AND " + u["where"]
                sql = "UPDATE %s SET %s WHERE %s" % (
                    table, ", ".join("%s = ?" % c for c in u["set"]), where)
                hit, miss = 0, []
                for r in rows:
                    cur = con.execute(sql, [r[c] for c in u["set"]] + [r[c] for c in u["match"]])
                    if cur.rowcount:
                        hit += 1
                    else:
                        miss.append(" ".join(str(r[c]) for c in u["match"]))
                total += hit
                if miss:
                    # Молчать нельзя: выгрузка - единственная копия этих колонок вне базы, и
                    # «restored N» рапортовал бы об успехе там, где не легло ничего.
                    print("%s: не легло %d из %d - подходящей строки в %s нет. Повтори после "
                          "пересборки: db-export.py --restore %s" % (name, len(miss), len(rows), table, name))
                    for one in miss[:10]:
                        print("    " + one)
            elif spec.get("mode") == "if-empty":
                if con.execute("SELECT 1 FROM %s LIMIT 1" % table).fetchone():
                    if mirror(name):
                        # облако: таблица - копия выгрузки, пропуск отдал бы строки ПК выгрузке на съедение
                        total += refresh_mirror(con, name, exported=exported)
                        continue
                    skipped.append("%s: таблица %s не пуста" % (name, table))
                    continue
                cols = list(rows[0].keys())
                con.executemany("INSERT OR IGNORE INTO %s (%s) VALUES (%s)"
                                % (table, ", ".join(cols), ", ".join("?" * len(cols))),
                                [[r[c] for c in cols] for r in rows])
                total += len(rows)
            else:
                key = spec["key"]
                guarded = previous is not None and spec.get("keep") and name not in PROJECT_SETS
                if guarded:
                    rows = check_live_rows(con, target, path, key, previous, rows)
                    if not rows:
                        continue
                cols = list(rows[0].keys())
                cmd = "INSERT INTO" if guarded else "INSERT OR REPLACE INTO"
                sql = "%s %s (%s) VALUES (%s)" % (cmd,
                    target, ", ".join(cols), ", ".join("?" * len(cols)))
                if guarded:
                    # Keep columns outside the export (for example chats.lastSeen) and
                    # abort on other unique keys instead of deleting a different live row.
                    sql += " ON CONFLICT (%s) DO UPDATE SET %s" % (
                        ", ".join(key), ", ".join("%s = excluded.%s" % (c, c) for c in cols))
                con.executemany(sql, [[r[c] for c in cols] for r in rows])
                total += len(rows)
        admin_schema.ensure(con)
        con.commit()
        print("restored %d rows" % total)
        for line in skipped:
            print("  пропущено " + line)
        return 0
    except LiveRowConflict as exc:
        con.rollback()
        print(exc, file=sys.stderr)
        return RESTORE_LIVE_CONFLICT
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def main() -> int:
    if {"-h", "--help"} & set(sys.argv[1:]):   # --help не сохраняет и не выгружает (30.09.2026 save.py --help
        print(__doc__)                         # закоммитил работу под сообщением «--help»)
        return 0
    from dolt_project import ProjectStore, descriptor
    if descriptor(P.repo_project):
        if sys.argv[1:] == ["--check"]:
            store = ProjectStore(P.repo, P.project_id)
            store.check()
            print('Dolt working rows match the local checkpoint' if store.direct else
                  'SQLite author rows match the local Dolt checkpoint')
            return 0
        print('This project uses Dolt. Use save.py to checkpoint or init-project.py to restore.',
              file=sys.stderr)
        return 2
    live_flags = {"--preserve-live", "--preserve-live-merge"} & set(sys.argv[1:])
    if live_flags:
        args = [arg for arg in sys.argv[1:] if arg not in live_flags]
        if len(sys.argv) != 4 or len(args) != 2 or args[0] != "--restore-since" or args[1].startswith("-"):
            print("защищённое восстановление используется только с --restore-since <коммит>", file=sys.stderr)
            return 2
        return restore(since=args[1], preserve_live=True, union_merge="--preserve-live-merge" in live_flags)
    if "--restore-new" in sys.argv[1:]:
        if len(sys.argv) != 2:
            print("--restore-new используется без других параметров")
            return 2
        return restore(new_only=True)
    if "--snapshot-path" in sys.argv:
        with batch() as transaction:
            print(transaction.complete())
        return 0
    if "--snapshot" in sys.argv:
        if "--restore" not in sys.argv:
            raise ValueError("--snapshot используется только с --restore")
        position = sys.argv.index("--snapshot")
        if position + 1 >= len(sys.argv):
            raise ValueError("--snapshot требует папку завершённого снимка")
        folder = Path(sys.argv[position + 1]).resolve()
        if "schema.sql" not in verify_snapshot(folder)["files"]:
            raise ValueError("в полном снимке отсутствует схема")
        global OUT
        OUT = folder
    bad = [a for a in sys.argv[1:] if a.startswith("-")
           and a not in ("--check", "--force", "--restore", "--restore-since", "--snapshot")]
    if bad:   # неизвестный ключ не выгружает молча
        print("неизвестный ключ %s - ничего не сделано; справка: db-export.py --help" % " ".join(bad))
        return 2
    if "--restore-since" in sys.argv:
        i = sys.argv.index("--restore-since")
        if len(sys.argv) <= i + 1:
            raise SystemExit("--restore-since <коммит>: с какого коммита считать строки новыми")
        return restore(since=sys.argv[i + 1])
    if "--restore" in sys.argv:
        i = sys.argv.index("--restore")
        only = sys.argv[i + 1] if len(sys.argv) > i + 1 and not sys.argv[i + 1].startswith("-") else None
        if only and only not in SETS:
            raise SystemExit("нет такого набора: %s (есть: %s)" % (only, ", ".join(SETS)))
        return _restore(only) if "--snapshot" in sys.argv else restore(only)
    return export(check_only="--check" in sys.argv, force="--force" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())

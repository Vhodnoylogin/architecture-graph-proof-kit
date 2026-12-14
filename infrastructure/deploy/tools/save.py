"""Одна команда, чтобы сохранить состояние чат-проекта в хранилище.

Теги: хранилище, журнал, инструменты

    python wt-ai-project-meta/infrastructure/deploy/tools/save.py "что сделал"     каталог -> выгрузка -> копия карты -> коммит -> (push) -> запрос в main
    python wt-ai-project-meta/infrastructure/deploy/tools/save.py                  только показать, что изменилось
    python wt-ai-project-meta/infrastructure/deploy/tools/save.py --push           отправить накопленное сейчас
    python wt-ai-project-meta/infrastructure/deploy/tools/save.py --auto "…"       автосохранение (хук claude_autosave.py): как с сообщением, но
                                                                запрос в main откроет следующий save.py без --auto
    python wt-ai-project-meta/infrastructure/deploy/tools/save.py --local-only "…" каталог, выгрузка и коммит без синхронизации
    python infrastructure/deploy/tools/save.py --local-only --scope=<manifest.json> "…" save only the reviewed journal files and Dolt checkpoint
    python wt-ai-project-meta/infrastructure/deploy/tools/save.py --promote        общее (infrastructure\\admin\\, infrastructure\\deploy\\, AI.md и адаптеры) -> merge request
                                                                принудительно; обычно не нужно: коммит, тронувший общее,
                                                                открывает запрос сам

Хранилище - репозиторий чат-проектов P.repo внутри корня чат-проекта. В коммит
попадают только пути архитектуры из COMMON: AI.md, карты/настройки адаптеров, README.md, infrastructure\\admin\\, infrastructure\\deploy\\, .github\\
и журнал активного проекта projects\\<id>\\; на диск рабочая копия выгружает только их (sparse). Посторонний
файл в корне репозитория команда называет вслух и не берёт; хук pre-commit (infrastructure\\deploy\\tools\\hooks\\pre-commit)
отказывает коммиту с local/, dev/ или чужим файлом в корне.

Обычное сохранение отправляет изменения без таймеров (решение владельца 30.09.2026: данные меняет только ответ
сессии, его конец и сохраняют). В main не пушат совсем: --promote открывает merge request.

    python wt-ai-project-meta/infrastructure/deploy/tools/save.py --pull           актуализация перед запросом (хук UserPromptSubmit):
                                                                работа других машин и main - сюда, строки базы - в базу;
                                                                печатает только то, что пришло

Карта проекта живёт в двух экземплярах и сводится здесь: <корень>\\CLAUDE.md (её читает приложение,
её правят чаты) и копия в <репо>\\projects\\<id>\\CLAUDE.md (её хранит git). Правку берём с той стороны, где
она сделана; если правили обе - побеждает репозиторий, и об этом печатается строка. Общая карта
копии не имеет: карта проекта импортирует её первой строкой (@wt-ai-project-meta/CLAUDE.md).

Ветка main держит общее (AI.md, infrastructure\\admin\\, infrastructure\\deploy\\ и адаптеры); ветка проекта - то же плюс папку проекта. После коммита
save.py вливает main в ветку проекта (обновления набора приходят сами и ложатся в корневую копию
карты). Конфликт в общем, где одна сторона уже видела версию другой, решается сам (newer_side): версия
ветки уже была в main - запрос принят, main новее; версия main уже была в ветке - ветка новее.

Ветку проекта ведут две машины - ПК и облачная сессия, - поэтому после main вливается и
origin/projects/<id>: работа другой машины. Строки базы, которые пришли с ней в выгрузку,
возвращаются в базу (db-export.py --restore-since), и выгрузка пишется заново - иначе следующая
выгрузка стёрла бы их. db-text сливается построчно (merge=union в .gitattributes), а id строк у машин
разные (префикс облачной сессии в ledger.py), так что строки двух сторон ложатся рядом.
Перед слиянием save.py записывает исходный коммит в local/save-db-sync.json. Если восстановление
прервётся, следующий save.py сначала закончит его и только потом выгрузит базу или отправит коммиты.

Ветка облачной сессии (claude/... - любая <род>/<имя>, кроме projects/ и requests/): облако
заводит её само при старте и иначе работать не умеет, поэтому работа идёт в ней. На сервере она не
задерживается (решение владельца 25.09.2026): save.py доставляет её в projects/<id> - fast-forward
после слияния, без запроса, - и удаляет её копию с сервера; местная ветка дальше следит за веткой
проекта. На сервер ветка сессии уходит только страховкой, когда доставка не прошла, и следующий
save.py её уберёт. Ветки сессий, целиком вошедшие в ветку проекта, save.py удаляет с сервера на ПК,
а из облака сервер удалять не даёт (403) - там это оставлено ПК. Запрос в main из ветки сессии не открывается: общее уезжает в ветку проекта, запрос
открывает save.py на ПК.

В main НЕ ПУШАТ. Правка общего уезжает туда только запросом на слияние: save.py собирает ветку
запроса requests/<id> от origin/main прямо в хранилище объектов - дерево main, в котором общее
заменено общим из ветки проекта, - отправляет её и открывает запрос через gh. Рабочих копий для
этого не заводит и ветку проекта не переключает. Перед отправкой две проверки: ветка проекта содержит текущий main
(merge-base --is-ancestor) - иначе запрос молча затёр бы правку общего из соседнего проекта;
и в запрос не попало ничего, кроме общего, - ни одной папки журнала. Вся последовательность
идёт под замком local\\save.lock.

Почему одна команда, а не "git commit": состояние проекта лежит в трёх местах - файлы, база, каталог, -
и коммит без выгрузки базы сохраняет вчерашний журнал под сегодняшней датой.

Корень чат-проекта для Claude Code сверяется на каждом запуске (claude_harness.py): копии навыков и
подагентов из .claude\\ общего набора и журнала - в <корень>\\.claude\\, там же хук claude_guard.py; карта
сверх бюджета (общая 4500 символов, проекта 3500) - строка-предупреждение.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import P  # noqa: E402
from save_lock import SaveLock, pid_alive
import checkout_setup
import publication_protocol
from save_network import NET, NET_STALL, NET_CAP, NET_PAUSE, net_down, run_net
from dolt_project import POINTER as DOLT_POINTER, STORAGE as STORAGE_DESCRIPTOR, activation_marker, descriptor as dolt_enabled
from storage_io import atomic_write
from package_runtime import LOCK as PACKAGE_LOCK, journal_git_environment, runtime_active, verify_projection
import save_state

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

REPO = P.repo
from layout import COMMON as LAYOUT_COMMON
COMMON = list(LAYOUT_COMMON)   # живёт в main
NEVER = ("local", "dev", "store")                                               # не версионируется никогда
MR_BRANCH = "requests/"      # + <id>: ветка запроса на слияние с общим набором
REFUSED_HOURS = 6           # отказ сервера удалять ветки помним столько часов и не повторяем попыток
# Что не влилось или не ушло (FAILS) и что слияние решило само (NOTES): save-state.json, откуда хук перед
# запросом берёт одну строку. Раньше сбой отправки видел только local/hooks/autosave.log (П26, 30.09.2026)
FAILS, NOTES = [], []


def local_cfg():
    try:
        return json.loads((P.local / "paths.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


class Lock(SaveLock):
    def __init__(self, report=True):
        super().__init__(P.local / "save.lock", report)

    def on_timeout(self, reason):
        if self.report:
            FAILS.append(reason)
            record(False)


NET_SKIP = False


def run(*cmd, cwd=None, check=True, echo=False):
    net = cmd and cmd[0] == "git" and bool(NET & {str(c) for c in cmd[1:]})
    if net:
        r = run_net(cmd, cwd, skip=NET_SKIP)
    else:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if echo and r.stdout.strip():
        print(r.stdout.rstrip())
    if check and r.returncode != 0:
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        raise SystemExit("не удалось: " + " ".join(str(c) for c in cmd))
    return r


def git(*args, cwd=None, check=True):
    return run("git", "-C", str(cwd or REPO), *args, check=check)


def install_hook():
    checkout_setup.install_hook(REPO, git)


def sparse():
    checkout_setup.sparse_checkout(P.project_id, local_cfg(), git)


def pathspecs():
    if runtime_active(REPO):
        return [project_branch()]
    tracked = git("ls-files", "-z", "--", *COMMON).stdout.split("\0")
    roots = {name.partition("/")[0] for name in tracked}
    specs = [name for name in COMMON if name in roots or (REPO / name).exists() or (REPO / name).is_symlink()]
    if P.repo_project.exists():
        specs.append("projects/" + P.project_id)
    return specs


def map_pairs():
    """(карта проекта в папке проекта, её копия в репозитории). Общая карта копии не имеет:
    карта проекта импортирует её первой строкой (@<репо>/CLAUDE.md)."""
    if local_cfg().get("aiAdapter", "claude") == "codex":
        return []  # AGENTS.md содержит управляемые ссылки; авторская карта хранится в журнале.
    return [(P.project / "CLAUDE.md", P.repo_project / "CLAUDE.md")]


def blob_id(data: bytes) -> str:
    """Id, под которым git хранил бы это содержимое (как git hash-object)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def known_versions(rel: str) -> set:
    """Все версии файла, что лежали в истории ветки: id содержимого из git log --raw.
    -m - чтобы попали и версии, которые родил коммит слияния: без него слияния молчат."""
    out = git("log", "-m", "--no-abbrev", "--format=", "--raw", "--", rel, check=False).stdout
    ids = set()
    for line in out.splitlines():
        parts = line.split()
        if line.startswith(":") and len(parts) >= 4:
            ids.update(parts[2:4])
    return ids


def sync_maps(after_merge=False):
    for outside, inside in map_pairs():
        if not inside.exists():
            continue
        if not outside.exists():
            outside.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(inside, outside)
            print("копия карты создана: %s" % outside)
            continue
        if outside.read_bytes() == inside.read_bytes():
            continue
        rel = inside.relative_to(REPO).as_posix()
        inside_edited = git("diff", "--quiet", "--", rel, check=False).returncode != 0
        # Копия в корне совпадает с одной из прежних версий карты в истории - значит, она не
        # правлена, а отстала: карту поменяли в репозитории (слияние, pull, другая машина). Раньше
        # отставшая копия считалась правкой и молча откатывала ею карту репозитория.
        stale = blob_id(outside.read_bytes()) in known_versions(rel)
        if after_merge or inside_edited or stale:
            shutil.copyfile(inside, outside)
            both = inside_edited and not stale and not after_merge
            print("карта обновлена из репозитория: %s" % outside +
                  ("  (правили обе стороны - победил репозиторий)" if both else ""))
        else:
            shutil.copyfile(outside, inside)
            print("правка карты взята в репозиторий: %s" % rel)


def stray_files():
    """Что лежит в корне репозитория вне архитектуры и не под игнором."""
    ok = set(pathspecs())
    stray = []
    for line in git("status", "--porcelain", "--untracked-files=normal").stdout.splitlines():
        path = line[3:].strip().strip('"')
        # переименование печатается как "старый -> новый": судим по новому имени, иначе
        # переезд журнала выглядел бы сотнями посторонних файлов
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip().strip('"')
        top = path.split("/", 1)[0].rstrip("/")
        if not any(path == s or path.startswith(s + "/") for s in ok) and top not in NEVER:
            stray.append(path)
    return stray


def commit_with_retry(message, cwd=None, *, paths=()):
    # Пустое сообщение сюда дойти не должно - save() разворачивает такой вызов раньше, - но
    # если дойдёт, пусть скажет, чего не хватает. git на этом отвечает "Aborting commit due to
    # empty commit message", а вызывающий видел только "коммит не прошёл" и искал не там.
    if not message.strip():
        raise SystemExit('коммит без сообщения: скажи, что сделано - save.py "что сделал"')
    # Два чата могут коммитить одновременно: git держит index.lock доли секунды, а сосед,
    # записавший в базу между выгрузкой и коммитом, делает выгрузку отставшей - её ловит хук.
    commit_paths = ("--only", "--", *paths) if paths else ()
    for attempt in range(4):
        r = git("commit", "-q", "-m", message, *commit_paths, cwd=cwd, check=False)
        if r.returncode == 0:
            return
        out = r.stdout + r.stderr
        if "index.lock" in out and attempt < 3:
            time.sleep(1.0)
            continue
        if "выгрузка базы отстала" in out and attempt < 3 and cwd is None:
            print("сосед писал в базу - выгружаю заново и повторяю коммит")
            run(sys.executable, str(P.deploy_tools / "db-export.py"), check=False)
            git("add", "-A", "--", *(paths or pathspecs()), check=False)
            continue
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        raise SystemExit("коммит не прошёл")


def branch():
    return git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def has_remote():
    return bool(git("remote", check=False).stdout.strip())


def has_branch(name):
    return git("rev-parse", "-q", "--verify", name, check=False).returncode == 0


def main_ref():
    """Ссылка, которую считаем текущим main, - и для слияния, и для сборки запроса.

    Берём origin/main, когда есть удалённая копия: ветка main может быть занята другой
    рабочей копией того же репозитория, и git откажется обновлять её через fetch. Локальный
    main остаётся ответом только там, где origin нет вовсе."""
    if has_remote():
        git("fetch", "-q", "origin", "main", check=False)
        if has_branch("origin/main"):
            return "origin/main"
    return "main" if has_branch("main") else ""


def newer_side(path, ours, main):
    """Конфликт в общем, где одна сторона уже видела версию другой, решается без человека. 'main' - версия
    ветки уже была в истории main: запрос принят, а main ушёл дальше (#13 правили после сборки, 30.09.2026).
    'ours' - версия main уже была в истории ветки: это снимок её же запроса, а ветка ушла дальше (add/add
    после #14, 26.09.2026). '' - обе или ни одна: решает человек."""
    if path.split("/", 1)[0] not in COMMON:
        return ""

    def seen(side, other):
        blob = git("rev-parse", "-q", "--verify", "%s:%s" % (side, path), check=False).stdout.strip()
        return bool(blob) and bool(git("log", "-1", "--format=%h", "--find-object=" + blob, other, "--", path,
                                       check=False).stdout.strip())
    to_main, to_ours = seen(ours, main), seen(main, ours)
    return "main" if to_main and not to_ours else "ours" if to_ours and not to_main else ""


SIDE = {"main": "main (версия ветки уже была в main)", "ours": "ветки (версия main уже была в ветке)"}


def take_newer(ref):
    """Идущее слияние main с конфликтом: если у каждого конфликтного пути newer_side знает новую сторону,
    берётся она и слияние коммитится. Строки «путь - сторона» или [] - решает человек."""
    clash = [p for p in git("diff", "--name-only", "-z", "--diff-filter=U", check=False).stdout.split("\0") if p]
    sides = [(p, newer_side(p, "HEAD", ref)) for p in clash]
    if not sides or not all(side for _, side in sides):
        return []
    for p, side in sides:
        src = ref if side == "main" else "HEAD"
        if git("cat-file", "-e", "%s:%s" % (src, p), check=False).returncode == 0:
            git("checkout", src, "--", p)
        else:
            git("rm", "-q", "--", p)
    if git("commit", "-q", "--no-edit", check=False).returncode != 0:
        return []                               # хук отказал: слияние отменит вызывающий
    return ["%s - сторона %s" % (p, SIDE[side]) for p, side in sides]


def merge_main(cur):
    """main -> ветка проекта. Возвращает 'merged' | 'up-to-date' | 'conflict' | 'no-main'."""
    ref = main_ref()                                  # main мог уйти вперёд из другого проекта
    if cur == "main" or not ref:
        return "no-main"
    target = git("rev-parse", ref).stdout.strip()
    if git("merge-base", "--is-ancestor", target, "HEAD", check=False).returncode == 0:
        return "up-to-date"
    before = git("rev-parse", "HEAD").stdout.strip()
    checkpoint_merge_db(cur, before, target, "main")
    r = git("merge", "-q", "--no-edit", target, check=False)
    settled = take_newer(target) if r.returncode != 0 else []
    if r.returncode != 0 and not settled:
        git("merge", "--abort", check=False)
        print("main не влился: конфликт в общем - разреши руками (git merge %s) и повтори save" % ref)
        FAILS.append("main не влился: конфликт в общем")
        # Видно сразу, несёт ли main чужую правку: пусто - значит в нём снимок нашего же общего,
        # и сторона ветки проекта верна; есть строки - там правка соседнего проекта, её сохраняют.
        stat = git("diff", "--stat", "HEAD", ref, "--", *COMMON, check=False).stdout.strip()
        print("  чем %s отличается от ветки проекта в общем: %s" % (ref, stat or "ничем"))
        return "conflict"
    after = git("rev-parse", "HEAD").stdout.strip()
    if after == before:
        return "up-to-date"
    print("main влит в %s" % cur + ("; конфликт решён: " + "; ".join(settled) if settled else ""))
    # общее меняет другой проект: чат должен видеть, что у него сменилось под руками
    stat = git("diff", "--stat", "%s..%s" % (before, after), "--", *COMMON, check=False).stdout.strip()
    if stat:
        print("  общее изменилось:")
        for line in stat.splitlines():
            print("    " + line.strip())
    return "merged"


def project_branch():
    return "projects/" + P.project_id


def session_branch(cur):
    """Ветка облачной сессии (claude/...): рабочая ветка поверх ветки проекта. Облако заводит её
    само при старте сессии; работа из неё доставляется в projects/<id> этим же save.py."""
    return "/" in cur and cur.split("/", 1)[0] not in ("projects", "requests")


def require_package_storage_origin():
    """Validate both configured and effective destinations before explicit synchronization."""
    from package_runtime import journal_transport, restrict_transport

    restrict_transport(journal_transport(REPO), os.environ)


def journal_side(p, ref):
    """Конфликт в журнале при слиянии работы другой машины: цель и знание берутся со стороны, где файл
    правили позже (время коммита; равно - своя); код и прочее - человеку (П27, 30.09.2026). '' - не решить."""
    pid = re.escape(P.project_id)
    if not re.fullmatch(r"projects/%s/(goals/[^/]+/goal|knowledge/[^/]+)\.md" % pid, p):
        return ""
    when = lambda side: int(git("log", "-1", "--format=%ct", side, "--", p, check=False).stdout.strip() or 0)
    return "theirs" if when(ref) > when("HEAD") else "ours"


def settle_journal(ref, clash):
    """Решить конфликт по journal_side и закоммитить слияние. Файл сливается построчно из обеих версий
    (git merge-file), и только строки, которые правили обе машины, берутся со стороны journal_side. Раньше
    файл брался целиком, и не пересекавшиеся правки другой машины пропадали (ревью 30.09.2026). Другая
    версия остаётся в истории; для цели ссылка на неё дописывается в goals/<цель>/log.md. Строки «путь -
    чья» или [] - решает человек."""
    pointer = (P.repo_project / DOLT_POINTER).relative_to(REPO).as_posix()
    sides = [(p, "theirs" if p == pointer and dolt_enabled(P.repo_project) else journal_side(p, ref))
             for p in clash]
    if not all(side for _, side in sides):
        return []
    sha = {"ours": git("rev-parse", "--short", "HEAD").stdout.strip(),
           "theirs": git("rev-parse", "--short", ref).stdout.strip()}
    who = {"ours": "этой машины", "theirs": "другой машины"}
    done = []
    for p, side in sides:
        if p == pointer:
            # An unpublished checkpoint never wins over the last published pointer.
            # Both native histories will be merged by Dolt before the next publication.
            git("checkout", ref, "--", p)
            done.append(p + " - сохранён опубликованный коммит Dolt")
            continue
        src, lost = ("HEAD" if side == "ours" else ref), ("theirs" if side == "ours" else "ours")
        ver = [git("show", ":%d:%s" % (n, p), check=False) for n in (2, 1, 3)]     # своя, общая, другая
        if ver[0].returncode == 0 and ver[2].returncode == 0:
            tmp = P.local / "merge"
            tmp.mkdir(parents=True, exist_ok=True)
            names = []
            for name, r in zip(("ours", "base", "theirs"), ver):
                (tmp / name).write_text(r.stdout if r.returncode == 0 else "", encoding="utf-8", newline="")
                names.append(str(tmp / name))
            r = git("merge-file", "-p", "--" + side, *names, check=False)
            (REPO / p).write_text(r.stdout, encoding="utf-8", newline="")
            git("add", "--", p)
        elif git("cat-file", "-e", "%s:%s" % (src, p), check=False).returncode == 0:
            git("checkout", src, "--", p)       # одна сторона удалила файл - решает сторона journal_side
        else:
            git("rm", "-q", "--", p)
        if p.endswith("/goal.md"):
            log = REPO / p[:-len("goal.md")] / "log.md"
            head = "" if log.exists() else "# Хроника цели %s\n\nТеги: цель, хроника\n" % Path(p).parent.name
            with open(log, "a", encoding="utf-8", newline="\n") as f:
                f.write("%s\n- %s слияние двух машин: goal.md слит построчно, где правили обе - версия %s "
                        "(правлена позже), другая - `git show %s:%s`.\n"
                        % (head, time.strftime("%d.%m.%Y"), who[side], sha[lost], p))
            git("add", "--", log.relative_to(REPO).as_posix())
        done.append("%s - слит построчно, где правили обе - версия %s, другая: git show %s:%s"
                    % (p, who[side], sha[lost], p))
    # Как и при чистом слиянии, проверка выгрузки идёт после нормализации результата union.
    if git("commit", "-q", "--no-edit", "--no-verify", check=False).returncode != 0:
        return []                               # хук отказал: слияние отменит вызывающий
    return done


def merge_project(cur, *, store=None, reserved=None):
    """origin/projects/<id> -> текущая ветка. Возвращает (состояние, коммит до слияния).

    Ветку проекта ведут две машины: ПК и облачная сессия. Работу другой машины забираем до
    отправки: иначе push откажет «удалённая копия отстаёт», а ручной pull оставил бы её строки
    базы и правку карты на съедение следующей выгрузке."""
    pb = project_branch()
    if cur == "main" or not has_remote():
        return "none", None
    packaged = runtime_active(REPO)
    if packaged:
        fetched = git("fetch", "-q", "--no-tags", "--no-recurse-submodules", "origin",
                      f"refs/heads/{pb}:refs/remotes/origin/{pb}", check=False)
        if fetched.returncode:
            raise ValueError("Could not refresh the journal branch. Local work is preserved.")
    else:
        git("fetch", "-q", "origin", pb, check=False)
    ref = ("refs/remotes/origin/" if packaged else "origin/") + pb
    if not has_branch(ref):
        if packaged:
            raise ValueError("The fetched journal reference is missing")
        return "none", None
    target = git("rev-parse", ref).stdout.strip()
    if packaged and store is not None:
        # Validate the incoming pair before fast-forwarding Git, even if a local
        # copy of the checkpoint exists or this branch appears up to date.
        revision = store.point_at(target)
        if not revision or store.remote_point() != revision:
            raise ValueError("The fetched journal has no unambiguous Dolt checkpoint")
        store.native.configure_remote(store.origin)
        if store.native.fetch_checkpoint(revision) != revision:
            raise ValueError("The incoming Dolt checkpoint could not be verified")
        if reserved:
            anchor = publication_protocol.require_lineage(git, store, reserved)
            if (git('merge-base', '--is-ancestor', reserved, target, check=False).returncode
                    or not store.native.contains(anchor, revision)):
                raise ValueError("The incoming journal is outside the reserved project history")
        if store.direct and not store.native.contains(revision) and store.native.has_author_changes():
            raise ValueError("Incoming Dolt data is newer. Save local author edits before synchronizing.")
    if git("merge-base", "--is-ancestor", target, "HEAD", check=False).returncode == 0:
        return "up-to-date", None
    before = git("rev-parse", "HEAD").stdout.strip()
    if packaged:
        from guard_commit import check_package_paths

        changes = git("diff", "--no-renames", "--name-only", "-z", before, target).stdout.split("\0")
        check_package_paths(P.project_id, filter(None, changes), verify_projection(REPO, P.project_id, core_only=True))
    storage = (P.repo_project / STORAGE_DESCRIPTOR).relative_to(REPO).as_posix()
    here = git("show", before + ":" + storage, check=False)
    there = git("show", target + ":" + storage, check=False)
    if (here.returncode == 0) != (there.returncode == 0):
        raise SystemExit("ветка проекта сменила хранилище базы; завершите перенос на этой машине перед слиянием")
    checkpoint_merge_db(cur, before, target, "project")
    r = git("merge", "-q", "--no-edit", target, check=False)
    if r.returncode != 0:
        clash = [p for p in git("diff", "--name-only", "-z", "--diff-filter=U", check=False).stdout.split("\0") if p]
        settled = settle_journal(target, clash) if clash and not packaged else []
        if settled:
            NOTES.extend("слияние решило конфликт: " + s for s in settled)
            print("конфликт решён (правлено позже): " + "; ".join(settled))
            stat = git("diff", "--shortstat", "%s..HEAD" % before, check=False).stdout.strip()
            print("влита работа другой машины из %s: %s" % (ref, stat))
            return "merged", before
        git("merge", "--abort", check=False)
        FAILS.append("%s не влилась: %s" % (ref, ", ".join(clash[:5]) and "конфликт в " + ", ".join(clash[:5])
                                             or first_line(r.stderr + r.stdout)))
        if not clash:       # не конфликт: слиянию мешает незакоммиченная правка (второй чат на этой машине)
            print("%s не влилась: %s" % (ref, first_line(r.stderr + r.stdout)))
            return "conflict", None
        print("%s не влилась: конфликт в %s - разреши руками (git merge %s) и повтори save"
              % (ref, ", ".join(clash[:5]), ref))
        return "conflict", None
    stat = git("diff", "--shortstat", "%s..HEAD" % before, check=False).stdout.strip()
    print("влита работа другой машины из %s: %s" % (ref, stat))
    return "merged", before


def merge_db_marker():
    return P.local / "save-db-sync.json"


def checkpoint_merge_db(cur, before, target, source):
    if P.db.exists() and not dolt_enabled(P.repo_project):
        if has_branch("MERGE_HEAD"):
            raise SystemExit("заверши или отмени текущее слияние в Git перед синхронизацией")
        state = {"projectId": P.project_id, "branch": cur, "fromCommit": before,
                 "targetCommit": target, "source": source}
        atomic_write(merge_db_marker(), json.dumps(state) + "\n")


def recover_merge_db(cur):
    """Довести слияние Git до SQLite и зафиксировать нормализованную выгрузку."""
    marker = merge_db_marker()
    if not marker.exists():
        return
    try:
        state = json.loads(marker.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SystemExit("неверный маркер восстановления базы: %s" % marker) from exc
    if not isinstance(state, dict):
        raise SystemExit("неверный маркер восстановления базы: %s" % marker)
    before, target = state.get("fromCommit"), state.get("targetCommit")
    sha_pattern = r"[0-9a-f]{40}|[0-9a-f]{64}"
    if (state.get("projectId") != P.project_id or state.get("branch") != cur
            or state.get("source") not in ("main", "project")
            or type(state.get("restored", False)) is not bool
            or any(not isinstance(ref, str) or not re.fullmatch(sha_pattern, ref) for ref in (before, target))
            or git("merge-base", "--is-ancestor", before, "HEAD", check=False).returncode):
        raise SystemExit("маркер восстановления базы не соответствует проекту и ветке: %s" % marker)
    if has_branch("MERGE_HEAD"):
        raise SystemExit("заверши или отмени слияние в Git и повтори сохранение для восстановления базы")
    rel = (P.index / "db-text").relative_to(REPO).as_posix()
    if git("diff", "--name-only", before, "HEAD", "--", rel).stdout.strip():
        if not P.db.exists():
            raise SystemExit("база для незавершённого восстановления отсутствует: %s" % P.db)
        tool = str(P.deploy_tools / "db-export.py")
        if not state.get("restored"):
            head, *parents = git("rev-list", "--parents", "-n", "1", "HEAD").stdout.split()
            if head != target and parents != [before, target]:
                raise SystemExit("HEAD больше не соответствует незавершённому слиянию из %s; сверь историю и базу" % marker)
            preserve = "--preserve-live" if head == target else "--preserve-live-merge"
            run(sys.executable, tool, "--restore-since", before, preserve, echo=True)
            state["restored"] = True
            atomic_write(marker, json.dumps(state) + "\n")
        run(sys.executable, tool, echo=True)
        if git("status", "--porcelain", "--", rel).stdout.strip():
            git("add", "-A", "--", rel)
            commit_with_retry("выгрузка базы после слияния с другой машиной", paths=(rel,))
    if state["source"] == "project" and not session_branch(cur):
        pending = P.local / "promote-pending"
        if not pending.exists() and git("diff", "--name-only", before, "HEAD", "--", *COMMON).stdout.strip():
            atomic_write(pending, "")
    marker.unlink()


def merge_all(cur, *, store=None, reserved=None):
    """main и ветка проекта -> текущая ветка. Возвращает (состояние main, тронуто ли общее
    пришедшей работой другой машины)."""
    state = "no-main" if runtime_active(REPO) else merge_main(cur)
    recover_merge_db(cur)
    proj, before = merge_project(cur, store=store, reserved=reserved)
    recover_merge_db(cur)
    if state == "merged" or proj == "merged":
        sync_maps(after_merge=True)
    touched = False
    if proj == "merged":
        touched = bool(git("diff", "--name-only", "%s..HEAD" % before, "--", *COMMON,
                           check=False).stdout.strip())
    return ("conflict" if proj == "conflict" else state), touched


def push(cur, force=False, *, store=None):
    """Отправка на каждом сохранении (с 30.09.2026; раньше - по 5 коммитов или раз в час). force - прежний
    --push, оставлен для совместимости.

    Из ветки облачной сессии отправляется ветка проекта - fast-forward до ветки сессии
    (merge_project её уже влил), а сама ветка сессии на сервере не остаётся: доставленную,
    её удаляет drop_session_branch. На сервер она уходит только страховкой, когда доставка не
    прошла: ветка проекта ушла вперёд за это время, и следующий save.py вольёт её и доставит
    заново. В конце - sweep_sessions: ветки сессий, уже целиком влитые, удаляются с сервера."""
    packaged = runtime_active(REPO)
    if not has_remote():
        if packaged:
            raise ValueError("Journal origin is unavailable. Local work is preserved.")
        print("удалённой копии нет: изменения только на этой машине")
        return True
    revision = git("rev-parse", "--verify", f"refs/heads/{cur}^{{commit}}").stdout.strip()
    state_p = P.local / "push-state.json"
    try:
        state = json.loads(state_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    # ветка проекта - первой: ветке сессии на сервере место, только если доставка не прошла
    targets = [project_branch(), cur] if session_branch(cur) else [cur]
    ok = True
    delivered = False
    for dst in targets:
        if dst == cur and delivered:
            drop_session_branch(cur, state)
            continue
        has_up = has_branch("origin/" + dst)
        ahead = 0
        if has_up:
            ahead = int(git("rev-list", "--count", "origin/%s..%s" % (dst, revision), check=False).stdout.strip() or 0)
            if ahead == 0:
                if packaged and not landed(dst, revision, store=store):
                    raise ValueError("Remote journal checkpoint could not be confirmed. Local work is preserved.")
                delivered = delivered or dst != cur
                continue
        # Bind readback and the fast-forward-only push to the same immutable Git object.
        r = git("push", "-q", "origin", f"{revision}:refs/heads/{dst}", check=False)
        if (not packaged and r.returncode == 0) or landed(dst, revision, store=store):
            if r.returncode and dst == cur:
                git("fetch", "-q", "origin", f"refs/heads/{cur}", check=False)
            if dst == cur:
                git("branch", "-q", f"--set-upstream-to=origin/{cur}", cur, check=False)
            state[dst] = time.time()
            print("отправлено: origin/%s (%d коммит(ов))" % (dst, ahead if has_up else 1))
            if dst != cur:
                delivered = True
                if (has_branch(dst)
                        and git("merge-base", "--is-ancestor", f"refs/heads/{dst}", revision, check=False).returncode == 0):
                    git("branch", "-f", dst, revision, check=False)
            continue
        ok = False
        detail = first_line(r.stderr) or "Remote journal checkpoint could not be confirmed"
        FAILS.append("push %s: %s" % (dst, detail))
        if dst == cur:
            # причина - из ответа git: «отстаёт» было верно только для отказа non-fast-forward,
            # а в конце облачной сессии push падает и без сети
            print("push не прошёл: " + detail)
        else:
            print("в %s не доставлено - она ушла вперёд, следующий save.py вольёт её и доставит; "
                  "до тех пор ветка сессии хранится на сервере: %s" % (dst, first_line(r.stderr)))
    if not packaged:
        sweep_sessions(cur, state)
    atomic_write(state_p, json.dumps(state))
    return ok


def versioned_store():
    if dolt_enabled(P.repo_project):
        from dolt_project import ProjectStore
        return ProjectStore(REPO, P.project_id)
    return None


def commit_dolt_pointer(path):
    rel = path.relative_to(REPO).as_posix()
    if git("status", "--porcelain", "--", rel).stdout.strip():
        git("add", "--", rel)
        commit_with_retry("Record Dolt checkpoint", paths=(rel,))


def first_publication(cur, store, reserved):
    if cur != project_branch():
        raise ValueError('Publish the first snapshot from its canonical project branch')
    remote = None
    if not reserved:
        store.require_readable()
        commit_dolt_pointer(store.write_pointer(store.native.head()))
        candidate = git('rev-parse', 'HEAD').stdout.strip()
        created = publication_protocol.create_ref(git, publication_protocol.reservation_ref(store.pid), candidate)
        remote, reserved = publication_protocol.observe(git, store.pid)
        if reserved != candidate:
            detail = first_line(created.stderr)
            raise ValueError('Could not reserve the initial publication for this project. '
                             'A competing checkout may own it. ' + detail)
    pin = publication_protocol.require_lineage(git, store, reserved)
    if remote:
        confirmed = landed(cur, reserved, store=store)
        detail = 'the first branch is already present'
    else:
        store.native.configure_remote(store.origin)
        store.native.publish_checkpoint(pin)
        result = publication_protocol.create_ref(git, publication_protocol.project_ref(store.pid), reserved)
        confirmed = (not runtime_active(REPO) and result.returncode == 0) or landed(cur, reserved, store=store)
        detail = first_line(result.stderr)
    if not confirmed:
        FAILS.append('Initial project branch publication is unconfirmed: ' + detail)
        print(FAILS[-1])
        return False
    git('fetch', '-q', 'origin', cur, check=False)
    git('branch', '-q', '--set-upstream-to=origin/' + cur, cur, check=False)
    print('Published the reserved Git/Dolt snapshot for %s' % cur)
    if git('rev-parse', 'HEAD').stdout.strip() != reserved or store.native.head() != pin:
        note = 'Later local commits are still unpublished. Run save.py --push to synchronize them.'
        NOTES.append(note)
        print(note)
    return True


def send_after_merge(cur, state, force, *, reserved=None):
    store = versioned_store()
    if store is not None:
        if state == "conflict":
            return False
        if NET_SKIP and net_down():
            FAILS.append("синхронизация Dolt отложена: сервер недавно не отвечал")
            return False
        anchor = publication_protocol.require_lineage(git, store, reserved) if reserved else None
        commit_dolt_pointer(store.prepare_publication(anchor=anchor))
    return push(cur, force, store=store)


def synchronize_after_save(cur, force, store):
    reserved = None
    if store is not None and store.origin:
        remote, reserved = publication_protocol.observe(git, store.pid)
        if not remote:
            # The first snapshot uses the base selected by the initializer.
            return 'initial', False, first_publication(cur, store, reserved)
        if reserved:
            publication_protocol.require_lineage(git, store, reserved)
    state, touched = merge_all(cur, store=store, reserved=reserved)
    return state, touched, send_after_merge(cur, state, force, reserved=reserved)


def landed(branch, ref, *, store=None):
    """Confirm an exact attempted commit using observed Git history and its own Dolt pin."""
    wanted = git("rev-parse", "--verify", f"{ref}^{{commit}}", check=False)
    if wanted.returncode:
        return False
    want = wanted.stdout.strip()
    remote_ref = "refs/heads/" + branch
    observed = git("ls-remote", "--exit-code", "--refs", "origin", remote_ref, check=False)
    tip, _, name = observed.stdout.strip().partition("\t")
    if observed.returncode or name != remote_ref or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tip):
        return False
    if tip != want:
        if git("cat-file", "-e", f"{tip}^{{commit}}", check=False).returncode:
            fetched = git("fetch", "-q", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                          "origin", tip, check=False)
            if fetched.returncode:
                return False
        if git("merge-base", "--is-ancestor", want, tip, check=False).returncode:
            return False
    if store is None:
        return True
    if branch.startswith("projects/") and branch != f"projects/{store.pid}":
        return False
    try:
        revision = store.point_at(want)
        if revision is None:
            return False
        store.native.configure_remote(store.origin)
        return store.native.fetch_checkpoint(revision) == revision
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        return False


def first_line(text):
    """Причина из ответа git: строка «! [rejected]», «fatal:» или «error:», иначе первая непустая. Первой
    push печатает «To <адрес>», и в отчёт шёл адрес вместо причины (ревью 30.09.2026)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return next((l for l in lines if l.startswith(("!", "fatal", "error"))), lines[0] if lines else "")[:200]


def delete_remote(name, expected, state):
    """Удалить ветку на сервере. Возвращает True, если удалена.

    Из облака прокси GitHub удалять ветки не даёт вовсе: отвечает 403 и на свою ветку сессии, и на
    чужую, хотя обновлять ветки даёт. Это запрет, а не сбой: после первого отказа попыток нет
    REFUSED_HOURS часов, а ветки убирает save.py на ПК. push.negotiate выключен: с ним git падает
    на отправке, в которой нет ни одного коммита, - а удаление именно такое."""
    if time.time() - float(state.get("deleteRefused", 0)) < REFUSED_HOURS * 3600:
        return False
    ref = "refs/heads/" + name
    r = git("-c", "push.negotiate=false", "push", "-q", "--force-with-lease=" + ref + ":" + expected,
            "origin", ":" + ref, check=False)
    if r.returncode == 0:
        return True
    current = git("ls-remote", "--exit-code", "--heads", "origin", ref, check=False)
    tip = current.stdout.split("\t", 1)[0].strip()
    if current.returncode == 2 or (current.returncode == 0 and tip != expected):
        return False  # Another writer changed the observed ref. Leave its work alone.
    state["deleteRefused"] = time.time()
    print("удалять ветки с этой машины сервер не даёт (%s): влитые ветки сессий уберёт save.py на ПК"
          % first_line(r.stderr))
    return False


def drop_session_branch(cur, state):
    """Ветка сессии после доставки: вся её работа уже в ветке проекта, и на сервере её не держат -
    так решил владелец 25.09.2026. Удаляется только копия на сервере. Местная ветка остаётся рабочей
    и следит теперь за веткой проекта: git status считает от неё.

    Не дал сервер удалить (из облака так всегда) - копию на сервере подтягиваем вровень с доставленным:
    своей работы в ней тогда нет, её уберёт ПК, а проверка неотправленного у облака (хук остановки
    сессии) считает именно от этой копии. Копии на сервере нет - её и не заводим."""
    pb = project_branch()
    # 0 - ветка на сервере есть, 2 - нет; прочее - сервер не ответил, тогда не трогаем ничего
    r = git("ls-remote", "--exit-code", "--heads", "origin", "refs/heads/" + cur, check=False)
    there, sha = r.returncode, r.stdout.split("\t", 1)[0].strip()
    if there == 0 and git("merge-base", "--is-ancestor", sha, "refs/heads/" + cur, check=False).returncode != 0:
        print("ветка сессии %s содержит работу вне доставленного коммита - оставлена на сервере" % cur)
        return
    if there == 0 and delete_remote(cur, sha, state):
        print("ветка сессии %s влита в %s и удалена с сервера" % (cur, pb))
    elif there == 0 and sha != git("rev-parse", "HEAD").stdout.strip():
        if git("push", "-q", "origin", cur, check=False).returncode == 0:
            print("ветка сессии %s на сервере подтянута к %s: удалить её отсюда нельзя, уберёт ПК" % (cur, pb))
    elif there == 2:
        git("update-ref", "-d", "refs/remotes/origin/" + cur, check=False)   # след прежнего fetch
    git("branch", "-q", "--set-upstream-to=origin/" + pb, cur, check=False)


def sweep_sessions(cur, state):
    """Retire observed session tips delivered to this project and outside common history."""
    ref = "origin/" + project_branch()
    if not has_branch(ref):
        return
    heads = {}
    for line in git("ls-remote", "--heads", "origin", check=False).stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name.startswith("refs/heads/"):
            heads[name[len("refs/heads/"):]] = sha
    delivered, common = heads.get(project_branch()), heads.get("main")
    if not delivered or not common:
        return
    gone = []
    for name, sha in sorted(heads.items()):
        if not name.startswith("claude/") or name == cur:
            continue
        if git("merge-base", "--is-ancestor", sha, delivered, check=False).returncode != 0:
            continue
        if git("merge-base", "--is-ancestor", sha, common, check=False).returncode != 1:
            continue
        if not delete_remote(name, sha, state):
            break
        gone.append(name)
    if gone:
        print("удалены с сервера ветки сессий, уже влитые: " + ", ".join(gone))


def check_product_changes(store, *, paths=None):
    """Validate pending change records while the project save lock is held."""
    import product_validation

    changes_prefix = f"projects/{P.project_id}/knowledge/product-changes/"
    checks_prefix = product_validation.record_prefix(P.project_id)
    prefixes = (changes_prefix, checks_prefix)
    tracked = git("diff", "HEAD", "--name-only", "--no-renames", "-z", "--", *prefixes).stdout
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", *prefixes).stdout
    changed = set(filter(None, (tracked + untracked).split("\0")))
    if paths is not None:
        changed.intersection_update(paths)
    if not changed:
        return False
    if store is None or not store.direct:
        raise ValueError("Product change and check records require the direct Dolt graph")
    for path in sorted(changed):
        if git("cat-file", "-e", f"HEAD:{path}", check=False).returncode == 0:
            raise ValueError(f"Product change and check records are append-only: {path}")
    from product_development import check_records

    snapshot = store.native.graph_snapshot()
    changes = sorted(path for path in changed if path.startswith(changes_prefix))
    checks = sorted(path for path in changed if path.startswith(checks_prefix))
    if changes:
        check_records(REPO, P.project_id, *snapshot, changes)
    if checks:
        product_validation.check_records(REPO, P.project_id, *snapshot, checks)
    return True


def save(message, force_push=False, *, local_only=False):
    """Возвращает (тронуто ли общее, режим/состояние слияния, успех операции)."""
    specs = pathspecs()
    if not message:
        # БЕЗ СООБЩЕНИЯ НИЧЕГО НЕ СОХРАНЯЕТСЯ, и это касается обоих вызовов без слов:
        # «показать» и --push. Раньше --push шёл дальше по общему пути - пересобирал
        # каталог и выгрузку базы, тем самым СОЗДАВАЯ изменения, и падал на коммите с
        # пустым сообщением, которое git отвергает сам. Отправить накопленное значит
        # отправить то, что уже закоммичено; работа без слов о том, что сделано, коммитом
        # не становится.
        changed = git("status", "--porcelain", "--untracked-files=all", "--", *specs).stdout.strip().splitlines()
        for path in stray_files()[:20]:
            print("вне архитектуры, не взял бы: " + path)
        if changed:
            print("изменено файлов: %d (первые 30); каталог и выгрузка не пересобирались" % len(changed))
            for line in changed[:30]:
                print("  " + line)
            print('чтобы сохранить: python wt-ai-project-meta/infrastructure/deploy/tools/save.py "что сделал"')
        else:
            print("нечего сохранять: хранилище совпадает с рабочим деревом")
        if not force_push:
            return False, "dry", True
        cur = branch()
        state, touched, sent = synchronize_after_save(cur, True, versioned_store())
        return touched, state, sent and state != "conflict"
    store = versioned_store()
    product_changes = check_product_changes(store)
    run(sys.executable, str(P.admin_tools / "catalog.py"), echo=True)
    if store is not None:
        head = store.stage(message)
        # A plan starts from the saved requirement, decision and graph snapshot even
        # when the owner has only requested a local save and there is no code yet.
        from product_controls import read_policy

        if runtime_active(REPO) or product_changes or (store.direct and read_policy(REPO, P.project_id)):
            store.write_pointer(head)
    elif P.db.exists():
        run(sys.executable, str(P.deploy_tools / "db-export.py"), echo=True)
    sync_maps()
    changed = git("status", "--porcelain", "--untracked-files=all", "--", *specs).stdout.strip().splitlines()
    stray = stray_files()
    if stray:
        print("вне архитектуры, не беру (положи в local\\ или в папку проекта в репозитории):")
        for s in stray[:20]:
            print("  " + s)
    touched_common = False
    if changed:
        git("add", "-A", "--", *specs)
        commit_with_retry(message)
        print("сохранено: %s  (файлов: %d)" % (git("log", "-1", "--format=%h %s").stdout.strip(), len(changed)))
        touched_common = bool(git("diff", "--name-only", "HEAD~1", "HEAD", "--", *COMMON, check=False).stdout.strip())
    else:
        print("нечего сохранять: хранилище совпадает с рабочим деревом")
    if local_only:
        print("сохранение локальное: синхронизация пропущена")
        return touched_common, "local", True
    cur = branch()
    state, touched, sent = synchronize_after_save(cur, force_push, store)
    # общее, пришедшее с другой машины (облачная сессия правила admin), тоже открывает запрос
    return touched_common or touched, state, sent and state != "conflict"


def open_mr(mr, cur, message):
    """Открыть запрос из ветки mr в main или сообщить, что он уже открыт (push его обновил).

    gh может отсутствовать или быть не авторизован - это не ошибка сохранения: ветка уже
    в origin, и запрос открывается руками по напечатанной ссылке.
    """
    origin = git("remote", "get-url", "origin").stdout.strip()
    if origin.startswith("file:") or (REPO / origin).exists():
        print("ветка %s доступна для локального просмотра" % mr)
        return True
    try:
        r = run("gh", "pr", "list", "--head", mr, "--state", "open", "--json", "url",
                "--jq", ".[0].url", cwd=REPO, check=False)
    except FileNotFoundError:
        # gh нет на машине вовсе: subprocess не возвращает код, а бросает - и save.py падал
        # уже после отправки ветки запроса
        print("gh на этой машине нет: ветка %s отправлена, открой запрос в main руками" % mr)
        return True
    if r.returncode != 0:
        print("gh не ответил (%s): ветка %s отправлена, открой запрос в main руками"
              % (r.stderr.strip()[:80] or "без текста", mr))
        return True
    if r.stdout.strip():
        print("запрос уже открыт и обновлён: " + r.stdout.strip())
        return True
    title = ("admin из %s: %s" % (cur, message or "общее обновлено"))[:250]
    body = ("Правка общего (CLAUDE.md, README.md, .gitignore, .gitattributes, infrastructure/admin/) из ветки %s.\n\n"
            "Проверено перед отправкой: ветка проекта содержит текущий main, и в запросе нет "
            "ни одной папки журнала проекта - только общее." % cur)
    r = run("gh", "pr", "create", "--base", "main", "--head", mr, "--title", title, "--body", body,
            "--draft", cwd=REPO, check=False)
    if r.returncode != 0:
        print("запрос не создан: " + (r.stderr.strip()[:200] or "без текста"))
        return False
    out = r.stdout.strip().splitlines()
    print("черновик запроса открыт: " + (out[-1] if out else mr))
    return True


def build_request(ref, source, message, *, branch_name=None):
    """Коммит запроса: дерево main, в котором общее заменено общим из ветки проекта.

    Собирается во временном индексе прямо в хранилище объектов - рабочая копия для этого
    не нужна и не заводится. Копия в чат-проекте одна (ветка projects/<id>), в local\\ рабочих
    копий не бывает, а переключать ветку у работающих чатов нельзя.

    Возвращает sha коммита или None, если общее в main и так совпадает.
    """
    # Общее лежит в корне репозитория, поэтому дерево запроса - это верхний уровень main,
    # в котором общие записи заменены записями из ветки проекта. Собирается из готовых
    # объектов (ls-tree + mktree): ни индекс, ни рабочая копия для этого не нужны.
    if git("cat-file", "-e", "%s:infrastructure/layout.json" % source, check=False).returncode == 0 and git("cat-file", "-e", "%s:infrastructure/layout.json" % ref, check=False).returncode != 0:
        raise SystemExit("смена раскладки требует отдельного структурного выпуска; общий PR не смешивает старый main и infrastructure")
    entries = {}
    for line in git("ls-tree", ref).stdout.splitlines():
        entries[line.split("\t", 1)[1]] = line
    entries.pop(".agents", None)  # client bundle sources moved to infrastructure/adapters
    for path in COMMON:
        ent = git("ls-tree", source, "--", path).stdout.strip()
        if ent:
            entries[path] = ent
        else:
            entries.pop(path, None)          # в ветке проекта пути нет - не будет и в запросе
    listing = "".join(entries[k] + "\n" for k in sorted(entries))
    # Байтами, а не текстом: в текстовом режиме Windows превратил бы \n в \r\n, и mktree
    # завёл бы записи с возвратом каретки в имени - "infrastructure\admin\r" вместо "admin".
    r = subprocess.run(["git", "-C", str(REPO), "mktree"], input=listing.encode("utf-8"),
                       capture_output=True)
    if r.returncode != 0:
        raise SystemExit("дерево запроса не собрать: " + r.stderr.decode("utf-8", "replace").strip()[:300])
    tree = r.stdout.decode("utf-8", "replace").strip()
    if tree == git("rev-parse", "%s^{tree}" % ref).stdout.strip():
        return None
    parent = git("rev-parse", ref).stdout.strip()
    return git("commit-tree", tree, "-p", parent,
               "-m", "общее из %s: %s" % (branch_name or source, message or "обновление")).stdout.strip()


def promote(message, merge_state="merged"):
    """Общее (CLAUDE.md, README.md, .gitignore, .gitattributes, .claude\\, infrastructure\\admin\\) из ветки проекта -> main
    ЧЕРЕЗ ЗАПРОС НА СЛИЯНИЕ. Прямого push в main нет: main меняется только слиянием запроса.

    Ветка запроса requests/<id> собирается заново от main и уходит в origin; ветку проекта
    не переключаем и рабочих копий не заводим.

    Две проверки перед отправкой:
      1) ветка проекта содержит текущий main - иначе снимок общего затрёт правку соседнего
         проекта, и молча: после затирания слияние main в ветку проходит чисто;
      2) в запросе нет ничего, кроме общего, - ни одной папки журнала проекта.
    """
    cur = branch()
    if cur == "main":
        print("уже в main")
        return True
    if git("status", "--porcelain", "--", *COMMON).stdout.strip():
        raise SystemExit('в общем есть несохранённое - сначала: python infrastructure/deploy/tools/save.py "что сделал"')
    remote = git("remote", "get-url", "origin", check=False).returncode == 0
    ref = "refs/remotes/origin/main" if remote else "refs/heads/main"
    if remote:
        fetched = git("fetch", "-q", "origin", "refs/heads/main:" + ref, check=False)
        if fetched.returncode:
            print("не удалось получить актуальный main для запроса: " + fetched.stderr.strip()[:200])
            return False
    base = git("rev-parse", "--verify", ref + "^{commit}", check=False).stdout.strip()
    if not base:
        raise SystemExit("ветки main нет")
    source = git("rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
    if merge_state == "conflict" or git("merge-base", "--is-ancestor", base, source, check=False).returncode != 0:
        print("запрос в main не открываю: %s не влит в %s.\n"
              "  Влей руками (git merge %s), разреши конфликт и повтори save -\n"
              "  иначе запрос затрёт правку общего из соседнего проекта." % (ref, cur, ref))
        return False
    mr = MR_BRANCH + P.project_id
    commit = build_request(base, source, message, branch_name=cur)
    if commit is None:
        print("main уже содержит всё общее из %s" % cur)
        return True
    changed = git("diff", "--name-only", "%s..%s" % (base, commit)).stdout.split()
    from architecture_scope import require
    require(REPO)
    removed = set(git("diff", "--name-only", "--diff-filter=D", base, commit, "--", ".agents").stdout.splitlines())
    outside = [p for p in changed if p.split("/", 1)[0] not in COMMON and p not in removed]
    if outside:
        print("в запрос попало не общее - отменяю: " + ", ".join(outside[:10]))
        return False
    if remote and any(git("ls-tree", "-r", "--name-only", revision, "--", ".github/workflows/").stdout.strip()
                      for revision in (base, commit)):
        print("запрос остаётся локальным: в main или кандидате есть определения удалённых запусков")
        git("update-ref", "refs/heads/" + mr, commit)
        return False
    if remote:
        # Refresh the request-branch lease and verify that the reviewed main is still current.
        fetched = git("fetch", "-q", "--prune", "origin", check=False)
        if fetched.returncode:
            print("не удалось подтвердить базу запроса перед отправкой: " + fetched.stderr.strip()[:200])
            return False
        current_main = git("ls-remote", "--exit-code", "origin", "refs/heads/main", check=False)
        if current_main.returncode:
            print("не удалось подтвердить базу запроса перед отправкой: " + current_main.stderr.strip()[:200])
            return False
        if current_main.stdout.partition("\t")[0] != base:
            print("main изменился во время сборки запроса; синхронизируй ветку и повтори сохранение")
            return False
    git("update-ref", "refs/heads/" + mr, commit)
    print("в запрос: %s" % git("log", "-1", "--format=%h %s", commit).stdout.strip())
    if not remote:
        print("удалённой копии нет: ветка %s готова, влей её в main руками" % mr)
        return True                        # локальную ветку оставляем: вливать больше нечего
    r = git("push", "-q", "--force-with-lease", "origin",
            "%s:refs/heads/%s" % (commit, mr), check=False)
    if r.returncode != 0 and not landed(mr, commit):
        print("ветку запроса не отправить: " + (r.stderr.strip()[:200] or "без текста"))
        return False                       # ветка осталась локально - отправить можно вручную
    ok = open_mr(mr, cur, message)
    git("branch", "-D", mr, check=False)   # отправлена: дальше живёт в origin, локально не нужна
    return ok


def pull():
    """Актуализация перед запросом сессии (хук UserPromptSubmit; решение владельца 30.09.2026): работа других
    машин (origin/projects/<id>) и main - в эту ветку, их строки базы - в базу (построчно, db-export.py), карты -
    в корень. Коммитов, кроме слияния и выгрузки после него, не делает.

    Печатает мало и только пришедшее - перечитывание дорого: нет перемен - ни строки; пришло - одна строка с
    путями; карты Claude Code со старта не перечитывает, поэтому их правка печатается дифом (до 30 строк);
    файлы, которые модель уже читала, Claude Code помечает изменёнными на диске сам - перечитывается только
    нужное; строки базы уже в базе, ledger.py читает её."""
    cur = branch()
    store = versioned_store()
    reserved = None
    if store is not None and store.origin:
        remote, reserved = publication_protocol.observe(git, store.pid)
        if not remote:
            return
        if reserved:
            publication_protocol.require_lineage(git, store, reserved)
    before = git("rev-parse", "HEAD").stdout.strip()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        state, _ = merge_all(cur, store=store, reserved=reserved)
        store = versioned_store()
        if store is not None and state != "conflict" and not net_down():
            anchor = publication_protocol.require_lineage(git, store, reserved) if reserved else None
            store.receive(anchor=anchor)
    out = buf.getvalue().splitlines()
    for n in NOTES:
        print("актуализация: " + n)
    if state == "conflict":
        if runtime_active(REPO):
            raise ValueError("Journal synchronization stopped on a Git conflict. Local work is preserved.")
        # слияние отменено и само не пройдёт: save.py упрётся в тот же конфликт, и Stop попросит модель
        print("актуализация: " + next((l for l in out if "не влил" in l), "конфликт слияния")
              + " - слияние отменено; разреши по «Грабли» (infrastructure/admin/knowledge/chat-project-storage.md)")
    came = [f for f in git("diff", "--name-only", "-z", before, "HEAD", check=False).stdout.split("\0") if f]
    if not came:
        return
    quiet = ("/index/", "/sessions/")
    shown = [f for f in came if not any(q in "/" + f for q in quiet)]
    rest = len(came) - len(shown)
    print("актуализация: пришло с других машин и из main %d файл(ов)%s%s%s" % (
        len(came), ": " if shown else "", ", ".join(shown[:6]) + (" ..." if len(shown) > 6 else ""),
        "; журналы сессий и выгрузка базы - %d (строки уже в базе)" % rest if rest else ""))
    for line in out:
        if "правили обе машины" in line:
            print("  " + line.strip())
    for m in [f for f in ("CLAUDE.md", "projects/" + P.project_id + "/CLAUDE.md") if f in came]:
        diff = [l[:200] for l in git("diff", "-U0", before, "HEAD", "--", m, check=False).stdout.splitlines()
                if l[:1] in "+-" and not l.startswith(("+++", "---"))]
        print("  карта %s изменилась (%d строк):" % (m, len(diff)))
        for l in diff[:30]:
            print("    " + l)
    try:
        for line in sync_adapter():
            print("  " + line)
    except Exception as e:
        print("  адаптер корня не сверен: %s" % e)


def sync_adapter():
    adapter = local_cfg().get("aiAdapter", "claude")
    if adapter == "codex":
        import codex_harness
        return codex_harness.sync_root(P.root, REPO, P.project_id)
    if adapter != "claude":
        raise ValueError("неизвестный aiAdapter: " + str(adapter))
    import claude_harness
    return claude_harness.sync_root(P.project, REPO, P.project_id) + claude_harness.map_budget(REPO, P.project_id)


def root_claude():
    """<корень>\\.claude по общему набору и журналу (claude_harness.py) и бюджет карт. Сбой здесь
    сохранения не роняет: копии навыков - удобство, а не состояние проекта."""
    try:
        for line in sync_adapter():
            print(line)
    except Exception as e:
        print("адаптер корня не сверен: %s" % e)


def db_recovery_pending(*, local_only=False):
    activation = activation_marker(P.local, P.project_id)
    if activation.exists():
        reason = ("не завершён переход на Dolt (%s); повторите dolt-migrate.py --activate для этого проекта"
                  % activation.relative_to(P.local).as_posix())
    elif (P.local / "index/legacy-restore-pending").exists():
        reason = ("не завершено восстановление старым инструментом (local/index/legacy-restore-pending); "
                  "перенеси частичную базу в резервную копию и повтори развёртывание")
    elif (P.local / "cloud-db-sync.json").exists():
        reason = "не завершено восстановление облачной базы (local/cloud-db-sync.json); повтори init-project.py --cloud"
    else:
        return False
    try:
        save_state.fail(P.local, reason, local_only=local_only)
    except Exception as exc:
        print("не удалось записать статус сохранения: %s" % exc, file=sys.stderr)
    print("сохранение не завершено: %s" % reason, file=sys.stderr)
    return True


def require_live_database():
    store = versioned_store()
    if store is not None:
        store.require_bound()
        return
    rel = (P.index / "db-text").relative_to(REPO).as_posix()
    if not P.db.is_file() and git("ls-tree", "-r", "--name-only", "HEAD", "--", rel).stdout.strip():
        raise SystemExit("локальной базы %s нет, а её выгрузка уже в Git; восстанови её через init-project.py "
                         "(в облаке с --cloud), затем повтори сохранение" % P.db)


def _main(*, prepare_scope=None) -> int:
    if {"-h", "--help"} & set(sys.argv[1:]):   # --help не сохраняет и не выгружает (30.09.2026 save.py --help
        print(__doc__)                         # закоммитил работу под сообщением «--help»)
        return 0
    args = sys.argv[1:]
    options = ("--promote", "--push", "--auto", "--pull", "--local-only")
    scopes = [a for a in args if a.startswith("--scope=")]
    bad = [a for a in args if a.startswith("-") and a not in options and a not in scopes]
    if bad:   # иначе ключ уходил в текст коммита: --dry-run сохранял и отправлял
        print("неизвестный ключ %s - ничего не сделано; ключи: %s; справка: save.py --help"
              % (" ".join(bad), ", ".join(options)))
        return 2
    do_promote = "--promote" in args
    do_push = "--push" in args
    do_auto = "--auto" in args
    do_pull = "--pull" in args
    local_only = "--local-only" in args
    message = " ".join(a for a in args if a not in options and a not in scopes).strip()
    if local_only and (not message or do_push or do_pull or do_promote):
        print('для --local-only нужно сообщение; --push, --pull и --promote несовместимы с локальным сохранением')
        return 2
    packaged = runtime_active(REPO)
    if scopes:
        from scoped_save import read_scope

        if len(scopes) != 1 or not packaged or not local_only or do_auto or not scopes[0].partition('=')[2]:
            raise ValueError('Scoped saves require one --scope=<manifest.json> and --local-only in a package-backed journal')
        scope = read_scope(Path(scopes[0].partition('=')[2]), REPO)
    else:
        scope = None
    if packaged:
        if do_promote:
            raise ValueError("Release architecture changes from the package source repository")
        if do_pull and do_push:
            raise ValueError("Select either --pull or --push")
        if do_pull:
            require_package_storage_origin()
        elif not do_push:
            local_only = True
            os.environ.update(GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1')
    if db_recovery_pending(local_only=local_only):
        return 1
    global NET_SKIP
    NET_SKIP = do_auto or do_pull
    pending = P.local / "promote-pending"     # автосохранение тронуло общее: запрос - за следующим save.py
    if not (REPO / ".git").exists():
        raise SystemExit("в %s нет git - см. README.md репозитория, раздел «Развернуть чат-проект»" % REPO)
    lock = Lock(report=not (do_pull or local_only))
    if do_pull:
        lock.WAIT_SEC = 20              # хук ждёт не дольше своего срока; не дождался - актуализирует следующий
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(lock)
        except SystemExit as e:
            if not do_pull or packaged:
                raise
            print("актуализация пропущена: %s" % e)
            return 0
        if db_recovery_pending(local_only=local_only):
            return 1
        if not packaged:
            install_hook()
        cur = branch()
        if cur == "HEAD":
            raise SystemExit("HEAD отсоединён: переключись на ветку проекта (git switch projects/<id>) и повтори")
        if cur == "main" and not do_promote:
            raise SystemExit("журнал сохраняют из ветки проекта, а не из main: git switch projects/<id>")
        if not P.repo_project.is_dir():
            # 30.09.2026: в недоразвёрнутом облаке id взялся из имени папки корня (user), и save.py
            # отправил бы работу в новую ветку projects/user
            raise SystemExit("журнала проекта %s в дереве нет (%s): проект не развёрнут - init-project.py "
                             "(в облаке --cloud) или ключ projectId в local\\paths.json" % (P.project_id, P.repo_project))
        common_changes = git("diff", "HEAD", "--name-only", "--", *COMMON).stdout.strip()
        common_untracked = git("ls-files", "--others", "--exclude-standard", "--", *COMMON).stdout.strip()
        if packaged:
            from guard_commit import check_package_paths

            if cur != project_branch():
                raise ValueError("Save a package-backed journal on its canonical projects/<id> branch")
            staged = git("diff", "--cached", "--no-renames", "--name-only", "-z").stdout
            work = git("diff", "--no-renames", "--name-only", "-z", "--", project_branch(), PACKAGE_LOCK).stdout
            new = git("ls-files", "--others", "--exclude-standard", "-z", "--", project_branch()).stdout
            candidates = sorted(set(filter(None, (staged + work + new).split("\0"))))
            check_package_paths(P.project_id, candidates if scope is None else scope['paths'],
                                verify_projection(REPO, P.project_id, core_only=True))
            if common_changes or common_untracked:
                raise ValueError("Edit architecture files in the package source repository")
            install_hook()
        elif common_changes or common_untracked:
            from architecture_scope import require
            require(REPO)
        if not packaged:
            sparse()
        session = session_branch(cur)
        if do_promote and session:
            raise SystemExit("из ветки облачной сессии запрос в main не открывается: общее доставляется в %s, "
                             "а запрос открывает save.py на ПК (сам, когда вольёт его, или --promote)"
                             % project_branch())
        if merge_db_marker().exists():
            if scope is not None:
                raise ValueError('Finish the pending journal recovery before a scoped save')
            if not (message or do_push or do_pull or do_promote):
                raise SystemExit("восстановление базы не завершено; повтори save.py --push или сохрани с сообщением")
            recover_merge_db(cur)
        if message or do_push or do_pull:
            require_live_database()
        if scope is not None:
            from scoped_save import commit

            if prepare_scope is not None:
                if git('rev-parse','HEAD').stdout.strip() != scope['gitHead']:
                    raise ValueError('Refresh the workspace checkpoint from the new journal HEAD')
                prepare_scope(scope)
            result = commit(REPO, P.project_id, versioned_store(), scope, message, git, check_product_changes)
            print(json.dumps(result, ensure_ascii=False))
            record(True, local_only=True)
            return 0
        if do_pull:
            try:
                pull()
            except SystemExit as e:
                if packaged or merge_db_marker().exists():
                    raise
                print("актуализация пропущена: %s" % e)
            return 0
        # sent - всё влито и отправлено: код 1 при конфликте и отказе push, иначе хук Stop сбоя не видит,
        # и его ветка «конфликт - модель решает» была недостижима (ревью 30.09.2026)
        ok, sent, touched_common, state = True, True, False, "dry"
        if message or do_push or not do_promote:
            if packaged and do_push:
                # Keep a durable local commit even if the origin is missing or the transfer fails.
                if message:
                    with journal_git_environment(offline=True):
                        save(message, local_only=True)
                        record(True, local_only=True)
                    print("Local journal saved. Synchronization is pending confirmation.")
                require_package_storage_origin()
                touched_common, state, sent = save("", force_push=True)
            else:
                touched_common, state, sent = save(message, force_push=do_push, local_only=local_only)
        if touched_common and session:
            print("общее тронуто: запрос в main откроет save.py на ПК, когда вольёт %s" % project_branch())
        elif do_auto or local_only:
            if touched_common:
                atomic_write(pending, message)
                print("общее тронуто: запрос в main откроет следующий save.py без --auto")
        elif not packaged and (do_promote or touched_common or pending.exists()):
            ok = promote(message, state)
            if ok and pending.exists():
                pending.unlink()
    if state != "dry":
        record(sent and ok, local_only=local_only)
    root_claude()
    return 0 if ok and sent else 1


def record(sent, *, local_only=False):
    ahead = git("rev-list", "--count", "origin/%s..HEAD" % project_branch(), check=False).stdout.strip()
    save_state.update(P.local, sent, int(ahead or 0), "; ".join(FAILS), NOTES, local_only=local_only)
    if sent:
        import sqlite3
        from cycle_supervisor import confirmed_save, enabled

        try:
            if enabled(REPO, P.project_id, timeout=0.12):
                confirmed_save(REPO, P.project_id, git("rev-parse", "--verify", "HEAD").stdout.strip())
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
            print(f"Journal saved; local supervisor could not confirm it: {error}", file=sys.stderr)


@journal_git_environment()
def main() -> int:
    try:
        if "--local-only" in sys.argv[1:]:
            os.environ.update(GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1')
        return _main()
    except (Exception, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (None, 0):
            return 0
        reason = str(exc) or type(exc).__name__
        FAILS.append(reason)
        try:
            args = sys.argv[1:]
            record(False, local_only="--local-only" in args or (
                runtime_active(REPO) and not {"--push", "--pull", "--promote"}.intersection(args)))
        except Exception as state_error:
            print("не удалось записать статус сохранения: %s" % state_error, file=sys.stderr)
        print("сохранение не завершено: %s" % reason, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

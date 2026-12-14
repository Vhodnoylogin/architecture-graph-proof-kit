"""Единая точка, где скрипт узнаёт все пути.
Теги: пути, инструменты

    from paths import P
    P.root, P.project, P.project_id, P.repo, P.repo_project, P.tools, P.index, P.knowledge,
    P.history, P.chats, P.admin, P.admin_tools, P.admin_knowledge, P.local, P.db, P.scratch, P.dev

Ничего не зашито. Раскладка выводится от расположения этого файла: <корень>\\<репо>\\infrastructure\\deploy\\tools\\paths.py

    <корень>            корень чат-проекта - НЕ под git; в нём открывают сессии, приложение подписывает
                        проект его именем
      CLAUDE.md         карта проекта: первой строкой импортирует общую карту @<репо>/CLAUDE.md;
                        копия хранится в <репо>\\projects\\<id>\\CLAUDE.md, сводит save.py
      .claude\\          настройки сессий; settings.json с claudeMdExcludes для копий карт в репо
      <репо>\\           рабочее дерево репозитория чат-проектов (ai-project-meta), ветка projects/<id>
        CLAUDE.md       ветка main: адаптер общей карты AI.md
        infrastructure\\admin\\          ветка main: управление архитектурой - пути, каталог, реестр, выгрузка,
                        сохранение, развёртка, хук
        projects\\<id>\\           журнал активного проекта: CLAUDE.md, tools\\, index\\, knowledge\\,
                        history\\, goals\\<цель>\\, sessions\\, chats\\<чат>\\. Папки других проектов
                        рядом к активному не относятся;
                        активный задаётся ключом projectId в local\\paths.json, иначе веткой git
                        projects/<id>, иначе единственной папкой журнала в дереве (ветка облачной
                        сессии claude/... id не несёт)
      local\\            временные, неверсионируемые файлы: база, выгрузки, кеши, кадры, черновики, ключи
      dev\\              разработка: рабочие копии бизнес-репозитория, у него свой git

Предметной области здесь нет: admin одинаков для всех чат-проектов и знает только архитектуру.
Свои пути проект добавляет файлом projects\\<id>\\tools\\paths_ext.py с функцией extend(P, cfg): он
подключается при первом обращении к предметному полю. Поля ядра имеют приоритет. Расширение не подключилось - строка в stderr, архитектурные пути работают.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from layout import project_path
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent
_DEPLOY = _TOOLS.parent
_REPO = _DEPLOY.parent.parent
_ADMIN = _REPO / "infrastructure" / "admin"            # рабочее дерево git
_ROOT = _REPO.parent             # корень чат-проекта
_LOCAL = _ROOT / "local"
_LOCAL.mkdir(parents=True, exist_ok=True)
_SERVICE = ("local", "dev", "store", _REPO.name)   # папки корня, которые не являются проектом

_CONFIG = _LOCAL / "paths.json"
# Только архитектурные ключи: всё предметное (пути к внешним программам и прочее)
# читает из этого же файла расширение проекта, своими умолчаниями.
_DEFAULTS = {
    "appFolder": "",
    "projectId": "",
    "python": "python",
}
if not _CONFIG.exists():
    _CONFIG.write_text(json.dumps(_DEFAULTS, indent=2), encoding="utf-8")
# PowerShell пишет json с BOM, поэтому utf-8-sig, а не utf-8.
_cfg = {**_DEFAULTS, **json.loads(_CONFIG.read_text(encoding="utf-8-sig"))}


def _app_folder() -> Path:
    """Папка чат-проекта, распознаваемая картой адаптера: обычно сам корень (в нём CLAUDE.md и открывают сессии);
    иначе - ключ appFolder или подпапка корня с CLAUDE.md (кроме служебных)."""
    if _cfg.get("appFolder") and (_ROOT / _cfg["appFolder"]).is_dir():
        return _ROOT / _cfg["appFolder"]
    if (_ROOT / "CLAUDE.md").exists():
        return _ROOT
    for d in sorted(_ROOT.iterdir()):
        if d.is_dir() and d.name not in _SERVICE and not d.name.startswith(".") and (d / "CLAUDE.md").exists():
            return d
    return _ROOT


def _branch() -> str:
    """Ветка git репозитория (в рабочей копии .git - файл со ссылкой)."""
    g = _REPO / ".git"
    try:
        if g.is_file():
            gd = g.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip()
            g = Path(gd) if Path(gd).is_absolute() else (_REPO / gd).resolve()
        head = (g / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: refs/heads/"):
            return head[len("ref: refs/heads/"):]
    except (OSError, IndexError):
        pass
    return ""


def _journal_dirs() -> list:
    """Папки журналов в рабочем дереве: папка верхнего уровня со своим CLAUDE.md - так же их
    узнаёт хук pre-commit. В ветке projects/<id> такая папка одна."""
    skip = ("admin", "deploy") + _SERVICE
    return sorted(d.name for d in (_REPO / "projects").glob("*")
                  if d.is_dir() and d.name not in skip and not d.name.startswith(".")
                  and any((d / n).exists() for n in ("AI.md", "CLAUDE.md")))


def _in_main(name: str) -> bool:
    """Папка есть в main - значит, пришла с общим набором и своим журналом не считается."""
    import subprocess
    for ref in ("origin/main", "main"):
        try:
            r = subprocess.run(["git", "-C", str(_REPO), "ls-tree", "--name-only", ref, "--", "projects/" + name, name],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
        except OSError:
            return False
        if r.returncode == 0:
            return bool(r.stdout.strip())
    return False


def _project_id() -> str:
    """Активный проект: projectId из local\\paths.json, иначе ветка (кроме main), иначе единственный
    журнал в рабочем дереве, иначе имя папки проекта."""
    if _cfg.get("projectId"):
        return _cfg["projectId"]
    b = _branch()
    if b.startswith("projects/"):
        # ветка проекта зовётся projects/<id>: род ветки в имени, а id - её хвост
        return b.split("/", 1)[1]
    if b and b != "main" and "/" not in b:
        return b                         # прежняя раскладка: ветка и есть id
    # Ветка другого рода (ветка облачной сессии claude/...) id не несёт: слэша в id не бывает.
    # Журнал в дереве такой ветки один - он и активный. Журнал, пришедший с main (repo-admin с
    # 28.09.2026), не свой: иначе сессия от main сохранялась бы в чужую ветку projects/repo-admin.
    j = [d for d in _journal_dirs() if not _in_main(d)]
    if len(j) == 1:
        return j[0]
    return _app_folder().name.lower().replace(" ", "-")


class _Paths:
    root = _ROOT                       # корень чат-проекта (не под git)
    project = _app_folder()            # папка чат-проекта (распознаётся картой адаптера) (CLAUDE.md, .claude)
    project_id = _project_id()         # активный проект = ветка и подпапка в репозитории

    # репозиторий чат-проектов
    repo = _REPO
    admin = _ADMIN
    admin_tools = _ADMIN / "tools"
    deploy = _DEPLOY
    deploy_tools = _TOOLS
    deploy_knowledge = _DEPLOY / "knowledge"
    admin_knowledge = _ADMIN / "knowledge"
    repo_project = project_path(_REPO, project_id)  # журнал активного проекта: всё его версионируемое
    tools = repo_project / "tools"
    index = repo_project / "index"
    knowledge = repo_project / "knowledge"
    history = repo_project / "history"
    chats = repo_project / "chats"

    # временное, неверсионируемое
    local = _LOCAL
    index_data = _LOCAL / "index"
    db = _LOCAL / "index" / "index.db"
    scratch = _LOCAL / "scratch"
    local_chats = _LOCAL / "chats"
    local_history = _LOCAL / "history"

    # разработка: свой git
    dev = _ROOT / "dev"

    python = _cfg["python"]
    _extended = False

    def __getattr__(self, name):
        # Resolve legacy project fields only when a project tool asks for one.
        if name.startswith('_') or self._extended:
            raise AttributeError(name)
        self._extended = True
        _load_ext()
        return object.__getattribute__(self, name)


P = _Paths()
for _d in (P.scratch, P.index_data, P.local_chats, P.local_history):
    _d.mkdir(parents=True, exist_ok=True)


def _load_ext() -> None:
    """Предметные пути проекта: projects\\<id>\\tools\\paths_ext.py, функция extend(P, cfg).

    admin одинаков для всех проектов и о предметной области не знает; проект дополняет тот же P.
    Ошибка расширения не должна ронять инструменты архитектуры - о ней строка в stderr.
    """
    ext = P.repo_project / "tools" / "paths_ext.py"
    if not ext.exists():
        return
    was = sys.dont_write_bytecode
    sys.dont_write_bytecode = True      # иначе рядом с расширением заводится __pycache__
    try:
        spec = importlib.util.spec_from_file_location("paths_ext", ext)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        project = _Paths()
        project._extended = True
        mod.extend(project, dict(_cfg))
        for name, value in vars(project).items():
            if not name.startswith('_') and not hasattr(_Paths, name):
                setattr(P, name, value)
    except (Exception, SystemExit) as e:
        print("paths_ext не подключён (%s): %s" % (ext, e), file=sys.stderr)
    finally:
        sys.dont_write_bytecode = was

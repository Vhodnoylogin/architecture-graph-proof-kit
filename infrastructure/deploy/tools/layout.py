"""Read-only layout contract, shared by deployment, saving and Git guards."""
from pathlib import Path
import re

VERSION = 2
ROOT_FILES = ("AI.md", "CLAUDE.md", "AGENTS.md", "README.md", ".gitignore", ".gitattributes")
COMMON = (*ROOT_FILES, ".claude", ".github", "infrastructure")
RESERVED = {"admin", "deploy", "infrastructure", "projects", "local", "dev", "store"}

def project_relative(pid):
    if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", pid) or pid in RESERVED:
        raise ValueError("неверный id чат-проекта")
    return "projects/" + pid

def project_path(repo, pid):
    repo = Path(repo).resolve()
    path = repo / project_relative(pid)
    if not path.resolve().is_relative_to((repo / "projects").resolve()) or (repo / "projects").resolve() != repo / "projects":
        raise ValueError("путь журнала выходит из projects")
    if path.resolve() != path:
        raise ValueError("журнал не должен ссылаться на другую папку")
    legacy = repo / pid
    if any((legacy / n).is_file() for n in ("AI.md", "CLAUDE.md")):
        raise ValueError("обнаружен прежний журнал " + pid + "; сначала выполнить отдельную миграцию в projects/" + pid)
    return path

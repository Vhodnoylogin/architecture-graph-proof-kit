"""Проверка актуальности знания по зафиксированным исходникам. Теги: архитектура, знание"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "infrastructure" / "deploy" / "tools"))
from storage_io import atomic_write

VERSION = 1


def safe_path(repo: Path, project_id: str, name: str) -> Path:
    if not isinstance(name, str):
        raise ValueError("путь знания должен быть строкой")
    portable = PurePosixPath(name.replace("\\", "/"))
    allowed = {"AI.md", "CLAUDE.md", "AGENTS.md", "README.md", ".gitignore", ".gitattributes"}
    if portable.is_absolute() or not portable.parts or ".." in portable.parts:
        raise ValueError("ожидается относительный путь внутри общего набора или своего журнала")
    if not (portable.parts[0] in {"infrastructure", ".claude", ".agents", ".github"} or
            len(portable.parts) > 2 and portable.parts[:2] == ("projects", project_id) or name in allowed):
        raise ValueError("чужие журналы и внешние файлы не входят в контекст этого проекта")
    if any(part in {".git", "local", "dev", "settings.local.json"} for part in portable.parts):
        raise ValueError("локальные данные, настройки и Git-служебные файлы не входят в знание")
    path = repo / Path(*portable.parts)
    if not path.resolve().is_relative_to(repo.resolve()):
        raise ValueError("ссылка ведёт за пределы репозитория")
    actual = path.resolve().relative_to(repo.resolve()).parts
    if any(part in {".git", "local", "dev", "settings.local.json"} for part in actual):
        raise ValueError("ссылка ведёт в локальные или служебные данные")
    if portable.parts[0] == "projects" and actual[:2] != ("projects", project_id):
        raise ValueError("ссылка ведёт в чужой журнал")
    if portable.parts[0] != "projects" and actual and actual[0] == "projects":
        raise ValueError("общий путь не должен вести в журнал проекта")
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_path(repo: Path, project_id: str, common: bool) -> Path:
    return repo / ("infrastructure/admin/knowledge/knowledge-checks.json" if common else "projects/" + project_id + "/index/knowledge-checks.json")


def read_manifest(path: Path) -> dict:
    if not path.exists():
        return {"version": VERSION, "records": {}}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("records"), dict):
        raise ValueError("неподдерживаемая или повреждённая запись проверки знания: " + str(path))
    return data


def records(repo: Path, project_id: str) -> dict:
    common = read_manifest(manifest_path(repo, project_id, True))["records"]
    project = read_manifest(manifest_path(repo, project_id, False))["records"]
    for name in common:
        if name.startswith("projects/" + project_id + "/"):
            raise ValueError("общая запись проверки не должна хранить журнал проекта")
    for name in project:
        if not name.startswith("projects/" + project_id + "/"):
            raise ValueError("проектная запись проверки не должна подменять общее знание")
    return {**common, **project}


def attest(repo: Path, project_id: str, name: str, source_names: list[str], *, at: str,
           actor: str, evidence: list[str], common: bool = False) -> dict:
    if common:
        from architecture_scope import require
        require(repo)
    doc = safe_path(repo, project_id, name)
    canonical = doc.relative_to(repo).as_posix()
    is_project = canonical.startswith("projects/" + project_id + "/")
    if common == is_project:
        raise ValueError("общая проверка хранится с --common, проектная — в журнале своего проекта")
    if not source_names or not actor.strip() or not evidence or not all(x.strip() for x in evidence):
        raise ValueError("нужны исходники, автор записи и основание проверки; инструмент сам факт не подтверждает")
    sources = {}
    for source in source_names:
        path = safe_path(repo, project_id, source)
        sources[path.relative_to(repo).as_posix()] = digest(path)
    record = {"documentSha256": digest(doc), "sources": sources, "checkedAt": at,
              "actor": actor, "evidence": evidence}
    path = manifest_path(repo, project_id, common)
    data = read_manifest(path)
    data["records"][canonical] = record
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return record


def check(repo: Path, project_id: str, name: str, all_records: dict | None = None) -> dict:
    path = safe_path(repo, project_id, name)
    canonical = path.relative_to(repo).as_posix()
    data = records(repo, project_id) if all_records is None else all_records
    record = data.get(canonical)
    result = {"path": canonical, "status": "not_tracked", "changed": []}
    if not path.is_file():
        result["status"] = "missing"
        return result
    if not record:
        return result
    if not isinstance(record, dict) or not isinstance(record.get("sources"), dict) or not record.get("documentSha256"):
        raise ValueError("повреждена запись проверки " + canonical)
    result.update(checkedAt=record.get("checkedAt"), actor=record.get("actor"), evidence=record.get("evidence", []))
    if digest(path) != record["documentSha256"]:
        result["changed"].append(canonical)
    for source, expected in record["sources"].items():
        source_path = safe_path(repo, project_id, source)
        if not source_path.is_file() or digest(source_path) != expected:
            result["changed"].append(source)
    result["status"] = "needs_review" if result["changed"] else "current"
    return result

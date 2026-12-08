"""Trace a project's requirements and check the declared inputs to its evidence."""
from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

import knowledge_freshness as freshness
from layout import project_relative

KINDS = {
    "requirement", "definition", "assumption", "derived-requirement",
    "invariant", "contract", "obligation", "evidence",
}
METHODS = {"formal-proof", "model-check", "test", "review", "measurement", "observation"}
SPECIFICATION_KINDS = {"requirement", "derived-requirement", "invariant"}


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate requirements field: {key}")
        fields[key] = value
    return fields


def _strings(values):
    return (isinstance(values, list) and all(isinstance(value, str) for value in values)
            and len(set(values)) == len(values))


def scoped_path(repo, project_id, name):
    if not isinstance(name, str) or any(char in name for char in "\\:\0"):
        raise ValueError("Expected a portable repository-relative requirements path")
    if PurePosixPath(name).as_posix() != name:
        raise ValueError(f"Non-canonical requirements path: {name}")
    path = freshness.safe_path(repo, project_id, name)
    if path.resolve() != path:
        raise ValueError(f"Requirements paths must refer directly to project or shared files: {name}")
    return path


def _load(repo, project_id, project, manifest_bytes):
    data = json.loads(manifest_bytes.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    if (not isinstance(data, dict) or data.keys() != {"version", "entries"}
            or type(data["version"]) is not int or data["version"] != 1
            or not isinstance(data["entries"], list)):
        raise ValueError("Expected a version 1 requirements manifest with entries")
    entries = {}
    evidence_docs = set()
    for item in data["entries"]:
        if not isinstance(item, dict) or not {"id", "kind", "document"} <= item.keys():
            raise ValueError("Each requirements entry needs id, kind and document")
        entry_id, kind, document = item["id"], item["kind"], item["document"]
        if (not isinstance(entry_id, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", entry_id)
                or entry_id in entries):
            raise ValueError(f"Invalid or duplicate requirements ID: {entry_id}")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError(f"{entry_id}: unknown requirements kind")
        fields = {"id", "kind", "document", "dependsOn", "sources"}
        if kind == "evidence":
            fields.add("method")
            method = item.get("method")
            if not isinstance(method, str) or method not in METHODS:
                raise ValueError(f"{entry_id}: expected a recognized evidence method")
        deps, sources = item.get("dependsOn", []), item.get("sources", [])
        if item.keys() - fields or not _strings(deps) or not _strings(sources):
            raise ValueError(f"{entry_id}: unknown fields or invalid dependencies or sources")
        if (not isinstance(document, str) or not document.startswith("knowledge/")
                or not document.endswith(".md")):
            raise ValueError(f"{entry_id}: document must be Markdown under the owning journal's knowledge/")
        document = f"{project}/{document}"
        scoped_path(repo, project_id, document)
        if kind == "evidence":
            if document.casefold() in evidence_docs:
                raise ValueError(f"{entry_id}: evidence needs its own document")
            evidence_docs.add(document.casefold())
        for source in sources:
            scoped_path(repo, project_id, source)
        entries[entry_id] = {**item, "document": document, "dependsOn": deps, "sources": sources}
    for entry_id, entry in entries.items():
        deps = entry["dependsOn"]
        if any(dependency not in entries for dependency in deps):
            raise ValueError(f"{entry_id}: unknown dependency")
        if any(entries[dependency]["kind"] == "evidence" for dependency in deps):
            raise ValueError(f"{entry_id}: evidence cannot be a premise")
        if entry["kind"] == "evidence" and (len(deps) != 1 or entries[deps[0]]["kind"] != "obligation"):
            raise ValueError(f"{entry_id}: evidence must point to one obligation")
        if entry["kind"] != "evidence" and entry["document"].casefold() in evidence_docs:
            raise ValueError(f"{entry_id}: evidence documents cannot be used as specification documents")
    try:
        order = list(TopologicalSorter({key: entry["dependsOn"] for key, entry in entries.items()}).static_order())
    except CycleError as error:
        raise ValueError(f"Requirements dependency cycle: {' -> '.join(error.args[1])}") from error
    grounded = set()
    for entry_id in order:
        entry = entries[entry_id]
        if entry["kind"] == "requirement" or grounded.intersection(entry["dependsOn"]):
            grounded.add(entry_id)
        if entry["kind"] == "obligation" and entry_id not in grounded:
            raise ValueError(f"{entry_id}: obligation must trace to a requirement")
    return entries


def _evidence(repo, project_id, entries, entry, manifest, manifest_digest, records):
    paths = {manifest}
    visited = set()
    pending = [entry["id"]]
    while pending:
        entry_id = pending.pop()
        if entry_id in visited:
            continue
        visited.add(entry_id)
        item = entries[entry_id]
        paths.add(item["document"])
        paths.update(item["sources"])
        pending.extend(item["dependsOn"])
    document = entry["document"]
    paths.discard(document)
    state = freshness.check(repo, project_id, document, records)
    record = records.get(document, {})
    if not isinstance(record, dict) or not isinstance(record.get("sources", {}), dict):
        raise ValueError(f"Invalid attestation for {document}")
    recorded = record.get("sources", {})
    unrecorded = paths - recorded.keys()
    if state["status"] == "current" and (unrecorded or recorded.get(manifest) != manifest_digest):
        state["status"] = "needs_review"
    return {
        "id": entry["id"], "method": entry["method"], "inputs": state,
        "requiredSources": sorted(paths), "unrecordedSources": sorted(unrecorded),
    }


def load_entries(repo: Path, project_id: str, manifest_bytes: bytes) -> dict:
    return _load(repo.resolve(), project_id, project_relative(project_id), manifest_bytes)


def _coverage(entries, obligations, selected):
    by_requirement = {
        key: [] for key, item in entries.items() if item["kind"] in SPECIFICATION_KINDS
    }
    for key, obligation in obligations.items():
        methods = {
            method: {"current": [], "stale": [], "unverified": [], "missing": []} for method in sorted(METHODS)
        }
        for item in obligation["evidence"]:
            state = {"current": "current", "needs_review": "stale",
                     "not_tracked": "unverified", "missing": "missing"}[item["inputs"]["status"]]
            methods[item["method"]][state].append(item["id"])
        status = ("no-evidence" if not obligation["evidence"] else
                  "current-inputs" if any(method["current"] for method in methods.values()) else
                  "needs-review")
        coverage = {"id": key, "status": status, "methods": methods}
        stack, seen = list(obligation["dependsOn"]), set()
        while stack:
            dependency = stack.pop()
            if dependency in seen:
                continue
            seen.add(dependency)
            if dependency in by_requirement:
                by_requirement[dependency].append(coverage)
            stack.extend(entries[dependency]["dependsOn"])
    return {
        "scope": "selected-obligation" if selected else "journal-requirement-manifest",
        "requirements": [
            {"id": key, "kind": entries[key]["kind"],
             "status": "has-obligations" if records else "no-obligation",
             "obligations": sorted(records, key=lambda record: record["id"])}
            for key, records in sorted(by_requirement.items()) if records or not selected
        ],
    }


def report(repo: Path, project_id: str, obligation_id: str | None = None) -> dict:
    """Report input freshness at read time. Evidence outcomes remain in their own records."""
    repo = repo.resolve()
    project = project_relative(project_id)
    manifest = f"{project}/knowledge/requirements.json"
    path = scoped_path(repo, project_id, manifest)
    try:
        manifest_bytes = path.read_bytes()
    except FileNotFoundError:
        if obligation_id is not None:
            raise ValueError(f"Unknown obligation: {obligation_id}") from None
        return {"manifest": manifest, "status": "not_configured", "obligations": []}
    entries = _load(repo, project_id, project, manifest_bytes)
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    obligations = {
        key: {"id": key, "document": entry["document"], "dependsOn": entry["dependsOn"], "evidence": []}
        for key, entry in entries.items() if entry["kind"] == "obligation"
    }
    if obligation_id is not None:
        if obligation_id not in obligations:
            raise ValueError(f"Unknown obligation: {obligation_id}")
        obligations = {obligation_id: obligations[obligation_id]}
    records = freshness.records(repo, project_id)
    for entry in entries.values():
        if entry["kind"] == "evidence" and entry["dependsOn"][0] in obligations:
            obligations[entry["dependsOn"][0]]["evidence"].append(
                _evidence(repo, project_id, entries, entry, manifest, manifest_digest, records)
            )
    if path.read_bytes() != manifest_bytes:
        raise ValueError("Requirements manifest changed during inspection; run the report again")
    return {"manifest": manifest, "status": "loaded", "obligations": list(obligations.values()),
            "coverage": _coverage(entries, obligations, obligation_id is not None)}

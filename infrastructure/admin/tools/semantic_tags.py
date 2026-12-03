"""Offline canonical tag senses, equivalent aliases and explicit ambiguity.

Tags: инструменты, сущность, архитектура
The JSON dictionary defines new IDs; legacy taxonomy rows keep their existing IDs.
Legacy stems are topic-discovery hints, not assertions of synonym equivalence.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Iterable

DEFAULT_DICTIONARY = Path(__file__).with_name("tag-senses.json")
VERSION = 1


def normalize(value: str) -> str:
    """Normalize case and whitespace without stemming or removing accents."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


@dataclass(frozen=True)
class Sense:
    id: str
    definition: str
    kind: str = "topic"
    category: str = ""
    context: tuple[str, ...] = ()
    aliases: tuple[tuple[str, str], ...] = ()
    broader: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        aliases: dict[str, list[str]] = {}
        for language, phrase in self.aliases:
            aliases.setdefault(language, []).append(phrase)
        return {"id": self.id, "definition": self.definition, "kind": self.kind,
                "category": self.category, "context": list(self.context),
                "aliases": aliases, "broader": list(self.broader)}


@dataclass(frozen=True)
class Resolution:
    raw: str
    status: str
    candidates: tuple[Sense, ...] = ()
    reason: str = ""

    @property
    def canonical_ids(self) -> tuple[str, ...]:
        return tuple(s.id for s in self.candidates)

    @property
    def canonical_id(self) -> str | None:
        return self.candidates[0].id if self.status == "resolved" else None

    def to_dict(self) -> dict:
        return {"raw": self.raw, "status": self.status,
                "canonical_id": self.canonical_id,
                "canonical_ids": list(self.canonical_ids),
                "candidates": [s.to_dict() for s in self.candidates], "reason": self.reason}


def _strings(value, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError(f"{field} must be a list of nonempty strings")
    return tuple(dict.fromkeys(value))


def _sense(row: dict, *, legacy: bool = False) -> Sense:
    if not isinstance(row, dict):
        raise ValueError("sense must be an object")
    allowed = {"id", "definition", "kind", "category", "context", "aliases", "broader"}
    if set(row) - allowed:
        raise ValueError("unknown sense fields: " + ", ".join(sorted(set(row) - allowed)))
    for field in ("id", "definition", "kind", "category"):
        allow_empty = legacy and field in {"definition", "category"}
        if not isinstance(row.get(field), str) or not allow_empty and not row[field].strip():
            raise ValueError(f"sense {field} must be a nonempty string")
    tag = row["id"]
    if tag != tag.strip() or re.search(r"\s|[,;]", tag):
        raise ValueError(f"invalid canonical ID: {tag!r}")
    aliases = row.get("aliases", {})
    if not isinstance(aliases, dict):
        raise ValueError(f"aliases for {tag} must map languages to phrase lists")
    pairs = []
    for language, phrases in aliases.items():
        if not isinstance(language, str) or not language.strip():
            raise ValueError("alias language must be a nonempty string")
        pairs.extend((language, p) for p in _strings(phrases, f"aliases.{language}"))
    return Sense(tag, row["definition"], row["kind"], row["category"],
                 _strings(row.get("context", []), "context"), tuple(sorted(pairs)),
                 _strings(row.get("broader", []), "broader"))


class TagDictionary:
    """Validated senses. Canonical IDs and exact equivalent phrases resolve safely."""

    def __init__(self, senses: Iterable[Sense], legacy_vocab=(), fingerprint="", *, legacy_only_ids=None):
        self.senses: dict[str, Sense] = {}
        self._ids: dict[str, str] = {}
        for sense in senses:
            key = normalize(sense.id)
            if key in self._ids:
                raise ValueError(f"duplicate canonical ID: {sense.id}")
            self.senses[sense.id] = sense
            self._ids[key] = sense.id
        self.legacy_vocab: list[tuple[str, str, list[str]]] = []
        self._legacy: dict[str, set[str]] = {}
        imported: set[str] = set()
        for tag, meaning, stems in legacy_vocab:
            key = normalize(tag)
            if key not in self._ids:
                self.senses[tag] = Sense(tag, meaning)
                self._ids[key] = tag
                imported.add(tag)
            canonical = self._ids[key]
            self.legacy_vocab.append((canonical, meaning, list(stems)))
            for stem in stems:
                phrase = normalize(stem.lstrip("="))
                if phrase:
                    self._legacy.setdefault(phrase, set()).add(canonical)
        # A restored snapshot includes all senses, so provenance must be explicit.
        if legacy_only_ids is not None:
            imported |= set(legacy_only_ids)
            known_legacy = {tag for tag, _, _ in self.legacy_vocab}
            if not imported <= set(self.senses) or not imported <= known_legacy:
                raise ValueError("legacy_only_ids must identify existing legacy canonical senses")
        self.legacy_only_ids = frozenset(imported)
        self.alias_conflicts: list[dict[str, str]] = []
        conflicts: set[tuple[str, str, str]] = set()
        self._aliases: dict[str, set[str]] = {}
        for sense in self.senses.values():
            for _, phrase in sense.aliases:
                key = normalize(phrase)
                if key in self._ids and self._ids[key] != sense.id:
                    reserved = self._ids[key]
                    if reserved in self.legacy_only_ids:
                        conflict = (key, sense.id, reserved)
                        if conflict not in conflicts:
                            conflicts.add(conflict)
                            self.alias_conflicts.append({"alias": phrase, "proposed_id": sense.id,
                                                         "reserved_legacy_id": reserved})
                        continue
                    raise ValueError(f"alias {phrase!r} shadows canonical ID {self._ids[key]}")
                self._aliases.setdefault(key, set()).add(sense.id)
            for parent in sense.broader:
                if parent not in self.senses:
                    raise ValueError(f"dangling broader relation: {sense.id} -> {parent}")
                if parent == sense.id:
                    raise ValueError(f"self broader relation: {sense.id}")
        self._validate_relations()
        self.fingerprint = fingerprint

    def to_dict(self) -> dict:
        """Serialize complete scoped configuration for an index's SQLite snapshot.

        No file paths or live-dictionary references are stored. The source fingerprint
        remains a freshness marker; it is not an authentication signature.
        """
        return {"version": VERSION, "senses": [s.to_dict() for s in self.senses.values()],
                "legacy_vocab": [[tag, meaning, list(stems)]
                                 for tag, meaning, stems in self.legacy_vocab],
                "legacy_only_ids": sorted(self.legacy_only_ids),
                "fingerprint": self.fingerprint}

    @classmethod
    def from_dict(cls, data: dict) -> TagDictionary:
        """Restore a validated complete snapshot without reading the live dictionary."""
        if not isinstance(data, dict) or set(data) != {"version", "senses", "legacy_vocab", "legacy_only_ids", "fingerprint"}:
            raise ValueError("expected complete tag dictionary snapshot")
        if type(data["version"]) is not int or data["version"] != VERSION:
            raise ValueError(f"expected snapshot version {VERSION}")
        if not isinstance(data["senses"], list) or not isinstance(data["legacy_vocab"], list):
            raise ValueError("snapshot senses and legacy_vocab must be lists")
        fingerprint = data["fingerprint"]
        if not isinstance(fingerprint, str) or fingerprint and not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise ValueError("snapshot fingerprint must be a SHA-256 hex digest or empty")
        legacy = []
        for row in data["legacy_vocab"]:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError("legacy vocabulary row must be [tag, meaning, stems]")
            tag, meaning, stems = row
            if not isinstance(tag, str) or not tag.strip() or not isinstance(meaning, str):
                raise ValueError("legacy tag must be nonempty and meaning must be a string")
            if tag != tag.strip() or re.search(r"\s|[,;]", tag):
                raise ValueError(f"invalid legacy canonical ID: {tag!r}")
            _strings(stems, "legacy stems")
            legacy.append((tag, meaning, list(stems)))
        legacy_ids = {normalize(tag) for tag, _, _ in legacy}
        senses = []
        fields = {"id", "definition", "kind", "category", "context", "aliases", "broader"}
        for row in data["senses"]:
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError("snapshot must include every field of each full sense")
            tag = row.get("id")
            is_legacy = isinstance(tag, str) and normalize(tag) in legacy_ids
            senses.append(_sense(row, legacy=is_legacy))
        known = {normalize(s.id) for s in senses}
        if legacy_ids - known:
            raise ValueError("snapshot omits a legacy canonical sense")
        legacy_only = _strings(data["legacy_only_ids"], "legacy_only_ids")
        if len(legacy_only) != len(data["legacy_only_ids"]):
            raise ValueError("duplicate legacy_only_ids")
        return cls(senses, legacy, fingerprint, legacy_only_ids=legacy_only)

    def _validate_relations(self) -> None:
        done: set[str] = set()
        active: set[str] = set()

        def visit(tag):
            if tag in active:
                raise ValueError(f"cyclic broader relation: {tag}")
            if tag in done:
                return
            active.add(tag)
            for parent in self.senses[tag].broader:
                visit(parent)
            active.remove(tag)
            done.add(tag)

        for tag in self.senses:
            visit(tag)

    def _ancestors(self, tag: str) -> set[str]:
        out: set[str] = set()
        todo = list(self.senses[tag].broader)
        while todo:
            parent = todo.pop()
            if parent not in out:
                out.add(parent)
                todo.extend(self.senses[parent].broader)
        return out

    def resolve(self, raw: str, *, sense_id: str | None = None,
                parent: str | None = None) -> Resolution:
        """Canonical IDs bypass ambiguity. Hints only narrow candidates, never invent one.

        A parent hint is an exact canonical ID or uniquely resolved alias of an ancestor.
        Context/category strings describe senses; they do not automatically select them.
        """
        key = normalize(raw)
        if key in self._ids:
            return Resolution(raw, "resolved", (self.senses[self._ids[key]],), "canonical_id")
        ids = set(self._aliases.get(key, ()))
        reason = "alias"
        if not ids:
            ids = set(self._legacy.get(key, ()))
            reason = "legacy_hint"
        if sense_id is not None:
            selected = self._ids.get(normalize(sense_id))
            ids &= {selected} if selected is not None else set()
        if parent is not None:
            parent_result = self.resolve(parent)
            if parent_result.status != "resolved":
                ids.clear()
            else:
                ids = {tag for tag in ids if parent_result.canonical_id in self._ancestors(tag)}
        candidates = tuple(self.senses[tag] for tag in sorted(ids))
        status = "resolved" if len(ids) == 1 else "ambiguous" if ids else "unknown"
        if not ids and (sense_id is not None or parent is not None):
            reason = "hint_not_matched"
        elif not ids:
            reason = "no_match"
        return Resolution(raw, status, candidates, reason)

    def resolve_explicit(self, raw_tags: Iterable[str]) -> tuple[set[str], list[Resolution]]:
        """Select resolved tags; return ambiguous and unknown inputs for caller diagnostics.

        The caller may retain unknown historical raw tags separately. An ambiguous input
        is never inserted as either candidate and never silently replaced with a raw tag.
        """
        selected, unresolved = set(), []
        for raw in raw_tags:
            result = self.resolve(raw)
            if result.status == "resolved":
                selected.add(result.canonical_id)
            else:
                unresolved.append(result)
        return selected, unresolved

    def expand_tag(self, canonical_id: str, *, include_legacy: bool = False) -> tuple[str, ...]:
        """Return one sense's equivalents; broader categories are never synonyms.

        Shared ambiguous aliases are omitted: persisting them in a flat tag channel
        would make both senses equivalent. include_legacy adds topic hints explicitly.
        """
        tag = self._ids.get(normalize(canonical_id))
        if tag is None:
            return ()
        phrases = [tag]
        phrases.extend(p for _, p in self.senses[tag].aliases
                       if self._aliases.get(normalize(p)) == {tag})
        if include_legacy:
            phrases.extend(stem.lstrip("=") for t, _, stems in self.legacy_vocab
                           if t == tag for stem in stems
                           if self.resolve(stem.lstrip("=")).canonical_id == tag)
        return tuple(dict.fromkeys(phrases))

    def as_vocab(self) -> list[tuple[str, str, list[str]]]:
        """Return catalog tuple rows; discovery stems remain separate from expand_tag()."""
        stems: dict[str, list[str]] = {}
        for tag, _, hints in self.legacy_vocab:
            stems.setdefault(tag, []).extend(hints)
        return [(tag, sense.definition,
                 list(dict.fromkeys(stems.get(tag, []) + ["=" + p for p in self.expand_tag(tag)])))
                for tag, sense in self.senses.items()]


def load_dictionary(vocab=(), paths: Iterable[Path | str] | None = None, *,
                    overlays: Iterable[Path | str] = ()) -> TagDictionary:
    """Load legacy rows plus authoritative JSON additions; no prose is mined for new IDs.

    None loads the bundled dictionary. [] loads legacy vocabulary only. An absent
    explicitly requested file is an error. Identical rows across files are additive;
    any conflicting duplicate ID, or duplicate within one file, is rejected.
    """
    legacy = [(tag, meaning, list(stems)) for tag, meaning, stems in vocab]
    selected = [DEFAULT_DICTIONARY] if paths is None else [Path(p) for p in paths]
    digest = hashlib.sha256()
    digest.update(json.dumps({"version": VERSION, "legacy": legacy},
                             ensure_ascii=False, sort_keys=True).encode("utf-8"))
    senses: dict[str, Sense] = {}
    for path in selected:
        blob = path.read_bytes()
        digest.update(len(blob).to_bytes(8, "big"))
        digest.update(blob)
        data = json.loads(blob.decode("utf-8-sig"))
        if not isinstance(data, dict) or set(data) != {"version", "senses"} or data["version"] != VERSION:
            raise ValueError(f"{path}: expected dictionary version {VERSION} and senses")
        if not isinstance(data["senses"], list):
            raise ValueError(f"{path}: senses must be a list")
        local: set[str] = set()
        for row in data["senses"]:
            sense = _sense(row)
            key = normalize(sense.id)
            if key in local:
                raise ValueError(f"{path}: duplicate canonical ID: {sense.id}")
            local.add(key)
            if key in senses and senses[key] != sense:
                raise ValueError(f"{path}: conflicting duplicate sense: {sense.id}")
            senses[key] = sense
    base = TagDictionary(senses.values(), legacy)
    effective = dict(base.senses)
    for path in map(Path, overlays):
        blob = path.read_bytes()
        digest.update(b'alias-overlay\0' + len(blob).to_bytes(8, 'big') + blob)
        data = json.loads(blob.decode('utf-8-sig'))
        if (not isinstance(data, dict) or set(data) != {'version', 'aliases'}
                or type(data['version']) is not int or data['version'] != 1 or not isinstance(data['aliases'], list)):
            raise ValueError(f'{path}: expected alias overlay version 1 and aliases')
        for row in data['aliases']:
            if not isinstance(row, dict) or set(row) != {'sense_id', 'aliases'} or not isinstance(row['sense_id'], str):
                raise ValueError(f'{path}: overlay rows require sense_id and language aliases only')
            selected = base.resolve(row['sense_id'])
            if selected.status != 'resolved' or selected.reason != 'canonical_id':
                raise ValueError(f'{path}: overlay target is not an existing canonical ID: {row["sense_id"]!r}')
            tag = selected.canonical_id
            current = effective[tag]
            addition = _sense({**current.to_dict(), 'aliases': row['aliases']}, legacy=tag in base.legacy_only_ids)
            effective[tag] = replace(current, aliases=tuple(sorted(set(current.aliases + addition.aliases))))
    return TagDictionary(effective.values(), legacy, digest.hexdigest(), legacy_only_ids=base.legacy_only_ids)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Resolve canonical tag senses offline as JSON")
    parser.add_argument("term", help="Canonical ID or exact alias phrase")
    parser.add_argument("--sense", help="Canonical sense ID hint")
    parser.add_argument("--parent", help="Canonical ancestor ID or unambiguous ancestor alias")
    parser.add_argument("--dictionary", action="append", type=Path,
                        help="JSON dictionary path (repeat for additive files; replaces bundled path)")
    parser.add_argument('--overlay', action='append', type=Path, help='Project alias overlay; cannot change sense definitions')
    args = parser.parse_args(argv)
    try:
        dictionary = load_dictionary(paths=args.dictionary, overlays=args.overlay or ())
        result = dictionary.resolve(args.term, sense_id=args.sense, parent=args.parent)
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    raise SystemExit(main())

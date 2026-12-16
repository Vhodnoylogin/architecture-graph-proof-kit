"""Catalogue of tools and knowledge: available sources and their discovery tags.

Tags: инструменты, хранилище

Derives four catalogue datasets from file headers:

    tools      scripts in tools, index and shared tools: name, kind, description, parameters
    docs       knowledge, chat reports, history, goals, goal chronicles and sessions: name, title, summary
    tags       tags for all entries: kind, name, tag, tag origin
    tag_vocab  shared infrastructure/admin/knowledge/tags.md plus projects/<id>/knowledge/tags.md

Direct Dolt projects derive catalogue and search results from files in memory. Legacy projects
cache the datasets in index.db and scoped Markdown sections and tool headers in search.db.
Paths come from file locations and the paths module.

    python infrastructure/admin/tools/catalog.py            rebuild
    python infrastructure/admin/tools/catalog.py --show     rebuild and show summary
    python infrastructure/admin/tools/catalog.py --check [--deep] [--repair]  JSON diagnostic / explicit repair
    python infrastructure/admin/tools/ledger.py tool "<word>"  tool names and descriptions
    python infrastructure/admin/tools/ledger.py find <tag> <tag>  canonical knowledge tags
    python infrastructure/admin/tools/ledger.py search <words>  knowledge, reports, maps and skills

Explicit tags use a separate Tags: line in the first 12 Markdown lines or 14 script lines.
Legacy Russian tag markers remain supported. Otherwise tags are inferred from the name and
description using the shared and project tags.md stem dictionaries. Unknown explicit tags are
retained and reported; extend the vocabulary rather than creating competing synonyms.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import io
import search_engine
import semantic_tags
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger  # noqa: E402 - ledger owns the shared table definitions
from paths import P  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

TOOLS = P.tools
DB = P.db
VOCAB = P.admin_knowledge / "tags.md"
DERIVED_TABLES = ('tools', 'docs', 'tags', 'tag_vocab')


class SearchSnapshotChanged(RuntimeError):
    """An optional search snapshot changed while it was being captured."""

ACTION = {
    "apply", "place", "install", "fix", "rebuild", "regroup", "swap", "move", "rename",
    "delete", "remove", "make", "create", "add", "set", "split", "merge", "consolidate",
    "relocate", "reorganize", "recat", "clean", "cleanup", "tidy", "dedup", "sync",
    "register", "finalize", "adjust", "reset", "restore", "rollback", "enable", "drop",
    "insert", "fill", "stage", "batch", "expand", "port", "harvest", "rescue", "save",
}
QUESTION = {
    "audit", "scan", "check", "verify", "validate", "find", "list", "compare", "diff",
    "report", "dump", "analyze", "probe", "inspect", "who", "count", "map", "coverage",
    "stats", "census", "summarize", "parse", "render", "strings", "headers", "info",
    "wins", "needs", "usage", "drift", "gaps", "conflicts", "catalog", "export",
}
# Markers identifying database-querying tools. Project additions use indexMarkers
# in projects/<id>/index/catalog-hints.json without editing shared admin.
INDEX_MARKERS = ["sqlite3", "index.db", "ledger.py"]
_hints = P.index / "catalog-hints.json"
if _hints.exists():
    try:
        INDEX_MARKERS += [str(m) for m in
                          json.loads(_hints.read_text(encoding="utf-8-sig")).get("indexMarkers", [])]
    except (ValueError, AttributeError, TypeError) as e:   # Invalid object/list input must not crash the catalogue
        print("could not read catalog-hints.json (%s)" % e)

# Preserve legacy Russian header markers alongside English Tags:.
SKIP_LINE = re.compile(
    r"^\s*#?\s*(-\*-|!|\u0423\u0421\u0422\u0410\u0420\u0415\u041b\u041e|\u0417\u0430\u043c\u0435\u043d\u0430:|\u041e\u0441\u0442\u0430\u0432\u043b\u0435\u043d|\u041d\u0435 \u0441\u0442\u0440\u043e\u0438\u0442\u044c|ASCII only|Read-only\.?$|coding[:=]|(?:[\u0422\u0442]\u0435\u0433\u0438|[Tt]ags):)"
)
TAG_LINE = re.compile(r"^\s*(?:#|//|--|<!--)?\s*(?:[\u0422\u0442]\u0435\u0433\u0438|[Tt]ags):\s*(.+?)\s*(?:-->)?\s*$")
TOKEN = re.compile(r"[a-z\u0430-\u044f\u0451][a-z\u0430-\u044f\u04510-9\-.]*")


# --- vocabulary ---------------------------------------------------------------

def load_vocab() -> list[tuple[str, str, list[str]]]:
    """Read (tag, meaning, stems) from the shared and active-project tags.md tables.
    Shared architectural tags remain portable; subject tags belong to the project.
    Dictionaries are additive: same-named tags combine their stems and join distinct explanations
    with semicolons instead of overriding one another."""
    out, seen = [], {}
    for path in (P.repo / "infrastructure/admin/knowledge/tags.md", P.repo / "projects" / P.project_id / "knowledge/tags.md"):
        if not path.exists():
            continue
        from knowledge_freshness import safe_path
        safe_path(P.repo, P.project_id, path.relative_to(P.repo).as_posix())
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 3 or cells[0].lower() in ("\u0442\u0435\u0433", "tag", "tag id", "canonical id", "") or set(cells[0]) <= {"-", " "}:
                continue
            stems = [s.strip().lower() for s in cells[2].split(",") if s.strip()]
            tag, meaning = cells[0].lower(), cells[1]
            if tag in seen:
                i = seen[tag]
                _, was, old = out[i]
                both = "; ".join(dict.fromkeys(x for x in (was, meaning) if x))
                out[i] = (tag, both, list(dict.fromkeys(old + stems)))
            else:
                seen[tag] = len(out)
                out.append((tag, meaning, stems))
    return out


def tags_for_text(text: str, vocab) -> set[str]:
    toks = set(TOKEN.findall(text.lower()))
    found = set()
    for tag, _, stems in vocab:
        for s in stems:
            if s.startswith("="):
                phrase = s[1:]
                pattern = r'(?<!\w)' + r'\s+'.join(re.escape(w) for w in phrase.split()) + r'(?!\w)'
                if re.search(pattern, text.lower()):
                    found.add(tag); break
            elif any(t.startswith(s) for t in toks):
                found.add(tag); break
    return found


def canon(raw: str, vocab) -> str | None:
    return tag_dictionary(vocab).resolve(raw).canonical_id


def tag_dictionary(vocab=None):
    shared = P.repo / 'infrastructure/admin/tools/tag-senses.json'
    paths = [shared if shared.is_file() else semantic_tags.DEFAULT_DICTIONARY]
    project = P.repo / 'projects' / P.project_id / 'knowledge/tag-senses.json'
    if P.project_id and project.is_file():
        from knowledge_freshness import safe_path
        safe_path(P.repo, P.project_id, project.relative_to(P.repo).as_posix())
        paths.append(project)
    overlay = P.repo / 'projects' / P.project_id / 'knowledge/tag-aliases.json'
    if overlay.is_file():
        from knowledge_freshness import safe_path
        safe_path(P.repo, P.project_id, overlay.relative_to(P.repo).as_posix())
    return semantic_tags.load_dictionary(load_vocab() if vocab is None else vocab, paths,
                                         overlays=[overlay] if overlay.is_file() else [])


def selected_tags(raw, vocab, dictionary):
    selected, unresolved = dictionary.resolve_explicit(raw)
    for result in unresolved:
        if result.status == 'ambiguous':
            raise ValueError('ambiguous tag ' + repr(result.raw) + ': choose a canonical sense ID from ' + ', '.join(result.canonical_ids))
        selected.add(result.raw.strip().lower())
    return selected


# --- header reading ----------------------------------------------------------

def head_lines(path: Path, limit: int = 14) -> list[str]:
    out = []
    try:
        with io.open(path, encoding="utf-8-sig", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= limit:
                    break
                out.append(line.rstrip("\n"))
    except OSError:
        pass
    return out


def explicit_tags(lines: list[str]) -> list[str]:
    for line in lines:
        m = TAG_LINE.match(line)
        if m:
            return [t.strip() for t in re.split(r"[,;]", m.group(1)) if t.strip()]
    return []


def describe(lines: list[str]) -> str:
    """The first meaningful header lines answer what the tool does."""
    picked = []
    for line in lines:
        s = line.strip()
        if not s:
            if picked:
                break
            continue
        if not (s.startswith("#") or s.startswith('"""') or s.startswith("<#")):
            if picked:
                break
            continue
        if SKIP_LINE.match(s):
            continue
        s = s.lstrip("#<> \t").strip('"').strip()
        if len(s) > 4:
            picked.append(s)
        if len(" ".join(picked)) > 220:
            break
    return " ".join(picked)[:300]


def kind_of(stem: str) -> str:
    if re.search(r"20\d{6}", stem):
        return "разовое"
    toks = set(re.split(r"[-_.]", stem.lower()))
    if toks & QUESTION:
        return "вопрос"
    if toks & ACTION:
        return "действие"
    return "прочее"


def params_of(text: str) -> str:
    m = re.search(r"param\s*\((.*?)\)\s*\n", text, re.S | re.I)
    if m:
        names = re.findall(r"\$(\w+)", m.group(1))
        return ", ".join(dict.fromkeys(names))
    names = re.findall(r"add_argument\(\s*['\"]--?([\w-]+)", text)
    return ", ".join(dict.fromkeys(names))


def scan_dirs():
    """Discover all regular scripts recursively across the standard directories.
    Earlier catalogues missed nested tools and index scripts, causing chats to recreate existing
    tools. Preserve top-level short names because callers already use them."""
    skip = {"__pycache__", ".venv", "node_modules", ".git", "retired", "tests"}
    for d, prefix in ((TOOLS, ""), (P.admin_tools, "infrastructure/admin/"), (P.deploy_tools, "infrastructure/deploy/"), (P.index, "index/")):
        if not d.exists():
            continue
        for pat in ("*.ps1", "*.py", "*.sh"):
            for path in sorted(d.rglob(pat)):
                if skip & set(path.relative_to(d).parts) or any("\u0423\u0421\u0422\u0410\u0420\u0415\u041b\u041e" in line for line in head_lines(path, 2)):
                    continue
                yield path, prefix + path.relative_to(d).as_posix()


def scan_docs(knowledge=None):
    """Yield notes and reports as (kind, name, path); report.md holds a report directory's text.
    Reports exist in two generations: history/REPORT-NN-* archives and chats/<chat>/ workspaces.
    New reports have used chat workspaces since 2026-09-17."""
    # Shared notes need prefixes like tools: otherwise same-named project/shared notes
    # collide on (kind, name) and break catalogue writes.
    for kdir, prefix in ((P.knowledge, ""), (P.admin_knowledge, "infrastructure/admin/"), (P.deploy_knowledge, "infrastructure/deploy/")):
        if kdir.exists():
            for path in sorted(kdir.rglob("*.md")):
                yield "знание", prefix + path.relative_to(kdir).with_suffix("").as_posix(), path
    from extensions import enabled
    if knowledge is None:
        knowledge = enabled(P.repo / "projects" / P.project_id, P.local, "knowledge-source")
    for name, source in knowledge.items():
        yield "знание", "extensions/" + name, Path(source["path"])
    if P.history.exists():
        for folder in sorted(P.history.glob("REPORT-*")):
            rep = folder / "report.md"
            if rep.exists():
                yield "отчёт", folder.name, rep
    if P.chats.exists():
        for folder in sorted(p for p in P.chats.iterdir() if p.is_dir()):
            rep = folder / "report.md"
            if rep.exists():
                yield "отчёт", "chats/" + folder.name, rep
            # Chat-derived knowledge lives in its knowledge directory and is searchable too.
            for path in sorted((folder / "knowledge").glob("*.md")):
                yield "знание", "chats/%s/%s" % (folder.name, path.stem), path
    # Include goals and sessions: before 2026-09-30, search found them but catalogue
    # traversal missed them, so find returned no results for their canonical tags.
    for folder in sorted(p for p in (P.repo_project / "goals").glob("*") if p.is_dir()):
        if (folder / "goal.md").exists():
            yield "цель", folder.name, folder / "goal.md"
        if (folder / "log.md").exists():            # Goal history excluded from the current goal.md state
            yield "хроника", folder.name, folder / "log.md"
    for path in sorted((P.repo_project / "sessions").glob("*.md")):
        yield "сессия", path.stem, path


def doc_title_summary(path: Path, text=None) -> tuple[str, str, str]:
    """Return the title, summary and text used to infer tags."""
    try:
        text = text[:4000] if text is not None else io.open(path, encoding="utf-8-sig", errors="replace").read(4000)
    except OSError:
        return "", "", ""
    title = ""
    summary = ""
    for para in re.split(r"\n\s*\n", text):
        p = para.strip()
        if not p:
            continue
        if not title and p.startswith("#"):
            title = p.lstrip("# ").splitlines()[0].strip()
            continue
        if title and not p.startswith("#") and not p.startswith("|") and not TAG_LINE.match(p):
            summary = re.sub(r"\s+", " ", p)[:300]
            break
    return title, summary, text[:1500]


SEARCH_SKIP = {"tests", ".venv", ".pytest_cache", ".git", "local", "dev", "store", "node_modules", "__pycache__", "db-text", "retired"}


def md_sections(path: Path, text: str | None = None) -> list:
    """Split Markdown into (heading line, heading, body); hashes inside code fences are not headings."""
    out, head, start, buf, fence = [], "", 1, [], None
    if text is None:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    for n, line in enumerate(text.splitlines(), 1):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence is not None:
            buf.append(line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= fence[1] and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = (marker[1][0], len(marker[1]))
            buf.append(line)
        elif re.match(r"#{1,6}\s", line):
            if head or "".join(buf).strip():
                out.append((start, head, "\n".join(buf)))
            head, start, buf = line.lstrip("#").strip(), n, []
        else:
            buf.append(line)
    if head or "".join(buf).strip():
        out.append((start, head, "\n".join(buf)))
    return out


def extension_payloads(descriptor, doc, paths):
    """Bind resolved extension payloads back to logical repo paths, including Windows 8.3 aliases."""
    canonical = descriptor.parent.resolve()
    for path in paths:
        relative = path.relative_to(canonical).as_posix()
        yield descriptor.parent / relative, doc['_contents'][relative]


def search_inputs(found=None, knowledge=None):
    """Exactly the allowed source set, plus activation state and catalog configuration hashes."""
    from extensions import enabled, load
    from knowledge_freshness import safe_path
    if P.project_id:
        safe_path(P.repo, P.project_id, 'projects/' + P.project_id + '/AI.md')
    if found is None:
        try:
            found = list(scan_dirs())
        except FileNotFoundError as error:
            raise SearchSnapshotChanged('search tool disappeared during index build') from error
    if knowledge is None:
        knowledge = enabled(P.repo / "projects" / P.project_id, P.local, "knowledge-source")
    active = {Path(v["path"]).resolve(): v["content"] for v in knowledge.values()}
    canonical_repo = P.repo.resolve()
    logical_active = {P.repo / path.relative_to(canonical_repo): raw for path, raw in active.items()}
    for path in logical_active:
        safe_path(P.repo, P.project_id, path.relative_to(P.repo).as_posix())
    for path, raw in active.items():
        if not path.is_file() or path.read_bytes() != raw:
            raise RuntimeError('active knowledge source changed during index build: ' + str(path))
    files = {}
    # Prune scope before enumeration, not after visiting every foreign journal.
    for base, dirs, names in os.walk(P.repo, followlinks=False):
        folder = Path(base)
        parts = folder.relative_to(P.repo).parts
        dirs[:] = sorted(d for d in dirs if d not in SEARCH_SKIP)
        if not parts:
            # Full clones also contain source-only material outside journal knowledge.
            dirs[:] = [d for d in dirs if d in {'infrastructure', '.agents', '.claude', '.github', 'projects'}]
            names = [n for n in names if n in {'AI.md', 'CLAUDE.md', 'AGENTS.md', 'README.md'}]
        if parts == ('projects',):
            dirs[:] = [d for d in dirs if P.project_id and d == P.project_id]
            continue
        if parts == ('projects', P.project_id):
            dirs[:] = [d for d in dirs if d != 'extensions']
        for name in sorted(names):
            if not name.endswith('.md'): continue
            path = folder / name
            safe_path(P.repo, P.project_id, path.relative_to(P.repo).as_posix())
            files[path] = active.get(path.resolve())
    # Enabled extension payloads are explicit and hash-pinned; never traverse disabled trees.
    files.update(logical_active)
    for path, _ in found:
        from knowledge_freshness import safe_path
        safe_path(P.repo, P.project_id, path.relative_to(P.repo).as_posix())
        files[path] = None
    profile = P.repo / "infrastructure/admin/tools/external-profiles.json"
    if profile.is_file(): files[profile] = None
    for dictionary in (P.repo / 'infrastructure/admin/tools/tag-senses.json',
                       P.repo / 'projects' / P.project_id / 'knowledge/tag-senses.json',
                       P.repo / 'projects' / P.project_id / 'knowledge/tag-aliases.json'):
        if dictionary.is_file(): files[dictionary] = None
    for name in ("catalog-hints.json",):
        path = P.repo / "projects" / P.project_id / "index" / name
        if path.is_file(): files[path] = None
    local = getattr(P, 'local', P.index_data.parent)
    config = local / 'extensions.json'
    state_raw = config.read_bytes() if config.exists() else b''
    state = json.loads(state_raw.decode('utf-8')) if state_raw else {'version': 1, 'enabled': {}}
    # enabled() validates every active descriptor, including kind and pinned content.
    for name in sorted(state['enabled']):
        journal = P.repo / 'projects' / P.project_id
        doc, paths, checksum = load(journal, name)
        if checksum != state['enabled'][name]:
            raise RuntimeError('active extension changed during index build: ' + name)
        descriptor = journal / 'extensions' / name / 'extension.json'
        files[descriptor] = None
        for path, raw in extension_payloads(descriptor, doc, paths):
            if path.resolve() in active and active[path.resolve()] != raw:
                raise RuntimeError('pinned knowledge source changed during index build')
            files[path] = raw
    inventory = {'@extensions': hashlib.sha256(state_raw).hexdigest()}
    contents = {}
    for path, pinned in files.items():
        from knowledge_freshness import safe_path
        safe_path(P.repo, P.project_id, path.relative_to(P.repo).as_posix())
        try:
            raw = path.read_bytes() if pinned is None else pinned
        except FileNotFoundError as error:
            raise SearchSnapshotChanged('search input disappeared during index build: ' + str(path)) from error
        contents[path] = raw
        inventory[path.relative_to(P.repo).as_posix()] = hashlib.sha256(raw).hexdigest()
    return contents, inventory


def search_is_current(db, inventory=None):
    if not db.is_file(): return False
    if inventory is None: _, inventory = search_inputs()
    from contextlib import closing
    try:
        with closing(sqlite3.connect(str(db))) as con:
            con.execute('BEGIN')
            meta = dict(con.execute('SELECT key,value FROM search_meta'))
            valid = not search_engine.validate(con)
        return valid and json.loads(meta.get('inventory', '{}')) == inventory
    except (sqlite3.Error, ValueError):
        return False


def uses_direct_catalog():
    from dolt_project import direct
    return bool(P.project_id and direct(P.repo / 'projects' / P.project_id))


def catalog_is_current(search_db=None, *, deep=False):
    """Validate one generation across search and header catalogues; never discard authored data."""
    from contextlib import closing
    if uses_direct_catalog():
        return True  # Queries read the current files without using a cached generation.
    search_db = search_db or P.index_data / 'search.db'
    _, inventory = search_inputs()
    if not search_is_current(search_db, inventory): return False
    main_db = getattr(P, 'db', P.index_data / 'index.db')
    if not main_db.is_file(): return False
    try:
        with closing(sqlite3.connect(str(main_db))) as con:
            con.execute('BEGIN')
            meta = dict(con.execute('SELECT key,value FROM _catalog_meta'))
            if meta.get('generation') != search_engine.generation(inventory): return False
            counts = json.loads(meta['counts'])
            if any(con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] != counts.get(table)
                   for table in DERIVED_TABLES): return False
        if deep:
            with closing(sqlite3.connect(str(search_db))) as con:
                con.execute('BEGIN')
                if search_engine.validate(con, deep=True): return False
        return True
    except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError):
        return False


def check_catalog(*, deep=False):
    """Read-only cache diagnostic, with explicit ownership of rebuildable tables."""
    from contextlib import closing
    if uses_direct_catalog():
        found, knowledge, contents, inventory, dictionary = catalog_sources()
        catalog_rows(found, knowledge, contents, dictionary)
        search_sections(contents, dictionary)
        validate_sources(contents, inventory)
        return {'version': 1, 'status': 'ok', 'deep': deep, 'current': True, 'errors': [],
                'stateOwnership': {'derivedFromFiles': list(DERIVED_TABLES), 'disposableDatabase': None,
                                   'preserved': 'Dolt author rows.'}}
    db = P.index_data / 'search.db'
    errors = []
    if db.is_file():
        with closing(sqlite3.connect(str(db))) as con:
            con.execute('BEGIN')
            errors = search_engine.validate(con, deep=deep)
    else:
        errors.append('search cache missing')
    current = catalog_is_current(db, deep=deep)
    return {'version': 1, 'status': 'ok' if current and not errors else 'invalid',
            'deep': deep, 'current': current, 'errors': errors,
            'stateOwnership': {'rebuildableTables': list(DERIVED_TABLES) + ['_catalog_meta'],
                               'disposableDatabase': 'search.db',
                               'preserved': 'All other main database tables, including authored and extension records.'}}


def search_sections(contents, dictionary):
    """Derive the scoped Markdown sections and static tool interfaces from captured bytes."""
    top = P.repo.name if P.repo.name.startswith("wt-") else "wt-" + P.repo.name   # Cloud clone and its link

    def rel(p):
        return top + "/" + p.relative_to(P.repo).as_posix()
    rows, metadata = [], []
    vocab = dictionary.as_vocab()
    profile_paths = {P.repo / 'infrastructure/admin/tools/external-profiles.json'}
    for descriptor, raw in contents.items():
        if descriptor.name == 'extension.json':
            doc = json.loads(raw.decode('utf-8'))
            if doc.get('kind') == 'tool-profile':
                profile_paths.update(descriptor.parent / name for name in doc['files'])

    def add(path, start, head, body, kind='section', end=0, names='', tags=''):
        rows.append((rel(path), start, head, body))
        metadata.append((len(rows), kind, end, names, tags))

    for path, raw in contents.items():
        name = path.relative_to(P.repo).as_posix()
        text = raw.decode('utf-8-sig', errors='replace')
        explicit = explicit_tags(text.splitlines()[:14])
        selected = selected_tags(explicit, vocab, dictionary) if explicit else tags_for_text(name + ' ' + text[:1500], vocab)
        # Phrase boundaries and canonical sense IDs must survive the tag channel.
        tags = json.dumps(sorted(selected), ensure_ascii=False)
        if path in profile_paths:
            data = json.loads(text)
            for name, profile in data.get('profiles', {}).items():
                start = next((i for i, line in enumerate(text.splitlines(), 1) if json.dumps(name) + ':' in line), 1)
                add(path, start, 'external profile ' + name, json.dumps(profile, ensure_ascii=False), 'profile', names=name, tags=tags)
        elif path.suffix == '.md':
            title = ''
            kind = 'skill' if path.name == 'SKILL.md' else 'section'
            for start, head, body in md_sections(path, text):
                title = title or head
                add(path, start, head if head == title else "%s / %s" % (title, head), body, kind, tags=tags)
        elif path.suffix in {'.py', '.ps1', '.sh'}:
            header = ledger.header_of(path, text)
            add(path, 1, 'tool ' + name, header, 'tool', names=path.name, tags=tags)
            for start, end, kind, names, body in search_engine.interfaces(path, text):
                add(path, start, kind + ' ' + names, body, kind, end, names, tags)
    return rows, metadata


def validate_sources(contents, inventory, found=None, knowledge=None):
    # Check pinned bytes, all inputs and activation again before replacing any tables.
    for path, raw in contents.items():
        try:
            unchanged = path.is_file() and path.read_bytes() == raw
        except FileNotFoundError:
            unchanged = False
        if not unchanged:
            raise SearchSnapshotChanged('source changed during index build: ' + str(path))
    if search_inputs(found, knowledge)[1] != inventory:
        raise SearchSnapshotChanged('search input inventory changed during index build')


def search_direct(stems, *, hydrate=True, body_limit=None, body_filter=None):
    """Search a fresh file snapshot without persisting or opening a database."""
    for attempt in range(3):
        try:
            contents, inventory = search_inputs()
            try:
                dictionary = tag_dictionary()
            except FileNotFoundError as error:
                raise SearchSnapshotChanged('optional search dictionary disappeared during capture') from error
            rows, metadata = search_sections(contents, dictionary)
            candidates = search_engine.file_candidates(rows, metadata, stems, dictionary, hydrate=hydrate,
                                                       body_limit=body_limit, body_filter=body_filter)
            validate_sources(contents, inventory)
            return inventory, candidates
        except SearchSnapshotChanged:
            if attempt == 2:
                raise
            time.sleep(.05 * (attempt + 1))


def build_search(found, knowledge=None) -> int:
    """Build the disposable search cache used by SQLite-based projects."""
    contents, inventory = search_inputs(found, knowledge)
    dictionary = tag_dictionary()
    rows, metadata = search_sections(contents, dictionary)
    P.index_data.mkdir(parents=True, exist_ok=True)
    validate_sources(contents, inventory, found, knowledge)
    con = sqlite3.connect(str(P.index_data / "search.db"), timeout=180)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DROP TABLE IF EXISTS pages")
        try:
            con.execute("CREATE VIRTUAL TABLE pages USING fts5(path UNINDEXED, line UNINDEXED, head, body)")
        except sqlite3.OperationalError:
            con.execute("CREATE TABLE pages (path TEXT, line INTEGER, head TEXT, body TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS source_snapshots(path TEXT PRIMARY KEY,sha256 TEXT,indexedAt TEXT)")
        con.execute("DELETE FROM source_snapshots")
        con.executemany("INSERT INTO pages VALUES (?,?,?,?)", rows)
        con.executemany("INSERT INTO source_snapshots VALUES (?,?,?)",
                        [(name, checksum, ledger.now()) for name, checksum in inventory.items()])
        search_engine.install(con, metadata, inventory, dictionary)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()
    return len(rows)


# --- build ----------------------------------------------------------------

def catalog_sources():
    from extensions import enabled
    found = sorted(scan_dirs(), key=lambda x: x[1])
    knowledge = enabled(P.repo_project, P.local, 'knowledge-source')
    contents, inventory = search_inputs(found, knowledge)
    return found, knowledge, contents, inventory, tag_dictionary()


def catalog_rows(found, knowledge, initial_contents, dictionary):
    vocab = dictionary.as_vocab()
    tool_rows, doc_rows, tag_rows = [], [], []
    unknown = {}

    def add_tags(kind, name, lines, auto_text):
        exp = explicit_tags(lines)
        if exp:
            for raw in exp:
                resolution = dictionary.resolve(raw)
                if resolution.status == 'ambiguous':
                    raise ValueError('ambiguous tag ' + repr(raw) + ': choose a canonical sense ID from ' + ', '.join(resolution.canonical_ids))
                t = resolution.canonical_id
                if t is None:
                    unknown.setdefault(raw, []).append(name)
                    t = raw.strip().lower()
                tag_rows.append((kind, name, t, "явный"))
        else:
            for t in sorted(tags_for_text(auto_text, vocab)):
                tag_rows.append((kind, name, t, "по словарю"))

    for path, display in found:
        text = initial_contents[path].decode('utf-8-sig', errors='replace')
        head = text.splitlines()[:14]
        stem = path.stem
        # Python headers begin with docstring quotes; PowerShell/shell headers use hashes.
        deprecated = bool(head and head[0].lstrip('#"\' <').startswith("\u0423\u0421\u0422\u0410\u0420\u0415\u041b\u041e"))
        summary = describe(head)
        tool_rows.append((
            display, kind_of(stem), summary, params_of(text),
            1 if deprecated else 0,
            1 if any(m in text for m in INDEX_MARKERS) else 0,
            1 if ("paths.ps1" in text or "from paths" in text or "paths.sh" in text) else 0,
        ))
        add_tags("инструмент", display, head, display + " " + summary)

    for kind, name, path in scan_docs(knowledge):
        verified = initial_contents[path].decode('utf-8-sig', errors='replace')
        title, summary, text = doc_title_summary(path, verified)
        # Export paths consistently with backslashes: platform separators would rewrite
        # every versioned catalogue row when saving on another operating system.
        doc_rows.append((kind, name, str(PureWindowsPath(path.relative_to(P.repo))), title, summary))
        # Infer note/report tags from name, title and first paragraph; entire reports
        # mention many subjects and previously attracted 8-10 unrelated tags.
        add_tags(kind, name, verified.splitlines()[:12] if verified is not None else head_lines(path, 12), name + " " + title + " " + summary)

    return tool_rows, doc_rows, tag_rows, unknown


def query_catalog(command, args):
    """Read a direct project's derived catalogue without a SQLite working file."""
    found, knowledge, contents, inventory, dictionary = catalog_sources()
    tools, docs, tags, _ = catalog_rows(found, knowledge, contents, dictionary)
    validate_sources(contents, inventory)
    tags_by_entry = defaultdict(set)
    for kind, name, tag, _ in tags:
        tags_by_entry[kind, name].add(tag)
    counts = Counter(tag for values in tags_by_entry.values() for tag in values)
    if command == 'tool':
        rows = [dict(name=name, kind=kind, params=params, summary=summary)
                for name, kind, summary, params, deprecated, _, _ in tools if not deprecated]
        ledger.table(rows[:30])
    elif command == 'card':
        query = args[0].strip().lower().replace('\\', '/')
        names = [name for name, _, _, _, deprecated, _, _ in tools
                 if not deprecated and like_substring(query, name)]
        ledger.print_card(query, names)
    elif command == 'tags':
        query = args[0].strip().lower().replace('ё', 'е') if args else ''
        rows = [dict(tag=tag, meaning=meaning, used=counts[tag], stems=','.join(stems))
                for tag, meaning, stems in dictionary.as_vocab()
                if any(like_substring(query, value.lower().replace('ё', 'е'))
                       for value in (tag, meaning, ','.join(stems)))]
        ledger.table(sorted(rows, key=lambda item: (-item['used'], item['tag'])))
    elif command == 'find':
        find_tags(args, dictionary, tools, docs, tags_by_entry, counts)
    else:
        raise ValueError('unsupported catalogue command: ' + command)


def like_substring(pattern, text):
    """Preserve the two catalogue wildcards from the legacy SQL LIKE argument."""
    regex = re.sub(r'%+', '.*', re.escape(pattern)).replace('_', '.')
    return bool(re.search(regex, text, re.IGNORECASE | re.DOTALL))


def find_tags(args, dictionary, tools, docs, tags_by_entry, counts):
    strict = '--all' in args
    args = [raw for raw in args if raw != '--all']
    if not args:
        ledger.table(dict(tag=tag, n=count) for tag, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])))
        return
    wanted = set()
    for raw in args:
        resolved = dictionary.resolve(raw)
        if resolved.status == 'ambiguous':
            raise ValueError('ambiguous tag: ' + json.dumps(resolved.to_dict(), ensure_ascii=False))
        wanted.add(resolved.canonical_id if resolved.status == 'resolved' else raw.strip().lower())
    top = P.repo.name if P.repo.name.startswith('wt-') else 'wt-' + P.repo.name
    docs_by_name = {(kind, name): (top + '/' + path.replace('\\', '/'), summary)
                    for kind, name, path, _, summary in docs}
    tools_by_name = {name: summary for name, _, summary, _, _, _, _ in tools}
    hits = []
    for (kind, name), entry_tags in tags_by_entry.items():
        matched = wanted & entry_tags
        if not matched or strict and matched != wanted:
            continue
        path, summary = docs_by_name.get((kind, name), ('card ' + name, ''))
        if kind == 'инструмент':
            summary = tools_by_name.get(name, summary)
        row = {'kind': kind, 'name': name, 'вес': f'{len(matched)}/{len(wanted)}',
               'совпало': ','.join(sorted(matched)), 'путь': path, 'summary': summary}
        hits.append((-len(matched), kind, name, row))
    ledger.table((row for _, _, _, row in sorted(hits)), 60)


def build_catalog() -> None:
    if {"-h", "--help"} & set(sys.argv[1:]):
        print(__doc__)
        return
    found, knowledge, contents, inventory, dictionary = catalog_sources()
    tool_rows, doc_rows, tag_rows, unknown = catalog_rows(found, knowledge, contents, dictionary)
    if uses_direct_catalog():
        sections = len(search_sections(contents, dictionary)[0])
        validate_sources(contents, inventory)
        top = Counter(tag for _, _, tag, _ in tag_rows).most_common(12)
    else:
        sections = build_search(found, knowledge)
        if search_inputs(found, knowledge)[1] != inventory:
            raise RuntimeError('source inventory changed during catalogue build; retry')
        from contextlib import closing
        with closing(sqlite3.connect(str(P.index_data / 'search.db'))) as s:
            indexed = dict(s.execute('SELECT key,value FROM search_meta'))
            if indexed['generation'] != search_engine.generation(inventory) or json.loads(indexed['dictionary'])['fingerprint'] != dictionary.fingerprint:
                raise RuntimeError('catalogue dictionary/input generation changed; retry')
        top = store_catalog(tool_rows, doc_rows, tag_rows, dictionary.as_vocab(), inventory)

    described = sum(1 for r in tool_rows if r[2])
    tagged = len({(k, n) for k, n, _, _ in tag_rows})
    total = len(tool_rows) + len(doc_rows)
    print("tools: %d (described %d), notes and reports: %d, tagged: %d of %d, "
          "search sections: %d" % (len(tool_rows), described, len(doc_rows), tagged, total, sections))
    if unknown:
        print("unknown tags (extend knowledge/tags.md or correct the source file):")
        for raw, names in sorted(unknown.items()):
            print("  %-20s %s" % (raw, ", ".join(names[:4]) + (" ..." if len(names) > 4 else "")))
    if "--show" in sys.argv:
        for kind in ("вопрос", "действие", "прочее", "разовое"):
            n = sum(1 for r in tool_rows if r[1] == kind)
            dep = sum(1 for r in tool_rows if r[1] == kind and r[4])
            print("  %-10s %3d  (deprecated %d)" % (kind, n, dep))
        print("  query the index: %d, obtain paths from the module: %d"
              % (sum(r[5] for r in tool_rows), sum(r[6] for r in tool_rows)))
        print("  frequent tags: " + ", ".join("%s %d" % r for r in top))


def store_catalog(tool_rows, doc_rows, tag_rows, vocab, inventory):
    """Atomically replace only the explicit derived-table allowlist; preserve all other state."""
    from contextlib import closing
    with closing(sqlite3.connect(str(DB), timeout=180)) as con:
        # ledger owns the durable DDL; catalogue repair never recreates that database.
        ledger.ensure(con)
        with con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('CREATE INDEX IF NOT EXISTS ix_tags_tag ON tags(tag)')
            for table in DERIVED_TABLES: con.execute('DELETE FROM ' + table)
            con.executemany('INSERT INTO tools VALUES (?,?,?,?,?,?,?)', tool_rows)
            con.executemany('INSERT OR REPLACE INTO docs VALUES (?,?,?,?,?)', doc_rows)
            con.executemany('INSERT OR IGNORE INTO tags VALUES (?,?,?,?)', tag_rows)
            con.executemany('INSERT INTO tag_vocab VALUES (?,?,?)', [(t,m,','.join(s)) for t,m,s in vocab])
            con.execute('CREATE TABLE IF NOT EXISTS _catalog_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            con.execute('DELETE FROM _catalog_meta')
            counts = {table: con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] for table in DERIVED_TABLES}
            con.executemany('INSERT INTO _catalog_meta VALUES(?,?)',
                            [('generation', search_engine.generation(inventory)), ('counts', json.dumps(counts, sort_keys=True))])
            return con.execute('SELECT tag,COUNT(*) FROM tags GROUP BY tag ORDER BY 2 DESC LIMIT 12').fetchall()


def main():
    if {'-h', '--help'} & set(sys.argv[1:]):
        print(__doc__); return 0
    checking = '--check' in sys.argv
    if checking and '--repair' not in sys.argv:
        result = check_catalog(deep='--deep' in sys.argv)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['status'] == 'ok' else 3
    from save_lock import SaveLock
    with SaveLock(P.index_data / 'catalog.lock', report=False):
        if checking:
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()): build_catalog()
            result = check_catalog(deep='--deep' in sys.argv)
            print(json.dumps({**result, 'repaired': True}, ensure_ascii=False))
            return 0 if result['status'] == 'ok' else 3
        build_catalog()
    return 0


if __name__ == "__main__":
    sys.exit(main())

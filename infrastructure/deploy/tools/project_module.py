"""Generate the project-owned journal layout without overwriting existing work."""
import json
from pathlib import Path

TEMPLATE_CLAUDE = """@{repo_rel}/AI.md
@{repo_rel}/infrastructure/adapters/claude/CLAUDE.md

# Чат-проект: {name}

A чат-проект is a group of sessions united by one project. The first line imports
the shared architecture map. Fill in the subject purpose, business data, code,
external programs and project-specific rules here.

## Project journal: {repo}/projects/{pid}/

tools/ holds subject tools; index/ holds subject indexes and db-text/ exports;
knowledge/ holds curated knowledge; goals/<goal>/goal.md holds the current goal;
sessions/ holds source session records; chats/<chat>/report.md holds work reports;
history/ holds historical reports. Preserve original evidence and exact quotations.

List the product IDs, checkouts and tools in this map. For product work follow the
development workflow linked from the shared map so later chats can find the change and its impact.

Write new curated knowledge and work summaries in English by default. Owner-facing
replies follow the owner's language. Do not translate historical records silently.

## Subject rules

Fill in the project-specific constraints. Do not read other project journals.
"""

TEMPLATE_AI = """# Чат-проект: {name}

A чат-проект is a group of sessions united by one project.
Subject: fill in the purpose, business data, code and external programs.
Journal: {repo}/projects/{pid}/; goal: goals/<goal>/goal.md;
work report: chats/<chat>/report.md. Shared entrypoint: {repo}/AI.md.
Use index/graph-sources.json for product Git pins. Keep checkout paths in
local/graph-bindings/{pid}.json beside the journal. Put project procedures in the
project extension. Read graph context before work. Save decisions, evidence and
open questions in this journal and link results to the exact product revision.
For managed projects see infrastructure/deploy/knowledge/workspace.md. Start each substantial
assignment in its own workspace. Use a journal assignment and references for cross-product work.
Checkpoint factual results and finish with end after independent readback.
Write new curated knowledge and work summaries in English by default; preserve
source-language evidence and exact quotations. Owner-facing replies follow the
owner's language. Fill in subject rules. Do not read other project journals.
"""

# Deploy empty extension scaffolds so the project does not need to remember
# where subject-specific configuration belongs. Empty scaffolds change nothing.
SCAFFOLD = {
    "tools/paths_ext.py": (
        '"""Subject-specific paths for this project. Tags: пути, инструменты\n'
        "\n"
        'admin has no subject-specific knowledge: infrastructure\\\\deploy\\\\tools\\\\paths.py contains only\n'
        'architecture and calls extend(P, cfg) on first access. Add project fields to P,\n'
        'so project scripts access them directly as P.<custom-field>.\n'
        "\n"
        'cfg is the parsed local\\\\paths.json: it also stores paths to external programs.\n'
        'While this is empty, the project has no custom paths.\n"""\n'
        "\n"
        "\n"
        "def extend(P, cfg: dict) -> None:\n"
        '    # P.data = P.root.parent / "<data-folder>"\n'
        "    # P.tool = Path(cfg.get(\"myTool\") or r\"C:\\\\Program Files\\\\...\")\n"
        "    return\n"),
    "tools/paths_ext.ps1": (
        '# Subject-specific project paths for PowerShell. Tags: пути, инструменты\n'
        "#\n"
        '# infrastructure\\deploy\\tools\\paths.ps1 loads this file last; add keys to the same\n'
        '# $Global:Paths through its indexer. Available values: $rootDir and $cfg (parsed local\\paths.json).\n'
        '# While this is empty, the project has no custom paths.\n'
        "\n"
        "# $Global:Paths['Data'] = Join-Path (Split-Path -Parent $rootDir) '<data-folder>'\n"),
    "tools/paths_ext.sh": (
        '# Subject-specific project variables for sh. Tags: пути, инструменты\n'
        "#\n"
        '# infrastructure/deploy/tools/paths.sh loads this file last. Available values: P_ROOT and P_LOCAL.\n'
        '# While this is empty, the project has no custom variables.\n'
        "\n"
        '# P_DATA="$(dirname "$P_ROOT")/<data-folder>"\n'),
    "index/db-sets.json": (
        "{\n"
        '  "_комментарий": [\n'
        '    "Project-specific database export data sets. Use the same keys as administrative data sets:",\n'
        '    "sql, key, restore, mode. mode=if-empty restores only into an empty table;",\n'
        '    "mode=update with update{set,match,where} restores authored columns in an existing row",\n'
        '    "rebuilt by a generator. Keys starting with an underscore are skipped."\n'
        "  ]\n"
        "}\n"),
    "index/catalog-hints.json": (
        "{\n"
        '  "_комментарий": "These words tell the catalog that a tool queries the project index.",\n'
        '  "indexMarkers": []\n'
        "}\n"),
    "knowledge/tags.md": (
        '# Project tag vocabulary: subject domain\n'
        "\n"
        'Tags: инструменты, правила\n'
        "\n"
        'Define subject-specific tags here. Architecture tags live in the shared vocabulary\n'
        '`infrastructure\\admin\\knowledge\\tags.md`; combine both vocabularies and merge word stems for tags\n'
        'with the same name. A tag gives a tool selection weight\n'
        'for a task; synonyms dilute that weight, so do not create them.\n'
        'Before creating a new tag, search: `ledger.py tags <word>`.\n'
        "\n"
        '| tag | meaning | word stems |\n'
        "|---|---|---|\n"),
}
SHIMS = {
    "paths.py": '"""Shim: the real paths module lives in infrastructure\\\\admin\\\\tools of the repository."""\n'
                'import importlib.util\nimport sys\nfrom pathlib import Path\n'
                '_real = Path(__file__).resolve().parents[3] / "infrastructure" / "deploy" / "tools" / "paths.py"\n'
                'sys.path.insert(0, str(_real.parent))\n'
                '_spec = importlib.util.spec_from_file_location("project_meta_paths", _real)\n'
                '_mod = importlib.util.module_from_spec(_spec)\n_spec.loader.exec_module(_mod)\nP = _mod.P\n',
    "paths.ps1": "# Shim: the real paths module lives in infrastructure\\admin\\tools of the repository.\r\n"
                 ". (Join-Path (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))) 'infrastructure\\deploy\\tools\\paths.ps1')\r\n",
    "paths.sh": '#!/bin/bash\n# Shim: the real paths module lives in infrastructure/admin/tools of the repository.\n'
                'source "$(dirname "${BASH_SOURCE[0]}")/../../../infrastructure/deploy/tools/paths.sh"\n',
}


def lay_journal(repo_project: Path, *, detached=False) -> None:
    """Empty journal: folders, paths.* shims and extension scaffolds; preserve existing files."""
    for d in ("index", "knowledge", "history", "chats"):
        (repo_project / d).mkdir(parents=True, exist_ok=True)
    # The journal owns the roster. Checkout paths stay in the local session.
    manifest = repo_project / 'index/graph-sources.json'
    if not manifest.exists() and not manifest.is_symlink():
        data = {'version': 1, 'project': repo_project.name, 'products': []}
        manifest.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8', newline='\n')
    # A stable source independent of the mutable roster and generated adapter instructions.
    import hashlib
    graph = repo_project / 'index/journal-graph.json'
    origin = repo_project / 'knowledge/project-identity.json'
    if not graph.exists() and not graph.is_symlink():
        identity = {'version': 1, 'project': repo_project.name}
        if origin.is_symlink():
            raise ValueError('Invalid journal identity link')
        if not origin.exists():
            with origin.open('x',encoding='utf8',newline='\n') as stream:
                stream.write(json.dumps(identity,sort_keys=True)+'\n')
        raw = origin.read_bytes()
        if json.loads(raw) != identity:
            raise ValueError('Reconcile the existing project identity first')
        source = dict(path='knowledge/project-identity.json',sha256=hashlib.sha256(raw).hexdigest())
        root = dict(id=repo_project.name,kind='project',title=repo_project.name,source=source)
        with graph.open('x',encoding='utf8',newline='\n') as stream:
            stream.write(json.dumps(dict(identity,nodes=[root],edges=[]),indent=2)+'\n')
    if not detached:
        (repo_project / "tools").mkdir(exist_ok=True)
        for fn, body in SHIMS.items():
            p = repo_project / "tools" / fn
            if not p.exists():
                p.write_text(body, encoding="utf-8", newline="")
    # Create extension scaffolds so the project knows where to declare subject-specific settings
    # while admin stays shared. Empty scaffolds change nothing.
    for rel, body in SCAFFOLD.items():
        if detached and rel.startswith("tools/"):
            continue
        p = repo_project / rel
        if p.exists():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        # PowerShell requires a BOM to read Cyrillic .ps1 content.
        p.write_text(body, encoding=("utf-8-sig" if p.suffix == ".ps1" else "utf-8"), newline="\n")

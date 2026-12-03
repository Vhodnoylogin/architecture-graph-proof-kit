"""Deploy the architecture of a чат-проект in its current root.

Tags: хранилище, инструменты, правила, облако

    python <repository>\\infrastructure\\deploy\\tools\\init-project.py [--id <id>] [--root <root>] [--name "Name"]

Run in the root of the чат-проект: the folder where sessions open and whose name the
application uses for the project. The repository lives separately, anywhere, even
on another drive. It is shared by all чат-проекты; each project gets a worktree of
its own branch. Unless specified explicitly, <id> comes from the root folder name.

The root is outside Git. Only <root>\\wt-<repository>, the projects/<id> worktree,
is versioned. It contains the shared infrastructure from main and the project
journal in projects\\<id>\\.

The architecture has three entities: infrastructure\\admin\\ contains shared administration;
projects\\<id>\\ holds the versioned project journal (maps, tools, knowledge, reports,
chats and database exports); business data stays outside this Git repository and
chats access it through the journal.

Steps (each is printed; repeating deployment does not overwrite existing files):
  1. Fast-forward main from origin so deployment uses current tools. Restart if
     the deployment script itself changed. Create projects/<id> from main, or
     restore the project's existing origin branch on another machine.
  2. Create <root>\\wt-<repository> with git worktree.
  3. Generate projects\\<id>\\CLAUDE.md and its root copy, importing the shared map
     on the first line. Set up .claude\\settings.json (claudeMdExcludes, claude_guard.py
     and claude_autosave.py hooks), skill and subagent copies via claude_harness.py;
     record projectId and idPrefix (machine-specific database ID range) in local\\paths.json.
  4. Create projects\\<id>\\{tools,index,knowledge,history,chats}, paths.* shims and
     extension scaffolds: tools\\paths_ext.*, index\\db-sets.json,
     index\\catalog-hints.json and knowledge\\tags.md. Add subject-specific content
     there; do not edit admin.
  5. Create local\\{index,scratch,chats,history} for temporary files outside Git.
  6. Initialize a direct Dolt repository for a new project or restore the
     database recorded in the existing branch.
  7. Publish the first Git and Dolt checkpoints only when creating a project.
     Attachment installs the local hook and scoped checkout without publishing.
  8. Install optional formal verification tools if selected. A local interactive
     deployment asks once. Use --formal-tools install or off to choose explicitly.

    python3 <ai-project-meta clone>/infrastructure/deploy/tools/init-project.py --cloud
    python3 <ai-project-meta clone>/infrastructure/deploy/tools/init-project.py --cloud --new <id> [--name "Name"]
                                                   create a new project in the cloud clone

In a single-repository session, the clone's .claude/settings.json SessionStart hook
runs this with --if-remote: only when CLAUDE_CODE_REMOTE=true. Errors are printed
without blocking the session. In sessions with multiple repositories, clone hooks
do not run; deploy manually.

Claude Code cloud sessions (claude.ai/code, application, phone) place repository
clones in the session root (/home/user/<repository>) and create a claude/... branch
from the selected branch. The ai-project-meta clone itself serves as the worktree;
no additional branch or worktree is needed. The machine is disposable and local\\
is lost with it, so deploy at the start of every session without overwriting files:
  0. Fast-forward from origin. Resumed sessions may retain an older clone while
     other sessions or PCs advance the project branch; refresh maps, skills and
     goals. Restart if the deployment script itself changed.
  1. Set projectId and this session's idPrefix in local/paths.json to keep journal,
     board and mail IDs separate from PC IDs.
  2. Link <root>/wt-ai-project-meta to the clone so map paths work as on a PC;
     copy the project map into the root.
  3. Restore the database: objects from schema.sql, rows from db-text, then
     db-export.py --check. If an existing database receives rows from other
     machines, use db-export.py --restore-since. Rebuild the catalog so find sees
     files added since the previous save.
  4. Install the pre-commit hook, scoped exports and skill copies in <root>/.claude
     via save.py without a message. Print branches, neighboring business clones,
     timezone and open project goals.
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import json
import shutil
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
from functools import partial
from pathlib import Path

from checkout_setup import install_hook, sparse_checkout
from contextlib import contextmanager
import package_runtime
import publication_protocol
from save_lock import SaveLock
from storage_io import atomic_write
from dolt_project import (STORAGE as STORAGE_DESCRIPTOR, ProjectStore, descriptor as dolt_enabled,
                          direct as dolt_direct, mark as mark_dolt)

SELF = Path(__file__).resolve()                 # This file itself is updated with main.
HERE = SELF.parent                              # <repository>\infrastructure\deploy\tools
DEPLOY = HERE.parent
REPO = DEPLOY.parent.parent
ADMIN = REPO / "infrastructure" / "admin"
ROOT = REPO.parent                              # чат-проект root

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

GITIGNORE = """# Repository for чат-проекты. Version only: AI.md, CLAUDE.md, README.md, .claude\\, .github\\, infrastructure\\admin\\, infrastructure\\deploy\\ and project folders projects\\<id>\\.
# save.py commits only these paths; the pre-commit hook refuses everything else.

# local\\ holds temporary unversioned files: index.db, exports, caches, frames, drafts and keys.
# They live in the чат-проект root next to the repository; exclude them if created inside it.
local/

# dev\\ holds business-repository worktrees with their own Git, outside this repository.
dev/

# Machine-specific Claude Code session settings
**/.claude/settings.local.json

/.claude/skills/
/.claude/agents/
**/.db-export-state/
__pycache__/
*.pyc
"""
GITATTRIBUTES = '* -text\nadmin/tools/hooks/* text eol=lf\ndeploy/tools/hooks/* text eol=lf\n# PC and cloud sessions export the database; merge their rows line by line without\n# conflicts. Machine ID prefixes differ; save.py fixes duplicates and ordering,\n# restores merged rows into the database and exports again.\nprojects/*/index/db-text/*.jsonl merge=union\n'   # Match the store's .gitattributes: union is required to merge two machines' exports.

TEMPLATE_CLAUDE = """@{repo_rel}/CLAUDE.md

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
List the product IDs, checkouts and applicable tools here. Follow the shared product
development workflow so later chats can find the change and its impact.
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
        'architecture and finally calls extend(P, cfg) here. Add fields to the same P,\n'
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


def step(n, text):
    print("%d. %s" % (n, text))


def machine_prefix(dolt=False):
    # Reserve a namespace above the legacy YYMMDDhhmmss prefixes. The whole
    # million-ID range then fits in a signed 64-bit Dolt BIGINT.
    if dolt:
        return secrets.randbelow(7_000_000_000_000) + 1_000_000_000_000
    return int(time.strftime("%y%m%d%H%M%S", time.gmtime()))


def git(*args, cwd=None, check=True):
    r = subprocess.run(["git", "-C", str(cwd or REPO), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        raise SystemExit('git failed: ' + " ".join(args))
    return r


def has_ref(name, cwd=None):
    return git("rev-parse", "-q", "--verify", name, cwd=cwd, check=False).returncode == 0


def require_current_layout(repo: Path, ref: str, branch: str, pid: str, *, checkout=None) -> None:
    """Reject an old project tree before writing its new journal, settings or database."""
    roots = set(git("ls-tree", "-d", "--name-only", ref, "--", pid, "admin", "deploy", "infrastructure",
                    cwd=repo).stdout.splitlines())
    old_map = checkout is not None and any((checkout / pid / name).is_file() for name in ("AI.md", "CLAUDE.md"))
    legacy_tools = "infrastructure" not in roots and bool(roots & {"admin", "deploy"})
    if pid in roots or old_map or legacy_tools:
        source = '%s (source %s)' % (branch, ref) if ref not in ("HEAD", branch) else branch
        raise SystemExit('cannot deploy %s: legacy project layout detected. Complete the separate migration '
                         'described in infrastructure/deploy/knowledge/layout-transition.md and retry.' % source)


def ensure_git_defaults(store: Path) -> None:
    for name, body in ((".gitignore", GITIGNORE), (".gitattributes", GITATTRIBUTES)):
        path = store / name
        if not path.exists():
            path.write_text(body, encoding="utf-8", newline="\n")


def store_dir() -> Path:
    """Repository folder. This script may run from a worktree whose .git file
    points to the shared object directory in the repository."""
    r = git("rev-parse", "--git-common-dir", check=False)
    if r.returncode != 0:
        return REPO
    g = Path(r.stdout.strip())
    if not g.is_absolute():
        g = (REPO / g).resolve()
    return g.parent


def repo_name(store: Path) -> str:
    """Repository name for worktree folders, derived from origin. The store may
    have any name and location, but every чат-проект uses wt-<repository-name>,
    which is the name referenced by its project maps."""
    url = git("remote", "get-url", "origin", cwd=store, check=False).stdout.strip()
    if url:
        name = url.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if name.endswith(".git"):
            name = name[:-4]
        if name:
            return name
    return store.name


def fetch_origin(store: Path) -> bool:
    if git("remote", "get-url", "origin", cwd=store, check=False).returncode != 0:
        return False
    result = git("fetch", "-q", "--prune", "origin", cwd=store, check=False)
    if result.returncode:
        detail = (result.stderr.strip().splitlines() or ["no details"])[0]
        raise SystemExit('could not fetch origin (%s); restore access and retry deployment' % detail)
    return True


def require_available_project_id(store: Path, pid: str) -> None:
    remote, reserved = publication_protocol.observe(partial(git, cwd=store), pid)
    if remote:
        raise SystemExit(f'projects/{pid} already exists on origin; attach to that branch')
    if reserved:
        raise SystemExit(f'Initial publication for {pid} is reserved at {reserved}. '
                         'Resume save.py --push from the reserving checkout before attaching.')


def update_main(store: Path) -> None:
    """Refresh main from origin before deployment.

    Deployment uses repository files, so a stale repository silently deploys old
    tools while appearing successful. Only fast-forward main; a person resolves
    divergence from origin/main.
    """
    if not fetch_origin(store):
        return                                   # Without origin, there is no update source.
    if not has_ref("origin/main", cwd=store):
        return
    if not has_ref("main", cwd=store):
        git("branch", "main", "origin/main", cwd=store)
        print('   main created from origin')
        return
    behind = git("rev-list", "--count", "main..origin/main", cwd=store).stdout.strip()
    if behind == "0":
        return
    head = git("rev-parse", "--abbrev-ref", "HEAD", cwd=store).stdout.strip()
    if head == "main":                           # main is checked out in the store; merge there.
        r = git("merge", "--ff-only", "origin/main", cwd=store, check=False)
        if r.returncode:
            detail = (r.stderr.strip().splitlines() or ['no details'])[0]
            raise SystemExit('could not fast-forward the checked-out main (%s); update it and retry deployment' % detail)
    else:                                        # Otherwise, move the reference directly.
        r = git("fetch", "-q", "origin", "main:main", cwd=store, check=False)
    if r.returncode != 0:
        print('   could not update main (%s) - deploying the current repository files'
              % (r.stderr.strip().splitlines() or ['no details'])[0][:120])
    else:
        print('   main updated from origin: was %s commit(s) behind' % behind)


def refresh_branch(store: Path, cur: str, pid: str) -> tuple:
    """Cloud: fast-forward from already fetched refs. Return (incoming files, output notes).

    Resumed cloud sessions retain their previous clone. On 28.09.2026, repo-admin
    resumed 15 commits behind origin, without autosave, the session-continuity goal
    or new map rules, yet deployment reported success. Refresh the session and
    project branches only if there is no local work; save.py --push merges other cases."""
    came, notes = [], []
    # Check for unpushed commits from the previous session (network may be gone at session end;
    # on 28.09.2026, two SessionEnd commits remained this way). save.py --push sends them.
    up = next((r for r in ("origin/" + cur, "origin/projects/" + pid) if has_ref(r, cwd=store)), "")
    if up:
        ahead = git("rev-list", "--count", "%s..HEAD" % up, cwd=store, check=False).stdout.strip()
        if ahead not in ("", "0"):
            notes.append('unpushed commit(s) from the previous session: %s - save.py --push' % ahead)
    for ref in dict.fromkeys(("origin/" + cur, "origin/projects/" + pid)):
        if not has_ref(ref, cwd=store):
            continue
        behind = git("rev-list", "--count", "HEAD.." + ref, cwd=store, check=False).stdout.strip()
        if behind in ("", "0"):
            continue
        if git("merge-base", "--is-ancestor", "HEAD", ref, cwd=store, check=False).returncode != 0:
            notes.append('branch diverged from %s (%s additional commit(s) there) - save.py --push will merge' % (ref, behind))
            continue
        before = git("rev-parse", "HEAD", cwd=store).stdout.strip()
        r = git("merge", "--ff-only", "-q", ref, cwd=store, check=False)
        if r.returncode != 0:
            notes.append('branch is %s behind by %s commit(s); could not refresh (%s) - save.py --push'
                         % (ref, behind, (r.stderr.strip().splitlines() or ['no details'])[0][:120]))
            continue
        came += git("diff", "--name-only", before, "HEAD", cwd=store, check=False).stdout.split()
        notes.append('branch refreshed from %s: was %s commit(s) behind' % (ref, behind))
    # The harness reads maps before SessionStart, but reloads skills/hooks itself (28.09.2026, cloud).
    late = sorted({f for f in came if f.endswith("CLAUDE.md")})
    if late:
        notes.append('maps arrived after session start - reread: %s' % ", ".join(late[:6]))
    return came, notes


def norm_id(name: str) -> str:
    """чат-проект name -> branch and journal-folder ID: lowercase Latin letters, digits and hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def merge_json(path: Path, key: str, values):
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError:
            data = {}
    cur = list(data.get(key, []))
    for v in values:
        if v not in cur:
            cur.append(v)
    data[key] = cur
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def journal_dirs(tree: Path) -> list:
    """Journal folders in the tree: folders with their own CLAUDE.md, as recognized by the hook."""
    return sorted(d.name for d in (tree / "projects").glob("*")
                  if d.is_dir() and d.name not in ("admin", "deploy", "infrastructure", "projects", "local", "dev", "store")
                  and not d.name.startswith(".") and any((d / n).exists() for n in ("AI.md", "CLAUDE.md")))


def own_journals(tree: Path) -> list:
    """Journal folders absent from main. Since 28.09.2026, main contains repo-admin.
    A session created from main used to mistake it for the sole journal and deploy
    as repo-admin, directing its work into projects/repo-admin (30.09.2026 sandbox check)."""
    ref = "origin/main" if has_ref("origin/main", cwd=tree) else "main"
    common = {p.split("/", 1)[1] for p in git("ls-tree", "-d", "--name-only", ref, "projects/", cwd=tree, check=False).stdout.split() if p.startswith("projects/")}
    common.update(git("ls-tree", "-d", "--name-only", ref, cwd=tree, check=False).stdout.split())
    return [j for j in journal_dirs(tree) if j not in common]


def lay_journal(repo_project: Path, *, detached=False) -> None:
    """Empty journal: folders, paths.* shims and extension scaffolds; preserve existing files."""
    for d in ("index", "knowledge", "history", "chats"):
        (repo_project / d).mkdir(parents=True, exist_ok=True)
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


def database_has_schema(db: Path) -> bool:
    if not db.exists():
        return False
    con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=180)
    try:
        return con.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None
    finally:
        con.close()


def prepare_database(tools: Path, db: Path, export: Path) -> None:
    legacy_pending = db.with_name('legacy-restore-pending')
    if any(export.glob("*.jsonl")) or (export / "schema.sql").is_file():
        if legacy_pending.exists() and database_has_schema(db):
            raise SystemExit('an older restoration was interrupted and may have left a partial database. '
                             'Preserve it as a backup outside %s before retrying the restoration.' % db)
        script = [sys.executable, str(tools / "db-export.py")]
        help_text = subprocess.run([*script, "--help"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", check=True).stdout
        if "--restore-new" in help_text.split():
            result = subprocess.run([*script, "--restore-new"], check=False)
            if result.returncode not in (0, 4):  # 4 means an existing schema was preserved.
                raise SystemExit('database restoration failed (exit %d); fix the error and retry deployment'
                                 % result.returncode)
        elif not db.exists() or legacy_pending.exists():
            # An older kit can commit DDL before failing to load rows. A retry
            # must not silently accept that partial database as a live project.
            atomic_write(legacy_pending, 'Initial restore with the project branch toolkit\n')
            subprocess.run([*script, "--restore"], check=True)
        elif database_has_schema(db):
            print('   existing database preserved')
        else:
            raise SystemExit('the existing database has no schema; inspect it before restoring the export '
                             'with this older project toolkit')
        legacy_pending.unlink(missing_ok=True)
    elif legacy_pending.exists():
        raise SystemExit('the export for the interrupted database restoration is missing: %s' % export)
    subprocess.run([sys.executable, str(tools.parent.parent / "admin" / "tools" / "ledger.py"), "init"],
                   check=True, stdout=subprocess.DEVNULL)


def save_initial_project(tools: Path, name: str, *, detached=False) -> int:
    result = subprocess.run([sys.executable, str(tools / "save.py"),
                             'Deploy the architecture of a чат-проект: %s' % name,
                             "--local-only" if detached else "--push"], check=False)
    if result.returncode:
        print('Initial save failed (exit %d). Project files are available locally. '
              'Fix the reported error, then retry save.py with a message and %s.'
              % (result.returncode, "--local-only" if detached else "--push"),
              file=sys.stderr)
    return result.returncode


def initialize_new_database(repo: Path, pid: str) -> None:
    mark_dolt(repo / 'projects' / pid, direct=True)
    ProjectStore(repo, pid, provision=True).bootstrap()


@contextmanager
def snapshot_toolkit(repo, pid, revision):
    with package_runtime.snapshot_files(repo, revision, pid) as package:
        if package is not None:
            yield package / 'infrastructure/deploy/tools'
            return
    with tempfile.TemporaryDirectory(prefix='dolt-attach-') as stage:
        stage = Path(stage)
        archive = stage / 'tools.tar'
        # A snapshot module that resolves paths from its source must stay
        # within this attachment's temporary directory.
        snapshot_repo = stage / 'repo'
        git('archive', '--format=tar', '-o', str(archive), revision, 'infrastructure/deploy/tools',
            'infrastructure/admin/tools', cwd=repo)
        with tarfile.open(archive) as snapshot:
            snapshot.extractall(snapshot_repo, filter='data')
        yield snapshot_repo / 'infrastructure/deploy/tools'


def restore_subject_database(repo: Path, pid: str, revision: str) -> None:
    """Restore a native subject schema using its project snapshot's toolkit and Git pins."""
    if not has_ref(f'{revision}:projects/{pid}/index/dolt-head.json', cwd=repo):
        raise SystemExit('The project snapshot declares a native dataset but has no Dolt checkpoint.')
    with snapshot_toolkit(repo, pid, revision) as tools:
        run_snapshot_database(tools, repo, pid, revision)


def run_snapshot_database(tools: Path, repo: Path, pid: str, revision: str, *, create=False) -> None:
    """Use the snapshot's Dolt implementation independently of the launcher's imports."""
    code = """
from pathlib import Path
import subprocess
import sys

tools, repo, pid, revision, operation = sys.argv[1:]
head = subprocess.check_output(['git', '--no-replace-objects', '-C', repo, 'rev-parse', 'HEAD'], timeout=15)
if head.decode('ascii').strip() != revision:
    raise SystemExit('The project checkout advanced during attachment. Retry deployment.')
sys.path.insert(0, tools)
from dolt_project import ProjectStore

if operation == 'create':
    from dolt_project import mark
    mark(Path(repo) / 'projects' / pid, direct=True)
database = ProjectStore(Path(repo), pid, provision=True)
database.bootstrap()
if operation == 'restore':
    database.require_readable()
"""
    operation = 'create' if create else 'restore'
    result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(tools),
                             str(repo), pid, revision, operation])
    if result.returncode:
        raise SystemExit(f'Dolt {operation} with the project snapshot toolkit failed. See the error above.')


def setup_packaged_adapter(tools: Path, root: Path, pid: str, adapter: str) -> None:
    """Install the client's inputs with the adapter in the verified projection."""
    code = """
from importlib import import_module
from pathlib import Path
import sys

directory, root, pid, adapter = sys.argv[1:]
tools = Path(directory)
sys.path.insert(0, directory)
harness = import_module(f'{adapter}_harness')
for line in harness.sync_root(Path(root), tools.parents[2], pid):
    print('   ' + line)
"""
    result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code,
                             str(tools), str(root), pid, adapter])
    if result.returncode:
        raise SystemExit(f'{adapter} adapter from the pinned package failed. See the error above.')


def setup_local_checkout(repo: Path, pid: str, cfg: dict) -> None:
    local_git = partial(git, cwd=repo)
    install_hook(repo, local_git)
    sparse_checkout(pid, cfg, local_git)


def setup_attached_project(tools: Path, pid: str, cfg: dict) -> None:
    # Use the launcher's local setup, independent of the restored save.py version.
    if package_runtime.runtime_active(tools.parents[2]):
        install_hook(tools.parents[2], partial(git, cwd=tools.parents[2]))
    else:
        setup_local_checkout(tools.parents[2], pid, cfg)
    catalog = tools.parent.parent / "admin" / "tools" / "catalog.py"
    subprocess.run([sys.executable, str(catalog)], check=True)


def select_formal_tools(request, cfg: dict) -> bool:
    """Remember this machine's choice before saving and return whether to install."""
    if request is None and "formalVerification" not in cfg and sys.stdin is not None and sys.stdin.isatty():
        while request is None:
            try:
                answer = input('Install formal knowledge verification tools on this PC? [y/n, да/нет] ').strip().casefold()
            except EOFError:
                break
            if answer in ("y", "yes", "да", "да, установить инструменты формальной логики"):
                request = "install"
            elif answer in ("n", "no", "нет"):
                request = "off"
            else:
                print('Enter y to install or n to turn off formal verification for this project.')
    if request is not None:
        cfg["formalVerification"] = "auto" if request == "install" else "off"
    return request == "install"


def install_formal_tools(tools: Path) -> bool:
    installer = tools / "formal-install.py"
    retry = 'Retry with init-project.py --formal-tools install.'
    if not installer.is_file():
        print('Formal verification installer is missing from the project worktree. '
              'Update the shared toolkit and retry with --formal-tools install.', file=sys.stderr)
        return False
    try:
        subprocess.run([sys.executable, str(installer)], cwd=tools.parents[2], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print('Formal verification tools could not be installed: %s. %s' % (exc, retry), file=sys.stderr)
        return False
    return True


def cloud_database_base(pending: Path, store: Path, pid: str, head: str) -> str:
    if not pending.exists():
        atomic_write(pending, json.dumps({"projectId": pid, "fromCommit": head}, indent=2) + "\n")
        return head
    state = json.loads(pending.read_text(encoding="utf-8"))
    base = state.get("fromCommit", "")
    if (state.get("projectId") != pid or not isinstance(base, str)
            or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base)
            or git("merge-base", "--is-ancestor", base, head, cwd=store, check=False).returncode):
        raise SystemExit('pending cloud database synchronization does not match this project and branch: %s' % pending)
    return base


def setup_cloud_project(store: Path, pid: str, name: str) -> None:
    """Create the new branch and local database before the first save."""
    root = store.parent
    local = root / "local"
    require_finished_save(local)
    if git("status", "--porcelain", cwd=store).stdout.strip():
        raise SystemExit('the clone has unsaved work: run save.py "work summary" --push before creating a project')
    if (local / "cloud-db-sync.json").exists() or (local / "index/legacy-restore-pending").exists():
        raise SystemExit('finish the previous project database synchronization with --cloud before creating a project')
    online = fetch_origin(store)
    if (online and has_ref("origin/projects/" + pid, cwd=store)) or (store / "projects" / pid).exists():
        raise SystemExit('project %s already exists: open a cloud session on projects/%s to work in it' % (pid, pid))
    if online:
        require_available_project_id(store, pid)
    base = "origin/main" if online and has_ref("origin/main", cwd=store) else "main"
    if has_ref(f"{base}:projects/{pid}", cwd=store):
        raise SystemExit('project ID %s already has a journal in %s; restore its project branch' % (pid, base))
    step(1, 'branch projects/%s from %s in clone %s' % (pid, base, store))
    r = git("switch", "-q", "--no-track", "-c", "projects/" + pid, base, cwd=store, check=False)
    if r.returncode != 0:
        raise SystemExit('could not create the branch: ' + (r.stderr.strip()[:300] or 'no details'))
    repo_project, wt = store / "projects" / pid, "wt-" + repo_name(store)
    step(2, 'empty project journal and map -> %s' % repo_project)
    repo_project.mkdir(parents=True, exist_ok=True)
    (repo_project / "CLAUDE.md").write_text(TEMPLATE_CLAUDE.format(name=name, pid=pid, repo=wt, repo_rel=wt),
                                            encoding="utf-8")
    lay_journal(repo_project)
    shutil.copyfile(repo_project / "CLAUDE.md", root / "CLAUDE.md")
    cfg_path = local / "paths.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.exists() else {}
    cfg["projectId"] = pid
    cfg["idPrefix"] = machine_prefix(dolt=True)
    atomic_write(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    index = local / "index"
    if any(index.glob('*.db*')):
        # Keep the previous project's local index, including its sidecars, as a unit.
        backup = Path(tempfile.mkdtemp(prefix='previous-project-', dir=local)) / "index"
        index.rename(backup)
        print('   previous project index preserved at %s' % backup)
    initialize_new_database(store, pid)


def cloud_new(a) -> int:
    """Create a separate project in the cloud clone, then save and deploy it."""
    store = store_dir()
    root, pid = store.parent, a.new
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", pid) or pid in ("admin", "deploy", "infrastructure", "projects", "local", "dev", "store"):
        raise SystemExit('invalid project ID: %r' % pid)
    name = a.name or pid
    with SaveLock(root / "local" / "save.lock", report=False):
        setup_cloud_project(store, pid, name)
    tools = store / "infrastructure" / "deploy" / "tools"
    step(3, 'first commit and push')
    saved = save_initial_project(tools, name)
    if saved:
        return saved
    a.id = pid
    rc = cloud(a)
    if rc == 0:
        print('Project %s created. The map in context belongs to the previous project: read %s and describe the subject there.' % (
            pid, root / "CLAUDE.md"))
    return rc


def require_finished_save(local: Path) -> None:
    if (local / "save-db-sync.json").exists():
        raise SystemExit('a previous save still needs SQLite recovery; retry save.py --push before deployment')


def refresh_cloud_workspace(store: Path, root: Path, cur: str, pid: str) -> bool:
    """Refresh the checkout and database under the save lock. Return whether code changed."""
    tools = store / "infrastructure" / "deploy" / "tools"
    local = root / "local"
    require_finished_save(local)
    cfg_path = local / "paths.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.exists() else {}
    if cfg.get("projectId") not in (None, "", pid):
        raise SystemExit('another project is active in this cloud root: %s' % cfg["projectId"])
    online = fetch_origin(store)
    db = local / "index" / "index.db"
    has_dolt = dolt_enabled(store / 'projects' / pid)
    live_database = (not dolt_direct(store / 'projects' / pid)
                     and not db.with_name('legacy-restore-pending').exists() and database_has_schema(db))
    pending = local / "cloud-db-sync.json"

    was, old_map = SELF.read_bytes(), (store / "projects" / pid / "CLAUDE.md").read_bytes()
    head0 = git("rev-parse", "HEAD", cwd=store).stdout.strip()
    # A fast-forward changes HEAD before the incoming rows reach SQLite. Keep the old
    # revision through errors and self-restarts so a retry sees the same incoming rows.
    if live_database and not has_dolt:
        project_ref = "origin/projects/" + pid
        mode_path = f"projects/{pid}/{STORAGE_DESCRIPTOR}"
        if online and has_ref(project_ref + ":" + mode_path, cwd=store):
            raise SystemExit('the project changed database backend; retain the SQLite copy and finish migration separately')
        head0 = cloud_database_base(pending, store, pid, head0)
    _, notes = refresh_branch(store, cur, pid) if online else ([], [])
    app_map = root / "CLAUDE.md"
    new_map = (store / "projects" / pid / "CLAUDE.md").read_bytes()
    # Refresh an unchanged root map copy; save.py handles a locally edited copy.
    if new_map != old_map and app_map.exists() and app_map.read_bytes() == old_map:
        app_map.write_bytes(new_map)
        notes.append('root map copy updated: %s' % app_map)
    if notes:
        step(0, 'branch %s from origin' % cur)
        for n in notes:
            print("   " + n)
    if SELF.read_bytes() != was:
        print('   deployment updated with the branch - restarting')
        return True

    step(1, 'local: project %s, branch %s' % (pid, cur))
    local.mkdir(parents=True, exist_ok=True)
    cfg["projectId"] = pid
    # Use the YYMMDDhhmmss session start (UTC) as the prefix; every cloud session and PC deployment
    # gets its own ID range. Repeating deployment on this machine preserves the prefix.
    cfg.setdefault("idPrefix", machine_prefix(dolt_enabled(store / 'projects' / pid)))
    cfg.pop("pushEveryCommits", None)       # Since 30.09.2026, save.py pushes every save.
    atomic_write(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print("   this session's ID prefix: %s" % cfg["idPrefix"])

    step(2, 'root layout %s' % root)
    link = root / ("wt-" + repo_name(store))
    if not link.exists() and not link.is_symlink():
        link.symlink_to(store, target_is_directory=True)
        print('   %s -> %s: map paths (wt-ai-project-meta/...) work as on a PC' % (link.name, store.name))
    if not app_map.exists():
        shutil.copyfile(store / "projects" / pid / "CLAUDE.md", app_map)
    for d in ("index", "scratch", "chats", "history"):
        (local / d).mkdir(parents=True, exist_ok=True)

    step(3, 'database from export')
    if dolt_enabled(store / 'projects' / pid):
        backend = ProjectStore(store, pid, provision=True)
        backend.bootstrap()
        if online:
            backend.receive()
        catalog = store / "infrastructure/admin/tools/catalog.py"
        subprocess.run([sys.executable, str(catalog)], check=True)
        return False
    export = store / "projects" / pid / "index" / "db-text"
    if live_database:
        changed = git("diff", "--name-only", head0, "HEAD", "--", export.relative_to(store).as_posix(),
                      cwd=store).stdout.strip()
        if changed:
            print("   restoring other machines' rows into the existing database")
            subprocess.run([sys.executable, str(tools / "db-export.py"), "--restore-since", head0, "--preserve-live"],
                           check=True)
    prepare_database(tools, db, export)
    pending.unlink(missing_ok=True)
    chk = subprocess.run([sys.executable, str(tools / "db-export.py"), "--check"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    comparison = (chk.stdout.strip().splitlines() or ['(no comparison output)'])[-1]
    print("   " + comparison)
    if chk.returncode == 1 and comparison.startswith("STALE:"):
        print('   local database and Git export differ; review the changes before saving')
    elif chk.returncode:
        if chk.stderr:
            print(chk.stderr.rstrip(), file=sys.stderr)
        raise SystemExit('database export check failed (exit %d)' % chk.returncode)
    # The exported catalog reflects the previous save; find would miss later files until
    # the first save.py. Rebuild now; the catalog is derived and save.py exports it.
    cat = subprocess.run([sys.executable, str(tools.parent.parent / "admin" / "tools" / "catalog.py")], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", check=True)
    print('   catalog rebuilt: ' + (cat.stdout.strip().splitlines() or ["?"])[0])
    return False


def cloud(a) -> int:
    """Cloud session: deploy on a clean machine with the clone already in the session root."""
    store = store_dir()
    root = store.parent
    tools = store / "infrastructure" / "deploy" / "tools"
    base = os.environ.get("CLAUDE_CODE_BASE_REF", "")      # Branch from which the cloud created this session.
    with SaveLock(root / "local" / "save.lock", report=False):
        cur = git("rev-parse", "--abbrev-ref", "HEAD", cwd=store).stdout.strip()
        js = own_journals(store)
        pid = a.id or next((b[len("projects/"):] for b in (cur, base) if b.startswith("projects/")), "") or \
            (js[0] if len(js) == 1 else "")
        if not re.match(r"^[a-z0-9][a-z0-9-]*$", pid) or not (store / "projects" / pid / "CLAUDE.md").exists():
            raise SystemExit('project journal not found in clone (%s): start a cloud session on '
                             'projects/<id>, or specify --id; for a new project use --cloud --new <id>' % (pid or 'branch without its own journal'))
        restart = refresh_cloud_workspace(store, root, cur, pid)
    if restart:
        args = ["--cloud", "--id", pid]
        if a.if_remote:
            args.append("--if-remote")
        return subprocess.run([sys.executable, str(SELF), *args]).returncode

    step(4, 'hook and summary')
    cfg = json.loads((root / "local/paths.json").read_text(encoding="utf-8-sig"))
    setup_local_checkout(store, pid, cfg)
    hooks = git("config", "--get", "core.hooksPath", cwd=store, check=False).stdout.strip()
    print('   pre-commit hook: %s' % (hooks or 'NOT installed'))
    for d in sorted(root.iterdir()):
        if d.is_dir() and not d.is_symlink() and d != store and (d / ".git").exists():
            b = git("rev-parse", "--abbrev-ref", "HEAD", cwd=d, check=False).stdout.strip()
            print('   business clone %s: branch %s' % (d.name, b))
    # The journal uses machine-local time: cloud UTC or the PC timezone. Different clocks shift
    # journal chronology; set the PC timezone using TZ in the cloud environment settings.
    offs = git("log", "-30", "--format=%ad", "--date=format:%z", "origin/projects/" + pid,
               cwd=store, check=False).stdout.split()
    here = time.strftime("%z")
    pc = max(set(offs), key=offs.count) if offs else here
    if pc != here:
        print('   timezones: machine %s, PC commits %s - set TZ in the cloud environment '
              '(for example TZ=Europe/Moscow), or journal timestamps will diverge' % (here, pc))
    from claude_harness import goal_lines
    goals = goal_lines(store, pid)
    print('   goals: %s' % ('open details - /session-open <goal>' if goals else 'none - the session-save skill will create one'))
    for line in goals:
        print("   " + line)
    print('\ndone: project %s, working branch %s; save.py delivers it to projects/%s.' % (pid, cur, pid))
    print('Project map: %s; project knowledge: %s/knowledge (entity files: ledger.py find сущность).' % (store / "projects" / pid / "CLAUDE.md", pid))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", default="", help='project name: projects/<id> branch and journal folder; '
                                             'defaults to the root folder name')
    ap.add_argument("--root", default="", help='чат-проект root; defaults to the current folder')
    ap.add_argument("--name", default="", help='human-readable name of the чат-проект')
    ap.add_argument("--adapter", choices=("claude", "codex"),
                    help='client for local deployment; use the stored adapter or infer it from the project map')
    ap.add_argument("--formal-tools", choices=("install", "off"),
                    help='choose whether to install formal knowledge verification tools on this PC')
    ap.add_argument("--db-backend", choices=("dolt", "sqlite"),
                    help=argparse.SUPPRESS)
    ap.add_argument("--cloud", action="store_true",
                    help='cloud session: clone already exists in the session root; deploy local and the database')
    ap.add_argument("--new", default="", metavar="ID",
                    help='with --cloud: create a new project from the cloud session (projects/<ID> from main)')
    ap.add_argument("--journal-store", type=Path, help='existing separate Git checkout containing journal data')
    ap.add_argument("--release-dir", type=Path, help='directory containing the pinned local ZIP releases')
    ap.add_argument("--if-remote", action="store_true",
                    help='for SessionStart: only when CLAUDE_CODE_REMOTE=true; print errors without blocking')
    a = ap.parse_args()
    if bool(a.journal_store) != bool(a.release_dir) or (a.journal_store and a.cloud):
        ap.error('--journal-store and --release-dir are a pair for local deployment')
    if a.cloud and not a.new and a.db_backend is not None:
        ap.error('--db-backend with --cloud requires --new')
    if a.cloud and a.new and a.db_backend == 'sqlite':
        ap.error('new projects require direct Dolt')
    if a.cloud and a.formal_tools is not None:
        ap.error('--formal-tools applies to local deployment only')
    if a.adapter == "codex" and a.cloud:
        raise SystemExit('Codex currently supports local deployment; the cloud adapter has not been verified separately')
    if a.cloud and a.if_remote:
        if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
            return 0
        try:
            return cloud(a)
        except (Exception, SystemExit) as e:    # Always start the session; report deployment failure through output.
            print('cloud deployment failed: %s\nmanual command: python3 ai-project-meta/infrastructure/deploy/tools/init-project.py --cloud' % e)
            return 0
    if a.cloud:
        return cloud_new(a) if a.new else cloud(a)

    detached = a.journal_store is not None
    store = a.journal_store.resolve() if detached else store_dir()
    if detached:
        if not (store / '.git').is_dir():
            raise SystemExit('--journal-store needs an existing primary Git checkout')
        origins = git('remote', 'get-url', '--all', 'origin', cwd=store, check=False).stdout.splitlines()
        if origins and (len(origins) != 1 or not package_runtime.is_local_origin(origins[0])):
            raise SystemExit('Packaged deployment uses a local journal store or an explicit file:// origin')
        os.environ['GIT_ALLOW_PROTOCOL'] = 'file'
    root = Path(a.root).resolve() if a.root else Path.cwd().resolve()
    if root == store or store in root.parents or root in store.parents:
        raise SystemExit('the чат-проект root and repository must be separate folders, with neither '
                         'inside the other.\n  repository: %s\n  root: %s' % (store, root))
    pid = a.id or norm_id(root.name)
    # <id> names both the Git branch and journal folder; spaces/slashes used to break checkout after
    # folders and .gitignore had already been created.
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", pid):
        raise SystemExit('project ID: lowercase Latin letters, digits and hyphens; '
                         'could not derive it from folder name %r; specify --id' % root.name)
    # Reserved names: an admin journal would enter shared infrastructure (save.py would request main changes);
    # local, dev and store are ignored, producing an empty branch despite reported success (30.09.2026 sandbox).
    if pid in ("admin", "deploy", "infrastructure", "projects", "local", "dev", "store"):
        raise SystemExit('ID %r is reserved by storage (shared infrastructure or a folder outside Git); specify --id' % pid)
    bra = "projects/" + pid
    wt = root / ("wt-" + repo_name(store))
    name = a.name or root.name
    repo_project, local = wt / "projects" / pid, root / "local"
    cfg_path = local / "paths.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.exists() else {}
    if cfg.get("projectId") not in (None, "", pid):
        raise SystemExit('another project is active in this root: %s' % cfg["projectId"])
    require_finished_save(local)
    adapter = a.adapter or cfg.get("aiAdapter") or None
    if adapter not in (None, "claude", "codex"):
        raise SystemExit('invalid stored aiAdapter: %s; choose one with --adapter' % adapter)

    step(1, 'repository %s, branch %s' % (store, bra))
    if not (store / ".git").exists():
        ensure_git_defaults(store)
        git("init", "-q", "-b", "main", cwd=store)
        git("add", "--", *[p for p in ("AI.md", "CLAUDE.md", "AGENTS.md", "README.md", ".gitignore", ".gitattributes", ".claude", ".github", "infrastructure")
                           if (store / p).exists()], cwd=store)
        git("commit", "-q", "-m", 'main: deployment kit for the architecture of a чат-проект', cwd=store)
        print('   repository created; shared infrastructure committed to main')
    else:
        was = SELF.read_bytes()
        update_main(store)
        if not detached and SELF.read_bytes() != was:
            # Deployment changed with main; continue with the new version instead of the code
            # already loaded into memory. Restart using the same arguments.
            print('   deployment updated with main - restarting')
            return subprocess.run([sys.executable, str(SELF), *sys.argv[1:]]).returncode

    step(2, 'project branch worktree -> %s' % wt)
    remote_branch = "origin/" + bra
    published = has_ref(remote_branch, cwd=store)
    new_project = False
    refresh_to = None
    args = None
    if (wt / ".git").exists():
        have = git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).stdout.strip()
        if have != bra:
            raise SystemExit('%s already holds a worktree of %s; expected %s' % (wt, have, bra))
        require_current_layout(wt, "HEAD", bra, pid, checkout=wt)
        # Retry creation if provisioning stopped before the journal was committed.
        new_project = not published and not has_ref("HEAD:" + bra, cwd=wt)
    else:
        if has_ref(bra, cwd=store):
            source = remote_branch if published else bra
            if published and git("merge-base", "--is-ancestor", bra, source, cwd=store, check=False).returncode:
                raise SystemExit('local %s has commits outside %s; preserve or synchronize it before attaching' %
                                 (bra, source))
            args, why = ("worktree", "add", "-q", str(wt), bra), 'existing branch reused'
            refresh_to = source if published else None
            new_project = not published and not has_ref(source + ":" + bra, cwd=store)
        elif published:
            source = remote_branch
            args = ("worktree", "add", "-q", "--track", "-b", bra, str(wt), source)
            why = 'branch exists in origin - restoring the project'
        else:
            # Use origin/main when available: it is current, whereas local main may be stale
            # because another worktree holds it or it has diverged.
            source = ("origin/main" if has_ref("origin/main", cwd=store)
                      else "main" if has_ref("main", cwd=store) else "HEAD")
            args = ("worktree", "add", "-q", "-b", bra, str(wt), source)
            why = 'branch created from ' + source
            new_project = True
        require_current_layout(store, source, bra, pid)
        if new_project and has_ref(source + ":" + bra, cwd=store):
            raise SystemExit('project ID %s already has a journal in %s; restore its project branch' % (pid, source))
    snapshot_repo, snapshot_revision = (wt, 'HEAD') if args is None else (store, source)
    if detached:
        try:
            package_runtime.preflight(snapshot_repo, snapshot_revision, pid, a.release_dir)
        except ValueError as error:
            raise SystemExit(str(error)) from error
    elif package_runtime.read_pin(snapshot_repo, snapshot_revision):
        raise SystemExit('This journal needs --journal-store and --release-dir to restore its pinned architecture')

    if new_project and a.db_backend == 'sqlite':
        ap.error('new projects require direct Dolt')
    if new_project and args is not None and git("remote", "get-url", "origin", cwd=store, check=False).returncode == 0:
        require_available_project_id(store, pid)

    ensure_git_defaults(store)
    if args is None:
        print('   already exists - reusing it')
    else:
        git("worktree", "prune", cwd=store, check=False)   # A record of a manually deleted worktree can prevent add.
        r = git(*args, cwd=store, check=False)
        if r.returncode != 0:
            raise SystemExit('could not create the worktree: ' + (r.stderr.strip()[:300] or 'no details'))
        if refresh_to is not None:
            git("merge", "--ff-only", "-q", refresh_to, cwd=wt)
        print("   " + why)
    if detached:
        try:
            if not package_runtime.local_state(wt).exists():
                sparse_checkout(pid, cfg, partial(git, cwd=wt))
            package_runtime.install_projection(wt, pid, a.release_dir)
        except ValueError as error:
            raise SystemExit(str(error)) from error
    tools = wt / "infrastructure" / "deploy" / "tools"
    revision = git('rev-parse', 'HEAD', cwd=wt).stdout.strip()
    subject_revision = None
    if not new_project:
        if has_ref(f'{revision}:{bra}/index/db-native.json', cwd=wt):
            if not dolt_direct(repo_project):
                raise SystemExit('A project snapshot with a native dataset requires direct Dolt.')
            subject_revision = revision
    use_dolt = new_project or dolt_enabled(repo_project)
    if not new_project and a.db_backend is not None and (a.db_backend == 'dolt') != use_dolt:
        raise SystemExit('an existing project uses its saved database backend; migrate it as a separate operation')

    if adapter is None:
        codex_map_only = (repo_project / "AI.md").is_file() and not (repo_project / "CLAUDE.md").is_file()
        adapter = "codex" if codex_map_only else "claude"
    map_name = "AI.md" if adapter == "codex" else "CLAUDE.md"
    step(3, 'project map: %s' % (repo_project / map_name))
    repo_project.mkdir(parents=True, exist_ok=True)
    repo_map, app_map = repo_project / map_name, root / map_name
    if not repo_map.exists() and (adapter == "codex" or not app_map.exists()):
        template = TEMPLATE_AI if adapter == "codex" else TEMPLATE_CLAUDE
        repo_map.write_text(template.format(name=name, pid=pid, repo=wt.name, repo_rel=wt.name),
                            encoding="utf-8")
    if adapter == "codex":
        pass  # Keep the authored map only in the journal; AGENTS.md points to it.
    elif not app_map.exists():
        shutil.copyfile(repo_map, app_map)
    elif not repo_map.exists():
        shutil.copyfile(app_map, repo_map)
    else:
        print('   both exist - preserving them')
    # Prevent the application from loading repository map copies a second time.
    if adapter == "claude":
        merge_json(root / ".claude" / "settings.json", "claudeMdExcludes", ["**/%s/*/CLAUDE.md" % wt.name])
    if detached:
        setup_packaged_adapter(tools, root, pid, adapter)
    else:
        if adapter == "codex":
            from codex_harness import sync_root
        else:
            from claude_harness import sync_root
        for line in sync_root(root, wt, pid):
            print("   " + line)
    cfg["projectId"] = pid
    cfg["aiAdapter"] = adapter
    # Assign each machine its own database ID range, as for cloud sessions; otherwise a second PC
    # would reuse the first PC's IDs and collide during export merges. Redeployment assigns a prefix
    # to older PCs; their existing rows remain below 10^12.
    if "idPrefix" not in cfg:
        cfg["idPrefix"] = machine_prefix(use_dolt)
        print("   this machine's database ID prefix: %s" % cfg["idPrefix"])
    install_requested = select_formal_tools(a.formal_tools, cfg)
    atomic_write(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")

    step(4, 'project journal -> %s' % repo_project)
    if new_project:
        lay_journal(repo_project, detached=detached)

    step(5, 'temporary files -> %s' % local)
    for d in ("index", "scratch", "chats", "history"):
        (local / d).mkdir(parents=True, exist_ok=True)

    step(6, 'database with administrative tables')
    with SaveLock(local / "save.lock", report=False):
        require_finished_save(local)
        if detached and use_dolt:
            run_snapshot_database(tools, wt, pid, revision, create=new_project)
        elif new_project:
            initialize_new_database(wt, pid)
        elif subject_revision:
            restore_subject_database(wt, pid, subject_revision)
        elif use_dolt:
            database = ProjectStore(wt, pid, provision=True)
            database.bootstrap()
            database.require_readable()
        else:
            prepare_database(tools, local / "index" / "index.db", repo_project / "index" / "db-text")

    if new_project:
        step(7, 'first local commit' if detached else 'first commit and push')
        saved = (save_initial_project(tools, name, detached=True) if detached
                 else save_initial_project(tools, name))
    else:
        step(7, 'local setup without publishing')
        setup_attached_project(tools, pid, cfg)
        saved = 0
    if install_requested:
        step(8, 'formal verification tools')
        installed = install_formal_tools(tools)
        if not installed and a.formal_tools == 'install':
            saved = saved or 1
    elif cfg.get("formalVerification") == "off":
        step(8, 'formal knowledge verification disabled on this PC')
    if saved:
        return saved

    print('\ndone: branch %s, worktree %s; open sessions in %s.' % (bra, wt, root))
    if not new_project:
        print('Existing project attached. Run save.py --push explicitly to publish committed local changes.')
        return 0
    print('The workspace is ready; fill in the content:')
    print('  1. %s - project purpose, data locations, external resources and rules' % repo_map)
    print('  2. project paths (if any): %s' % (repo_project / "tools" / "paths_ext.py"))
    print('  3. project tags: %s' % (repo_project / "knowledge" / "tags.md"))
    print('Shared map: %s (imported by the project map); details: '
          "infrastructure\\admin\\knowledge\\chat-project-storage.md" % (wt / "AI.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

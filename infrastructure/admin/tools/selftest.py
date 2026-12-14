#!/usr/bin/env python3
"""Shared-toolkit selftest: prospective main on two machines in one isolated sandbox.

Tags: инструменты, хранилище, аудит

    python wt-ai-project-meta/infrastructure/admin/tools/selftest.py           all scenarios; exit 1 on failure
    python wt-ai-project-meta/infrastructure/admin/tools/selftest.py --keep    keep sandbox to investigate failures

Run before proposing shared-toolkit changes to main (request-main skill). Subject-project sessions
do not call it: their work concerns project content.

The fixture uses origin/main, or HEAD without origin, with shared files replaced by this worktree's
current bytes, including unsaved edits. A temporary bare origin leaves GitHub untouched. The PC
uses pc#1 (a hash in its path broke exports on 2026-09-30) with a new demo project; the cloud clones
projects/demo with CLAUDE_CODE_REMOTE=true. SCENARIOS lists checks; each prints ok or FAIL with a reason.
Runtime depends on machine and scenario costs; output is about twenty lines.

Before 2026-09-30 these checks were assembled manually; audit subagent sandboxes consumed hundreds
of thousands of tokens. A shared-toolkit defect propagates from main to every project.
"""
from __future__ import annotations

import json
import hashlib
from contextlib import closing
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import P  # noqa: E402
from save import COMMON  # noqa: E402 - one authoritative shared-toolkit inventory

PY = sys.executable
BASE = {k: v for k, v in os.environ.items()
        if k not in ("CLAUDE_CODE_REMOTE", "CLAUDE_CODE_BASE_REF", "CLAUDE_PROJECT_DIR",
                     "AI_FORMAL_VERIFICATION")}
BASE.update(GIT_AUTHOR_NAME="selftest", GIT_AUTHOR_EMAIL="selftest@local", GIT_COMMITTER_NAME="selftest",
            GIT_COMMITTER_EMAIL="selftest@local", PYTHONIOENCODING="utf-8")
BASE["AI_ARCHITECTURE_TASK"] = "selftest"  # explicit mandate in isolated fixtures
PC, CL = BASE, dict(BASE, CLAUDE_CODE_REMOTE="true")


class Fail(Exception):
    pass


def run(cmd, cwd, env=PC, inp=None, timeout=300) -> tuple:
    r = subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env, input=inp, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, r.stdout + r.stderr


def legacy_deployment(repo, *args, backend="sqlite") -> list:
    """Create an old storage fixture through the real installer with just storage initialization replaced."""
    fixture = """
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

script, backend = sys.argv[1:3]
sys.argv = [script, *sys.argv[3:]]
sys.path.insert(0, str(Path(script).parent))
spec = spec_from_file_location('legacy_install_fixture', script)
installer = module_from_spec(spec)
spec.loader.exec_module(installer)

def initialize(repo, pid):
    project = repo / 'projects' / pid
    if backend == 'projected':
        installer.mark_dolt(project)
        installer.ProjectStore(repo, pid, provision=True).bootstrap()
    else:
        installer.prepare_database(repo / 'infrastructure/deploy/tools', repo.parent / 'local/index/index.db',
                                   project / 'index/db-text')

installer.initialize_new_database = initialize
raise SystemExit(installer.main())
"""
    return [PY, "-c", fixture, repo / "infrastructure/deploy/tools/init-project.py", backend, *args]


def git(cwd, *args) -> str:
    rc, out = run(["git", "-C", cwd] + list(args), cwd)
    if rc:
        raise Fail("git %s: %s" % (" ".join(args[:2]), out.strip()[:150]))
    return out.strip()


def expect(cond, why: str) -> None:
    if not cond:
        raise Fail(why)


class Box:
    """Sandbox: srv/ai-project-meta.git (origin), pc#1 (PC store and root), and cl (cloud)."""

    def __init__(self, root: Path):
        # Resolve Windows TEMP short-name aliases before comparing tool paths.
        root = root.resolve()
        self.root = root
        self.bare = root / "srv" / "ai-project-meta.git"
        self.store = root / "store"
        self.pc = root / "pc#1"
        self.wt = self.pc / "wt-ai-project-meta"
        self.cl = root / "cl"
        self.clone = self.cl / "ai-project-meta"
        self.transcript = root / "transcript.jsonl"

    def tool(self, machine: str, *args, inp=None):
        """Run a shared tool from the PC worktree or cloud clone."""
        folder = "deploy" if args[0] in ("save.py", "db-export.py", "claude_harness.py", "harness.py", "init-project.py", "codex_sessions.py") else "admin"
        if machine == "pc":
            return run([PY, self.wt / "infrastructure" / folder / "tools" / args[0]] + list(args[1:]), self.pc, PC, inp)
        return run([PY, self.clone / "infrastructure" / folder / "tools" / args[0]] + list(args[1:]), self.clone, CL, inp)

    def db(self, machine: str, sql: str) -> list:
        con = sqlite3.connect(str((self.pc if machine == "pc" else self.cl) / "local" / "index" / "index.db"))
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def head(self) -> str:
        return git(self.bare, "rev-parse", "projects/demo")

    # Russian fixture markers exercise legacy journal parsing without translating its input.
    def turn(self, text: str) -> None:
        """Append a cloud conversation turn for the Stop hook to convert into a session journal."""
        with open(self.transcript, "a", encoding="utf-8") as f:
            for e in ({"type": "user", "timestamp": "2026-01-01T10:00:00Z", "message": {"role": "user", "content": text}},
                      {"type": "assistant", "timestamp": "2026-01-01T10:00:05Z",
                       "message": {"id": text, "content": [{"type": "text", "text": "\u043e\u0442\u0432\u0435\u0442: " + text + "\n\n\u0414\u0430\u043b\u044c\u0448\u0435: \u0448\u0430\u0433 " + text}]}}):
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def stop(self, session="5e1f7e57-0000") -> tuple:
        inp = json.dumps({"transcript_path": str(self.transcript), "session_id": session})
        return run([PY, self.clone / "infrastructure" / "deploy" / "tools" / "hooks" / "claude_autosave.py", "stop", "--if-remote"],
                   self.clone, CL, inp)


def future_main(box: Box) -> None:
    """Build the proposed result: origin/main (or HEAD) with this worktree's shared toolkit."""
    src = box.root / "src"
    git(box.root, "clone", "-q", "--no-checkout", str(P.repo), str(src))
    got = run(["git", "-C", src, "fetch", "-q", str(P.repo), "refs/remotes/origin/main:refs/heads/base"], src)[0] == 0
    git(src, "checkout", "-q", "-B", "main", "base" if got else "HEAD")
    # Structural release also relocates the unchanged historical journals already in main.
    for old in list(src.iterdir()):
        if old.is_dir() and old.name not in COMMON and old.name not in {"admin", "deploy", "projects", ".git"} and any((old / n).is_file() for n in ("AI.md", "CLAUDE.md")):
            dst = src / "projects" / old.name
            dst.parent.mkdir(exist_ok=True)
            if dst.exists():
                raise Fail("two copies of a historical journal: " + old.name)
            old.rename(dst)
    for name in ("admin", "deploy", ".agents"):
        if (src / name).is_dir():
            shutil.rmtree(src / name, onerror=unlock)
    for name in COMMON:
        dst, here = src / name, P.repo / name
        if dst.is_dir():
            shutil.rmtree(dst, onerror=unlock)
        elif dst.exists():
            dst.unlink()
        if here.is_dir():
            shutil.copytree(here, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif here.is_file():
            shutil.copyfile(here, dst)
    git(src, "add", "-A")
    git(src, "update-index", "--chmod=+x", "infrastructure/admin/tools/hooks/pre-commit", "infrastructure/deploy/tools/hooks/pre-commit")
    run(["git", "-C", src, "commit", "-q", "-m", "prospective main"], src)
    box.bare.parent.mkdir(parents=True)
    git(box.root, "clone", "-q", "--bare", str(src), str(box.bare))


def architecture_fixture(repo):
    path = repo.resolve().parent / "local/architecture-tasks/selftest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "taskId": "selftest", "repo": str(repo.resolve()), "status": "active", "userRequest": "Test shared architecture changes in sandbox"}), encoding="utf-8")

def s_pc(box: Box) -> str:
    git(box.root, "clone", "-q", str(box.bare), str(box.store))
    box.pc.mkdir()
    rc, out = run(legacy_deployment(box.store, "--id", "demo"), box.pc)
    expect(rc == 0 and "done" in out, "init-project.py: exit %s, %s" % (rc, out.strip()[-200:]))
    expect(git(box.bare, "branch", "--list", "projects/demo"), "projects/demo branch not delivered")
    cone = sorted(git(box.wt, "sparse-checkout", "list").split())
    expect(cone == sorted([".claude", "infrastructure", "projects/demo"] + ([".github"] if (P.repo / ".github").exists() else []) + ([".agents"] if (P.repo / ".agents").exists() else [])), "sparse checkout: %s" % cone)
    architecture_fixture(box.wt)
    hooks = json.loads((box.pc / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    expect(sorted(hooks) == ["PreToolUse", "SessionStart", "Stop", "UserPromptSubmit"], "PC hooks: %s" % sorted(hooks))
    return "demo project, sparse checkout, hooks"


def s_layout(box: Box) -> str:
    """Physical namespace and a subject tool after real worktree deployment."""
    cfg = json.loads((box.wt / "infrastructure/layout.json").read_text(encoding="utf-8"))
    expect(cfg["version"] == 2 and cfg["databaseSchemaVersion"] == 4, "layout/database version")
    expect(not (box.wt / "admin").exists() and not (box.wt / "deploy").exists(), "technical directories remained at the root")
    expect(not (box.wt / "demo").exists() and not (box.wt / "projects/repo-admin").exists(), "old or foreign journal present on disk")
    cwd = box.wt / "projects/demo/tools"
    rc, out = run([PY, "-c", "from paths import P; print(P.repo_project.as_posix())"], cwd)
    expect(rc == 0 and Path(out.strip()).resolve() == box.wt / "projects/demo", "subject paths.py shim: " + out[-200:])
    old = box.wt / "demo"
    old.mkdir()
    (old / "AI.md").write_text("# Legacy copy\n", encoding="utf-8")
    try:
        rc, out = run([PY, "-c", "from paths import P"], cwd)
        expect(rc != 0 and "\u043c\u0438\u0433\u0440\u0430\u0446\u0438\u044e" in out, "two layouts of the active journal did not block setup")
    finally:
        (old / "AI.md").unlink()
        old.rmdir()
    return "layout 2: infrastructure, projects/demo, own shim; old journal rejected"


def s_help(box: Box) -> str:
    before = git(box.wt, "rev-parse", "HEAD")
    for tool in ("save.py", "db-export.py", "catalog.py", "claude_harness.py", "harness.py"):
        rc, out = box.tool("pc", tool, "--help")
        expect(rc == 0, "%s --help: exit %s" % (tool, rc))
    rc, _ = box.tool("pc", "save.py", "--bogus")
    expect(rc == 2, "save.py --bogus: exit %s instead of 2" % rc)
    expect(git(box.wt, "rev-parse", "HEAD") == before and not git(box.wt, "status", "--porcelain"),
           "--help or an unknown option changed state")
    return "--help and unknown options leave state unchanged"


def s_cloud(box: Box) -> str:
    box.cl.mkdir()
    git(box.root, "clone", "-q", "-b", "projects/demo", str(box.bare), str(box.clone))
    cloud_link(box.cl, box.clone)
    architecture_fixture(box.clone)
    rc, out = run([PY, box.clone / "infrastructure" / "admin" / "tools" / "init-project.py", "--cloud"], box.clone, CL)
    expect(rc == 0 and "done: project demo" in out, "init-project.py --cloud: %s" % out.strip()[-200:])
    return "cloud deployment"


def s_search(box: Box) -> str:
    k = box.wt / "projects" / "demo" / "knowledge" / "selftest-entity.md"
    k.write_text("# \u041a\u0432\u0430\u0440\u0446\u0435\u043c\u0435\u0442\u0440\n\n\u0422\u0435\u0433\u0438: \u0441\u0443\u0449\u043d\u043e\u0441\u0442\u044c\n\n\u041a\u0432\u0430\u0440\u0446\u0435\u043c\u0435\u0442\u0440 \u043c\u0435\u0440\u044f\u0435\u0442 \u043a\u0432\u0430\u0440\u0446. \u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430: `git log -1` → `selftest`\n",
                 encoding="utf-8")
    rc, out = box.tool("pc", "ledger.py", "search", "\u043a\u0432\u0430\u0440\u0446\u0435\u043c\u0435\u0442\u0440")
    expect("selftest-entity.md" in out, "search did not find fresh knowledge: %s" % out.strip()[:150])
    rc, out = box.tool("pc", "ledger.py", "find", "сущность")
    expect("selftest-entity" in out, "find canonical entity tag: %s" % out.strip()[:150])
    rc, out = box.tool("pc", "ledger.py", "verify", "selftest-entity")
    expect(rc == 0 and "1 of 1" in out, "verify: exit %s, %s" % (rc, out.strip()[-150:]))
    rc, out = box.tool("pc", "ledger.py", "tool", "assert_restored")
    expect(rc == 0 and "symbol assert_restored" in out, "symbol discovery: " + out[-200:])
    k.unlink()
    rc, out = box.tool("pc", "ledger.py", "search", "\u043a\u0432\u0430\u0440\u0446\u0435\u043c\u0435\u0442\u0440")
    expect(rc == 0 and "selftest-entity.md" not in out, "deleted knowledge still searchable: " + out[-200:])
    return "search/find/verify: fresh source, exact symbol, deletion inventory"


def s_rows(box: Box) -> str:
    """Two-machine database rows (П23): independent edits survive; a shared row uses the later edit."""
    box.tool("pc", "ledger.py", "run-set", "r1", "ordered", "pc")
    box.tool("pc", "ledger.py", "run-set", "r2", "ordered", "pc")
    box.tool("pc", "save.py", "--push", "\u0441\u0442\u0440\u043e\u043a\u0438 \u041f\u041a")
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e \u0437\u0430\u0431\u0438\u0440\u0430\u0435\u0442")
    time.sleep(1.1)
    box.tool("cl", "ledger.py", "run-set", "r2", "running", "cloud")
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e: r2")
    time.sleep(1.1)
    box.tool("pc", "ledger.py", "run-set", "r1", "reported", "pc")
    box.tool("pc", "save.py", "--push", "\u041f\u041a: r1")
    got = dict(box.db("pc", "SELECT folder, status FROM runs"))
    expect(got == {"r1": "reported", "r2": "running"}, "independent edits: %s" % got)
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e \u0437\u0430\u0431\u0438\u0440\u0430\u0435\u0442")
    box.tool("pc", "ledger.py", "run-set", "r1", "closed", "pc")
    time.sleep(1.1)
    box.tool("cl", "ledger.py", "run-set", "r1", "running", "cloud")
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e: r1 \u043f\u043e\u0437\u0436\u0435")
    rc, out = box.tool("pc", "save.py", "--push", "\u041f\u041a: r1 \u0440\u0430\u043d\u044c\u0448\u0435")
    got = box.db("pc", "SELECT status FROM runs WHERE folder='r1'")
    expect(got == [("running",)] and "\u043f\u0440\u0430\u0432\u0438\u043b\u0438 \u043e\u0431\u0435 \u043c\u0430\u0448\u0438\u043d\u044b" in out, "one row edited on two machines: %s" % got)
    return "two-machine database rows"


def s_stop(box: Box) -> str:
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e \u0437\u0430\u0431\u0438\u0440\u0430\u0435\u0442")
    remote = box.head()
    h0 = git(box.clone, "rev-parse", "HEAD")
    box.turn("\u043f\u0435\u0440\u0432\u044b\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    rc, out = box.stop()
    h1 = git(box.clone, "rev-parse", "HEAD")
    box.turn("\u0432\u0442\u043e\u0440\u043e\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    rc2, out2 = box.stop()
    expect(rc == 0 and rc2 == 0 and h0 != h1 != git(box.clone, "rev-parse", "HEAD") and box.head() == remote,
           "Stop must save each reply locally: %s" % (out + out2)[-200:])
    log = "".join(f.read_text(encoding="utf-8") for f in (box.clone / "projects" / "demo" / "sessions").glob("*.md"))
    expect("- \u0437\u0430\u043f\u0440\u043e\u0441: \u043f\u0435\u0440\u0432\u044b\u0439 \u0432\u043e\u043f\u0440\u043e\u0441" in log and "- \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u043e: \u0448\u0430\u0433 \u043f\u0435\u0440\u0432\u044b\u0439 \u0432\u043e\u043f\u0440\u043e\u0441" in log and "\u043e\u0442\u0432\u0435\u0442:" not in log,
           "session journal lacks proposal history: %s" % log[-300:])
    return "each reply saved locally; journal records request, work and proposals"


def s_prompt(box: Box) -> str:
    with open(box.clone / "projects" / "demo" / "CLAUDE.md", "a", encoding="utf-8") as f:
        f.write("\n- \u041f\u0440\u0430\u0432\u0438\u043b\u043e \u0438\u0437 \u043e\u0431\u043b\u0430\u043a\u0430.\n")
    box.turn("\u0442\u0440\u0435\u0442\u0438\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    box.stop()
    rc, out = box.tool("cl", "save.py", "--push")
    expect(rc == 0, "explicit delivery failed: " + out[-300:])
    prompt = [PY, box.wt / "infrastructure" / "admin" / "tools" / "hooks" / "autosave.py", "prompt"]
    rule = "\u041f\u0440\u0430\u0432\u0438\u043b\u043e \u0438\u0437 \u043e\u0431\u043b\u0430\u043a\u0430"
    before = git(box.wt, "rev-parse", "HEAD")
    rc, out = run(prompt, box.pc, PC, "{}")
    expect(rc == 0 and git(box.wt, "rev-parse", "HEAD") == before and rule not in out,
           "prompt synchronized without an explicit request: " + out[-200:])
    rc, out = box.tool("pc", "save.py", "--pull")
    expect(rc == 0 and rule in (box.pc / "CLAUDE.md").read_text(encoding="utf-8"),
           "explicit synchronization did not update the root map: " + out[-300:])
    return "prompt uses local state; explicit synchronization refreshes the map"


def s_resume(box: Box) -> str:
    box.tool("pc", "ledger.py", "run-set", "r2", "closed", "pc")
    box.tool("pc", "save.py", "--push", "\u041f\u041a \u0437\u0430\u043a\u0440\u044b\u043b r2")
    rc, out = run([PY, box.clone / "infrastructure" / "admin" / "tools" / "init-project.py", "--cloud"], box.clone, CL)
    got = box.db("cl", "SELECT status FROM runs WHERE folder='r2'")
    expect(rc == 0 and got == [("closed",)], "resumed cloud: exit %s, r2 %s; %s" % (rc, got, out.strip()[-350:]))
    return "resumed cloud receives other machines' rows"


def s_bootstrap_delivery(box: Box) -> str:
    """Failed fetch stops deployment; a failed first push preserves the local commit."""
    pc = box.root / "pc-delivery"
    pc.mkdir()
    wt = pc / box.wt.name
    cloud_root = box.root / "cloud-delivery"
    cloud_root.mkdir()
    clone = cloud_root / box.clone.name
    git(box.root, "clone", "-q", "-b", "projects/demo", str(box.bare), str(clone))
    cloud_link(cloud_root, clone)
    tools = Path("infrastructure/deploy/tools")
    deployments = (
        (box.store, pc, PC, ("--id", "pc-delivery")),
        (clone, clone, CL, ("--cloud", "--new", "cloud-delivery")),
    )
    away = box.bare.with_name("unavailable.git")
    box.bare.rename(away)
    try:
        for deploy, root, env, args in deployments:
            rc, out = run(legacy_deployment(deploy, *args), root, env)
            expect(rc != 0 and "could not fetch origin" in out and "done:" not in out,
                   "bootstrap used stale remote refs: %s %s" % (rc, out[-500:]))
        expect(not wt.exists() and not git(clone, "branch", "--list", "projects/cloud-delivery"),
               "bootstrap created a local worktree or branch after a failed fetch")
    finally:
        away.rename(box.bare)

    for deploy in (box.store, clone):
        git(deploy, "config", "remote.origin.pushurl", str(away))
    try:
        for deploy, root, env, args in deployments:
            rc, out = run(legacy_deployment(deploy, *args), root, env)
            expect(rc != 0 and "Initial save failed" in out and "done:" not in out,
                   "bootstrap reported success without delivery: %s %s" % (rc, out[-500:]))
    finally:
        for deploy in (box.store, clone):
            git(deploy, "config", "--unset", "remote.origin.pushurl")

    for repo, pid, env in ((wt, "pc-delivery", PC), (clone, "cloud-delivery", CL)):
        branch = "projects/" + pid
        path = "%s/CLAUDE.md" % branch
        expect(git(repo, "cat-file", "-t", "HEAD:" + path) == "blob", "the local project commit was lost")
        expect(not git(box.bare, "branch", "--list", branch), "the rejected branch already exists on the remote")
        rc, out = run([PY, repo / tools / "save.py", "--push"], repo, env)
        expect(rc == 0, "retry of the first push failed: " + out[-500:])
        expect(git(box.bare, "rev-parse", branch) == git(repo, "rev-parse", "HEAD"),
               "the saved project commit was not delivered")
    rc, out = run([PY, clone / tools / "init-project.py", "--cloud"], clone, CL)
    expect(rc == 0 and "done: project cloud-delivery" in out,
           "failed to finish cloud deployment after delivery was retried: " + out[-500:])
    return "local/cloud bootstrap rejects stale refs and recovers from a failed first push"


def s_bootstrap_local_state(box: Box) -> str:
    """Redeployment preserves authored rows even without any journal, runs or mail."""
    store = box.root / "offline-store"
    git(box.root, "clone", "-q", str(box.bare), str(store))
    git(store, "remote", "remove", "origin")
    deploy = store / "infrastructure/deploy/tools/init-project.py"
    for table, column in (("tasks", "title"), ("decisions", "text")):
        pid = "offline-" + table
        root = box.root / pid
        root.mkdir()
        wt = root / ("wt-" + store.name)
        command = [PY, deploy, "--id", pid]
        rc, out = run(legacy_deployment(store, "--id", pid), root)
        expect(rc == 0 and "done:" in out, "bootstrap without origin: " + out[-500:])
        db = root / "local/index/index.db"
        with closing(sqlite3.connect(db)) as con, con:
            con.execute(f"INSERT INTO {table} (id, {column}) VALUES (1, ?)", ("committed value",))
        rc, out = run([PY, wt / "infrastructure/deploy/tools/save.py", "fixture: seed export"], root)
        expect(rc == 0, "could not seed an older export: " + out[-500:])
        with closing(sqlite3.connect(db)) as con, con:
            con.execute(f"UPDATE {table} SET {column} = ? WHERE id = 1", ("local edit",))
        rc, out = run(command, root)
        expect(rc == 0 and "done:" in out, "repeat bootstrap without origin: " + out[-500:])
        with closing(sqlite3.connect(db)) as con:
            expect(con.execute(f"SELECT {column} FROM {table} WHERE id = 1").fetchone() == ("local edit",),
                   "repeat bootstrap replaced the local %s row with an older export" % table)
    return "offline bootstrap succeeds and preserves local task-only and decision-only databases"


def s_bootstrap_cloud_storage(box: Box) -> str:
    """Resumed cloud surfaces restore and export failures through the CLI and SessionStart."""
    root = box.root / "cloud-storage"
    root.mkdir()
    clone = root / box.clone.name
    git(box.root, "clone", "-q", "-b", "projects/demo", str(box.bare), str(clone))
    cloud_link(root, clone)
    command = [PY, clone / "infrastructure/deploy/tools/init-project.py", "--cloud"]
    rc, out = run(command, clone, CL)
    expect(rc == 0 and "done:" in out, "cloud storage fixture did not deploy: " + out[-500:])
    sets = clone / "projects/demo/index/db-sets.json"
    original = sets.read_bytes()
    try:
        sets.write_text("[]", encoding="utf-8")
        rc, out = run(command, clone, CL)
        expect(rc != 0 and "done:" not in out and "INCOMPLETE" in out,
               "incomplete export check reported success: %s %s" % (rc, out[-500:]))
        rc, out = run([*command, "--if-remote"], clone, CL)
        expect(rc == 0 and "done:" not in out and "cloud deployment failed" in out and "INCOMPLETE" in out,
               "SessionStart did not report the incomplete export while allowing the session: %s %s" % (rc, out[-500:]))
    finally:
        sets.write_bytes(original)

    db = root / "local/index/index.db"
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO tasks (id, title) VALUES (1, 'unsaved local task')")
    rc, out = run(command, clone, CL)
    expect(rc == 0 and "done:" in out, "healthy cloud DB with unsaved local edits: " + out[-500:])
    with closing(sqlite3.connect(db)) as con, con:
        expect(con.execute("SELECT title FROM tasks WHERE id = 1").fetchone() == ("unsaved local task",),
               "cloud bootstrap overwrote an unsaved local row")
        con.execute("CREATE TRIGGER reject_fixture_run BEFORE INSERT ON runs WHEN NEW.folder = 'bootstrap-resume' "
                    "BEGIN SELECT RAISE(ABORT, 'fixture restore rejected'); END")

    rc, out = box.tool("pc", "ledger.py", "run-set", "bootstrap-resume", "ordered", "bootstrap fixture")
    expect(rc == 0, "could not seed an incoming run: " + out[-500:])
    rc, out = box.tool("pc", "save.py", "--push", "fixture: incoming bootstrap run")
    expect(rc == 0, "could not deliver the incoming run: " + out[-500:])
    rc, out = run(command, clone, CL)
    expect(rc != 0 and "done:" not in out and "fixture restore rejected" in out,
           "failed incoming-row restore reported success: %s %s" % (rc, out[-500:]))
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("DROP TRIGGER reject_fixture_run")
    head = git(clone, "rev-parse", "HEAD")
    export = clone / "projects/demo/index/db-text/runs.jsonl"
    exported = export.read_bytes()
    rc, out = run([PY, clone / "infrastructure/deploy/tools/save.py", "fixture: premature save", "--push"], clone, CL)
    expect(rc != 0 and "init-project.py --cloud" in out and "cloud-db-sync.json" in out,
           "save did not require cloud recovery first: %s %s" % (rc, out[-500:]))
    expect(git(clone, "rev-parse", "HEAD") == head and box.head() == head and export.read_bytes() == exported,
           "save changed the checkout or delivery while database recovery was pending")
    rc, out = run(command, clone, CL)
    expect(rc == 0 and "done:" in out, "cloud storage retry failed: " + out[-500:])
    with closing(sqlite3.connect(db)) as con:
        expect(con.execute("SELECT status FROM runs WHERE folder = 'bootstrap-resume'").fetchone() == ("ordered",),
               "cloud storage retry did not restore the row already delivered in Git")
        expect(con.execute("SELECT title FROM tasks WHERE id = 1").fetchone() == ("unsaved local task",),
               "cloud storage retry overwrote an unrelated unsaved local edit")

    # A Git fast-forward can deliver a new value while the same row has an unsaved local edit.
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE runs SET status = 'running' WHERE folder = 'bootstrap-resume'")
    base = git(clone, "rev-parse", "HEAD")
    rc, out = box.tool("pc", "ledger.py", "task", "fixture", "incoming independent task")
    expect(rc == 0, "could not seed the independent incoming task: " + out[-500:])
    rc, out = box.tool("pc", "ledger.py", "run-set", "bootstrap-resume", "closed", "bootstrap fixture")
    expect(rc == 0, "could not set the incoming run: " + out[-500:])
    rc, out = box.tool("pc", "save.py", "--push", "fixture: conflicting bootstrap run")
    expect(rc == 0, "could not deliver the conflicting run: " + out[-500:])
    incoming = box.head()
    rc, out = run(command, clone, CL)
    expect(rc != 0 and "done:" not in out and "конфликт живой базы" in out and "bootstrap-resume" in out,
           "same-row cloud conflict reported success or omitted the row key: %s %s" % (rc, out[-500:]))
    expect(git(clone, "rev-parse", "HEAD") == incoming, "incoming Git commit is missing after the conflict")
    rows = {row["folder"]: row["status"] for row in map(json.loads, export.read_text(encoding="utf-8").splitlines())}
    expect(rows.get("bootstrap-resume") == "closed", "incoming Git row was changed by the conflict")
    marker = root / "local/cloud-db-sync.json"
    expect(marker.is_file() and json.loads(marker.read_text(encoding="utf-8"))["fromCommit"] == base,
           "cloud recovery lost the pre-refresh commit after a conflict")
    with closing(sqlite3.connect(db)) as con, con:
        expect(con.execute("SELECT status FROM runs WHERE folder = 'bootstrap-resume'").fetchone() == ("running",),
               "cloud conflict overwrote the unsaved local row")
        expect(con.execute("SELECT 1 FROM tasks WHERE title = 'incoming independent task'").fetchone() is None,
               "cloud conflict left a partially restored database")
        con.execute("UPDATE runs SET status = 'ordered' WHERE folder = 'bootstrap-resume'")
    rc, out = run(command, clone, CL)
    expect(rc == 0 and "done:" in out and not marker.exists(), "reconciled cloud conflict could not recover: " + out[-500:])
    with closing(sqlite3.connect(db)) as con:
        expect(con.execute("SELECT status FROM runs WHERE folder = 'bootstrap-resume'").fetchone() == ("closed",),
               "cloud conflict retry omitted the reconciled incoming run")
        expect(con.execute("SELECT 1 FROM tasks WHERE title = 'incoming independent task'").fetchone() == (1,),
               "cloud conflict retry omitted the independent incoming task")
        expect(con.execute("SELECT title FROM tasks WHERE id = 1").fetchone() == ("unsaved local task",),
               "cloud conflict retry overwrote an unrelated unsaved local edit")
    return "resumed cloud recovers from storage failures and explicitly reconciled row conflicts"


def s_conflict(box: Box) -> str:
    """After an accepted request is patched, resolve its conflict using main (save.newer_side)."""
    rel = "infrastructure/admin/knowledge/tags.md"
    with open(box.wt / rel, "a", encoding="utf-8") as f:
        f.write("\n\u043f\u0440\u0430\u0432\u043a\u0430 \u043f\u0440\u043e\u0435\u043a\u0442\u0430\n")
    box.tool("pc", "save.py", "--push", "\u043f\u0440\u0430\u0432\u043a\u0430 \u043e\u0431\u0449\u0435\u0433\u043e")
    mid = box.root / "maint"
    git(box.root, "clone", "-q", str(box.bare), str(mid))
    (mid / rel).write_bytes(subprocess.run(["git", "-C", str(mid), "show", "origin/projects/demo:" + rel],
                                           capture_output=True).stdout)
    git(mid, "commit", "-qam", "\u0437\u0430\u043f\u0440\u043e\u0441 \u043f\u0440\u0438\u043d\u044f\u0442")
    with open(mid / rel, "a", encoding="utf-8") as f:
        f.write("\u0438\u0441\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043f\u043e\u0441\u043b\u0435 \u0441\u0431\u043e\u0440\u043a\u0438\n")
    git(mid, "commit", "-qam", "\u043f\u043e\u043f\u0440\u0430\u0432\u043b\u0435\u043d \u043f\u043e\u0441\u043b\u0435 \u0441\u0431\u043e\u0440\u043a\u0438")
    git(mid, "push", "-q", "origin", "main")
    rc, out = box.tool("pc", "save.py", "--push", "\u043f\u043e\u0441\u043b\u0435 \u043f\u0440\u0438\u043d\u044f\u0442\u043e\u0433\u043e \u0437\u0430\u043f\u0440\u043e\u0441\u0430")
    expect("\u043a\u043e\u043d\u0444\u043b\u0438\u043a\u0442 \u0440\u0435\u0448\u0451\u043d" in out and "\u0438\u0441\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043f\u043e\u0441\u043b\u0435 \u0441\u0431\u043e\u0440\u043a\u0438" in (box.wt / rel).read_text(encoding="utf-8"),
           "conflict: %s" % out.strip()[-200:])
    return "conflict after an accepted request resolved using main"


def s_budget(box: Box) -> str:
    g = box.wt / "projects" / "demo" / "goals" / "big" / "goal.md"
    g.parent.mkdir(parents=True)
    g.write_text("# \u0431\u043e\u043b\u044c\u0448\u0430\u044f \u0446\u0435\u043b\u044c\n\n\u0422\u0435\u0433\u0438: \u0446\u0435\u043b\u044c\n\u0421\u0442\u0430\u0442\u0443\u0441: \u0430\u043a\u0442\u0438\u0432\u043d\u0430\n\n" + "\u0441\u043b\u043e\u0432\u043e " * 700, encoding="utf-8")
    rc, out = box.tool("pc", "save.py")
    expect("\u0446\u0435\u043b\u044c big:" in out, "goal budget warning missing")
    return "goal budget"


def s_journal(box: Box) -> str:
    """Two machines edit a journal. Merge goals by line: shared edits use the later commit;
    single-machine edits survive. log.md retains the alternative reference and both machines' entries.
    Explicit synchronization reports code conflicts while Stop can checkpoint a local draft."""
    g, log, code = (Path("projects/demo") / "goals" / "g1" / f for f in ("goal.md", "log.md", "x.py"))
    for rel, text in ((g, "# g1\n\n\u0422\u0435\u0433\u0438: \u0446\u0435\u043b\u044c\n\u0421\u0442\u0430\u0442\u0443\u0441: \u0430\u043a\u0442\u0438\u0432\u043d\u0430\n\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435: \u043d\u0430\u0447\u0430\u043b\u043e\n\n\u0430\n\u0431\n\u0432\n\n\u0428\u0430\u0433: \u043e\u0434\u0438\u043d\n"), (log, "# g1\n"),
                      (code, "x = 0\n")):
        (box.wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (box.wt / rel).write_text(text, encoding="utf-8")
    box.tool("pc", "save.py", "--push", "\u0446\u0435\u043b\u044c g1")
    box.tool("cl", "save.py", "--push", "\u043e\u0431\u043b\u0430\u043a\u043e \u0437\u0430\u0431\u0438\u0440\u0430\u0435\u0442")
    for home, who in ((box.wt, "\u041f\u041a"), (box.clone, "\u043e\u0431\u043b\u0430\u043a\u043e")):
        text = (home / g).read_text(encoding="utf-8").replace("\u043d\u0430\u0447\u0430\u043b\u043e", "\u043f\u0440\u0430\u0432\u0438\u0442 " + who)
        (home / g).write_text(text.replace("\u0428\u0430\u0433: \u043e\u0434\u0438\u043d", "\u0428\u0430\u0433: \u041f\u041a") if who == "\u041f\u041a" else text, encoding="utf-8")
        with open(home / log, "a", encoding="utf-8") as f:
            f.write("- \u0437\u0430\u043f\u0438\u0441\u044c " + who + "\n")
        if who == "\u041f\u041a":
            box.tool("pc", "save.py", "--push", "\u041f\u041a: \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435")
            time.sleep(1.1)                     # Commit time has second precision; the cloud edits later.
    box.turn("\u0447\u0435\u0442\u0432\u0451\u0440\u0442\u044b\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    rc, out = box.stop()
    expect(rc == 0, "Stop did not checkpoint the journal: " + out[-300:])
    rc, out = box.tool("cl", "save.py", "--push")
    got = git(box.bare, "show", "projects/demo:" + g.as_posix()), git(box.bare, "show", "projects/demo:" + log.as_posix())
    expect(rc == 0 and "\u043f\u0440\u0430\u0432\u0438\u0442 \u043e\u0431\u043b\u0430\u043a\u043e" in got[0] and "\u0428\u0430\u0433: \u041f\u041a" in got[0], "goal: %s %s %s" % (rc, got[0][-120:],
                                                                                        out.strip()[-300:]))
    expect("\u0437\u0430\u043f\u0438\u0441\u044c \u041f\u041a" in got[1] and "\u0437\u0430\u043f\u0438\u0441\u044c \u043e\u0431\u043b\u0430\u043a\u043e" in got[1] and "\u0441\u043b\u0438\u044f\u043d\u0438\u0435 \u0434\u0432\u0443\u0445 \u043c\u0430\u0448\u0438\u043d" in got[1], "log.md: " + got[1][-200:])
    rc, out = run([PY, box.clone / "infrastructure" / "admin" / "tools" / "hooks" / "autosave.py", "prompt"], box.clone, CL, "{}")
    expect("\u0441\u043b\u0438\u044f\u043d\u0438\u0435 \u0440\u0435\u0448\u0438\u043b\u043e \u043a\u043e\u043d\u0444\u043b\u0438\u043a\u0442" in out, "model not notified of resolution: " + out.strip()[:200])
    for home, who in ((box.wt, "\u041f\u041a"), (box.clone, "\u043e\u0431\u043b\u0430\u043a\u043e")):
        (home / code).write_text("x = '%s'\n" % who, encoding="utf-8")
        if who == "\u041f\u041a":
            box.tool("pc", "save.py", "--push", "\u041f\u041a: \u043a\u043e\u0434")
    box.turn("\u043f\u044f\u0442\u044b\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    rc, out = box.stop()
    expect(rc == 0 and "x = '" in git(box.clone, "show", "HEAD:" + code.as_posix()),
           "local code checkpoint lost: " + out[-200:])
    rc, out = box.tool("cl", "save.py", "--push")
    expect(rc != 0 and "\u043a\u043e\u043d\u0444\u043b\u0438\u043a\u0442" in out,
           "explicit synchronization must report the code conflict: " + out[-300:])
    return "two-machine journal: linewise goal merge, both histories, explicit code conflict"


def s_offline(box: Box) -> str:
    """Keep saving drafts offline and report a failed explicit delivery on the next prompt."""
    run(["git", "-C", box.clone, "merge", "-q", "--no-edit", "-X", "ours", "origin/projects/demo"], box.clone)
    box.tool("cl", "save.py", "--push", "\u043a\u043e\u043d\u0444\u043b\u0438\u043a\u0442 \u043a\u043e\u0434\u0430 \u0440\u0435\u0448\u0451\u043d")
    away = box.bare.with_name("away.git")
    box.bare.rename(away)
    try:
        (box.clone / "projects" / "demo" / "note.md").write_text("# \u043e\u0444\u043b\u0430\u0439\u043d\n\n\u0422\u0435\u0433\u0438: \u0437\u0430\u043c\u0435\u0442\u043a\u0430\n", encoding="utf-8")
        box.turn("\u0448\u0435\u0441\u0442\u043e\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
        rc, out = box.stop()
        expect(rc == 0 and "projects/demo/note.md" in git(box.clone, "ls-tree", "-r", "--name-only", "HEAD"),
               "offline Stop did not retain the note: " + out[-200:])
        rc, out = box.tool("cl", "save.py", "--push")
        expect(rc != 0, "delivery succeeded while the fixture origin was unavailable")
        rc, out = run([PY, box.clone / "infrastructure" / "admin" / "tools" / "hooks" / "autosave.py", "prompt"], box.clone, CL, "{}")
        expect("\u043d\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u043e" in out, "model not notified: " + out.strip()[-200:])
    finally:
        away.rename(box.bare)
    return "delivery failure visible to model and owner"


def s_knowledge(box: Box) -> str:
    """Stop identifies a new knowledge section lacking verification or a source once (П34)."""
    k = box.clone / "projects" / "demo" / "knowledge" / "fact.md"
    k.parent.mkdir(parents=True, exist_ok=True)
    k.write_text("# \u0424\u0430\u043a\u0442\n\n\u0422\u0435\u0433\u0438: \u0441\u0443\u0449\u043d\u043e\u0441\u0442\u044c\n\n## \u041f\u0435\u0440\u0432\u044b\u0439\n\n\u0431\u0435\u0437 \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0438\n\n## \u0412\u0442\u043e\u0440\u043e\u0439\n\n\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a: \u0432\u043b\u0430\u0434\u0435\u043b\u0435\u0446, 30.09.2026\n",
                 encoding="utf-8")
    box.turn("\u0441\u0435\u0434\u044c\u043c\u043e\u0439 \u0432\u043e\u043f\u0440\u043e\u0441")
    rc, out = box.stop("e71deace-0000")
    message = json.loads(out).get("systemMessage", "") if out.strip() else ""
    expect(rc == 0 and "«\u041f\u0435\u0440\u0432\u044b\u0439»" in message and "«\u0412\u0442\u043e\u0440\u043e\u0439»" not in message,
           "unverified knowledge: %s %s" % (rc, out[-200:]))
    expect("projects/demo/knowledge/fact.md" in git(box.clone, "ls-tree", "-r", "--name-only", "HEAD"),
           "Stop did not save the draft on the first call")
    rc, out = box.stop("e71deace-0000")
    expect(rc == 0 and not out.strip(), "Stop repeated the same advisory message")
    return "unverified knowledge reported to model once"


def s_guard(box: Box) -> str:
    """pre-commit rejects foreign journals outside main delivery and non-Latin names; own files pass."""
    src = box.root / "blob.md"
    src.write_text("# x\n", encoding="utf-8")
    blob = git(box.wt, "hash-object", "-w", str(src))
    shell = shutil.which("sh")
    if not shell and os.name == "nt":
        shell = str(Path(shutil.which("git")).resolve().parents[1] / "bin" / "sh.exe")
    hook = [shell or "sh", box.wt / "infrastructure" / "deploy" / "tools" / "hooks" / "pre-commit"]
    got = []
    for paths in (["projects/other/CLAUDE.md", "projects/other/knowledge/x.md"], ["projects/demo/knowledge/\u0441\u0443\u0449\u043d\u043e\u0441\u0442\u044c.md"], ["projects/demo/knowledge/entity.md"]):
        for f in paths:
            git(box.wt, "update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, f))
        got.append(run(hook, box.wt))
        git(box.wt, "reset", "-q")
    expect(got[0][0] and "\u0447\u0443\u0436\u043e\u0433\u043e \u043f\u0440\u043e\u0435\u043a\u0442\u0430" in got[0][1], "foreign journal: %s" % (got[0],))
    expect(got[1][0] and "\u043b\u0430\u0442\u0438\u043d\u0438\u0446\u0430" in got[1][1], "non-Latin name: %s" % (got[1],))
    expect(got[2][0] == 0, "own file rejected: %s" % (got[2],))
    return "pre-commit: foreign journal and non-Latin name rejected; own file accepted"


def s_lock(box: Box) -> str:
    """Recover a dead-process lock; hooks skip Git transport during a network pause."""
    lock = box.cl / "local" / "save.lock"
    lock.write_text("999999 %d\n" % time.time(), encoding="utf-8")
    rc, out = box.tool("cl", "save.py", "--auto", "\u043f\u043e\u0441\u043b\u0435 \u043c\u0451\u0440\u0442\u0432\u043e\u0433\u043e \u0437\u0430\u043c\u043a\u0430")
    expect(rc == 0 and not lock.exists(), "dead-process lock was not cleared: %s %s" % (rc, out[-250:]))

    remote_before = box.head()
    trace = box.root / "offline-git.jsonl"
    cloud_trace = dict(CL, GIT_TRACE2_EVENT=str(trace))
    command = [PY, box.clone / "infrastructure/deploy/tools/save.py"]
    down = box.cl / "local" / "net-down"
    down.write_text("%d\n" % (time.time() + 300), encoding="utf-8")
    try:
        rc, out = run(command + ["--pull"], box.clone, cloud_trace)
        expect(rc == 0, "offline refresh failed: %s %s" % (rc, out[-250:]))
        (box.clone / "projects/demo/net.md").write_text("# \u0441\u0435\u0442\u044c\n\n\u0422\u0435\u0433\u0438: \u0437\u0430\u043c\u0435\u0442\u043a\u0430\n", encoding="utf-8")
        rc, out = run(command + ["--auto", "\u0441\u0435\u0442\u044c \u043b\u0435\u0436\u0438\u0442"], box.clone, cloud_trace)
        state = json.loads((box.cl / "local/save-state.json").read_text(encoding="utf-8"))
        expect(rc != 0 and not state.get("ok", True) and "\u0441\u0435\u0442\u044c \u043d\u0435 \u0442\u0440\u043e\u0433\u0430\u044e" in state.get("reason", ""),
               "offline save did not report the pending delivery: %s %s %s" % (rc, state, out[-250:]))
        expect(trace.is_file(), "Git did not produce a trace for the offline operations")
        commands = {event.get("name") for event in map(json.loads, trace.read_text(encoding="utf-8").splitlines())
                    if event["event"] == "cmd_name"}
        network = commands & {"clone", "fetch", "ls-remote", "pull", "push"}
        expect("commit" in commands and not network and box.head() == remote_before,
               "offline hooks did not stay local: %s" % sorted(network))
    finally:
        down.unlink(missing_ok=True)

    pending_commit = git(box.clone, "rev-parse", "HEAD")
    rc, out = box.tool("cl", "save.py", "--push")
    expect(rc == 0 and pending_commit != remote_before and box.head() == pending_commit,
           "manual push did not deliver the offline save: %s %s" % (rc, out[-250:]))
    return "dead-process lock cleared; hooks saved locally without spawning Git transport; push delivered later"


def s_new_cloud(box: Box) -> str:
    """Create a cloud project from main with journal and delivery (owner decision, 2026-09-30)."""
    root = box.root / "cl2"
    clone = root / "ai-project-meta"
    root.mkdir()
    git(box.root, "clone", "-q", "-b", "projects/demo", str(box.bare), str(clone))
    cloud_link(root, clone)
    tool = [PY, clone / "infrastructure" / "admin" / "tools" / "init-project.py", "--cloud"]
    rc, out = run(tool, clone, CL)
    rc, out = run(legacy_deployment(clone, "--cloud", "--new", "fresh", "--name", "\u0421\u0432\u0435\u0436\u0438\u0439"), clone, CL)
    tree = git(box.bare, "ls-tree", "-r", "--name-only", "projects/fresh") if "projects/fresh" in git(
        box.bare, "branch", "--list", "projects/fresh") else ""
    cfg = json.loads((root / "local" / "paths.json").read_text(encoding="utf-8"))
    expect(rc == 0 and "projects/fresh/CLAUDE.md" in tree and "projects/demo/CLAUDE.md" not in tree and cfg["projectId"] == "fresh"
           and "done: project fresh" in out, "new cloud project: %s %s" % (rc, out.strip()[-300:]))
    rc, out = run(tool + ["--new", "fresh"], clone, CL)
    expect(rc != 0 and "already exists" in out, "second invocation: %s" % out.strip()[-150:])
    return "new cloud project: branch, journal, delivery; repeat rejected"


def s_mail(box: Box) -> str:
    """Tasks and linked replies survive a PC → cloud → PC roundtrip."""
    rc, out = box.tool("pc", "ledger.py", "msg", "task", "author", "worker", "mail-test", "\u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c", "goals/mail/goal.md")
    expect(rc == 0, "task: " + out[-150:])
    mid = box.db("pc", "SELECT id FROM messages WHERE subject='mail-test'")[0][0]
    box.tool("pc", "save.py", "--push", "\u043f\u043e\u0447\u0442\u0430: \u0437\u0430\u0434\u0430\u043d\u0438\u0435")
    box.tool("cl", "save.py", "--push", "\u043f\u043e\u0447\u0442\u0430: \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u044c")
    rc, out = box.tool("cl", "ledger.py", "msg", "inbox", "worker")
    expect(rc == 0 and "mail-test" in out, "cloud did not receive task: " + out[-150:])
    box.tool("cl", "ledger.py", "msg", "reply", str(mid), "worker", "\u0432\u0437\u044f\u043b", "accepted")
    box.tool("cl", "ledger.py", "msg", "reply", str(mid), "worker", "\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e", "result", "chats/worker/report.md")
    box.tool("cl", "save.py", "--push", "\u043f\u043e\u0447\u0442\u0430: \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442")
    box.tool("pc", "save.py", "--push", "\u043f\u043e\u0447\u0442\u0430: \u043f\u0440\u0438\u043d\u044f\u0442\u044c \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442")
    got = box.db("pc", "SELECT kind,replyTo,threadId FROM messages WHERE subject='mail-test' ORDER BY id")
    expect(sorted(got, key=lambda r: r[0]) == sorted([("task", None, None), ("accepted", mid, mid), ("result", mid, mid)], key=lambda r: r[0]),
           "correspondence links lost: " + str(got))
    rc, out = box.tool("pc", "ledger.py", "msg", "thread", str(mid))
    expect(rc == 0 and "\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e" in out, "result not visible to author: " + out[-150:])
    return "two-machine async mail: task, acceptance, result and linked correspondence"


def s_decision_context(box: Box) -> str:
    """Decision lifecycle and knowledge freshness survive a PC → cloud → PC roundtrip."""
    def checked(machine, *args):
        rc, out = box.tool(machine, *args)
        expect(rc == 0, "decisions/context %s: %s %s" % (args[:2], rc, out[-400:]))
        return out

    checked("pc", "ledger.py", "decision", "propose", "-", "\u0414\u0430\u043d\u043d\u044b\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u044e\u0442\u0441\u044f \u0430\u0442\u043e\u043c\u0430\u0440\u043d\u043e", "researcher", "storage")
    decision_id = box.db("pc", "SELECT id FROM decisions WHERE text='\u0414\u0430\u043d\u043d\u044b\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u044e\u0442\u0441\u044f \u0430\u0442\u043e\u043c\u0430\u0440\u043d\u043e'")[0][0]
    checked("pc", "save.py", "--push", "\u0440\u0435\u0448\u0435\u043d\u0438\u0435: \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u0438\u0435")
    checked("cl", "save.py", "--push", "\u0440\u0435\u0448\u0435\u043d\u0438\u0435: \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u044c")
    checked("cl", "ledger.py", "decision", "set", str(decision_id), "accepted", "owner-record", "chats/test/report.md")
    checked("cl", "save.py", "--push", "\u0440\u0435\u0448\u0435\u043d\u0438\u0435: \u043f\u0440\u0438\u043d\u044f\u0442\u0438\u0435")
    checked("pc", "save.py", "--push", "\u0440\u0435\u0448\u0435\u043d\u0438\u0435: \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u044c \u043f\u0440\u0438\u043d\u044f\u0442\u0438\u0435")
    question = "\u0430\u0442\u043e\u043c\u0430\u0440\u043d\u043e\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435 \u0434\u0430\u043d\u043d\u044b\u0445"
    budget = 16000
    rc, packet_text = box.tool("pc", "context.py", "pack", question, "--max-chars", str(budget))
    if rc == 3:
        diagnostic = json.loads(packet_text)
        expect(diagnostic.get("error") == "required_context_exceeds_budget"
               and diagnostic.get("retryArgs") == ["--max-chars", str(diagnostic.get("requiredChars"))]
               and diagnostic["requiredChars"] > budget, "invalid required-context retry: " + packet_text[:800])
        budget = diagnostic["requiredChars"]
        packet_text = checked("pc", "context.py", "pack", question, *diagnostic["retryArgs"])
    else:
        expect(rc == 0, "decisions/context pack: %s %s" % (rc, packet_text[-400:]))
    packet = json.loads(packet_text)
    expect(packet["complete"] and decision_id in [d["id"] for d in packet["required"]["accepted_decisions"]], "decision missing from context")
    expect(len(packet_text.rstrip()) == packet["budget"]["used"] <= budget, "context size not measured exactly")
    events = box.db("pc", "SELECT statusFrom,statusTo FROM decision_events WHERE decisionId=%d" % decision_id)
    expect(set(events) == {("", "proposed"), ("proposed", "accepted")}, "decision history lost: " + str(events))
    doc = box.wt / "projects" / "demo" / "knowledge" / "context-source.md"
    source = box.wt / "projects" / "demo" / "tools" / "context-source.py"
    doc.write_text("# \u0421\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435 \u0434\u0430\u043d\u043d\u044b\u0445\n\u0410\u0442\u043e\u043c\u0430\u0440\u043d\u043e\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e \u043d\u0430 \u0442\u0435\u0441\u0442\u043e\u0432\u043e\u043c \u0438\u0441\u0445\u043e\u0434\u043d\u0438\u043a\u0435.\n", encoding="utf-8")
    original = '"""\u0422\u0435\u0441\u0442\u043e\u0432\u044b\u0439 \u043a\u043e\u043d\u0442\u0440\u0430\u043a\u0442: \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435 \u0434\u0430\u043d\u043d\u044b\u0445."""\n'
    source.write_text(original, encoding="utf-8")
    checked("pc", "context.py", "attest", "projects/demo/knowledge/context-source.md", "--source", "projects/demo/tools/context-source.py", "--actor", "selftest", "--evidence", "\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u044b \u0442\u0435\u0441\u0442\u043e\u0432\u044b\u0435 \u0442\u0435\u043a\u0441\u0442\u044b")
    state = json.loads(checked("pc", "context.py", "freshness", "projects/demo/knowledge/context-source.md"))[0]
    expect(state["status"] == "current", "initial knowledge attestation not recorded")
    source.write_text(original + "# \u043a\u043e\u043d\u0442\u0440\u0430\u043a\u0442 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f\n", encoding="utf-8")
    checked("pc", "catalog.py")
    state = json.loads(checked("pc", "context.py", "freshness", "projects/demo/knowledge/context-source.md"))[0]
    expect(state["status"] == "needs_review", "rebuild incorrectly marked knowledge current")
    source.write_text(original, encoding="utf-8")
    return "two-machine decision and history; full context within budget; source edit requires knowledge review"


def s_context(box: Box) -> str:
    """Above 200k context, suggest /compact once per 50k growth; suggest again after compaction (П30)."""
    tp = box.root / "ctx.jsonl"
    inp = json.dumps({"transcript_path": str(tp), "session_id": "c0ffee00-0000"})
    prompt = [PY, box.clone / "infrastructure" / "admin" / "tools" / "hooks" / "autosave.py", "prompt"]

    def call(k: int, compact: bool = False) -> str:
        with open(tp, "a", encoding="utf-8") as f:
            if compact:
                f.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"id": str(k), "usage": {
                "input_tokens": 5, "cache_read_input_tokens": k * 1000}}}) + "\n")
        return run(prompt, box.clone, CL, inp)[1]
    got = [("/compact" in call(k, c)) for k, c in ((150, False), (210, False), (230, False), (260, False),
                                                    (40, True), (205, False))]
    expect(got == [False, True, False, True, False, True], "context notification: %s" % got)
    return "context above 200k: notify model per 50k growth and again after compaction"


def s_codex(box: Box) -> str:
    """Local Codex deployment, JSON Stop, saving and recovery on another machine."""
    root = box.root / 'pc-codex'
    root.mkdir()
    command = [PY, box.store / 'infrastructure/deploy/tools/init-project.py', '--id', 'codex-demo']
    rc, out = run(legacy_deployment(box.store, '--id', 'codex-demo', '--adapter', 'codex', '--formal-tools', 'off'), root)
    expect(rc == 0, 'Codex init: ' + out[-600:])
    wt = root / box.wt.name
    expect((root / 'AGENTS.md').is_file() and (wt / 'projects/codex-demo/AI.md').is_file(), 'Codex maps missing')
    expect(not (root / '.claude').exists(), 'Codex installed the Claude adapter')
    rc, out = run(command, root)
    cfg = json.loads((root / 'local/paths.json').read_text(encoding='utf-8'))
    expect(rc == 0 and cfg['aiAdapter'] == 'codex' and cfg['formalVerification'] == 'off'
           and not (root / '.claude').exists() and not (root / 'local/formal-verification').exists(),
           'deploy without an adapter changed the stored Codex setup: ' + out[-500:])
    expect(git(box.bare, 'rev-parse', 'projects/codex-demo'), 'Codex branch not delivered')
    report = wt / 'projects/codex-demo/chats/test/report.md'
    report.parent.mkdir(parents=True)
    report.write_text('# \u0420\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\n\n\u041f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e \u0432 \u043f\u0435\u0441\u043e\u0447\u043d\u0438\u0446\u0435; \u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0438\u0439 \u0448\u0430\u0433 — \u0432\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435.\n', encoding='utf-8')
    journal = wt / 'projects/codex-demo'
    knowledge = journal / 'knowledge'
    (knowledge / 'restore-contract.md').write_text('# Restore contract\n\nClaim: positive-limit.\n', encoding='utf-8')
    formal = knowledge / 'formal'
    formal.mkdir()
    (formal / 'limit.smt2').write_text('(declare-const n Int)\n(assert (> n 0))\n(assert (>= n 1))\n',
                                      encoding='utf-8')
    (formal / 'claims.json').write_text(json.dumps({'version': 1, 'claims': [
        {'id': 'positive-limit', 'knowledge': 'knowledge/restore-contract.md', 'model': 'limit.smt2'}]}),
        encoding='utf-8')
    rc, out = run([PY, wt / 'infrastructure/admin/tools/ledger.py', 'decision', 'propose',
                   '-', 'Restore the authored knowledge', 'selftest', 'storage'], wt)
    expect(rc == 0, 'Codex create decision: ' + out[-500:])
    rc, out = run([PY, wt / 'infrastructure/deploy/tools/formal-verify.py'], wt)
    expect(rc == 0 and json.loads(out)['status'] == 'disabled', 'Formal off ineffective: ' + out[-500:])
    payload = json.dumps({'hook_event_name': 'Stop', 'session_id': 'codex-test', 'turn_id': 't1', 'last_assistant_message': 'ready'})
    rc, out = run([PY, wt / 'infrastructure/deploy/tools/hooks/codex_autosave.py', '--push'], wt, PC, payload)
    expect(rc == 0 and json.loads(out) == {}, 'Codex Stop: ' + out[-600:])
    other = box.root / 'pc-codex-restore'
    other.mkdir()
    other_store = box.root / 'store-codex-restore'
    git(box.root, 'clone', '-q', str(box.bare), str(other_store))
    rc, out = run([PY, other_store / 'infrastructure/deploy/tools/init-project.py', '--id', 'codex-demo'], other)
    expect(rc == 0, 'Codex restore: ' + out[-600:])
    restored = other / box.wt.name
    expect((restored / 'projects/codex-demo/chats/test/report.md').read_bytes() == report.read_bytes(), 'Codex report lost')
    expect(len(list((restored / 'projects/codex-demo/sessions').rglob('*.md'))) == 1, 'reply marker lost')
    expect((other / 'AGENTS.md').is_file() and not (other / '.claude').exists(), 'Codex adapter not restored')
    expect(not (other / 'local/formal-verification').exists(), 'Unattended restore installed Z3')
    for path in ('knowledge/restore-contract.md', 'knowledge/formal/claims.json', 'knowledge/formal/limit.smt2'):
        expect((restored / 'projects/codex-demo' / path).read_bytes() == (journal / path).read_bytes(),
               'Restored knowledge differs: ' + path)
    db = other / 'local/index/index.db'
    expect(db.is_file(), 'Codex database not restored')
    with closing(sqlite3.connect(db)) as con:
        got = con.execute('SELECT d.status,e.statusTo FROM decisions d JOIN decision_events e ON d.id=e.decisionId '
                          'WHERE d.text=?', ('Restore the authored knowledge',)).fetchall()
        expect(got == [('proposed', 'proposed')], 'Codex decision or its event not restored: ' + str(got))
        expect(con.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'Restored SQLite integrity check failed')
    # The second machine deliberately has no project or host solver. Isolate its
    # discovery from the workstation that runs the release qualification.
    fresh_machine = dict(PC, AI_TOOL_RUNTIME_CONFIG='off', AGPK_HOST_STATE=str(other / 'host'))
    rc, out = run([PY, restored / 'infrastructure/deploy/tools/formal-verify.py', '--commit', 'HEAD'],
                  restored, fresh_machine)
    expect(rc == 0 and json.loads(out)['status'] == 'unavailable',
           'Other machine should use auto with an unavailable solver: ' + out[-500:])
    return 'Codex restored on a fresh machine with exact knowledge, decision history and formal declarations'


def s_capabilities(box: Box) -> str:
    """Mail crosses boundaries only in packets; export and comparisons work through the CLI."""
    peer = box.root / 'peer'
    peer.mkdir()
    rc, out = run(legacy_deployment(box.store, '--id', 'peer', '--adapter', 'codex'), peer)
    expect(rc == 0, 'init peer: ' + out[-200:])
    peer_wt = peer / 'wt-ai-project-meta'
    def peer_tool(*args):
        return run([PY, peer_wt / 'infrastructure/admin/tools' / args[0], *args[1:]], peer)
    body = box.pc / 'local/mail-body.txt'
    body.write_text('Synthetic offline task; no live project messages.', encoding='utf-8')
    rc, out = box.tool('pc', 'mailbox.py', 'send', '--from', 'cap-test', '--to', 'peer/worker', '--kind', 'task',
                       '--subject', 'selftest', '--body-file', body)
    expect(rc == 0, 'mail send: ' + out[-200:])
    task_id = json.loads(out)['id']
    package = box.pc / 'local/mail-package.json'
    rc, out = box.tool('pc', 'mailbox.py', 'export', '--to', 'peer', '--output', package)
    expect(rc == 0, 'mail export: ' + out[-200:])
    delivery = peer / 'local/package.json'
    shutil.copyfile(package, delivery)
    for count in (1, 0):
        rc, out = peer_tool('mailbox.py', 'import', '--input', delivery)
        expect(rc == 0 and json.loads(out)['imported'] == count, 'mail import/dedup: ' + out[-200:])
    response = peer / 'local/body.txt'
    response.write_text('Synthetic result', encoding='utf-8')
    rc, out = peer_tool('mailbox.py', 'reply', task_id, '--chat', 'worker', '--kind', 'result', '--body-file', response)
    expect(rc == 0, 'mail reply: ' + out[-200:])
    answer = peer / 'local/answer.json'
    rc, out = peer_tool('mailbox.py', 'export', '--to', 'demo', '--output', answer)
    expect(rc == 0, 'mail answer export: ' + out[-200:])
    incoming = box.pc / 'local/answer.json'
    shutil.copyfile(answer, incoming)
    rc, out = box.tool('pc', 'mailbox.py', 'import', '--input', incoming)
    expect(rc == 0 and json.loads(out)['imported'] == 2, 'mail answer import: ' + out[-200:])
    rc, out = box.tool('pc', 'mailbox.py', 'inbox', '--chat', 'cap-test')
    expect(rc == 0 and {m['kind'] for m in json.loads(out)} == {'delivery', 'result'}, 'mail inbox: ' + out[-200:])
    rc, out = box.tool('pc', 'save.py', 'selftest: cross-project mail', '--push')
    expect(rc == 0, 'mail persistence: ' + out[-200:])
    rc, out = box.tool('cl', 'save.py', '--pull')
    expect(rc == 0, 'mail restore: ' + out[-200:])
    rc, out = box.tool('cl', 'mailbox.py', 'inbox', '--chat', 'cap-test')
    expect(rc == 0 and len(json.loads(out)) == 2, 'mail missing on second machine: ' + out[-200:])
    # Closed synthetic Codex turn. Mirrors must not double the expense.
    session = box.pc / 'local/codex-fixture.jsonl'
    usage = {'input_tokens': 100, 'cached_input_tokens': 0, 'output_tokens': 20, 'total_tokens': 120}
    records = [
        {'type': 'session_meta', 'payload': {'id': 'selftest-codex', 'cli_version': 'fixture'}},
        {'type': 'turn_context', 'payload': {'turn_id': 't', 'model': 'fixture-model', 'effort': 'high'}},
        {'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': 't'}},
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'fixture'}]}},
        {'type': 'token_usage_record', 'payload': {'thread_id': 'selftest-codex', 'turn_id': 't', 'response_id': 'r', 'usage': usage}},
        {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage': usage}}},
        {'type': 'event_msg', 'payload': {'type': 'task_complete', 'turn_id': 't'}},
    ]
    session.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')
    metrics = box.pc / 'local/fixture-metrics.json'
    rc, out = box.tool('pc', 'codex_sessions.py', 'metrics', '--session', session, '--output', metrics)
    expect(rc == 0, 'Codex metrics CLI: ' + out[-200:])
    observed = json.loads(metrics.read_text())
    expect(observed['complete'] is True and observed['usage']['total_tokens'] == 120, 'Codex mirrors counted twice or metrics incomplete')
    expect(observed['provider'] == 'codex' and observed['source']['cliVersion'] == 'fixture'
           and observed['usage']['cached_input_tokens'] == 0, 'Uncontrolled benchmark environment or cache')
    export = box.pc / 'local/fixture-conversation.md'
    rc, out = box.tool('pc', 'codex_sessions.py', 'export', '--session', session, '--output', export)
    expect(rc == 0 and 'fixture' in export.read_text(encoding='utf-8'), 'Codex export CLI: ' + out[-200:])
    from context_benchmark import inventory_digest, run_identity
    def artifact(name, value):
        path = box.pc / 'local' / name
        path.write_text(json.dumps(value), encoding='utf-8')
        return path
    def inventory_item(identifier, path):
        return {'id': identifier, 'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    task = artifact('benchmark-task.json', {'task': 'same-fixture', 'request': 'Export the closed synthetic turn and count mirrored usage once.'})
    condition = artifact('benchmark-condition.json', {'provider': 'codex', 'client': 'fixture', 'cachePolicy': 'fresh-session'})
    criteria = artifact('benchmark-criteria.json', {'checks': ['exported-fixture', 'unique-response-usage'], 'expectedTotalTokens': 120})
    task_files = [inventory_item('task', task)]
    dataset = inventory_digest([{'id': item['id'], 'sha256': item['sha256']} for item in task_files])
    manifest = {'version': 2, 'task': 'same-fixture', 'datasetSha256': dataset,
                'taskFiles': task_files, 'conditionFiles': [inventory_item('condition', condition), inventory_item('rollout', session)],
                'resultFiles': [inventory_item('conversation', export)], 'criteriaFile': criteria.name,
                'usagePolicy': {'provider': 'codex', 'environment': 'fixture', 'cachePolicy': 'fresh-session'},
                'models': ['fixture-model'], 'efforts': ['high'],
                'qualityPassed': True, 'qualityEvidence': 'synthetic fixture only', 'coverageComplete': True,
                'elapsedSeconds': 1, 'sessions': [{'role': 'root', 'metrics': metrics.name}], 'contextFiles': []}
    baseline, candidate = box.pc / 'local/baseline.json', box.pc / 'local/candidate.json'
    for path in (baseline, candidate):
        quality_name = path.stem + '-quality.json'
        run_doc = {**manifest, 'qualityFile': quality_name}
        path.write_text(json.dumps(run_doc), encoding='utf-8')
        artifact(quality_name, {'version': 1, 'task': manifest['task'], 'datasetSha256': dataset,
                               'criteriaSha256': hashlib.sha256(criteria.read_bytes()).hexdigest(),
                               'checker': 'selftest-capabilities', 'runSha256': run_identity(path, run_doc),
                               'checks': [{'id': 'exported-fixture', 'passed': True, 'evidence': 'CLI export contains the synthetic fixture message.'},
                                          {'id': 'unique-response-usage', 'passed': True, 'evidence': 'Complete CLI metrics count 120 tokens with zero cached input.'}]})
    comparison = box.pc / 'local/comparison.json'
    rc, out = box.tool('pc', 'context_benchmark.py', 'compare', baseline, candidate, '--output', comparison)
    result = json.loads(comparison.read_text()) if rc == 0 else {}
    expect(rc == 0 and result.get('comparable') is True and result.get('tokenSavingsPercent') == 0, 'benchmark CLI: ' + out[-200:])
    legacy = artifact('legacy-benchmark.json', {key: value for key, value in manifest.items() if key != 'version'})
    legacy_comparison = box.pc / 'local/legacy-comparison.json'
    rc, out = box.tool('pc', 'context_benchmark.py', 'compare', baseline, legacy, '--output', legacy_comparison)
    result = json.loads(legacy_comparison.read_text()) if rc == 0 else {}
    expect(rc == 0 and result.get('comparable') is False and result.get('tokenSavingsPercent') is None,
           'Legacy benchmark established unsupported savings: ' + out[-200:])
    # No speech engine needed in CI: validate a finite job without running it.
    spec = box.pc / 'local/media-spec.json'
    spec.write_text(json.dumps({'kind': 'sample', 'source': 'fixture-stream', 'seconds': 2}), encoding='utf-8')
    rc, out = box.tool('pc', 'media.py', 'create', '--spec', spec)
    expect(rc == 0 and json.loads(out)['status'] == 'pending', 'media job CLI: ' + out[-200:])
    expect(not (box.wt / 'projects/peer').exists() and not (peer_wt / 'projects/demo').exists(), 'mail copied foreign journal')
    return 'cross-project mail: file, reply, dedup and two machines; Codex export/usage, benchmark and media CLI'


def s_extensions(box: Box) -> str:
    """Subject work saves its own extension but cannot edit the common source."""
    env = dict(PC, AI_ARCHITECTURE_TASK="")
    def call(name, *args):
        kind = "deploy" if name == "save.py" else "admin"
        return run([PY, box.wt / "infrastructure" / kind / "tools" / name, *args], box.pc, env)
    rc, out = call("extensions.py", "scaffold", "local-knowledge", "--kind", "knowledge-source")
    expect(rc == 0, "extension scaffold: " + out[-300:])
    source = box.wt / "projects/demo/extensions/local-knowledge/knowledge.md"
    source.write_text("# Extension fixture\n\nApproved knowledge.\n", encoding="utf-8")
    rc, out = call("extensions.py", "enable", "local-knowledge")
    expect(rc == 0, "extension enable: " + out[-300:])
    rc, out = call("catalog.py")
    expect(rc == 0, "active knowledge catalog: " + out[-300:])
    with closing(sqlite3.connect(box.pc / "local/index/search.db")) as con:
        expect(con.execute("SELECT COUNT(*) FROM pages WHERE path LIKE '%/extensions/local-knowledge/%'").fetchone()[0] == 1, "extension absent from search")
    source.write_text("# Changed fixture\n\nChanged knowledge.\n", encoding="utf-8")
    rc, out = call("catalog.py")
    expect(rc != 0 and "enable again" in out, "changed extension accepted: " + out[-300:])
    rc, out = call("extensions.py", "enable", "local-knowledge")
    expect(rc == 0, "extension re-enable: " + out[-300:])
    rc, out = call("save.py", "selftest: subject extension", "--push")
    expect(rc == 0, "subject save without architecture scope: " + out[-500:])
    shared = box.wt / "AI.md"
    original = shared.read_bytes()
    try:
        shared.write_bytes(original + b"\nSubject must not edit this.\n")
        rc, out = call("save.py", "selftest: forbidden common edit")
        expect(rc != 0 and "\u043f\u0440\u044f\u043c" in out, "subject common write allowed: " + out[-300:])
    finally:
        shared.write_bytes(original)
    rc, out = call("extensions.py", "disable", "local-knowledge")
    expect(rc == 0, "extension disable: " + out[-300:])
    rc, out = call("catalog.py")
    expect(rc == 0, "inactive knowledge catalog: " + out[-300:])
    with closing(sqlite3.connect(box.pc / "local/index/search.db")) as con:
        expect(con.execute("SELECT COUNT(*) FROM pages WHERE path LIKE '%/extensions/local-knowledge/%'").fetchone()[0] == 0, "inactive extension indexed")
    return "subject chat: extension, hash, search and saving; direct shared-toolkit edit rejected"


SCENARIOS = ((s_pc, True), (s_layout, True), (s_help, False), (s_cloud, True), (s_search, False), (s_rows, False), (s_mail, False), (s_decision_context, False),
             (s_stop, False), (s_prompt, False), (s_resume, False), (s_conflict, False), (s_budget, False),
             (s_journal, False), (s_offline, False), (s_knowledge, False), (s_context, False), (s_guard, False), (s_lock, False), (s_new_cloud, False), (s_codex, False), (s_capabilities, False), (s_extensions, False),
             (s_bootstrap_delivery, False), (s_bootstrap_local_state, False), (s_bootstrap_cloud_storage, False))


def unlock(func, path, _exc):
    """Windows: make read-only Git objects writable before removal."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def cloud_link(root, clone):
    """POSIX cloud uses a symlink; the Windows fixture uses an equivalent junction without administrator privileges."""
    if os.name == "nt":
        link = root / "wt-ai-project-meta"
        # Paths come from our temporary fixture. Native PowerShell creates only this junction.
        q = lambda p: "'" + str(p).replace("'", "''") + "'"
        rc, out = run(["powershell", "-NoProfile", "-Command", "New-Item -ItemType Junction -Path %s -Target %s | Out-Null" % (q(link), q(clone))], root)
        expect(rc == 0, "cloud sandbox junction: " + out[-150:])


def main() -> int:
    if {"-h", "--help"} & set(sys.argv[1:]):
        print(__doc__)
        return 0
    bad = [a for a in sys.argv[1:] if a != "--keep"]
    if bad:
        print("unknown option %s; nothing done; help: selftest.py --help" % " ".join(bad))
        return 2
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    box = Box(Path(tempfile.mkdtemp(prefix="selftest-")))
    t0, failed = time.time(), 0
    try:
        future_main(box)
        for fn, vital in SCENARIOS:
            try:
                print("ok    %s" % fn(box))
            except (Fail, subprocess.TimeoutExpired, OSError, ValueError, sqlite3.Error) as e:
                failed += 1
                print("FAIL  %s: %s" % (fn.__name__[2:], e))
                if vital:
                    print("      remaining checks require this machine")
                    break
    except Fail as e:
        failed += 1
        print("FAIL  prospective main: %s" % e)
    finally:
        if "--keep" in sys.argv:
            print("sandbox: %s" % box.root)
        else:
            shutil.rmtree(box.root, onerror=unlock)
    print("%s: failures %d, %.0f s" % ("FAIL" if failed else "ok", failed, time.time() - t0))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

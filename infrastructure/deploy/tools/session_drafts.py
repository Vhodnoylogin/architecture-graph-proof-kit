"""Keep a session's working copies as its draft, separately from accepted Git/Dolt history."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import time

import cycle_supervisor as supervisor
from experimental_checkpoint_lfs import _bounded_git
from product_test_run import _filesystem_path
from save_lock import SaveLock
from durable_file import durable_bytes, durable_directory, flush_directory


MAX_PATHS = 256
MAX_BLOB = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
STOP_SECONDS = 6
ERRORS = (ValueError, OSError, RuntimeError, subprocess.SubprocessError)


def _where(repo, project, session):
    if not isinstance(session, str) or not session or len(session) > 256:
        raise ValueError("A hook session is required")
    if not isinstance(project, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,95}", project):
        raise ValueError("Invalid project")
    source = supervisor._path(repo)
    token = hashlib.sha256((source + "\n" + project + "\n" + session).encode()).hexdigest()
    folder = supervisor.host_state() / "session-drafts" / token
    if folder.resolve() != folder:
        raise ValueError("The session draft directory is redirected")
    return folder


def _scope(repo, project, session, route):
    if route is None:
        return None
    if (route.get("source") != supervisor._path(repo) or route.get("session") != session
            or route.get("project") != project):
        raise ValueError("The draft route belongs to another session or project")
    if not all(isinstance(route.get(key), str) and route[key]
               for key in ('journal', 'checkout', 'product', 'sourceCheckout')):
        raise ValueError('Invalid private workspace identity')
    from experimental_session_router import _route_path, workspace_token
    source, token, _ = _route_path(repo, project, session)
    product_token = workspace_token(source, project, session, route["product"], route["sourceCheckout"])
    root = Path(route["journal"]).parent
    area = source.parent / "agpk-session-workspaces"
    if (root not in (area / token, area / product_token) or root.resolve() != root
            or any(path.resolve() != path for path in (root / "journal", root / "product"))
            or route["journal"] != supervisor._path(root / "journal")
            or route["checkout"] != supervisor._path(root / "product")):
        raise ValueError("The draft route does not identify this private workspace")
    return {"journal": route["journal"], "product": route["checkout"]}


def route_for_stop(repo, project, session):
    """Read the saved host binding for capture, without requiring edit admission."""
    from experimental_session_router import _route_path

    _, token, marker = _route_path(repo, project, session)
    lock = marker.with_suffix('.lock')
    if not marker.exists() and not marker.is_symlink() and lock.exists():
        # A crash before the first selection can leave a compatibility marker.
        # Only SaveLock may reclaim it. Recheck the binding under the OS lock.
        if lock.resolve() != lock or lock.is_symlink():
            raise ValueError("The selection lock is indirect")
        selection = SaveLock(lock, report=False)
        selection.WAIT_SEC = 1
        try:
            with selection:
                return _draft_selection(repo, project, session, marker, token)
        except SystemExit as error:
            raise ValueError("The first workspace selection is still in progress") from error
    return _draft_selection(repo, project, session, marker, token)


def _draft_selection(repo, project, session, marker, token):
    from experimental_session_router import _read_record

    if not marker.exists() and not marker.is_symlink():
        retained = marker.parent / token
        state = _control(_where(repo, project, session))
        if retained.exists() or retained.is_symlink() or (state and state.get('scope')):
            raise ValueError('Private selection is unavailable. Recover the original binding before continuing.')
        return None
    route = _read_record(marker)
    if type(route.get('version')) is not int or route['version'] != 1:
        raise ValueError('Invalid saved draft route version')
    _scope(repo, project, session, route)
    return route


def recover_selection(repo, project, session, product, checkout):
    """Rebind a paused session to its retained selection without admitting work."""
    from experimental_session_router import _read_record, _route_path, workspace_token

    if not isinstance(product, str) or not isinstance(checkout, str) or not Path(checkout).is_absolute():
        raise ValueError("Select a retained product ID and its exact absolute source checkout")
    source, token, marker = _route_path(repo, project, session)
    retained = marker.parent / token / (workspace_token(source, project, session, product, checkout) + ".json")
    if marker.parent.resolve() != marker.parent or not retained.is_file():
        raise ValueError("No retained selection for this session and checkout")
    selection_lock = SaveLock(marker.with_suffix(".lock"), report=False)
    selection_lock.WAIT_SEC = 1
    folder = _where(repo, project, session)
    with selection_lock, _lock(folder):
        state = _control(folder)
        if not state or state["phase"] != "paused" or marker.exists() or marker.is_symlink():
            raise ValueError("Restore only a missing selection of a paused session")
        route = _read_record(retained)
        scope = _scope(repo, project, session, route)
        if (type(route.get('version')) is not int or route['version'] != 1 or route["product"] != product
                or supervisor._path(route["sourceCheckout"]) != supervisor._path(checkout)
                or state["scope"] not in (None, scope)):
            raise ValueError("The retained selection differs from the paused scope")
        deadline = time.monotonic() + STOP_SECONDS
        for path in scope.values():
            _status(Path(path), deadline)
        if _read_record(retained) != route or marker.exists() or marker.is_symlink():
            raise ValueError("The selection changed during recovery")
        _write(marker, route)
    return {"phase":"paused", "selection":"recovered", "product":product, "admission":False}


def context_route(repo, project, session):
    """Read only the graph for this selection. Never use the fallback for execution."""
    from experimental_session_router import _read_record, _route_path, resolve_binding, workspace_token

    source, token, marker = _route_path(repo, project, session)
    retained = marker.parent / token
    route = route_for_stop(repo, project, session)
    if route is None:
        if resolve_binding(repo, project, session) is not None:
            raise ValueError("The selected product changed during graph lookup")
        return None
    # Older single-product copies use a session directory whose name does not
    # identify the product. Compare the independently retained selection when present.
    if retained.exists() or retained.is_symlink():
        key = workspace_token(source, project, session, route["product"], route["sourceCheckout"])
        if _read_record(retained / (key + ".json")) != route:
            raise ValueError("The selected product differs from the retained binding")
        ready = Path(route["journal"]).parent / "ready.json"
        if not ready.exists() and not ready.is_symlink():
            return route
    checked = resolve_binding(repo, project, session)
    if checked != route:
        raise ValueError("The selected product changed during graph lookup")
    return checked


def _read(path):
    if not path.is_file() or path.resolve() != path or path.stat().st_size > 1024 * 1024:
        raise ValueError("Draft metadata is unavailable or indirect")
    return json.loads(path.read_bytes())


def _write(path, value):
    durable_bytes(_filesystem_path(path), (json.dumps(value, sort_keys=True, ensure_ascii=True) + "\n").encode())


def _control(folder):
    path = folder / "state.json"
    if not path.exists() and not path.is_symlink():
        return None
    state = _read(path)
    if (not isinstance(state, dict) or state.get("phase") not in ("paused", "resumed")
            or not re.fullmatch(r"[0-9a-f]{32}", state.get("checkpoint", ""))):
        raise ValueError("Invalid draft control record")
    return state


def _lock(folder):
    durable_directory(_filesystem_path(folder))
    lock = SaveLock(_filesystem_path(folder / "control.lock"), report=False)
    lock.WAIT_SEC = 1
    return lock


def _git(repo, deadline, *args, limit=256*1024):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("Draft scan time limit reached")
    from experimental_checkpoint_lfs import _migration
    return _bounded_git(repo, *args, maximum=limit, timeout=remaining if _migration.get() else min(remaining,4))


def _status(repo, deadline):
    if repo.resolve() != repo or not repo.is_dir():
        raise ValueError("The original private checkout is unavailable")
    top = os.fsdecode(_git(repo, deadline, "rev-parse", "--show-toplevel").strip())
    if Path(top).resolve() != repo:
        raise ValueError("The original directory is no longer the root of its checkout")
    head = _git(repo, deadline, "rev-parse", "--verify", "HEAD").strip().decode("ascii")
    data = _git(repo, deadline, "--no-optional-locks", "-c", "core.fsmonitor=false",
                "status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=all",
                "--ignore-submodules=none")
    changed = []
    for line in data.split(b"\0"):
        if not line:
            continue
        if len(line) < 4 or line[2:3] != b" ":
            raise ValueError("Unsupported Git status record")
        name = os.fsdecode(line[3:])
        if any(part in ("", ".", "..", ".git") for part in name.replace("\\", "/").split("/")):
            raise ValueError("Unexpected path in the draft status")
        changed.append({"path":name, "xy":line[:2].decode("ascii")})
    from experimental_checkpoint_lfs import _migration
    if _migration.get() and any(r['xy'] in (' M','MM','AM') for r in changed):
        # A pointer-sized index entry may report M solely from a size mismatch.
        # Compare normalized content against the index, retaining staged changes.
        delta = _git(repo,deadline,'--no-optional-locks','diff','--no-ext-diff',
                     '--no-textconv','--no-renames','--name-only','-z','--ignore-submodules=none')
        paths = set(map(os.fsdecode,delta.split(bytes([0]))))
        for row in changed:
            if row['xy'] in (' M','MM','AM') and row['path'] not in paths:
                row['xy'] = row['xy'][0]+' '
        changed = [r for r in changed if r['xy']!='  ']
    return head, changed


def _blob(folder, raw, budget):
    if len(raw) > MAX_BLOB or budget[0] + len(raw) > MAX_TOTAL:
        raise ValueError("Pending content exceeds the stop checkpoint byte limit")
    digest = hashlib.sha256(raw).hexdigest()
    if folder is None:
        budget[0] += len(raw)
        return {"sha256":digest, "bytes":len(raw)}
    target = _filesystem_path(folder / "blobs" / digest)
    if target.resolve() != target:
        raise ValueError("Draft blob destination is redirected")
    if not target.exists():
        durable_bytes(target,raw)
    elif target.stat().st_size != len(raw) or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise ValueError("The stored draft blob has changed")
    budget[0] += len(raw)
    return {"sha256":digest, "bytes":len(raw)}


def _working(repo, name, folder, budget):
    path = _filesystem_path(repo / name)
    if path.parent.resolve() != path.parent:
        raise ValueError("Pending path crosses a link")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"kind":"missing"}
    if stat.S_ISLNK(info.st_mode):
        return {"kind":"symlink","target":os.readlink(path)}
    if not stat.S_ISREG(info.st_mode) or path.resolve() != path:
        raise ValueError("Pending content is not a direct regular file")
    if info.st_size > min(MAX_BLOB, MAX_TOTAL-budget[0]):
        raise ValueError("Pending content exceeds the stop checkpoint byte limit")
    with path.open("rb") as source:
        actual = os.fstat(source.fileno())
        if not os.path.samestat(actual, info):
            raise ValueError("Pending content changed during open")
        raw = source.read(MAX_BLOB+1)
        final = os.fstat(source.fileno())
    after = path.lstat()
    if (not os.path.samestat(final, after) or info.st_size != len(raw)
            or (info.st_mtime_ns, info.st_mode) != (after.st_mtime_ns, after.st_mode)):
        raise ValueError("Pending content changed during capture")
    identity = (_blob(folder, raw, budget) if folder is not None
                else {"sha256":hashlib.sha256(raw).hexdigest(), "bytes":len(raw)})
    return {"kind":"file", "mode":stat.S_IMODE(info.st_mode), **identity}


def _snapshot(repo, folder, deadline, budget):
    head, changes = _status(repo, deadline)
    if len(changes) > MAX_PATHS:
        raise ValueError("Pending path count exceeds the stop checkpoint limit")
    names = [entry["path"] for entry in changes]
    def index():
        if not names:
            return b""
        return _git(repo, deadline, "ls-files", "--stage", "-z", "--", *names)
    staged = index()
    entries = {name: [] for name in names}
    for line in staged.split(b"\0"):
        if line:
            hdr, name = line.split(b"\t", 1)
            mode, oid, stage = hdr.decode("ascii").split()
            if mode not in ("100644","100755","120000"):
                raise ValueError("Pending Git submodule or special index entry remains in the working copy")
            raw = _git(repo, deadline, "cat-file", "blob", oid, limit=min(MAX_BLOB,MAX_TOTAL-budget[0]))
            entries[os.fsdecode(name)].append({"mode":mode, "oid":oid, "stage":int(stage),
                                                **_blob(folder,raw,budget)})
    for change in changes:
        if time.monotonic() >= deadline:
            raise ValueError("Draft scan time limit reached")
        name = change["path"]
        change.update(index=entries[name], working=_working(repo, name, folder, budget))
    head_after, changes_after = _status(repo, deadline)
    if (head != head_after or staged != index()
            or [(e['path'],e['xy']) for e in changes] != [(e['path'],e['xy']) for e in changes_after]):
        raise ValueError("Git status changed during checkpoint")
    # XY can stay MM while bytes change. A second content comparison also covers
    # same-size rewrites, deleted paths, symlinks and untracked files.
    for change in changes:
        if time.monotonic() >= deadline:
            raise ValueError("Draft verification time limit reached")
        if change["working"] != _working(repo, change["path"], None, [0]):
            raise ValueError("Pending content changed during checkpoint")
    return {"head":head, "changes":changes}


def _checkpoint(folder, scope, deadline):
    if scope is None:
        return {"status":"no-private-route", "repositories":{}}
    budget = [0]
    result = {}
    for role, path in scope.items():
        try:
            result[role] = {"status":"captured", **_snapshot(Path(path), folder, deadline, budget)}
        except ERRORS as exc:
            result[role] = {"status":"incomplete", "reason":str(exc)}
    return {"status":"captured" if all(v["status"]=="captured" for v in result.values()) else "incomplete",
            "bytesRead":budget[0], "repositories":result}


def request_stop(repo, project, session):
    """Record the explicit pause without inspecting any checkout, route or database."""
    folder = _where(repo, project, session)
    with _lock(folder):
        previous = _control(folder)
        if previous and previous["phase"] == "paused":
            return previous
        state = {"version":1, "phase":"paused", "checkpoint":secrets.token_hex(16), "scope":None}
        _write(folder / "state.json", state)
        return state


def is_paused(repo, project, session):
    state = _control(_where(repo, project, session))
    return bool(state and state["phase"] == "paused")


def stop(repo, project, session, route):
    """Publish pause first, then capture pending Git inputs without editing either checkout."""
    state = request_stop(repo, project, session)
    key = state["checkpoint"]
    folder = _where(repo, project, session)
    scope = _scope(repo, project, session, route)
    result_file = folder / "checkpoints" / (key+".json")
    with _lock(folder):
        if _control(folder) != state:
            return {"phase":"superseded", "checkpoint":key}
        if state["scope"] not in (None, scope):
            raise ValueError("The preserved draft belongs to a different workspace")
        if scope is None:
            if not result_file.exists():
                _write(result_file, _checkpoint(folder, None, time.monotonic()))
            return {"phase":"paused", "checkpoint":key, "snapshot":_read(result_file)["status"]}
        state = {**state, "scope":scope}
        _write(folder / "state.json", state)
    if result_file.is_file() and _read(result_file)["status"] == "captured":
        return {"phase":"paused", "checkpoint":key, "snapshot":"captured"}
    result = _checkpoint(folder,scope,time.monotonic()+STOP_SECONDS)
    with _lock(folder):
        if _control(folder) != state:
            return {"phase":"superseded", "checkpoint":key}
        if result_file.exists():
            previous = _read(result_file)
            if previous["status"] == "captured":
                return {"phase":"paused", "checkpoint":key, "snapshot":"captured"}
            if result["status"] == "incomplete":
                # Retain recoverable material from earlier attempts, without representing
                # independently timed partial scans as a complete checkpoint.
                for role, record in previous["repositories"].items():
                    if record["status"] == "captured" and result["repositories"][role]["status"] != "captured":
                        result["repositories"][role] = record
        _write(result_file,result)
    return {"phase":"paused", "checkpoint":key, "snapshot":_read(result_file)["status"]}


def resume_status(repo, project, session, route):
    """Report the durable intent and current live work. No session checkout is reconstructed."""
    folder = _where(repo, project, session)
    state = _control(folder)
    scope = _scope(repo, project, session, route)
    result = {"phase":state["phase"] if state else "active","scope":scope,"repositories":{}}
    if state:
        if state["phase"] == "paused" and state["scope"] and scope and state["scope"] != scope:
            raise ValueError("The preserved draft belongs to a different workspace")
        key = state["checkpoint"]
        saved = folder / "checkpoints" / (key+".json")
        result.update(checkpoint=key, snapshot=_read(saved)["status"] if saved.exists() else "interrupted",
                      checkpointFile=str(saved) if saved.exists() else None)
        if not scope and state["scope"]:
            result["savedScope"] = state["scope"]
            result["repositories"] = {role:{"status":"unavailable","reason":"The private route is unavailable"}
                                      for role in state["scope"]}
    if not scope:
        return result
    deadline = time.monotonic()+STOP_SECONDS
    for role, name in scope.items():
        try:
            head, changes = _status(Path(name),deadline)
            result["repositories"][role] = {"status":"pending" if changes else "clean","head":head,
                                             "paths":changes[:MAX_PATHS],"total":len(changes)}
        except ERRORS as exc:
            result["repositories"][role] = {"status":"unavailable","reason":str(exc)}
    return result


def resume(repo, project, session, route):
    """Reopen surviving private worktrees in place without staging or overwriting any path."""
    report = resume_status(repo, project, session, route)
    if any(r["status"]=="unavailable" for r in report["repositories"].values()):
        return {**report, "resumed":False}
    if report["phase"] == "paused":
        folder = _where(repo, project, session)
        with _lock(folder):
            state = _control(folder)
            if state["checkpoint"] != report["checkpoint"]:
                raise ValueError("The paused checkpoint changed during resume")
            if state["scope"] and state["scope"] != report["scope"]:
                return {**report, "resumed":False}
            _write(folder/"state.json", {**state, "phase":"resumed"})
        report["phase"] = "resumed"
    return {**report,"resumed":True}


def restore(repo, project, session, route):
    """Extract verified bytes to a new private recovery directory, never over a worktree."""
    scope = _scope(repo, project, session, route)
    folder = _where(repo, project, session)
    state = _control(folder)
    if not state or not state["scope"] or (scope is not None and scope != state["scope"]):
        raise ValueError("A checkpoint owned by this session and its original scope is required")
    saved = _read(folder / "checkpoints" / (state["checkpoint"]+".json"))
    dest = folder / "recoveries" / secrets.token_hex(16)
    if dest.resolve() != dest:
        raise ValueError("The recovery directory is redirected")
    if dest.exists():
        raise ValueError("The recovery directory already exists")
    durable_directory(_filesystem_path(dest.parent))
    _filesystem_path(dest).mkdir(exist_ok=False)
    flush_directory(_filesystem_path(dest.parent))
    restored = []
    for role, record in saved["repositories"].items():
        if role not in ("journal","product") or record["status"] != "captured":
            continue
        for change in record["changes"]:
            name = change["path"]
            parts = name.replace("\\", "/").split("/")
            if any(p in ("", ".", "..", ".git") or ":" in p for p in parts):
                raise ValueError("Invalid saved path")
            work = change["working"]
            sources = [("index-"+str(row["stage"]), row) for row in change["index"]]
            if work["kind"] == "file":
                sources.append(("working",work))
            for layer, row in sources:
                key = row["sha256"]
                if not re.fullmatch(r"[0-9a-f]{64}", key):
                    raise ValueError("Invalid saved content identity")
                blob = _filesystem_path(folder/"blobs"/key)
                if blob.resolve() != blob or blob.stat().st_size != row["bytes"] or row["bytes"] > MAX_BLOB:
                    raise ValueError("The saved content is unavailable or redirected")
                data = blob.read_bytes()
                if hashlib.sha256(data).hexdigest() != key:
                    raise ValueError("Saved content failed its digest check")
                target = _filesystem_path(dest / role / layer / name)
                if target.resolve() != target or not target.is_relative_to(_filesystem_path(dest)):
                    raise ValueError("Recovery destination is redirected")
                if target.exists():
                    raise ValueError("Duplicate recovery destination")
                durable_bytes(target,data)
                restored.append({"role":role,"layer":layer,"path":name,"sha256":key})
    _write(dest/"manifest.json", saved)
    return {"status":"extracted", "directory":str(dest),"checkpoint":state["checkpoint"],
            "snapshot":saved["status"], "files":restored}

"""Build local releases, bind exact journal snapshots and provision their runtime."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

from layout import COMMON, project_relative
from storage_io import atomic_write

LOCK = "architecture-lock.json"
MANIFEST = "package-manifest.json"
STORAGE_TEMPLATE = "infrastructure/deploy/templates/journal.gitattributes"
STORAGE_FILES = {".gitattributes", ".gitignore"}
SHARED_PATHS = set(COMMON) - STORAGE_FILES - {".github"}
EXTENSION_TREES = {"tools", ".agents", ".claude"}
SOURCE_SUFFIXES = {".bat", ".cmd", ".cpp", ".cs", ".h", ".js", ".ps1", ".psm1", ".py", ".sh"}
HEX = re.compile(r"[0-9a-f]+")


def git(repo, *args, data=None, check=True, timeout=None, index=None):
    options = ["--no-replace-objects"]
    if args[0] != "check-ignore":
        options.append("--literal-pathspecs")
    result = subprocess.run(["git", *options, "-C", str(repo), *args],
                            input=data, capture_output=True, timeout=timeout,
                            env=dict(os.environ, GIT_INDEX_FILE=str(index)) if index else None,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if check and result.returncode:
        raise ValueError(f"git {args[0]}: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def is_local_origin(origin):
    if origin.startswith("file://"):
        address = urlsplit(origin)
        if address.netloc or address.query or address.fragment:
            return False
        origin = unquote(address.path)
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", origin):
            origin = origin[1:]
    return Path(origin).is_absolute() and not origin.startswith(("\\", "//"))


def journal_transport(repo, *, optional=False):
    """Select a single unambiguous origin before running any Git or Dolt transfer."""
    from dolt_native import DoltError, git_remote_url

    error = 'Use one matching fetch and push origin for the journal (HTTPS, SSH or absolute local file origin)'
    if optional and not git(repo, 'remote').stdout:
        return None

    def configured(name):
        result = git(repo, 'config', '--null', '--get-all', 'remote.origin.' + name, check=False)
        if result.returncode == 1:
            return []
        if result.returncode or not result.stdout.endswith(b'\0'):
            raise ValueError(error)
        return result.stdout[:-1].split(b'\0')

    addresses = configured('url')
    if len(addresses) != 1 or not addresses[0] or configured('pushurl') not in ([], addresses):
        raise ValueError(error)
    for options in ((), ('--push',)):
        actual = git(repo, 'remote', 'get-url', *options, '--all', 'origin', check=False)
        if actual.returncode or actual.stdout.splitlines() != addresses:
            raise ValueError(error)
    try:
        origin = addresses[0].decode('utf-8')
        if origin.startswith('git+') or origin != origin.strip():
            raise ValueError(error)
        url = git_remote_url(origin).removeprefix('git+')
    except (UnicodeError, DoltError):
        raise ValueError(error) from None
    return urlsplit(url).scheme


def restrict_transport(protocol, environment):
    """Never widen a caller's explicit protocol allowlist, including offline test runners."""
    allowed = environment.get('GIT_ALLOW_PROTOCOL')
    if protocol and allowed is not None and protocol not in allowed.split(':'):
        raise ValueError('The selected journal protocol is unavailable in this Git environment')
    environment['GIT_ALLOW_PROTOCOL'] = protocol or ''


@contextmanager
def journal_git_environment(*, offline=False):
    """Scope transport restrictions to one command, including its nested Git and Dolt processes."""
    variables = ('GIT_ALLOW_PROTOCOL', 'GIT_NO_LAZY_FETCH')
    previous = {key: os.environ.get(key) for key in variables}
    if offline:
        os.environ.update(GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1')
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def encode(document):
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def extension_pin_path(pid):
    return project_relative(pid) + "/index/extension-lock.json"


def validate_pin(pin, kind, pid=None):
    expected = {"version", "kind", "sourceCommit", "sha256"}
    if pid is not None:
        expected.add("projectId")
    if (not isinstance(pin, dict) or set(pin) != expected or type(pin["version"]) is not int
            or pin["version"] != 1 or pin["kind"] != kind or pin.get("projectId") != pid):
        raise ValueError(f"Invalid {kind} package pin")
    for key, size in (("sourceCommit", 40), ("sha256", 64)):
        if not isinstance(pin[key], str) or len(pin[key]) != size or not HEX.fullmatch(pin[key]):
            raise ValueError(f"Invalid package pin field {key}")
    return pin


def read_pin(repo, revision="HEAD", *, timeout=None):
    return read_git_pin(repo, revision, LOCK, "architecture", timeout=timeout)


def read_git_pin(repo, revision, path, kind, pid=None, *, timeout=None):
    entry = git(repo, "ls-tree", "-z", revision, "--", path, timeout=timeout).stdout
    if not entry:
        return None
    match = re.fullmatch(rb"100(?:644|755) blob ([0-9a-f]+)\t" + re.escape(path.encode()) + b"\0", entry)
    if not match:
        raise ValueError(f"Package pin must be a regular Git file: {path}")
    return validate_pin(json.loads(git(repo, "cat-file", "blob", match[1].decode(), timeout=timeout).stdout), kind, pid)


def local_state(repo):
    return Path(repo).resolve().parent / "local" / "package-runtime.json"


def runtime_active(repo):
    return (local_state(repo).exists()
            or git(repo, "ls-files", "--", LOCK, check=False).stdout != b""
            or read_pin(repo) is not None)


def safe_name(name):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name
            or any(part in {".", "..", ".git"} or any(c in part for c in '\\:*?[]"<>|\r\n')
                   or part.rstrip(" .") != part for part in path.parts)):
        raise ValueError(f"Unsafe package member: {name}")
    return path


def belongs(name, pid):
    path = PurePosixPath(name)
    if not path.parts:
        return False
    if pid is None:
        return path.parts[0] in SHARED_PATHS
    prefix = PurePosixPath(project_relative(pid))
    if not path.is_relative_to(prefix):
        return False
    relative = path.relative_to(prefix)
    return bool(relative.parts) and (
        relative.parts[0] in EXTENSION_TREES
        or (relative.parts[0] == "index" and relative.suffix.lower() in SOURCE_SUFFIXES)
    )


def selected_source(repo, revision, pid, *, blob_ids=None):
    scope = (project_relative(pid),) if pid else tuple(sorted(SHARED_PATHS))
    result = git(repo, "ls-tree", "-r", "-z", revision, "--", *scope).stdout.decode("utf-8")
    files = {}
    for line in filter(None, result.split("\0")):
        metadata, name = line.split("\t", 1)
        if belongs(name, pid):
            safe_name(name)
            mode, kind, oid = metadata.split()
            if kind != "blob" or mode not in {"100644", "100755"}:
                raise ValueError(f"Package source must be a regular file: {name}")
            files[name] = mode == "100755"
            if blob_ids is not None:
                blob_ids[name] = oid
    return files


APACHE_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"


def require_license(bundle):
    """Validate distribution metadata independently of the archive's own manifest."""
    names = [name for name in bundle.namelist() if name.casefold() == "license"]
    if names != ["LICENSE"] or digest(bundle.read("LICENSE")) != APACHE_SHA256:
        raise ValueError("Expected one exact Apache-2.0 LICENSE at the ZIP root")


def write_member(bundle, name, content, *, executable=False):
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = (0o100755 if executable else 0o100644) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    bundle.writestr(info, content)


def build_release(repo, revision, release_dir, pid=None):
    from archive_selection_errors import archive_selection_errors

    sha = git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}").stdout.decode().strip()
    kind = "extension" if pid else "architecture"
    identity = {"version": 1, "kind": kind, "sourceCommit": sha}
    if pid:
        identity["projectId"] = pid
    blobs = {}
    selected = selected_source(repo, sha, pid, blob_ids=blobs)
    if not selected:
        raise ValueError(f"No {kind} source at {sha}")
    # Historical source revisions can be reconstructed without a license.
    # Current release qualification always requires it.
    license_entry = b"" if pid else git(repo, "ls-tree", sha, "--", "LICENSE").stdout
    if license_entry:
        if not license_entry.startswith(b"100644 blob "):
            raise ValueError("Expected a regular LICENSE file")
        selected["LICENSE"] = False
        blobs["LICENSE"] = license_entry.split()[2].decode("ascii")
    if not pid and git(repo, "ls-tree", "-r", sha, "--", ".github/workflows", "projects").stdout:
        raise ValueError("Build architecture releases from the separate source repository main")
    release_dir = Path(release_dir).resolve()
    release_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=release_dir) as temporary:
        tar_path = Path(temporary) / "source.tar"
        zip_path = Path(temporary) / "release.zip"
        # Preserve Git archive semantics. Only core roots are wholly selected.
        # An extension can have private siblings under index/, so partition its
        # exact, sorted file list without ever passing the project directory.
        paths = sorted(selected)
        if len({name.casefold() for name in paths}) != len(paths):
            raise ValueError("Aliased package paths")
        command = ["archive", "--format=tar", "-o", str(tar_path), sha, "--"]
        prefix = ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(repo), *command]
        fixed = len(subprocess.list2cmdline(prefix).encode("utf-16-le")) // 2 + 1
        if pid:
            groups = []
            names = []
            length = fixed
            for name in paths:
                units = 1 + len(subprocess.list2cmdline([name]).encode("utf-16-le")) // 2
                if names and length + units > 32767:
                    groups.append((names, names))
                    names, length = [], fixed
                names.append(name)
                length += units
            groups.append((names, names))
        else:
            groups = [(sorted({name.split("/")[0] for name in paths}), paths)]
        manifest = dict(identity, files={})
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as bundle:
            for specs, expected in groups:
                units = len(subprocess.list2cmdline([*prefix, *specs]).encode("utf-16-le")) // 2 + 1
                if archive_selection_errors(units, 0, 0, 0, 0, 0):
                    raise ValueError("Single Git archive selection exceeds Windows command limit")
                git(repo, *command, *specs)
                with tarfile.open(tar_path) as source:
                    entries = [m for m in source if not m.isdir()]
                    members = {m.name: m for m in entries}
                    wanted = set(expected)
                    if archive_selection_errors(units, len(wanted - members.keys()),
                            len(members.keys() - wanted), len(entries) - len(members),
                            sum(not m.isfile() for m in entries),
                            int(source.pax_headers.get("comment") != sha)):
                        raise ValueError("Git archive inventory or commit differs from selection")
                    for name in expected:
                        executable = selected[name]
                        info = members[name]
                        with source.extractfile(info) as member:
                            content = member.read()
                        oid = blobs[name]
                        actual = hashlib.new("sha1" if len(oid) == 40 else "sha256",
                                             b"blob " + str(len(content)).encode() + b"\0" + content)
                        if actual.hexdigest() != oid or bool(info.mode & 0o111) != executable:
                            raise ValueError(f"Git archive differs from source blob: {name}")
                        manifest["files"][name] = {"sha256": digest(content), "executable": executable}
                        write_member(bundle, name, content, executable=executable)
            write_member(bundle, MANIFEST, encode(manifest))
        if "LICENSE" in selected:
            with zipfile.ZipFile(zip_path) as bundle:
                require_license(bundle)
        checksum = file_digest(zip_path)
        destination = release_dir / (checksum + ".zip")
        if destination.exists():
            if file_digest(destination) != checksum:
                raise ValueError(f"Existing release is corrupt: {destination}")
        else:
            os.replace(zip_path, destination)
    return dict(identity, sha256=checksum)


@contextmanager
def package(pin, release_dir):
    archive = Path(release_dir) / (pin["sha256"] + ".zip")
    if not archive.is_file():
        raise ValueError(f"Pinned {pin['kind']} package missing: {archive}")
    with archive.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != pin["sha256"]:
            raise ValueError(f"Pinned package SHA-256 mismatch: {archive}")
        handle.seek(0)
        with zipfile.ZipFile(handle) as bundle:
            manifest = json.loads(bundle.read(MANIFEST))
            files = manifest.pop("files")
            if manifest != {key: value for key, value in pin.items() if key != "sha256"}:
                raise ValueError(f"Package provenance differs from pin: {archive}")
            if (not files or len(bundle.namelist()) != len(files) + 1
                    or set(bundle.namelist()) != {*files, MANIFEST}
                    or len({name.casefold() for name in files}) != len(files)):
                raise ValueError(f"Package members differ from manifest: {archive}")
            # Never project the core license over a journal's own license.
            if pin["kind"] == "architecture" and "LICENSE" in files:
                require_license(bundle)
                if files.pop("LICENSE") != {"sha256": APACHE_SHA256, "executable": False}:
                    raise ValueError("Invalid license metadata")
            for name, item in files.items():
                safe_name(name)
                if (not belongs(name, pin.get("projectId")) or set(item) != {"sha256", "executable"}
                        or type(item["executable"]) is not bool or digest(bundle.read(name)) != item["sha256"]):
                    raise ValueError(f"Invalid package member: {name}")
            yield bundle, files


def package_pins(repo, revision, pid=None):
    shared = read_pin(repo, revision)
    if shared is None:
        return []
    extension = read_git_pin(repo, revision, extension_pin_path(pid), "extension", pid) if pid else None
    return [shared, extension] if extension else [shared]


def preflight(repo, revision, pid, release_dir):
    pins = package_pins(repo, revision, pid)
    if not pins:
        raise ValueError(f"Journal snapshot {revision} has no architecture package pin")
    for pin in pins:
        with package(pin, release_dir):
            pass
    return pins


def state_release_dir(repo):
    path = local_state(repo)
    if not path.is_file():
        raise ValueError("Set up the pinned local architecture package with init-project.py first")
    value = json.loads(path.read_text(encoding="utf-8"))
    return Path(value["releaseDirectory"]), value


def destination(root, name):
    path = root / safe_name(name)
    if path != path.resolve():
        raise ValueError(f"Refusing redirected package path: {path}")
    return path


def project_files(root, pins, release_dir, *, install):
    hashes = {}
    for pin in pins:
        with package(pin, release_dir) as (bundle, files):
            for name, item in files.items():
                path = destination(root, name)
                if path.exists() and path.is_file() and file_digest(path) == item["sha256"]:
                    pass
                elif install and not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as outgoing, bundle.open(name) as incoming:
                        shutil.copyfileobj(incoming, outgoing)
                else:
                    raise ValueError(f"Missing or changed package file: {path}")
                if install and item["executable"]:
                    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                hashes[name] = item["sha256"]
    return hashes


def install_projection(repo, pid, release_dir):
    root = Path(repo).resolve()
    release_dir = Path(release_dir).resolve()
    pins = preflight(root, "HEAD", pid, release_dir)
    names = []
    for pin in pins:
        with package(pin, release_dir) as (_, files):
            names.extend(files)
            for name, item in files.items():
                path = destination(root, name)
                if path.exists() and (not path.is_file() or file_digest(path) != item["sha256"]):
                    raise ValueError(f"Package installation would replace {path}")
    listed = "\0".join(names).encode("utf-8") + b"\0"
    ignored = git(root, "check-ignore", "-z", "--stdin", data=listed, check=False)
    if ignored.returncode not in (0, 1) or set(ignored.stdout.decode("utf-8").split("\0")) != {*names, ""}:
        raise ValueError("The journal must exclude every projected package path from Git")
    files = project_files(root, pins, release_dir, install=True)
    atomic_write(local_state(root), encode({"version": 1, "releaseDirectory": str(release_dir),
                                            "pins": pins, "files": files}))


def verify_projection(repo, pid, *, core_only=False):
    root = Path(repo).resolve()
    release_dir, state = state_release_dir(root)
    pins = package_pins(root, "HEAD", None if core_only else pid)
    installed = state["pins"][:1] if core_only else state["pins"]
    if not pins or pins != installed:
        raise ValueError("Journal pins changed. Install the exact packages before writing to this journal")
    files = project_files(root, pins, release_dir, install=False)
    expected = state["files"]
    if core_only:
        expected = {name: digest for name, digest in expected.items() if belongs(name, None)}
    if files != expected:
        raise ValueError("Installed package file list differs from the verified packages")
    tracked = set(git(root, "ls-files", "-z").stdout.decode("utf-8").split("\0"))
    if files.keys() & tracked:
        raise ValueError("A package file is tracked in the journal index")
    return files


@contextmanager
def snapshot_files(repo, revision, pid=None):
    """Return verified checkout-relative package files for an immutable Git snapshot."""
    pins = package_pins(repo, revision, pid)
    if not pins:
        yield None
        return
    release_dir, _ = state_release_dir(repo)
    with tempfile.TemporaryDirectory(prefix="snapshot-package-") as directory:
        root = Path(directory).resolve()
        project_files(root, pins, release_dir, install=True)
        yield root


@contextmanager
def snapshot_members(repo, revision, pid=None):
    """Read verified package members at a Git snapshot without projecting files."""
    shared = read_pin(repo, revision)
    loaded = {}
    with ExitStack() as stack:
        def read(name, limit):
            if shared is None:
                return None
            owner = None
            if not belongs(name, None):
                if not pid or not belongs(name, pid):
                    return None
                owner = pid
            if owner not in loaded:
                pin = (read_git_pin(repo, revision, extension_pin_path(pid), "extension", pid)
                       if owner else shared)
                if pin:
                    release_dir, _ = state_release_dir(repo)
                    loaded[owner] = stack.enter_context(package(pin, release_dir))
                else:
                    loaded[owner] = (None, {})
            archive, files = loaded[owner]
            if name not in files:
                return None
            if archive.getinfo(name).file_size > limit:
                raise ValueError(f"Package input exceeds {limit} bytes: {name}")
            return archive.read(name)

        yield read


def convert_checkout(repo, architecture, release_dir, pid=None, extension=None):
    """Stage a storage-format transition in an isolated, clean checkout."""
    root = Path(repo).resolve()
    if git(root, "status", "--porcelain", "-z").stdout:
        raise ValueError("Use a clean migration checkout. Preserve drafts separately")
    if read_pin(root):
        raise ValueError("This journal already pins a package")
    current = git(root, "branch", "--show-current").stdout.decode().strip()
    if current != (project_relative(pid) if pid else "main"):
        raise ValueError("Convert the selected project branch or data-store main")
    validate_pin(architecture, "architecture")
    with package(architecture, release_dir) as (bundle, shared_files):
        if not shared_files:
            raise ValueError("Missing shared package files")
        attributes = bundle.read(STORAGE_TEMPLATE).decode("utf-8") if STORAGE_TEMPLATE in shared_files else None
    drop = git(root, "ls-files", "-z", "--", *sorted(SHARED_PATHS)).stdout.decode().split("\0")
    extension_files = {}
    if pid:
        required = selected_source(root, "HEAD", pid)
        if required:
            validate_pin(extension, "extension", pid)
            if extension["sourceCommit"] != git(root, "rev-parse", "HEAD").stdout.decode().strip():
                raise ValueError("Build the extension from the exact migration input Git commit")
            with package(extension, release_dir) as (_, files):
                if set(files) != set(required):
                    raise ValueError("Extension does not preserve all selected project tools")
                extension_files = files
    if git(root, "ls-files", "--", ".github").stdout:
        raise ValueError("Remove legacy hosted workflow definitions in a reviewed migration first")
    # Keep Git's storage rules, including union merges for historical text dumps.
    ignore = root / ".gitignore"
    contents = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    rules = ["/" + path for path in sorted(SHARED_PATHS | extension_files.keys())]
    atomic_write(ignore, contents.rstrip() + "\n\n# Local files supplied by pinned packages\n"
                 + "\n".join(rules) + "\n")
    pins = [LOCK]
    atomic_write(root / LOCK, encode(architecture))
    if attributes is not None and not pid and not (root / ".gitattributes").exists():
        atomic_write(root / ".gitattributes", attributes)
        pins.append(".gitattributes")
    if extension_files:
        pin_path = extension_pin_path(pid)
        atomic_write(root / pin_path, encode(extension))
        pins.append(pin_path)
    paths = list(filter(None, drop)) + list(extension_files)
    if paths:
        git(root, "rm", "-q", "--pathspec-from-file=-", "--pathspec-file-nul",
            data=b"".join(path.encode("utf-8") + b"\0" for path in paths))
    git(root, "add", "--", ".gitignore", *pins)


def update_checkout(repo, architecture, release_dir, pid=None, extension=None):
    """Stage an explicit upgrade on a fresh checkout; retain the previous package for replay."""
    root = Path(repo).resolve()
    # An ignored path can make Git stage the other paths despite returning an error.
    # Keep the real index locked and direct the entire add to its private successor.
    index = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "index").stdout.decode().rstrip("\n"))
    pending = index.with_name(index.name + ".lock")
    pending.touch(exist_ok=False)
    try:
        shutil.copyfile(index, pending)
        _stage_upgrade(root, architecture, release_dir, pid, extension, index, pending)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise


def _stage_upgrade(root, architecture, release_dir, pid, extension, index, pending):
    current = git(root, "branch", "--show-current").stdout.decode().strip()
    if current != (project_relative(pid) if pid else "main"):
        raise ValueError("Update the selected project branch or data-store main")
    previous = preflight(root, "HEAD", pid, release_dir)
    validate_pin(architecture, "architecture")
    with package(architecture, release_dir):
        pass
    updates = {}
    if extension is not None:
        if not pid:
            raise ValueError("An extension requires a project branch")
        validate_pin(extension, "extension", pid)
        with package(extension, release_dir) as (_, files):
            tracked = set(git(root, "ls-files", "-z").stdout.decode().split("\0"))
            if tracked.intersection(files):
                raise ValueError("A project extension would hide tracked journal data")
            for name in files:
                if destination(root, name).exists():
                    raise ValueError("Use an unprovisioned checkout without local extension files")
            ignore = (root / ".gitignore").read_text(encoding="utf-8")
            additions = sorted({"/" + name for name in files} - set(ignore.splitlines()))
            if additions:
                updates[".gitignore"] = ignore.rstrip() + "\n" + "\n".join(additions) + "\n"
            updates[extension_pin_path(pid)] = encode(extension)
    if architecture != previous[0]:
        updates[LOCK] = encode(architecture)
    paths = {name: destination(root, name) for name in updates}
    originals = {name: path.read_bytes() if path.exists() else None for name, path in paths.items()}
    if git(root, "--no-optional-locks", "status", "--porcelain", "-z").stdout or local_state(root).exists():
        raise ValueError("Update the pin in a clean, unprovisioned checkout")
    if updates:
        if extension is not None and len(previous) == 1 and originals[extension_pin_path(pid)] is not None:
            raise ValueError("Preserve the untracked project pin before updating")
        written = []
        try:
            for name, path in paths.items():
                if (path.read_bytes() if path.exists() else None) != originals[name]:
                    raise ValueError("Package inputs changed during staging")
                atomic_write(path, updates[name])
                written.append(name)
            git(root, "add", "--", *updates, index=pending)
            if any(path.read_bytes() != updates[name].encode() for name, path in paths.items()):
                raise ValueError("Package inputs changed during staging")
            os.replace(pending, index)
        except BaseException:
            for name in reversed(written):
                path = paths[name]
                if path.is_file() and path.read_bytes() == updates[name].encode():
                    if originals[name] is None:
                        path.unlink()
                    else:
                        atomic_write(path, originals[name].decode("utf-8"))
            raise
    else:
        pending.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--repo", required=True, type=Path)
    build.add_argument("--revision", default="main")
    build.add_argument("--release-dir", required=True, type=Path)
    build.add_argument("--project")
    convert = sub.add_parser("convert")
    convert.add_argument("--repo", required=True, type=Path)
    convert.add_argument("--release-dir", required=True, type=Path)
    convert.add_argument("--architecture", required=True, type=Path, help="pin JSON emitted by build")
    convert.add_argument("--extension", type=Path, help="optional project pin JSON emitted by build")
    convert.add_argument("--project")
    update = sub.add_parser("update")
    update.add_argument("--repo", required=True, type=Path)
    update.add_argument("--release-dir", required=True, type=Path)
    update.add_argument("--architecture", required=True, type=Path)
    update.add_argument("--project")
    update.add_argument("--extension", type=Path, help="Pair an independently built project extension with this core")
    args = parser.parse_args()
    try:
        if args.command == "build":
            print(encode(build_release(args.repo, args.revision, args.release_dir, args.project)), end="")
        elif args.command == "convert":
            convert_checkout(args.repo, json.loads(args.architecture.read_bytes()), args.release_dir,
                             args.project, json.loads(args.extension.read_bytes()) if args.extension else None)
            print("Storage migration staged. Review the complete diff before committing.")
        else:
            update_checkout(args.repo, json.loads(args.architecture.read_bytes()), args.release_dir, args.project,
                            json.loads(args.extension.read_bytes()) if args.extension else None)
            print("Review the staged package pin and validate cold recovery before switching.")
    except (ValueError, OSError, zipfile.BadZipFile) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()

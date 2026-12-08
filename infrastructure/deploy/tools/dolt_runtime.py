"""Locate and install the hash-pinned Dolt executable and preserve existing installations."""
from __future__ import annotations

from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen
import zipfile

from resource_manager import host_state
from save_lock import SaveLock


LOCK = Path(__file__).resolve().with_name("dolt-lock.json")
RELEASES = "https://github.com/dolthub/dolt/releases/download"


class UnsupportedDoltPlatform(ValueError):
    pass


def _release(local: Path, *, shared=False):
    system = platform.system().lower()
    machine = platform.machine().lower()
    host = system + "-" + ("amd64" if machine in {"amd64", "x86_64"} else machine)
    spec = json.loads(LOCK.read_text(encoding="utf-8"))
    pin = spec["platforms"].get(host)
    if pin is None:
        raise UnsupportedDoltPlatform(
            f"No pinned Dolt release for {host}; supported platforms: {', '.join(spec['platforms'])}")
    version = spec["version"]
    filename = "dolt.exe" if system == "windows" else "dolt"
    directory = Path(local).absolute() / 'dolt' / 'runtime' / version / host
    if shared:
        directory /= pin['binarySha256']
    target = directory / filename
    if target.resolve() != target:
        raise ValueError("Dolt executable must remain inside its pinned runtime directory")
    return version, pin, target


def _match(path: Path, size: int, sha256: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == sha256


def _installed(target: Path, pin: dict) -> bool:
    return os.access(target, os.X_OK) and _match(target, pin["binarySize"], pin["binarySha256"])


def binary(local: Path) -> Path | None:
    """Return the installed executable only when it matches the release pin."""
    try:
        _, pin, target = _release(local)
        if _installed(target, pin):
            return target
        _, pin, target = _release(host_state() / 'toolchains', shared=True)
        return target if _installed(target, pin) else None
    except UnsupportedDoltPlatform:
        return None


def _stage_archive(destination: Path, pin: dict, version: str, archive: Path | None) -> None:
    source = archive.open("rb") if archive is not None else urlopen(
        f"{RELEASES}/v{version}/{pin['archive']}", timeout=30
    )
    remaining = pin["archiveSize"]
    with source, destination.open("wb") as staged:
        while block := source.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(block)
            if remaining < 0:
                raise ValueError("Dolt archive exceeds the pinned release size")
            staged.write(block)
    if not _match(destination, pin["archiveSize"], pin["archiveSha256"]):
        raise ValueError("Dolt archive does not match the pinned release SHA-256")


def _extract_binary(archive: Path, destination: Path, pin: dict) -> None:
    member = pin["member"]
    size = pin["binarySize"]
    if pin["archive"].endswith(".zip"):
        with zipfile.ZipFile(archive) as bundle:
            matches = [entry for entry in bundle.infolist() if entry.filename == member]
            if (len(matches) != 1 or stat.S_IFMT(matches[0].external_attr >> 16) != stat.S_IFREG
                    or matches[0].file_size != size):
                raise ValueError("Dolt ZIP is missing the pinned regular executable")
            with bundle.open(matches[0]) as contents, destination.open("xb") as copied:
                shutil.copyfileobj(contents, copied)
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            matches = [entry for entry in bundle.getmembers() if entry.name == member]
            if len(matches) != 1 or not matches[0].isfile() or matches[0].size != size:
                raise ValueError("Dolt TAR is missing the pinned regular executable")
            with bundle.extractfile(matches[0]) as contents, destination.open("xb") as copied:
                shutil.copyfileobj(contents, copied)
    if not _match(destination, size, pin["binarySha256"]):
        raise ValueError("Extracted Dolt executable does not match the pinned SHA-256")


def install(local: Path, *, archive: Path | None = None) -> Path:
    """Verify and publish one executable for the host; each project owns its data."""
    if existing := binary(local):
        return existing
    version, pin, target = _release(host_state() / 'toolchains', shared=True)
    lock = target.parent / 'install.lock'
    with SaveLock(lock, report=False):
        if _installed(target, pin):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".install-", dir=target.parent) as folder:
            staging = Path(folder)
            staged_archive = staging / pin["archive"]
            _stage_archive(staged_archive, pin, version, archive)
            executable = staging / target.name
            _extract_binary(staged_archive, executable, pin)
            if os.name != "nt":
                executable.chmod(0o755)
            config = staging / "config"
            config.mkdir()
            env = dict(os.environ, DOLT_ROOT_PATH=str(config), DOLT_DISABLE_EVENT_FLUSH="1",
                       DOLT_DISABLE_VERSION_CHECKS="true")
            tested = subprocess.run([executable, "version"], cwd=staging, env=env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=20)
            if tested.returncode or tested.stdout.strip() != f"dolt version {version}":
                raise ValueError(f"Pinned Dolt failed its version check: {tested.stderr.strip() or tested.stdout.strip()}")
            os.replace(executable, target)
    return target

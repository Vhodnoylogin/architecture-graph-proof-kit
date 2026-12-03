"""Install the pinned Dolt release in the session root's local directory."""
import argparse
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

from dolt_runtime import install


REPO = Path(__file__).resolve().parents[3]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO.parent, help="Session root, default: checkout parent")
    parser.add_argument("--archive", type=Path, help="Install offline from an official pinned archive")
    args = parser.parse_args()
    try:
        executable = install(args.root.resolve() / "local", archive=args.archive)
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"Dolt installation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Dolt installed at {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

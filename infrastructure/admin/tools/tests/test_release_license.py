import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import warnings
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "infrastructure/deploy/tools"))
import package_runtime


class LicenseTests(unittest.TestCase):
    def check_archive(self, *entries):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", "Duplicate name:", UserWarning)
                for name, contents in entries:
                    archive.writestr(name, contents)
        with ZipFile(data) as archive:
            package_runtime.require_license(archive)

    def test_missing_license_rejected(self):
        with self.assertRaises(ValueError):
            self.check_archive(("README.md", b"Apache-2.0"))

    def test_nested_license_rejected(self):
        with self.assertRaises(ValueError):
            self.check_archive(("docs/LICENSE", (ROOT / "LICENSE").read_bytes()))

    def test_modified_license_rejected(self):
        with self.assertRaises(ValueError):
            self.check_archive(("LICENSE", (ROOT / "LICENSE").read_bytes() + b"x"))

    def test_duplicate_license_rejected(self):
        entry = ("LICENSE", (ROOT / "LICENSE").read_bytes())
        with self.assertRaises(ValueError):
            self.check_archive(entry, entry)

    def test_head_release_contains_exact_apache_license(self):
        with tempfile.TemporaryDirectory() as directory:
            pin = package_runtime.build_release(ROOT, "HEAD", Path(directory))
            with ZipFile(Path(directory) / (pin["sha256"] + ".zip")) as archive:
                self.assertEqual(
                    [hashlib.sha256(archive.read(item)).hexdigest()
                     for item in archive.infolist() if item.filename == "LICENSE"],
                    ["cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"],
                )

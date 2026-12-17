import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from graph_layout import ensure, select

NEW = ('Graph/graph-snapshot.json', 'Graph/fragments')
OLD = ('docs/development/graph-snapshot.json', 'docs/development/graph')
BLOB = ('100644', 'blob', 'a' * 40)
TREE = ('040000', 'tree', 'b' * 40)


class GraphLayout(unittest.TestCase):
    def test_default(self):
        self.assertEqual(select({}.get), NEW)

    def test_legacy_snapshot(self):
        self.assertEqual(select({OLD[0]: BLOB}.get), OLD)

    def test_modern_snapshot(self):
        self.assertEqual(select({NEW[0]: BLOB, NEW[1]: TREE}.get), NEW)

    def test_identical_snapshots_still_ambiguous(self):
        with self.assertRaises(ValueError):
            select({NEW[0]: BLOB, OLD[0]: BLOB}.get)

    def test_crossed_fragments(self):
        for own, other in ((NEW, OLD), (OLD, NEW)):
            with self.subTest(own=own), self.assertRaises(ValueError):
                select({own[0]: BLOB, other[1]: TREE}.get)

    def test_two_fragment_roots(self):
        with self.assertRaises(ValueError):
            select({NEW[0]: BLOB, NEW[1]: TREE, OLD[1]: TREE}.get)

    def test_initialize_product(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ensure(root)
            self.assertTrue((root / NEW[1]).is_dir())

    def test_never_follows_external_graph_link(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root, outside = base / 'product', base / 'outside'
            root.mkdir()
            outside.mkdir()
            try:
                (root / 'Graph').symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(str(exc))
            with self.assertRaises((ValueError, OSError)):
                ensure(root)
            self.assertEqual(list(outside.iterdir()), [])

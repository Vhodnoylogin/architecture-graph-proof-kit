"""Offline LFS checkpoint bytes belong to the exact committed product tree."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[3]/'deploy/tools'
sys.path.insert(0, str(TOOLS))
import experimental_checkpoint_lfs as lfs


class OfflineCheckpointLfsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agpk-lfs-'); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(); self.product = self.root/'product'; self.product.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file',
                        GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1')
        self.git(self.product, 'init', '-q', '-b', 'main')
        self.git(self.product, 'config', 'user.name', 'Synthetic')
        self.git(self.product, 'config', 'user.email', 'fixture@example.invalid')
        self.body = b'synthetic-lfs-object\0'*100; self.oid = sha256(self.body).hexdigest()
        self.pointer = (f'version https://git-lfs.github.com/spec/v1\noid sha256:{self.oid}\n'
                        f'size {len(self.body)}\n').encode()
        (self.product/'asset.bin').write_bytes(self.pointer)
        self.git(self.product, 'add', '--', 'asset.bin'); self.git(self.product, 'commit', '-qm', 'fixture')
        self.head = self.git(self.product, 'rev-parse', 'HEAD')

    def git(self, repo, *args):
        return subprocess.run(['git', '-C', str(repo), *args], env=self.env, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()

    def test_local_object_recovers_exact_bytes_without_modifying_source(self):
        cache = self.product/'.git/lfs/objects'/self.oid[:2]/self.oid[2:4]/self.oid
        cache.parent.mkdir(parents=True); cache.write_bytes(self.body)
        descriptor = lfs.capture(self.product, self.head, self.root/'objects')
        self.assertEqual(descriptor['missing'], [])
        restored = self.root/'restored'; self.git(self.root, 'clone', '-q', '--no-hardlinks', str(self.product), str(restored))
        self.assertEqual(lfs.materialize(restored, self.head, self.root/'objects', descriptor)['status'], 'materialized')
        self.assertEqual((restored/'asset.bin').read_bytes(), self.body)
        self.assertEqual((self.product/'asset.bin').read_bytes(), self.pointer)

    def test_missing_object_leaves_product_unavailable(self):
        descriptor = lfs.capture(self.product, self.head, self.root/'objects')
        self.assertEqual(descriptor['missing'], [self.oid])
        self.assertEqual(lfs.materialize(self.product, self.head, self.root/'objects', descriptor)['status'], 'unavailable-lfs')
        self.assertEqual((self.product/'asset.bin').read_bytes(), self.pointer)

    def test_unarchived_submodule_is_not_claimed_restored(self):
        self.git(self.product, 'update-index', '--add', '--cacheinfo', '160000,'+self.head+',nested')
        self.git(self.product, 'commit', '-qm', 'fixture with submodule reference')
        head = self.git(self.product, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'submodule'):
            lfs.capture(self.product, head, self.root/'objects')

    def test_malformed_pointer_is_not_treated_as_a_materialized_asset(self):
        (self.product/'asset.bin').write_bytes(self.pointer.replace(b'\n', b'\r\n'))
        self.git(self.product, 'add', '--', 'asset.bin'); self.git(self.product, 'commit', '-qm', 'malformed pointer')
        head = self.git(self.product, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'malformed LFS pointer'):
            lfs.capture(self.product, head, self.root/'objects')

    def test_oversized_pointer_is_not_treated_as_an_ordinary_blob(self):
        (self.product/'asset.bin').write_bytes(self.pointer + b'x' * 2048)
        self.git(self.product, 'add', '--', 'asset.bin'); self.git(self.product, 'commit', '-qm', 'oversized pointer')
        self.git(self.product, 'config', 'grep.patternType', 'fixed')
        head = self.git(self.product, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'oversized or malformed'):
            lfs.capture(self.product, head, self.root/'objects')

    def test_tree_without_pointers_is_complete_without_lfs_objects(self):
        (self.product/'asset.bin').write_bytes(b'x' * 4096)
        self.git(self.product, 'add', '--', 'asset.bin'); self.git(self.product, 'commit', '-qm', 'ordinary blob')
        head = self.git(self.product, 'rev-parse', 'HEAD')
        descriptor = lfs.capture(self.product, head, self.root/'objects')
        self.assertEqual(descriptor['pointers'], [])
        self.assertEqual(lfs.materialize(self.product, head, self.root/'objects', descriptor)['status'], 'materialized')

    def test_git_tree_output_limit_fails_closed(self):
        with self.assertRaisesRegex(ValueError, 'output limit'):
            lfs._bounded_git(self.product, 'ls-tree', '-rlz', self.head, maximum=1)


if __name__ == '__main__':
    unittest.main()

"""Release review orders collection, immutable packaging and local verification."""
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'infrastructure/deploy/tools'))
import product_candidate as candidate


class CandidateTests(unittest.TestCase):
    def test_review_then_build_then_retry_and_review_a_changed_packer(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            project = 'demo'
            repo, checkout = root / 'journal', root / 'widget'
            repo.mkdir()
            checkout.mkdir()

            def git(*args):
                return subprocess.run(['git', '-C', str(checkout), *args], capture_output=True, check=True)

            git('init')
            script = checkout / 'pack.py'
            script.write_bytes(b'# initial\n')
            git('add', '--', 'pack.py')
            def commit():
                git('-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
                    '-c', 'commit.gpgsign=false', 'commit', '-qm', 'review test')
            commit()
            profile = {'build': {'kind': 'offline-python-zip', 'check': {'script': 'pack.py', 'args': ['--check']},
                                 'package': {'script': 'pack.py', 'args': []}}}
            profile_path = root / 'local/product-release-recipes/demo.json'
            profile_path.parent.mkdir(parents=True)
            profile_path.write_text(json.dumps({'version': 1, 'products': {'widget': profile}}))
            args = (repo, project, 'test-session', {'id': 'assigned'}, 'widget', checkout)
            gz = io.BytesIO()
            with ZipFile(gz, 'w') as z:
                z.writestr('widget/source', 'v1')
            def run(snapshot, phase, program, arguments):
                self.assertEqual((snapshot / program).read_bytes(), script.read_bytes())
                if phase == 'check':
                    return {'exitCode': 0}, b''
                return {'name': 'widget.zip'}, gz.getvalue()
            with (patch.object(candidate.supervisor, 'host_state', return_value=root / 'host'),
                  patch.object(candidate.context_delivery, 'require_confirmed'),
                  patch.object(candidate.history, 'prompt_generation', return_value={'turn': 'one'}),
                  patch.object(candidate.history, 'find_direct_quote', return_value={'message': 'test-user-message'}),
                  patch.object(candidate.candidate_runtime, 'run', side_effect=run) as runner):
                def call(op, *details):
                    return candidate.execute(*args, op, details)
                def review():
                    info = call('release-info')
                    return call('release-review', info['sourceCommit'], info['inputSha256'], info['recipeSha256'],
                                'Prepare the candidate')['reviewId']
                with self.assertRaisesRegex(ValueError, 'Review the exact release candidate'):
                    call('release-build', '0'*64)
                runner.assert_not_called()
                first = review()
                built = call('release-build', first)
                self.assertEqual(Path(built['path']).read_bytes(), gz.getvalue())
                self.assertEqual(call('release-build', first), built)
                self.assertEqual(runner.call_count, 2)
                script.write_bytes(b'# next packager\n')
                with self.assertRaisesRegex(ValueError, 'exact clean'):
                    call('release-build', first)
                git('add', '--', 'pack.py')
                commit()
                with self.assertRaisesRegex(ValueError, 'changed'):
                    call('release-build', first)
                second = review()
                self.assertNotEqual(first, second)
                self.assertEqual(call('release-build', second)['reviewId'], second)
                self.assertTrue(Path(built['path']).is_file())

    def test_named_archive_requires_exact_bytes_without_claiming_a_product_commit(self):
        with tempfile.TemporaryDirectory() as area:
            archive = Path(area).resolve() / 'candidate.7z'
            archive.write_bytes(b'archived data')
            profile = {'archives': {'rc': {'path': str(archive), 'sha256': sha256(archive.read_bytes()).hexdigest()}}}
            self.assertIsNone(candidate._verify_archive(profile, 'rc')['sourceCommit'])
            archive.write_bytes(b'different data')
            with self.assertRaisesRegex(ValueError, 'differ'):
                candidate._verify_archive(profile, 'rc')
            with self.assertRaisesRegex(ValueError, 'named'):
                candidate._verify_archive(profile, '../other')


if __name__ == '__main__':
    unittest.main()

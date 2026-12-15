"""Read back a failed Git push from the immutable commit it attempted."""
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import save


BRANCH = 'projects/demo'


class SaveAcknowledgementTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.origin = self.root / 'origin.git'
        self.writer = self.root / 'writer'
        self.other = self.root / 'other'
        self.local = self.root / 'local'
        self.local.mkdir()
        self.git(self.root, 'init', '--bare', '-b', BRANCH, str(self.origin))
        self.git(self.root, 'clone', '-q', str(self.origin), str(self.writer))
        self.git(self.writer, 'switch', '-qc', BRANCH)
        self.base = self.commit(self.writer, 'Initial version')
        self.git(self.writer, 'push', '-qu', 'origin', BRANCH)
        self.git(self.root, 'clone', '-q', str(self.origin), str(self.other))
        paths = SimpleNamespace(local=self.local, project_id='demo')
        self.enterContext(patch.object(save, 'REPO', self.writer))
        self.enterContext(patch.object(save, 'P', paths))
        self.enterContext(patch('save_network.P', paths))

    def git(self, repo, *args, check=True):
        return subprocess.run(['git', '-C', str(repo), *args], check=check,
                              capture_output=True, text=True, encoding='utf-8')

    def commit(self, repo, message):
        self.git(repo, '-c', 'user.name=Save fixture', '-c', 'user.email=test@local',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', message, '--allow-empty')
        return self.git(repo, 'rev-parse', 'HEAD').stdout.strip()

    def test_clock_cannot_schedule_or_block_next_transport(self):
        import save_network
        mark = self.local/'net-down'
        mark.write_text('99999999999')
        stalled = subprocess.CompletedProcess([],124,'','timeout')
        with patch.object(save_network,'run_net_once',return_value=stalled) as run:
            self.assertEqual(save_network.run_net([],self.writer,skip=True),stalled)
            self.assertEqual(mark.read_text(),'99999999999')
            mark.write_text('offline')
            with patch('time.time',return_value=10**12):
                self.assertIn('offline',save_network.run_net([],self.writer,skip=True).stderr)
            self.assertEqual(run.call_count,1)
            self.assertEqual(save_network.run_net([],self.writer,skip=False),stalled)
            self.assertEqual(run.call_count,2)
            mark.unlink()
            save_network.run_net([],self.writer,skip=True)
            self.assertFalse(mark.exists())

    def test_delete_refusal_only_suppresses_retries_within_one_push(self):
        state = {}
        failure = subprocess.CompletedProcess([],1,'','denied')
        with patch.object(save,'git',return_value=failure) as request:
            self.assertFalse(save.delete_remote('fixture','a'*40,state))
            self.assertTrue(state['deleteRefused'])
            calls=request.call_count
            with patch('time.time',return_value=10**12):
                self.assertFalse(save.delete_remote('fixture','a'*40,state))
            self.assertEqual(request.call_count,calls)
        (self.local/'push-state.json').write_text('{"deleteRefused":99999999999}')
        with patch.object(save,'sweep_sessions') as sweep:
            self.assertTrue(save.push(BRANCH))
            self.assertNotIn('deleteRefused',sweep.call_args.args[1])

    def test_recovers_lost_acknowledgement_after_another_writer_advances(self):
        wanted = self.commit(self.writer, 'Original push')
        git = save.git
        observed = []

        def replace_reply(*args, **kwargs):
            result = git(*args, **kwargs)
            if args[:3] != ('push', '-q', 'origin'):
                return result
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(args[3], f'{wanted}:refs/heads/{BRANCH}')
            self.git(self.other, 'pull', '--ff-only', 'origin', BRANCH)
            observed.append(self.commit(self.other, 'Subsequent push'))
            self.git(self.other, 'push', '-q', 'origin', BRANCH)
            self.assertNotEqual(self.git(self.writer, 'cat-file', '-e', observed[-1], check=False).returncode, 0)
            return subprocess.CompletedProcess(args, 1, '', 'fatal: reply lost after acceptance')

        with patch.object(save, 'git', side_effect=replace_reply):
            self.assertTrue(save.push(BRANCH))
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.git(self.writer, 'rev-parse', 'HEAD').stdout.strip(), wanted)
        self.assertEqual(self.git(self.origin, 'rev-parse', BRANCH).stdout.strip(), observed[0])
        self.assertEqual(self.git(self.writer, 'rev-parse', 'HEAD@{upstream}').stdout.strip(), observed[0])

    def test_rejects_unaccepted_commit_even_if_the_checkout_content_matches(self):
        wanted = self.commit(self.writer, 'Unsent change')
        other = self.commit(self.other, 'An unrelated descendant with the same files')
        self.git(self.other, 'push', '-q', 'origin', BRANCH)
        self.assertFalse(save.landed(BRANCH, wanted))
        self.assertTrue(save.landed(BRANCH, self.base))
        self.assertTrue(save.landed(BRANCH, other))
        self.assertFalse(save.landed('projects/unknown', self.base))


if __name__ == '__main__':
    unittest.main()

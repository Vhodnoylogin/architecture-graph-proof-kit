"""A synthetic merge preview never treats dirty or ambiguous Git paths as safe."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
import experimental_session_merge as merge


class MergeGitPreviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='agpk-merge-git-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        self.git(self.source, 'init', '-q', '-b', 'main')
        self.knowledge = self.source / 'projects/demo/knowledge'
        self.knowledge.mkdir(parents=True)
        (self.knowledge / 'shared.txt').write_bytes(b'baseline\n')
        self.git(self.source, 'add', '.')
        self.git(self.source, 'commit', '-qm', 'baseline')
        self.base = self.git(self.source, 'rev-parse', 'HEAD').strip()
        self.session = self.root / 'session'
        self.git(self.root, 'clone', '-q', '--no-hardlinks', str(self.source), str(self.session))

    def git(self, root, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0')
        return subprocess.run(['git', '-C', str(root), '-c', 'user.name=Fixture', '-c',
                               'user.email=fixture@example.invalid', '-c', 'core.autocrlf=false', *args],
                              check=True, capture_output=True, env=env, encoding='utf8').stdout

    def session_change(self, relative, content):
        path = self.session / 'projects/demo/knowledge' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.git(self.session, 'add', '--', str(path.relative_to(self.session)))
        self.git(self.session, 'commit', '-qm', 'session')
        return self.git(self.session, 'rev-parse', 'HEAD').strip()

    def test_independent_neighbor_stays_out_of_candidate_paths(self):
        incoming = self.session_change('task.json', b'{}\n')
        (self.knowledge / 'neighbor.txt').write_bytes(b'neighbor draft')
        changes = merge._git_preview(self.source, self.session, 'demo', self.base, self.base, incoming)
        self.assertEqual([x['path'] for x in changes], ['projects/demo/knowledge/task.json'])
        self.assertEqual((self.knowledge / 'neighbor.txt').read_bytes(), b'neighbor draft')

    def test_ignored_collision_is_not_hidden_by_git_status(self):
        incoming = self.session_change('task.json', b'{}\n')
        (self.source / '.git/info/exclude').write_text('projects/demo/knowledge/task.json\n', encoding='utf8')
        (self.knowledge / 'task.json').write_bytes(b'neighbor ignored')
        with self.assertRaisesRegex(ValueError, 'existing shared working entry'):
            merge._git_preview(self.source, self.session, 'demo', self.base, self.base, incoming)
        self.assertEqual((self.knowledge / 'task.json').read_bytes(), b'neighbor ignored')

    def test_hidden_assume_unchanged_draft_is_detected(self):
        incoming = self.session_change('shared.txt', b'session\n')
        self.git(self.source, 'update-index', '--assume-unchanged', 'projects/demo/knowledge/shared.txt')
        (self.knowledge / 'shared.txt').write_bytes(b'neighbor hidden draft\n')
        with self.assertRaisesRegex(ValueError, 'unsaved bytes'):
            merge._git_preview(self.source, self.session, 'demo', self.base, self.base, incoming)
        self.assertEqual((self.knowledge / 'shared.txt').read_bytes(), b'neighbor hidden draft\n')

    def test_staged_overlap_is_refused(self):
        incoming = self.session_change('shared.txt', b'session\n')
        (self.knowledge / 'shared.txt').write_bytes(b'neighbor staged\n')
        self.git(self.source, 'add', 'projects/demo/knowledge/shared.txt')
        with self.assertRaisesRegex(ValueError, 'unsaved shared path'):
            merge._git_preview(self.source, self.session, 'demo', self.base, self.base, incoming)


if __name__ == '__main__':
    unittest.main()

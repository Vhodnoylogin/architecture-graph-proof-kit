from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_graph_metadata as publish


class MetadataPublisherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'app'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.repo/'src.txt').write_text('implementation', encoding='utf8')
        self.git('add', 'src.txt')
        self.git('commit', '-qm', 'initial')
        self.base = self.git('rev-parse', 'HEAD')
        self.journal = Path(temp.name) / 'journal'
        self.journal.mkdir()
        self.git('init', '-q', cwd=self.journal)
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                 'commit','--allow-empty','-qm','journal',cwd=self.journal)
        self.rev = self.git('rev-parse','HEAD',cwd=self.journal)
        self.git('remote','add','origin','https://example.com/test/app')
        fixture = {'app': {'id':'app','kind':'product','payload':{'title':'App','repository':'https://example.com/test/app'}},
                   'f': {'id':'f','kind':'feature','payload':{'title':'Feature','state':'implemented'}}}
        self.rows = ('a'*32, fixture, [{'relation':'belongs-to','source_id':'f','target_id':'app'}])
        native = patch.object(publish.sources, '_journal_snapshot', return_value=self.rows)
        native.start()
        self.addCleanup(native.stop)

    def git(self, *args, cwd=None):
        return subprocess.check_output(['git','-c','commit.gpgsign=false','-C',str(cwd or self.repo),*args],
                                       env=dict(os.environ,GIT_OPTIONAL_LOCKS='0')).decode().strip()

    def run_publish(self):
        return publish.publish_product_snapshot(self.journal, 'demo', self.rev, 'app', self.repo, self.base)

    def test_publish_twice_preserves_dirty_checkout_index_and_implementation(self):
        (self.repo/'src.txt').write_text('staged', encoding='utf8')
        self.git('add','src.txt')
        (self.repo/'src.txt').write_text('working', encoding='utf8')
        before = (self.repo/'.git/index').read_bytes()
        a = self.run_publish()
        self.assertEqual(a,self.run_publish())
        self.assertEqual(self.base,self.git('rev-parse','HEAD'))
        self.assertEqual('refs/heads/main',self.git('symbolic-ref','HEAD'))
        self.assertEqual(before,(self.repo/'.git/index').read_bytes())
        self.assertEqual('working',(self.repo/'src.txt').read_text(encoding='utf8'))
        self.assertEqual(a['commit'],self.git('rev-parse',a['ref']))
        self.assertEqual(publish.sources.SNAPSHOT,self.git('diff','--name-only',self.base,a['commit']))
        self.assertEqual(self.base,self.git('rev-parse',a['commit']+'^'))

    def test_existing_competing_ref_remains_intact(self):
        a = self.run_publish()
        self.git('update-ref',a['ref'],self.base,a['commit'])
        with self.assertRaisesRegex(ValueError,'reserved'):
            self.run_publish()
        self.assertEqual(self.base,self.git('rev-parse',a['ref']))

    def test_symbolic_ref_is_refused_without_moving_target(self):
        a = self.run_publish()
        self.git('update-ref','-d',a['ref'],a['commit'])
        self.git('symbolic-ref',a['ref'],'refs/heads/main')
        with self.assertRaisesRegex(ValueError,'symbolic'):
            self.run_publish()
        self.assertEqual(self.base,self.git('rev-parse','main'))

    def test_repo_identity_checked_before_publication(self):
        self.git('remote','set-url','origin','https://example.com/other/app')
        with self.assertRaisesRegex(ValueError,'identity'):
            self.run_publish()
        self.assertEqual('',self.git('for-each-ref','--format=%(refname)','refs/heads/codex'))


if __name__ == '__main__':
    unittest.main()

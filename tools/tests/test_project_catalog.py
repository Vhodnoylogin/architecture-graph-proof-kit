"""Isolated tree-level integration tests. Native Dolt is tested separately."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.project_catalog import Catalog


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve() / 'hub.git'
        subprocess.run(['git', 'init', '--bare', '-q', '--initial-branch=main', self.repo], check=True,
                       env={k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')})
        self.c = Catalog(self.repo, 'atlas')
        self.git = self.c.git
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.empty = self.c._tree({})
        self.main = self.commit(None, {'projects/neighbour/data': b'keep', 'README.md': b'main'})
        self.git('update-ref', 'refs/heads/main', self.main)
        self.git('update-ref', self.c.transport, self.main)
        self.source = self.revision('atlas')
        self.git('update-ref', self.c.source, self.source)
        mock = patch.object(Catalog, 'verify_dolt')
        self.dolt = mock.start()
        self.addCleanup(mock.stop)

    def commit(self, parent, changes):
        tree = self.git('rev-parse', parent + '^{tree}') if parent else self.empty
        for name, value in changes.items():
            blob = self.git('hash-object', '-w', '--stdin', data=value)
            tree = self.c.replace(tree, name.split('/'), ('100644', 'blob', blob))
        return self.git('commit-tree', tree, *(['-p', parent] if parent else []), '-m', 'Test')

    def revision(self, project):
        def doc(**kwargs):
            return json.dumps(dict(version=1, **kwargs)).encode()

        root = 'projects/' + project
        return self.commit(None, {
            'architecture-lock.json': doc(kind='architecture', sourceCommit='c'*40, sha256='f'*64),
            'projects/neighbour/data': b'stale',
            'projects/unrelated/drop': b'not part of this project',
            'README.md': b'old',
            root + '/AI.md': b'project',
            root + '/index/db-storage.json': doc(backend='dolt', workingStore='dolt'),
            root + '/index/dolt-head.json': doc(commit='a'*32),
            root + '/index/graph-sources.json': doc(project=project, products=[]),
            root + '/index/journal-graph.json': doc(project=project, nodes=[
                dict(id=project, kind='project', title=project,
                     source=dict(path='AI.md', sha256=sha256(b'project').hexdigest()))], edges=[])
        })

    def apply(self, c=None):
        c = c or self.c
        return c.prepare(None, *c.heads(), create=True)

    def test_project_scope_and_repeated_promotion(self):
        rev = self.apply()['candidate']
        self.assertEqual(rev, self.apply()['candidate'])
        self.assertEqual(self.git('rev-parse', 'main'), self.main)
        self.assertEqual(self.git('show', rev + ':projects/neighbour/data'), 'keep')
        self.assertEqual(self.git('show', rev + ':README.md'), 'main')
        self.assertFalse(self.git('ls-tree', rev, 'projects/unrelated', 'architecture-lock.json'))
        self.assertEqual(self.git('rev-parse', rev + '^'), self.main)
        self.git('update-ref', 'refs/heads/main', rev)
        self.assertEqual(self.apply()['status'], 'current')
        new = self.commit(self.source, {'projects/atlas/log': b'next result'})
        self.git('update-ref', self.c.source, new)
        latest = self.apply()['candidate']
        self.assertEqual(self.git('show', latest + ':projects/atlas/log'), 'next result')

    def test_other_project_arrives_first(self):
        b = Catalog(self.repo, 'beta')
        self.git('update-ref', b.source, self.revision('beta'))
        self.git('update-ref', b.transport, self.main)
        stale = self.c.heads()
        beta = self.apply(b)['candidate']
        self.git('update-ref', 'refs/heads/main', beta)
        with self.assertRaisesRegex(ValueError, 'moved'):
            self.c.prepare(None, *stale, create=True)
        merged = self.apply()['candidate']
        for path in ['projects/beta', 'projects/neighbour', 'README.md']:
            self.assertEqual(self.git('rev-parse', beta + ':' + path),
                             self.git('rev-parse', merged + ':' + path))

    def test_concurrent_change_during_restore(self):
        self.dolt.side_effect = lambda *_: self.git('update-ref', self.c.transport, self.source)
        with self.assertRaisesRegex(ValueError, 'Concurrent'):
            self.apply()
        self.assertFalse(self.git('for-each-ref', 'refs/heads/codex/'))

    def test_independent_main_edit_survives(self):
        rev = self.apply()['candidate']
        conflict = self.commit(rev, {'projects/atlas/log': b'other writer'})
        self.git('update-ref', 'refs/heads/main', conflict)
        with self.assertRaisesRegex(ValueError, 'independent edits'):
            self.apply()
        self.assertEqual(self.git('show', 'main:projects/atlas/log'), 'other writer')

    def test_wrong_project_case_collision_and_unmanaged_history(self):
        for name in ('../neighbour', 'ATLAS', 'atlas/other'):
            with self.assertRaises(ValueError):
                Catalog(self.repo, name)
        for path in ['projects/ATLAS/file', 'projects/atlas/log']:
            self.git('update-ref', 'refs/heads/main', self.commit(self.main, {path: b'keep'}))
            with self.assertRaises(ValueError):
                self.apply()

    def test_diverged_or_stale_source(self):
        self.git('update-ref', 'refs/heads/main', self.apply()['candidate'])
        self.git('update-ref', self.c.source, self.commit(self.revision('atlas'), {'README.md': b'x'}))
        # Ensure the fork does not descend from the published source, even in the same second.
        tree = self.git('rev-parse', self.c.source + '^{tree}')
        other = self.git('commit-tree', tree, '-m', 'unrelated')
        self.git('update-ref', self.c.source, other)
        with self.assertRaisesRegex(ValueError, 'Diverged'):
            self.apply()

    def test_corrupt_source_and_failed_database_restore(self):
        self.dolt.side_effect = ValueError('restore failed')
        with self.assertRaisesRegex(ValueError, 'restore failed'):
            self.apply()
        self.git('update-ref', self.c.source, self.commit(self.source, {'projects/atlas/AI.md': b'changed'}))
        with self.assertRaisesRegex(ValueError, 'evidence'):
            self.apply()
        self.assertFalse(self.git('for-each-ref', 'refs/heads/codex/'))

    def test_mismatched_storage_descriptor(self):
        source = self.commit(self.source, {'projects/atlas/index/project-storage.json': b'{}'})
        self.git('update-ref', self.c.source, source)
        with self.assertRaisesRegex(ValueError, 'routing'):
            self.apply()

    def test_changed_catalog_pin_in_main(self):
        rev = self.apply()['candidate']
        name = 'projects/atlas/index/catalog-checkpoint.json'
        record = json.loads(self.git('show', rev + ':' + name))
        record['dolt'] = 'b' * 32
        main = self.commit(rev, {name: json.dumps(record).encode()})
        self.git('update-ref', 'refs/heads/main', main)
        with self.assertRaisesRegex(ValueError, 'prior checkpoint'):
            self.apply()

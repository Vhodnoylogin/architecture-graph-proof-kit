"""Profile candidates require independently corroborated pinned procedures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domain_profiles import analyze, compose


class ProfileEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        repo = Path(directory.name)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            return subprocess.check_output(
                ['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 '-c', 'core.autocrlf=false', *args], cwd=repo, env=env).decode().strip()

        git('init', '-q')

        def source(pid, *, base=None, action='Read draft.', state='adopted', imported=False):
            path = repo / 'projects' / pid / 'architecture' / 'profile.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = {
                pid: dict(state='adopted', after=[], action=action, check='Verify draft.'),
                'compare': dict(state=state, after=[pid], action='Compare dates.', check='Report gaps.'),
            }
            if imported:
                domain = dict(id='writing', version=1, purpose='Compare events.', procedures=rows)
                bundle = compose(dict(api=1, project=pid, procedures={}), [domain])
                path.with_name('domains.lock.json').write_text(json.dumps(bundle['lock']), encoding='utf8')
            path.write_text(json.dumps(dict(api=1, project=pid, procedures=rows)), encoding='utf8')
            git('read-tree', base['commit'] if base else '--empty')
            git('add', '--', path.parent.relative_to(repo).as_posix())
            parents = ['-p', base['commit']] if base else []
            revision = git('commit-tree', git('write-tree'), *parents, '-m', pid)
            return dict(repo=str(repo), commit=revision, project=pid, step='compare',
                        lineage=base['lineage'] if base else pid, domain='writing', problem='continuity')

        cls.imported = source('book-e', imported=True)
        cls.a = source('book-a')
        cls.b = source('book-b')
        cls.fork = source('book-fork', base=cls.a)
        cls.different = source('book-c', action='Read index.')
        cls.inactive = source('book-d', state='proposed')

    def test_independent_projects_with_renamed_prerequisite_reach_domain_review(self):
        self.assertEqual([row['route'] for row in analyze([self.a, self.b])], ['domain-review'])

    def test_same_lineage_counts_once(self):
        self.assertEqual([row['route'] for row in analyze([self.a, self.fork])], ['local'])

    def test_proposed_solution_is_not_evidence(self):
        with self.assertRaises(ValueError):
            analyze([self.inactive])

    def test_different_prerequisite_splits_solutions(self):
        self.assertEqual([row['route'] for row in analyze([self.a, self.different])], ['local', 'local'])

    def test_cross_domain_match_routes_to_core_review(self):
        rows = analyze([self.a, dict(self.b, domain='history')])
        self.assertEqual([row['route'] for row in rows], ['core-review'])

    def test_adoption_of_imported_step_is_not_independent_evidence(self):
        with self.assertRaises(ValueError):
            analyze([self.a, self.imported])

"""Observe a role proposal and its adoption at distinct journal revisions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / 'deploy/tools'
sys.path.insert(0, str(TOOLS))
from project_architecture import brief, resolve


class RoleJournal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        repo = cls.repo = root / 'journal'
        repo.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')

        def git(*args):
            return subprocess.check_output([
                'git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                '-c', 'core.autocrlf=false', *args], cwd=repo, env=env).decode().strip()

        def commit(message):
            git('add', '--all')
            git('commit', '-q', '--allow-empty', '-m', message)
            return git('rev-parse', 'HEAD')

        git('init', '-q', '-b', 'projects/demo')
        base = commit('Initial journal')
        out = root / 'plan'
        command = [sys.executable, '-B', str(TOOLS / 'profile_bundle.py'), '--role-profile',
                   'writer', '--project', 'demo', '--out', str(out), '--journal', str(repo),
                   '--commit', base]
        subprocess.check_output(command, cwd=root, env=env)
        subprocess.check_output(command + ['--verify'], cwd=root, env=env)
        folder = repo / 'projects/demo/architecture'
        folder.mkdir(parents=True)
        for name in json.loads((out / 'receipt.json').read_bytes())['outputs']:
            shutil.copyfile(out / name, folder / name)
        cls.proposed = commit('Review proposed profile')
        role = folder / 'role-plan.json'
        data = json.loads(role.read_bytes())
        data['state'] = 'adopted'
        role.write_bytes(json.dumps(data).encode())
        cls.adopted = commit('Adopt role plan only')
        cls.digest = data['digest']
        cls.env = env
        cls.stale = subprocess.run(command + ['--verify'], cwd=root, env=env, capture_output=True)

    def test_proposal_remains_readable_after_adoption(self):
        self.assertEqual(resolve(self.repo, 'demo', self.proposed)['rolePlan']['state'], 'proposed')

    def test_proposal_is_not_advertised_to_agent(self):
        self.assertEqual(brief(self.repo, 'demo', self.proposed), '')

    def test_adoption_retains_ancestor(self):
        policy = resolve(self.repo, 'demo', self.adopted)['rolePlan']['policy']
        self.assertIn('creative', policy['profiles'])

    def test_adoption_delivers_writer_context(self):
        self.assertIn('writer', brief(self.repo, 'demo', self.adopted))

    def test_role_adoption_is_not_procedure_adoption(self):
        self.assertEqual(resolve(self.repo, 'demo', self.adopted)['active'], [])

    def test_verified_proposal_expires_after_head_moves(self):
        self.assertNotEqual(self.stale.returncode, 0, self.stale.stdout)

    def test_pinned_context_survives_catalog_removal(self):
        with patch('role_profiles.CATALOG', {}):
            self.assertIn('writer', brief(self.repo, 'demo', self.adopted))

    def test_replacement_is_staged_separately_from_active_plan(self):
        stage = self.repo.parent / 'replacement'
        subprocess.check_output(
            [sys.executable, '-B', str(TOOLS / 'profile_bundle.py'), '--project', 'demo',
             '--role-profile', 'indie', '--replace-role-digest', self.digest,
             '--journal', str(self.repo), '--commit', self.adopted, '--out', str(stage)],
            cwd=self.repo.parent, env=self.env)
        self.assertEqual({p.name for p in stage.glob('role-plan*.json')}, {'role-plan.next.json'})

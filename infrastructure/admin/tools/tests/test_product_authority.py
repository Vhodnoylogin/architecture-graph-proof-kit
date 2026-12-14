"""Owner approval is independent of journal commits made after the baseline."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))

import dependency_graph as graph
import product_authority as authority
import product_plan


PROJECT = 'demo'
PREFIX = 'projects/demo/'
REQUIREMENT = PREFIX + 'knowledge/behavior.md'
ASSUMPTION = PREFIX + 'knowledge/domain.md'
CONTRACT = 'knowledge/contract.json'
MODEL = 'knowledge/product-architecture/model.json'


class ProductAuthorityTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.git('init', '--initial-branch=projects/demo')
        self.git('config', 'core.autocrlf', 'false')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'user.name', 'Requirements Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.settings = self.root / 'local/product-authority/demo.json'
        self.settings.parent.mkdir(parents=True)
        self.requirements = {'version': 1, 'entries': [
            {'id': 'domain', 'kind': 'assumption', 'document': 'knowledge/domain.md'},
            {'id': 'counter', 'kind': 'requirement', 'document': 'knowledge/behavior.md',
             'dependsOn': ['domain'], 'sources': ['AI.md']},
            {'id': 'counter-obligation', 'kind': 'obligation', 'document': 'knowledge/behavior.md',
             'dependsOn': ['counter']},
        ]}
        self.write(PREFIX + authority.REQUIREMENTS, json.dumps(self.requirements))
        self.write(REQUIREMENT, 'Increment the counter by one.\n')
        self.write(ASSUMPTION, 'Use a nonnegative integer input.\n')
        self.write('AI.md', 'Reviewed project guidance.\n')
        self.write(PREFIX + CONTRACT, '{}\n')
        self.write(PREFIX + MODEL, '{}\n')
        self.files = (PREFIX + authority.REQUIREMENTS, REQUIREMENT, ASSUMPTION, 'AI.md',
                      PREFIX + CONTRACT, PREFIX + MODEL)
        self.plan = {'requirements': ['counter'], 'models': [{'obligation': 'counter-obligation',
                     'contract': CONTRACT}], 'architecture': {'model': MODEL}}
        self.pin = self.commit('Prepare owner-reviewed requirements')

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True, check=True)
        return result.stdout.decode('utf-8').strip()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
        return path

    def commit(self, message):
        self.git('add', '--all')
        self.git('commit', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def hashes(self):
        return {name: graph.digest((self.repo / name).read_bytes()) for name in self.files}

    def verify(self, revision, *, pin=None, hashes=None, current=None):
        product_plan._verify_pinned_inputs(self.repo, PROJECT, revision, pin or self.pin,
                                          self.plan, self.hashes() if hashes is None else hashes,
                                          current=current)

    def test_default_needs_an_explicit_full_commit_and_accepts_signed_mode(self):
        self.assertEqual({'version': 1}, authority.configured(self.repo, PROJECT))
        for commit in ('HEAD', self.pin[:12], self.pin + '^'):
            with self.subTest(commit=commit):
                self.settings.write_text(json.dumps({'version': 1, 'commit': commit}), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'expected an exact Git commit'):
                    authority.configured(self.repo, PROJECT)
        for selection in ({'version': 1, 'commit': self.pin}, {'version': 1, 'mode': 'signed'}):
            self.settings.write_text(json.dumps(selection), encoding='utf-8')
            self.assertEqual(selection, authority.configured(self.repo, PROJECT))

    def test_unrelated_journal_commit_keeps_the_approved_inputs(self):
        self.write(PREFIX + 'knowledge/notes.md', 'An independent journal note.\n')
        newer = self.commit('Save unrelated notes')
        self.assertNotEqual(newer, self.pin)
        self.verify(newer, current=newer)
        self.verify(self.pin, current=newer)

    def test_rejects_a_non_commit_or_commit_outside_the_journal_history(self):
        tree = self.git('rev-parse', 'HEAD^{tree}')
        unrelated = self.git('commit-tree', tree, '-m', 'Unrelated history with the same files')
        for pin in ('HEAD', tree, unrelated):
            with self.subTest(pin=pin):
                with self.assertRaisesRegex(ValueError, 'exact Git commit in the selected journal history'):
                    self.verify(self.pin, pin=pin)

    def test_rejects_dirty_requirement_sources_contract_and_model(self):
        approved = self.hashes()
        for path in (REQUIREMENT, ASSUMPTION, 'AI.md', PREFIX + CONTRACT, PREFIX + MODEL):
            with self.subTest(path=path):
                original = (self.repo / path).read_bytes()
                try:
                    self.write(path, 'Changed since owner review.\n')
                    self.assertNotEqual(approved[path], self.hashes()[path])
                    with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed') as failure:
                        self.verify(self.pin, current=self.pin)
                    self.assertIn(path, str(failure.exception))
                finally:
                    (self.repo / path).write_bytes(original)

    def test_rejects_a_staged_change_even_when_the_working_file_is_approved(self):
        approved = self.hashes()
        requirement = self.repo / REQUIREMENT
        original = requirement.read_bytes()
        self.write(REQUIREMENT, 'Return zero for every input.\n')
        self.git('add', '--', REQUIREMENT)
        requirement.write_bytes(original)
        self.assertEqual(approved, self.hashes())
        with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed in the index'):
            self.verify(self.pin, current=self.pin)

    def test_rejects_a_committed_requirement_change_on_clean_and_historical_inputs(self):
        approved = self.hashes()
        self.write(REQUIREMENT, 'Return zero for every input.\n')
        changed = self.commit('Save a proposed requirement change')
        self.assertEqual('', self.git('status', '--porcelain'))
        with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed:'):
            self.verify(changed, current=changed)
        with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed in journal HEAD'):
            self.verify(self.pin, hashes=approved, current=changed)
        self.verify(self.pin, hashes=approved)

    def test_rejects_a_manifest_change_outside_the_selected_requirement_closure(self):
        self.requirements['entries'].append({'id': 'other', 'kind': 'requirement',
                                             'document': 'knowledge/behavior.md'})
        self.write(PREFIX + authority.REQUIREMENTS, json.dumps(self.requirements))
        changed = self.commit('Add an unapproved manifest entry')
        with self.assertRaisesRegex(ValueError, 'Owner-approved Git baseline input changed:') as failure:
            self.verify(changed, current=changed)
        self.assertIn(authority.REQUIREMENTS, str(failure.exception))

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'The optional OpenSSH verifier is unavailable')
    def test_legacy_signed_opt_in_verifies_a_real_signature_and_a_pin_can_replace_it(self):
        key = self.root / 'fixture-owner'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)],
                       capture_output=True, check=True)
        allowed = 'project-owner ' + key.with_suffix('.pub').read_text(encoding='utf-8')
        self.settings.with_suffix('.allowed-signers').write_text(allowed, encoding='utf-8')
        approved = self.hashes()
        files = {authority.REQUIREMENTS: approved[PREFIX + authority.REQUIREMENTS],
                 REQUIREMENT.removeprefix(PREFIX): approved[REQUIREMENT]}
        manifest = self.write(PREFIX + authority.MANIFEST, json.dumps({'version': 1, 'project': PROJECT,
                                                                      'replaces': None, 'files': files}))
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(key), '-n', authority.NAMESPACE, str(manifest)],
                       capture_output=True, check=True)
        signed = self.commit('Save signed owner approval')
        self.assertEqual({'version': 1, 'mode': 'signed'}, authority.configured(self.repo, PROJECT))
        self.assertEqual(files, authority.verify_signed(self.repo, PROJECT, signed, required=files))
        self.write(REQUIREMENT, 'An unsigned proposal.\n')
        self.git('add', '--', REQUIREMENT)
        with self.assertRaisesRegex(ValueError, 'changed without a matching signature'):
            authority.preserve(self.repo, PROJECT, [REQUIREMENT])
        pin = {'version': 1, 'commit': self.pin}
        self.settings.write_text(json.dumps(pin), encoding='utf-8')
        self.assertEqual(pin, authority.configured(self.repo, PROJECT))
        authority.preserve(self.repo, PROJECT, [REQUIREMENT])


if __name__ == '__main__':
    unittest.main()

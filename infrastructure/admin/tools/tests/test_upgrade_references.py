from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy/tools'))
from upgrade_references import audit


def node(identifier, kind, **payload):
    return dict(id=identifier, kind=kind, payload=payload)


class UpgradeReferencesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.knowledge = self.repo / 'projects/demo/knowledge'
        self.knowledge.mkdir(parents=True)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Reference fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), '-c', 'commit.gpgsign=false',
                                        '-c', 'core.hooksPath=' + str(self.repo / 'empty-hooks'), *args]).decode().strip()

    def write(self, file, **doc):
        (self.knowledge / file).write_text(json.dumps(dict(version=1, **doc)), encoding='utf8')

    def pin(self):
        self.git('add', '--all')
        self.git('commit', '-qm', 'Fixture')
        return self.git('rev-parse', 'HEAD')

    def test_uses_exact_revision_and_reports_historical_references_separately(self):
        self.write('requirements.json', entries=[dict(id='active', kind='requirement')])
        self.write('requirements-history.json', entries=[dict(id='old', kind='obligation')])
        self.write('migration-history.json', project='demo', files=[
            dict(path='projects/demo/knowledge/archived.md', status='reference-only'),
            dict(path='projects/demo/knowledge/replaced.md', status='historical-record')])
        self.write('verified.json', text='sensitive')
        before = self.pin()
        self.write('missing.smt2')
        self.write('requirements.json', entries=[dict(id='old', kind='obligation')])
        after = self.pin()
        self.write('archived.md')
        self.write('replaced.md')
        rows = [
            node('a', 'requirement', entry='active'),
            node('b', 'obligation', entry='old', candidate='knowledge/missing.smt2'),
            node('c', 'evidence', path='knowledge/archived.md'),
            node('d', 'observation', locator='journal:knowledge/replaced.md'),
            node('e', 'observation', locator='knowledge/verified.json#result'),
            node('f', 'observation', locator='projects/demo/knowledge/verified.json'),
            node('g', 'observation', locator='journal:knowledge/replaced.md'),
            node('h', 'symbol', locator='src/main.py:run'),
            node('i', 'adoption', candidate='next-version')]
        first = audit(self.repo, 'demo', before, rows)
        self.assertEqual(first['counts'], dict(present=3, historical=4, missing=1, unknown=0))
        self.assertEqual(first['issues'], [
            dict(id='b', field='entry', status='historical'),
            dict(id='b', field='candidate', status='missing'),
            dict(id='c', field='path', status='historical'),
            dict(id='d', field='locator', status='historical'),
            dict(id='g', field='locator', status='historical')])
        self.assertEqual(first, audit(self.repo, 'demo', before, rows[::-1]))
        self.assertEqual(audit(self.repo, 'demo', after, rows)['counts'],
                         dict(present=4, historical=3, missing=1, unknown=0))
        self.assertEqual(self.git('status', '--porcelain'), '?? projects/demo/knowledge/archived.md\n'
                                                         '?? projects/demo/knowledge/replaced.md')

    def test_ambiguous_unsafe_and_foreign_inputs_do_not_leak_or_grant_access(self):
        self.write('migration-history.json', project='other', files=[dict(path='projects/demo/knowledge/private.md')])
        self.write('requirements.json', entries=[dict(id='old', kind='contract')])
        self.write('requirements-history.json', entries=[dict(id='old', kind='requirement')])
        self.write('private.md', text='sensitive')
        rows = [node('a', 'requirement', entry='old'),
                node('b', 'evidence', path='knowledge/Private.md'),
                node('c', 'observation', locator='journal:knowledge/../../other/knowledge/private.md'),
                node('d', 'observation', locator='journal:projects/other/knowledge/private.md'),
                node('e', 'evidence', path='knowledge/lost.md'),
                node('f', 'observation', locator='journal:' + str(self.repo))]
        result = audit(self.repo, 'demo', self.pin(), rows)
        self.assertEqual(result['counts'], dict(present=0, historical=0, missing=0, unknown=6))
        for text in ('private', 'sensitive', 'other', self.repo.name):
            self.assertNotIn(text, json.dumps(result).lower())

    def test_absent_history_and_malformed_requirements(self):
        self.write('requirements.json', entries=[])
        before = self.pin()
        (self.knowledge / 'requirements.json').write_text('{', encoding='utf8')
        after = self.pin()
        rows = [node('a', 'obligation', entry='missing', candidate='knowledge/model.smt2')]
        self.assertEqual(audit(self.repo, 'demo', before, rows)['counts'],
                         dict(present=0, historical=0, missing=2, unknown=0))
        self.assertEqual(audit(self.repo, 'demo', after, rows)['counts'],
                         dict(present=0, historical=0, missing=1, unknown=1))

    def test_archive_checks_chat_and_candidate_without_promoting_old_pins(self):
        chats = self.knowledge.parent / 'chats/project'
        chats.mkdir(parents=True)
        old_report = chats / 'report.md'
        old_report.write_text('private old result', encoding='utf8')
        self.write('candidate.smt2')
        self.write('same.json', content='different in archive')
        old = self.pin()
        old_report.unlink()
        (self.knowledge / 'candidate.smt2').unlink()
        (chats / 'now.md').write_text('private current result', encoding='utf8')
        self.write('same.json', content='current')
        new = self.pin()
        rows = [
            node('a', 'observation', locator='chats/project/report.md#fragment'),
            node('b', 'observation', locator='journal:projects/demo/chats/project/report.md'),
            node('c', 'obligation', candidate='knowledge/candidate.smt2'),
            node('d', 'observation', locator=f'meta@{old}:projects/demo/knowledge/same.json'),
            node('e', 'observation', locator=f'org/meta@{old}:projects/demo/chats/project/now.md'),
            node('f', 'observation', locator='projects/demo/chats/project/now.md'),
            node('g', 'observation', locator='journal:knowledge/same.json')]
        without = audit(self.repo, 'demo', new, rows)
        self.assertEqual(without['counts'], dict(present=2, historical=0, missing=3, unknown=2))
        self.assertNotIn('archive', without)
        result = audit(self.repo, 'demo', new, rows, archive=(self.repo, old))
        self.assertEqual(result['counts'], dict(present=2, historical=4, missing=1, unknown=0))
        self.assertEqual(result['archive'], dict(revision=old, matchedFields=4, distinctFiles=3))
        self.assertEqual(result['issues'][-1], dict(id='e', field='locator', status='missing'))
        for text in ('report.md', 'private', 'same.json', 'project/', self.repo.name):
            self.assertNotIn(text, json.dumps(result))
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(result, audit(self.repo, 'demo', new, rows[::-1], archive=(self.repo, old)))

    def test_project_relative_path(self):
        self.write('report.json')
        rows = [node('a','evidence',path='projects/demo/knowledge/report.json')]
        self.assertEqual(audit(self.repo,'demo',self.pin(),rows)['counts']['present'],1)

    def test_local_artifact_is_never_opened(self):
        self.write('report.json')
        rows = [node('a','observation',locator='local/report.json')]
        self.assertEqual(audit(self.repo,'demo',self.pin(),rows)['diagnostics'][0]['reason'],
                         'local-artifact-unverified')

    def test_missing_archive_is_distinct_from_missing_blob(self):
        self.write('report.json')
        current = self.pin()
        rows = [node('a','observation',locator=f'meta@{current}:projects/demo/knowledge/lost.md')]
        self.assertEqual(audit(self.repo,'demo',current,rows)['diagnostics'][0]['reason'],
                         'archive-not-supplied')
        self.assertEqual(audit(self.repo,'demo',current,rows,archive=(self.repo,current))['diagnostics'][0]['reason'],
                         'absent-at-pinned-revision')

    def test_foreign_project_unselected_and_short_archive_pins_are_unknown(self):
        self.write('file.json')
        old = self.pin()
        self.write('migration-history.json', project='demo', files=[dict(path='projects/demo/knowledge/absent')])
        new = self.pin()
        locators = [f'meta@{old[:7]}:projects/demo/knowledge/file.json',
                    f'meta@{new}:projects/demo/knowledge/file.json',
                    f'meta@{old}:projects/other/knowledge/file.json',
                    f'meta@{old}:projects/demo/chats/../knowledge/file.json',
                    'chats/../../other/knowledge/file.json']
        rows = [node(str(i), 'observation', locator=loc) for i, loc in enumerate(locators)]
        rows.append(node('old-hint', 'evidence', path='knowledge/absent'))
        result = audit(self.repo, 'demo', new, rows, archive=(self.repo, old))
        self.assertEqual(result['counts'], dict(present=0, historical=1, missing=0, unknown=5))
        self.assertEqual(result['archive'], dict(revision=old, matchedFields=0, distinctFiles=0))
        with self.assertRaises(ValueError):
            audit(self.repo, 'demo', new, rows, archive=(self.repo, old[:7]))

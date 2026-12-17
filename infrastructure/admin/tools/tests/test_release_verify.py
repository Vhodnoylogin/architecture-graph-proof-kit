"""Local release evidence is bound to one exact, clean Git checkout."""
from importlib.util import module_from_spec, spec_from_file_location
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = spec_from_file_location('release_verify', Path(__file__).resolve().parents[1] / 'release-verify.py')
tool = module_from_spec(spec)
spec.loader.exec_module(tool)


class LocalReleaseVerificationTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows extended-length paths')
    def test_cleans_extended_length_fixture_paths(self):
        temporary = tool.TemporaryDirectory(prefix='agpk-long-fixture-')
        root = Path(temporary.name)
        deep = root.joinpath(*(['segment' * 5] * 8), 'evidence.txt')
        extended = Path('\\\\?\\' + str(deep))
        extended.parent.mkdir(parents=True)
        extended.write_text('fixture', encoding='utf-8')
        temporary.cleanup()
        self.assertFalse(root.exists())

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        self.repo = folder / 'source'
        self.repo.mkdir()
        self.logs = folder / 'logs'
        self.logs.mkdir()
        self.env = tool.environment()
        self.git('init', '-q', '-b', 'main')
        self.source = self.repo / 'source.txt'
        self.source.write_text('initial\n', encoding='utf-8')
        self.git('add', '--', 'source.txt')
        self.git('-c', 'user.name=Local Check', '-c', 'user.email=local@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Source')
        self.commit = self.git('rev-parse', 'HEAD').stdout.decode('ascii').strip()

    def git(self, *args):
        return tool.git(self.repo, self.env, *args)

    def test_rejects_wrong_dirty_or_hidden_checkout(self):
        self.assertIsNone(tool.snapshot(self.repo, self.commit, self.env))
        with self.assertRaisesRegex(ValueError, 'full lowercase SHA'):
            tool.snapshot(self.repo, self.commit[:8], self.env)
        with self.assertRaisesRegex(ValueError, 'expected'):
            tool.snapshot(self.repo, 'f' * 40, self.env)
        self.source.write_text('changed\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'clean checkout'):
            tool.snapshot(self.repo, self.commit, self.env)
        self.git('update-index', '--assume-unchanged', 'source.txt')
        with self.assertRaisesRegex(ValueError, 'assume-unchanged'):
            tool.snapshot(self.repo, self.commit, self.env)

    def test_keeps_pass_and_failure_evidence_without_external_git_access(self):
        steps = [('transport', [sys.executable, '-c',
                                'import os; print(os.environ["GIT_ALLOW_PROTOCOL"])']),
                 ('failure', [sys.executable, '-c', 'raise SystemExit(9)'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env)
        self.assertEqual(report['commit'], self.commit)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual([row['status'] for row in report['results']], ['passed', 'failed'])
        self.assertEqual(report['results'][1]['exitCode'], 9)
        self.assertEqual(report['results'][0]['logSha256'],
                         sha256((self.logs / 'transport.log').read_bytes()).hexdigest())
        self.assertEqual((self.logs / 'transport.log').read_bytes().strip(), b'file')
        failed_remote = tool.git(self.repo, self.env, 'ls-remote', 'https://example.invalid/remote.git', check=False)
        self.assertNotEqual(failed_remote.returncode, 0)
        self.assertIn(b"transport 'https' not allowed", failed_remote.stderr)

    def test_invalidates_a_run_that_changes_the_checkout(self):
        steps = [('mutate', [sys.executable, '-c',
                             'from pathlib import Path; Path("source.txt").write_text("changed")']),
                 ('unreachable', [sys.executable, '-c', 'raise SystemExit(0)'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env)
        self.assertEqual(report['status'], 'invalidated')
        self.assertEqual([row['status'] for row in report['results']], ['invalidated', 'not-run'])
        self.assertFalse((self.logs / 'unreachable.log').exists())

    def test_uses_the_explicit_short_scratch_directory(self):
        scratch = self.repo.parent / 'tmp'
        scratch.mkdir()
        steps = [('temporary', [sys.executable, '-c', 'import tempfile; print(tempfile.gettempdir())'])]
        report = tool.verify(self.repo, self.commit, steps, self.logs, self.env, scratch_root=scratch)
        actual = Path((self.logs / 'temporary.log').read_text(encoding='utf-8').strip())
        self.assertEqual(actual, Path(report['scratch']))
        self.assertEqual(actual.parent, scratch)
        self.assertTrue(report['scratchRemoved'])
        self.assertFalse(actual.exists())

    def test_defaults_keep_common_checks_and_require_an_exact_explicit_tlc_jar(self):
        args = SimpleNamespace(checks=tool.DEFAULT_CHECKS, commit=self.commit,
                               metta_python=None, smt_python=None, tlc_jar=None)
        self.assertEqual([name for name, _ in tool.make_checks(args, self.logs)],
                         ['unit', 'selftest', 'formal', 'dolt-selftest', 'architecture-smt', 'architecture-tlc',
                          'package'])
        args.checks = ('dolt',)
        self.assertEqual([name for name, _ in tool.make_checks(args, self.logs)], ['dolt-unit', 'dolt-selftest'])
        args.tlc_jar = self.logs / 'runtime.jar'
        args.tlc_jar.write_bytes(b'not the pinned bytes')
        with self.assertRaisesRegex(ValueError, 'pinned SHA-256'):
            tool.make_checks(args, self.logs)

    def test_reports_missing_runtime_and_unselected_stages_without_qualification(self):
        report = tool.verify(self.repo, self.commit, [('architecture-tlc', None)], self.logs, self.env)
        tool.qualify(report, self.logs, full=False)
        self.assertEqual(report['status'], 'blocked')
        self.assertFalse(report['qualified'])
        self.assertEqual(report['results'][0]['status'], 'blocked')
        self.assertIn('--tlc-jar', report['results'][0]['detail'])
        self.assertCountEqual([row['check'] for row in report['results']], [*tool.CHECK_NAMES.values(), 'hyperon'])
        self.assertTrue(all(row['status'] == 'not-selected' for row in report['results'][1:]))

    def test_selected_passing_check_is_only_partial(self):
        report = {'status': 'passed', 'commit': self.commit, 'results': [{'check': 'formal', 'status': 'passed'}]}
        tool.qualify(report, self.logs, full=False)
        self.assertEqual(report['status'], 'partial')
        self.assertFalse(report['qualified'])
        with self.assertRaisesRegex(ValueError, 'every mandatory'):
            tool.qualify(dict(report, status='passed'), self.logs, full=True)

    def build_candidate(self, text):
        from package_runtime import build_release

        (self.repo / 'AI.md').write_text(text, encoding='ascii')
        (self.repo / '.gitattributes').write_bytes(b'LICENSE -text\n')
        (self.repo / 'LICENSE').write_bytes((Path(__file__).resolve().parents[4] / 'LICENSE').read_bytes())
        self.git('add', '--', 'AI.md', 'LICENSE', '.gitattributes')
        self.git('-c', 'user.name=Local Check', '-c', 'user.email=local@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Candidate')
        return build_release(self.repo, 'HEAD', self.logs / 'candidate')

    def receipt(self, pin, previous=None):
        from package_runtime import package

        required = tool.UPGRADE_CHECKS if previous else tool.RELEASE_CHECKS
        steps = {name: {'check': name, 'status': 'passed'} for name in required}
        steps['packaged-genesis']['architecture'] = pin
        steps['reviewed-controls'].update(architecture=pin, observations=tool.CONTROL_COUNTS)
        folder = self.logs/'assertions'
        folder.mkdir(exist_ok=True)
        report = dict(revision=pin['sourceCommit'],byRequirement={'sample':{'detected':1}},
                      acceptance=False,semanticReview='pending')
        payload = json.dumps(report).encode()
        (folder/'report.json').write_bytes(payload)
        steps['unittest-assertion-controls'].update(revision=pin['sourceCommit'],
            byRequirement=report['byRequirement'],reportSha256=sha256(payload).hexdigest())
        with package(pin, self.logs / 'candidate') as (_, files):
            hashes = {name: item['sha256'] for name, item in files.items()}
        steps['identical-core-across-projects'].update(
            files=len(files), archiveSha256=pin['sha256'],
            contentSha256=sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest())
        document = {'status': 'passed', 'architecture': pin, 'steps': list(steps.values())}
        if previous:
            document.update(status='rehearsed', profile='local-package-rehearsal',
                            previousArchitecture=previous, excluded=['publication'])
            document['steps'].insert(0, {'check': 'packaged-genesis', 'status': 'passed', 'architecture': previous})
        else:
            steps['candidate-build']['architecture'] = pin
        (self.logs / 'package.json').write_text(json.dumps(document))
        return document

    def report(self, pin, *, upgrade=False):
        stages = (('upgrade-unit', 'formal', 'architecture-smt', 'architecture-tlc', 'local-package-upgrade')
                  if upgrade else tool.CHECK_NAMES.values())
        return {'commit': pin['sourceCommit'], 'status': 'passed', 'results': [
            {'check': name, 'status': 'passed', 'testCount': 2, 'skippedTests': 0} for name in stages]}

    def test_consistent_pre_license_archive_cannot_qualify_as_new_release(self):
        from package_runtime import build_release
        (self.repo / 'AI.md').write_text('Legacy source', encoding='ascii')
        self.git('add', '--', 'AI.md')
        self.git('-c', 'user.name=Local Check', '-c', 'user.email=local@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Historical source')
        pin = build_release(self.repo, 'HEAD', self.logs / 'candidate')
        self.receipt(pin)
        with self.assertRaisesRegex(ValueError, 'Apache-2.0 LICENSE'):
            tool.qualify(self.report(pin), self.logs, full=True)

    def test_control_receipt_cannot_be_replaced_after_observation(self):
        pin = self.build_candidate('Source')
        self.receipt(pin)
        (self.logs/'assertions/report.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'control evidence'):
            tool.qualify(self.report(pin),self.logs,full=True)

    def test_local_upgrade_needs_the_exact_previous_and_candidate_bytes_and_all_local_stages(self):
        prior = self.build_candidate('Previous')
        pin = self.build_candidate('Current')
        previous = prior['sourceCommit']
        report = self.report(pin, upgrade=True)
        document = self.receipt(pin, prior)
        tool.verify_local_upgrade(report, self.logs, previous)
        self.assertTrue(report['localUpgradeVerified'])
        self.assertFalse(report['qualified'])
        with self.assertRaisesRegex(ValueError, 'pair'):
            tool.verify_local_upgrade(report, self.logs, self.commit)
        (self.logs / 'candidate' / (prior['sha256'] + '.zip')).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'archive differs'):
            tool.verify_local_upgrade(report, self.logs, previous)
        document['steps'].pop()
        (self.logs / 'package.json').write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, 'missing required|Missing required'):
            tool.verify_local_upgrade(report, self.logs, previous)
        report['results'].pop()
        with self.assertRaisesRegex(ValueError, 'every listed stage'):
            tool.verify_local_upgrade(report, self.logs, previous)

    def test_release_requires_current_shared_context_with_exact_changed_sources(self):
        with self.assertRaisesRegex(ValueError, 'AI.md.*missing'):
            tool.require_current_knowledge(self.repo)
        records = {}
        for name in ('AI.md', 'infrastructure/admin/knowledge/architecture.md'):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'Rule')
            records[name] = {'documentSha256': sha256(b'Rule').hexdigest(),
                             'sources': {'README.md': sha256(b'Decision').hexdigest()}}
        readme = self.repo / 'README.md'
        readme.write_bytes(b'Decision')
        manifest = self.repo / 'infrastructure/admin/knowledge/knowledge-checks.json'
        manifest.write_text(json.dumps({'version': 1, 'records': records}), encoding='utf-8')
        self.assertEqual([record['status'] for record in tool.require_current_knowledge(self.repo)],
                         ['current', 'current'])
        readme.write_bytes(b'New decision')
        with self.assertRaisesRegex(ValueError, 'AI.md.*needs_review.*README.md'):
            tool.require_current_knowledge(self.repo)

    def test_only_the_exact_accepted_archive_is_released(self):
        pin = self.build_candidate('Release')
        self.receipt(pin)
        candidate = self.logs / 'candidate' / (pin['sha256'] + '.zip')
        payload = candidate.read_bytes()
        candidate.write_bytes(b'other bytes')
        release_dir = self.logs / 'release'
        report = self.report(pin)
        with self.assertRaisesRegex(ValueError, 'differs'):
            tool.qualify(report, self.logs, full=True, release_dir=release_dir)
        self.assertFalse(report['qualified'])
        self.assertFalse(release_dir.exists())
        candidate.write_bytes(payload)
        # A platform-specific skip still permits qualification after real tests ran.
        report['results'][0]['skippedTests'] = 1
        tool.qualify(report, self.logs, full=True, release_dir=release_dir)
        self.assertTrue(report['qualified'])
        self.assertEqual(Path(report['releasedTo']).read_bytes(), payload)

    def test_full_release_requires_executed_tests_and_unique_stages(self):
        pin = self.build_candidate('Release')
        self.receipt(pin)
        for count, skipped in ((0, 0), (2, 2), (1, -1), (True, 0), (1, None), ('1', 0)):
            with self.subTest(count=count, skipped=skipped):
                report = self.report(pin)
                report['results'][0].update(testCount=count, skippedTests=skipped)
                with self.assertRaisesRegex(ValueError, 'executed unit tests'):
                    tool.qualify(report, self.logs, full=True)
                self.assertFalse(report['qualified'])
        report = self.report(pin)
        report['results'].append({'check': 'unit', 'status': 'failed'})
        with self.assertRaisesRegex(ValueError, 'exactly once'):
            tool.qualify(report, self.logs, full=True)
        report = self.report(pin)
        report['results'].append({'check': 'hyperon', 'status': 'passed', 'testCount': 7, 'skippedTests': 1})
        with self.assertRaisesRegex(ValueError, 'Hyperon'):
            tool.qualify(report, self.logs, full=True)

    def test_full_release_checks_step_coverage_and_binding_before_copy(self):
        pin = self.build_candidate('Release')
        document = self.receipt(pin)
        steps = document['steps']
        for name in ('package-update', 'read-only-source', 'workflow-3-native-lean',
                     'advisory-workflow-native-lean', 'chat-graph-observation-native-lean'):
            self.assertIn(name, [step['check'] for step in steps])
        incomplete = [[], steps + [steps[0]], steps + [{'check': 'package-update', 'status': 'failed'}]]
        incomplete.extend(steps[:i] + steps[i + 1:] for i in range(len(steps)))
        for name, update in [('package-update', {'status': 'failed'}),
                             ('packaged-genesis', {'architecture': {}}),
                             ('candidate-build', {'architecture': {}}),
                             ('reviewed-controls', {'architecture': {}}),
                             ('reviewed-controls', {'observations': dict(tool.CONTROL_COUNTS, keyFaults=1)}),
                             ('identical-core-across-projects', {'contentSha256': '0' * 64})]:
            incomplete.append([dict(row, **update) if row['check'] == name else row for row in steps])
        for index, changed in enumerate(incomplete):
            with self.subTest(index=index):
                (self.logs / 'package.json').write_text(json.dumps(dict(document, steps=changed)))
                report = self.report(pin)
                with self.assertRaises(ValueError):
                    tool.qualify(report, self.logs, full=True, release_dir=self.logs / 'release')
                self.assertFalse(report['qualified'])
                self.assertFalse((self.logs / 'release').exists())

    def test_matching_digest_for_invalid_zip_cannot_qualify(self):
        pin = self.build_candidate('Release')
        document = self.receipt(pin)
        payload = b'not a zip'
        pin['sha256'] = sha256(payload).hexdigest()
        (self.logs / 'candidate' / (pin['sha256'] + '.zip')).write_bytes(payload)
        for step in document['steps']:
            if step['check'] == 'identical-core-across-projects':
                step['archiveSha256'] = pin['sha256']
        (self.logs / 'package.json').write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, 'verified manifest'):
            tool.qualify(self.report(pin), self.logs, full=True)

    def test_removes_ambient_git_override_and_unpinned_native_test_selection(self):
        with patch.dict(os.environ, {'GIT_CONFIG_COUNT': '2', 'GIT_DIR': 'other', 'DOLT_TEST_BINARY': 'other'}):
            environment = tool.environment()
        self.assertNotIn('GIT_CONFIG_COUNT', environment)
        self.assertNotIn('GIT_DIR', environment)
        self.assertNotIn('DOLT_TEST_BINARY', environment)

    def test_refuses_known_external_execution_hosts(self):
        for marker in ('GITHUB_ACTIONS', 'CLAUDE_CODE_REMOTE'):
            for value in ('true', '1'):
                with self.subTest(marker=marker, value=value), patch.dict(os.environ, {marker: value}):
                    with self.assertRaisesRegex(ValueError, marker):
                        tool.require_workstation()


if __name__ == '__main__':
    unittest.main()

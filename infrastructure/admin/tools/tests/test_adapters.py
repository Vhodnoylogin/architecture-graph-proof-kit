"""Контракты клиентских адаптеров: сохранность настроек, события и выбор среды."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import codex_harness
import claude_harness
import cycle_supervisor
import save

spec = importlib.util.spec_from_file_location('codex_hook', REPO / 'infrastructure/deploy/tools/hooks/codex_autosave.py')
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


claude_spec = importlib.util.spec_from_file_location(
    'claude_hook', REPO / 'infrastructure/deploy/tools/hooks/claude_autosave.py')
claude_hook = importlib.util.module_from_spec(claude_spec)
claude_spec.loader.exec_module(claude_hook)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.enterContext(patch.dict(os.environ, {'AGPK_HOST_STATE': str(self.root / 'host')}))
        self.repo = self.root / 'wt-meta'
        (self.repo / 'projects' / 'demo').mkdir(parents=True)
        (self.repo / 'projects/demo/AI.md').write_text('# Предмет\n', encoding='utf-8')
        (self.repo / 'AI.md').write_text('# Общая карта\n', encoding='utf-8')
        skill = self.repo / 'infrastructure/adapters/codex/skills/codex-project-open/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('# Продолжение\n', encoding='utf-8')
        self.paths = SimpleNamespace(local=self.root / 'local', repo=self.repo,
                                     repo_project=self.repo / 'projects' / 'demo', project_id='demo')

    def tearDown(self):
        self.temp.cleanup()

    def test_install_preserves_owner_map_and_foreign_hooks_without_duplicates(self):
        (self.root / 'AGENTS.md').write_text('# Мои правила\n', encoding='utf-8')
        path = self.root / '.codex/hooks.json'
        path.parent.mkdir()
        path.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [{'command': 'owner-hook', 'type': 'command'}]}]}}))
        for _ in range(2):
            codex_harness.sync_root(self.root, self.repo, 'demo', hooks=True)
        self.assertIn('# Мои правила', (self.root / 'AGENTS.md').read_text(encoding='utf-8'))
        entries = json.loads(path.read_text())['hooks']['Stop']
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]['hooks'][0]['command'], 'owner-hook')
        self.assertFalse((self.root / '.claude').exists())
        self.assertEqual(json.loads((self.root / 'local/paths.json').read_text())['aiAdapter'], 'codex')

    def enroll_product(self):
        policy = self.repo / 'projects/demo/knowledge/product-controls.json'
        policy.parent.mkdir()
        policy.write_text('{"version":1,"products":{"tool":{"requiredChecks":["test"],"workflow":2}}}')
        script = self.repo / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        script.parent.mkdir(parents=True)
        script.write_text('pass\n')

    def test_product_policy_automatically_configures_codex_edit_hooks_without_autosave(self):
        codex_harness.sync_root(self.root, self.repo, 'demo')
        path = self.root / '.codex/hooks.json'
        self.assertFalse(path.exists())
        self.assertFalse(cycle_supervisor.enabled(self.repo, 'demo'))
        self.enroll_product()
        existing = {'matcher': 'example', 'hooks': [{'type': 'command', 'command': 'owner-hook'}]}
        path.parent.mkdir()
        path.write_text(json.dumps({'hooks': {'PreToolUse': [existing]}}))
        for _ in range(2):
            self.assertTrue(any('client trust' in line for line in
                                codex_harness.sync_root(self.root, self.repo, 'demo')))
        self.assertTrue(cycle_supervisor.enabled(self.repo, 'demo'))
        body = path.read_text()
        entries = json.loads(body)['hooks']['PreToolUse']
        self.assertEqual(entries[0], existing)
        self.assertEqual(len(entries), 2)
        self.assertIn('cycle-client-hook.py', entries[1]['hooks'][0]['command'])
        self.assertNotIn('codex_autosave.py', body)

    def test_product_policy_automatically_configures_claude_request_hooks(self):
        self.enroll_product()
        messages = claude_harness.sync_root(self.root, self.repo, 'demo')
        self.assertTrue(any('client trust' in line for line in messages))
        self.assertTrue(cycle_supervisor.enabled(self.repo, 'demo'))
        path = self.root / '.claude/settings.json'
        expected = path.read_bytes()
        self.assertIn(b'cycle-client-hook.py', expected)
        self.assertEqual([group['matcher'] for group in json.loads(expected)['hooks']['PreToolUse']], ['^(Bash|Edit|Write|MultiEdit)$'])
        self.assertEqual(claude_harness.sync_root(self.root, self.repo, 'demo'), [])
        self.assertEqual(path.read_bytes(), expected)

    def test_changed_local_skill_blocks_update_before_owner_map_changes(self):
        codex_harness.sync_root(self.root, self.repo, 'demo')
        before = (self.root / 'AGENTS.md').read_bytes()
        (self.root / '.agents/skills/codex-project-open/SKILL.md').write_text('owner edit')
        with self.assertRaisesRegex(ValueError, 'edited'):
            codex_harness.sync_root(self.root, self.repo, 'demo')
        self.assertEqual((self.root / 'AGENTS.md').read_bytes(), before)

    def test_adapter_refuses_different_active_project(self):
        self.paths.local.mkdir()
        (self.paths.local / 'paths.json').write_text('{"projectId":"other"}')
        with self.assertRaisesRegex(ValueError, 'Another чат-проект'):
            codex_harness.sync_root(self.root, self.repo, 'demo')
        self.assertFalse((self.root / 'AGENTS.md').exists())

    def test_claude_renamed_hooks_replace_legacy_and_keep_owner_hooks(self):
        target = self.root / '.claude'
        target.mkdir()
        for name in ('claude_guard.py', 'claude_autosave.py'):
            path = self.repo / 'infrastructure/deploy/tools/hooks' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('pass')
        (target / 'settings.json').write_text(json.dumps({'hooks': {'Stop': [{'hooks': [{'command': 'python autosave.py stop'}]}, {'hooks': [{'command': 'owner-hook'}]}]}}))
        claude_harness.set_hooks(self.repo, target, sys.executable)
        commands = [h['command'] for e in json.loads((target / 'settings.json').read_text())['hooks']['Stop'] for h in e['hooks']]
        self.assertEqual(len(commands), 2)
        self.assertIn('owner-hook', commands)
        self.assertTrue(any('claude_autosave.py' in c for c in commands))

    def test_claude_start_and_prompt_do_not_synchronize(self):
        with patch.object(claude_hook, 'P', self.paths), \
                patch.object(claude_hook.subprocess, 'run') as run, redirect_stdout(io.StringIO()):
            self.assertEqual(claude_hook.on_hook('start', {}), 0)
            self.assertEqual(claude_hook.on_hook('prompt', {}), 0)
        run.assert_not_called()

    def test_claude_stop_attempts_local_save_and_completes_even_if_it_fails(self):
        transcript = self.root / 'claude-transcript.jsonl'
        transcript.write_text('', encoding='utf-8')
        self.paths.deploy_tools = self.repo / 'infrastructure/deploy/tools'
        self.paths.project = self.root
        event = {'session_id': 'session', 'transcript_path': str(transcript)}
        with patch.object(claude_hook, 'P', self.paths), patch.object(claude_hook, 'write_log') as write, \
                patch.object(claude_hook, 'nudge', return_value='Goal advice'), \
                patch.object(claude_hook.subprocess, 'run',
                             return_value=subprocess.CompletedProcess([], 1, stdout='failed', stderr='')) as run, \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(claude_hook.on_hook('stop', event), 0)
        write.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[2:4], ['--auto', '--local-only'])
        self.assertNotIn('--push', argv)
        result = json.loads(out.getvalue())
        self.assertEqual(set(result), {'systemMessage'})
        self.assertIn('save-local-state.json', result['systemMessage'])
        self.assertIn('Goal advice', result['systemMessage'])
        self.assertNotIn('saved', json.loads((self.paths.local / 'hooks/session.json').read_text()))

    def test_claude_stop_scans_unsaved_knowledge_before_committing(self):
        transcript = self.root / 'claude-transcript.jsonl'
        transcript.write_text('', encoding='utf-8')
        changed = self.paths.repo_project / 'knowledge.md'
        changed.write_text('new unchecked fact', encoding='utf-8')
        event = {'session_id': 'session', 'transcript_path': str(transcript)}

        def save(_message):
            self.assertTrue(changed.is_file())
            changed.unlink()
            return 0, ''

        def inspect(_state):
            self.assertEqual(changed.read_text(encoding='utf-8'), 'new unchecked fact')
            return 'Knowledge advice'

        with patch.object(claude_hook, 'P', self.paths), \
                patch.object(claude_hook, 'unchecked_msg', side_effect=inspect) as inspect_knowledge, \
                patch.object(claude_hook, 'run_save', side_effect=save) as save_local, \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(claude_hook.on_hook('stop', event), 0)
        inspect_knowledge.assert_called_once()
        save_local.assert_called_once()
        self.assertEqual(json.loads(out.getvalue()), {'systemMessage': 'Knowledge advice'})

    def test_claude_stop_saves_after_advice_scan_failure(self):
        transcript = self.root / 'claude-transcript.jsonl'
        transcript.write_text('', encoding='utf-8')
        event = {'session_id': 'session', 'transcript_path': str(transcript)}
        with patch.object(claude_hook, 'P', self.paths), \
                patch.object(claude_hook, 'unchecked_msg', side_effect=FileNotFoundError('moved inputs')), \
                patch.object(claude_hook, 'run_save', return_value=(0, '')) as save_local:
            self.assertEqual(claude_hook.on_hook('stop', event), 0)
        save_local.assert_called_once()

    def test_claude_large_read_is_advisory(self):
        path = self.root / 'large.txt'
        path.write_text('line\n' * 401, encoding='utf-8')
        tool = REPO / 'infrastructure/deploy/tools/hooks/claude_guard.py'
        event = {'tool_name': 'Read', 'tool_input': {'file_path': str(path)}}

        def run():
            return subprocess.run([sys.executable, str(tool)], input=json.dumps(event),
                                  capture_output=True, encoding='utf-8', check=True).stdout

        result = json.loads(run())
        self.assertEqual(set(result), {'systemMessage'})
        self.assertIn('offset', result['systemMessage'])
        event['tool_input']['offset'] = 3
        self.assertEqual(run(), '')

    def test_stop_retry_deduplicates_record_and_marks_success_only_after_save(self):
        data = {'hook_event_name': 'Stop', 'session_id': '../unsafe', 'turn_id': 't1', 'last_assistant_message': 'private reply'}
        runner = Mock(side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)])
        with self.assertRaisesRegex(RuntimeError, 'save-local-state.json'):
            hook.handle(data, paths=self.paths, runner=runner)
        self.assertFalse(json.loads(next((self.paths.local / 'codex-hooks').glob('*.json')).read_text())['saved'])
        hook.handle(data, paths=self.paths, runner=runner)
        hook.handle(data, paths=self.paths, runner=runner)
        self.assertEqual(runner.call_count, 2)
        records = list((self.repo / 'projects/demo/sessions').rglob('*.md'))
        self.assertEqual(len(records), 1)
        self.assertNotIn('private reply', records[0].read_text(encoding='utf-8'))
        self.assertNotIn('--push', runner.call_args.args[0])
        self.assertIn('--local-only', runner.call_args.args[0])

    def test_stop_push_can_follow_local_save_without_second_record(self):
        data = {'hook_event_name': 'Stop', 'session_id': 's', 'turn_id': 't'}
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        hook.handle(data, paths=self.paths, runner=runner)
        hook.handle(data, paths=self.paths, runner=runner, push=True)
        self.assertEqual(runner.call_count, 2)
        self.assertIn('--push', runner.call_args.args[0])
        self.assertNotIn('--local-only', runner.call_args.args[0])
        self.assertEqual(len(list((self.repo / 'projects/demo/sessions').rglob('*.md'))), 1)

    def test_stop_locally_commits_then_fetches_merges_and_pushes_only_on_opt_in(self):
        origin = self.root / 'origin.git'
        git_trace = self.root / 'local-git-trace.jsonl'

        def git(cwd, *args):
            result = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True,
                                    text=True, encoding='utf-8')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout.strip()

        def run_save(command, **kwargs):
            if '--local-only' in command:
                kwargs['env'] = dict(os.environ, GIT_ALLOW_PROTOCOL='', GIT_TRACE2_EVENT=str(git_trace))
            result = subprocess.run(command, **kwargs)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result

        for name in ('infrastructure', '.claude', '.github'):
            source = REPO / name
            if source.is_dir():
                shutil.copytree(source, self.repo / name, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('.gitignore', '.gitattributes', 'CLAUDE.md', 'AGENTS.md', 'README.md'):
            shutil.copyfile(REPO / name, self.repo / name)
        self.paths.local.mkdir()
        (self.paths.local / 'paths.json').write_text('{"aiAdapter":"codex","projectId":"demo"}')
        sync_status = self.paths.local / 'save-state.json'
        sync_status.write_text('{"ok":false,"reason":"previous push failed"}')
        git(self.root, 'init', '--bare', '-q', '-b', 'main', str(origin))
        git(self.repo, 'init', '-q', '-b', 'main')
        git(self.repo, 'config', 'user.name', 'codex-adapter-test')
        git(self.repo, 'config', 'user.email', 'test@local')
        git(self.repo, 'add', '.')
        git(self.repo, 'update-index', '--chmod=+x', 'infrastructure/deploy/tools/hooks/pre-commit')
        git(self.repo, 'commit', '-qm', 'base')
        base = git(self.repo, 'rev-parse', 'HEAD')
        git(self.repo, 'branch', 'projects/demo')
        git(self.repo, 'remote', 'add', 'origin', str(origin))
        git(self.repo, 'push', '-q', 'origin', 'main', 'projects/demo')
        (self.repo / 'AI.md').write_text('# Incoming common map\n', encoding='utf-8')
        git(self.repo, 'commit', '-qam', 'new main')
        incoming = git(self.repo, 'rev-parse', 'HEAD')
        git(self.repo, 'push', '-q', 'origin', 'main')
        git(self.repo, 'update-ref', 'refs/remotes/origin/main', base)
        git(self.repo, 'switch', '-q', 'projects/demo')

        data = {'hook_event_name': 'Stop', 'session_id': 's', 'turn_id': 't'}
        hook.handle(data, paths=self.paths, runner=run_save)
        commands = {event.get('name') for event in map(json.loads, git_trace.read_text(encoding='utf-8').splitlines())
                    if event['event'] == 'cmd_name'}
        self.assertIn('commit', commands)
        self.assertTrue(commands.isdisjoint({'fetch', 'merge', 'pull', 'push'}), commands)
        local_commit = git(self.repo, 'rev-parse', 'HEAD')
        self.assertNotEqual(local_commit, base)
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD^', 'origin/main').splitlines(), [base, base])
        self.assertEqual(git(origin, 'rev-parse', 'projects/demo'), base)
        local_status = self.paths.local / 'save-local-state.json'
        self.assertTrue(json.loads(local_status.read_text(encoding='utf-8'))['ok'])
        self.assertEqual(json.loads(sync_status.read_text(encoding='utf-8'))['reason'], 'previous push failed')
        hook_state = next((self.paths.local / 'codex-hooks').glob('*.json'))
        self.assertFalse(json.loads(hook_state.read_text(encoding='utf-8'))['pushed'])

        hook.handle(data, paths=self.paths, runner=run_save, push=True)
        self.assertEqual(git(self.repo, 'rev-parse', 'origin/main'), incoming)
        self.assertEqual(git(self.repo, 'merge-base', 'HEAD', incoming), incoming)
        self.assertEqual(git(self.repo, 'merge-base', 'HEAD', local_commit), local_commit)
        self.assertEqual(git(origin, 'rev-parse', 'projects/demo'), git(self.repo, 'rev-parse', 'HEAD'))
        self.assertTrue(json.loads(sync_status.read_text(encoding='utf-8'))['ok'])
        self.assertTrue(json.loads(hook_state.read_text(encoding='utf-8'))['pushed'])
        self.assertEqual(len(list((self.repo / 'projects/demo/sessions').rglob('*.md'))), 1)

    def test_hook_wire_output_is_json_even_on_bad_input(self):
        result = subprocess.run([sys.executable, str(REPO / 'infrastructure/deploy/tools/hooks/codex_autosave.py')], input='[]', capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0)
        self.assertIn('systemMessage', json.loads(result.stdout))

    def test_package_autosave_stays_offline_until_opted_in(self):
        self.paths.local.mkdir()
        (self.paths.local / 'package-runtime.json').write_text('{}', encoding='utf-8')
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        for event in ('SessionStart', 'UserPromptSubmit'):
            self.assertEqual(hook.handle({'hook_event_name': event}, paths=self.paths, runner=runner), {})
        runner.assert_not_called()
        self.assertFalse((self.paths.local / 'save-state.json').exists())
        hook.handle({'hook_event_name': 'Stop', 'session_id': 's', 'turn_id': 't'},
                    paths=self.paths, runner=runner)
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(runner.call_args.args[0][2:4], ['--auto', '--local-only'])
        for event in ('SessionStart', 'UserPromptSubmit'):
            runner.reset_mock()
            hook.handle({'hook_event_name': event}, push=True, paths=self.paths, runner=runner)
            self.assertEqual(runner.call_count, 1)
            self.assertEqual(runner.call_args.args[0][2:], ['--pull'])

    def test_prompt_refreshes_without_push_and_reports_failure(self):
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=test', '-c', 'user.email=test@local',
                        'commit', '-qm', 'legacy journal', '--allow-empty'], check=True)
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        output = hook.handle({'hook_event_name': 'UserPromptSubmit'}, paths=self.paths, runner=runner)
        self.assertIn('systemMessage', output)
        self.assertEqual(runner.call_args.args[0][-1], '--pull')
        self.assertNotIn('--push', runner.call_args.args[0])
        runner.return_value = SimpleNamespace(returncode=1)
        with self.assertRaises(RuntimeError):
            hook.handle({'hook_event_name': 'SessionStart'}, paths=self.paths, runner=runner)

    def test_selected_codex_adapter_does_not_call_claude_or_mirror_claude_map(self):
        with patch.object(save, 'local_cfg', return_value={'aiAdapter': 'codex'}), \
             patch.object(codex_harness, 'sync_root', return_value=[]) as codex, \
             patch.object(claude_harness, 'sync_root') as claude:
            self.assertEqual(save.map_pairs(), [])
            self.assertEqual(save.sync_adapter(), [])
        codex.assert_called_once()
        claude.assert_not_called()

    def test_checkout_preparation_waits_for_recovery_lock(self):
        (self.repo / '.git').mkdir()
        (self.paths.local / 'index').mkdir(parents=True)

        cases = (
            ('cloud-db-sync.json', ['--local-only', 'checkpoint']),
            ('cloud-db-sync.json', ['--pull']),
            ('index/legacy-restore-pending', ['--local-only', 'checkpoint']),
            ('dolt/projects/demo/activation-pending.json', ['--push']),
        )
        for name, args in cases:
            marker = self.paths.local / name
            marker.parent.mkdir(parents=True, exist_ok=True)
            with self.subTest(marker=name, args=args), patch.object(save, 'P', self.paths), \
                    patch.object(save, 'REPO', self.repo), patch.object(save, 'NET_SKIP', False), \
                    patch.object(save, 'runtime_active', return_value=False), \
                    patch.object(sys, 'argv', ['save.py', *args]), patch.object(sys, 'stderr'), \
                    patch.object(save, 'Lock') as lock, patch.object(save, 'install_hook') as install, \
                    patch.object(save, 'sparse') as sparse, patch.object(save, 'git') as git:
                lock.return_value.__enter__.side_effect = lambda _lock: marker.write_text('{}', encoding='utf-8')
                self.assertEqual(save._main(), 1)
                install.assert_not_called()
                sparse.assert_not_called()
                git.assert_not_called()
                self.assertEqual(marker.read_text(encoding='utf-8'), '{}')
                status = save.save_state.read(self.paths.local, local_only='--local-only' in args)
                self.assertFalse(status['ok'])
                self.assertIn(name, status['reason'])
            marker.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()

"""The independent supervisor distinguishes a checked change from missing evidence."""
from contextlib import redirect_stdout
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import cycle_supervisor as monitor
import product_bootstrap
import context_delivery


class CycleSupervisorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.host = self.root / 'host'
        self.journal = self.root / 'journal'
        self.checkout = self.root / 'checkout'
        self.checkout.mkdir()
        self.journal.mkdir()
        for checkout in (self.checkout, self.journal):
            self.git(checkout, 'init', '-q')
            self.git(checkout, 'config', 'user.name', 'Fixture')
            self.git(checkout, 'config', 'user.email', 'fixture@example.test')
        self.source = self.checkout / 'document_editor/example.py'
        self.source.parent.mkdir(parents=True)
        self.source.write_text('VALUE = False\n', encoding='utf-8')
        self.base = self.commit(self.checkout)
        for hook in ('pre-commit', 'pre-merge-commit', 'pre-applypatch', 'pre-push'):
            (self.checkout / '.git/hooks' / hook).write_bytes(
                b'#!/bin/sh\n# Managed by ai-project-meta product-gate.py\nexit 0\n')
        monitor.enable(self.journal, 'demo', root=self.host)
        monitor.register(self.journal, 'demo', 'tool', self.checkout, self.base, True, root=self.host)
        session = patch.dict(os.environ, {'AGPK_CHAT_ID': 'session-a', 'AGPK_HOST_STATE': str(self.host)})
        session.start()
        self.addCleanup(session.stop)

    @staticmethod
    def git(checkout, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        return subprocess.run(['git', '-C', str(checkout), *args], capture_output=True, check=True,
                              text=True, env=env).stdout.strip()

    def commit(self, checkout):
        self.git(checkout, 'add', '-A')
        self.git(checkout, 'commit', '-qm', 'source')
        return self.git(checkout, 'rev-parse', 'HEAD')

    def record(self, step, outcome='passed', **evidence):
        monitor.record(self.journal, 'demo', 'tool', self.checkout, step, outcome,
                       root=self.host, **evidence)
        if step == 'start' and outcome == 'passed':
            target = monitor._target(self.journal, 'demo', 'tool', self.checkout)
            session = monitor._session(os.environ['AGPK_CHAT_ID'])
            token = context_delivery.begin(target, session)
            page = context_delivery.store(target, session, token, evidence['revision'],
                                          {'context': {'complete': True}})
            context_delivery.confirm(target, session, token, page['pageSha256'])
        if step == 'plan' and outcome == 'passed':
            target = monitor._target(self.journal, 'demo', 'tool', self.checkout)
            session = monitor._session(os.environ['AGPK_CHAT_ID'])
            token = context_delivery.require_confirmed(target, session, evidence['revision'])
            attempt = context_delivery.begin_plan(target, session, token, evidence['revision'])
            context_delivery.mark_plan(target, session, token, evidence['revision'], attempt, evidence['evidence'])
        if step == 'plan' and outcome == 'failed':
            target = monitor._target(self.journal, 'demo', 'tool', self.checkout)
            session = monitor._session(os.environ['AGPK_CHAT_ID'])
            token = context_delivery.require_confirmed(target, session, evidence['revision'])
            context_delivery.begin_plan(target, session, token, evidence['revision'])

    def plan_status(self, actor='session-a', *, journal=None, project='demo'):
        target_id = monitor._target(self.journal, 'demo', 'tool', self.checkout)
        target = next(row for row in monitor.protected_targets(self.host) if row['id'] == target_id)
        return monitor.plan_admission(journal or self.journal, project, target, monitor._session(actor),
                                      root=self.host, session_id=actor)

    def findings(self):
        monitor.service_tick(self.host, heartbeat=False)
        report = monitor.status(self.journal, 'demo', root=self.host)
        self.assertEqual('event-driven', report['supervisor'])
        return {item['code'] for item in report['products'][0]['observation']['findings']}

    def test_reverified_prefix_is_ordered_but_never_substitutes_for_critique(self):
        for step in ('researcher','lean','developer'):
            monitor.record_agent('tool', self.checkout, 'retry', step, 'reused', self.base, root=self.host)
        monitor.record_agent('tool', self.checkout, 'retry', 'critic', 'passed', self.base, root=self.host)
        self.assertNotIn('worker-stage-out-of-order', self.findings())
        monitor.record_agent('tool', self.checkout, 'other', 'critic', 'reused', self.base, root=self.host)
        monitor.record_agent('tool', self.checkout, 'other', 'review', 'passed', self.base, root=self.host)
        self.assertIn('worker-stage-out-of-order', self.findings())

    def test_direct_edit_and_commit_are_observed(self):
        self.assertIn('start and plan from this chat', self.plan_status())
        self.source.write_text('VALUE = True\n', encoding='utf-8')
        self.assertEqual({'edit-without-observed-plan'}, self.findings())
        self.commit(self.checkout)
        self.assertEqual({'commit-without-observed-gate', 'implementation-test-pending'}, self.findings())

    def test_plan_event_alone_does_not_admit_agpk_operation_when_context_not_confirmed(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        target = monitor._target(self.journal, 'demo', 'tool', self.checkout)
        context_delivery.begin(target, monitor._session('session-a'))
        self.assertIn('confirm every start context page', self.plan_status())

    def test_late_old_supervisor_event_does_not_hide_confirmed_latest_plan(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='b' * 64)
        monitor.record(self.journal, 'demo', 'tool', self.checkout, 'plan', 'passed',
                       revision=self.base, evidence='a' * 64, root=self.host)
        with patch.object(monitor, '_live_plan') as live:
            self.assertEqual('', self.plan_status())
        self.assertEqual(live.call_args.args[3:], (self.base, 'b' * 64))

    def test_exact_checked_record_is_correlated_to_saved_journal(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        with patch.object(monitor, '_live_plan') as live:
            self.assertEqual('', self.plan_status())
        self.assertEqual(live.call_args.args[3:], (self.base, 'a' * 64))
        self.source.write_text('VALUE = True\n', encoding='utf-8')
        self.git(self.checkout, 'add', '-A')
        self.record('commit-gate', revision=self.base, evidence=self.git(self.checkout, 'write-tree'))
        revision = self.commit(self.checkout)
        self.record('test', revision=revision)
        record = self.journal / 'projects/demo/knowledge/product-changes/change.json'
        record.parent.mkdir(parents=True)
        record.write_text('{}\n', encoding='utf-8')
        digest = sha256(b'{}').hexdigest()
        self.record('graph', revision=revision, evidence=digest, artifact='knowledge/product-changes/change.json')
        self.assertEqual({'graph-not-confirmed-saved'}, self.findings())
        pin = self.journal / 'projects/demo/index/dolt-head.json'
        pin.parent.mkdir()
        pin.write_text('{"version":1,"commit":"0123456789abcdefghijklmnopqrstuv"}\n', encoding='utf-8')
        checkpoint = self.commit(self.journal)
        monitor.confirmed_save(self.journal, 'demo', checkpoint, root=self.host)
        self.assertEqual(set(), self.findings())

    def test_primary_review_before_exact_efficacy_is_reported(self):
        attempt = 'attempt-primary'
        for step in ('researcher', 'lean', 'developer', 'critic'):
            monitor.record_agent('tool', self.checkout, attempt, step, 'passed', self.base, root=self.host)
        monitor.record_agent('tool', self.checkout, attempt, 'primary-critic', 'passed', self.base, root=self.host)
        self.record('test-efficacy', revision=self.base)
        self.assertEqual({'primary-review-before-test'}, self.findings())

    def test_worker_order_and_privacy(self):
        monitor.record_agent('tool', self.checkout, 'attempt-1', 'developer', 'passed', self.base, root=self.host)
        self.assertEqual({'worker-stage-out-of-order'}, self.findings())
        monitor.service_tick(self.host)
        details = {'hook_event_name': 'UserPromptSubmit', 'session_id': 'private-session',
                   'turn_id': 'private-turn', 'prompt': 'private-prompt'}
        feedback = monitor.client_event(self.journal, 'demo', 'codex', details, root=self.host)
        self.assertEqual('', feedback)
        with monitor.database(self.host) as db:
            metadata = str([tuple(row) for row in db.execute('SELECT * FROM sessions')])
        self.assertNotIn('private', metadata)
        other = self.root / 'other'
        monitor.enable(other, 'other', root=self.host)
        self.assertEqual('event-driven', monitor.status(other, 'other', root=self.host)['supervisor'])
        self.assertEqual([], monitor.status(other, 'other', root=self.host)['products'])

    def test_project_lifecycle_does_not_forward_another_checkouts_finding(self):
        foreign = self.root / 'other-tool'
        alternate = self.root / 'alternate'
        monitor.register(self.journal, 'demo', 'other-tool', foreign, self.base, True, root=self.host)
        monitor.register(self.journal, 'demo', 'tool', alternate, self.base, True, root=self.host)
        monitor.service_tick(self.host)
        with monitor.database(self.host) as db:
            for checkout, product in ((foreign, 'other-tool'), (alternate, 'tool')):
                target = monitor._target(self.journal, 'demo', product, checkout)
                db.execute('UPDATE targets SET audit=? WHERE id=?',
                           (json.dumps({'findings': [{'remedy': checkout.name}]}), target))
        for event in ('SessionStart', 'UserPromptSubmit', 'Stop'):
            details = {'hook_event_name': event, 'session_id': 'local-session', 'turn_id': 'turn'}
            self.assertEqual('', monitor.client_event(self.journal, 'demo', 'codex', details, root=self.host))
        exact = monitor._target(self.journal, 'demo', 'tool', self.checkout)
        selected = monitor.status(self.journal, 'demo', root=self.host, target=exact)['products']
        self.assertEqual([monitor._path(self.checkout)], [item['checkout'] for item in selected])
        self.assertEqual([], selected[0]['observation']['findings'])
        with monitor.database(self.host) as db:
            db.execute('UPDATE targets SET audit=? WHERE id=?',
                       (json.dumps({'findings': [{'remedy': 'selected checkout'}]}), exact))
        own = monitor.status(self.journal, 'demo', root=self.host, target=exact)['products']
        self.assertEqual([{'remedy': 'selected checkout'}], own[0]['observation']['findings'])
        self.assertEqual(3, len(monitor.status(self.journal, 'demo', root=self.host)['products']))

    def test_start_remedy_precedes_a_truncated_context(self):
        payload = json.dumps({'context': 'x' * product_bootstrap.OUTPUT_LIMIT,
                              'checkoutDiagnostics': [{'remedy': 'selected checkout'}]})
        result = subprocess.CompletedProcess([], 0, stdout=payload.encode(), stderr=b'')
        text = product_bootstrap._format_result('start', result)
        self.assertIn('selected checkout', text)
        self.assertIn('[AGPK output truncated; this response is incomplete]', text)



    def test_one_chat_cannot_borrow_another_chats_plan_or_reuse_an_older_attempt(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        with patch.object(monitor, '_live_plan') as live:
            for actor in ('session-b', None):
                self.assertIn('from this chat', self.plan_status(actor))
            self.assertEqual('', self.plan_status())
            self.record('plan', 'failed', revision=self.base)
            self.assertIn('from this chat', self.plan_status())
            self.record('plan', revision=self.base, evidence='b' * 64)
            self.record('start', revision=self.base)
            self.assertIn('from this chat', self.plan_status())
            self.assertEqual(live.call_count, 1)

    def test_bootstrap_never_passes_shell_fragments_or_other_tools_to_the_plan_runner(self):
        self.assertIsNone(product_bootstrap.request('echo hello'))
        self.assertEqual(['read', 'symbol.txt', 1, 3], product_bootstrap.request('AGPK ["read","symbol.txt",1,3]'))
        for command in ('AGPK ["products"]; native write', 'AGPK {"run":"python x"}', 'AGPK []'):
            with self.assertRaises(ValueError):
                product_bootstrap.request(command)

    def test_architecture_reads_require_exact_registered_git_identity(self):
        self.git(self.checkout, 'remote', 'add', 'origin', 'https://example.test/architecture.git')
        registry = self.root / 'local/architecture-checkouts/demo.json'
        registry.parent.mkdir(parents=True)
        binding = {'path': str(self.checkout), 'common': str(self.checkout / '.git'),
                   'origin': 'https://example.test/architecture.git'}
        def save():
            registry.write_text(json.dumps({'version': 1, 'checkouts': {'kit': binding}}), encoding='utf-8')
        save()
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        read = lambda *args: product_bootstrap._architecture_read(self.journal, 'demo', list(args), env)
        index_before = (self.checkout / '.git/index').read_bytes()
        self.git(self.checkout, 'config', 'core.fsmonitor', 'not-a-real-command')
        self.git(self.checkout, 'config', 'diff.external', 'not-a-real-command')
        env['GIT_DIR'] = str(self.journal / '.git')
        self.assertIn('##', read('status', 'kit'))
        self.source.write_text('VALUE = True\n', encoding='utf-8')
        self.assertIn('+VALUE = True', read('diff', 'kit', 'document_editor/example.py'))
        self.assertEqual(index_before, (self.checkout / '.git/index').read_bytes())
        for args in (('status', 'unknown'), ('diff', 'kit', '../outside'), ('status', 'kit', 'extra')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                read(*args)
        binding['origin'] = 'https://example.test/other.git'
        save()
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            read('status', 'kit')
        binding['origin'] = 'https://example.test/architecture.git'
        binding['common'] = str(self.checkout / '.git')
        save()
        self.git(self.checkout, 'config', 'filter.evil.clean', 'not-a-real-command')
        with self.assertRaisesRegex(ValueError, 'external Git filters'):
            read('diff', 'kit')
        binding['origin'] = 'https://example.test/architecture.git'
        binding['common'] = str(self.journal / '.git')
        save()
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            read('status', 'kit')

    def test_architecture_diff_rejects_link_escape(self):
        self.git(self.checkout, 'remote', 'add', 'origin', 'https://example.test/architecture.git')
        registry = self.root / 'local/architecture-checkouts/demo.json'
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({'version': 1, 'checkouts': {'kit': {
            'path': str(self.checkout), 'common': str(self.checkout / '.git'),
            'origin': 'https://example.test/architecture.git'}}}), encoding='utf-8')
        outside = self.root / 'outside'
        outside.mkdir()
        alias = self.checkout / 'alias'
        if os.name == 'nt':
            from _winapi import CreateJunction
            CreateJunction(str(outside), str(alias))
        else:
            alias.symlink_to(outside, target_is_directory=True)
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        with self.assertRaises(ValueError):
            product_bootstrap._architecture_read(self.journal, 'demo', ['diff', 'kit', 'alias/secret'], env)

    def test_agpk_plan_is_ineligible_when_the_live_selected_scope_changed(self):
        self.record('start', revision=self.base)
        self.record('plan', revision=self.base, evidence='a' * 64)
        with patch.object(monitor, '_live_plan', side_effect=ValueError('The scoped dependency graph changed')):
            self.assertIn('scoped dependency graph changed', self.plan_status())

    def test_agpk_operation_declines_a_plan_for_another_registered_journal(self):
        other = self.root / 'other-journal'
        monitor.enable(other, 'other', root=self.host)
        remedy = self.plan_status(journal=other, project='other')
        self.assertIn('enrolled-products', remedy)
        self.assertIn('checkout returned by isolate', remedy)

    def test_client_ordinary_tools_do_not_read_supervisor_state(self):
        path = REPO / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('cycle_client_hook_ordinary', path)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        tools = (
            {'tool_name': 'Bash', 'tool_input': {'command': 'Get-Process Editor'}},
            {'tool_name': 'exec_command', 'tool_input': {'command': 'git commit -m checkpoint'}},
            {'tool_name': 'apply_patch', 'tool_input': {'patch': 'ordinary edit'}},
            {'tool_name': 'Edit', 'tool_input': {'file_path': str(self.source)}},
            {'tool_name': 'Read', 'tool_input': {'file_path': str(self.source)}},
            {'tool_name': 'Write', 'tool_input': {'file_path': str(self.source)}},
        )
        sources = [json.dumps({'hook_event_name': 'PreToolUse', **tool}) for tool in tools]
        for client in ('codex', 'claude'):
            args = ['--journal', str(self.journal / 'missing'), '--project', 'demo', '--client', client, '--pre-edit']
            with patch.object(monitor, 'database', side_effect=sqlite3.DatabaseError('cannot read')) as db, \
                    patch.object(monitor, 'client_event') as observe:
                for source in [*sources, 'malformed']:
                    with self.subTest(client=client, source=source), patch.object(sys, 'stdin', io.StringIO(source)), \
                            redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(hook.main(args), 0)
                        self.assertEqual(json.loads(out.getvalue()), {})
                self.assertEqual(hook.handle(self.journal, 'demo', client, {'hook_event_name': 'Stop'}), {})
                db.assert_not_called()
                observe.assert_not_called()
            invalid_utf8 = io.TextIOWrapper(io.BytesIO(b'\xff'), encoding='cp1252')
            with patch.object(sys, 'stdin', invalid_utf8), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(hook.main(args), 0)
                self.assertEqual(json.loads(out.getvalue()), {})
            event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                     'tool_input': {'command': 'AGPK ["products"]'}}
            with patch.object(hook, 'handle', side_effect=sqlite3.DatabaseError('cannot read')), \
                    patch.object(sys, 'stdin', io.StringIO(json.dumps(event))), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(hook.main(args), 0)
                result = json.loads(out.getvalue())['hookSpecificOutput']
                self.assertEqual(result['permissionDecision'], 'deny')
                self.assertIn('AGPK request result unavailable', result['permissionDecisionReason'])

    def test_client_hook_refresh_preserves_foreign_hooks_and_installs_passive_codex_hooks(self):
        for client in ('codex', 'claude'):
            with self.subTest(client=client):
                hooks = {}
                monitor.add_client_hooks(hooks, self.journal, 'demo', client, sys.executable)
                unowned = {'hooks': [{'type': 'command', 'command': 'other-hook'}]}
                hooks['Stop'] = [unowned, {'hooks': hooks['SessionStart'][0]['hooks']}]
                legacy = hooks['PreToolUse'][0]
                legacy['matcher'] = '^(Edit|Write|MultiEdit|apply_patch|Bash)$'
                legacy['hooks'].append({'type': 'command', 'command': 'other-edit-hook'})
                monitor.add_client_hooks(hooks, self.journal, 'demo', client, sys.executable)
                own = [{'hooks': hooks['SessionStart'][0]['hooks']}] if client == 'codex' else []
                self.assertEqual(hooks['Stop'], [unowned, *own])
                self.assertEqual(hooks['PreToolUse'][0]['hooks'], [{'type': 'command', 'command': 'other-edit-hook'}])
                self.assertEqual(hooks['PreToolUse'][1]['matcher'],
                                 '^(Bash|apply_patch|exec_command|shell_command|shell)$' if client == 'codex' else '^(Bash|Edit|Write|MultiEdit)$')

    def test_hook_explains_malformed_agpk_requests_and_never_sends_them_to_shell(self):
        path = REPO / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('cycle_client_hook_syntax', path)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                 'session_id': 'session-a', 'cwd': str(self.root)}
        commands = ('AGPK enrolled-products document-renderer',
                    'AGPK start document-renderer', 'AGPK {"op":"products"}',
                    'AGPK ["products"]; native write', 'AGPK ' + ' ' * 4096)
        for client in ('codex', 'claude'):
            with patch.object(product_bootstrap, 'execute') as execute:
                for command in commands:
                    with self.subTest(client=client, command=command[:90]):
                        event['tool_input'] = {'command': command}
                        result = hook.handle(self.journal, 'demo', client, event)['hookSpecificOutput']
                        self.assertEqual(result['permissionDecision'], 'deny')
                        self.assertIn('one JSON array', result['permissionDecisionReason'])
                        self.assertIn('AGPK ["enrolled-products"]', result['permissionDecisionReason'])
                execute.assert_not_called()
            event['tool_input'] = {'command': 'AGPK ["enrolled-products", "tool"]'}
            with patch.object(product_bootstrap, 'request', wraps=product_bootstrap.request) as parse:
                result = hook.handle(self.journal, 'demo', client, event)['hookSpecificOutput']
                parse.assert_called_once_with(event['tool_input']['command'])
            self.assertEqual(result['permissionDecision'], 'deny')
            self.assertEqual(json.loads(result['permissionDecisionReason'])[0]['product'], 'tool')

    def test_hook_decodes_client_utf8_independently_of_windows_text_codepage(self):
        path = REPO / 'infrastructure/deploy/tools/hooks/cycle-client-hook.py'
        spec = importlib.util.spec_from_file_location('cycle_client_hook_utf8', path)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        event = {'hook_event_name': 'PreToolUse', 'tool_input': {'command': 'AGPK ["источник"]'}}
        raw = json.dumps(event, ensure_ascii=False).encode('utf8')
        source = io.TextIOWrapper(io.BytesIO(raw), encoding='cp1252')
        args = ['--journal', str(self.journal), '--project', 'demo', '--client', 'codex', '--pre-edit']
        with patch.object(sys, 'stdin', source), patch.object(hook, 'handle', return_value={}) as handle, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(hook.main(args), 0)
        self.assertEqual(handle.call_args.args[3], event)

    def test_a_legacy_live_watcher_must_not_be_reused(self):
        with monitor.database(self.host) as db:
            db.executemany('INSERT INTO state VALUES (?, ?)', (
                ('pid', str(os.getpid())), ('heartbeat', str(time.time())),
            ))
        self.assertEqual('incompatible', monitor.status(self.journal, 'demo', root=self.host)['supervisor'])
        self.assertFalse(hasattr(monitor, 'ensure_watcher'))
        monitor.service_tick(self.host)
        self.assertEqual('incompatible', monitor.status(self.journal,'demo',root=self.host)['supervisor'])
        monitor.begin_explicit_watch(self.host)
        self.assertEqual('watching', monitor.status(self.journal, 'demo', root=self.host)['supervisor'])

    def test_protocol_five_never_counts_as_an_explicit_request(self):
        from host_resources import process_identity
        pid = str(os.getpid())
        with monitor.database(self.host) as db:
            db.executemany('INSERT INTO state VALUES (?, ?)', (
                ('pid', pid), ('protocolPid', pid), ('identity', process_identity(os.getpid())),
                ('heartbeat', '1'), ('protocol', '5')))
        def health():
            return monitor.status(self.journal,'demo',root=self.host)['supervisor']
        self.assertEqual(health(), 'incompatible')
        monitor.enable(self.journal,'demo',root=self.host)
        self.assertTrue(monitor.stop_requested(self.host))
        self.assertEqual(health(), 'stopping')
        monitor.begin_explicit_watch(self.host)
        monitor.enable(self.journal,'demo',root=self.host)
        with patch.object(monitor.time,'time',return_value=10**12):
            self.assertEqual(health(), 'watching')
        self.assertFalse(monitor.stop_requested(self.host))
        with patch('host_resources.process_identity',return_value='other'):
            self.assertEqual(health(), 'event-driven')

    def test_old_start_arguments_are_not_user_authority(self):
        spec = importlib.util.spec_from_file_location('cli',Path(monitor.__file__).with_name('architecture-supervisor.py'))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        args = ['watch','--host-state',str(self.host)]
        with patch.object(monitor,'stop_requested',return_value=True), patch.object(sys,'stderr',io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                cli.main(args)
            self.assertEqual(error.exception.code,2)
            self.assertIsNone(monitor.status(self.journal,'demo',root=self.host)['watcherPid'])
            with patch.object(monitor,'service_tick',side_effect=AssertionError('unexpected scan')):
                self.assertEqual(cli.main(args+['--user-requested']),0)
            observed = monitor.status(self.journal,'demo',root=self.host)
            self.assertEqual(observed['watcherPid'],os.getpid())
            self.assertEqual(observed['watcherProtocol'],monitor.WATCHER_PROTOCOL)
            self.assertEqual(observed['supervisor'],'watching')

    def test_pending_legacy_start_is_fenced_on_first_session(self):
        with monitor.database(self.host) as db:
            db.executemany('INSERT INTO state VALUES (?, ?)', [('starting','0'),('startingProtocol','5')])
        self.assertEqual('',monitor.client_event(self.journal,'demo','codex',
            dict(hook_event_name='SessionStart',session_id='new'),root=self.host))
        self.assertTrue(monitor.stop_requested(self.host))

    def test_scan_does_not_resume_stopped_watch(self):
        monitor.request_stop(self.host)
        monitor.service_tick(self.host,heartbeat=False)
        self.assertTrue(monitor.stop_requested(self.host))
        monitor.begin_explicit_watch(self.host)
        self.assertFalse(monitor.stop_requested(self.host))

    def test_sessions_record_events_without_launching_a_periodic_watcher(self):
        with patch.object(monitor.subprocess, 'Popen') as launch:
            for sid in ('one','two'):
                message = monitor.client_event(self.journal,'demo','codex',{
                    'hook_event_name':'SessionStart','session_id':sid},root=self.host)
                self.assertEqual(message,'')
            launch.assert_not_called()
        state = monitor.status(self.journal,'demo',root=self.host)
        self.assertEqual(state['supervisor'],'event-driven')
        self.assertGreaterEqual(state['clientEvents'],2)
        monitor.service_tick(self.host,heartbeat=False)
        self.assertIsNone(monitor.status(self.journal,'demo',root=self.host)['watcherPid'])

    @unittest.skipUnless(os.name == 'nt', 'Windows console creation flags')
    def test_detached_watcher_reads_git_without_creating_windows(self):
        with patch.object(monitor.subprocess, 'run', return_value=monitor.subprocess.CompletedProcess(
                ['git'], 0, stdout=b'revision\n')) as git:
            self.assertEqual(monitor._git(str(self.checkout), 'rev-parse', 'HEAD'), b'revision\n')
        self.assertEqual(git.call_args.kwargs['creationflags'], monitor.subprocess.CREATE_NO_WINDOW)


if __name__ == '__main__':
    unittest.main()

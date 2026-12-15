"""Bounded requests preserve the stock local phase contracts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from contextlib import ExitStack

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'infrastructure/deploy/tools'))
import product_bootstrap as bootstrap
from scoped_save import read_scope


class ProductBootstrapTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder).resolve()
        self.repo = self.root / 'journal'
        self.repo.mkdir()
        self.checkout = self.root / 'product'
        self.checkout.mkdir()

    def test_scoped_save_uses_stock_manifest_location_and_local_mode(self):
        drafts = bootstrap.supervisor.draft_directory(self.repo, 'demo')
        drafts.mkdir(parents=True)
        manifest = drafts / 'scope.json'
        scope = {'version': 1, 'gitHead': 'a' * 40, 'paths': ['projects/demo/knowledge/notes.md']}
        manifest.write_text(json.dumps(scope), encoding='utf-8')
        self.assertEqual(scope, read_scope(manifest, self.repo))
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                    [], 0, stdout=b'saved', stderr=b'')) as invoke:
            self.assertIn('AGPK save exited 0', bootstrap.execute(
                self.repo, 'demo', 'chat', ['save', str(manifest), 'Save verified notes']))
        command, _, environment = invoke.call_args.args
        self.assertEqual(Path(command[1]), Path(bootstrap.supervisor._path(self.repo)) / 'infrastructure/deploy/tools/save.py')
        self.assertEqual(command[-3:], ['--local-only', '--scope=' + bootstrap.supervisor._path(manifest),
                                        'Save verified notes'])
        self.assertEqual('file', environment['GIT_ALLOW_PROTOCOL'])

    def test_isolate_can_recover_enrollment_before_start_without_a_plan(self):
        import experimental_session_router
        import primary_model_plan
        response = {'journal': str(self.root / 'private-journal'), 'checkout': str(self.root / 'private-product')}
        with patch.object(bootstrap.supervisor, 'enabled', side_effect=[False, True]), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_restore_target') as restore, \
                patch.object(bootstrap, '_product', return_value={'id': 'current-target'}), \
                patch.object(primary_model_plan, 'enabled', return_value=True), \
                patch.object(bootstrap, '_live', side_effect=AssertionError('premature plan check')), \
                patch.object(experimental_session_router, 'create', return_value=response) as make:
            result = bootstrap.execute(self.repo, 'demo', 'client-a',
                                       ['isolate', 'billing', str(self.checkout), 'my direct task'])
        restore.assert_called_once()
        self.assertEqual(json.loads(result), response)
        self.assertTrue(make.call_args.kwargs['primary'])

    def test_decision_cannot_write_shared_journal_after_confirmed_start(self):
        import experimental_decision_task
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_product', return_value={'id': 'current-target'}), \
                patch.object(bootstrap.supervisor, '_git', return_value=b'baseline'), \
                patch.object(bootstrap.context_delivery, 'require_confirmed', return_value='confirmed'), \
                patch.object(experimental_decision_task, 'record') as record:
            with patch('experimental_primary_operations.save_assignment',return_value={
                    'status':'assignment-recorded','admission':False}) as intake:
                reply=bootstrap.execute(self.repo,'demo','client-a',
                                        ['decision','billing',str(self.checkout),'plan-id','task','quote'])
            intake.assert_called_once()
            self.assertFalse(json.loads(reply)['admission'])
        record.assert_not_called()

    def test_synthetic_checkpoint_after_save_reports_pending_without_losing_save_result(self):
        import experimental_session_checkpoint as checkpoint
        import experimental_checkpoint_scheduler as scheduler
        drafts = bootstrap.supervisor.draft_directory(self.repo, 'demo'); drafts.mkdir(parents=True)
        manifest = drafts / 'scope.json'; manifest.write_text(json.dumps(
            {'version': 1, 'gitHead': 'a'*40, 'paths': ['projects/demo/knowledge/evidence.json']}))
        flag = self.root / 'local/agpk-experiments/session-checkpoint.json'; flag.parent.mkdir(parents=True)
        flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'synthetic-checkpoint'}))
        commit = 'a' * 40
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps({'journalCommit': commit}).encode(), stderr=b'')), \
                patch.object(checkpoint, 'enqueue', return_value={'directory': str(self.root/'job')}) as enqueue, \
                patch.object(scheduler, 'spawn', return_value=True) as spawn:
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['save', str(manifest), 'Save evidence'])
        value = json.loads(output.split('\n', 1)[1]); self.assertEqual(value['journalCommit'], commit)
        self.assertEqual(value['checkpoint']['status'], 'pending'); spawn.assert_called_once()
        self.assertEqual(enqueue.call_args.args[1:], ('demo', 'chat', commit))
        self.assertEqual(enqueue.call_args.kwargs['scope_paths'], ['projects/demo/knowledge/evidence.json'])

    def test_proven_noop_is_terminal_without_checkpoint_job(self):
        import experimental_session_checkpoint as checkpoint
        import experimental_checkpoint_intent as pre
        import experimental_checkpoint_scheduler as scheduler
        drafts = bootstrap.supervisor.draft_directory(self.repo, 'demo'); drafts.mkdir(parents=True)
        manifest = drafts / 'scope.json'; manifest.write_text(json.dumps(
            {'version': 1, 'gitHead': 'a'*40, 'paths': ['projects/demo/knowledge/evidence.json']}))
        flag = self.root / 'local/agpk-experiments/session-checkpoint.json'; flag.parent.mkdir(parents=True)
        flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'synthetic-checkpoint'}))
        saved = {'journalCommit': 'a'*40, 'doltCommit': 'b'*32, 'paths': []}
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(checkpoint, 'schedule_pending'), patch.object(pre, 'schedule_pending'), \
                patch.object(pre, 'begin', return_value={'directory': str(self.root/'intent')}), \
                patch.object(pre, 'mark_noop', return_value={'status': 'noop-confirmed'}) as mark, \
                patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps(saved).encode(), stderr=b'')), \
                patch.object(checkpoint, 'enqueue') as enqueue, patch.object(scheduler, 'spawn') as spawn:
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['save', str(manifest), 'Save evidence'])
        self.assertEqual(json.loads(output.split('\n', 1)[1])['checkpoint']['status'], 'noop-confirmed')
        mark.assert_called_once_with(self.root/'intent', saved)
        enqueue.assert_not_called(); spawn.assert_not_called()

    def test_synthetic_checkpoint_failure_keeps_completed_save_visible(self):
        import experimental_session_checkpoint as checkpoint
        drafts = bootstrap.supervisor.draft_directory(self.repo, 'demo'); drafts.mkdir(parents=True)
        manifest = drafts / 'scope.json'; manifest.write_text(json.dumps(
            {'version': 1, 'gitHead': 'a'*40, 'paths': ['projects/demo/knowledge/evidence.json']}))
        flag = self.root / 'local/agpk-experiments/session-checkpoint.json'; flag.parent.mkdir(parents=True)
        flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'synthetic-checkpoint'}))
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps({'journalCommit': 'a'*40}).encode(), stderr=b'')), \
                patch.object(checkpoint, 'enqueue', side_effect=ValueError('changed')):
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['save', str(manifest), 'Save evidence'])
        value = json.loads(output.split('\n', 1)[1]); self.assertEqual(value['journalCommit'], 'a'*40)
        self.assertEqual(value['checkpoint']['status'], 'unavailable')

    def test_checkpoint_does_not_claim_a_scope_changed_during_save(self):
        import experimental_session_checkpoint as checkpoint
        drafts = bootstrap.supervisor.draft_directory(self.repo, 'demo'); drafts.mkdir(parents=True)
        manifest = drafts / 'scope.json'; manifest.write_text(json.dumps(
            {'version': 1, 'gitHead': 'a'*40, 'paths': ['projects/demo/knowledge/evidence.json']}))
        flag = self.root / 'local/agpk-experiments/session-checkpoint.json'; flag.parent.mkdir(parents=True)
        flag.write_text(json.dumps({'version': 1, 'project': 'demo', 'mode': 'synthetic-checkpoint'}))
        def saved(*_args, **_kwargs):
            manifest.write_text(json.dumps({'version': 1, 'gitHead': 'a'*40,
                                            'paths': ['projects/demo/knowledge/other.json']}))
            return subprocess.CompletedProcess([], 0, stdout=b'{"journalCommit":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}', stderr=b'')
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', side_effect=saved), \
                patch.object(checkpoint, 'enqueue') as enqueue:
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['save', str(manifest), 'Save evidence'])
        self.assertEqual(json.loads(output.split('\n', 1)[1])['checkpoint']['status'], 'unavailable')
        enqueue.assert_not_called()

    def test_managed_review_uses_fixed_artifact_paths_and_never_shell_text(self):
        repo = Path(bootstrap.supervisor._path(self.repo))
        params = bootstrap._agent_command(repo, 'demo', self.checkout, 'review-complete',
                                          ['change-1', 'task-1', 'run-1', 'review-1'])
        values = dict(zip(params[1::2], params[2::2]))
        self.assertEqual(params[0], 'complete-review')
        self.assertEqual(Path(values['--receipt']).name, 'receipt.json')
        self.assertEqual(Path(values['--receipt']).parent.parent.name, 'task-1')
        self.assertTrue(Path(values['--response']).is_relative_to(bootstrap.supervisor.draft_directory(repo, 'demo')))
        self.assertEqual(values['--evidence'], 'knowledge/product-evidence/review-1.json')
        compose = bootstrap._agent_command(repo, 'demo', self.checkout, 'agent-compose', ['selected-parts'])
        self.assertEqual(compose, ['compose', '--manifest', str(bootstrap.supervisor.draft_directory(repo, 'demo')
                         / 'selected-parts.json'), '--runs', str(bootstrap._agent_runs(repo, 'demo'))])
        for bad in ('../foreign', 'good.json:stream'):
            with self.assertRaises(ValueError):
                bootstrap._agent_command(repo, 'demo', self.checkout, 'agent-compose', [bad])
            with self.assertRaises(ValueError):
                bootstrap._agent_command(repo, 'demo', self.checkout, 'review-complete',
                                         [bad, 'task-1', 'run-1', 'review-1'])

    def test_partial_lfs_checks_exact_agent_paths_before_inference(self):
        import agent_workflow
        import experimental_partial_lfs as readiness
        drafts=bootstrap.supervisor.draft_directory(self.repo,'demo');drafts.mkdir(parents=True)
        (drafts/'task.json').write_text('{}')
        task={'inputs':['plain.py'],'allowedChanges':['plain.py']}
        target={'id':'target'}
        with patch.object(bootstrap.supervisor,'enabled',return_value=True), \
             patch.object(bootstrap.supervisor,'protected_targets',return_value=[]), \
             patch.object(bootstrap,'_product',return_value=target),patch.object(bootstrap,'_live'), \
             patch.object(readiness,'enabled',return_value=True),patch.object(agent_workflow,'_read_task',return_value=(task,'{}',[])), \
             patch.object(readiness,'require_scope') as scope,patch.object(bootstrap,'_invoke',
                 return_value=subprocess.CompletedProcess([],0,stdout=b'{}',stderr=b'')) as invoke:
            bootstrap.execute(self.repo,'demo','chat',['agent-run','counter',str(self.checkout),'task'])
            self.assertEqual(scope.call_args.args[3],['plain.py']);invoke.assert_called_once()
            scope.side_effect=ValueError('Git LFS content is unavailable for missing.bin');invoke.reset_mock()
            with self.assertRaisesRegex(ValueError,'missing.bin'):
                bootstrap.execute(self.repo,'demo','chat',['agent-run','counter',str(self.checkout),'task'])
            invoke.assert_not_called()

    def test_partial_lfs_stage_has_explicit_scope_and_commit_requires_known_dependencies(self):
        import experimental_partial_lfs as readiness
        gate = Mock()
        gate.check_staged.return_value = ('base', 'tree')
        gate.commit_parent_and_tree.return_value = ['base', 'tree']
        with patch.object(bootstrap.supervisor,'enabled',return_value=True), \
             patch.object(bootstrap.supervisor,'protected_targets',return_value=[]), \
             patch.object(bootstrap,'_product',return_value={'id':'target'}),patch.object(bootstrap,'_live') as live, \
             patch.object(bootstrap, '_gate_for', return_value=gate), \
             patch.object(readiness,'require_scope') as scope,patch.object(bootstrap,'_invoke',
                 return_value=subprocess.CompletedProcess([],0,stdout=b'{}',stderr=b'')):
            bootstrap.execute(self.repo,'demo','chat',['stage','counter',str(self.checkout),'plain.py'])
            self.assertEqual(scope.call_args.args[3],['plain.py'])
            live.assert_not_called()
            bootstrap.execute(self.repo,'demo','chat',['commit','counter',str(self.checkout),'Save'])
            self.assertTrue(scope.call_args.kwargs['unknown_dependencies'])
            live.assert_called_once()
            gate.check_staged.assert_called_once_with(gate.Checkout.return_value, session='chat')
            gate.commit_parent_and_tree.return_value = ['base', 'different-tree']
            with self.assertRaisesRegex(ValueError, 'Git saved .*committed tree differs'):
                bootstrap.execute(self.repo,'demo','chat',['commit','counter',str(self.checkout),'Save'])

    def test_agents_doctor_uses_only_the_configured_local_profile(self):
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                    [], 1, stdout=b'{"status":"incomplete"}', stderr=b'')) as invoke:
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['agents-doctor'])
        self.assertIn('incomplete', output)
        command, cwd, env = invoke.call_args.args
        self.assertEqual(command[2:4], ['doctor', '--host'])
        self.assertEqual(Path(command[4]), self.root / 'local/agpk-agent-profile/host.json')
        self.assertEqual(cwd, Path(bootstrap.supervisor._path(self.repo)))
        self.assertEqual(env['GIT_ALLOW_PROTOCOL'], 'file')

    def test_large_doctor_report_delivers_every_role_and_is_private_to_the_session(self):
        # A project's private workspace contains a full digest in its path.
        # Both the final report and its atomic writer's temporary file exceed MAX_PATH.
        journal = self.root / 'agpk-session-workspaces' / ('a' * 64) / 'journal'
        while len(str(journal.parent)) < 132:
            journal = journal.parent / 'nested-project' / 'journal'
        journal.mkdir(parents=True)
        project = 'document-editor'
        report = json.dumps({'researcher': 'r' * 13500, 'developer': 'd' * 14000, 'critic': 'ready'})
        result = subprocess.CompletedProcess([], 0, stdout=report.encode(), stderr=b'')
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
                patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]), \
                patch.object(bootstrap, '_invoke', return_value=result):
            first = bootstrap.execute(journal, project, 'chat', ['agents-doctor'])
            request = json.loads(first.split('\n', 1)[1])['nextRequest']
            path = bootstrap._result_path(journal, project, 'chat', request[1])
            self.assertGreater(len(str(path)), 260)
            self.addCleanup(path.unlink)
            repeated = bootstrap.execute(journal, project, 'chat', ['agents-doctor'])
            self.assertEqual(repeated, first)
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                bootstrap.execute(journal, project, 'other', request)
            pieces = []
            while request:
                page = json.loads(bootstrap.execute(journal, project, 'chat', request))
                pieces.append(page['text'])
                request = page.get('nextRequest')
            self.assertEqual(''.join(pieces), report)

    def test_read_explicitly_reports_incomplete_long_line(self):
        note = self.repo / 'note.txt'
        note.write_text('A' * 1200 + '\n', encoding='utf8')
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
             patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]):
            text = bootstrap.execute(self.repo, 'demo', 'chat', ['read', str(note), 1, 10])
        self.assertIn('Read output truncated; this response is incomplete', text)

    def test_pointer_is_never_returned_as_regular_text(self):
        note=self.repo/'pointer.txt';note.write_text('version https://git-lfs.github.com/spec/v1\noid sha256:'+'a'*64+'\nsize 9\n')
        with patch.object(bootstrap.supervisor,'enabled',return_value=True), \
             patch.object(bootstrap.supervisor,'protected_targets',return_value=[]):
            for request in (['read',str(note),1,10],['read-chunk',str(note),0,20,'']):
                with self.assertRaisesRegex(ValueError,'unmaterialized Git LFS pointer'):
                    bootstrap.execute(self.repo,'demo','chat',request)

    def test_read_chunk_reconstructs_long_unicode_line_and_rejects_changed_file(self):
        note = self.repo / 'note.txt'
        original = 'строка 🧭 ' * 350 + '\nend  '
        note.write_bytes(original.encode('utf8'))
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
             patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]):
            page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', ['read-chunk', str(note), 0, 400, '']))
            pieces = [page['text']]
            previous = page
            while not page['complete']:
                page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', page['nextRequest']))
                pieces.append(page['text'])
            self.assertEqual(''.join(pieces), original)
            note.write_bytes((original + 'changed').encode('utf8'))
            with self.assertRaisesRegex(ValueError, 'changed between pages'):
                bootstrap.execute(self.repo, 'demo', 'chat', previous['nextRequest'])
            with self.assertRaisesRegex(ValueError, 'active project journal'):
                bootstrap.execute(self.repo, 'demo', 'chat', ['read-chunk', str(self.repo / 'projects/other/AI.md'), 0, 1, ''])

    def test_files_page_reconstructs_full_listing_and_detects_concurrent_change(self):
        folder = self.repo / 'entries'
        folder.mkdir()
        for number in range(25):
            (folder / f'file-{number:02d}.txt').write_bytes(b'')
        (folder / '.hidden').write_bytes(b'')
        with patch.object(bootstrap.supervisor, 'enabled', return_value=True), \
             patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]):
            page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', ['files-page', str(folder), 0, 7, '']))
            previous = page
            entries = list(page['entries'])
            while not page['complete']:
                page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', page['nextRequest']))
                entries.extend(page['entries'])
            self.assertEqual(entries, [f'file-{number:02d}.txt' for number in range(25)])
            (folder / 'new.txt').write_bytes(b'')
            with self.assertRaisesRegex(ValueError, 'changed between pages'):
                bootstrap.execute(self.repo, 'demo', 'chat', previous['nextRequest'])
            with self.assertRaisesRegex(ValueError, 'requires the directory snapshot'):
                bootstrap.execute(self.repo, 'demo', 'chat', ['files-page', str(folder), 7, 7, ''])

    def test_large_worker_and_qualification_results_are_not_silently_cut(self):
        long_output = ('diagnostic\n' * 1200).encode('utf8')
        with ExitStack() as stack:
            stack.enter_context(patch.dict('os.environ', {'AGPK_HOST_STATE': str(self.root / 'host')}))
            stack.enter_context(patch.object(bootstrap.supervisor, 'enabled', return_value=True))
            stack.enter_context(patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]))
            stack.enter_context(patch.object(bootstrap, '_product', return_value={'id': 'target'}))
            stack.enter_context(patch.object(bootstrap.supervisor, '_git', return_value=b'a' * 40))
            stack.enter_context(patch.object(bootstrap.context_delivery, 'schedule_sweep'))
            stack.enter_context(patch.object(bootstrap, '_invoke', return_value=subprocess.CompletedProcess(
                [], 0, stdout=long_output, stderr=b'')))
            for request in (['record-qualification', 'product', str(self.checkout), 'receipt'],
                            ['agent-capture', 'product', str(self.checkout), 'task', 'run']):
                output = bootstrap.execute(self.repo, 'demo', 'chat', request)
                page = json.loads(output.split('\n', 1)[1])
                pieces = [page['text']]
                while page['page'] + 1 < page['pages']:
                    page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', page['nextRequest']))
                    pieces.append(page['text'])
                self.assertEqual(json.loads(''.join(pieces))['output'].encode('utf8'), long_output)

    def test_start_pages_and_plan_result_are_reconstructible_and_session_bound(self):
        revision = 'a' * 40
        document = {'context': {'complete': True, 'required': {'maps': [
            {'path': 'AI.md', 'text': 'Required rule\n' * 700}],
            'accepted_decisions': [{'text': 'Retain data'}]}},
            'checkout': {'commit': revision}, 'graph': ['node'] * 500}
        full_plan = json.dumps({'plan': {'receiptSha256': 'b' * 64}, 'details': 'Detailed plan output\n' * 600})
        def invoke(command, *_args, **_kwargs):
            if 'start' in command:
                output = json.dumps(document, ensure_ascii=False).encode('utf8')
            else:
                output = full_plan.encode('utf8')
            return subprocess.CompletedProcess(command, 0, stdout=output, stderr=b'')
        with ExitStack() as stack:
            stack.enter_context(patch.dict('os.environ', {'AGPK_HOST_STATE': str(self.root / 'host')}))
            stack.enter_context(patch.object(bootstrap.supervisor, 'enabled', return_value=True))
            stack.enter_context(patch.object(bootstrap.supervisor, 'protected_targets', return_value=[]))
            stack.enter_context(patch.object(bootstrap, '_product', return_value={'id': 'target'}))
            stack.enter_context(patch.object(bootstrap.supervisor, '_git', return_value=revision.encode()))
            stack.enter_context(patch.object(bootstrap.supervisor, 'matching_checkout', return_value={'id': 'target'}))
            stack.enter_context(patch.object(bootstrap.context_delivery, 'schedule_sweep'))
            stack.enter_context(patch.object(bootstrap, '_invoke', side_effect=invoke))
            args = ['start', 'product', str(self.checkout), 'Describe task']
            output = bootstrap.execute(self.repo, 'demo', 'chat', args)
            page = json.loads(output.split('\n', 1)[1])
            pieces = [page['text']]
            with self.assertRaisesRegex(ValueError, 'confirm every'):
                bootstrap.execute(self.repo, 'demo', 'chat', ['plan', 'product', str(self.checkout), 'plan'])
            while page['page'] + 1 < page['pages']:
                page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', page['nextRequest']))
                pieces.append(page['text'])
            self.assertEqual(json.loads(''.join(pieces)), document)
            with self.assertRaisesRegex(ValueError, 'unavailable'):
                bootstrap.execute(self.repo, 'demo', 'other-chat', page['nextRequest'])
            confirm_context = page['nextRequest']
            bootstrap.execute(self.repo, 'demo', 'chat', confirm_context)
            self.assertEqual(json.loads(bootstrap.execute(self.repo, 'demo', 'chat', confirm_context))['status'], 'confirmed')
            output = bootstrap.execute(self.repo, 'demo', 'chat', ['plan', 'product', str(self.checkout), 'plan'])
            self.assertIn('output is paged', output)
            page = json.loads(output.split('\n', 1)[1])
            pieces = [page['text']]
            while page['page'] + 1 < page['pages']:
                page = json.loads(bootstrap.execute(self.repo, 'demo', 'chat', page['nextRequest']))
                pieces.append(page['text'])
            self.assertEqual(json.loads(''.join(pieces))['output'], full_plan)
            confirm_plan = page['nextRequest']
            self.assertEqual(json.loads(bootstrap.execute(self.repo, 'demo', 'chat', confirm_plan))['plan'], 'admitted')
            self.assertEqual(json.loads(bootstrap.execute(self.repo, 'demo', 'chat', confirm_plan))['plan'], 'admitted')

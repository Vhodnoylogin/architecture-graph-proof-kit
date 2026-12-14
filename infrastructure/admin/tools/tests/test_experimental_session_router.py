"""Disabled routing preserves default behavior and never rewrites editor paths."""
from importlib import util
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,sys,unittest

REPO=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(REPO/'infrastructure/deploy/tools'))
spec=util.spec_from_file_location('session_hook',REPO/'infrastructure/deploy/tools/hooks/cycle-client-hook.py')
hook=util.module_from_spec(spec);spec.loader.exec_module(hook)
import experimental_session_router as router
import experimental_partial_lfs as readiness
import private_verifier_dispatch as private_dispatch


class SessionRouterTests(unittest.TestCase):
    def test_isolated_chat_reads_pending_source_draft_before_preparing_its_plan(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            source=root/'journal'
            draft=source/'projects/demo/knowledge/product-plans/previous.json'
            draft.parent.mkdir(parents=True)
            draft.write_text('first-second', encoding='utf8')
            flag=root/'local/agpk-experiments/primary-w4.json'
            flag.parent.mkdir(parents=True)
            flag.write_text('{}')
            data={'hook_event_name':'PreToolUse','session_id':'chat','tool_name':'Bash','cwd':str(root)}
            def run(request):
                data['tool_input']={'command':'AGPK '+json.dumps(request)}
                return hook.handle(source,'demo','codex',data)['hookSpecificOutput']['permissionDecisionReason']
            with patch.object(router.supervisor,'host_state',return_value=root/'host'), \
                    patch.object(router,'resolve',return_value={'journal':str(root/'private/journal')}), \
                    patch.object(router.supervisor,'enabled',return_value=True), \
                    patch.object(router.supervisor,'protected_targets',return_value=[]):
                result=json.loads(run(['source-journal-read',str(draft),0,6,'']))
                self.assertEqual(result['text'],'first-')
                self.assertEqual(result['nextRequest'][0],'source-journal-read')
                self.assertEqual(json.loads(run(result['nextRequest']))['text'],'second')
                for path in (source/'projects/foreign/draft',root/'local/product-authority/demo.json'):
                    self.assertIn('source project',run(['source-journal-read',str(path),0,6,'']))
            self.assertEqual(draft.read_text(), 'first-second')

    def test_selecting_second_product_keeps_both_workspaces_and_retries_old_selection(self):
        import primary_model_plan
        from contextlib import ExitStack
        with TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder).resolve()
            source = root / 'origin/journal'
            source.mkdir(parents=True)
            stack.enter_context(patch.object(router.supervisor, 'host_state', return_value=root/'host'))
            stack.enter_context(patch.object(primary_model_plan, 'enabled', return_value=True))
            stack.enter_context(patch.object(router.operations, 'enabled', return_value=False))
            stack.enter_context(patch.object(router, 'verify_projection'))
            stack.enter_context(patch.object(router.isolation, '_isolated_git', return_value=True))
            stack.enter_context(patch.object(router.isolation, '_isolated_product', return_value=True))
            stack.enter_context(patch.object(router.history, 'find_direct_quote'))
            stack.enter_context(patch.object(router.history, 'prompt_generation', return_value={'turnSha256':'new'}))
            observe = stack.enter_context(patch.object(router, '_observe_selection'))
            source, token, active = router._route_path(source, 'demo', 'chat')
            records = {}
            for product in ('first', 'second'):
                original = router.supervisor._path(root / product)
                key = router.workspace_token(source, 'demo', 'chat', product, original)
                workspace = source.parent/'agpk-session-workspaces' / (token if product == 'first' else key)
                journal = workspace/'journal'
                package = journal/'infrastructure/deploy/tools'
                package.mkdir(parents=True)
                (package/'product-gate.py').write_text('Checkout = str\ndef require_binding(*args): pass\n')
                (workspace/'ready.json').write_text('{"gitHead":"base"}')
                (journal/'pending').write_text(product)
                records[product] = dict(version=1, source=str(source), project='demo', session='chat',
                                        product=product, sourceCheckout=original, productCommit='base',
                                        journal=router.supervisor._path(journal),
                                        checkout=router.supervisor._path(workspace/'product'))
                router._retain_selection(active.parent/token/(key+'.json'), records[product])
            router._retain_selection(active, records['first'])
            for selection in ('second', 'first', 'first'):
                record = records[selection]
                result = router.create(source, 'demo', 'chat', selection, record['sourceCheckout'],
                                       'current task', primary=True)
                self.assertEqual(result['checkout'], record['checkout'])
                self.assertEqual(router.resolve(source, 'demo', 'chat'), record)
            self.assertEqual(observe.call_count, 2)
            for product, record in records.items():
                self.assertEqual((Path(record['journal'])/'pending').read_text(), product)

    def test_corrupt_previous_product_does_not_intercept_request_to_select_another(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            source=root/'journal'
            flag=root/'local/agpk-experiments/primary-w4.json'
            flag.parent.mkdir(parents=True)
            flag.write_text('{}')
            data={'hook_event_name':'PreToolUse','session_id':'chat','tool_name':'Bash','cwd':str(root),
                  'tool_input':{'command':'AGPK ["isolate","second","checkout","task"]'}}
            with patch.object(router.supervisor,'host_state',return_value=root/'host'), \
                    patch.object(router,'resolve',side_effect=AssertionError('old product cannot gate selection')), \
                    patch.object(hook.product_bootstrap,'execute',return_value='selected') as execute:
                result=hook.handle(source,'demo','codex',data)
            self.assertEqual(result['hookSpecificOutput']['permissionDecisionReason'],'selected')
            self.assertEqual(execute.call_args.args[0],source)

    def test_resolving_existing_verified_route_backfills_workstation_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / 'source/journal'
            source.mkdir(parents=True)
            with patch.object(router.supervisor, 'host_state', return_value=root / 'host'):
                source, token, route_path = router._route_path(source, 'demo', 'session')
                workspace = source.parent / 'agpk-session-workspaces' / token
                journal, checkout = workspace / 'journal', workspace / 'product'
                tools = journal / 'infrastructure/deploy/tools'
                tools.mkdir(parents=True)
                (tools / 'product-gate.py').write_text('Checkout = str\ndef require_binding(*args): pass\n')
                (workspace / 'ready.json').write_text('{"gitHead":"base"}')
                source_cfg = source.parent / 'local/product-oracle-tools.json'
                source_cfg.parent.mkdir()
                source_cfg.write_bytes(b'oracle bindings')
                route = {'version': 1, 'project': 'demo', 'product': 'counter', 'session': 'session',
                         'source': str(source), 'sourceCheckout': str(root / 'original'), 'productCommit': 'base',
                         'journal': router.supervisor._path(journal), 'checkout': router.supervisor._path(checkout)}
                route_path.parent.mkdir(parents=True)
                route_path.write_text(json.dumps(route))
                with patch.object(router.operations, 'enabled', return_value=True), \
                        patch.object(router.isolation, '_isolated_git', return_value=True), \
                        patch.object(router.isolation, '_isolated_product', return_value=True) as verify_product, \
                        patch.object(router, 'verify_projection'):
                    self.assertEqual(router.resolve(source, 'demo', 'session'), route)
                verify_product.assert_called_once_with(checkout, 'base', workspace / 'product-isolation.json',
                                                       established=True)
                copied = workspace / 'local/product-oracle-tools.json'
                self.assertEqual(copied.read_bytes(), source_cfg.read_bytes())
                self.assertFalse(copied.samefile(source_cfg))

    def test_invalid_bound_route_reports_the_cause_and_available_status(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root/'journal'
            flag = root/'local/agpk-experiments/primary-w4.json'
            flag.parent.mkdir(parents=True)
            flag.write_text('{}', encoding='utf8')
            data = {'hook_event_name': 'PreToolUse', 'session_id': 'chat', 'tool_name': 'Bash',
                    'tool_input': {'command': 'AGPK ["enrolled-products"]'}}
            with patch.object(router.supervisor, 'host_state', return_value=root/'host'), \
                    patch.object(router, 'resolve', side_effect=ValueError('The session product Git state differs')), \
                    patch.object(hook.product_bootstrap, 'execute') as execute:
                reply = hook.handle(source, 'demo', 'codex', data)
            reason = reply['hookSpecificOutput']['permissionDecisionReason']
            self.assertIn('The session product Git state differs', reason)
            self.assertIn('AGPK ["session-status"]', reason)
            execute.assert_not_called()

    def test_partial_lfs_hook_leaves_ordinary_codex_tools_to_the_client(self):
        self.enterContext(patch.object(private_dispatch, 'selected_pins', return_value=None))
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'source/journal';source.mkdir(parents=True)
            flag=source.parent/'local/agpk-experiments/primary-plan.json';flag.parent.mkdir(parents=True);flag.write_text('{}')
            isolated=root/'isolated';journal=isolated/'journal';journal.mkdir(parents=True);product=isolated/'product';product.mkdir()
            route={'journal':str(journal),'checkout':str(product)}
            def check(_repo,_project,_checkout,paths,*,unknown_dependencies=False):
                if unknown_dependencies or 'missing.bin' in paths:raise ValueError('Git LFS content is unavailable for missing.bin')
            data={'hook_event_name':'PreToolUse','session_id':'test','tool_name':'apply_patch','cwd':str(root),
                  'tool_input':{'command':'*** Begin Patch\n*** Update File: '+str(product/'plain.txt')+'\n*** End Patch'}}
            with patch.object(hook.monitor,'host_state',return_value=root/'host'),patch.object(router,'resolve',return_value=route), \
                 patch.object(readiness,'require_scope',side_effect=check) as require_scope:
                self.assertEqual(hook.handle(source,'demo','codex',data),{})
                data['tool_input']['command']='*** Begin Patch\n*** Update File: '+str(product/'missing.bin')+'\n*** End Patch'
                self.assertEqual(hook.handle(source,'demo','codex',data),{})
                data['tool_name']='Bash';data['tool_input']={'command':'arbitrary command'}
                self.assertEqual(hook.handle(source,'demo','codex',data),{})
                require_scope.assert_not_called()

    def test_flag_off_keeps_original_repo(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'journal';source.mkdir()
            data={'hook_event_name':'PreToolUse','session_id':'test','tool_name':'apply_patch',
                  'cwd':str(root),'tool_input':{'command':'*** Begin Patch\n*** End Patch'}}
            with patch.object(hook.monitor,'host_state',return_value=root/'host'), \
                    patch.object(router,'resolve',side_effect=AssertionError('default route must not load')):
                self.assertEqual(hook.handle(source,'demo','codex',data),{})

    def test_explicit_command_uses_isolated_route(self):
        self.enterContext(patch.object(private_dispatch, 'selected_pins', return_value=None))
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve();source=root/'source/journal';source.mkdir(parents=True)
            flag=source.parent/'local/agpk-experiments/primary-plan.json';flag.parent.mkdir(parents=True);flag.write_text('{}')
            isolated=root/'isolated';journal=isolated/'journal';journal.mkdir(parents=True);product=isolated/'product';product.mkdir()
            route={'journal':str(journal),'checkout':str(product)}
            data={'hook_event_name':'PreToolUse','session_id':'test','tool_name':'Bash','cwd':str(root),
                  'tool_input':{'command':'AGPK ["products"]'}}
            with patch.object(hook.monitor,'host_state',return_value=root/'host'),patch.object(router,'resolve',return_value=route), \
                    patch.object(hook.product_bootstrap,'execute',return_value='products') as execute:
                hook.handle(source,'demo','codex',data)
            execute.assert_called_once_with(journal, 'demo', 'test', ['products'])


if __name__=='__main__':unittest.main()

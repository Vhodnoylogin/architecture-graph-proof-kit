"""Synthetic scoped Git and authority copies; no trust against same-account processes."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from temp_support import LongPathTemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT/'infrastructure/deploy/tools'))
import experimental_session_isolation as isolation
import product_authority as authority


@unittest.skipUnless(shutil.which('git'), 'Git is required')
class SessionCopyPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp = LongPathTemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(); self.source = self.root/'source'/'journal'
        self.source.mkdir(parents=True)
        self.env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_ALLOW_PROTOCOL='file',
                        GIT_TERMINAL_PROMPT='0',GIT_LFS_SKIP_SMUDGE='1')
        self.git(self.source,'init','--initial-branch=projects/demo')
        self.git(self.source,'config','user.name','Synthetic owner')
        self.git(self.source,'config','user.email','fixture@example.invalid')
        self.git(self.source,'config','commit.gpgsign','false')
        (self.source/'owner.txt').write_text('owner baseline\n',encoding='utf8')
        self.git(self.source,'add','owner.txt');self.git(self.source,'commit','-qm','Owner baseline')
        self.base=self.git(self.source,'rev-parse','HEAD')
        (self.source/'own.txt').write_text('own history\n',encoding='utf8')
        self.git(self.source,'add','own.txt');self.git(self.source,'commit','-qm','Own history')
        self.head=self.git(self.source,'rev-parse','HEAD')
        self.git(self.source,'checkout','-qb','projects/foreign')
        (self.source/'foreign.txt').write_text('synthetic-secret-foreign-only\n',encoding='utf8')
        self.git(self.source,'add','foreign.txt');self.git(self.source,'commit','-qm','Foreign branch')
        self.foreign=self.git(self.source,'rev-parse','HEAD')
        self.git(self.source,'tag','foreign-tag')
        self.git(self.source,'checkout','-q','projects/demo')
        (self.source/'neighbor-draft.txt').write_text('foreign-uncommitted-draft\n',encoding='utf8')
        self.source_local=self.source.parent/'local'; self.area=self.root/'session';self.area.mkdir()
        self.journal=self.area/'journal';self.marker=self.area/'git-isolation.json'

    def git(self, cwd, *args, check=True):
        result=subprocess.run(['git','-C',str(cwd),*args],env=self.env,capture_output=True,check=check,timeout=60)
        return result.stdout.decode('utf8').strip() if check else result

    def test_clone_has_only_own_reachable_history_no_other_refs_objects_or_remote(self):
        isolation._clone_journal(self.source,self.journal,'demo',self.head,self.marker)
        self.assertTrue(isolation._isolated_git(self.journal,'demo',self.head,self.marker))
        self.assertEqual(self.git(self.journal,'rev-parse','HEAD'),self.head)
        self.assertEqual(self.git(self.journal,'show',self.base+':owner.txt'),'owner baseline')
        self.assertEqual(self.git(self.journal,'for-each-ref','--format=%(refname)'), 'refs/heads/projects/demo')
        self.assertEqual(self.git(self.journal,'remote'),'')
        self.assertNotEqual(self.git(self.journal,'cat-file','-e',self.foreign,check=False).returncode,0)
        self.assertFalse((self.journal/'foreign.txt').exists())
        self.assertFalse((self.journal/'neighbor-draft.txt').exists())
        self.assertTrue((self.source/'neighbor-draft.txt').is_file())
        self.marker.unlink()
        self.assertFalse(isolation._isolated_git(self.journal,'demo',self.head,self.marker))

    def test_product_clone_preserves_identity_without_foreign_objects_or_fetch_refspec(self):
        target=self.area/'product';marker=self.area/'product-isolation.json'
        origin='https://example.invalid/synthetic-product.git'
        isolation._clone_product(self.source,target,'refs/heads/projects/demo',self.head,origin,marker)
        self.assertTrue(isolation._isolated_product(target,self.head,marker))
        self.assertEqual(self.git(target,'remote','get-url','origin'),origin)
        self.assertNotEqual(self.git(target,'config','--get-all','remote.origin.fetch',check=False).returncode,0)
        self.assertEqual(self.git(target,'show',self.base+':owner.txt'),'owner baseline')
        self.assertNotEqual(self.git(target,'cat-file','-e',self.foreign,check=False).returncode,0)
        self.assertFalse((target/'neighbor-draft.txt').exists())
        self.git(target,'update-ref','refs/tags/unexpected',self.head)
        self.assertFalse(isolation._isolated_product(target,self.head,marker))

    def test_detached_product_copies_exact_head_without_touching_source_refs(self):
        self.git(self.source,'checkout','--detach',self.head)
        source_refs=self.git(self.source,'show-ref')
        target=self.area/'detached-product';marker=self.area/'detached-isolation.json'
        isolation._clone_product(self.source,target,'',self.head,'https://example.invalid/product.git',marker)
        self.assertTrue(isolation._isolated_product(target,self.head,marker))
        self.assertEqual(self.git(target,'symbolic-ref','HEAD'),'refs/heads/agpk-session')
        self.assertEqual(self.git(target,'rev-parse','HEAD'),self.head)
        self.assertEqual(self.git(target,'show',self.base+':owner.txt'),'owner baseline')
        self.assertNotEqual(self.git(target,'cat-file','-e',self.foreign,check=False).returncode,0)
        self.assertEqual(self.git(self.source,'show-ref'),source_refs)
        self.assertNotEqual(self.git(self.source,'symbolic-ref','-q','HEAD',check=False).returncode,0)
        self.assertEqual((self.source/'neighbor-draft.txt').read_text(),'foreign-uncommitted-draft\n')

    def test_established_product_allows_only_direct_origin_refs_in_the_baseline(self):
        target = self.area/'product'
        marker = self.area/'product-isolation.json'
        origin = 'https://example.invalid/synthetic-product.git'
        isolation._clone_product(self.source, target, 'refs/heads/projects/demo', self.head, origin, marker)
        self.git(target, 'update-ref', 'refs/remotes/origin/development', self.head)
        self.git(target, 'update-ref', 'refs/remotes/origin/main', self.base)
        self.assertFalse(isolation._isolated_product(target, self.head, marker))
        self.assertTrue(isolation._isolated_product(target, self.head, marker, established=True))

        local = subprocess.run(['git', '-C', str(target), '-c', 'user.name=Fixture',
                                '-c', 'user.email=fixture@example.invalid', 'commit-tree',
                                self.head + '^{tree}', '-p', self.head],
                               input=b'New local commit\n', env=self.env, check=True, capture_output=True
                               ).stdout.decode('ascii').strip()
        self.git(target, 'update-ref', 'refs/heads/projects/demo', local)
        self.assertTrue(isolation._isolated_product(target, self.head, marker, established=True))
        for ref, revision in [('refs/remotes/origin/unpublished', local),
                              ('refs/remotes/another/main', self.base),
                              ('refs/heads/extra', self.base), ('refs/tags/extra', self.base)]:
            with self.subTest(ref=ref):
                self.git(target, 'update-ref', ref, revision)
                self.assertFalse(isolation._isolated_product(target, self.head, marker, established=True))
                self.git(target, 'update-ref', '-d', ref)
        self.git(target, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        self.assertFalse(isolation._isolated_product(target, self.head, marker, established=True))
        self.git(target, 'symbolic-ref', '--delete', 'refs/remotes/origin/HEAD')
        self.git(target, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')
        self.assertFalse(isolation._isolated_product(target, self.head, marker, established=True))
        self.git(target, 'config', '--unset-all', 'remote.origin.fetch')
        self.assertTrue(isolation._isolated_product(target, self.head, marker, established=True))

    def test_long_paths_remain_enabled_in_both_product_copy_modes(self):
        self.git(self.source, 'config', 'core.longpaths', 'true')
        relative = Path('folder-' + 'a' * 80) / ('file-' + 'b' * 60 + '.txt')
        (self.source / relative).parent.mkdir()
        (self.source / relative).write_bytes(b'long fixture content')
        self.git(self.source, 'add', relative.as_posix())
        self.git(self.source, 'commit', '-qm', 'Track nested product content')
        head = self.git(self.source, 'rev-parse', 'HEAD')
        parent = self.area / ('session-' + 'c' * 64)
        parent.mkdir()
        for name, branch in [('attached', 'refs/heads/projects/demo'), ('detached', '')]:
            if not branch:
                self.git(self.source, 'checkout', '--detach', head)
            target = parent / name
            isolation._clone_product(self.source, target, branch, head, 'https://example.invalid/product.git', parent/(name+'.json'))
            self.assertEqual(self.git(target, 'config', '--local', 'core.longpaths'), 'true')
            self.assertGreater(len(str(target / relative)), 260)
            self.assertEqual(self.git(target, 'hash-object', '--no-filters', '--', relative.as_posix()),
                             self.git(self.source, 'rev-parse', head + ':' + relative.as_posix()))
            self.assertEqual(self.git(target, 'status', '--porcelain'), '')

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'OpenSSH is required')
    def test_signed_enrollment_is_restored_and_foreign_authority_stays_out(self):
        keys=self.source_local/'product-authority';keys.mkdir(parents=True)
        private=self.root/'owner-key'
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(private)],check=True,capture_output=True)
        (keys/'demo.allowed-signers').write_text('project-owner '+private.with_suffix('.pub').read_text(),encoding='utf8')
        (keys/'foreign.json').write_text('synthetic-secret-other-project',encoding='utf8')
        doc=self.source/'projects/demo/knowledge/owner.txt';doc.parent.mkdir(parents=True)
        doc.write_bytes(b'approved document\n')
        files={'knowledge/owner.txt':hashlib.sha256(doc.read_bytes()).hexdigest()}
        requirements=self.source/'projects/demo'/authority.REQUIREMENTS
        requirements.parent.mkdir(parents=True,exist_ok=True);requirements.write_bytes(b'{"version":1,"entries":[]}\n')
        files[authority.REQUIREMENTS]=hashlib.sha256(requirements.read_bytes()).hexdigest()
        manifest=self.source/'projects/demo'/authority.MANIFEST;manifest.parent.mkdir(parents=True,exist_ok=True)
        manifest.write_text(json.dumps({'version':1,'project':'demo','replaces':None,'files':files}),encoding='utf8')
        subprocess.run(['ssh-keygen','-Y','sign','-f',str(private),'-n',authority.NAMESPACE,str(manifest)],check=True,capture_output=True)
        self.git(self.source,'add','projects/demo');self.git(self.source,'commit','-qm','Signed owner baseline')
        signed=self.git(self.source,'rev-parse','HEAD')
        isolation._clone_journal(self.source,self.journal,'demo',signed,self.marker)
        isolation._copy_project_authority(self.source_local,self.area/'local','demo')
        self.assertEqual(authority.configured(self.journal,'demo'),{'version':1,'mode':'signed'})
        self.assertEqual(authority.verify_signed(self.journal,'demo',signed,required=files),files)
        self.assertFalse((self.area/'local/product-authority/foreign.json').exists())
        self.assertEqual((keys/'foreign.json').read_text(),'synthetic-secret-other-project')
        backup=self.root/'backup-local';isolation._copy_project_authority(self.area/'local',backup,'demo')
        restored=self.root/'restored';restored.mkdir();shutil.copytree(backup,restored/'local')
        restored_journal=restored/'journal';isolation._clone_journal(self.source,restored_journal,'demo',signed,restored/'git-isolation.json')
        self.assertEqual(authority.verify_signed(restored_journal,'demo',signed,required=files),files)

    def test_session_bindings_are_backfilled_as_separate_files_without_replacing_user_data(self):
        target_local = self.area / 'local'
        profile = self.source_local / 'agpk-agent-profile'
        profile.mkdir(parents=True)
        (profile / 'host.json').write_bytes(b'{"version":1}')
        (profile / 'other-chat.json').write_bytes(b'private')
        (self.source_local / 'product-oracle-tools.json').write_bytes(b'{"version":1}')
        isolation._copy_workstation_bindings(self.source_local, target_local)
        self.assertFalse((target_local / 'agpk-agent-profile/other-chat.json').exists())
        self.assertFalse((target_local / 'agpk-agent-profile/recipe.json').exists())
        host = target_local / 'agpk-agent-profile/host.json'
        self.assertEqual(host.read_bytes(), (profile / 'host.json').read_bytes())
        self.assertFalse(host.samefile(profile / 'host.json'))
        self.assertEqual((target_local / 'product-oracle-tools.json').read_bytes(), b'{"version":1}')
        host.write_bytes(b'existing session binding')
        (profile / 'recipe.json').write_bytes(b'new recipe')
        isolation._copy_workstation_bindings(self.source_local, target_local)
        self.assertEqual(host.read_bytes(), b'existing session binding')
        self.assertEqual((profile / 'host.json').read_bytes(), b'{"version":1}')
        self.assertEqual((target_local / 'agpk-agent-profile/recipe.json').read_bytes(), b'new recipe')

    def test_unexpected_destination_authority_is_not_replaced_or_copied(self):
        source=self.source_local/'product-authority';source.mkdir(parents=True)
        (source/'demo.json').write_text('{"version":1}')
        target=self.area/'local/product-authority';target.mkdir(parents=True)
        (target/'foreign.json').write_text('retain')
        with self.assertRaisesRegex(ValueError,'unrelated data'):
            isolation._copy_project_authority(self.source_local,self.area/'local','demo')
        self.assertEqual((target/'foreign.json').read_text(),'retain')
        self.assertFalse((target/'demo.json').exists())


class LocalProductIdentityCopyTests(unittest.TestCase):
    def test_selected_local_identity_is_idempotent_and_preserves_conflicts(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            source, target = root / 'source', root / 'session'
            directory = source / 'product-identities'
            directory.mkdir(parents=True)
            name = 'a' * 32
            key = 'agpk-local:' + name
            selected = directory / (name + '.json')
            selected.write_bytes(b'{"version": 1}\n')
            (directory / ('b' * 32 + '.json')).write_bytes(b'foreign')
            isolation._copy_local_product_identity(source, target, 'https://example.test/project.git')
            self.assertFalse(target.exists())
            for _ in range(2):
                isolation._copy_local_product_identity(source, target, key)
            local = target / 'product-identities' / selected.name
            self.assertEqual(list(local.parent.iterdir()), [local])
            self.assertEqual(local.read_bytes(), selected.read_bytes())
            local.write_bytes(b'previous user-owned content')
            with self.assertRaisesRegex(ValueError, 'different contents'):
                isolation._copy_local_product_identity(source, target, key)
            self.assertEqual(local.read_bytes(), b'previous user-owned content')


class PrimaryCopyEntryTests(unittest.TestCase):
    def test_w2_workspace_depends_on_saved_product_policy_without_enabling_w4(self):
        import primary_model_plan
        import product_bootstrap as bootstrap
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as folder, patch.object(bootstrap, '_gate_for') as load_gate:
            journal = Path(folder) / 'journal'
            gate = load_gate.return_value
            gate.graph_cli.commit_sha = Mock(return_value='saved')
            gate.policy_at.return_value = {'legacy': {'workflow': 2}, 'modern': {'workflow': 4}}
            self.assertTrue(primary_model_plan.workspace_enabled(journal, 'demo', 'legacy'))
            gate.policy_at.assert_called_with(journal, 'demo', 'saved')
            self.assertFalse(primary_model_plan.workspace_enabled(journal, 'demo', 'modern'))
            self.assertFalse(primary_model_plan.enabled(journal, 'demo'))
            gate.required_checks.side_effect = ValueError('not enrolled')
            with self.assertRaisesRegex(ValueError, 'not enrolled'):
                primary_model_plan.workspace_enabled(journal, 'demo', 'unknown')

    def test_only_observed_enrolled_primary_session_can_prepare_a_retained_snapshot(self):
        from contextlib import ExitStack
        import experimental_chat_history as history
        import primary_model_plan
        import product_bootstrap as bootstrap

        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder).resolve()
            enabled = stack.enter_context(patch.object(primary_model_plan, 'workspace_enabled', return_value=False))
            stack.enter_context(patch.object(isolation.supervisor, 'enabled', return_value=True))
            stack.enter_context(patch.object(isolation.package_runtime, 'verify_projection'))
            stack.enter_context(patch.object(isolation.supervisor, 'protected_targets', return_value=[]))
            binding = stack.enter_context(patch.object(bootstrap, '_product'))
            observe = stack.enter_context(patch.object(history, 'find_direct_quote'))
            generation = stack.enter_context(patch.object(history, 'prompt_generation'))
            prepare = stack.enter_context(patch.object(isolation, '_prepare_copy'))
            args = (root / 'journal', 'demo', 'session', 'counter', root / 'counter', 'Continue')
            with self.assertRaisesRegex(ValueError, 'active project route'):
                isolation.prepare_primary_copy(*args)
            prepare.assert_not_called()
            enabled.return_value = True
            binding.side_effect = ValueError('not enrolled')
            with self.assertRaisesRegex(ValueError, 'not enrolled'):
                isolation.prepare_primary_copy(*args)
            prepare.assert_not_called()
            binding.side_effect = None
            generation.side_effect = ValueError('unobserved')
            with self.assertRaisesRegex(ValueError, 'unobserved'):
                isolation.prepare_primary_copy(*args)
            prepare.assert_not_called()
            generation.side_effect = None
            isolation.prepare_primary_copy(*args)
            observe.assert_called_with(Path.home() / '.codex/sessions', 'session', 'Continue')
            self.assertTrue(prepare.call_args.kwargs['retain_backup'])


class NativeSessionPrefixTests(unittest.TestCase):
    def test_reservation_excludes_both_saved_and_working_subject_ids(self):
        from dolt_contract import parse_contract
        from dolt_native import DoltNative
        from dolt_runtime import binary

        runtime = os.environ.get('DOLT_TEST_BINARY') or binary(ROOT.parent / 'local')
        if not runtime:
            self.skipTest('The pinned Dolt runtime is required')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            local, host = root / 'local', root / 'host'
            host.mkdir()
            schema = {'version': 1, 'tables': [{
                'name': 'subject', 'columns': [
                    {'name': 'id', 'type': 'bigint', 'nullable': False},
                    {'name': 'ref_id', 'type': 'bigint', 'nullable': True},
                ], 'primaryKey': ['id'],
            }], 'views': []}
            contract = parse_contract(json.dumps(schema))
            native = DoltNative(runtime, local, 'demo', contract=contract)
            native.initialize()
            first = 1_000_000_000_000
            native._run('sql', script=f'INSERT INTO subject VALUES ({first * 1_000_000}, NULL);')
            saved = native.commit_working('Record the saved subject ID')
            native._run('sql', script=f'DELETE FROM subject; INSERT INTO subject VALUES (1, {(first + 1) * 1_000_000 + 999_999});')
            position = native.scope_position()
            source = SimpleNamespace(local=local, contract=contract, native=native, point_at=lambda _: saved)
            with patch.object(isolation.secrets, 'randbelow', side_effect=[0, 1, 2, 2, 3]):
                a = isolation._prefix(source, host, 'a' * 64)
                b = isolation._prefix(source, host, 'b' * 64)
            self.assertEqual(a, first + 2)
            self.assertEqual(b, first + 3)
            self.assertEqual(isolation._prefix(source, host, 'a' * 64, expected=a), a)
            self.assertEqual(native.scope_position(), position)


if __name__=='__main__':unittest.main()

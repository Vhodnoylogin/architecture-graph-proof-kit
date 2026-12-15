"""Failure, crash and trust-boundary checks for architecture contracts."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO/'infrastructure/admin/tools'), str(REPO/'infrastructure/deploy/tools')]
import architecture_scope
import extensions
import external
import snapshot_io
import schema
import catalog
import guard_commit
spec = importlib.util.spec_from_file_location('contract_export', REPO/'infrastructure/deploy/tools/db-export.py')
db = importlib.util.module_from_spec(spec); spec.loader.exec_module(db)

class Contracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.out = self.root/'db-text'
        self.database = self.root/'source.db'
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            con.executescript("CREATE TABLE a(id INTEGER PRIMARY KEY,value TEXT); CREATE TABLE b(id INTEGER PRIMARY KEY,value TEXT); INSERT INTO a VALUES(1,'old'); INSERT INTO b VALUES(1,'old');")
            con.commit()
        self.sets = {n: {'sql': 'SELECT * FROM '+n, 'key':['id'], 'restore':n} for n in ('a','b')}
        self.stack = contextlib.ExitStack()
        for name, value in [('DB',self.database),('OUT',self.out),('SETS',self.sets),('PROJECT_SETS',{'a','b'}),('PROJECT_SET_ERRORS',[]),('CLOUD',False)]:
            self.stack.enter_context(patch.object(db,name,value))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
    def tearDown(self):
        self.stack.close(); self.temp.cleanup()
    def export(self): return db.export()

    def test_required_query_error_never_reports_success(self):
        self.assertEqual(self.export(),0)
        old=(self.out/'b.jsonl').read_bytes()
        self.sets['b']['sql']='SELECT no_such_column FROM b'
        self.assertEqual(self.export(),3)
        self.assertEqual(db.export(check_only=True),3)
        self.assertEqual((self.out/'b.jsonl').read_bytes(),old)

    def test_optional_missing_set_is_recorded_in_bundle(self):
        self.sets['b'].update(sql='SELECT * FROM absent_table',required=False)
        self.assertEqual(self.export(),0)
        with db.batch() as batch:
            self.assertIn('b',snapshot_io.verify(batch.complete())['optionalSkipped'])

    def test_missing_persistent_admin_table_is_incomplete(self):
        self.sets['messages']={'sql':'SELECT * FROM messages','key':['id'],'restore':'messages'}
        self.assertEqual(self.export(),3)
        self.assertFalse((self.out/'a.jsonl').exists())

    def test_malformed_definition_is_not_silently_filtered(self):
        for data in ({'required-data':{'required':True,'key':['id']}},{'../escape':{'sql':'SELECT 1','key':['id']}},{'a':{'sql':'SELECT 1','key':['id'],'required':'false'}},[]):
            with self.assertRaises(ValueError): extensions.data_sets(data)

    def test_failed_second_write_restores_both_previous_files(self):
        self.export()
        before={p.name:p.read_bytes() for p in self.out.iterdir()}
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            con.execute("UPDATE a SET value='new'");con.execute("UPDATE b SET value='new'");con.commit()
        real=snapshot_io.atomic_write
        failed=False
        def crash(path,text,*args,**kwargs):
            nonlocal failed
            if path==self.out/'b.jsonl' and not failed:
                failed=True;raise OSError('disk failure')
            return real(path,text,*args,**kwargs)
        with patch.object(snapshot_io,'atomic_write',side_effect=crash),self.assertRaises(OSError): self.export()
        self.assertEqual({p.name:p.read_bytes() for p in self.out.iterdir()},before)

    def test_crash_after_pointer_restores_previous_complete_pointer(self):
        self.export()
        with db.batch() as batch: before=batch.complete()
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            con.execute("UPDATE a SET value='new'");con.commit()
        real=Path.unlink
        def crash(path,*args,**kwargs):
            if path.name=='pending.json': raise OSError('interrupted before completion marker')
            return real(path,*args,**kwargs)
        with patch.object(Path,'unlink',crash), self.assertRaises(OSError): self.export()
        with db.batch() as batch:
            self.assertEqual(batch.complete(),before)
        self.assertIn('old',(self.out/'a.jsonl').read_text())

    def test_incoming_git_bytes_update_complete_snapshot(self):
        self.export()
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            con.execute("UPDATE a SET value='incoming'");con.commit()
        (self.out/'a.jsonl').write_text('{"id": 1, "value": "incoming"}\n')
        self.assertEqual(self.export(),0)
        with db.batch() as batch:
            self.assertEqual((batch.complete()/'a.jsonl').read_bytes(),(self.out/'a.jsonl').read_bytes())

    def test_corrupt_snapshot_rejected_before_destination_write(self):
        self.export()
        with db.batch() as batch: folder=batch.complete()
        (folder/'a.jsonl').write_text('corruption')
        target=self.root/'restored.db'
        with patch.object(db,'DB',target),patch.object(sys,'argv',['db-export.py','--restore','--snapshot',str(folder)]),self.assertRaises(ValueError): db.main()
        self.assertFalse(target.exists())

    def test_complete_bundle_restores_all_tables(self):
        self.export()
        with db.batch() as batch: folder=batch.complete()
        target=self.root/'restored.db'
        with patch.object(db,'DB',target),patch.object(sys,'argv',['db-export.py','--restore','--snapshot',str(folder)]):
            self.assertEqual(db.main(),0)
        with contextlib.closing(sqlite3.connect(target)) as con:
            self.assertEqual(con.execute('SELECT value FROM a').fetchone()[0],'old')
            self.assertEqual(con.execute('SELECT value FROM b').fetchone()[0],'old')

    def test_provisioning_restore_preserves_existing_authored_data(self):
        target = self.root / 'existing.db'
        for path, value in ((self.database, 'branch'), (target, 'local')):
            with contextlib.closing(sqlite3.connect(path)) as con:
                schema.ensure(con)
                con.execute('INSERT INTO tasks(id, title) VALUES (1, ?)', (value,))
                con.execute('INSERT INTO decisions(id, text) VALUES (1, ?)', (value,))
                con.execute('INSERT INTO message_reads VALUES (1, ?, ?)', ('reader', value))
                con.execute('CREATE TABLE business(id INTEGER PRIMARY KEY, note TEXT)')
                con.execute('INSERT INTO business VALUES (1, ?)', (value,))
                con.commit()
        for name, key in (('tasks', ['id']), ('decisions', ['id']),
                          ('message_reads', ['msgId', 'chat']), ('business', ['id'])):
            self.sets[name] = {'sql': 'SELECT * FROM ' + name, 'key': key, 'restore': name}
        self.assertEqual(self.export(), 0)
        before = target.read_bytes()
        with patch.object(db, 'DB', target), patch.object(sys, 'argv', ['db-export.py', '--restore-new']):
            self.assertEqual(db.main(), 4)
        self.assertEqual(target.read_bytes(), before)

    def test_failed_provisioning_restore_leaves_database_eligible_for_retry(self):
        self.assertEqual(self.export(), 0)
        data = self.out / 'b.jsonl'
        original = data.read_bytes()
        data.write_text('invalid JSON\n', encoding='utf-8')
        target = self.root / 'interrupted.db'
        with patch.object(db, 'DB', target), patch.object(sys, 'argv', ['db-export.py', '--restore-new']):
            with self.assertRaises(ValueError):
                db.main()
            with contextlib.closing(sqlite3.connect(target)) as con:
                self.assertEqual(con.execute('SELECT name FROM sqlite_master').fetchall(), [])
            data.write_bytes(original)
            self.assertEqual(db.main(), 0)
        with contextlib.closing(sqlite3.connect(target)) as con:
            self.assertEqual(con.execute('SELECT value FROM a').fetchone()[0], 'old')
            self.assertEqual(con.execute('SELECT value FROM b').fetchone()[0], 'old')
            self.assertEqual(con.execute('SELECT version FROM _project_meta_schema').fetchone()[0], schema.VERSION)

    def test_new_restore_rolls_back_if_schema_cannot_be_applied(self):
        self.assertEqual(self.export(), 0)
        with (self.out / 'schema.sql').open('a', encoding='utf-8') as exported:
            exported.write('\n-- table broken\nCREATE TABLE broken (;\n')
        target = self.root / 'restore-invalid-schema.db'
        with patch.object(db, 'DB', target):
            with self.assertRaisesRegex(RuntimeError, 'table broken'):
                db.restore(new_only=True)
            with contextlib.closing(sqlite3.connect(target)) as con:
                self.assertEqual(con.execute('SELECT name FROM sqlite_master').fetchall(), [])
            self.assertEqual(db.restore(), 0)
        with contextlib.closing(sqlite3.connect(target)) as con:
            self.assertEqual(con.execute('SELECT value FROM a').fetchone()[0], 'old')

    def test_preserve_live_conflict_rolls_back_then_allows_retry(self):
        def git(*args):
            return subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True).stdout.decode().strip()

        self.sets['tasks'] = {'sql': 'SELECT * FROM tasks', 'key': ['id'], 'restore': 'tasks', 'keep': True}
        self.sets['chats'] = {'sql': 'SELECT name, subject, startedAt FROM chats', 'key': ['name'],
                              'restore': 'chats', 'keep': True}
        with contextlib.closing(sqlite3.connect(self.database)) as con:
            schema.ensure(con)
            con.execute("INSERT INTO tasks(id, title) VALUES (1, 'baseline')")
            con.execute("INSERT INTO chats(name, subject) VALUES ('reader', 'baseline')")
            con.commit()
            self.assertEqual(self.export(), 0)
            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@local')
            git('add', 'db-text')
            git('commit', '-qm', 'baseline')
            base = git('rev-parse', 'HEAD')

            con.execute("UPDATE a SET value = 'incoming'")
            con.execute("UPDATE tasks SET title = 'incoming' WHERE id = 1")
            con.execute("UPDATE chats SET subject = 'incoming' WHERE name = 'reader'")
            con.commit()
            self.assertEqual(self.export(), 0)
            git('add', 'db-text')
            git('commit', '-qm', 'incoming')

            con.execute("UPDATE a SET value = 'old'")
            con.execute("UPDATE tasks SET title = 'unsaved' WHERE id = 1")
            con.execute("UPDATE chats SET subject = 'baseline', lastSeen = 'local' WHERE name = 'reader'")
            con.commit()
            args = ['db-export.py', '--restore-since', base, '--preserve-live']
            with patch.object(db.P, 'repo', self.root), patch.object(sys, 'argv', args):
                with contextlib.redirect_stderr(io.StringIO()) as output:
                    self.assertEqual(db.main(), 5)
                self.assertIn('tasks', output.getvalue())
                self.assertIn('ключ 1', output.getvalue())
                self.assertEqual(con.execute('SELECT value FROM a').fetchone()[0], 'old')
                self.assertEqual(con.execute('SELECT title FROM tasks WHERE id = 1').fetchone()[0], 'unsaved')

                con.execute("UPDATE tasks SET title = 'baseline' WHERE id = 1")
                con.commit()
                self.assertEqual(db.main(), 0)
                self.assertEqual(db.main(), 0)
            self.assertEqual(con.execute('SELECT value FROM a').fetchone()[0], 'incoming')
            self.assertEqual(con.execute('SELECT title FROM tasks WHERE id = 1').fetchone()[0], 'incoming')
            self.assertEqual(con.execute('SELECT subject, lastSeen FROM chats').fetchone(), ('incoming', 'local'))

    def test_identical_export_reuses_generation_and_retains_two(self):
        self.export()
        with db.batch() as batch: first=batch.complete()
        self.export()
        with db.batch() as batch: self.assertEqual(batch.complete(),first)
        for value in ('one','two','three'):
            with contextlib.closing(sqlite3.connect(self.database)) as con:
                con.execute('UPDATE a SET value=?',(value,));con.commit()
            self.export()
        self.assertEqual(len(list((self.out.parent/'.db-export-state').glob('batch-*'))),2)

    def task(self,repo):
        file=repo.parent/'local/architecture-tasks/test.json';file.parent.mkdir(parents=True)
        file.write_text(json.dumps({'version':1,'taskId':'test','repo':str(repo.resolve()),'status':'active','userRequest':'Change shared architecture'}))
        return file

    def test_scope_requires_invocation_and_matching_repository(self):
        repo=self.root/'repo';repo.mkdir();self.task(repo)
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':''}),self.assertRaises(ValueError): architecture_scope.require(repo)
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':'test'}):
            self.assertEqual(architecture_scope.require(repo)['taskId'],'test')
            other=self.root/'other';other.mkdir()
            with self.assertRaises(ValueError): architecture_scope.require(other)

    def test_closed_task_is_not_authorization(self):
        repo=self.root/'repo';repo.mkdir();file=self.task(repo)
        doc=json.loads(file.read_text());doc['status']='complete';file.write_text(json.dumps(doc))
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':'test'}),self.assertRaises(ValueError): architecture_scope.require(repo)

    def extension(self,kind='tool-profile'):
        journal=self.root/'repo/projects/demo';folder=journal/'extensions/sample';folder.mkdir(parents=True)
        local=self.root/'local';local.mkdir()
        (folder/'extension.json').write_text(json.dumps({'version':1,'id':'sample','kind':kind,'files':['config.json']}))
        (folder/'config.json').write_text(json.dumps({'version':1,'profiles':{'example':{'executable':'python','argv':['-c','pass']}}} if kind=='tool-profile' else {'business':{'sql':'SELECT * FROM a','key':['id'],'restore':'a'}}))
        _,_,digest=extensions.load(journal,'sample')
        (local/'extensions.json').write_text(json.dumps({'version':1,'enabled':{'sample':digest}}))
        return journal,local,folder

    def test_extension_is_not_active_until_enabled(self):
        journal,local,_=self.extension();(local/'extensions.json').unlink()
        self.assertEqual(extensions.enabled(journal,local,'tool-profile'),{})

    def test_extension_change_requires_explicit_reenable(self):
        journal,local,folder=self.extension();(folder/'config.json').write_text('{"version":1,"profiles":{}}')
        with self.assertRaisesRegex(ValueError,'enable again'): extensions.enabled(journal,local,'tool-profile')

    def test_extension_uses_bytes_verified_before_concurrent_edit(self):
        journal,local,folder=self.extension()
        real=extensions.load
        def changed(*args):
            result=real(*args)
            (folder/'config.json').write_text('{"version":1,"profiles":{"unapproved":{}}}')
            return result
        with patch.object(extensions,'load',side_effect=changed):
            self.assertEqual(set(extensions.enabled(journal,local,'tool-profile')),{'example'})

    def test_extension_paths_cannot_escape_journal(self):
        journal,_,folder=self.extension()
        doc=json.loads((folder/'extension.json').read_text());doc['files']=['../../outside.json']
        (folder/'extension.json').write_text(json.dumps(doc))
        with self.assertRaises(ValueError): extensions.load(journal,'sample')

    def test_active_data_extension_supplies_declared_sets(self):
        journal,local,_=self.extension('data-set')
        self.assertEqual(extensions.enabled(journal,local,'data-set')['business']['restore'],'a')

    def test_descriptor_is_parsed_and_hashed_from_one_read(self):
        journal,local,folder=self.extension()
        original = Path.open
        reads = []
        def observe(path, *args, **kwargs):
            if path == folder / 'extension.json':
                reads.append(path)
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', observe):
            self.assertEqual(set(extensions.enabled(journal,local,'tool-profile')),{'example'})
        self.assertEqual(reads, [folder / 'extension.json'])

    def knowledge(self):
        journal,local,folder=self.extension()
        (folder/'extension.json').write_text(json.dumps({'version':1,'id':'sample','kind':'knowledge-source','files':['knowledge.md']}))
        (folder/'knowledge.md').write_text('# Extension\n\nApproved knowledge.\n')
        _,_,digest=extensions.load(journal,'sample')
        (local/'extensions.json').write_text(json.dumps({'version':1,'enabled':{'sample':digest}}))
        return journal,local,folder

    def test_knowledge_search_requires_explicit_connection(self):
        journal,local,folder=self.knowledge()
        fake=SimpleNamespace(repo=journal.parents[1],project_id='demo',local=local,index_data=local/'index')
        with patch.object(catalog,'P',fake):
            catalog.build_search([])
            with contextlib.closing(sqlite3.connect(fake.index_data/'search.db')) as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM pages').fetchone()[0],1)
            (local/'extensions.json').unlink()
            catalog.build_search([])
            with contextlib.closing(sqlite3.connect(fake.index_data/'search.db')) as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM pages').fetchone()[0],0)

    def test_knowledge_edit_after_grant_never_enters_search(self):
        journal,local,folder=self.knowledge()
        real=extensions.load
        def changed(*args):
            result=real(*args)
            (folder/'knowledge.md').write_text('# Unapproved\n\nUnapproved knowledge.\n')
            return result
        fake=SimpleNamespace(repo=journal.parents[1],project_id='demo',local=local,index_data=local/'index')
        with patch.object(catalog,'P',fake),patch.object(extensions,'load',side_effect=changed),self.assertRaises(RuntimeError):
            catalog.build_search([])
        self.assertFalse((fake.index_data/'search.db').exists())

    def test_common_commit_requires_explicit_task_but_main_delivery_does_not(self):
        repo=self.root/'repo';repo.mkdir()
        def git(*args):
            return subprocess.run(['git','-C',str(repo),*args],check=True,capture_output=True)
        git('init','-q','-b','main');git('config','user.name','Test');git('config','user.email','test@local')
        file=repo/'infrastructure/contract.txt';file.parent.mkdir();file.write_text('main')
        git('add','.');git('commit','-qm','main');git('switch','-qc','projects/demo')
        file.write_text('change');git('add','.')
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':''}): self.assertEqual(guard_commit.check(repo),1)
        self.task(repo)
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':'test'}): self.assertEqual(guard_commit.check(repo),0)
        git('commit','-qm','project');file.write_text('main');git('add','.')
        with patch.dict(os.environ,{'AI_ARCHITECTURE_TASK':''}): self.assertEqual(guard_commit.check(repo),0)

    def test_disappeared_active_knowledge_preserves_previous_index(self):
        journal,local,folder=self.knowledge()
        fake=SimpleNamespace(repo=journal.parents[1],project_id='demo',local=local,index_data=local/'index')
        with patch.object(catalog,'P',fake):
            catalog.build_search([])
            pinned=extensions.enabled(journal,local,'knowledge-source')
            (folder/'knowledge.md').unlink()
            with self.assertRaises(RuntimeError): catalog.build_search([],pinned)
            with contextlib.closing(sqlite3.connect(fake.index_data/'search.db')) as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM pages').fetchone()[0],1)

    def test_extension_hash_preserves_file_boundaries(self):
        journal,local,folder=self.knowledge()
        (folder/'extension.json').write_text(json.dumps({'version':1,'id':'sample','kind':'knowledge-source','files':['a.md','b.md']}))
        (folder/'a.md').write_text('Xb.mdY');(folder/'b.md').write_text('Z')
        _,_,digest=extensions.load(journal,'sample')
        (local/'extensions.json').write_text(json.dumps({'version':1,'enabled':{'sample':digest}}))
        # Old rel+bytes concatenation has identical input after this redistribution.
        (folder/'a.md').write_text('X');(folder/'b.md').write_text('Yb.mdZ')
        with self.assertRaisesRegex(ValueError,'enable again'):
            extensions.enabled(journal,local,'knowledge-source')

    def test_preexisting_output_cannot_be_reported_as_new(self):
        target=self.root/'previous.wav';target.write_bytes(b'owner artifact')
        profile={'executable':'python','argv':['-c','pass','{output}'],'outputs':['output']}
        with patch.object(external.subprocess,'Popen') as runner:
            result,_=external.execute('probe',profile,{'output':str(target)},self.root,self.root/'local',{})
        self.assertEqual(result['status'],'error');runner.assert_not_called()
        self.assertEqual(target.read_bytes(),b'owner artifact')

    def test_new_output_is_from_attempt_and_published_without_overwrite(self):
        profile={'executable':'python','argv':['-c','from pathlib import Path;import sys;Path(sys.argv[1]).write_text("new")','{output}'],'outputs':['output']}
        target=self.root/'fresh.txt'
        result,folder=external.execute('probe',profile,{'output':str(target)},self.root,self.root/'local',{})
        self.assertEqual(result['status'],'ok')
        self.assertTrue(Path(result['artifacts'][0]['path']).is_relative_to(folder/'artifacts'))
        self.assertEqual(target.read_text(),'new')

    def test_suffix_output_binding_uses_attempt_folder(self):
        profile={'executable':'python','argv':['-c','from pathlib import Path;import sys;Path(sys.argv[1]+".json").write_text("result")','{prefix}'],'outputs':['output'],'outputBindings':{'output':{'parameter':'prefix','suffix':'.json'}}}
        result,_=external.execute('probe',profile,{'prefix':str(self.root/'transcript'),'output':str(self.root/'transcript.json')},self.root,self.root/'local',{})
        self.assertEqual(result['status'],'ok')

if __name__=='__main__': unittest.main()

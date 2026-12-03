"""Independent semantic, snapshot and recovery regressions on synthetic state only."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS), str(TOOLS.parents[1] / 'deploy/tools')]
import catalog
import ledger
import media
import retrieval_eval
import schema
import search_engine as search
import semantic_tags as tags


class MeaningTests(unittest.TestCase):
    def index(self, senses, rows):
        con = sqlite3.connect(':memory:')
        self.addCleanup(con.close)
        con.execute('CREATE TABLE pages(path,line,head,body)')
        con.executemany('INSERT INTO pages VALUES(?,?,?,?)', [(path,1,'Neutral',body) for path,body,_ in rows])
        dictionary = tags.TagDictionary(senses)
        search.install(con, [(i+1,'section',0,'',json.dumps(markers)) for i,(_,_,markers) in enumerate(rows)], {}, dictionary)
        con.commit()
        return con, dictionary

    def test_distinct_punctuation_ids_and_embedded_identifier(self):
        con, _ = self.index([tags.Sense('api-v1','First API',category='audit'), tags.Sense('api.v1','Second API',category='audit')],
                            [('one.md','Neutral first record.',['api-v1']), ('two.md','Neutral second record.',['api.v1'])])
        for query, wanted in [('api-v1','one.md'), ('api.v1','two.md'), ('target api.v1','two.md')]:
            for exhaustive in (False, True):
                self.assertEqual([r[0] for r in search.candidates(con,search.query_terms(query),exhaustive=exhaustive)], [wanted])
        self.assertFalse(search.candidates(con, search.query_terms('api-v1-extra')))

    def test_overlaps_boundaries_and_ordinary_line_wrapping(self):
        senses = [tags.Sense('database-backup','Backup',category='audit',aliases=(('en','database backup'),)),
                  tags.Sense('backup-policy','Policy',category='audit',aliases=(('en','backup policy'),))]
        con, dictionary = self.index(senses, [('one.md','A database backup policy.',[]),
                                             ('two.md','database\nbackup',[]), ('three.md','database.\n\nBackup.',[])])
        self.assertEqual({r[0] for r in search.candidates(con,search.query_terms('backup policy'))}, {'one.md'})
        self.assertEqual({r[0] for r in search.candidates(con,search.query_terms('database backup'))}, {'one.md','two.md'})
        aliases = search.patterns(dictionary)
        for text in ('database. backup', 'database\n\nbackup', 'database; backup'):
            self.assertNotIn('@sense:database-backup', search.concepts(text,aliases))
            self.assertFalse(any('@sense:database-backup' in expansion for _,_,expansion in search.groups(search.query_terms(text),dictionary)))

    def test_exact_ids_keep_short_opaque_and_unicode_identity(self):
        ids=['c++','c#','c','++','отчёт-v1','отчет-v1','é-tag']
        con,_=self.index([tags.Sense(tag,'Distinct meaning',category='audit') for tag in ids],
                         [(f'unit-{i}.md','Neutral record.',[tag]) for i,tag in enumerate(ids)])
        for i,tag in enumerate(ids):
            for exhaustive in (False,True):
                self.assertEqual([r[0] for r in search.candidates(con,search.query_terms(tag),exhaustive=exhaustive)],[f'unit-{i}.md'])
        self.assertEqual(search.candidates(con,search.query_terms('e\u0301-tag'))[0][0],'unit-6.md')

    def test_punctuated_alias_never_infers_another_language(self):
        con,dictionary=self.index([tags.Sense('cpp','C++ language',category='audit',aliases=(('en','C++'),))],
                                  [('one.md','Uses C#.',[]),('two.md','Uses C++.',[])])
        self.assertEqual([r[0] for r in search.candidates(con,search.query_terms('cpp'))],['two.md'])
        self.assertEqual([r[0] for r in search.candidates(con,search.query_terms('C++'))],['two.md'])
        self.assertNotIn('@sense:cpp',search.concepts('Uses C#.',search.patterns(dictionary)))

    def test_nested_and_overlapping_punctuated_aliases_are_independent(self):
        senses=[tags.Sense('cpp','Language',category='audit',aliases=(('en','C++'),)),
                tags.Sense('compiler','Compiler',category='audit',aliases=(('en','C++ compiler'),)),
                tags.Sense('policy','Policy',category='audit',aliases=(('en','compiler policy++'),))]
        con,dictionary=self.index(senses,[('one.md','C++ compiler policy++',[])])
        actual=search.concepts('C++ compiler policy++',search.patterns(dictionary))
        self.assertEqual(actual,{'@sense:cpp','@sense:compiler','@sense:policy'})
        for tag in ('cpp','compiler','policy'):
            self.assertTrue(search.candidates(con,search.query_terms(tag)))

    def test_independent_relevance_gate(self):
        result = retrieval_eval.semantic_evaluation()
        self.assertTrue(result['qualityGate'], result)
        self.assertEqual(result['measurements']['conceptAssignmentErrors'], 0)
        self.assertEqual(result['measurements']['precisionAt5'], 1)

    def test_short_canonical_ids_do_not_leak_from_longer_identifiers(self):
        senses = [tags.Sense(tag, 'Distinct meaning', category='audit') for tag in ('c', 'c++', 'c#')]
        senses.append(tags.Sense('compiler', 'Compiler', category='audit', aliases=(('en', 'C++ compiler'),)))
        con, dictionary = self.index(senses, [('one.md', 'Uses c.', []), ('two.md', 'Uses c++.', []),
                                             ('three.md', 'Uses c#.', []), ('four.md', 'C++ compiler', [])])
        aliases = search.patterns(dictionary)
        for tag in ('c', 'c++', 'c#'):
            self.assertEqual(search.concepts('Uses ' + tag + '.', aliases), {'@sense:' + tag})
        self.assertEqual(search.concepts('C++ compiler', aliases), {'@sense:c++', '@sense:compiler'})
        self.assertEqual(search.identifier_concepts('tools/c++.py', aliases), {'@sense:c++'})
        self.assertEqual(search.identifier_concepts('c++.py', aliases), {'@sense:c++'})
        for query, wanted in [('c', {'one.md'}), ('c++', {'two.md', 'four.md'}), ('c#', {'three.md'})]:
            for exhaustive in (False, True):
                self.assertEqual({r[0] for r in search.candidates(con, search.query_terms(query), exhaustive=exhaustive)}, wanted)

    def test_compact_ranking_and_selected_body_hydration(self):
        rows = [(f'unit-{i:03}.md', 'quasar ' + 'payload '*1000, []) for i in range(80)]
        # Different units at the same source line must retain their own body identity.
        rows += [('same.md','quasar first body',[]), ('same.md','quasar second body',[])]
        con,_ = self.index([],rows)
        full = search.candidates(con, search.query_terms('quasar'))
        trace=[]; con.set_trace_callback(trace.append)
        compact = search.candidates(con, search.query_terms('quasar'),hydrate=False)
        self.assertEqual([r[:3] for r in compact], [r[:3] for r in full])
        self.assertEqual(len(compact), 82)
        self.assertTrue(all(r[3:] == ('','') for r in compact))
        self.assertFalse(any('SELECT rowid,body' in sql or 'p.body' in sql for sql in trace))
        limited = search.candidates(con, search.query_terms('quasar'),body_limit=12)
        self.assertEqual([r[:3] for r in limited], [r[:3] for r in full])
        self.assertEqual(sum(bool(r[3]) for r in limited), 12)
        self.assertEqual({r[3] for r in full if r[0]=='same.md'}, {'quasar first body','quasar second body'})
        filtered = search.candidates(con, search.query_terms('quasar'),body_limit=2,body_filter=lambda path:path=='same.md')
        self.assertEqual({r[3] for r in filtered if r[3]}, {'quasar first body','quasar second body'})

    def test_delayed_body_hydration_uses_same_wal_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/'search.db'
            with closing(sqlite3.connect(db)) as con:
                con.execute('PRAGMA journal_mode=WAL')
                con.execute('CREATE TABLE pages(path,line,head,body)')
                con.execute("INSERT INTO pages VALUES('one.md',1,'Neutral','quasar old body')")
                search.install(con,[(1,'section',0,'','[]')],{},tags.TagDictionary([]));con.commit()
                changed=False
                def mutation(sql):
                    nonlocal changed
                    if 'SELECT rowid,body' in sql and not changed:
                        changed=True
                        with closing(sqlite3.connect(db)) as writer:
                            writer.execute("UPDATE pages SET body='quasar new body'");writer.commit()
                con.set_trace_callback(mutation)
                result=search.candidates(con,search.query_terms('quasar'),body_limit=1)
                con.set_trace_callback(None)
                self.assertTrue(changed)
                self.assertEqual(result[0][3],'quasar old body')
                self.assertEqual(con.execute('SELECT body FROM pages').fetchone()[0],'quasar new body')


class OverlayTests(unittest.TestCase):
    def test_project_overlay_preserves_definition_and_snapshot_and_tracks_bytes(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'aliases.json'
            path.write_text(json.dumps({'version':1,'aliases':[{'sense_id':'castle','aliases':{'en':['local citadel']}}]}))
            original=tags.load_dictionary()
            extended=tags.load_dictionary(overlays=[path])
            self.assertEqual(extended.resolve('local citadel').canonical_id,'castle')
            self.assertEqual(extended.senses['castle'].definition,original.senses['castle'].definition)
            self.assertEqual(extended.senses['castle'].broader,original.senses['castle'].broader)
            self.assertNotEqual(extended.fingerprint,original.fingerprint)
            snapshot=tags.TagDictionary.from_dict(extended.to_dict())
            path.unlink()
            self.assertEqual(snapshot.resolve('local citadel').canonical_id,'castle')
            with self.assertRaises(FileNotFoundError): tags.load_dictionary(overlays=[path])

    def test_overlay_ambiguity_is_explicit_and_unknown_or_definition_changes_fail(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'aliases.json'
            path.write_text(json.dumps({'version':1,'aliases':[
                {'sense_id':'castle','aliases':{'en':['local token']}},
                {'sense_id':'door-lock','aliases':{'en':['local token']}}]}))
            extended=tags.load_dictionary(overlays=[path])
            self.assertEqual(extended.resolve('local token').status,'ambiguous')
            for row in ({'sense_id':'unknown-id','aliases':{'en':['x']}},
                        {'sense_id':'castle','aliases':{'en':['x']},'definition':'Changed'},
                        {'sense_id':'castle','aliases':{'en':['door-lock']}}):
                path.write_text(json.dumps({'version':1,'aliases':[row]}))
                with self.assertRaises(ValueError): tags.load_dictionary(overlays=[path])


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);repo=root/'wt-fixture';own=repo/'projects/own'
        self.p=SimpleNamespace(root=root,repo=repo,project_id='own',repo_project=own,local=root/'local',
            index_data=root/'local/index',db=root/'local/index/index.db',tools=own/'tools',index=own/'index',
            knowledge=own/'knowledge',history=own/'history',chats=own/'chats',admin=repo/'infrastructure/admin',
            deploy=repo/'infrastructure/deploy',admin_tools=repo/'infrastructure/admin/tools',
            deploy_tools=repo/'infrastructure/deploy/tools',admin_knowledge=repo/'infrastructure/admin/knowledge',
            deploy_knowledge=repo/'infrastructure/deploy/knowledge')
        for module in (catalog,ledger):
            handle=patch.object(module,'P',self.p);handle.start();self.addCleanup(handle.stop)
        for key,value in [('TOOLS',self.p.tools),('DB',self.p.db)]:
            handle=patch.object(catalog,key,value);handle.start();self.addCleanup(handle.stop)
        self.write('AI.md','# Entry\nPreserve data.\n')
        self.write('projects/own/AI.md','# Project\nPreserve the journal.\n')
        self.write('projects/own/knowledge/recovery.md','# Recovery\nTags: backup\n\nBackup verification.\n')
        self.write('projects/own/knowledge/second.md','# Secondary\nTags: backup\n\nBackup plan.\n')
        self.rebuild()

    def write(self,name,text):
        path=self.p.repo/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8');return path

    def rebuild(self):
        with patch.object(sys,'argv',['catalog.py']),redirect_stdout(io.StringIO()):self.assertEqual(catalog.main(),0)

    def repair_subprocess(self,*args,**kwargs):
        self.rebuild();return SimpleNamespace(returncode=0,stderr='')

    def test_main_catalogue_repair_preserves_authored_and_unknown_extension_records(self):
        with closing(sqlite3.connect(self.p.db)) as con:
            con.execute("INSERT INTO decisions(id,text,status) VALUES(1,'Keep all backups','accepted')")
            con.execute("INSERT INTO messages(id,body) VALUES(1,'Pending correspondence')")
            con.execute('CREATE TABLE subject_state(value TEXT)')
            con.execute("INSERT INTO subject_state VALUES('Preserve extension state')")
            con.execute('DELETE FROM docs');con.execute('DELETE FROM tags');con.commit()
            self.assertFalse(catalog.catalog_is_current())
            with patch.object(ledger.subprocess,'run',side_effect=self.repair_subprocess) as run:
                ledger.fresh_catalog();self.assertEqual(run.call_count,1)
            self.assertTrue(catalog.catalog_is_current())
            self.assertEqual(con.execute('SELECT text FROM decisions').fetchone()[0],'Keep all backups')
            self.assertEqual(con.execute('SELECT body FROM messages').fetchone()[0],'Pending correspondence')
            self.assertEqual(con.execute('SELECT value FROM subject_state').fetchone()[0],'Preserve extension state')
            self.assertGreater(con.execute('SELECT COUNT(*) FROM tags').fetchone()[0],0)

    def test_interrupted_cross_database_build_is_withheld_and_repaired(self):
        self.write('projects/own/knowledge/second.md','# Changed\nTags: backup\n\nNew backup plan.\n')
        with patch.object(catalog,'store_catalog',side_effect=OSError('interrupted release')):
            with self.assertRaises(OSError):self.rebuild()
        self.assertTrue(catalog.search_is_current(self.p.index_data/'search.db'))
        self.assertFalse(catalog.catalog_is_current())
        with patch.object(ledger.subprocess,'run',side_effect=self.repair_subprocess):ledger.fresh_catalog()
        self.assertTrue(catalog.catalog_is_current())

    def test_posting_loss_is_detected_and_deep_check_detects_same_count_replacement(self):
        db=self.p.index_data/'search.db'
        with closing(sqlite3.connect(db)) as con:
            rid=con.execute("SELECT rowid FROM pages WHERE path LIKE '%/recovery.md'").fetchone()[0]
            con.execute('DELETE FROM retrieval_postings WHERE id=?',(rid,));con.commit()
        self.assertFalse(catalog.search_is_current(db))
        self.rebuild()
        with closing(sqlite3.connect(db)) as con:
            term,rid=con.execute('SELECT term,id FROM retrieval_postings LIMIT 1').fetchone()
            con.execute('UPDATE retrieval_postings SET term=? WHERE term=? AND id=?',('injected-unrelated-term',term,rid));con.commit()
        self.assertTrue(catalog.catalog_is_current())
        self.assertFalse(catalog.catalog_is_current(deep=True))
        result=catalog.check_catalog(deep=True)
        self.assertEqual(result['status'],'invalid');self.assertTrue(result['errors'])
        with patch.object(sys,'argv',['catalog.py','--check','--deep','--repair']),redirect_stdout(io.StringIO()) as output:
            self.assertEqual(catalog.main(),0)
        self.assertTrue(json.loads(output.getvalue())['repaired'])

    def test_scoped_traversal_prunes_foreign_and_disabled_trees_before_enumeration(self):
        self.write('projects/foreign/knowledge/private.md','# Foreign\nMust never be visited.\n')
        self.write('projects/own/extensions/disabled/source.md','# Disabled\nExcluded.\n')
        self.write('infrastructure/admin/tools/tests/hidden.md','# Test fixture\nExcluded.\n')
        self.write('projects/own/knowledge/nested/allowed.md','# Allowed\nIncluded.\n')
        visited=[];original=os.scandir
        def scan(path):visited.append(Path(path));return original(path)
        with patch.object(catalog.os,'scandir',side_effect=scan):contents,_=catalog.search_inputs([],{})
        self.assertIn(self.p.repo/'projects/own/knowledge/nested/allowed.md',contents)
        self.assertFalse(any('foreign' in p.parts or 'disabled' in p.parts or 'tests' in p.parts for p in visited))

    def test_project_alias_overlay_is_scoped_and_invalidates_inventory(self):
        before=catalog.tag_dictionary().fingerprint
        self.write('projects/own/knowledge/tag-aliases.json',json.dumps({'version':1,'aliases':[{'sense_id':'castle','aliases':{'en':['local citadel']}}]}))
        self.assertFalse(catalog.catalog_is_current())
        self.assertEqual(catalog.tag_dictionary().resolve('local citadel').canonical_id,'castle')
        self.assertNotEqual(before,catalog.tag_dictionary().fingerprint)
        self.write('projects/foreign/knowledge/tag-aliases.json','invalid foreign JSON')
        self.rebuild();self.assertTrue(catalog.catalog_is_current())

    def test_active_payload_canonical_paths_map_back_to_logical_checkout(self):
        source=self.write('projects/own/extensions/extra/source.md', '# Enabled\nPinned knowledge.\n')
        alias=self.p.root/'logical-checkout'
        try: alias.symlink_to(self.p.repo, target_is_directory=True)
        except OSError:
            result=subprocess.run(['cmd','/c','mklink','/J',str(alias),str(self.p.repo)],capture_output=True)
            if result.returncode:self.skipTest('directory links unavailable')
            self.addCleanup(alias.rmdir)
        else:self.addCleanup(alias.unlink)
        knowledge={'source':{'path':source.resolve(),'content':source.read_bytes()}}
        with patch.object(self.p,'repo',alias):
            contents,inventory=catalog.search_inputs([],knowledge)
        name='projects/own/extensions/extra/source.md'
        self.assertEqual(contents[alias/name],source.read_bytes())
        self.assertIn(name,inventory)
        self.assertTrue(all(path.is_relative_to(alias) for path in contents))

    def test_resolver_rejects_escaping_overlay_before_reading(self):
        outside=self.p.root/'outside';outside.mkdir()
        raw=json.dumps({'version':1,'aliases':[{'sense_id':'castle','aliases':{'en':['out-of-scope citadel']}}]})
        (outside/'tag-aliases.json').write_text(raw)
        link=self.p.knowledge/'tag-aliases.json'
        link.unlink(missing_ok=True)
        try:link.symlink_to(outside/'tag-aliases.json')
        except OSError:
            # Windows junctions are directory links and require no symlink privilege.
            link=self.p.knowledge/'escape';target=outside
            result=subprocess.run(['cmd','/c','mklink','/J',str(link),str(target)],capture_output=True)
            if result.returncode:self.skipTest('symlinks/junctions unavailable')
            overlay=link/'tag-aliases.json'
        else:overlay=link
        original=Path.read_bytes
        def guarded(path):
            if path==overlay:raise AssertionError('escaping payload was read')
            return original(path)
        # Redirect only this project's selected overlay path for the junction fallback.
        if overlay != self.p.knowledge/'tag-aliases.json':
            old=self.p.knowledge
            # Replace its contents with a junction after removing only synthetic fixture files.
            for child in old.iterdir():
                if child.name=='escape':continue
                if child.is_file():child.unlink()
            link.rmdir();old.rmdir()
            result=subprocess.run(['cmd','/c','mklink','/J',str(old),str(outside)],capture_output=True)
            self.assertEqual(result.returncode,0)
            overlay=old/'tag-aliases.json'
        with patch.object(Path,'read_bytes',guarded):
            with self.assertRaises((ValueError,RuntimeError)):catalog.tag_dictionary()


class MediaRecoveryTests(unittest.TestCase):
    def test_legacy_orphan_attempt_and_failed_running_write_can_retry_without_reuse(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);jobs=media.Jobs(root/'local',root)
            job=jobs.create({'kind':'speech-info'});folder=jobs.folder(job['id'])
            old=folder/'attempt-1';old.mkdir();(old/'evidence.txt').write_text('Keep this evidence')
            original=jobs.store
            def fail_running(state):
                if state['status']=='running':raise OSError('interrupted running write')
                original(state)
            with patch.object(jobs,'store',side_effect=fail_running),patch.object(media.external,'execute') as execute:
                with self.assertRaises(OSError):jobs.run(job['id'])
                execute.assert_not_called()
            self.assertEqual(jobs.load(job['id'])['status'],'preparing')
            def external_result(*args,**kwargs):
                attempt=folder/'attempt-3';artifact=attempt/'engines.json';artifact.write_text('{}')
                return {'status':'ok','artifacts':[{'path':str(artifact)}]},attempt
            with patch.object(media.external,'execute',side_effect=external_result):result=jobs.run(job['id'])
            self.assertEqual(result['status'],'ok');self.assertEqual(result['attempts'],3)
            self.assertEqual((old/'evidence.txt').read_text(),'Keep this evidence')

    def test_failed_reservation_write_does_not_create_attempt_or_execute(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);jobs=media.Jobs(root/'local',root);job=jobs.create({'kind':'speech-info'})
            with patch.object(jobs,'store',side_effect=OSError('reservation failed')),patch.object(media.external,'execute') as execute:
                with self.assertRaises(OSError):jobs.run(job['id'])
                execute.assert_not_called()
            self.assertFalse((jobs.folder(job['id'])/'attempt-1').exists())
            self.assertEqual(jobs.load(job['id'])['attempts'],0)


if __name__=='__main__':unittest.main()

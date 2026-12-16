"""Retrieval contracts on synthetic sources; no live journal access."""
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

# Escaped Russian fixtures preserve bilingual and legacy-parser test coverage.
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import context_packet
import extensions
import ledger
import schema
import search_engine


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.repo = self.home/'wt-example'
        self.repo.mkdir()
        j=self.repo/'projects/own'
        self.p=SimpleNamespace(repo=self.repo,project_id='own',repo_project=j,local=self.home/'local',index_data=self.home/'local/index',
            tools=j/'tools',index=j/'index',knowledge=j/'knowledge',history=j/'history',chats=j/'chats',
            admin=self.repo/'infrastructure/admin',deploy=self.repo/'infrastructure/deploy',
            admin_tools=self.repo/'infrastructure/admin/tools',deploy_tools=self.repo/'infrastructure/deploy/tools',
            admin_knowledge=self.repo/'infrastructure/admin/knowledge',deploy_knowledge=self.repo/'infrastructure/deploy/knowledge')
        self.write('AI.md','# Entry\nPreserve data.\n')
        self.write('projects/own/AI.md','# Own project\nStay inside the journal.\n')
        self.db=self.p.index_data/'search.db'

    def write(self, path, text):
        p=self.repo/path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text,encoding='utf-8')
        return p

    def build(self):
        with patch.object(catalog,'P',self.p),patch.object(catalog,'TOOLS',self.p.tools):
            return catalog.build_search(list(catalog.scan_dirs()))

    def current(self):
        with patch.object(catalog,'P',self.p),patch.object(catalog,'TOOLS',self.p.tools):
            return catalog.search_is_current(self.db)

    def hits(self,q):
        return ledger.search_rows(self.db,search_engine.query_terms(q))

    def test_russian_inflection_and_english_alias(self):
        self.write('projects/own/knowledge/storage.md','# Storage\n\u041f\u0443\u0442\u044c \u043a \u0431\u0430\u0437\u0435. \u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f.\n')
        self.build()
        for query in ('\u043f\u0443\u0442\u0438','\u0431\u0430\u0437\u0430','backup','database','path'):
            self.assertTrue(any('storage.md' in r[0] for r in self.hits(query)),query)

    def test_exact_symbol_and_cli_found_without_import_or_execution(self):
        self.write('infrastructure/admin/tools/example.py','raise RuntimeError("MUST NOT EXECUTE")\n\ndef assert_restored(con):\n    """Verify restored records."""\n    return con\n\nparser.add_argument("--snapshot", help="Verified backup")\n')
        self.build()
        for query in ('assert_restored','--snapshot'):
            self.assertTrue(any('example.py' in r[0] for r in self.hits(query)))
        self.assertIn('symbol assert_restored',self.hits('assert_restored')[0][2])

    def test_all_terms_ranked_before_candidate_limit(self):
        self.write('projects/own/knowledge/noise.md','\n'.join('# Row %d\n%s\n' % (i,'atom' if i<300 else 'restore') for i in range(600))+'\n# Combined\natom restore '+'noise '*10000)
        self.build()
        self.assertIn('Combined',self.hits('atom restore')[0][2])
        self.assertEqual(len(self.hits('atom restore')),601)

    def test_same_semantics_without_fts(self):
        self.write('projects/own/knowledge/storage.md','# Storage\n\u041f\u0443\u0442\u044c \u043a \u0431\u0430\u0437\u0435. \u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f.\n')
        self.build()
        queries=['backup','\u0431\u0430\u0437\u0430','\u043f\u0443\u0442\u0438','\u0442\u0435\u0441\u0442']
        before=[self.hits(q) for q in queries]
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            c.execute('CREATE TABLE replacement(path,line,head,body)')
            c.execute('INSERT INTO replacement SELECT path,line,head,body FROM pages')
            c.execute('DROP TABLE pages')
            c.execute('ALTER TABLE replacement RENAME TO pages')
            c.commit()
        self.assertEqual(before,[self.hits(q) for q in queries])

    def test_direct_dolt_search_and_catalog_do_not_open_sqlite(self):
        self.write('projects/own/knowledge/storage.md', '# Storage\nTags: database\nDatabase backup.\n')
        self.write('infrastructure/admin/tools/example.py', 'def restore_backup():\n    """Verified backup."""\n')
        self.write('projects/foreign/knowledge/foreign.md', '# Foreign\nDatabase backup.\n')
        self.build()
        queries = ['backup', 'restore_backp', 'database', 'quasar']
        indexed = [self.hits(query) for query in queries]
        self.db.unlink()
        self.write('projects/own/index/db-storage.json',
                   '{"version":1,"backend":"dolt","workingStore":"dolt"}')
        with patch.object(catalog, 'P', self.p), patch.object(catalog, 'TOOLS', self.p.tools), \
             patch.object(sqlite3, 'connect', side_effect=AssertionError('direct catalogue opened SQLite')), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertTrue(catalog.uses_direct_catalog())
            catalog.build_catalog()
            self.assertEqual(catalog.check_catalog(deep=True)['status'], 'ok')
            catalog.query_catalog('find', ['database'])
            self.assertIn('storage.md', output.getvalue())
            self.assertEqual(indexed, [catalog.search_direct(search_engine.query_terms(query))[1] for query in queries])
            snapshots, hits = catalog.search_direct(search_engine.query_terms('database'), hydrate=False)
            self.assertNotIn('projects/foreign/knowledge/foreign.md', snapshots)
            self.assertTrue(hits)
            self.assertFalse(any(row[3] for row in hits))
        self.assertFalse(self.db.exists())
        self.assertFalse((self.p.index_data/'index.db').exists())

    def test_direct_context_reads_fresh_files_without_a_search_database(self):
        source = 'projects/own/knowledge/storage.md'
        self.write(source, '# Backup\nKeep the verified backup.\n')
        author_db = Mock()
        author_db.execute.return_value.fetchall.return_value = []
        with patch.object(catalog, 'P', self.p), patch.object(catalog, 'TOOLS', self.p.tools), \
             patch.object(sqlite3, 'connect', side_effect=AssertionError('direct context opened SQLite')):
            result = context_packet.build(self.repo, 'own', author_db, self.db, 'backup', direct_search=True)
        self.assertTrue(result['complete'])
        item = next(row for row in result['context'] if row['path'] == source)
        self.assertIn('Keep the verified backup.', item['body'])
        self.assertFalse(self.db.exists())

    def test_freshness_detects_delete_and_backdated_edit(self):
        import os
        path=self.write('projects/own/knowledge/a.md','# Quasar\nquasar record\n')
        self.build()
        self.assertTrue(self.current())
        path.write_text('# Changed\nchanged record\n')
        os.utime(path,(1,1))
        self.assertFalse(self.current())
        self.build()
        path.unlink()
        self.assertFalse(self.current())
        self.build()
        self.assertFalse(self.hits('quasar'))

    def test_activation_and_disable_change_inventory(self):
        f=self.write('projects/own/extensions/extra/source.md','# Xenolith\nxenolith content\n')
        self.write('projects/own/extensions/extra/extension.json',json.dumps({'version':1,'id':'extra','kind':'knowledge-source','files':['source.md']}))
        self.build()
        self.assertFalse(self.hits('xenolith'))
        _,_,digest=extensions.load(self.p.repo_project,'extra')
        state=self.p.local/'extensions.json'
        state.parent.mkdir(parents=True,exist_ok=True)
        state.write_text(json.dumps({'version':1,'enabled':{'extra':digest}}))
        self.assertFalse(self.current())
        self.build()
        self.assertTrue(self.hits('xenolith'))
        state.write_text('{"version":1,"enabled":{}}')
        self.assertFalse(self.current())
        self.build()
        self.assertFalse(self.hits('xenolith'))

    def test_common_profile_and_skill_are_discoverable(self):
        self.write('infrastructure/admin/tools/external-profiles.json',json.dumps({'version':1,'profiles':{'audio-probe':{'summary':'Read audio metadata','executable':'ffprobe','argv':[]}}}))
        self.write('infrastructure/adapters/codex/skills/example/SKILL.md','# Skill\nLocate xenolith records.\n')
        self.build()
        self.assertTrue(any('external profile audio-probe'==r[2] for r in self.hits('audio-probe')))
        self.assertTrue(any('SKILL.md' in r[0] for r in self.hits('xenolith')))

    def test_foreign_journal_and_inactive_extension_never_read(self):
        self.write('projects/other/knowledge/secret.md','# Secret\nforeignword\n')
        self.write('projects/own/extensions/off/secret.md','# Secret\noffword\n')
        original=Path.read_bytes
        def guarded(p):
            if '/projects/other/' in p.as_posix() or '/extensions/off/' in p.as_posix():
                raise AssertionError('unauthorized content read')
            return original(p)
        with patch.object(Path,'read_bytes',guarded): self.build()
        self.assertFalse(self.hits('foreignword'))
        self.assertFalse(self.hits('offword'))

    def test_fuzzy_identifier_fallback(self):
        self.write('infrastructure/admin/tools/rare.py','def assert_restored(con):\n    return con\n')
        self.build()
        self.assertTrue(any('typo candidate' in r[2] for r in self.hits('assert_restord')))
        self.assertFalse(self.hits('completely_unrelated'))

    def test_stale_rebuild_failure_is_not_silent(self):
        with patch.object(ledger, 'P', self.p), patch.object(catalog, 'P', self.p), \
             patch.object(catalog, 'TOOLS', self.p.tools), \
             patch.object(catalog, 'search_is_current', return_value=False), \
             patch.object(ledger.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stderr='failure')):
            with self.assertRaisesRegex(RuntimeError, 'stale search results withheld'):
                ledger.fresh_catalog()

    def packet(self,**kw):
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            return context_packet.build(self.repo,'own',con,self.db,'backup',**kw)

    def test_required_maps_not_duplicated_in_optional_context(self):
        self.write('AI.md','# Entry\nbackup rules\n')
        self.build()
        result=self.packet()
        required={x['path'] for x in result['required']['maps']}
        self.assertFalse(required & {x['path'] for x in result['context']})
        self.assertTrue(result['complete'])
        self.assertLessEqual(len(context_packet.render(result)),12000)

    def test_optional_excerpt_saves_characters_and_preserves_negation(self):
        content='# Backups\n\n'+('Unrelated introduction. '*100)+'\n\nNever delete the old backup before verifying its replacement.\n\nKeep its checksum.\n\n'+('Unrelated appendix. '*100)
        self.write('projects/own/knowledge/storage.md',content)
        self.build()
        result=self.packet(excerpt_chars=2800,max_chars=20000)
        full=self.packet(full_sections=True,max_chars=20000)
        self.assertLess(len(context_packet.render(result)),len(context_packet.render(full)))
        body=result['context'][0]['body']
        self.assertIn('Never delete',body)
        self.assertTrue(result['context'][0]['partial'])
        for a,b in result['context'][0]['spans']:
            self.assertIn('\n'.join(content.splitlines()[a-1:b]),body)

    def test_fences_and_tables_are_not_cut_to_fit(self):
        text='```python\nbackup = 1\n'+'# evidence\n'*100+'```\n'
        body,spans,partial=search_engine.excerpt(text,'backup',300)
        self.assertEqual(body,'')
        self.assertTrue(partial)
        table='| key | value |\n|---|---|\n'+'| backup | evidence |\n'*50
        self.assertEqual(search_engine.excerpt(table,'backup',300)[0],'')

    def test_symbol_context_is_exact_source(self):
        text='"""Metadata."""\n\ndef assert_restored(con):\n    """Verify backup."""\n    return con\n'
        self.write('infrastructure/admin/tools/symbol.py',text)
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            result=context_packet.build(self.repo,'own',con,self.db,'assert_restored')
        item=next(i for i in result['context'] if i['title']=='symbol assert_restored')
        self.assertEqual(item['body'],'\n'.join(text.splitlines()[2:5]))
        self.assertEqual(item['spans'],[[3,5]])

    def test_english_tag_prefix(self):
        self.assertEqual(catalog.explicit_tags(['Tags: архитектура, инструменты']),['архитектура','инструменты'])

    def test_legacy_tag_prefix(self):
        self.assertEqual(catalog.explicit_tags(['\u0422\u0435\u0433\u0438: \u0430\u0440\u0445\u0438\u0442\u0435\u043a\u0442\u0443\u0440\u0430']),['архитектура'])

    def test_tilde_and_long_backtick_fences_preserve_warning(self):
        for fence, inner in [('~~~', '# fake header'), ('````', '```')]:
            content='# Rules\n'+fence+'python\nbackup = True\n'+inner+'\nkeep = 1\n'+fence+'\nNever execute this example.\n'
            self.write('projects/own/knowledge/fence.md',content)
            self.build()
            packet=self.packet()
            item=next(i for i in packet['context'] if i['path'].endswith('fence.md'))
            self.assertIn('Never execute',item['body'])
            self.assertIn('keep = 1',item['body'])
            self.assertFalse(item['partial'])

    def test_markdown_preamble_spans_are_literal(self):
        text='backup evidence\nNever remove the source.\n'
        self.write('projects/own/knowledge/preamble.md',text)
        self.build()
        item=next(i for i in self.packet()['context'] if i['path'].endswith('preamble.md'))
        self.assertEqual(item['spans'],[[1,2]])
        self.assertEqual(item['body'],'\n'.join(text.splitlines()))

    def test_short_and_stopword_cli_identifiers(self):
        self.write('infrastructure/admin/tools/flags.py','parser.add_argument("--to")\nparser.add_argument("-o")\n')
        self.build()
        for q in ('--to','-o'):
            self.assertTrue(any('cli '+q==h[2] for h in self.hits(q)),q)

    def activate(self,kind,text):
        self.write('projects/own/extensions/extra/config.json',text)
        self.write('projects/own/extensions/extra/extension.json',json.dumps({'version':1,'id':'extra','kind':kind,'files':['config.json']}))
        _,_,digest=extensions.load(self.p.repo_project,'extra')
        state=self.p.local/'extensions.json'
        state.parent.mkdir(parents=True,exist_ok=True)
        state.write_text(json.dumps({'version':1,'enabled':{'extra':digest}}))
        return state

    def test_dataset_is_not_an_external_profile(self):
        self.activate('data-set',json.dumps({'profiles':{'sql':'select 1','key':['id']}}))
        self.build()
        self.assertFalse(any('external profile sql'==h[2] for h in self.hits('sql')))

    def test_profile_context_derived_from_hashed_source_not_index_body(self):
        self.write('infrastructure/admin/tools/external-profiles.json',json.dumps({'version':1,'profiles':{'backup-probe':{'summary':'Verify backup','executable':'ffprobe','argv':[]}}}))
        self.build()
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            c.execute("UPDATE pages SET body='backup forged metadata' WHERE head='external profile backup-probe'")
            c.commit()
        item=next(i for i in self.packet()['context'] if i['title']=='external profile backup-probe')
        self.assertIn('ffprobe',item['body'])
        self.assertNotIn('forged',item['body'])

    def test_extension_disabled_or_descriptor_changed_during_pack(self):
        self.write('projects/own/extensions/extra/source.md','# Backup\nbackup source must remain private when disabled\n')
        descriptor=self.write('projects/own/extensions/extra/extension.json',json.dumps({'version':1,'id':'extra','kind':'knowledge-source','files':['source.md']}))
        _,_,digest=extensions.load(self.p.repo_project,'extra')
        state=self.p.local/'extensions.json'
        state.parent.mkdir(parents=True,exist_ok=True)
        state.write_text(json.dumps({'version':1,'enabled':{'extra':digest}}))
        self.build()
        original=ledger.search_snapshot
        for mutation in ('disable','descriptor'):
            state.write_text(json.dumps({'version':1,'enabled':{'extra':digest}}))
            descriptor.write_text(json.dumps({'version':1,'id':'extra','kind':'knowledge-source','files':['source.md']}))
            def change(*args, **kwargs):
                result=original(*args, **kwargs)
                if mutation=='disable': state.write_text('{"version":1,"enabled":{}}')
                else: descriptor.write_text(descriptor.read_text()+' ')
                return result
            with patch.object(ledger,'search_snapshot',side_effect=change): packet=self.packet()
            self.assertFalse(any('/extensions/' in i['path'] for i in packet['context']))
            self.assertTrue(any(i.get('reason')=='extension_activation_changed' for i in packet['references']))


    def test_oversized_code_node_is_referenced_without_partial_python(self):
        self.write('infrastructure/admin/tools/large.py','def assert_restored(con):\n    """backup evidence"""\n'+'    con += 1\n'*400)
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            packet=context_packet.build(self.repo,'own',con,self.db,'assert_restored',excerpt_chars=300)
        self.assertFalse(any(i['title']=='symbol assert_restored' for i in packet['context']))
        self.assertTrue(any(i['title']=='symbol assert_restored' for i in packet['references']))

    def test_identical_evidence_is_not_repeated(self):
        for name in ('one','two'):
            self.write('projects/own/knowledge/'+name+'.md','# Backup\nKeep old backups intact.\n')
        self.build()
        packet=self.packet()
        bodies=[i['body'] for i in packet['context']]
        self.assertEqual(len(bodies),len(set(bodies)))


    def test_profile_extension_suffix_does_not_determine_kind(self):
        descriptor={'version':1,'id':'extra','kind':'tool-profile','files':['profiles.cfg']}
        self.write('projects/own/extensions/extra/extension.json',json.dumps(descriptor))
        self.write('projects/own/extensions/extra/profiles.cfg',json.dumps({'version':1,'profiles':{'backup-cfg':{'summary':'backup verification','executable':'probe','argv':[]}}}))
        _,_,digest=extensions.load(self.p.repo_project,'extra')
        state=self.p.local/'extensions.json'
        state.parent.mkdir(parents=True,exist_ok=True)
        state.write_text(json.dumps({'version':1,'enabled':{'extra':digest}}))
        self.build()
        item=next(i for i in self.packet()['context'] if i['title']=='external profile backup-cfg')
        self.assertIn('probe',item['body'])
        self.assertEqual(item['representation'],'interface_metadata')

    def test_symbol_excerpt_includes_decorators(self):
        text='@requires_admin\ndef decorated_backup():\n    return 1\n'
        self.write('infrastructure/admin/tools/decorated.py',text)
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            packet=context_packet.build(self.repo,'own',con,self.db,'decorated_backup')
        item=next(i for i in packet['context'] if i['title']=='symbol decorated_backup')
        self.assertIn('@requires_admin',item['body'])
        self.assertEqual(item['spans'],[[1,3]])

    def test_fixed_retrieval_evaluation_quality_gate(self):
        import retrieval_eval
        result=retrieval_eval.evaluate()
        self.assertTrue(result['qualityGate'])
        self.assertTrue(result['context']['requiredMapsPreserved'])
        self.assertEqual(result['context']['providerCalls'],0)


    def test_decision_cards_use_bilingual_aliases_without_promoting_proposals(self):
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            con.execute("INSERT INTO decisions(id,text,status) VALUES(1,'\u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f \u0434\u043e\u043b\u0436\u043d\u0430 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u0442\u044c\u0441\u044f','legacy')")
            con.execute("INSERT INTO decisions(id,text,status) VALUES(2,'\u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0443\u044e \u043a\u043e\u043f\u0438\u044e \u0443\u0434\u0430\u043b\u0438\u0442\u044c','proposed')")
            with patch.object(ledger,'fresh_catalog'),patch.object(ledger,'P',self.p),contextlib.redirect_stdout(io.StringIO()) as out:
                ledger.cmd_search(con,['backup'])
            self.assertIn('\u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f \u0434\u043e\u043b\u0436\u043d\u0430 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u0442\u044c\u0441\u044f',out.getvalue())
            self.assertNotIn('\u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0443\u044e \u043a\u043e\u043f\u0438\u044e \u0443\u0434\u0430\u043b\u0438\u0442\u044c',out.getvalue())

    def test_nested_same_named_knowledge_has_distinct_catalog_identity(self):
        self.write('projects/own/knowledge/one/entity.md','# One\nfirst\n')
        self.write('projects/own/knowledge/two/entity.md','# Two\nsecond\n')
        with patch.object(catalog,'P',self.p):
            names=[name for kind,name,path in catalog.scan_docs({})]
        self.assertIn('one/entity',names)
        self.assertIn('two/entity',names)


    def test_russian_query_ranks_english_canonical_filename(self):
        self.write('infrastructure/admin/knowledge/knowledge-search.md','# Knowledge and tool discovery\nSearch existing knowledge before creating another tool.\n')
        self.write('projects/own/knowledge/incidental.md','# \u041e\u0442\u0447\u0451\u0442\n\u0418\u0441\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u043b\u0438 \u043f\u043e\u0438\u0441\u043a \u0437\u043d\u0430\u043d\u0438\u0439 \u0434\u043b\u044f \u0437\u0430\u0434\u0430\u0447\u0438.\n')
        self.build()
        self.assertTrue(self.hits('\u043f\u043e\u0438\u0441\u043a \u0437\u043d\u0430\u043d\u0438\u0439')[0][0].endswith('knowledge-search.md'))


    def test_resolved_extension_paths_keep_logical_repository_identity(self):
        descriptor=Path('logical-alias/repo/extensions/extra/extension.json')
        canonical=Path('canonical-long-name/repo/extensions/extra')
        doc={'_contents':{'config.json':b'{"version":1,"profiles":{}}'}}
        with patch.object(Path,'resolve',return_value=canonical):
            result=list(catalog.extension_payloads(descriptor,doc,[canonical/'config.json']))
        self.assertEqual(result,[(descriptor.parent/'config.json',doc['_contents']['config.json'])])


    def test_fitting_relevant_block_survives_large_neighbors(self):
        target = 'Never delete the backup before verification.'
        text = 'A'*1600 + '\n\n' + target + '\n\n' + 'B'*1600
        body, spans, partial = search_engine.excerpt(text, 'backup', 300)
        self.assertEqual(body, target)
        self.assertEqual(spans, [(3,3)])
        self.assertTrue(partial)

    def test_english_porter_forms_and_negative_pairs(self):
        for a,b in [('restore','restored'),('restore','restoring'),('copy','copied'),
                    ('run','running'),('policy','policies'),('failure','failures')]:
            self.assertEqual(search_engine.normalize(a),search_engine.normalize(b),(a,b))
        for a,b in [('universe','university'),('door','database'),('policy','police')]:
            # Raw identifiers remain separate even where linguistic stems collide.
            self.assertNotEqual(search_engine.words(a),search_engine.words(b))
        self.assertNotEqual(search_engine.normalize('policy'),search_engine.normalize('police'))

    def test_indexed_and_exhaustive_ranking_are_identical(self):
        self.write('projects/own/knowledge/records.md', '# Rules\nRestore backup records.\n\n## Policies\nCopies follow storage policies.\n')
        self.write('infrastructure/admin/tools/probe.py', 'def assert_restored(con):\n    """Verify backup."""\n    return con\n')
        self.build()
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            for query in ('restoring','backup records','политики','assert_restored','assert_restoredd','--snapshot','absent'):
                terms=search_engine.query_terms(query)
                self.assertEqual(search_engine.candidates(con,terms),search_engine.candidates(con,terms,exhaustive=True),query)

    def test_persistent_features_survive_process_cache_eviction(self):
        self.write('projects/own/knowledge/many.md', '\n'.join('# Row %d\nBackup record number %d.\n' % (i,i) for i in range(1050)))
        self.build()
        search_engine.token_sets.cache_clear()
        with patch.object(search_engine,'token_sets',side_effect=AssertionError('corpus was retokenized')):
            self.assertEqual(len(self.hits('backup')),1050)

    def test_explicit_tag_aliases_and_case_use_same_canonical_expansion(self):
        vocab=[('custom','Diagnostic sense',['=quasar','=pulsar'])]
        for spelling in ('custom','Custom','quasar'):
            self.write('projects/own/knowledge/neutral.md','# Neutral\nTags: '+spelling+'\n\nUnrelated text.\n')
            with patch.object(catalog,'load_vocab',return_value=vocab): self.build()
            for query in ('custom','quasar','pulsar'):
                self.assertTrue(any(r[0].endswith('neutral.md') for r in self.hits(query)),(spelling,query))

    def test_cli_candidate_count_does_not_count_decisions(self):
        self.write('projects/own/knowledge/many.md','\n'.join('# Row %d\nBackup record %d.\n' % (i,i) for i in range(50)))
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            with patch.object(ledger,'fresh_catalog'),patch.object(ledger,'P',self.p),contextlib.redirect_stdout(io.StringIO()) as out:
                ledger.cmd_search(con,['backup'])
            self.assertIn('found: 12; ranked candidates: 50;',out.getvalue())

    def test_query_and_excerpt_limits(self):
        with self.assertRaises(ValueError): search_engine.query_terms('how the')
        with self.assertRaises(ValueError): search_engine.query_terms('x '*2100)
        self.build()
        with self.assertRaises(ValueError): self.packet(excerpt_chars=10)

    def test_sense_tags_do_not_merge_categories_or_ambiguous_words(self):
        self.write('projects/own/knowledge/castle.md','# Defensive residence\nTags: castle\n\nA fortified residence.\n')
        self.write('projects/own/knowledge/lock.md','# Door hardware\nTags: door-lock\n\nA device retaining a door.\n')
        self.build()
        self.assertTrue(any(r[0].endswith('castle.md') for r in self.hits('средневековый замок')))
        self.assertFalse(any(r[0].endswith('lock.md') for r in self.hits('средневековый замок')))
        self.assertTrue(any(r[0].endswith('lock.md') for r in self.hits('дверной замок')))
        self.assertFalse(any(r[0].endswith('castle.md') for r in self.hits('дверной замок')))
        self.assertFalse(any(r[0].endswith('castle.md') for r in self.hits('building')))

    def test_ambiguous_explicit_tag_cannot_silently_replace_old_index(self):
        self.write('projects/own/knowledge/neutral.md','# Neutral\nTags: castle\n\nA residence.\n')
        self.build();before=self.db.read_bytes()
        self.write('projects/own/knowledge/neutral.md','# Neutral\nTags: замок\n\nA residence.\n')
        with self.assertRaisesRegex(ValueError,'ambiguous tag'): self.build()
        self.assertEqual(self.db.read_bytes(),before)

    def test_dictionary_changes_invalidate_index_and_snapshot_keeps_old_senses(self):
        seed=Path(search_engine.semantic_tags.DEFAULT_DICTIONARY).read_text(encoding='utf-8')
        p=self.write('infrastructure/admin/tools/tag-senses.json',seed)
        self.write('projects/own/knowledge/entity.md','# Residence\nTags: castle\n\nA residence.\n')
        self.build();self.assertTrue(self.current())
        doc=json.loads(seed)
        row=next(s for s in doc['senses'] if s['id']=='castle')
        row['aliases']['en'].append('quasarxeno')
        p.write_text(json.dumps(doc,ensure_ascii=False),encoding='utf-8')
        self.assertFalse(self.current())
        self.assertFalse(any(r[0].endswith('entity.md') for r in self.hits('quasarxeno')))
        self.build()
        self.assertTrue(any(r[0].endswith('entity.md') for r in self.hits('quasarxeno')))

    def test_canonical_senses_never_share_a_porter_stem(self):
        doc=json.loads(Path(search_engine.semantic_tags.DEFAULT_DICTIONARY).read_text(encoding='utf-8'))
        for tag in ('universe','university'):
            doc['senses'].append({'id':tag,'definition':'Distinct diagnostic meaning '+tag,
                                 'kind':'topic','category':'diagnostic','aliases':{'en':[tag]}})
        self.write('infrastructure/admin/tools/tag-senses.json',json.dumps(doc))
        self.write('projects/own/knowledge/one.md','# Neutral\nTags: universe\n\nFirst unrelated record.\n')
        self.write('projects/own/knowledge/two.md','# Neutral\nTags: university\n\nSecond unrelated record.\n')
        self.build()
        for query,expected in [('universe','one.md'),('university','two.md')]:
            hits=[r[0].rsplit('/',1)[-1] for r in self.hits(query) if '/projects/own/knowledge/' in r[0]]
            self.assertEqual(hits,[expected])

    def test_phrase_aliases_require_original_contiguous_words(self):
        direct=search_engine.groups(search_engine.query_terms('knowledge card'))
        separated=search_engine.groups(search_engine.query_terms('knowledge and card'))
        self.assertTrue(any('@sense:knowledge-card' in expansion for _,_,expansion in direct))
        self.assertFalse(any('@sense:knowledge-card' in expansion for _,_,expansion in separated))

    def test_literal_word_is_searchable_inside_a_longer_sense_phrase(self):
        self.write('projects/own/knowledge/neutral.md','# Neutral\nA knowledge card records a claim.\n')
        self.build()
        for query in ('knowledge','knowledge card'):
            self.assertTrue(any(r[0].endswith('neutral.md') for r in self.hits(query)),query)
            with contextlib.closing(sqlite3.connect(self.db)) as con:
                terms=search_engine.query_terms(query)
                self.assertEqual(search_engine.candidates(con,terms),search_engine.candidates(con,terms,exhaustive=True))

    def test_decision_cards_retain_literal_words_inside_sense_phrases(self):
        self.build()
        with contextlib.closing(sqlite3.connect(':memory:')) as con:
            schema.ensure(con)
            con.execute("INSERT INTO decisions(id,text,status) VALUES(1,'A knowledge card retains sources.','legacy')")
            with patch.object(ledger,'fresh_catalog'),patch.object(ledger,'P',self.p),contextlib.redirect_stdout(io.StringIO()) as out:
                ledger.cmd_search(con,['knowledge'])
            self.assertIn('A knowledge card retains sources.',out.getvalue())

    def test_english_vocabulary_headers_are_not_canonical_ids(self):
        self.write('infrastructure/admin/knowledge/tags.md',
                   '| Tag ID | Meaning | Hints |\n| --- | --- | --- |\n| known | Known sense | =recognized |\n')
        with patch.object(catalog,'P',self.p):
            vocab=catalog.load_vocab()
        self.assertEqual([tag for tag,_,_ in vocab],['known'])
        search_engine.semantic_tags.load_dictionary(vocab,paths=[])

    def test_public_search_uses_one_snapshot_during_rebuild(self):
        doc=json.loads(Path(search_engine.semantic_tags.DEFAULT_DICTIONARY).read_text(encoding='utf-8'))
        next(s for s in doc['senses'] if s['id']=='castle')['aliases']['en'].append('quasarold')
        self.write('infrastructure/admin/tools/tag-senses.json',json.dumps(doc))
        self.write('projects/own/knowledge/old.md','# Neutral\nTags: castle\n\nAn unrelated record.\n')
        self.build()
        connect=sqlite3.connect
        with contextlib.closing(connect(self.db)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            metadata=writer.execute('SELECT id,kind,endLine,names,tags FROM retrieval_units').fetchall()
            payload=json.loads(dict(writer.execute('SELECT key,value FROM search_meta'))['dictionary'])
            sense=next(s for s in payload['senses'] if s['id']=='castle')
            sense['aliases']['en'].remove('quasarold');sense['aliases']['en'].append('quasarnew')
            dictionary=search_engine.semantic_tags.TagDictionary.from_dict(payload)
            class Reader:
                def __init__(self): self.con=connect(self_db);self.changed=False
                def __getattr__(self,name): return getattr(self.con,name)
                def execute(self,sql,*args):
                    if sql.startswith('SELECT COUNT(*) FROM pages') and not self.changed:
                        writer.execute("UPDATE pages SET path=replace(path,'/old.md','/new.md')")
                        search_engine.install(writer,metadata,{},dictionary);writer.commit();self.changed=True
                    return self.con.execute(sql,*args)
                def close(self):self.con.close()
            self_db=self.db
            with patch.object(sqlite3,'connect',side_effect=lambda *a,**k:Reader()):
                hits=ledger.search_rows(self.db,search_engine.query_terms('quasarold'))
            self.assertTrue(any(r[0].endswith('old.md') for r in hits))
            self.assertFalse(any(r[0].endswith('new.md') for r in hits))
        self.assertFalse(self.hits('quasarold'))


if __name__=='__main__': unittest.main()

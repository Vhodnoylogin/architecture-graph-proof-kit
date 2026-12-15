import contextlib
from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog
import context_packet
import context as context_cli
import decision_store
import knowledge_freshness as freshness
import ledger
import schema


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "wt-test"
        self.repo.mkdir()
        self.pid = "example"
        self.write("AI.md", "# Общие ограничения\nСначала сохранить данные.\n")
        self.write("projects/example/CLAUDE.md", "# Предметная область\nВнешние данные — вне Git.\n")
        self.write("projects/example/goals/storage/goal.md", "# Цель\nПроверить сохранение данных.\n")
        self.write("infrastructure/admin/knowledge/storage.md", "# Хранилище\n\n## Снимок\nСохранение данных одной транзакцией.\n")
        self.write("infrastructure/deploy/tools/storage.py", '"""Сохранение данных: атомарный снимок."""\n')
        self.index = self.repo.parent / "index"
        self.index.mkdir()
        self.search = self.index / "search.db"
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        schema.ensure(self.con)
        self.rebuild()
        record = self.repo.resolve().parent / "local/architecture-tasks/fixture.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"version": 1, "taskId": "fixture", "repo": str(self.repo.resolve()), "status": "active", "userRequest": "Verify shared knowledge contracts"}))
        import os
        self.scope = patch.dict(os.environ, {"AI_ARCHITECTURE_TASK": "fixture"})
        self.scope.start()
        self.addCleanup(self.scope.stop)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def rebuild(self):
        with patch.object(catalog.P, "repo", self.repo), patch.object(catalog.P, "project_id", self.pid), patch.object(catalog.P, "index_data", self.index):
            return catalog.build_search([])

    def pack(self, **kwargs):
        kwargs.setdefault("goal", "storage")
        return context_packet.build(self.repo, self.pid, self.con, self.search, "сохранение данных", **kwargs)

    def test_packet_keeps_constraints_and_only_accepted_decisions(self):
        with patch.object(ledger, "id_range", return_value=(0, 1000000)):
            accepted = decision_store.create(self.con, ledger.insert_row, at="2026-10-02T17:00:00+00:00", text="Сохранить данные", actor="owner-record", status="accepted")
            decision_store.create(self.con, ledger.insert_row, at="2026-10-02T17:00:00+00:00", text="Удалить данные", actor="researcher")
        packet = self.pack()
        self.assertTrue(packet["complete"])
        self.assertEqual([d["id"] for d in packet["required"]["accepted_decisions"]], [accepted])
        self.assertEqual(len(packet["required"]["maps"]), 2)
        self.assertIn("Проверить", packet["required"]["goal"]["text"])
        text = context_packet.render(packet)
        self.assertEqual(len(text), packet["budget"]["used"])
        self.assertLessEqual(len(text), 12000)

    def test_short_root_map_keeps_relocated_architecture_rules_required(self):
        self.write("infrastructure/layout.json", '{"version":2}')
        self.write("AI.md", "# Вход\nПолные правила в infrastructure.\n")
        self.write("infrastructure/admin/knowledge/architecture.md", "# Правила\nНе терять обязательные ограничения.\n")
        packet = self.pack(limit=0)
        self.assertTrue(packet["complete"])
        maps = packet["required"]["maps"]
        self.assertEqual(len(maps), 3)
        self.assertEqual(maps[1]["path"], "infrastructure/admin/knowledge/architecture.md")
        self.assertIn("Не терять", maps[1]["text"])

    def test_mandatory_only_skips_optional_search_but_preserves_decisions(self):
        with patch.object(ledger, 'id_range', return_value=(0, 1000000)):
            accepted = decision_store.create(self.con, ledger.insert_row, at='now', text='Constraint',
                                             actor='owner-record', status='accepted')
        with patch.object(catalog, 'search_direct', side_effect=AssertionError('unexpected scan')), \
             patch.object(ledger, 'search_snapshot', side_effect=AssertionError('unexpected index')), \
             patch.object(context_packet.search_engine, 'query_terms', side_effect=AssertionError('unexpected dictionary')):
            packet = self.pack(mandatory_only=True, direct_search=True)
        self.assertTrue(packet['complete'])
        self.assertEqual([d['id'] for d in packet['required']['accepted_decisions']], [accepted])
        self.assertEqual(packet['retrieval']['coverage'], 'optional_search_not_requested')
        self.assertEqual(packet['context'], [])
        self.assertTrue(any('not requested' in item for item in packet['warnings']))

    def test_mandatory_only_does_not_hide_conflicting_decisions(self):
        with patch.object(ledger, 'id_range', return_value=(0, 1000000)):
            decision = decision_store.create(self.con, ledger.insert_row, at='now', text='Constraint', actor='owner-record')
            decision_store.transition(self.con, ledger.insert_row, decision, 'accepted', at='now', actor='a', ref='owner/ref')
            decision_store.event(self.con, ledger.insert_row, decision, 'now', 'b', 'proposed', 'rejected', 'parallel', 'owner/ref')
        packet = self.pack(mandatory_only=True, direct_search=True)
        self.assertFalse(packet['complete'])
        self.assertEqual(packet['required']['accepted_decisions'], [])
        self.assertEqual(packet['required']['disputed_decisions'][0]['issues'], ['conflicting_history'])

    def test_workflow_is_a_common_knowledge_dependency(self):
        self.write(".github/workflows/selftest.yml", "name: Test\n")
        freshness.attest(self.repo, self.pid, "AI.md", [".github/workflows/selftest.yml"], at="now", actor="test", evidence=["fixture"], common=True)
        self.assertTrue(self.pack()["complete"])
        self.write(".github/workflows/selftest.yml", "name: Changed\n")
        self.assertEqual(self.pack()["error"], "required_knowledge_needs_review")

    def test_required_context_is_never_silently_truncated(self):
        self.write("AI.md", "# Ограничения\n" + "Важное правило. " * 500)
        packet = self.pack(max_chars=2000)
        self.assertFalse(packet["complete"])
        self.assertEqual(packet["error"], "required_context_exceeds_budget")
        self.assertNotIn("required", packet)
        self.assertLessEqual(len(context_packet.render(packet)), 2000)

    def test_changed_source_is_referenced_without_stale_body(self):
        self.write("infrastructure/admin/knowledge/storage.md", "# Хранилище\nНовое правило, прежний текст устарел.\n")
        packet = self.pack()
        self.assertTrue(packet["complete"])
        self.assertTrue(any(r.get("reason") == "index_outdated" for r in packet["references"]))
        self.assertFalse(any(c["path"] == "infrastructure/admin/knowledge/storage.md" for c in packet["context"]))

    def test_rebuilding_index_does_not_revalidate_knowledge(self):
        freshness.attest(self.repo, self.pid, "infrastructure/admin/knowledge/storage.md", ["infrastructure/deploy/tools/storage.py"], at="2026-10-02T17:00:00+00:00", actor="test", evidence=["verified fixture"], common=True)
        self.assertEqual(freshness.check(self.repo, self.pid, "infrastructure/admin/knowledge/storage.md")["status"], "current")
        self.write("infrastructure/deploy/tools/storage.py", '"""Теперь другой контракт."""\n')
        self.rebuild()
        state = freshness.check(self.repo, self.pid, "infrastructure/admin/knowledge/storage.md")
        self.assertEqual(state["status"], "needs_review")
        packet = self.pack()
        self.assertTrue(any(r.get("reason") == "knowledge_needs_review" for r in packet["references"]))
        self.assertFalse(any(c["path"] == "infrastructure/admin/knowledge/storage.md" for c in packet["context"]))

    def test_legacy_decisions_are_visible_with_unreviewed_status(self):
        self.con.execute("INSERT INTO decisions(id,text,status) VALUES(7,'Ранее записанное ограничение','legacy')")
        self.con.commit()
        packet = self.pack()
        self.assertEqual(packet["required"]["legacy_decisions"][0]["status"], "legacy")
        self.assertEqual(packet["required"]["accepted_decisions"], [])

    def test_conflicting_decisions_are_visible_but_not_active_rules(self):
        with patch.object(ledger, "id_range", return_value=(0, 1000000)):
            decision_id = decision_store.create(self.con, ledger.insert_row, at="now", text="Сохранить данные", actor="owner-record")
            decision_store.transition(self.con, ledger.insert_row, decision_id, "accepted", at="now", actor="a", ref="owner/ref")
            decision_store.event(self.con, ledger.insert_row, decision_id, "now", "b", "proposed", "rejected", "parallel", "owner/ref")
        packet = self.pack()
        self.assertFalse(packet["complete"])
        self.assertEqual(packet["required"]["accepted_decisions"], [])
        self.assertEqual(packet["required"]["disputed_decisions"][0]["issues"], ["conflicting_history"])

    def test_path_traversal_and_foreign_project_are_rejected(self):
        for name in ("../outside.md", "projects/other/knowledge.md", "projects/example/../../local/key", "infrastructure/admin/local/secret", ".claude/settings.local.json"):
            with self.assertRaises(ValueError):
                freshness.safe_path(self.repo, self.pid, name)
        with self.assertRaises(ValueError):
            self.pack(goal="../outside")

    def test_common_and_project_attestations_do_not_override_each_other(self):
        with self.assertRaises(ValueError):
            freshness.attest(self.repo, self.pid, "infrastructure/admin/knowledge/storage.md", ["infrastructure/deploy/tools/storage.py"], at="now", actor="test", evidence=["test"])
        with self.assertRaises(ValueError):
            freshness.attest(self.repo, self.pid, "projects/example/CLAUDE.md", ["infrastructure/deploy/tools/storage.py"], at="now", actor="test", evidence=["test"], common=True)

    def test_stale_required_map_blocks_the_packet(self):
        freshness.attest(self.repo, self.pid, "projects/example/CLAUDE.md", ["infrastructure/deploy/tools/storage.py"], at="now", actor="test", evidence=["fixture"])
        self.write("infrastructure/deploy/tools/storage.py", '"""Контракт изменился."""\n')
        packet = self.pack()
        self.assertFalse(packet["complete"])
        self.assertEqual(packet["error"], "required_knowledge_needs_review")
        self.assertNotIn("required", packet)

    def test_missing_project_map_is_not_complete_context(self):
        (self.repo/"projects/example/CLAUDE.md").unlink()
        with self.assertRaises(ValueError):
            self.pack()

    def test_optional_file_changed_during_pack_is_omitted(self):
        original = freshness.check
        changed = False
        def race(repo, pid, name, checks=None):
            nonlocal changed
            state = original(repo, pid, name, checks)
            if name == "infrastructure/admin/knowledge/storage.md" and not changed:
                changed = True
                self.write(name, "# Новый контракт\nПрежняя версия устарела.\n")
            return state
        with patch.object(freshness, "check", side_effect=race):
            packet = self.pack()
        self.assertTrue(changed)
        self.assertFalse(any(c["path"] == "infrastructure/admin/knowledge/storage.md" for c in packet["context"]))
        self.assertTrue(any(r.get("reason") == "changed_during_pack" for r in packet["references"]))

    def test_optional_dependency_changed_during_pack_is_omitted(self):
        freshness.attest(self.repo, self.pid, "infrastructure/admin/knowledge/storage.md", ["infrastructure/deploy/tools/storage.py"], at="now", actor="test", evidence=["fixture"], common=True)
        original = freshness.check
        changed = False
        def race(repo, pid, name, checks=None):
            nonlocal changed
            state = original(repo, pid, name, checks)
            if name == "infrastructure/admin/knowledge/storage.md" and not changed:
                changed = True
                self.write("infrastructure/deploy/tools/storage.py", '"""Контракт изменился."""\n')
            return state
        with patch.object(freshness, "check", side_effect=race):
            packet = self.pack()
        self.assertTrue(any(r.get("reason") == "changed_during_pack" for r in packet["references"]))
        self.assertFalse(any(c["path"] == "infrastructure/admin/knowledge/storage.md" for c in packet["context"]))

    def test_required_file_changed_during_pack_returns_no_stale_body(self):
        original = freshness.check
        changed = False
        def race(repo, pid, name, checks=None):
            nonlocal changed
            state = original(repo, pid, name, checks)
            if name == "infrastructure/admin/knowledge/storage.md" and not changed:
                changed = True
                self.write("AI.md", "# Новые ограничения\nВажное изменение.\n")
            return state
        with patch.object(freshness, "check", side_effect=race):
            packet = self.pack()
        self.assertEqual(packet["error"], "required_sources_changed")
        self.assertFalse(packet["complete"])
        self.assertNotIn("required", packet)

    def test_empty_database_cannot_erase_dumped_decisions_from_context(self):
        dump = self.repo/"projects/example/index/db-text"
        dump.mkdir(parents=True)
        (dump/"decisions.jsonl").write_text(json.dumps({"id": 7, "text": "Ограничение", "status": "legacy"}) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.pack(dump_dir=dump)

    def test_absent_decision_exports_arriving_during_pack_withhold_required_body(self):
        dump = self.repo/'projects/example/index/db-text'
        dump.mkdir(parents=True)
        original = freshness.check
        for table in ('decisions', 'decision_events'):
            with self.subTest(table=table):
                created = False
                export = dump/(table + '.jsonl')
                def race(repo, pid, name, checks=None):
                    nonlocal created
                    state = original(repo, pid, name, checks)
                    if name == 'infrastructure/admin/knowledge/storage.md' and not created:
                        created = True
                        record = {'id': 7, 'text': 'Received mandatory constraint', 'status': 'legacy'}
                        export.write_text(json.dumps(record) + '\n', encoding='utf-8')
                    return state
                with patch.object(freshness, 'check', side_effect=race):
                    packet = self.pack(dump_dir=dump)
                self.assertTrue(created)
                self.assertFalse(packet['complete'])
                self.assertEqual(packet['error'], 'required_sources_changed')
                self.assertIn('decision export', packet['changed'])
                self.assertNotIn('required', packet)
                export.unlink()

    def test_unsaved_local_transition_is_preserved_alongside_old_dump(self):
        with patch.object(ledger, "id_range", return_value=(0, 1000000)):
            decision_id = decision_store.create(self.con, ledger.insert_row, at="now", text="Сохранить данные", actor="owner-record")
            columns = [c[1] for c in self.con.execute("PRAGMA table_info(decisions)")]
            row = dict(zip(columns, self.con.execute("SELECT * FROM decisions WHERE id=?", (decision_id,)).fetchone()))
            dump = self.repo/"projects/example/index/db-text"
            dump.mkdir(parents=True)
            (dump/"decisions.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
            decision_store.transition(self.con, ledger.insert_row, decision_id, "accepted", at="later", actor="owner-record", ref="owner/ref")
        packet = self.pack(dump_dir=dump)
        self.assertTrue(packet["complete"])
        self.assertEqual(packet["required"]["accepted_decisions"][0]["id"], decision_id)

    def test_index_rows_and_fingerprints_use_one_read_snapshot(self):
        with contextlib.closing(sqlite3.connect(self.search)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
        original = ledger._search_rows
        def concurrent_rebuild(reader, stems):
            with contextlib.closing(sqlite3.connect(self.search)) as writer:
                writer.execute("UPDATE pages SET body='новая версия сохранения данных'")
                writer.execute("UPDATE source_snapshots SET sha256='new'")
                writer.commit()
            return original(reader, stems)
        with patch.object(ledger, "_search_rows", side_effect=concurrent_rebuild):
            snapshots, rows = ledger.search_snapshot(self.search, ["сохран"])
        self.assertNotIn("new", snapshots.values())
        self.assertTrue(any("Сохранение данных одной транзакцией" in r[3] for r in rows))

    def test_malformed_freshness_manifest_is_rejected(self):
        path = freshness.manifest_path(self.repo, self.pid, True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.pack()

    def test_rebuild_failure_keeps_previous_search_index(self):
        original = catalog.md_sections
        def change_during_build(path, text=None):
            sections = original(path, text)
            if path.name == "storage.md":
                path.write_text("# Изменилось после чтения\n", encoding="utf-8")
            return sections
        before = self.search.read_bytes()
        with patch.object(catalog, "md_sections", side_effect=change_during_build):
            with self.assertRaises(RuntimeError):
                self.rebuild()
        self.assertEqual(self.search.read_bytes(), before)

    def test_volatile_optional_search_keeps_required_context_and_warns(self):
        with patch.object(catalog, 'search_direct', side_effect=catalog.SearchSnapshotChanged('busy journal')):
            packet = self.pack(direct_search=True)
        self.assertTrue(packet['complete'])
        self.assertEqual(len(packet['required']['maps']), 2)
        self.assertEqual(packet['context'], [])
        self.assertEqual(packet['retrieval']['coverage'], 'optional_search_unavailable')
        self.assertTrue(any('Optional search withheld' in warning for warning in packet['warnings']))

    def test_volatile_search_cannot_hide_changed_required_map(self):
        def changed(*_args, **_kwargs):
            self.write('AI.md', '# Changed mandatory rules\n')
            raise catalog.SearchSnapshotChanged('another chat is writing')
        with patch.object(catalog, 'search_direct', side_effect=changed):
            packet = self.pack(direct_search=True)
        self.assertFalse(packet['complete'])
        self.assertEqual(packet['error'], 'required_sources_changed')
        self.assertNotIn('required', packet)

    def test_volatile_search_cannot_promote_conflicting_decision(self):
        with patch.object(ledger, 'id_range', return_value=(0, 1000000)):
            decision = decision_store.create(self.con, ledger.insert_row, at='now', text='Constraint', actor='owner-record')
            decision_store.transition(self.con, ledger.insert_row, decision, 'accepted', at='now', actor='a', ref='owner/ref')
            decision_store.event(self.con, ledger.insert_row, decision, 'now', 'b', 'proposed', 'rejected', 'parallel', 'owner/ref')
        with patch.object(catalog, 'search_direct', side_effect=catalog.SearchSnapshotChanged('busy journal')):
            packet = self.pack(direct_search=True)
        self.assertFalse(packet['complete'])
        self.assertEqual(packet['required']['accepted_decisions'], [])
        self.assertEqual(packet['required']['disputed_decisions'][0]['issues'], ['conflicting_history'])

    def test_unrelated_search_errors_are_not_hidden(self):
        with patch.object(catalog, 'search_direct', side_effect=ValueError('invalid configuration')):
            with self.assertRaisesRegex(ValueError, 'invalid configuration'):
                self.pack(direct_search=True)

    def test_direct_search_retries_are_bounded_and_never_return_stale_candidates(self):
        with patch.object(catalog, 'search_inputs', return_value=({}, {})), \
             patch.object(catalog, 'tag_dictionary', return_value=object()), \
             patch.object(catalog, 'search_sections', return_value=([], [])), \
             patch.object(catalog.search_engine, 'file_candidates', return_value=['stale']), \
             patch.object(catalog, 'validate_sources', side_effect=catalog.SearchSnapshotChanged('busy')) as check, \
             patch.object(catalog.time, 'sleep'):
            with self.assertRaises(catalog.SearchSnapshotChanged):
                catalog.search_direct([])
        self.assertEqual(check.call_count, 3)

    def test_disappearing_search_tool_is_a_retryable_snapshot_change(self):
        with patch.object(catalog.P, 'repo', self.repo), patch.object(catalog.P, 'project_id', self.pid), \
             patch.object(catalog, 'scan_dirs', side_effect=FileNotFoundError('renamed by another chat')):
            with self.assertRaisesRegex(catalog.SearchSnapshotChanged, 'search tool disappeared'):
                catalog.search_inputs()

    def test_disappearing_optional_dictionary_is_retried_but_invalid_dictionary_is_not_hidden(self):
        with patch.object(catalog, 'search_inputs', return_value=({}, {})), \
             patch.object(catalog, 'tag_dictionary', side_effect=[FileNotFoundError('renamed'), object()]) as dictionary, \
             patch.object(catalog, 'search_sections', return_value=([], [])), \
             patch.object(catalog.search_engine, 'file_candidates', return_value=[]), \
             patch.object(catalog, 'validate_sources'), patch.object(catalog.time, 'sleep'):
            self.assertEqual(catalog.search_direct([]), ({}, []))
        self.assertEqual(dictionary.call_count, 2)
        with patch.object(catalog, 'search_inputs', return_value=({}, {})), \
             patch.object(catalog, 'tag_dictionary', side_effect=ValueError('bad dictionary')):
            with self.assertRaisesRegex(ValueError, 'bad dictionary'):
                catalog.search_direct([])

    def test_parallel_search_retries_after_another_chat_changes_a_report(self):
        report = self.write('projects/example/chats/other/report.md', '# Original\n')
        barrier = threading.Barrier(2)
        counters = {'sections': 0}
        mutex = threading.Lock()
        def inputs(*_):
            data = report.read_bytes()
            return {report: data}, {'report': hashlib.sha256(data).hexdigest()}
        def sections(_contents, _dictionary):
            with mutex:
                counters['sections'] += 1
                initial = counters['sections'] <= 2
            if initial:
                index = barrier.wait(timeout=5)
                if index == 0:
                    report.write_text('# Updated\n', encoding='utf8')
                barrier.wait(timeout=5)
            return [], []
        with patch.object(catalog, 'search_inputs', side_effect=inputs), \
             patch.object(catalog, 'tag_dictionary', return_value=object()), \
             patch.object(catalog, 'search_sections', side_effect=sections), \
             patch.object(catalog.search_engine, 'file_candidates', return_value=[]), \
             patch.object(catalog.time, 'sleep'):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: catalog.search_direct([], hydrate=False), range(2)))
        expected = hashlib.sha256(report.read_bytes()).hexdigest()
        self.assertEqual([item[0]['report'] for item in results], [expected, expected])
        self.assertEqual(counters['sections'], 4)

    def test_two_parallel_starts_keep_required_context_when_optional_search_is_busy(self):
        tool = Path(__file__).resolve().parents[3] / 'deploy/tools/product-development.py'
        spec = spec_from_file_location('product_development_context_fixture', tool)
        command = module_from_spec(spec)
        spec.loader.exec_module(command)
        barrier = threading.Barrier(2)
        def busy(*_args, **_kwargs):
            barrier.wait(timeout=5)
            raise catalog.SearchSnapshotChanged('another chat is writing its report')
        def context(_args):
            with contextlib.closing(sqlite3.connect(':memory:')) as connection:
                connection.row_factory = sqlite3.Row
                schema.ensure(connection)
                packet = context_packet.build(self.repo, self.pid, connection, self.search, 'query',
                                              goal='storage', direct_search=True)
                return packet, 0 if packet['complete'] else 3
        gate = SimpleNamespace(policy_at=lambda *_: {})
        args = [SimpleNamespace(product='product-a', product_checkout=None),
                SimpleNamespace(product='product-b', product_checkout=None)]
        with patch.object(command.development, 'inspect', side_effect=lambda *_: {'product': {}}), \
             patch.object(command.graph_cli, 'commit_sha', return_value='a' * 40), \
             patch.object(command, 'import_module', return_value=gate), \
             patch.object(command, 'context', side_effect=context), \
             patch.object(catalog, 'search_direct', side_effect=busy):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda arg: command.start(self.repo, self.pid, {}, [], arg), args))
        self.assertEqual([code for _, code in results], [0, 0])
        for result, _ in results:
            packet = result['context']
            self.assertEqual(len(packet['required']['maps']), 2)
            self.assertEqual(packet['retrieval']['coverage'], 'optional_search_unavailable')
            self.assertEqual(packet['context'], [])

    def test_failed_index_transaction_rolls_back_pages_and_snapshots(self):
        with contextlib.closing(sqlite3.connect(self.search)) as con:
            before_pages = con.execute("SELECT * FROM pages").fetchall()
            before_snapshots = con.execute("SELECT * FROM source_snapshots").fetchall()
        connect = sqlite3.connect
        class BrokenConnection:
            def __init__(self, *args, **kwargs):
                self.con = connect(*args, **kwargs)
            def __getattr__(self, name):
                return getattr(self.con, name)
            def executemany(self, sql, rows):
                if sql.startswith("INSERT INTO source_snapshots"):
                    raise sqlite3.OperationalError("test interrupted after replacing pages")
                return self.con.executemany(sql, rows)
        with patch.object(catalog.sqlite3, "connect", BrokenConnection):
            with self.assertRaises(sqlite3.OperationalError):
                self.rebuild()
        with contextlib.closing(connect(self.search)) as con:
            self.assertEqual(con.execute("SELECT * FROM pages").fetchall(), before_pages)
            self.assertEqual(con.execute("SELECT * FROM source_snapshots").fetchall(), before_snapshots)

    def candidate_snapshot(self, name, lines):
        checksum = hashlib.sha256((self.repo/name).read_bytes()).hexdigest()
        return {name: checksum}, [(name, line, head, '', 1.0) for line, head in lines]

    def test_default_cap_fits_realistic_large_maps_but_explicit_cap_is_strict(self):
        self.write('infrastructure/layout.json', '{"version":2}')
        self.write('AI.md', '# Shared rules\n' + 'Keep source constraints intact.\n' * 220)
        self.write('infrastructure/admin/knowledge/architecture.md', '# Architecture\n' + 'Every scope and verification rule remains required.\n' * 180)
        self.write('projects/example/CLAUDE.md', '# Project rules\n' + 'Preserve project decisions and evidence.\n' * 425)
        packet = self.pack(limit=0)
        self.assertTrue(packet['complete'])
        self.assertEqual(packet['budget']['max'], 48000)
        self.assertGreater(packet['budget']['mandatoryChars'], 35000)
        self.assertLess(packet['budget']['mandatoryChars'], 40000)
        self.assertEqual(packet['required']['maps'][1]['text'],
                         (self.repo/'infrastructure/admin/knowledge/architecture.md').read_bytes().decode('utf-8'))
        self.assertNotIn('maxTokens', packet['budget'])
        failure = self.pack(limit=0, max_chars=32000)
        self.assertEqual(failure['error'], 'required_context_exceeds_budget')
        self.assertGreater(failure['requiredChars'], 35000)
        self.assertEqual(failure['retryArgs'], ['--max-chars', str(failure['requiredChars'])])
        self.assertNotIn('required', failure)
        self.assertLessEqual(len(context_packet.render(failure)), 32000)

    def test_exact_token_cap_uses_injected_counter_and_separate_character_cap(self):
        counter = lambda text: (len(text) + 3) // 4
        packet = self.pack(max_tokens=1400, token_counter=counter, tokenizer='test_encoding')
        text = context_packet.render(packet)
        self.assertTrue(packet['complete'])
        self.assertLessEqual(counter(text), 1400)
        self.assertLessEqual(len(text), context_packet.DEFAULT_MAX_CHARS)
        self.assertEqual(packet['budget']['tokenizer'], 'test_encoding')
        self.assertEqual(packet['budget']['tokenMeasurement'], 'serialized_json')
        self.assertNotIn('usedTokens', packet['budget'])
        self.assertEqual(context_packet.render(packet), text)
        failure = self.pack(max_tokens=100, token_counter=counter)
        self.assertEqual(failure['error'], 'required_context_exceeds_budget')
        self.assertGreater(failure['requiredTokens'], 100)
        self.assertNotIn('required', failure)
        self.write('AI.md', '# Rules\n' + 'Required constraint.\n' * 200)
        failure = self.pack(max_chars=2000, max_tokens=100000, token_counter=counter)
        self.assertEqual(failure['error'], 'required_context_exceeds_budget')
        self.assertGreater(failure['requiredChars'], 2000)

    def test_reported_required_caps_fit_exact_retry_after_digit_width_growth(self):
        self.write('AI.md', '# Required rules\n' + 'Preserve each mandatory constraint. ' * 500)
        failure = self.pack(max_chars=2000, limit=0)
        self.assertGreater(failure['requiredChars'], 10000)
        retry = self.pack(max_chars=failure['requiredChars'], limit=0)
        self.assertTrue(retry['complete'])
        self.assertLessEqual(len(context_packet.render(retry)), failure['requiredChars'])
        counter = lambda text: len(text)
        failure = self.pack(max_tokens=999, token_counter=counter, limit=0)
        retry = self.pack(max_tokens=failure['requiredTokens'], token_counter=counter, limit=0)
        self.assertTrue(retry['complete'])
        self.assertLessEqual(counter(context_packet.render(retry)), failure['requiredTokens'])
        failure = self.pack(max_chars=2000, max_tokens=100000, token_counter=counter, limit=0)
        retry = self.pack(max_chars=failure['requiredChars'], max_tokens=100000, token_counter=counter, limit=0)
        self.assertTrue(retry['complete'])
        failure = self.pack(max_chars=2000, max_tokens=999, token_counter=counter, limit=0)
        self.assertEqual(failure['retryArgs'], ['--max-chars', str(failure['requiredChars']),
                                                '--max-tokens', str(failure['requiredTokens'])])
        retry = self.pack(max_chars=failure['requiredChars'], max_tokens=failure['requiredTokens'], token_counter=counter, limit=0)
        self.assertTrue(retry['complete'])

    def test_reported_required_cap_includes_missing_index_warning(self):
        self.write('AI.md', '# Required rules\n' + 'Preserve mandatory constraints. ' * 500)
        self.search.unlink()
        failure = self.pack(max_chars=2000, limit=0)
        retry = self.pack(max_chars=failure['requiredChars'], limit=0)
        self.assertTrue(retry['complete'])
        self.assertTrue(retry['warnings'])

    def test_token_cap_requires_explicit_encoding_and_never_falls_back_to_chars(self):
        with self.assertRaisesRegex(ValueError, 'explicit --tokenizer'):
            self.pack(max_tokens=1000)
        with patch.dict(sys.modules, {'tiktoken': None}):
            with self.assertRaisesRegex(ValueError, 'optional tiktoken'):
                self.pack(max_tokens=1000, tokenizer='cl100k_base')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = context_cli.main(['pack', 'query', '--max-tokens', '1000', '--tokenizer', 'cl100k_base'])
            self.assertEqual(code, 2)
            self.assertIn('optional tiktoken', json.loads(output.getvalue())['error'])
        with self.assertRaisesRegex(ValueError, 'requires max-tokens'):
            self.pack(tokenizer='cl100k_base')
        with self.assertRaisesRegex(ValueError, 'non-negative integer'):
            self.pack(max_tokens=1000, token_counter=lambda text: 1.5)

    def test_selected_tokenizer_counts_final_json_and_special_spelling_is_data(self):
        from types import SimpleNamespace
        self.write('AI.md', '# Rules\nLiteral source spelling: <|endoftext|>.\n')
        texts = []
        def encode(text, **kwargs):
            self.assertEqual(kwargs, {'disallowed_special': ()})
            texts.append(text)
            return [0] * ((len(text) + 2) // 3)
        get_encoding = unittest.mock.Mock(return_value=SimpleNamespace(encode=encode))
        with patch.dict(sys.modules, {'tiktoken': SimpleNamespace(get_encoding=get_encoding)}):
            packet = self.pack(max_tokens=1400, tokenizer='chosen_encoding')
        get_encoding.assert_called_once_with('chosen_encoding')
        self.assertTrue(packet['complete'])
        self.assertEqual(texts[-1], context_packet.render(packet))
        self.assertLessEqual((len(texts[-1]) + 2) // 3, 1400)
        with patch.dict(sys.modules, {'tiktoken': SimpleNamespace(get_encoding=unittest.mock.Mock(side_effect=ValueError('bad encoding')))}):
            with self.assertRaisesRegex(ValueError, 'unknown tiktoken encoding'):
                self.pack(max_tokens=1400, tokenizer='not_an_encoding')

    def test_markdown_parsed_once_for_many_candidates_and_diversity_skips_bodies(self):
        name = 'infrastructure/admin/knowledge/many.md'
        self.write(name, '\n'.join('# Section ' + str(n) + '\n\nUnique evidence ' + str(n) + '.\n' for n in range(8)))
        sections = catalog.md_sections(self.repo/name)
        snapshot = self.candidate_snapshot(name, [(line, title) for line, title, _ in sections])
        original = context_packet.PinnedSource.body
        bodies = []
        def body(source, line, head):
            bodies.append(line)
            return original(source, line, head)
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(catalog, 'md_sections', wraps=catalog.md_sections) as parser, \
             patch.object(context_packet.PinnedSource, 'body', body):
            packet = self.pack(full_sections=True)
        self.assertEqual(parser.call_count, 1)
        self.assertEqual(len(bodies), 2)
        self.assertEqual(len(packet['context']), 2)
        self.assertEqual(len(packet['references']), len(sections) - 2)
        self.assertTrue(all(r['reason'] == 'document_diversity_limit' for r in packet['references']))
        self.assertEqual(packet['retrieval']['includedCount'], 2)
        self.assertEqual(packet['retrieval']['referencedCount'], len(packet['references']))

    def test_python_ast_parsed_once_and_whole_symbols_stay_literal(self):
        name = 'infrastructure/admin/tools/many.py'
        self.write(name, 'def first():\n    return 1\n\ndef second():\n    return 2\n\ndef third():\n    return 3\n')
        snapshot = self.candidate_snapshot(name, [(1, 'symbol first'), (4, 'symbol second'), (7, 'symbol third')])
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(context_packet.search_engine, 'interfaces', wraps=context_packet.search_engine.interfaces) as parser:
            packet = self.pack()
        self.assertEqual(parser.call_count, 1)
        self.assertEqual(len(packet['context']), 2)
        self.assertEqual(packet['context'][0]['body'], 'def first():\n    return 1')
        self.assertEqual(packet['context'][0]['spans'], [[1, 2]])

    def test_zero_limit_does_not_parse_bodies_but_keeps_source_checks(self):
        name = 'infrastructure/admin/knowledge/storage.md'
        snapshot = self.candidate_snapshot(name, [(1, 'Хранилище'), (3, 'Снимок')])
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(catalog, 'md_sections', side_effect=AssertionError('body parsed')), \
             patch.object(context_packet.search_engine, 'interfaces', side_effect=AssertionError('AST parsed')), \
             patch.object(freshness, 'check', wraps=freshness.check) as checks:
            packet = self.pack(limit=0)
        self.assertEqual(packet['context'], [])
        self.assertTrue(any(call.args[2] == name for call in checks.call_args_list))
        self.assertEqual(len(packet['references']), 2)
        self.assertTrue(all(r['reason'] == 'outside_item_limit' for r in packet['references']))
        self.write(name, '# New source\nChanged after indexing.\n')
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(catalog, 'md_sections', side_effect=AssertionError('stale body parsed')):
            packet = self.pack(limit=0)
        self.assertEqual(len(packet['references']), 2)
        self.assertTrue(all(r['reason'] == 'index_outdated' for r in packet['references']))

    def test_item_limit_and_exhausted_transport_skip_body_reconstruction(self):
        name = 'infrastructure/admin/knowledge/storage.md'
        snapshot = self.candidate_snapshot(name, [(1, 'Хранилище'), (3, 'Снимок')])
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(context_packet.PinnedSource, 'body', autospec=True,
                          side_effect=lambda source, line, head: ('Unique body ' + str(line), line)) as body:
            packet = self.pack(limit=1)
        self.assertEqual(body.call_count, 1)
        self.assertEqual(packet['references'][0]['reason'], 'outside_item_limit')
        self.write('AI.md', '# Required constraints\n' + 'Preserve constraints. ' * 60)
        with patch.object(ledger, 'search_snapshot', return_value=snapshot):
            baseline = self.pack(limit=0)
        cap = max(2000, baseline['budget']['mandatoryChars'] + 40)
        with patch.object(ledger, 'search_snapshot', return_value=snapshot), \
             patch.object(context_packet.PinnedSource, 'body', side_effect=AssertionError('no room for body')):
            packet = self.pack(max_chars=cap)
        self.assertTrue(packet['complete'])
        self.assertEqual(packet['context'], [])
        self.assertLessEqual(len(context_packet.render(packet)), cap)


if __name__ == "__main__":
    unittest.main()

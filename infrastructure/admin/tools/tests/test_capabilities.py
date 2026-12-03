"""Export, usage, cross-project delivery and media retry contracts.

Russian fixtures and legacy error markers preserve original evidence and compatibility tests.
"""
import copy
import hashlib
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "infrastructure/deploy/tools"))
sys.path.insert(0, str(REPO / "infrastructure/admin/tools"))
import codex_sessions
import context_benchmark
import external
import mailbox as project_mailbox
import media


def counters(input=100, output=20):
    return {"input_tokens": input, "cached_input_tokens": input // 2, "cache_write_input_tokens": 0,
            "output_tokens": output, "reasoning_output_tokens": output // 2, "total_tokens": input + output}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write_json(self, name, doc):
        path = self.root / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path


class CodexExportTests(TempCase):
    def records(self):
        return [
            {"type": "session_meta", "payload": {"id": "s", "cli_version": "tested", "base_instructions": "secret", "creator_user_id": "private"}},
            {"type": "turn_context", "payload": {"turn_id": "t", "model": "m", "effort": "high"}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t"}},
            {"type": "response_item", "payload": {"type": "message", "id": "a", "role": "user", "content": [{"type": "input_text", "text": "hello"}, {"type": "input_image", "image_url": "private-image"}]}},
            {"type": "response_item", "payload": {"type": "reasoning", "encrypted_content": "private-reasoning"}},
            {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "private-developer"}]}},
            {"type": "token_usage_record", "payload": {"thread_id": "s", "turn_id": "t", "response_id": "r", "usage": counters(), "thread_token_usage": counters(), "turn_token_usage": counters()}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": counters(300, 60)}}},
            {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t"}},
        ]

    def inspect(self, records, tail=b"", turn=None):
        path = self.root / "rollout.jsonl"
        path.write_bytes(b"".join(json.dumps(x).encode() + b"\n" for x in records) + tail)
        return codex_sessions.inspect_session(path, turn)

    def test_export_omits_internal_data_and_binary_parts(self):
        records = self.records() + [{"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "analysis", "content": [{"type": "output_text", "text": "private-analysis"}]}}]
        doc = self.inspect(records)
        export = json.dumps(doc)
        for private in ("private-image", "private-reasoning", "private-developer", "private-analysis", "secret", "creator_user_id"):
            self.assertNotIn(private, export)
        self.assertEqual(doc["messages"][0]["text"], "hello")
        self.assertEqual(doc["messages"][0]["omittedParts"], 1)

    def test_unique_responses_do_not_add_mirrored_or_cumulative_usage(self):
        records = self.records()
        records.append(copy.deepcopy(records[6]))
        metrics = self.inspect(records)["metrics"]
        self.assertEqual(metrics["usage"]["total_tokens"], 120)
        self.assertTrue(metrics["complete"])
        self.assertEqual(metrics["responses"], 1)

    def test_conflicting_response_is_rejected(self):
        records = self.records()
        conflict = copy.deepcopy(records[6])
        conflict["payload"]["usage"] = counters(200)
        with self.assertRaisesRegex(ValueError, "конфликт"):
            self.inspect(records + [conflict])

    def test_partial_tail_incomplete_but_middle_corruption_rejected(self):
        self.assertFalse(self.inspect(self.records(), b'{"type":')["metrics"]["complete"])
        with self.assertRaisesRegex(ValueError, "повреждён"):
            self.inspect(self.records(), b"not-json\n{}\n")

    def test_fallback_last_counter_and_reset(self):
        records = [r for r in self.records() if r["type"] != "token_usage_record"]
        records.append({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": counters(400, 80)}}})
        self.assertEqual(self.inspect(records)["metrics"]["usage"]["total_tokens"], 480)
        records.append({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": counters()}}})
        self.assertIsNone(self.inspect(records)["metrics"]["usage"])

    def test_missing_usage_and_active_turn_are_not_complete(self):
        records = self.records()
        self.assertFalse(self.inspect(records[:-1])["metrics"]["complete"])
        records = [r for r in records if r["type"] != "token_usage_record" and r["payload"].get("type") != "token_count"]
        self.assertIsNone(self.inspect(records)["metrics"]["usage"])

    def test_turn_scope_excludes_other_active_turn(self):
        records = self.records() + [{"type": "turn_context", "payload": {"turn_id": "new", "model": "other", "effort": "low"}},
                                    {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "new"}}]
        scoped = self.inspect(records, turn="t")["metrics"]
        self.assertTrue(scoped["complete"])
        self.assertEqual(scoped["models"], ["m"])

    def test_counter_gap_rejected_as_incomplete(self):
        records = self.records()
        records[6]["payload"]["thread_token_usage"] = counters(200)
        self.assertFalse(self.inspect(records)["metrics"]["complete"])


class BenchmarkTests(TempCase):
    def run_doc(self, prefix, root_tokens=100, child_tokens=0):
        metrics = {"version": 1, "provider": "codex", "source": {"sessionId": prefix,'cliVersion':'fixed-client'}, "complete": True,
                   "models": ["m"], "efforts": ["high"], "usage": {"total_tokens": root_tokens,'cached_input_tokens':0}}
        self.write_json(prefix + "-metrics.json", metrics)
        sessions = [{"role": "root", "metrics": prefix + "-metrics.json"}]
        if child_tokens:
            self.write_json(prefix + "-child.json", {**metrics, "source": {"sessionId": prefix + "child",'cliVersion':'fixed-client'}, "usage": {"total_tokens": child_tokens,'cached_input_tokens':0}})
            sessions.append({"role": "child", "metrics": prefix + "-child.json"})
        inputs=self.write_json('fixed-input.json', {'task':'fixed','query':'backup'})
        criteria=self.write_json('criteria.json', {'check':'preserve constraints'})
        corpus=self.write_json(prefix+'-corpus.json', {'condition':prefix})
        output=self.write_json(prefix+'-result.json', {'result':'checked'})
        inventory=[{'id':'task-input','path':inputs.name,'sha256':hashlib.sha256(inputs.read_bytes()).hexdigest()}]
        dataset=context_benchmark.inventory_digest([{'id':x['id'],'sha256':x['sha256']} for x in inventory])
        quality=self.write_json(prefix+'-quality.json', {'version':1,'task':'fixed','datasetSha256':dataset,
            'criteriaSha256':hashlib.sha256(criteria.read_bytes()).hexdigest(),'checker':'fixed-checker',
            'checks':[{'id':'preserve-constraints','passed':True,'evidence':'output validated against criteria'}]})
        doc = {"version":2,"task": "fixed", "datasetSha256": dataset, "models": ["m"], "efforts": ["high"],
               'taskFiles':inventory,'conditionFiles':[{'id':'corpus','path':corpus.name,'sha256':hashlib.sha256(corpus.read_bytes()).hexdigest()}],
               'criteriaFile':criteria.name,'qualityFile':quality.name,
               'resultFiles':[{'id':'result','path':output.name,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}],
               'usagePolicy':{'provider':'codex','environment':'fixed-client','cachePolicy':'fresh-session'},
               "qualityPassed": True, "qualityEvidence": "checks passed", "coverageComplete": True,
               "elapsedSeconds": 10, "sessions": sessions, "contextFiles": []}
        manifest=self.write_json(prefix + ".json", doc)
        self.refresh_quality(manifest)
        return manifest

    def refresh_quality(self,path):
        doc=json.loads(path.read_text());p=self.root/doc['qualityFile'];quality=json.loads(p.read_text())
        quality['runSha256']=context_benchmark.run_identity(path,doc);p.write_text(json.dumps(quality))

    def test_savings_include_children_and_can_be_negative(self):
        a, b = self.run_doc("a"), self.run_doc("b", 80, 40)
        result = context_benchmark.compare(a, b)
        self.assertTrue(result["comparable"])
        self.assertEqual(result["tokenSavingsPercent"], -20)

    def test_legacy_manifest_cannot_establish_savings(self):
        a,b=self.run_doc('a'),self.run_doc('b',80)
        doc=json.loads(b.read_text());doc.pop('version');b.write_text(json.dumps(doc))
        self.assertFalse(context_benchmark.compare(a,b)['comparable'])

    def test_changed_inputs_and_quality_identity_are_rejected(self):
        for target in ('fixed-input.json','b-quality.json'):
            a,b=self.run_doc('a'),self.run_doc('b',80)
            (self.root/target).write_text('{}')
            result=context_benchmark.compare(a,b)
            self.assertFalse(result['comparable'])
            self.assertIsNone(result['tokenSavingsPercent'])

    def test_cache_policy_and_checker_changes_block_comparison(self):
        a,b=self.run_doc('a'),self.run_doc('b',80)
        doc=json.loads(b.read_text());doc['usagePolicy']['cachePolicy']='warm-cache';b.write_text(json.dumps(doc))
        self.assertFalse(context_benchmark.compare(a,b)['comparable'])

    def test_quality_cannot_be_reused_for_an_unchecked_candidate(self):
        a,b=self.run_doc('a'),self.run_doc('b',80)
        doc=json.loads(b.read_text());doc['qualityFile']='a-quality.json';b.write_text(json.dumps(doc))
        self.assertFalse(context_benchmark.compare(a,b)['comparable'])

    def test_observed_client_and_cache_mismatch_block_savings(self):
        for field,value in [('cliVersion','other-client'),('cached_input_tokens',80)]:
            a,b=self.run_doc('a'),self.run_doc('b',80)
            p=self.root/'b-metrics.json';doc=json.loads(p.read_text())
            doc['source' if field=='cliVersion' else 'usage'][field]=value;p.write_text(json.dumps(doc))
            self.refresh_quality(b)
            self.assertFalse(context_benchmark.compare(a,b)['comparable'])
        a,b=self.run_doc('a'),self.run_doc('b',80)
        p=self.root/'b-quality.json';doc=json.loads(p.read_text());doc['checker']='different-checker';p.write_text(json.dumps(doc))
        self.assertFalse(context_benchmark.compare(a,b)['comparable'])

    def test_quality_coverage_and_input_changes_block_savings(self):
        a = self.run_doc("a")
        for key, value in (("coverageComplete", False), ("qualityPassed", False), ("datasetSha256", "b" * 64), ("efforts", ["low"])):
            b = self.run_doc("b")
            doc = json.loads(b.read_text())
            doc[key] = value
            b.write_text(json.dumps(doc))
            self.assertIsNone(context_benchmark.compare(a, b)["tokenSavingsPercent"])

    def test_duplicate_and_overlapping_session_scopes_rejected(self):
        path = self.run_doc("a")
        doc = json.loads(path.read_text())
        doc["sessions"].append({"role": "child", "metrics": "a-metrics.json"})
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "twice"):
            context_benchmark.load_run(path)

    def test_context_characters_are_separate_from_measured_tokens(self):
        path = self.run_doc("a")
        doc = json.loads(path.read_text())
        (self.root / "packet.json").write_text("не токены", encoding="utf-8")
        doc["contextFiles"] = ["packet.json"]
        path.write_text(json.dumps(doc))
        result = context_benchmark.load_run(path)
        self.assertEqual(result["totalTokens"], 100)
        self.assertEqual(result["contexts"][0]["characters"], 9)

    def test_disjoint_root_turns_include_retry_expense(self):
        path = self.run_doc("a")
        metric = json.loads((self.root / "a-metrics.json").read_text())
        metric["source"]["turnId"] = "first"
        self.write_json("a-metrics.json", metric)
        retry = copy.deepcopy(metric)
        retry["source"]["turnId"] = "retry"
        retry["usage"]["total_tokens"] = 30
        self.write_json("retry.json", retry)
        doc = json.loads(path.read_text())
        doc["sessions"].append({"role": "root", "metrics": "retry.json"})
        path.write_text(json.dumps(doc))
        self.refresh_quality(path)
        self.assertEqual(context_benchmark.load_run(path)["totalTokens"], 130)

    def test_two_different_roots_rejected(self):
        path = self.run_doc("a", child_tokens=30)
        doc = json.loads(path.read_text())
        doc["sessions"][1]["role"] = "root"
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "root"):
            context_benchmark.load_run(path)


class MailTests(TempCase):
    def setUp(self):
        super().setUp()
        self.a = project_mailbox.Mailbox(self.root / "a/journal", self.root / "a/local", "a")
        self.b = project_mailbox.Mailbox(self.root / "b/journal", self.root / "b/local", "b")

    def test_offline_task_delivery_acceptance_result_and_dedup(self):
        task = self.a.send("sender", "b/worker", "task", "check", "do work")
        self.assertEqual(self.b.import_package(self.a.export("b")), 1)
        self.assertEqual(self.b.import_package(self.a.export("b")), 0)
        self.assertFalse(self.b.inbox("worker")[0]["read"])
        self.b.mark_read(task["id"], "worker")
        self.b.send("worker", "a/sender", "accepted", "check", "taking", task["id"])
        self.b.send("worker", "a/sender", "result", "check", "done", task["id"])
        self.assertEqual(self.a.import_package(self.b.export("a")), 3)
        self.assertEqual(self.a.import_package(self.b.export("a")), 0)
        self.assertEqual({m["kind"] for m in self.a.inbox("sender")}, {"delivery", "accepted", "result"})
        self.assertTrue(all(m["threadId"] == task["id"] for m in self.a.inbox("sender")))
        self.assertTrue(self.b.inbox("worker")[0]["read"])

    def test_wrong_recipient_and_tampering_rejected_without_writes(self):
        self.a.send("sender", "b/worker", "info", "check", "body")
        package = self.a.export("b")
        package["messages"][0]["body"] = "tampered"
        with self.assertRaisesRegex(ValueError, "SHA"):
            self.b.import_package(package)
        self.assertEqual(self.b.inbox("worker"), [])
        with self.assertRaisesRegex(ValueError, "другому"):
            self.a.import_package(self.a.export("b"))

    def test_conflict_preflight_prevents_partial_import(self):
        first = self.a.send("sender", "b/worker", "info", "one", "body")
        self.b.import_package(self.a.export("b"))
        second = self.a.send("sender", "b/worker", "info", "two", "body")
        package = self.a.export("b")
        conflict = {k: v for k, v in first.items() if k != "sha256"}
        conflict["body"] = "new body"
        package["messages"] = [second, project_mailbox.seal(conflict)]
        with self.assertRaisesRegex(ValueError, "конфликт"):
            self.b.import_package(package)
        self.assertEqual(len(self.b.inbox("worker")), 1)

    def test_nonparticipant_cannot_reply_or_read(self):
        task = self.a.send("sender", "b/worker", "task", "check", "work")
        self.b.import_package(self.a.export("b"))
        with self.assertRaises(ValueError):
            self.b.send("intruder", "a/sender", "result", "check", "done", task["id"])
        with self.assertRaises(ValueError):
            self.b.mark_read(task["id"], "intruder")

    def test_identifiers_do_not_escape_journal(self):
        for target in ("../chat", "a/../../x", "a/..", "a/C:\\x"):
            with self.assertRaises(ValueError):
                self.a.send("sender", target, "info", "check", "body")

    def test_restored_journal_keeps_dedup_without_database(self):
        task = self.a.send("sender", "b/worker", "task", "check", "work")
        self.b.import_package(self.a.export("b"))
        restored = project_mailbox.Mailbox(self.root / "b/journal", self.root / "restored/local", "b")
        self.assertEqual(restored.import_package(self.a.export("b")), 0)
        self.assertEqual(restored.load(task["id"])["body"], "work")

    def test_delivery_must_match_original_hash_and_does_not_loop(self):
        task = self.a.send("sender", "b/worker", "task", "check", "work")
        self.b.import_package(self.a.export("b"))
        package = self.b.export("a")
        receipt = package["messages"][0]
        bad = {k: v for k, v in receipt.items() if k != "sha256"}
        bad["body"] = "wrong hash"
        package["messages"] = [project_mailbox.seal(bad)]
        with self.assertRaisesRegex(ValueError, "delivery"):
            self.a.import_package(package)
        self.assertEqual(self.a.inbox("sender"), [])
        self.a.import_package(self.b.export("a"))
        self.assertEqual(len(self.a.export("b")["messages"]), 1)

    def test_export_selection_splits_backlog(self):
        first = self.a.send("sender", "b/worker", "info", "one", "body")
        self.a.send("sender", "b/worker", "info", "two", "body")
        self.assertEqual(self.a.export("b", [first["id"]])["messages"], [first])
        with self.assertRaises(ValueError):
            self.a.export("other", [first["id"]])

    def test_link_cannot_read_foreign_journal(self):
        self.a.base.mkdir(parents=True)
        foreign = self.root / "foreign-mail"
        foreign.mkdir()
        if os.name == "nt":
            quote = lambda p: "'" + str(p).replace("'", "''") + "'"
            cmd = "New-Item -ItemType Junction -Path %s -Target %s | Out-Null" % (quote(self.a.base / "inbox"), quote(foreign))
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], check=True, capture_output=True, timeout=10)
        else:
            os.symlink(foreign, self.a.base / "inbox", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "пределы"):
            self.a.inbox("sender")


class MediaTests(TempCase):
    def setUp(self):
        super().setUp()
        self.input = self.root / "input.wav"
        self.input.write_bytes(b"input")
        self.jobs = media.Jobs(self.root / "local", self.root)

    def execute(self, name, profile, params, root, local, machine):
        folder = local / "fake-runs" / name
        folder.mkdir(parents=True, exist_ok=True)
        output = Path(params["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"result")
        return {"status": "ok", "artifacts": [{"path": str(output), "bytes": 6}]}, folder

    def test_success_repeated_run_skips_and_source_change_rejected(self):
        job = self.jobs.create({"kind": "audio", "input": "input.wav", "seconds": 2})
        with patch.object(external, "execute", side_effect=self.execute) as runner:
            first = self.jobs.run(job["id"])
            second = self.jobs.run(job["id"])
        self.assertEqual(first, second)
        self.assertEqual(runner.call_count, 1)
        self.input.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "input changed"):
            self.jobs.run(job["id"])

    def test_failed_transcription_reuses_successful_audio_on_retry(self):
        job = self.jobs.create({"kind": "transcribe", "input": "input.wav", "language": "en-US", "seconds": 2})
        calls = []
        def runner(name, *args):
            calls.append(name)
            if name == "transcribe" and calls.count(name) == 1:
                folder = self.root / "failed"
                folder.mkdir()
                return {"status": "error", "artifacts": []}, folder
            return self.execute(name, *args)
        with patch.object(external, "execute", side_effect=runner):
            self.assertEqual(self.jobs.run(job["id"])["status"], "error")
            self.assertEqual(self.jobs.run(job["id"])["status"], "ok")
        self.assertEqual(calls, ["audio", "transcribe", "transcribe"])

    def test_corrupted_artifact_not_reused_or_promoted(self):
        job = self.jobs.create({"kind": "audio", "input": "input.wav"})
        with patch.object(external, "execute", side_effect=self.execute):
            result = self.jobs.run(job["id"])
        Path(result["steps"]["audio"]["artifacts"][0]["path"]).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            self.jobs.run(job["id"])
        with self.assertRaises(ValueError):
            self.jobs.draft(job["id"], "claim")

    def test_bounded_jobs_reject_bad_spec(self):
        for spec in ({"kind": "audio", "input": "input.wav", "seconds": 301}, {"kind": "frames", "input": "input.wav", "frames": 13},
                     {"kind": "sample", "source": "stream", "seconds": float("nan")}, {"kind": "speak", "textFile": "input.wav", "engine": "whisper"}):
            with self.assertRaises(ValueError):
                self.jobs.create(spec)

    def test_draft_has_provenance_and_stays_local(self):
        job = self.jobs.create({"kind": "audio", "input": "input.wav"})
        with patch.object(external, "execute", side_effect=self.execute):
            self.jobs.run(job["id"])
        draft = self.jobs.draft(job["id"], "observation at 00:01")
        self.assertTrue(draft.is_relative_to(self.root / "local"))
        self.assertIn(hashlib.sha256(b"input").hexdigest(), draft.read_text(encoding="utf-8"))

    def test_declared_suffix_output_supported_by_external_profile(self):
        profile = {"executable": "python", "argv": ["-c", "pass"], "outputs": ["output"]}
        cmd, values, _ = external.prepare(profile, {"output": "result.json"}, self.root)
        self.assertTrue(Path(values["output"]).is_absolute())
        self.assertEqual(cmd[-1], "pass")

    def test_input_changed_during_run_invalidates_future_reuse(self):
        job = self.jobs.create({"kind": "audio", "input": "input.wav"})
        def runner(*args):
            result = self.execute(*args)
            self.input.write_bytes(b"changed")
            return result
        with patch.object(external, "execute", side_effect=runner):
            result = self.jobs.run(job["id"])
        self.assertEqual(result["status"], "error")
        self.assertTrue(result["invalidInputs"])
        self.input.write_bytes(b"input")
        with self.assertRaisesRegex(ValueError, "input changed during processing"):
            self.jobs.run(job["id"])


if __name__ == "__main__":
    unittest.main()

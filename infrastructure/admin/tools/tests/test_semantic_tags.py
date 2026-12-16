"""Sense ambiguity, additive vocabulary and safe expansion contracts on local fixtures."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import semantic_tags


class SemanticTagTests(unittest.TestCase):
    def test_owner_examples_select_meaning_through_category(self):
        dictionary=semantic_tags.load_dictionary()
        self.assertEqual(dictionary.resolve('замок',parent='сооружение').canonical_id,'castle')
        self.assertEqual(dictionary.resolve('замок',parent='запор').canonical_id,'door-lock')

    def setUp(self):
        self.dictionary = semantic_tags.load_dictionary()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def file(self, name, rows):
        path = Path(self.tmp.name) / name
        path.write_text(json.dumps({"version": 1, "senses": rows}), encoding="utf-8")
        return path

    def row(self, tag="one", **changes):
        row = {"id": tag, "definition": "A test concept.", "kind": "topic",
               "category": "test", "aliases": {"en": ["a test concept"]}}
        row.update(changes)
        return row

    def test_homonym_returns_both_definitions_without_selection(self):
        result = self.dictionary.resolve("замок")
        self.assertEqual(result.status, "ambiguous")
        self.assertEqual(result.canonical_ids, ("castle", "door-lock"))
        self.assertIsNone(result.canonical_id)
        self.assertTrue(all(s.definition for s in result.candidates))
        self.assertNotEqual(*[s.definition for s in result.candidates])

    def test_exact_id_and_valid_sense_hint(self):
        for tag in ("castle", "door-lock"):
            self.assertEqual(self.dictionary.resolve(tag).canonical_id, tag)
            self.assertEqual(self.dictionary.resolve("замок", sense_id=tag).canonical_id, tag)
        self.assertEqual(self.dictionary.resolve("castle", sense_id="door-lock").canonical_id, "castle")

    def test_parent_selects_only_an_existing_ancestor(self):
        for parent in ("building", "здание", "fortress"):
            self.assertEqual(self.dictionary.resolve("замок", parent=parent).canonical_id, "castle")
        self.assertEqual(self.dictionary.resolve("замок", parent="mechanism").canonical_id, "door-lock")
        for hint in ("unknown", "door security", "castle", "замок"):
            self.assertEqual(self.dictionary.resolve("замок", parent=hint).status, "unknown")
        self.assertEqual(self.dictionary.resolve("замок", sense_id="building").status, "unknown")
        self.assertEqual(self.dictionary.resolve("замок", sense_id="castle", parent="mechanism").status, "unknown")

    def test_categories_and_ambiguous_aliases_do_not_expand_as_synonyms(self):
        phrases = self.dictionary.expand_tag("castle")
        self.assertIn("средневековый замок", phrases)
        for phrase in ("building", "fortress", "замок", "door lock"):
            self.assertNotIn(phrase, phrases)
        self.assertEqual(self.dictionary.resolve("building").canonical_id, "building")
        self.assertEqual(self.dictionary.expand_tag("no-such-id"), ())

    def test_normalize_english_phrase(self):
        self.assertEqual(self.dictionary.resolve("  DOOR   LOCK ").canonical_id, "door-lock")

    def test_resolve_russian_phrase(self):
        self.assertEqual(self.dictionary.resolve("дверной замок").canonical_id, "door-lock")

    def test_no_partial_lock(self):
        self.assertEqual(self.dictionary.resolve("lock").status, "unknown")

    def test_no_partial_castle(self):
        self.assertEqual(self.dictionary.resolve("small castle").status, "unknown")

    def test_unknown_and_ambiguous_explicit_tags_are_returned_for_diagnostics(self):
        selected, unresolved = self.dictionary.resolve_explicit(["castle", "замок", "old-raw"])
        self.assertEqual(selected, {"castle"})
        self.assertEqual([x.status for x in unresolved], ["ambiguous", "unknown"])
        self.assertEqual(unresolved[1].raw, "old-raw")

    def test_legacy_ids_remain_and_prose_does_not_generate_ids(self):
        vocab = [("хранилище", "Storage includes backup.", ["backup", "=store"]),
                 ("legacy-tag", "Research about a castle.", ["research"])]
        dictionary = semantic_tags.load_dictionary(vocab)
        self.assertEqual(dictionary.resolve("store").canonical_id, "хранилище")
        self.assertEqual(dictionary.resolve("research").canonical_id, "legacy-tag")
        self.assertEqual(dictionary.resolve("backup").canonical_id, "backup")
        self.assertNotIn("backup", dictionary.expand_tag("хранилище"))
        self.assertNotIn("backup", dictionary.expand_tag("хранилище", include_legacy=True))
        self.assertEqual(dict((t, s) for t, _, s in dictionary.as_vocab())["legacy-tag"], ["research","=legacy-tag"])
        legacy_only = semantic_tags.load_dictionary(vocab, paths=[])
        self.assertEqual(legacy_only.resolve('backup').reason, 'legacy_hint')
        self.assertEqual(legacy_only.resolve("castle").status, "unknown")

    def test_structured_alias_precedes_broad_legacy_discovery_hint(self):
        dictionary = semantic_tags.load_dictionary([("other-topic", "Other", ["castle"])])
        self.assertEqual(dictionary.resolve("castle").canonical_id, "castle")
        self.assertNotIn("castle", dictionary.expand_tag("other-topic", include_legacy=True))

    def test_duplicate_ids_and_conflicting_additions_fail(self):
        path = self.file("duplicates.json", [self.row(), self.row()])
        with self.assertRaisesRegex(ValueError, "duplicate canonical ID"):
            semantic_tags.load_dictionary(paths=[path])
        first = self.file("first.json", [self.row()])
        equal = self.file("equal.json", [self.row()])
        self.assertEqual(len(semantic_tags.load_dictionary(paths=[first, equal]).senses), 1)
        conflict = self.file("conflict.json", [self.row(definition="Different sense.")])
        with self.assertRaisesRegex(ValueError, "conflicting duplicate"):
            semantic_tags.load_dictionary(paths=[first, conflict])

    def test_shared_alias_is_valid_but_canonical_shadow_is_invalid(self):
        path = self.file("ambiguous.json", [self.row("one"), self.row("two")])
        self.assertEqual(semantic_tags.load_dictionary(paths=[path]).resolve("a test concept").status, "ambiguous")
        shadow = self.file("shadow.json", [self.row("one"), self.row("two", aliases={"en": ["one"]})])
        with self.assertRaisesRegex(ValueError, "shadows canonical ID"):
            semantic_tags.load_dictionary(paths=[shadow])

    def test_dangling_and_cyclic_relations_fail(self):
        dangling = self.file("dangling.json", [self.row(broader=["absent"])])
        with self.assertRaisesRegex(ValueError, "dangling"):
            semantic_tags.load_dictionary(paths=[dangling])
        cycle = self.file("cycle.json", [self.row("one", broader=["two"]), self.row("two", broader=["one"])])
        with self.assertRaisesRegex(ValueError, "cyclic"):
            semantic_tags.load_dictionary(paths=[cycle])

    def test_fingerprint_detects_alias_and_legacy_configuration_changes(self):
        path = self.file("sense.json", [self.row()])
        before = semantic_tags.load_dictionary(paths=[path]).fingerprint
        self.assertEqual(before, semantic_tags.load_dictionary(paths=[path]).fingerprint)
        changed = semantic_tags.load_dictionary([("legacy", "Legacy", ["hint"])], paths=[path]).fingerprint
        self.assertNotEqual(before, changed)
        self.file("sense.json", [self.row(aliases={"en": ["new alias"]})])
        self.assertNotEqual(before, semantic_tags.load_dictionary(paths=[path]).fingerprint)

    def test_cli_outputs_machine_readable_ambiguity_and_errors(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = semantic_tags.main(["замок"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "ambiguous")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = semantic_tags.main(["x", "--dictionary", str(Path(self.tmp.name) / "missing.json")])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "error")

    def test_snapshot_roundtrip_preserves_scoped_resolution_without_live_files(self):
        original = semantic_tags.load_dictionary([
            ("legacy", "A historic topic.", ["historic", "=exact"]),
            ("empty-legacy", "", [])])
        payload = json.loads(json.dumps(original.to_dict()))
        with patch.object(Path, "read_bytes", side_effect=AssertionError("no live reads")):
            restored = semantic_tags.TagDictionary.from_dict(payload)
        self.assertEqual(restored.to_dict(), original.to_dict())
        self.assertEqual(restored.fingerprint, original.fingerprint)
        for raw in ("замок", "door lock", "building", "historic", "unknown"):
            self.assertEqual(restored.resolve(raw).to_dict(), original.resolve(raw).to_dict())
        self.assertEqual(restored.expand_tag("castle"), original.expand_tag("castle"))
        self.assertEqual(restored.resolve("замок", parent="building").canonical_id, "castle")

    def test_snapshot_rejects_bad_version_incomplete_senses_and_malformed_legacy(self):
        baseline = self.dictionary.to_dict()
        bad = []
        for version in (2, "1", True, None):
            bad.append(dict(baseline, version=version))
        bad.append(dict(baseline, senses=[{"id": "castle"}]))
        bad.append(dict(baseline, senses=[baseline["senses"][0]] * 2))
        bad.append(dict(baseline, legacy_vocab=[["new-legacy", "Meaning", []]]))
        bad.append(dict(baseline, legacy_vocab=[["castle", "Meaning", "not-list"]]))
        bad.append(dict(baseline, legacy_vocab=[["castle", "Meaning"]]))
        bad.append(dict(baseline, legacy_vocab=[[" castle ", "Meaning", []]]))
        bad.append(dict(baseline, fingerprint="not-a-digest"))
        bad.append(dict(baseline, legacy_only_ids=["castle"]))
        bad.append(dict(baseline, legacy_only_ids="not-list"))
        for payload in bad:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    semantic_tags.TagDictionary.from_dict(payload)

    def test_new_alias_preserves_legacy_id_and_reports_conflict_after_roundtrip(self):
        dictionary = semantic_tags.load_dictionary([("почта", "Historical project mail.", ["mail"])] )
        self.assertEqual(dictionary.resolve("почта").canonical_id, "почта")
        self.assertEqual(dictionary.resolve("почта").reason, "canonical_id")
        self.assertNotIn("почта", dictionary.expand_tag("message"))
        self.assertEqual(dictionary.legacy_only_ids, frozenset({"почта"}))
        conflict = {"alias": "почта", "proposed_id": "message", "reserved_legacy_id": "почта"}
        self.assertIn(conflict, dictionary.alias_conflicts)
        restored = semantic_tags.TagDictionary.from_dict(json.loads(json.dumps(dictionary.to_dict())))
        self.assertEqual(restored.to_dict(), dictionary.to_dict())
        self.assertEqual(restored.alias_conflicts, dictionary.alias_conflicts)
        self.assertEqual(restored.resolve("почта").canonical_id, "почта")
        self.assertNotIn("почта", restored.expand_tag("message"))
        self.assertEqual(restored.fingerprint, dictionary.fingerprint)

    def test_structured_id_shadow_stays_invalid_even_with_matching_legacy_row(self):
        path = self.file("structured-shadow.json", [self.row("one"),
                    self.row("two", aliases={"en": ["one"]})])
        with self.assertRaisesRegex(ValueError, "shadows canonical ID"):
            semantic_tags.load_dictionary([("one", "Historical meaning.", [])], paths=[path])

    def test_invalid_schema_fails_closed(self):
        for changes in ({"aliases": {"en": "not a list"}}, {"definition": ""},
                        {"broader": "one"}, {"typo": []}, {"id": "two words"}):
            with self.subTest(changes=changes):
                path = self.file("invalid.json", [self.row(**changes)])
                with self.assertRaises(ValueError):
                    semantic_tags.load_dictionary(paths=[path])


if __name__ == "__main__":
    unittest.main()

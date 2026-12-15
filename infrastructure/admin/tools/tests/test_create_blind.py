"""Independent examples derived from the frozen trial packet."""

from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "deploy" / "tools"))
import test_design as d
import test_interval as i


def interval(lower=-9, upper=9):
    return dict(input="n", lower=lower, upper=upper, rejection="unchanged", source="contract")


def rules():
    return [
        dict(id="yes", op="add", source="goal", when=["x"], then="ok"),
        dict(id="no", op="add", source="goal", when=["!x"], then="!ok"),
    ]


class BlindDesign(unittest.TestCase):
    def check_cases(self, result, rows, crossings):
        self.assertEqual([(c["inputs"], c["verdict"]) for c in result["cases"]], rows)
        self.assertCountEqual(
            [(b["input"], b["low"], b["high"]) for b in result["boundaries"]],
            crossings,
        )
        for edge in result["boundaries"]:
            for key in ("low", "high"):
                self.assertIs(type(edge[key]), int)
        for case in result["cases"]:
            if "n" in case["inputs"]:
                self.assertIs(type(case["inputs"]["n"]), int)
        vectors = d.vectors(result)
        self.assertEqual(len(vectors), len(rows))
        for vector, (inputs, verdict) in zip(vectors, rows):
            self.assertEqual(vector["inputs"], inputs)
            self.assertIs(vector["expected"], verdict == "allow")
            if "n" in inputs:
                self.assertIs(type(vector["inputs"]["n"]), int)
                self.assertIs(vector["unchangedOnRejection"], verdict == "deny")
            else:
                for key in inputs:
                    self.assertIs(vector["inputs"][key], inputs[key])

    def test_permission_domain_and_typical(self):
        result = d.derive(["x", "y"], "ok", rules())
        self.assertEqual(result["status"], "specified")
        self.assertEqual(result["unvaried"], ["y"])
        self.check_cases(result, [
            (dict(x=False, y=False), "deny"),
            (dict(x=False, y=True), "deny"),
            (dict(x=True, y=False), "allow"),
            (dict(x=True, y=True), "allow"),
        ], [("x", 0, 2), ("x", 1, 3)])
        for case in result["cases"]:
            self.assertEqual(case["conflicts"], [])
            self.assertEqual(case["derivations"], {"ok": "yes"} if case["inputs"]["x"]
                             else {"!ok": "no"})

    def test_no_vectors_without_decisive_rule(self):
        yes, no = rules()
        for label, policy in [
            ("missing", [yes]),
            ("conflict", [yes, no, dict(no, id="also", when=["x"])]),
            ("constant", [yes, dict(no, then="ok")]),
        ]:
            with self.subTest(label=label):
                result = d.derive(["x", "y"], "ok", policy)
                self.assertEqual(result["status"], "needs-analysis")
                self.assertEqual(d.vectors(result), [])

    def test_nine_boolean_inputs_exceed_limit(self):
        with self.assertRaises(ValueError):
            d.derive(list("xyabcdefg"), "ok", rules())

    def test_closed_ranges_and_typical(self):
        for lo, hi, points, middle in [
            (0, 1, [-1, 0, 1, 2], 0),
            (-9, 9, [-10, -9, -8, 8, 9, 10], 0),
            (-11, -3, [-12, -11, -10, -4, -3, -2], -7),
            (7, 7, [6, 7, 8], 7),
            (1, 2, [0, 1, 2, 3], 1),
        ]:
            with self.subTest(lo=lo, hi=hi):
                spec = interval(lo, hi)
                result = i.derive(spec)
                last = len(points) - 1
                self.check_cases(result, [
                    ({"n": n}, "allow" if lo <= n <= hi else "deny") for n in points
                ], [("n", 0, 1), ("n", last - 1, last)])
                self.assertIs(i.inside(spec, middle), True)
                for n in points:
                    self.assertIs(i.inside(spec, n), lo <= n <= hi)

    def test_invalid_contracts(self):
        limit = 2**53 - 2
        i.validate(interval(-limit, limit))
        for spec in [
            interval(1, 0), interval(False, 1), interval(0, True),
            interval(-limit - 1, 0), interval(0, limit + 1),
            dict(interval(), rejection="clear"),
        ]:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                i.validate(spec)

    def test_widening_revises_expectations(self):
        old = interval(1, 3)
        ref = dict(id="prior", sha256=hashlib.sha256(json.dumps(old).encode()).hexdigest())
        result = i.derive(dict(interval(1, 4), previous=ref), prior=old)
        self.assertEqual(result["revision"]["staleExpectations"], [4])
        self.assertEqual(result["revision"]["newSamples"], [5])

    def test_narrowing_retires_old_samples(self):
        old = interval(0, 100)
        ref = dict(id="prior", sha256=hashlib.sha256(json.dumps(old).encode()).hexdigest())
        result = i.derive(dict(interval(98, 101), previous=ref), prior=old)
        self.assertEqual(result["revision"]["retiredSamples"], [-1, 0, 1])

    def test_observation_requires_boolean_decisions(self):
        for expected, accepted in [(True, True), (True, False), (False, True), (False, False)]:
            with self.subTest(expected=expected, accepted=accepted):
                self.assertIs(i.compare(expected, accepted, b"a", b"a"), expected is accepted)
        for flag in [True, False]:
            for invalid in [int(flag), str(flag)]:
                for pair in [(invalid, flag), (flag, invalid)]:
                    with self.subTest(pair=pair):
                        self.assertIsNone(i.compare(*pair, b"a", b"a"))
        self.assertIsNone(i.compare(True, None, b"a", b"a"))

    def test_rejection_preserves_bytes(self):
        self.assertIs(i.compare(True, True, b"a", b"b"), True)
        self.assertIs(i.compare(False, False, b"", b""), True)
        self.assertIs(i.compare(False, False, b"a", b"b"), False)
        for before, after in [(None, None), (None, b""), (b"", None)]:
            with self.subTest(before=before, after=after):
                self.assertIsNone(i.compare(False, False, before, after))

    def test_rejection_requires_bytes(self):
        for value in [bytearray(b"a"), "a"]:
            for pair in [(value, value), (value, b"a"), (b"a", value)]:
                with self.subTest(pair=pair):
                    self.assertIsNone(i.compare(False, False, *pair))

    def test_rendered_rejection_detects_state_change(self):
        spec = i.derive(interval())
        for case in spec["cases"]:
            self.assertIs(type(case["inputs"]["n"]), int)
        raw = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
        spec["sha256"] = hashlib.sha256(raw).hexdigest()
        proof = dict(status="model-checked", design=spec["sha256"], acceptance=False)
        source = i.render(spec, proof)
        for corrupt in [False, True]:
            with self.subTest(corrupt=corrupt):
                fixture = ModuleType("interval_fixture")
                generated = ModuleType("generated_interval_test")

                def observe(n):
                    accepted = -9 <= n <= 9
                    return accepted, b"a", b"b" if corrupt and not accepted else b"a"

                fixture.observe = observe
                with patch.dict(sys.modules, {"interval_fixture": fixture}):
                    exec(source, generated.__dict__)
                    suite = unittest.TestLoader().loadTestsFromModule(generated)
                    result = unittest.TestResult()
                    suite.run(result)
                self.assertGreater(result.testsRun, 0)
                self.assertEqual(result.errors, [])
                self.assertEqual(result.skipped, [])
                if corrupt:
                    self.assertTrue(result.failures)
                else:
                    self.assertTrue(result.wasSuccessful(), result.failures)

    def test_parent_pinned_to_original_bytes(self):
        spec = interval()
        raw = json.dumps(dict(id="prior", interval=spec)).encode()
        ref = dict(id="prior", sha256=hashlib.sha256(raw).hexdigest())
        source = dict(path="knowledge/assignments/prior.json", sha256=ref["sha256"])
        index = dict(nodes=[dict(id="prior", kind="assignment", source=source)], edges=[])

        def add(key, kind, title):
            index["nodes"].append(dict(id=key, kind=kind, title=title, source=source))

        def link(start, relation, target):
            index["edges"].append(dict(source=start, relation=relation, target=target))

        i.project(spec, "prior", add, link)
        tree = Mock()
        tree.blob.return_value = raw
        self.assertEqual(i.read_parent(tree, "projects/demo/", index, ref), json.loads(raw))
        tree.blob.return_value = raw + b" "
        with self.assertRaises(ValueError):
            i.read_parent(tree, "projects/demo/", index, ref)

    def test_export_validates_both_heads_after_proof(self):
        for changed in [None, "journal", "app"]:
            with self.subTest(changed=changed), TemporaryDirectory() as root:
                self.check_export(Path(root), changed)

    def check_export(self, root, changed):
        paths = {name: root / name for name in ["journal", "app"]}
        for path in paths.values():
            path.mkdir()
        task = Mock()
        task.layout = SimpleNamespace(project="demo", paths=paths)
        task.locked.return_value = nullcontext()
        task.load.return_value = dict(phase="active", products=["app"])
        journal, product, digest = "a" * 40, "b" * 40, "c" * 64
        heads = {paths["journal"]: journal, paths["app"]: product}
        scope = dict(journal=journal, contexts={"app": dict(commit=product)})
        parent = dict(id="prior", sha256="d" * 64)
        saved = dict(i.derive(interval()), contract=dict(parent=parent),
                     products={"app": product}, sha256=digest)

        def proof(task, state, spec):
            if changed:
                heads[paths[changed]] = "e" * 40
            return {}

        with (
            patch("workspace_task.scope", return_value=scope),
            patch("federated_graph_sources.GitTree") as tree,
            patch.object(d, "verify_saved", return_value=saved),
            patch.object(i, "revisions", return_value=[]),
            patch("interval_proof.for_task", side_effect=proof) as prove,
            patch.object(i, "render", return_value="code") as render,
            patch("workspace_layout.git", side_effect=lambda path, *args: heads[Path(path)]),
            patch("workspace_checkpoint.writer", return_value=nullcontext()),
        ):
            tree.return_value.blob.return_value = b'{"edges":[]}'
            if changed:
                with self.assertRaises(d.StaleTestInputs):
                    d.export(task, "count", digest, code=True)
                task.save.assert_not_called()
                render.assert_not_called()
            else:
                self.assertEqual(d.export(task, "count", digest, code=True)["python"], "code")
                task.save.assert_called_once()
            prove.assert_called_once()

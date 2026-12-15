"""Independent examples from docs/development/blind-design.md."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "deploy" / "tools"))
import test_design
import test_interval


def rule(name, premise, conclusion):
    return dict(id=name, op="add", source="contract", when=[premise], then=conclusion)


def interval(lower, upper):
    return dict(input="n", lower=lower, upper=upper, rejection="unchanged", source="contract")


class BlindDesign(unittest.TestCase):
    def crossings(self, result, axes):
        rows = [tuple(case["inputs"][axis] for axis in axes) for case in result["cases"]]
        edges = []
        for edge in result["boundaries"]:
            for index in (edge["low"], edge["high"]):
                self.assertTrue(0 <= index < len(rows))
            edges.append((edge["input"], rows[edge["low"]], rows[edge["high"]]))
        return edges

    def test_signed_axis(self):
        direct = [rule("positive", "x", "permit"), rule("negative", "!x", "!permit")]
        chained = [rule("start", "x", "ready"), rule("finish", "ready", "permit"), direct[1]]
        for axes in (["x", "y"], ["y", "x"]):
            for rules in (direct, chained):
                with self.subTest(axes=axes, rules=rules):
                    result = test_design.derive(axes, "permit", rules)
                    self.assertEqual(result["status"], "specified")
                    self.assertCountEqual(
                        [(c["inputs"], c["verdict"]) for c in result["cases"]],
                        [({"x": False, "y": False}, "deny"), ({"x": False, "y": True}, "deny"),
                         ({"x": True, "y": False}, "allow"), ({"x": True, "y": True}, "allow")],
                    )
                    self.assertCountEqual(self.crossings(result, ["x", "y"]), [
                        ("x", (False, False), (True, False)),
                        ("x", (False, True), (True, True)),
                    ])
                    self.assertEqual(result["unvaried"], ["y"])
                    vectors = test_design.vectors(result)
                    self.assertCountEqual(
                        [(v["inputs"], v["expected"]) for v in vectors],
                        [({"x": x, "y": y}, x) for x in (False, True) for y in (False, True)],
                    )
                    for vector in vectors:
                        for axis in axes:
                            self.assertIs(type(vector["inputs"][axis]), bool)
                        self.assertIs(type(vector["expected"]), bool)
                        self.assertIs(vector["expected"], vector["inputs"]["x"])

    def test_ambiguity(self):
        positive = rule("positive", "x", "permit")
        negative = rule("negative", "!x", "!permit")
        contrary = rule("contrary", "x", "!permit")
        cycle = [rule("forward", "ready", "permit"), rule("back", "permit", "ready")]
        for rules, expected in [
            ([positive], {False: "missing", True: "allow"}),
            ([positive, negative, contrary], {False: "deny", True: "conflict"}),
            (cycle, {False: "missing", True: "missing"}),
        ]:
            with self.subTest(rules=rules):
                result = test_design.derive(["x"], "permit", rules)
                self.assertEqual(result["status"], "needs-analysis")
                self.assertCountEqual([(c["inputs"]["x"], c["verdict"]) for c in result["cases"]],
                                      expected.items())
                self.assertFalse(test_design.vectors(result))

    def test_integer_crossings(self):
        limit = 2**53 - 2
        for lo, hi in [(-9, 9), (5, 5), (-11, -6), (-limit, limit)]:
            with self.subTest(lo=lo, hi=hi):
                result = test_interval.derive(interval(lo, hi))
                samples = [case["inputs"]["n"] for case in result["cases"]]
                self.assertEqual(len(samples), len(set(samples)))
                required = {lo - 1, lo, hi, hi + 1}
                if lo < hi:
                    required.update([lo + 1, hi - 1])
                self.assertTrue(required.issubset(samples))
                for case in result["cases"]:
                    n = case["inputs"]["n"]
                    self.assertIs(type(n), int)
                    self.assertEqual(case["verdict"], "allow" if lo <= n <= hi else "deny")
                vectors = test_design.vectors(result)
                self.assertCountEqual([v["inputs"]["n"] for v in vectors], samples)
                for vector in vectors:
                    accepted = lo <= vector["inputs"]["n"] <= hi
                    self.assertIs(vector["expected"], accepted)
                    self.assertIs(vector["unchangedOnRejection"], not accepted)
                self.assertCountEqual(self.crossings(result, ["n"]), [
                    ("n", (lo - 1,), (lo,)), ("n", (hi,), (hi + 1,)),
                ])

    def test_invalid_rejection(self):
        with self.assertRaises(ValueError):
            test_interval.derive(dict(interval(1, 3), rejection="mutate"))

    def test_invalid_bounds(self):
        unsafe = 2**53 - 1
        for lo, hi in [(5, 4), (True, 3), (-2, False), (-unsafe, 1), (0, unsafe)]:
            with self.subTest(lo=lo, hi=hi), self.assertRaises(ValueError):
                test_interval.derive(interval(lo, hi))

    def test_observation(self):
        original = b"\x00\xff"
        changed = b"\x00\xfe"
        for expected, accepted, after, verdict in [
            (True, True, changed, True),
            (False, False, original, True),
            (False, False, changed, False),
            (True, False, original, False),
            (False, True, original, False),
            (False, None, original, None),
            (False, False, None, None),
        ]:
            with self.subTest(expected=expected, accepted=accepted, after=after):
                self.assertIs(test_interval.compare(expected, accepted, original, after), verdict)
        self.assertIsNone(test_interval.compare(False, False, None, original))

    def test_widen(self):
        prior = interval(1, 3)
        current = interval(1, 4)
        current["previous"] = {"id": "prior", "sha256": "a" * 64}
        result = test_interval.derive(current, prior=prior)
        self.assertEqual(result["revision"]["staleExpectations"], [4])
        self.assertEqual(result["revision"]["newSamples"], [5])
        self.assertEqual(prior, interval(1, 3))
        self.assertEqual(result["revision"]["previous"], {"id": "prior", "sha256": "a" * 64})

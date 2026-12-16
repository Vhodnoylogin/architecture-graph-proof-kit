"""Protocol checks using only frozen inputs and synthetic observations."""
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "infrastructure/deploy/tools"))

import dependency_graph
import test_campaign
import test_create

PACKET = json.loads((ROOT / "docs/development/campaign-packet.json").read_text(encoding="utf-8"))
SOURCE = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 1)\n"


def plan():
    translation = deepcopy(PACKET["assessment"]["translation"])
    data = {k: translation[k] for k in
            ("axioms", "models", "api", "fixture", "facets", "products", "controls")}
    spans = [{k: row[k] for k in ("quote", "models", "intent")} for row in translation["spans"]]
    return dict(data, **translation["roles"], version=3, spans=spans,
                prompt="".join(s["quote"] for s in spans),
                assessment=deepcopy(PACKET["assessment"]["review"]))


def author(status="completed"):
    binding = {"name": "synthetic"}
    reply = dict(output=SOURCE, provenance=dict(status=status))
    with patch("agent_runtime.infer", return_value=reply) as infer:
        code, evidence = test_campaign.local_author(
            deepcopy(PACKET), binding, effort="normal", max_tokens=512, timeout=10)
    return code, evidence, infer, binding


class Protocol(unittest.TestCase):
    def test_uncovered_suffix(self):
        data = plan()
        data["prompt"] += " Preserve the order of all observations."
        with self.assertRaises(ValueError):
            test_campaign.translation(data)

    def test_quote_whitespace(self):
        data = plan()
        second = data["spans"][1]
        self.assertTrue(second["quote"].startswith(" "))
        second["quote"] = "\n" + second["quote"][1:]
        with self.assertRaises(ValueError):
            test_campaign.translation(data)

    def test_typed_axis(self):
        model = plan()["models"]["impact"]
        model["axes"] = {"edge": [1, True]}
        model["rules"] = [
            {"from": "dormant", "when": {"edge": 1}, "to": "dormant", "observe": "ignore"},
            {"from": "dormant", "when": {"edge": True}, "to": "affected", "observe": "reach"},
            {"from": "affected", "when": {}, "to": "affected", "observe": "retain"},
        ]
        model["prior"] = [deepcopy(model["rules"][0])]
        model["typical"] = [{"edge": 1}, {"edge": True}]
        try:
            result = test_campaign.derive(model)
        except ValueError as exc:
            self.fail(f"Distinct axis values 1 and True must be accepted: {exc}")
        rows = [row for row in result["cases"] if row["state"] == "dormant"]
        self.assertEqual([(type(row["inputs"]["edge"]), row["next"], row["verdict"], row["rule"])
                          for row in rows],
                         [(int, "dormant", "ignore", 0), (bool, "affected", "reach", 1)])
        self.assertEqual(result["typical"], [0, 1])
        self.assertEqual(result["crossings"], [{"low": 0, "high": 1, "input": "edge"}])

    def test_freeze(self):
        self.assertEqual(test_create.freeze(plan()), PACKET)

    def test_review_binding(self):
        for change in ("omit", "reorder", "control", "pin", "dispute"):
            with self.subTest(change=change):
                data = plan()
                if change == "omit":
                    data["spans"].pop()
                elif change == "reorder":
                    data["spans"].reverse()
                elif change == "control":
                    data["controls"][PACKET["required"][0]] = "0" * 64
                elif change == "pin":
                    data["products"]["architecture-toolkit"] = "1" * 40
                else:
                    data["assessment"]["reviews"][0]["status"] = "disputed"
                with self.assertRaises(ValueError):
                    test_create.freeze(data)

    def test_author_input(self):
        code, evidence, infer, binding = author()
        self.assertEqual(code.strip(), SOURCE.strip())
        infer.assert_called_once()
        args, kwargs = infer.call_args
        self.assertEqual(args, (binding,))
        settings = dict(kwargs)
        self.assertTrue(settings.pop("system"))
        self.assertEqual(settings, dict(prompt=dependency_graph.compact(PACKET),
                                        effort="normal", max_tokens=512, timeout=10))
        self.assertEqual(evidence["receipt"]["packet"], PACKET["sha256"])
        self.assertEqual(evidence["receipt"]["writer"], PACKET["roles"]["writer"])

    def test_author_incomplete(self):
        with self.assertRaises((ValueError, RuntimeError)):
            author("incomplete")


class Replay(unittest.TestCase):
    def setUp(self):
        self.source, evidence, _, _ = author()
        self.receipt = evidence["receipt"]
        self.key = PACKET["required"][0]
        self.control = PACKET["controls"][self.key]

    def replay(self, expected, variant="fault", stale=False, **changes):
        runs = {}
        for mode, outcome in (("baseline", "pass"), ("fault", "assertion")):
            runs[mode] = dict(packet=PACKET["sha256"], source=self.receipt["source"],
                              control=self.control, variant=mode, obligation=self.key,
                              test="T.test_x", log="a" * 64, reached=True,
                              cleanRun=True, status=outcome)
        runs[variant].update(changes)
        pair = [runs["baseline"], runs["fault"]]
        finding = dict(test="T.test_x", control=self.control, falsePass="example",
                       evidence="0" * 64 if stale else test_create.digest(pair))
        claims = dict(receipt=self.receipt["sha256"], critic=PACKET["roles"]["critic"],
                      findings={self.key: finding})
        seen = []

        def observe(key, control, variant, source):
            self.assertEqual(key, self.key)
            self.assertEqual(control, self.control)
            self.assertEqual(source, self.source)
            seen.append(variant)
            return deepcopy(runs[variant])

        result = test_campaign.replay(deepcopy(PACKET), self.receipt, self.source, claims, observe)
        self.assertIs(result["acceptance"], False)
        self.assertEqual(self.key in result["verified"], expected)
        self.assertEqual(self.key in result["gaps"], not expected)
        if expected:
            self.assertCountEqual(seen, ["baseline", "fault"])
            self.assertEqual(result["verified"][self.key], pair)
        for missing in PACKET["required"][1:]:
            self.assertIn(missing, result["gaps"])

    def test_paired_observation(self):
        self.replay(True)

    def test_unverified(self):
        self.replay(False, stale=True)
        for mode in ("baseline", "fault"):
            for change in (dict(cleanRun=False), dict(reached=False), dict(status="error"),
                           dict(status="pass" if mode == "fault" else "assertion")):
                with self.subTest(mode=mode, change=change):
                    self.replay(False, mode, **change)

    def test_bound_metadata(self):
        for field, value in dict(packet="1"*64, source="2"*64, control="3"*64,
                                 obligation="other", test="T.test_other").items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.replay(False, **{field: value})

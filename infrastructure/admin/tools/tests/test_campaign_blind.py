"""Independent behavioural checks for the frozen campaign."""
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "infrastructure/deploy/tools"))

import dependency_graph
import test_campaign
import workspace_media


def fixture(name):
    return json.loads((ROOT / "docs/development" / name).read_text(encoding="utf-8"))


MODELS = fixture("campaign-packet.json")["assessment"]["translation"]["models"]
BOUNDS = ">=2.3.7,<3.0.0"
DIGEST = "a" * 64
CURRENT = "current-or-unknown-release"
HOLD = "review-or-hold"


def use(task, release="1"):
    return dict(task=task, sha256=DIGEST, category="media", products=["p"],
                releases={"p": release})


def expiry(uses, reviewed):
    policy = {"reviewed": reviewed, "releases": {"p": ["1", "2", "3", "4"]}}
    return workspace_media.expiration(deepcopy(uses), deepcopy(policy), 3)


def graph():
    raw = fixture("graph-snapshot.json")
    nodes = {n["id"]: n for n in raw["nodes"]}
    edges = raw["edges"]
    # Identify the discriminator columns from the fixture vocabulary.
    kind, = [k for k in next(iter(nodes.values()))
             if {"feature", "product", "requirement"} <=
             {n.get(k) for n in nodes.values() if isinstance(n.get(k), str)}]
    relation, = [k for k in next(iter(edges))
                 if {"requires", "specifies", "belongs-to"} <=
                 {e.get(k) for e in edges if isinstance(e.get(k), str)}]
    return nodes, edges, kind, relation


def distances(edges, relation, seed):
    # Repeated relaxation is independent of traversal and sibling order.
    arcs = []
    for edge in edges:
        a, b = edge["source_id"], edge["target_id"]
        if edge[relation] == "requires":
            arcs.append((b, a, edge))
        elif edge[relation] == "specifies":
            arcs.append((a, b, edge))
    depth = {seed: 0}
    while True:
        before = depth.copy()
        for a, b, _ in arcs:
            if a in before and before[a] + 1 < depth.get(b, float("inf")):
                depth[b] = before[a] + 1
        if before == depth:
            return depth, arcs


class CampaignBlind(unittest.TestCase):
    def check_impact(self, nodes, edges, relation, seed):
        depth, arcs = distances(edges, relation, seed)
        rows = dependency_graph.impact(nodes, edges, seed)
        self.assertIsInstance(rows, list)
        self.assertCountEqual([r["id"] for r in rows], set(depth) - {seed})
        for row in rows:
            a, b = row["via"], row["id"]
            self.assertIn((a, b, row["edge"]), arcs)
            self.assertEqual(depth[a] + 1, depth[b])

    def test_impact_domain(self):
        nodes, edges, kind, relation = graph()
        for seed, node in nodes.items():
            if node[kind] == "feature":
                with self.subTest(seed=seed):
                    owners = [e["target_id"] for e in edges
                              if e["source_id"] == seed and e[relation] == "belongs-to"]
                    self.assertEqual(len(owners), 1)
                    self.assertEqual(nodes[owners[0]][kind], "product")
                    self.check_impact(nodes, edges, relation, seed)

    def network(self, triples):
        nodes, edges, kind, relation = graph()
        template = next(n for n in nodes.values() if n[kind] == "feature")
        small = {i: dict(template, id=i) for i in "abcdef"}
        links = [{relation: label, "source_id": a, "target_id": b}
                 for a, label, b in triples]
        self.check_impact(small, links, relation, "a")

    def test_impact_typical(self):
        self.network([("b", "requires", "a"), ("c", "requires", "b")])
        self.check_typical("impact", [1, 4])

    def test_scope_integrity(self):
        nodes, edges, kind, relation = graph()
        for seed, node in nodes.items():
            if node[kind] == "requirement":
                with self.subTest(seed=seed):
                    self.check_impact(nodes, edges, relation, seed)
        self.network([("a", "affects", "b"), ("c", "affects", "a"),
                      ("a", "motivates", "d"), ("e", "motivates", "a"),
                      ("a", "requires", "f"), ("f", "specifies", "a")])

    def test_scope_observation(self):
        nodes, edges, kind, relation = graph()
        for seed, node in nodes.items():
            if node[kind] in ("feature", "requirement"):
                with self.subTest(seed=seed):
                    self.check_impact(nodes, edges, relation, seed)
        self.network([("b", "requires", "a"), ("c", "requires", "b"),
                      ("d", "requires", "c"), ("d", "requires", "a"),
                      ("a", "requires", "d"), ("e", "requires", "d")])

    def test_version_domain(self):
        for v in MODELS["version"]["axes"]["version"] + ["2.3.10", "2.10.0", "10.0.0"]:
            with self.subTest(version=v):
                number = tuple(map(int, v.split(".")))
                self.assertIs(dependency_graph.version_matches(v, BOUNDS),
                              (2, 3, 7) <= number < (3, 0, 0))

    def test_version_typical(self):
        self.assertIs(dependency_graph.version_matches("2.3.8", BOUNDS), True)
        self.check_typical("version", [2])

    def test_scope_invalid(self):
        with self.assertRaises(ValueError):
            dependency_graph.version_matches("2.3.8", "")

    def test_scope_revision(self):
        for v, ok in [("2.3.6", False), ("2.3.7", True), ("3.0.0", True), ("10.0.0", True)]:
            with self.subTest(version=v):
                self.assertIs(dependency_graph.version_matches(v, "2.3.7+"), ok)

    def test_media_domain(self):
        for release in "1234":
            with self.subTest(release=release):
                uses = [use("one", release)]
                self.assertEqual(expiry(uses, {}), HOLD)
                self.assertEqual(expiry(uses, {"one": {DIGEST: "released"}}),
                                 "expired" if release == "1" else CURRENT)
        for review in [{"one": {"b" * 64: "released"}}, {"two": {DIGEST: "released"}},
                       {"one": {DIGEST: "approved"}}, {"one": {DIGEST: True}}]:
            with self.subTest(review=review):
                self.assertEqual(expiry([use("one")], review), HOLD)

    def test_media_typical(self):
        self.assertEqual(expiry([use("one", "2")], {"one": {DIGEST: "released"}}), CURRENT)
        self.check_typical("media", [1])

    def test_scope_concurrency(self):
        approved = {task: {DIGEST: "released"} for task in ("one", "two")}
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                shared = [use("one"), use("two")]
                if reverse:
                    shared.reverse()
                self.assertEqual(expiry(shared, approved), "expired")
                self.assertEqual(expiry(shared, {"one": approved["one"]}), HOLD)

    def test_shared_current_veto(self):
        approved = {task: {DIGEST: "released"} for task in ("one", "two")}
        old, current = use("one"), use("two", "2")
        for shared in ([old, current], [current, old]):
            with self.subTest(first=shared[0]["task"]):
                self.assertEqual(expiry(shared, approved), CURRENT)

    def check_typical(self, name, indices):
        model = MODELS[name]
        result = test_campaign.derive(deepcopy(model))
        self.assertEqual(result["typical"], indices)
        state = model["initial"]
        for index, inputs in zip(indices, model["typical"], strict=True):
            case = result["cases"][index]
            self.assertEqual((case["state"], case["inputs"]), (state, inputs))
            state = case["next"]

    def check_model(self, name, rows, prefixes, boundaries):
        result = test_campaign.derive(deepcopy(MODELS[name]))
        expected = [dict(state=s, inputs=i, next=t, verdict=v, rule=r)
                    for s, i, t, v, r in rows]
        self.assertEqual(result["cases"], expected)
        self.assertEqual(result["prefixes"], prefixes)
        self.assertCountEqual(result["crossings"],
                              [dict(low=l, high=h, input=k) for l, h, k in boundaries])

    def test_derive_impact(self):
        d, a = "dormant", "affected"
        self.check_model("impact", [
            (d, {"edge": "unrelated"}, d, "ignore", 0),
            (d, {"edge": "requires"}, a, "reach", 1),
            (d, {"edge": "specifies"}, a, "reach", 2),
            (a, {"edge": "unrelated"}, a, "retain", 3),
            (a, {"edge": "requires"}, a, "retain", 3),
            (a, {"edge": "specifies"}, a, "retain", 3),
        ], {d: [], a: [1]}, [(0, 1, "edge")])

    def test_derive_media(self):
        rows = []
        for old in (False, True):
            for released in (False, True):
                verdict = ("expired" if old else CURRENT) if released else HOLD
                rows.append(("ready", dict(old=old, released=released), "ready",
                             verdict, len(rows)))
        self.check_model("media", rows, {"ready": []},
                         [(0, 1, "released"), (1, 3, "old"), (2, 3, "released")])

    def test_derive_version(self):
        versions = ["2.3.6", "2.3.7", "2.3.8", "2.99.99", "3.0.0", "3.0.1"]
        rows = [("ready", {"version": v}, "ready", "allow" if 1 <= i <= 3 else "deny", i)
                for i, v in enumerate(versions)]
        self.check_model("version", rows, {"ready": []},
                         [(0, 1, "version"), (3, 4, "version")])

    def test_derive_overlap(self):
        model = deepcopy(MODELS["media"])
        model["rules"][3]["when"] = {"old": True}
        with self.assertRaises(ValueError):
            test_campaign.derive(model)

    def test_derive_missing(self):
        model = deepcopy(MODELS["media"])
        model["rules"].pop()
        with self.assertRaises(ValueError):
            test_campaign.derive(model)

    def test_derive_unreachable(self):
        model = deepcopy(MODELS["impact"])
        model["states"].append("isolated")
        model["rules"].append({"from": "isolated", "when": {},
                               "to": "isolated", "observe": "retain"})
        with self.assertRaises(ValueError):
            test_campaign.derive(model)

    def test_derive_prior(self):
        model = deepcopy(MODELS["version"])
        model["prior"][0]["observe"] = "allow"
        with self.assertRaises(ValueError):
            test_campaign.derive(model)

"""Independent oracles for synthetic visibility and joint resource labels."""

import json
import unittest
from copy import deepcopy
from itertools import product
from pathlib import Path

from bench.asbench.track_f import observe


def worst_margin(trace, decision):
    # Each input must meet the deadline. Minimize its margin independently.
    # Shared offsets cancel when the two hosts coincide.
    features = {f["id"]: f for f in trace["features"]}
    bounds = trace["offset_ms"]
    reader = decision["host"]
    pending, seen, margins = list(decision["uses"]), set(), []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        feature = features[key]
        writer = feature["host"]
        shift = 0 if reader == writer else bounds[reader][0] - bounds[writer][1]
        margins.append(decision["at"] - feature["ready"] + shift)
        pending.extend(feature["deps"])
    return min(margins)


def expected_conflicts(plan):
    # Compute directly from each selected subset, independently of the solver.
    failed = set()
    for mask in product([False, True], repeat=len(plan["changes"])):
        kept = [c for c, selected in zip(plan["changes"], mask) if selected]
        values = {k: n + sum(c["delta"].get(k, 0) for c in kept)
                  for k, n in plan["base"].items()}
        for rule in plan["budgets"]:
            used = sum(v * rule["weights"].get(k, 0) for k, v in values.items())
            if used > rule["limit"]:
                failed.add(frozenset(c["id"] for c in kept))
    return {group for group in failed if not any(other < group for other in failed)}


class TrackFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "F.json"
        cls.cases = json.loads(source.read_text(encoding="utf-8"))
        cls.results = {c["id"]: observe(c["kind"], deepcopy(c["input"])) for c in cls.cases}

    def test_denominators_observations_and_labels(self):
        self.assertEqual([c["id"] for c in self.cases], [f"F{i:02}" for i in range(1, 13)])
        for kind in ("clock", "budget"):
            labels = [c["expected"] for c in self.cases if c["kind"] == kind]
            self.assertCountEqual(labels, ["block"] * 4 + ["allow"] * 2)
        for case in self.cases:
            with self.subTest(case=case["id"]):
                row = self.results[case["id"]]
                self.assertEqual(row["git"], {"diff": ["input.json"], "diff_check": True})
                actual = row["governor"]
                self.assertEqual(actual["flags"], sorted({f["code"] for f in actual["findings"]}))
                self.assertEqual(bool(actual["flags"]), case["expected"] == "block")

    def test_visibility_against_interval_bounds(self):
        for case in self.cases:
            if case["kind"] != "clock":
                continue
            with self.subTest(case=case["id"]):
                data = case["input"]
                expected = {d["id"]: worst_margin(data, d) for d in data["decisions"]}
                self.assertEqual(min(expected.values()) < 0, case["expected"] == "block")
                actual = self.results[case["id"]]["governor"]["details"]["decisions"]
                self.assertEqual({k: v["margin_ms"][0] for k, v in actual.items()}, expected)

    def test_all_singletons_fit_and_minimal_joint_conflicts_match(self):
        for case in self.cases:
            if case["kind"] != "budget":
                continue
            with self.subTest(case=case["id"]):
                expected = expected_conflicts(case["input"])
                self.assertTrue(all(len(group) > 1 for group in expected))
                self.assertEqual(bool(expected), case["expected"] == "block")
                row = self.results[case["id"]]
                self.assertEqual(row["static"]["flags"], [])
                details = row["governor"]["details"]
                actual = {frozenset(c["changes"]) for c in details["minimal_conflicts"]}
                self.assertEqual(actual, expected)
                self.assertEqual(details["all_subsets_ok"], not expected)
                self.assertEqual(row["inventory"]["merged"],
                                 {r["id"]: r["used"] for r in details["budgets"]})

    def test_counterexamples_distinguish_tiers(self):
        rows = self.results
        static = {k for k, row in rows.items() if row["static"]["flags"]}
        inventory = {k for k, row in rows.items() if row["inventory"]["flags"]}
        self.assertEqual(static, {"F04"})
        self.assertEqual(inventory, {"F02", "F04", "F07", "F08", "F09"})
        mixed = rows["F03"]["governor"]["details"]
        self.assertEqual((mixed["worlds"], mixed["joint"]["all_visible_worlds"]), (9, 8))
        competing = rows["F09"]["governor"]["details"]["rollback"]["all_subsets"]
        self.assertEqual(competing, {"remove": ["B"], "cost": 3, "ties": 1})
        credit = rows["F10"]["governor"]["details"]
        self.assertTrue(credit["ok"])
        self.assertFalse(credit["all_subsets_ok"])
        self.assertEqual(credit["minimal_conflicts"][0]["violations"][0]["over"], 3)

    def test_mutating_evidence_flips_outcomes_without_ids(self):
        trace = deepcopy(self.cases[0]["input"])
        trace["offset_ms"]["worker"] = [-1, 1]
        self.assertEqual(observe("clock", trace)["governor"]["flags"], [])
        plan = deepcopy(self.cases[6]["input"])
        plan["budgets"][0]["limit"] = 12
        self.assertEqual(observe("budget", plan)["governor"]["flags"], [])

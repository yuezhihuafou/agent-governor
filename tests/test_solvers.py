"""Synthetic traces and independent small-instance checks for both solvers."""

import random
import unittest
from copy import deepcopy
from itertools import combinations

from agent_governor import asof, budget


def trace():
    return {
        "offset_ms": {"ref": [0, 0], "worker": [-1, 1]},
        "features": [
            {"id": "input", "host": "worker", "event": 7, "ready": 10, "deps": []},
            {"id": "cache", "host": "ref", "event": 8, "ready": 9, "deps": ["input"]},
            {"id": "signal", "host": "ref", "event": 8, "ready": 11, "deps": []},
        ],
        "decisions": [
            {"id": "read", "host": "ref", "at": 10, "uses": ["cache"]},
            {"id": "write", "host": "worker", "at": 10, "uses": ["signal"]},
        ],
    }


class AsOfTests(unittest.TestCase):
    def test_shared_offsets_and_indirect_visibility(self):
        result = asof.analyze(trace())
        details = result["details"]
        self.assertEqual(details["worlds"], 3)
        self.assertEqual(details["joint"], {
            "incompatible_pairs": [["read", "write"]],
            "min_visible": 1, "max_visible": 1, "all_visible_worlds": 0,
        })
        self.assertEqual(details["decisions"]["read"], {
            "status": "mixed", "margin_ms": [-1, 1], "visible_count": 2,
            "event_only_count": 3, "worst_path": ["read", "cache", "input"],
            "pass_offset": {"ref": 0, "worker": -1}, "fail_offset": {"ref": 0, "worker": 1},
        })
        self.assertEqual([f["code"] for f in result["findings"]],
                         ["ASOF_UNCERTAIN", "ASOF_UNCERTAIN", "ASOF_INCOMPATIBLE"])

    def test_never_visible_does_not_create_incompatible_pair(self):
        data = trace()
        data["features"][0]["ready"] = 12
        result = asof.analyze(data)
        self.assertIn({"code": "ASOF_FUTURE", "decision": "read"}, result["findings"])
        self.assertIsNone(result["details"]["decisions"]["read"]["pass_offset"])
        self.assertEqual(result["details"]["joint"]["incompatible_pairs"], [])

    def test_shared_clock_and_max_worlds(self):
        data = trace()
        data["decisions"] = [{"id": "read", "host": "worker", "at": 10, "uses": ["input"]}]
        data["offset_ms"]["worker"] = [-2048, 2047]
        result = asof.analyze(data)
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["details"]["joint"]["all_visible_worlds"], 4096)
        self.assertEqual(result["details"]["decisions"]["read"]["margin_ms"], [0, 0])

    def test_diamond_lexical_tie_and_input_order(self):
        data = trace()
        data["offset_ms"]["worker"] = [0, 0]
        data["features"].append(dict(data["features"][1], id="copy"))
        data["decisions"][0]["uses"] = ["copy", "cache", "input"]
        original = asof.analyze(data)
        data["features"].reverse()
        data["decisions"].reverse()
        self.assertEqual(asof.analyze(data), original)
        self.assertEqual(original["details"]["decisions"]["read"]["worst_path"],
                         ["read", "cache", "input"])

    def test_bad_trace_is_rejected(self):
        for edit in (
            {"event": 12}, {"event": False}, {"ready": 3.0}, {"host": "unknown"},
            {"deps": ["input"]}, {"deps": ["cache"]}, {"deps": ["missing"]},
            {"deps": ["signal", "signal"]}, {"more": 1}, {"id": "cache"},
        ):
            data = trace()
            data["features"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                asof.analyze(data)
        for offsets in ([0, 4096], [1, -1], [False, 0], [0.0, 0], [0], None):
            data = trace()
            data["offset_ms"]["worker"] = offsets
            with self.subTest(offsets=offsets), self.assertRaises(ValueError):
                asof.analyze(data)
        for edit in ({"decisions": []}, {"features": {}}, {"offset_ms": {"ref": [1, 1]}}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                asof.analyze(trace() | edit)


def scenario():
    return {
        "base": {"a": 0, "b": 0, "c": 0, "d": 2},
        "budgets": [{"id": "queue", "limit": 6, "weights": dict.fromkeys("abcd", 1)}],
        "changes": [
            {"id": k, "cost": cost, "delta": {k: 2 if k != "d" else -2}}
            for k, cost in zip("abcd", (2, 1, 1, 3))
        ],
    }


class BudgetTests(unittest.TestCase):
    def test_credit_masks_a_minimal_failure(self):
        data = scenario()
        result = budget.analyze(data)
        self.assertEqual(result["findings"], [{"code": "BUDGET_MUS", "changes": list("abc")}])
        report = result["details"]
        self.assertEqual(report["subsets"], 16)
        self.assertTrue(report["ok"])
        self.assertFalse(report["all_subsets_ok"])
        self.assertEqual(report["minimal_conflicts"][0]["violations"], [
            {"id": "queue", "used": 8, "limit": 6, "over": 2},
        ])
        self.assertEqual(report["rollback"], {
            "current": {"remove": [], "cost": 0, "ties": 1},
            "all_subsets": {"remove": ["b"], "cost": 1, "ties": 2},
        })
        data["changes"].reverse()
        self.assertEqual(budget.analyze(data), result)

    def test_empty_and_boundary(self):
        data = scenario()
        data["changes"] = []
        self.assertEqual(budget.analyze(data)["details"]["subsets"], 1)
        data["changes"] = scenario()["changes"][:2]
        self.assertEqual(budget.analyze(data)["findings"], [])

    def test_bad_budgets_are_rejected(self):
        for edit in (
            {"delta": {"a": -1}}, {"delta": {"b": 2}}, {"delta": {"a": 0}},
            {"delta": []}, {"delta": {"z": 2}}, {"cost": False}, {"cost": 0},
            {"cost": 5.0}, {"id": "b"}, {"extra": 1},
        ):
            data = scenario()
            data["changes"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                budget.analyze(data)
        for edit in ({"weights": {"a": 0}}, {"weights": {"q": 1}}, {"limit": 1}):
            data = scenario()
            data["budgets"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                budget.analyze(data)

    def test_exhaustive_cross_check(self):
        # Rebuild each configuration key by key. Check every proper subset
        # directly, independently of the solver's propagation and projections.
        rng = random.Random(712)
        names = "abcde"
        subs = [set(combo) for n in range(6) for combo in combinations(names, n)]
        for case in range(30):
            data = {"base": dict.fromkeys(names, 2), "changes": [], "budgets": []}
            for key in names:
                delta = rng.choice((-2, -1, 1, 2, 3))
                data["changes"].append({"id": key, "delta": {key: delta}, "cost": rng.randint(1, 4)})
            for key in "xy":
                weights = {k: rng.randint(1, 3) for k in names}
                limit = sum(weights.values()) * 2 + rng.randint(0, 8)
                data["budgets"].append({"id": key, "weights": weights, "limit": limit})
            bad = []
            for chosen in subs:
                config = deepcopy(data["base"])
                for row in data["changes"]:
                    if row["id"] in chosen:
                        config[row["id"]] += row["delta"][row["id"]]
                if any(sum(config[k] * r["weights"][k] for k in names) > r["limit"]
                       for r in data["budgets"]):
                    bad.append(chosen)

            actual = budget.analyze(data)["details"]
            expected = [sorted(x) for x in bad if not any(y < x for y in bad)]
            self.assertEqual([x["changes"] for x in actual["minimal_conflicts"]], expected, case)
            for goal in ("current", "all_subsets"):
                plans = []
                for kept in subs:
                    if kept in bad or (goal == "all_subsets" and any(y <= kept for y in bad)):
                        continue
                    remove = sorted(set(names) - kept)
                    cost = sum(row["cost"] for row in data["changes"] if row["id"] in remove)
                    plans.append((cost, len(remove), remove))
                best = min(plans)
                ties = sum(p[:2] == best[:2] for p in plans)
                self.assertEqual(actual["rollback"][goal],
                                 {"remove": best[2], "cost": best[0], "ties": ties}, case)

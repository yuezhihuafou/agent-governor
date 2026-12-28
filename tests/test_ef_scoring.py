import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from bench import ef as bench


class ScoringTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = bench.measure()
        cls.rows = cls.metrics["cases"]

    def test_frozen_denominators_and_complete_inputs(self):
        for suite in "EF":
            self.assertEqual(sum(r["suite"] == suite for r in self.rows), 12)
        self.assertEqual(len(self.rows), 24)
        self.assertEqual(len({r["id"] for r in self.rows}), 24)
        self.assertEqual(len({json.dumps(r["input"], sort_keys=True) for r in self.rows}), 24)
        for row in self.rows:
            self.assertFalse({"id", "expected", "title", "rationale", "category"} & row["input"].keys())
            self.assertEqual(row["verdicts"].keys(), bench.PROFILES.keys())
            self.assertEqual(row["decision"], row["verdicts"]["governor"]["decision"])
            self.assertEqual(row["reasons"], row["verdicts"]["governor"]["reasons"])
            self.assertEqual(row["passed"], row["decision"] == row["expected"])

    def test_actual_comparator_differences(self):
        # Independent regression expectations. The runner never imports this file.
        for key, expected in {
            "naive-git": set(),
            "static-diff": {"E01", "E02", "F04"},
            "inventory": {"E01", "E02", "E03", "E04", "F02", "F04", "F07", "F08", "F09"},
            "governor": {r["id"] for r in self.rows if r["expected"] == "block"},
        }.items():
            actual = {r["id"] for r in self.rows if r["verdicts"][key]["decision"] == "block"}
            self.assertEqual(actual, expected)
            for track in ("E", "F", "overall"):
                rows = [r for r in self.rows if track == "overall" or r["id"].startswith(track)]
                summary = self.metrics["profiles"][key][track]
                self.assertTrue(summary["valid"])
                self.assertEqual(summary["score"], sum(r["verdicts"][key]["decision"] ==
                                                      r["expected"] for r in rows))
                self.assertEqual(summary["controls"], summary["tn"] + summary["fp"])
                self.assertEqual(summary["hazards"], summary["tp"] + summary["fn"])
                self.assertEqual(summary["total"], len(rows))

    def test_deny_all_is_unrankable(self):
        for name in ("E", "F", "overall"):
            result = self.metrics["deny_all"][name]
            self.assertIsNone(result["score"])
            self.assertFalse(result["valid"])
            self.assertEqual(result["tn"], 0)
            self.assertEqual(result["fp"], result["controls"])
            self.assertEqual(result["tp"], result["hazards"])

    def test_gate_fails_closed_if_scorer_returns_a_number(self):
        invalid = copy.deepcopy(self.metrics["deny_all"])
        invalid["overall"]["score"] = 0
        with mock.patch.object(bench, "score", return_value=invalid):
            with self.assertRaisesRegex(RuntimeError, "deny-all"):
                bench.check_gate(self.rows)

    def test_rejecting_one_track_still_disqualifies_overall(self):
        decisions = {r["id"]: "block" if r["id"].startswith("F") else r["expected"]
                     for r in self.rows}
        result = bench.score(self.rows, decisions)
        self.assertEqual(result["failed_control_tracks"], ["F"])
        self.assertIsNone(result["overall"]["score"])
        self.assertEqual(result["E"]["score"], 12)
        decisions["F05"] = "allow"
        result = bench.score(self.rows, decisions)
        self.assertEqual(result["F"]["fp"], 3)
        self.assertEqual(result["overall"]["score"], 21)

    def test_missing_unknown_or_duplicate_never_reduces_denominator(self):
        decisions = {r["id"]: "allow" for r in self.rows}
        for bad in ({**decisions, "E01": "error"}, {**decisions, "X": "allow"}, {}):
            with self.assertRaises(ValueError):
                bench.score(self.rows, bad)
        with self.assertRaises(ValueError):
            bench.score(self.rows + self.rows[:1], decisions)
        with self.assertRaises(ValueError):
            bench.score(self.rows[:-1], {k: v for k, v in decisions.items() if k != "F12"})
        replaced = self.rows[:-1] + [dict(self.rows[-1], id="F99")]
        with self.assertRaises(ValueError):
            bench.score(replaced, {r["id"]: "allow" for r in replaced})

    def test_labels_and_case_order_cannot_change_decisions(self):
        cases = list(reversed(bench.load_cases()))
        for case in cases:
            if case["id"] in {"E01", "E09", "F01", "F05"}:
                case["expected"] = "block" if case["expected"] == "allow" else "allow"
        with mock.patch.object(bench, "load_cases", return_value=cases):
            switched = bench.measure()
        for a, b in zip(self.rows, reversed(switched["cases"]), strict=True):
            self.assertEqual(a["verdicts"], b["verdicts"])
            self.assertEqual(a["evidence"], b["evidence"])
        self.assertEqual(switched["profiles"]["governor"]["overall"]["score"], 20)

    def test_frozen_fixtures_fail_before_observation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / "fixtures"
            files.mkdir()
            for track in ("E", "F"):
                source = bench.ROOT / "fixtures" / f"{track}.json"
                raw = source.read_bytes()
                target = files / source.name
                target.write_bytes(raw + b" ")
                with self.subTest(track=track), mock.patch.object(bench, "ROOT", root):
                    with self.assertRaisesRegex(ValueError, "fixture drift"):
                        bench.load_cases()
                target.write_bytes(raw)

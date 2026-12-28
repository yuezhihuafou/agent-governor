"""Counterexamples for visibility under a shared, fixed clock assignment."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class AuditTests(unittest.TestCase):
    def setUp(self):
        from asof.audit import audit

        self.audit = audit
        self.data = read_json("examples/fork.json")

    def test_main_25_worlds(self):
        result = self.audit(read_json("examples/main.json"))
        self.assertEqual(result["worlds"], 25)
        self.assertEqual(result, read_json("tests/golden/main.json"))

    def test_A_direct_event_passes_all_25_but_dependencies_only_15(self):
        row = self.audit(read_json("examples/main.json"))["decisions"]["A"]
        self.assertEqual((row["event_only_count"], row["visible_count"]), (25, 15))
        self.assertEqual(row["worst_path"], ["A", "pose", "raw"])

    def test_small_examples(self):
        shared = self.audit(read_json("examples/shared-clock.json"))
        self.assertEqual(shared["decisions"]["read"]["margin_ms"], [0, 0])
        self.assertEqual(shared["joint"]["all_visible_worlds"], 11)
        together = self.audit(read_json("examples/all-visible.json"))
        self.assertEqual(together["joint"]["all_visible_worlds"], 9)
        leak = self.audit(read_json("examples/indirect-leak.json"))["decisions"]["pick"]
        self.assertEqual(leak["margin_ms"], [-7, -5])
        self.assertEqual(leak["worst_path"], ["pick", "view", "mask", "pixels"])
        self.assertEqual((leak["visible_count"], leak["event_only_count"]), (0, 3))

    def test_fork_golden_and_A_event_vs_dependencies(self):
        def row(status, count, margins, path, first_pass, first_fail):
            def offset(cam):
                return None if cam is None else {"cam": cam, "ref": 0}

            return {
                "status": status, "visible_count": count, "event_only_count": 5,
                "margin_ms": margins, "worst_path": path,
                "pass_offset": offset(first_pass), "fail_offset": offset(first_fail),
            }

        self.assertEqual(self.audit(self.data), {
            "worlds": 5,
            "decisions": {
                "A": row("mixed", 3, [-2, 2], ["A", "pose", "raw"], -2, 1),
                "B": row("mixed", 2, [-3, 1], ["B", "note"], 1, -2),
                "C": row("always", 5, [23, 23], ["C", "early"], -2, None),
                "D": row("never", 0, [-8, -8], ["D", "label"], None, -2),
            },
            "joint": {
                "min_visible": 2, "max_visible": 2, "all_visible_worlds": 0,
                "incompatible_pairs": [["A", "B"]],
            },
        })

    def test_note_ready_at_100_allows_both_at_zero(self):
        self.data["features"][2]["ready"] = 100
        result = self.audit(self.data)
        self.assertEqual(result["decisions"]["B"]["pass_offset"], {"cam": 0, "ref": 0})
        self.assertEqual(result["decisions"]["D"]["status"], "never")
        self.assertEqual(result["joint"], {
            "min_visible": 2, "max_visible": 3, "all_visible_worlds": 0,
            "incompatible_pairs": [],
        })
        self.data["offset_ms"]["cam"] = [0, 0]
        self.data["decisions"].pop()
        self.assertEqual(self.audit(self.data)["joint"]["all_visible_worlds"], 1)

    def test_same_host_at_ready_inclusive(self):
        self.data["decisions"].append({"id": "E", "host": "cam", "at": 100, "uses": ["raw"]})
        row = self.audit(self.data)["decisions"]["E"]
        self.assertEqual((row["visible_count"], row["margin_ms"]), (5, [0, 0]))

    def test_nested_event_is_ignored_but_readiness_propagates(self):
        raw, pose, _, early, _ = self.data["features"]
        raw["event"] = raw["ready"]
        early["deps"] = [pose["id"]]
        decisions = self.audit(self.data)["decisions"]
        self.assertEqual(decisions["C"]["worst_path"], ["C", "early", "pose", "raw"])
        self.assertEqual(decisions["C"]["event_only_count"], 5)
        self.assertEqual(decisions["C"]["visible_count"], 3)

    def test_sorted_host_witness_and_latest_direct_event(self):
        self.data["offset_ms"] = {"ref": [0, 0], "z": [0, 1], "cam": [0, 1]}
        raw, _, note, *_ = self.data["features"]
        raw["event"] = 100
        note.update(host="z", event=100, ready=100)
        self.data["decisions"] = [{"id": "X", "host": "ref", "at": 100, "uses": ["raw", "note"]}]
        row = self.audit(self.data)["decisions"]["X"]
        self.assertEqual(row["fail_offset"], {"cam": 0, "ref": 0, "z": 1})
        self.assertEqual(row["event_only_count"], 1)
        self.assertEqual(row["visible_count"], 1)
        self.assertEqual(row["worst_path"], ["X", "note"])

    def test_path_ties_and_input_order_do_not_change_result(self):
        raw, pose, note, early, _ = self.data["features"]
        self.data["offset_ms"]["cam"] = [1, 1]
        pose["deps"] = [raw["id"], note["id"]]
        early.update(ready=101, deps=["raw"])
        self.data["decisions"][1]["uses"] = ["pose", "early"]
        saved = deepcopy(self.data)
        result = self.audit(self.data)
        self.assertEqual(saved, self.data)
        self.assertEqual(result["decisions"]["A"]["worst_path"], ["A", "pose", "note"])
        self.assertEqual(result["decisions"]["B"]["worst_path"], ["B", "early"])
        self.data["offset_ms"] = dict(reversed(self.data["offset_ms"].items()))
        pose["deps"].reverse()
        self.data["decisions"][1]["uses"].reverse()
        self.data["features"].reverse()
        self.data["decisions"].reverse()
        self.assertEqual(self.audit(self.data), result)

    def test_equal_worst_margin_across_worlds_uses_smallest_path(self):
        # raw always matches the decision clock. Only in the last world
        # does note tie it and win lexicographically.
        self.data["features"][0].update(host="ref", ready=100)
        self.data["features"][2].update(host="cam", ready=98)
        self.data["decisions"] = [
            {"id": "read", "host": "ref", "at": 100, "uses": ["raw", "note"]}
        ]
        row = self.audit(self.data)["decisions"]["read"]
        self.assertEqual(row["margin_ms"], [0, 0])
        self.assertEqual(row["worst_path"], ["read", "note"])

    def test_sorted_incompatible_pairs_exclude_never(self):
        a, b, _, _ = self.data["decisions"]
        self.data["decisions"].extend([dict(b, id="F"), dict(a, id="E")])
        self.assertEqual(self.audit(self.data)["joint"]["incompatible_pairs"],
                         [["A", "B"], ["A", "F"], ["B", "E"], ["E", "F"]])

    def test_world_limit_is_inclusive(self):
        self.data["offset_ms"]["cam"] = [0, 4095]
        self.assertEqual(self.audit(self.data)["worlds"], 4096)
        self.data["offset_ms"]["cam"] = [0, 4096]
        with self.assertRaises(ValueError):
            self.audit(self.data)
        self.data["offset_ms"] = {"ref": [0, 0], "cam": [0, 15], "y": [1, 16], "x": [1, 16]}
        self.assertEqual(self.audit(self.data)["worlds"], 4096)
        self.data["offset_ms"]["x"] = [1, 17]
        with self.assertRaises(ValueError):
            self.audit(self.data)

    def test_large_diamond_dag_and_size_limits(self):
        # Each node depends on its two predecessors. Paths grow exponentially.
        features = [
            {"id": f"f{i}", "host": "ref", "event": 0, "ready": 64 - i,
             "deps": [f"f{j}" for j in range(max(0, i - 2), i)]}
            for i in range(64)
        ]
        decisions = [{"id": f"d{i}", "host": "ref", "at": 64, "uses": ["f63"]}
                     for i in range(32)]
        data = {"offset_ms": {"ref": [0, 0]}, "features": features, "decisions": decisions}
        self.assertEqual(self.audit(data)["joint"]["min_visible"], 32)
        for rows in (features, decisions):
            rows.append(dict(rows[0], id="extra"))
            with self.assertRaises(ValueError):
                self.audit(data)
            rows.pop()

    def test_integer_bounds_and_distinct_id_namespaces(self):
        limit = 10**9
        name = "a" + "_1-" * 10 + "Z"
        data = {
            "offset_ms": {"ref": [0, 0], name: [-limit, -limit]},
            "features": [{"id": name, "host": name, "event": -limit, "ready": -limit, "deps": []}],
            "decisions": [{"id": name, "host": "ref", "at": limit, "uses": [name]}],
        }
        self.assertEqual(self.audit(data)["decisions"][name]["margin_ms"], [3 * limit] * 2)

    def test_cycles_even_outside_declared_uses(self):
        self.data["features"][0]["deps"] = ["pose"]
        self.data["decisions"] = self.data["decisions"][1:]
        with self.assertRaises(ValueError):
            self.audit(self.data)
        self.data["features"][0]["deps"] = ["raw"]
        with self.assertRaises(ValueError):
            self.audit(self.data)

    def test_missing_and_extra_fields(self):
        for path in ((), ("features", 0), ("decisions", 0)):
            for key in (self.data if not path else self.data[path[0]][0]).keys() | {"extra"}:
                with self.subTest(path=path, key=key):
                    data = deepcopy(self.data)
                    record = data if not path else data[path[0]][0]
                    if key == "extra":
                        record[key] = None
                    else:
                        del record[key]
                    with self.assertRaises(ValueError):
                        self.audit(data)

    def test_invalid_types_names_references_and_times(self):
        cases = {
            "offset_ms": [None, [], {}, {"cam": [0, 0]}, {"ref": [0, 1], "cam": [0, 0]},
                          {"ref": [0, 0], "cam": [0, 0], "_x": [0, 0]},
                          dict.fromkeys(("ref", "cam", "x", "y", "z"), [0, 0])],
            "offset_ms.cam": [1, {}, [], [0], [0, 0, 0], [1, 0], [False, 0],
                              [0, 1.0], [0, "1"], [10**9 + 1] * 2, [-10**9 - 1] * 2],
            "features": [[], {}, [None]],
            "features.0.id": ["pose", True, [], "é", "abc\n", "A" * 33],
            "features.0.host": ["missing", None, []],
            "features.0.deps": ["pose", ["missing"], [None], [[]], ["early", "early"]],
            "features.0.event": [101, -10**9 - 1, True, 90.0, "90"],
            "features.0.ready": [10**9 + 1, None, 100.0, False],
            "decisions": [[], None, [[]]],
            "decisions.0.id": ["", "B", "1x", "a.b", None],
            "decisions.0.host": ["missing", []],
            "decisions.0.uses": [[], "pose", {}, ["missing"], ["pose", "pose"], [{}]],
            "decisions.0.at": [True, 1.0, None, "1", 10**9 + 1, -10**9 - 1],
        }
        for path, values in cases.items():
            for value in values:
                with self.subTest(path=path, value=value):
                    data = deepcopy(self.data)
                    record = data
                    *steps, key = path.split(".")
                    for step in steps:
                        record = record[int(step) if step.isdigit() else step]
                    record[key] = value
                    with self.assertRaises(ValueError):
                        self.audit(data)

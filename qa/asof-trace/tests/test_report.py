"""Check the offline report against a separate, fixed-offset audit per world."""

import itertools
import json
from pathlib import Path
import unittest

from asof.audit import audit
from asof.report import render


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DATA_TAG = '<script id="trace-data" type="application/json">'


class ReportTests(unittest.TestCase):
    def check_worlds(self, trace):
        html = render(trace)
        self.assertEqual(html.count(DATA_TAG), 1)
        payload = json.loads(html.split(DATA_TAG)[1].split("</script>")[0])
        self.assertEqual(payload["trace"], trace)
        self.assertEqual(payload["summary"], audit(trace))
        paths = payload["paths"]
        self.assertEqual(len(paths), len(set(map(tuple, paths))))

        features = {f["id"]: f for f in trace["features"]}
        bounds = trace["offset_ms"]
        hosts = sorted(bounds)
        offsets = itertools.product(*(range(bounds[h][0], bounds[h][1] + 1) for h in hosts))
        for world, values in zip(payload["worlds"], offsets, strict=True):
            offset = dict(zip(hosts, values))
            with self.subTest(offset=offset):
                self.assertEqual(world["offset"], offset)
                fixed = {h: [v, v] for h, v in offset.items()}
                pinned = audit(dict(trace, offset_ms=fixed))
                self.assertEqual(world["visible"], pinned["joint"]["min_visible"])
                self.assertEqual(world["decisions"].keys(), pinned["decisions"].keys())
                for decision in trace["decisions"]:
                    key = decision["id"]
                    row = pinned["decisions"][key]
                    at = decision["at"] + offset[decision["host"]]
                    direct = (features[f] for f in decision["uses"])
                    event = max(f["event"] + offset[f["host"]] for f in direct)
                    margin = row["margin_ms"][0]
                    self.assertEqual(world["decisions"][key], {
                        "at": at, "event": event, "ready": at - margin, "margin": margin,
                        "path": paths.index(row["worst_path"]),
                    })

    def test_distributed_demo_is_reproducible(self):
        data = json.loads((EXAMPLES / "main.json").read_bytes())
        saved = (EXAMPLES.parent / "asof-demo.html").read_bytes()
        self.assertEqual(saved, render(data).encode("utf-8"))

    def test_each_valid_example(self):
        for path in sorted(EXAMPLES.glob("*.json")):
            if path.name != "cycle.json":
                with self.subTest(example=path.name):
                    self.check_worlds(json.loads(path.read_bytes()))

    def test_four_clocks_changing_bottleneck_and_direct_event(self):
        trace = json.loads((EXAMPLES / "main.json").read_bytes())
        trace["offset_ms"]["imu"] = [-1, 1]
        raw, pose, note, *_ = trace["features"]
        note.update(host="aux", event=100)
        pose.update(host="imu", deps=["raw", "note"])
        trace["decisions"][1]["uses"] = [raw["id"], note["id"]]
        self.check_worlds(trace)

    def test_offline_and_reject_script_injection(self):
        trace = json.loads((EXAMPLES / "fork.json").read_bytes())
        html = render(trace).lower()
        self.assertNotRegex(html, r'<(?:script|img|iframe|link)\b[^>]*\b(?:src|href)\s*=')
        self.assertNotRegex(html, r'@import|url\(\s*["\x27]?https?://|\b(?:fetch|xmlhttprequest|websocket)\s*\(')
        trace["decisions"][0]["id"] = "</script><script>alert(1)</script>"
        with self.assertRaises(ValueError):
            render(trace)

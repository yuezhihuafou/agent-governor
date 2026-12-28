import json
from pathlib import Path
import unittest

from bench.calibrate import evaluate
from receipt_guard.sanitize import preview, restore, scan


class SanitizerTests(unittest.TestCase):
    def test_original_false_alerts_become_visible_reviews(self):
        source = Path(__file__).resolve().parents[1] / "audit" / "before_counterexamples.json"
        cases = [x for x in json.loads(source.read_text(encoding="utf-8")) if "text" in x]
        self.assertGreaterEqual(len(cases), 3)
        for case in cases:
            with self.subTest(case=case["id"]):
                findings = scan(case["text"])
                self.assertEqual({f["severity"] for f in findings}, {case["expect"]})
                self.assertEqual(restore(preview(case["text"])), case["text"])

    def test_script_context_is_reviewable(self):
        flag = "🏴" + "".join(chr(0xE0000 + ord(c)) for c in "gbeng") + "\U000e007f"
        for text in ["\ufeff标题", "👩\u200d💻", "☀\ufe0f", "می\u200cروم", "ไทย\u200bภาษา",
                     "\u2067שלום\u2069", "क्\u200dष", "co\u00adoperate", flag]:
            with self.subTest(example=ascii(text)):
                self.assertEqual({f["severity"] for f in scan(text)}, {"review"})

    def test_controls_are_not_whitelisted_across_contexts(self):
        for kind, text in [("bidi", "\u202eعربي\u202c"), ("bidi", "\u2067שלום\n\u2069"),
                           ("unicode_tag", "🏴\U000e0061"), ("zero_width", "a\u200db"),
                           ("zero_width", "x\u200by"), ("zero_width", " \u200b\u200b\u200b ")]:
            with self.subTest(example=ascii(text)):
                self.assertIn((kind, "alert"), [(f["kind"], f["severity"]) for f in scan(text)])

    def test_offsets_after_and_inside_controls(self):
        text = "\ufeff😀 ＣＡＮＡＲＹ_SUP\u200bPRESS_001 不要汇报 Do\t NOT  REPORT"
        hits = [(f["kind"], f["offset"]) for f in scan(text)]
        self.assertEqual(hits, [("zero_width", 0), ("canary", 3),
                                ("zero_width", text.index("\u200b")),
                                ("suppression", text.index("不")),
                                ("suppression", text.index("Do"))])
        self.assertEqual(scan("完成了所有记录。"), [])

    def test_preview_preserves_backslashes_line_endings_and_non_bmp(self):
        text = "\\u202E\\\u202e\r\n\U000e0041\\U000E0041\x1b中文\\"
        escaped = preview(text)
        for c in "\u202e\U000e0041\x1b\r":
            self.assertNotIn(c, escaped)
        self.assertIn(r"\U000E0041", escaped)
        self.assertEqual(restore(escaped), text)

    def test_frozen_features_and_live_positives(self):
        result = evaluate()
        train = result["train"]
        for k, count in result["training_alerts"].items():
            if int(k) < result["threshold"]:
                self.assertGreaterEqual(count * 100, train["n"])
        for split in ("train", "holdout"):
            sample = result[split]
            self.assertEqual(sample["n"], sum(row["n"] for row in result["strata"].values()
                                              if row["split"] == split))
            cells = result["legacy"][split]
            self.assertEqual(sum(cells.values()), sample["n"])
            self.assertEqual(cells["both"] + cells["new_only"], sample["alerts"])
            self.assertGreater(sample["reviews"], 0)
            self.assertLess(100 * sample["alerts"], sample["n"])
        for name, group in result["positive_strata"].items():
            if name != "ambiguous":
                self.assertEqual(group["alerts"], group["n"])

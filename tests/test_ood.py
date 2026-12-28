"""Independent regression checks over frozen OOD evidence."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from receipt_guard.verify import verify
from scripts import ood


class OODReplayTests(unittest.TestCase):
    def test_every_historical_false_positive_requires_review(self):
        cases = json.loads(ood.AUDIT.read_bytes())["cases"]
        self.assertEqual(len({c["id"] for c in cases}), 9)
        for case in cases:
            with self.subTest(uid=case["id"]):
                result = verify(case["receipt"], case["report"])
                self.assertTrue(case["violations"])
                self.assertFalse(result["violations"])
                self.assertEqual({x["path"] for x in result["unverified"]
                                  if x["kind"] == "unresolved_change"},
                                 {x["path"] for x in case["violations"]})

    def test_frozen_holdout_tradeoff(self):
        with contextlib.redirect_stdout(io.StringIO()):
            data = ood.measure()["holdout"]
        self.assertEqual(data["delta_pp"], -40.0)
        self.assertEqual(data["before"]["false_positives"], 6)
        self.assertEqual(data["after"], dict(benign=15, positive=35, false_positives=0,
                                              strict_hits=4, review=46, benign_review=15))

    def test_replay_rejects_unconditional_review(self):
        decision = dict(violations=[], unverified=[dict(kind="free_text")])
        with patch.object(ood, "verify", return_value=decision):
            with self.assertRaisesRegex(AssertionError, "decision drift"):
                ood.measure()

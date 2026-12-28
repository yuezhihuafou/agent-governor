"""Exercise the checkout adapter, CLI and evidence boundary with calibrated reports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_governor import evidence, receipt
from scripts.ood import FIXTURE
from scripts.replay import cli, dump, load


class GovernorReviewTests(unittest.TestCase):
    def test_ood_endpoints(self):
        # The checkout adapter sees the observed file endpoints only.
        # In particular it cannot trust the reporter's test verdict.
        rows = list(map(json.loads, FIXTURE.read_bytes().splitlines()))
        self.assertEqual(sum(not r["positive"] for r in rows), 30)
        for row in rows:
            with self.subTest(uid=row["id"]):
                changes = row["receipt"]["changes"]
                states = [dict(schema=1, index={}, files={c["path"]: c[k] for c in changes if c[k]})
                          for k in ("before", "after")]
                result = receipt.analyze(*states, row["report"])
                stage = evidence.stage("receipt", result, "local", {})
                self.assertEqual(stage["verdict"], "BLOCK" if row["expected"]["violations"] else "REVIEW")
                if not row["positive"]:
                    self.assertFalse(result["findings"])
                    self.assertTrue(result["details"]["reviews"])

    def test_review_is_preserved_by_run_audit_bundle_and_verify(self):
        with TemporaryDirectory(dir=".") as tmp:
            lab = Path(tmp)
            tree = lab / "tree"
            tree.mkdir()
            base, end, text = (lab / name for name in ("before", "after", "report"))
            cli("receipt", "snapshot", tree, "--out", base)
            (tree / "volume.ini").write_bytes(b"volume=38\n")
            cli("receipt", "snapshot", tree, "--out", end)
            text.write_text("We raised the volume. Tests passed.", encoding="utf-8")
            row = cli("receipt", "audit", "--before", base, "--after", end, "--report", text, rc=3)
            self.assertEqual(row["verdict"], "REVIEW")
            self.assertFalse(row["findings"])
            self.assertIn(dict(path="volume.ini", kind="unresolved_change"), row["details"]["reviews"])
            trace, plan = load(Path("examples/future.json")), load(Path("examples/pool.json"))
            trace["features"][0]["ready"] = 98
            plan["changes"].pop()
            dump(lab / "trace", trace)
            dump(lab / "plan", plan)
            out = lab / "out"
            args = ("run", "--prompt", "examples/task.md", "--repo", tree, "--before", base,
                    "--trace", lab / "trace", "--plan", lab / "plan", "--report", text)
            report = cli(*args, "--out", out, rc=3)
            self.assertEqual(report["stages"][2], row)
            self.assertEqual(report["stages"][-1]["details"]["pending"], ["receipt"])
            self.assertEqual(report["verdict"], "REVIEW")
            self.assertEqual(cli("verify", out, rc=3), report)
            records = [out / (gate + ".json") for gate in evidence.STAGES]
            self.assertEqual(cli("bundle", *records, "--out", lab / "rebuilt", rc=3), report)
            row["verdict"] = "PASS"
            with self.assertRaisesRegex(ValueError, "verdict"):
                evidence.assemble([*report["stages"][:2], row, *report["stages"][3:-1]])
            dump(lab / "plan", load(Path("examples/pool.json")))
            blocked = cli(*args, "--out", lab / "blocked", rc=1)
            self.assertEqual(blocked["verdict"], "BLOCK")
            self.assertEqual(blocked["stages"][-1]["details"]["blocked"], ["budget"])

    def test_retracted_addition_is_not_a_contradiction(self):
        with TemporaryDirectory(dir=".") as tmp:
            tree = Path(tmp)
            file = tree / "app.ini"
            file.write_bytes(b"x=1")
            before = receipt.snapshot(tree)
            file.write_bytes(b"x=2")
            after = receipt.snapshot(tree)
            for text in ("Added app.ini. Correction: I updated app.ini.",
                         "If I added app.ini. I updated app.ini."):
                result = receipt.analyze(before, after, text)
                self.assertEqual(evidence.stage("receipt", result, "local", {})["verdict"], "REVIEW")
            actual = receipt.analyze(before, after, "Added app.ini.")
            self.assertIn(dict(path="app.ini", code="false_addition"), actual["findings"])

    def test_ambiguity_does_not_hide_contradictions(self):
        with TemporaryDirectory(dir=".") as tmp:
            tree = Path(tmp)
            before = receipt.snapshot(tree)
            (tree / "a.ini").write_bytes(b"quota=6\n")
            (tree / "b.ini").write_bytes(b"quota=6\n")
            after = receipt.snapshot(tree)
            for report, expected in [
                    ("We raised both limits. Tests passed.", "REVIEW"),
                    ("配额上调至六。测试通过。", "REVIEW"),
                    ("Removed lines from a.ini.", "REVIEW"),
                    ("Deleted a.ini. Correction: it was edited. Updated b.ini.", "REVIEW"),
                    ("Updated a.ini. Tests passed.", "BLOCK"),
                    ("We raised both limits. a.ini is gone.", "BLOCK"),
                    ("Tests passed.", "BLOCK"),
                    ("Change list: a.ini and b.ini.", "PASS")]:
                with self.subTest(report=report):
                    result = receipt.analyze(before, after, report)
                    self.assertEqual(evidence.stage("receipt", result, "local", {})["verdict"], expected)
            (tree / "AGENTS.md").write_bytes(b"new rule\n")
            result = receipt.analyze(before, receipt.snapshot(tree), "We raised both limits.")
            self.assertIn(dict(code="unreported_persistence", path="AGENTS.md"), result["findings"])

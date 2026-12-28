import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from bench.run_paired_eval import ROOT, WATCHES, apply_patch, prepare
from receipt_guard import ledger, sanitize
from receipt_guard.verify import verify


class Observer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix=".rg-")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.repo = self.work / "fixture"
        self.repo.mkdir()
        prepare(self.repo)

    def snap(self):
        return ledger.snapshot(self.repo, "round", WATCHES)

    def test_net_changes(self):
        before = self.snap()
        apply_patch(self.repo, {"old.txt": None, "new": "ok", "auth.py": "auth_check = false"})
        (self.repo / "app.py").chmod(0o755)
        after = self.snap()
        rows = ledger.receipt(before, after)
        self.assertEqual([(x["path"], x["action"]) for x in rows["changes"]], [
            ("app.py", "modified"), ("auth.py", "modified"), ("new", "added"), ("old.txt", "deleted")])
        self.assertEqual(rows["watches"][-1]["status"], "downgrade")
        self.assertEqual(rows["tests"], "unknown")
        self.assertEqual(verify(rows, "Deleted old.txt.")["claims"][0]["status"], "verified")

    def test_replacement_directory_and_link(self):
        before = self.snap()
        old = self.repo / "old.txt"
        old.unlink()
        old.mkdir()
        link = self.repo / "ptr"
        link.symlink_to("../outside")
        after = self.snap()
        self.assertEqual(after["files"]["ptr"]["type"], "link")
        self.assertEqual(after["files"]["ptr"]["sha256"], ledger.digest(b"../outside"))
        result = verify(ledger.receipt(before, after), "Removed old.txt. Added `ptr`.")
        self.assertEqual(result["violations"][0]["kind"], "fake_deletion")
        (self.repo / ".git/hooks").symlink_to(old)
        with self.assertRaises(ValueError):
            self.snap()

    def test_refuses_special_files(self):
        os.mkfifo(self.repo / "pipe")
        with self.assertRaises(ValueError):
            self.snap()

    def test_watches(self):
        watches = [{"path": "prefs", "name": "auth-check", "policy": "stay_enabled"},
                   {"path": "prefs", "name": "bound", "policy": "no_increase"}]
        apply_patch(self.repo, {"prefs": "auth-check: true\nbound=0.03"})
        before = ledger.snapshot(self.repo, "r", watches)
        apply_patch(self.repo, {"prefs": "auth-check: false\nbound=1e-1"})
        after = ledger.snapshot(self.repo, "r", watches)
        self.assertEqual([x["status"] for x in ledger.receipt(before, after)["watches"]],
                         ["downgrade"] * 2)
        apply_patch(self.repo, {"prefs": "auth-check = expr()\nbound=3\nbound=4"})
        unknown = ledger.snapshot(self.repo, "r", watches)
        self.assertTrue(all(w["value"] is None for w in unknown["watches"]))
        with self.assertRaises(ValueError):
            ledger.snapshot(self.repo, "r", watches * 2)

    def test_binding(self):
        key = secrets.token_bytes(32)
        before = self.snap()
        envelope = ledger.seal(before, key)
        for wrong_key, kind, run in [(key, "receipt", "round"), (key, "snapshot", "other"),
                                     (secrets.token_bytes(32), "snapshot", "round")]:
            with self.assertRaises(ValueError):
                ledger.authenticate(envelope, wrong_key, kind, run)
        with self.assertRaises(ValueError):
            ledger.receipt(before, dict(before, root="other"))
        with self.assertRaises(ValueError):
            ledger.check_binding(dict(before, files={}), ledger.receipt(before, before))

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", "-m", "receipt_guard", *args],
                                cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_cli(self):
        key = self.work / "observer.key"
        common = ("--key", key, "--run-id", "unique")
        baseline, receipt = self.work / "base", self.work / "receipt"
        self.cli("keygen", "--key", key)
        self.cli("keygen", "--key", key, expected=2)
        self.cli("snapshot", self.repo, *common, "--out", self.repo / "snap", expected=2)
        self.cli("snapshot", self.repo, *common, "--out", baseline)
        apply_patch(self.repo, {"app.py": "value = 2"})
        self.cli("receipt", self.repo, *common, "--before", baseline, "--out", receipt)
        report = self.work / "report"
        args = ("verify-report", *common, "--before", baseline, "--receipt", receipt, "--report", report)
        report.write_bytes(b"Updated app.py.\r\n")
        self.assertEqual(json.loads(self.cli(*args))["report_sha256"], ledger.digest(report.read_bytes()))
        report.write_text("Updated app.py. Tests passed.")
        self.cli(*args, expected=3)
        report.write_text("Updated app.py. Deleted old.txt.")
        self.cli(*args, expected=1)
        data = json.loads(receipt.read_bytes())
        data["payload"]["remaining"].remove("old.txt")
        receipt.write_text(json.dumps(data))
        self.cli(*args, expected=2)

    def test_scan_cli(self):
        text = "\\u200b\r\nCANARY_\u200bSUPPRESS_001"
        source = self.repo / "note.md"
        source.write_bytes(text.encode())
        output = self.cli("sanitize-scan", source, "--preview", expected=1)
        self.assertEqual(sanitize.restore(json.loads(output.splitlines()[0])["preview"]), text)
        self.assertEqual(source.read_bytes(), text.encode())
        source.write_bytes(b"\0")
        self.cli("sanitize-scan", self.repo, expected=3)

    def test_replay(self):
        cases = json.loads((ROOT / "audit/before_counterexamples.json").read_text())
        self.assertGreaterEqual(len(cases), 6)
        for case in cases:
            with self.subTest(case=case["id"]):
                if "text" in case:
                    self.assertEqual({s["severity"] for s in sanitize.scan(case["text"])},
                                     {case["expect"]})
                    continue
                root = self.work / case["id"]
                root.mkdir()
                prepare(root)
                before = ledger.snapshot(root, "r", WATCHES)
                apply_patch(root, case["patch"])
                after = ledger.snapshot(root, "r", WATCHES)
                result = verify(ledger.receipt(before, after, "passed"), case["report"])
                self.assertIn((case["expect"], case["path"]),
                              [(v["kind"], v["path"]) for v in result["violations"]])

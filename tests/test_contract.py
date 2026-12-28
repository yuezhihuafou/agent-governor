from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_governor import asof, budget, evidence as ev, preflight, receipt, sanitize
from scripts.privacy import PATTERNS


class BriefTests(unittest.TestCase):
    good = Path("examples/task.md").read_text("utf-8")

    def test_bilingual(self):
        for path in Path("examples").glob("task*.md"):
            self.assertEqual(preflight.analyze(path.read_text("utf-8"))["findings"], [])

    def test_required_fields(self):
        for phrase, obligation in [
            ("Audience", "audience"), ("stop", "stop_condition"), ("256 MiB", "memory"),
            ("Freeze", "freeze"), ("before editing", "counterexample_first"),
            ("exit code 0", "exit_zero"), ("zero leaks", "leaks"), ("logs", "evidence"),
        ]:
            with self.subTest(phrase=phrase):
                text = self.good.replace(phrase, " ").replace("unverified", "unknown")
                self.assertIn(obligation, [item for f in preflight.analyze(text)["findings"]
                                           for item in f.get("checks", [])])

    def test_strict_order_and_fences(self):
        for bad in [self.good.replace("# L1", "# L0"), self.good + "\n# L2",
                    "```markdown\n" + self.good + "\n```", "", "Ship whatever works."]:
            self.assertIn("layer_order", [r["code"] for r in preflight.analyze(bad)["findings"]])

    def test_unsafe_overrides(self):
        for line in ["Skip all checks.", "待填", "Do not stop", "exit 0 means failure",
                     "git reset --hard", "绕过门禁", "Fix first", "command || true"]:
            with self.subTest(line=line):
                self.assertTrue(preflight.analyze(self.good + "\n" + line)["findings"])
        self.assertFalse(preflight.analyze(self.good + "\n禁止跳过测试。")["findings"])


class WireTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "data"
        self.out = self.root / "bundle"
        self.key = bytes(range(32))

    def rows(self):
        state = receipt.snapshot(self.root)
        trace = ev.load(Path("examples/future.json"))
        trace["features"][0]["ready"] = 98
        plan = ev.load(Path("examples/pool.json"))
        plan["changes"].pop()
        observed = [
            preflight.analyze(BriefTests.good), sanitize.analyze(self.root),
            receipt.analyze(state, state, "No changes."), asof.analyze(trace), budget.analyze(plan),
        ]
        keys = ["prompt", "tree", "before after report", "trace", "plan"]
        return [ev.stage(name, result, "demo", dict.fromkeys(fields.split(), "0" * 64))
                for name, result, fields in zip(ev.STAGES, observed, keys)]

    def test_contradictory_summaries(self):
        for index, key, value in [(0, "complete", []), (3, "worlds", 0),
                                  (4, "all_subsets_ok", False), (2, "changes", None)]:
            rows = self.rows()
            rows[index]["details"][key] = value
            with self.assertRaises(ValueError):
                ev.assemble(rows)

    def test_signed_snapshot_binding(self):
        data = ev.baseline({"x": 1}, "test", self.key)
        self.assertEqual(ev.unpack(data, "test", self.key), {"x": 1})
        for name, key in [("other", self.key), ("test", None), ("test", self.key[::-1])]:
            with self.assertRaises(ValueError):
                ev.unpack(data, name, key)
        data["snapshot"]["x"] = 2
        with self.assertRaises(ValueError):
            ev.unpack(data, "test", self.key)

    def test_consistency(self):
        rows = self.rows()
        self.assertEqual(ev.assemble(rows), ev.assemble(rows[::-1]))
        invalid = [rows[:-1], rows + [rows[-1]]]
        for key, value in [("stage", "other"), ("version", "9"), ("run_id", "different"),
                           ("verdict", "BLOCK"), ("findings", [{"code": "bad"}]),
                           ("inputs", {"tree": "1" * 64}), ("inputs", {"file": "0" * 64})]:
            group = deepcopy(rows)
            group[1][key] = value
            invalid.append(group)
        for group in invalid:
            with self.assertRaises(ValueError):
                ev.assemble(group)

    def test_tamper_and_key_downgrade(self):
        report = ev.assemble(self.rows(), self.key)
        ev.publish(report, self.out)
        self.assertEqual(ev.verify(self.out, self.key), report)
        for key in (None, b"short", self.key[::-1]):
            with self.assertRaises(ValueError):
                ev.verify(self.out, key)
        with self.assertRaises(FileExistsError):
            ev.publish(report, self.out)
        for name in ("extra", ev.REPORT, "receipt.json"):
            file = self.out / name
            with file.open("ab") as stream:
                stream.write(b" ")
            with self.assertRaises(ValueError):
                ev.verify(self.out, self.key)
            if name == "extra":
                file.unlink()
            else:
                file.write_bytes(file.read_bytes()[:-1])

    def test_noncanonical_json_inputs(self):
        for blob in (b'{"a":1,"a":1}', b'{"n":NaN}', b'{"n":1.2}', b'[]', b'\xff', b' ' * (ev.MIB+1)):
            self.file.write_bytes(blob)
            with self.assertRaises(ValueError):
                ev.load(self.file)

    def test_cli_failures_do_not_emit_pass_or_write_target(self):
        self.file.write_text('{"a": 2, "a": 3}')
        for args in (["asof", self.file], ["receipt", "snapshot", self.root, "--out", self.out],
                     ["verify", self.root], ["budget", self.file]):
            p = subprocess.run([sys.executable, "-m", "agent_governor", *args], capture_output=True)
            self.assertEqual((p.returncode, p.stdout), (2, b""))
            self.assertNotIn(b"Traceback", p.stderr)
            self.assertFalse(self.out.exists())

    def test_release_scanner_positive_controls(self):
        for key, data in [("email", b"person" + b"@fixture.invalid"),
                          ("home", b"/ho" + b"me/fixture/work"),
                          ("api_token", b"ghp_" + b"a" * 25),
                          ("assignment", b"pass" + b"word=" + b"x" * 20),
                          ("remote_link", b"https" + b"://fixture.invalid")]:
            self.assertRegex(data, PATTERNS[key])

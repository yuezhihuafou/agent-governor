"""Release-level guardrails independent of the benchmark scoring code."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

from agent_governor import __version__
from scripts import privacy, regression
from scripts.measure import SUITES, validate


class ReleaseTests(unittest.TestCase):
    def test_installed_entry_point_contract(self):
        project = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"]
        self.assertEqual(project["version"], __version__)
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(project["dependencies"], [])
        target = project["scripts"]["agent-governor"]
        self.assertEqual(target, "agent_governor.__main__:cli")
        cmd = [sys.executable, "-B", "-S", "-c",
               "from agent_governor.__main__ import cli; raise SystemExit(cli())"]
        for args, expected in [(["--version"], 0), (["preflight", "examples/drift.md"], 1),
                               (["budget", "examples/task.md"], 2)]:
            run = subprocess.run(cmd + args, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, expected)
            self.assertNotIn(b"Traceback", run.stderr)

    def test_premerge_inventory_maps_to_required_tests(self):
        record = json.loads(Path("audit/before_v10_vs_v11_checklist.json").read_bytes())
        rows = record["regression_failed_probes"]
        self.assertEqual(len({(r["project"], r["test"]) for r in rows}), 20)
        selected = [r for r in rows if r["in_scope"]]
        self.assertEqual(len(selected), 9)
        for row in selected:
            self.assertIn(row["test"], regression.REQUIRED[row["project"]]["probes"])
        self.assertEqual(sum(len(v["probes"]) for v in regression.REQUIRED.values()), 53)
        self.assertEqual(sum(len(v["units"]) for v in regression.REQUIRED.values()), 123)

    def test_privacy_checks_hidden_files_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            path = Path(tmp) / ".hidden"
            path.write_bytes(b"/ho" + b"me/example/fixture")
            with self.assertRaisesRegex(ValueError, "home"):
                privacy.scan(Path(tmp))
            path.unlink()
            path.symlink_to("absent")
            with self.assertRaisesRegex(ValueError, "symlink"):
                privacy.scan(Path(tmp))

    def test_incomplete_or_repeated_cases_fail_closed(self):
        self.assertEqual(list(map(len, SUITES.values())), [16, 8, 12, 12])
        rows = [dict(suite=s, id=i) for s, ids in SUITES.items() for i in ids]
        for broken in [rows[:-1], rows + rows[:1], rows[:-1] + rows[:1]]:
            with self.assertRaisesRegex(AssertionError, "registry"):
                validate(broken, [], {})

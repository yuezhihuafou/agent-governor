"""Exercise the public module entry point in a fresh interpreter."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MAIN = "examples/main.json"
FORK = "examples/fork.json"


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "asof", *args],
        cwd=ROOT, capture_output=True, timeout=20,
    )


class CommandLineTests(unittest.TestCase):
    def assert_error(self, *args, field=None):
        result = run_cli(*args)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertTrue(result.stderr.strip())
        self.assertNotIn(b"Traceback", result.stderr)
        if field:
            self.assertIn(field, result.stderr.decode("utf-8"))

    def test_main_25_worlds_matches_golden_bytes(self):
        expected = (ROOT / "tests/golden/main.json").read_bytes()
        for _ in range(2):
            result = run_cli("audit", MAIN)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, b"")
            self.assertEqual(result.stdout, expected)

    def test_fork_with_never_is_successful_and_repeatable(self):
        first = run_cli("audit", FORK)
        self.assertEqual(first.returncode, 0, first.stderr)
        data = json.loads(first.stdout)
        self.assertEqual(data["worlds"], 5)
        self.assertEqual(data["decisions"]["D"]["status"], "never")
        self.assertEqual(first.stdout, (json.dumps(data, sort_keys=True) + "\n").encode())
        self.assertEqual(first.stdout, run_cli("audit", FORK).stdout)

    def test_cycle_exits_2(self):
        self.assert_error("audit", "examples/cycle.json", field="pose -> raw -> pose")

    def check_bad_json(self, text, field=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            path.write_text(text, encoding="utf-8")
            self.assert_error("audit", path, field=field)

    def test_duplicate_json_keys_rejected_even_when_values_match(self):
        data = json.loads((ROOT / FORK).read_bytes())
        text = json.dumps(data)
        for field, value in [("offset_ms", data["offset_ms"]), ("ready", 100)]:
            with self.subTest(field=field):
                entry = f'"{field}": {json.dumps(value)}'
                self.assertIn(entry, text)
                self.check_bad_json(text.replace(entry, f"{entry}, {entry}", 1), field)

    def test_invalid_numbers(self):
        for value in (True, 100.0, 100.25, "100", None):
            with self.subTest(value=value):
                data = json.loads((ROOT / FORK).read_bytes())
                data["decisions"][0]["at"] = value
                self.check_bad_json(json.dumps(data), "at")

    def test_4097_worlds(self):
        data = json.loads((ROOT / FORK).read_bytes())
        data["offset_ms"]["cam"] = [-2048, 2048]
        self.check_bad_json(json.dumps(data), "4096")

    def test_malformed_json_and_file_errors(self):
        self.check_bad_json('{"offset_ms":')
        self.check_bad_json('{"offset_ms": {"ref": [0, 0], "ref": [0, 0]}}', "ref")
        for token in ("NaN", "Infinity", "-Infinity"):
            self.check_bad_json('{"offset_ms": ' + token + '}', token)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            self.assert_error("audit", path)
            path.write_bytes(b"\xff")
            self.assert_error("audit", path)
            self.assert_error("demo", FORK, "--out", directory)
            self.assert_error("demo", "examples/cycle.json", "--out", path)
            self.assertEqual(path.read_bytes(), b"\xff")

    def test_demo_default_main_and_explicit_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            pages = []
            for index, inputs in enumerate([(), (MAIN,), (FORK,)]):
                path = Path(directory) / "nested" / f"{index}.html"
                result = run_cli("demo", *inputs, "--out", path)
                self.assertEqual(result.returncode, 0, result.stderr)
                page = path.read_text(encoding="utf-8")
                self.assertIn("<script", page.lower())
                self.assertNotIn(str(ROOT), page)
                self.assertNotIn(directory, page)
                pages.append(page)
            self.assertEqual(pages[0], pages[1])
            self.assertNotEqual(pages[0], pages[2])

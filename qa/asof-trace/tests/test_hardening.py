"""Regression checks for command-line file errors."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def run(*args, stdout=subprocess.PIPE):
    return subprocess.run([sys.executable, "-B", "-m", "asof", *args], cwd=ROOT,
                          stdout=stdout, stderr=subprocess.PIPE, timeout=15)


class OutputTests(unittest.TestCase):
    def test_demo_preserves_input_across_aliases(self):
        raw = (ROOT / "examples/main.json").read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.json"
            src.write_bytes(raw)
            sym = Path(tmp) / "sym.html"
            sym.symlink_to(src)
            hard = Path(tmp) / "hard.html"
            hard.hardlink_to(src)
            nested = Path(tmp) / "new" / ".." / src.name
            for destination in (src, sym, hard, nested):
                with self.subTest(name=destination.name):
                    result = run("demo", src, "--out", destination)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"--out", result.stderr)
                    self.assertEqual(src.read_bytes(), raw)

    def test_closed_reader_is_a_file_error(self):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as pipe:
            result = run("audit", "examples/main.json", stdout=pipe)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"stdout", result.stderr)
        self.assertNotIn(b"Exception ignored", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

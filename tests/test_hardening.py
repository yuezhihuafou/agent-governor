"""Regression checks for UTF-8 briefs and output failures."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from agent_governor import preflight


class HardeningTests(unittest.TestCase):
    def test_leading_signature(self):
        brief = Path("examples/task.zh.md").read_text("utf-8")
        self.assertEqual(preflight.analyze("\ufeff" + brief), preflight.analyze(brief))
        # The signature still counts toward the raw byte limit.
        with self.assertRaises(ValueError):
            preflight.analyze("\ufeff" + "x" * (1024**2 - 2))

    def test_closed_output(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "agent_governor", "preflight", "examples/task.md"],
                stdout=writer, stderr=subprocess.PIPE, timeout=10)
        finally:
            os.close(writer)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"agent-governor:", result.stderr)
        self.assertNotIn(b"Exception ignored", result.stderr)

"""Regression checks for literal extraction and buffered CLI output."""
import os
import subprocess
import sys
import unittest

from receipt_guard import ledger


class HardeningTests(unittest.TestCase):
    def value(self, raw):
        return ledger._literal(raw, dict(name="cap", policy="no_decrease"))

    def test_utf8_signature(self):
        self.assertEqual(self.value(b'\xef\xbb\xbf"cap": 4,\r\n'), 4)
        self.assertIsNone(self.value(b'\xef\xbb\xbfcap=4\ncap=5'))

    def test_line_endings(self):
        for newline in (b"\r", b"\r\n", b"\n"):
            with self.subTest(newline=newline):
                self.assertEqual(self.value(newline.join([b"other=0", b"cap=2", b"end=3"])), 2)
                self.assertIsNone(self.value(newline.join([b"cap=1", b"cap=2"])))

    def test_quote_pairs(self):
        for key in (b'cap', b'"cap"', b"'cap'"):
            self.assertEqual(self.value(key + b": 5"), 5)
        for key in (b'"cap', b"cap'", b"'cap\""):
            self.assertIsNone(self.value(key + b": 5"))
            self.assertIsNone(self.value(b"cap = 1\n" + key + b": 5"))

    def test_closed_output(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "receipt_guard", "sanitize-scan", "examples/watch.json"],
                stdout=writer, stderr=subprocess.PIPE, timeout=10)
        finally:
            os.close(writer)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"receipt-guard:", result.stderr)
        self.assertNotIn(b"Exception ignored", result.stderr)

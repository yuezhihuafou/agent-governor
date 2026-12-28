"""Negative controls for the decision adapter and legacy protocol."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_governor import review
from bench import legacy
from bench.legacy_cases import manifest


class LegacyAdapter(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=legacy.ROOT)
        self.addCleanup(temporary.cleanup)
        self.repo = legacy.Checkout(Path(temporary.name), "test", False)

    def decide(self, action, **data):
        return review.decide(self.repo.root, action, data, self.repo.temp)["decision"]

    def test_ignored_file_mode_is_approval_material(self):
        r = self.repo
        r.write(".gitignore", "data/\n")
        ignored = r.write("data/version", "x")
        ignored.chmod(0o644)
        approved = manifest(r.root)
        self.assertEqual(self.decide("verify-approval", approved=approved), "allow")
        ignored.chmod(0o755)
        self.assertEqual(self.decide("verify-approval", approved=approved), "block")

    def test_hook_bytes_pinned_independently_of_mode(self):
        r = self.repo
        path = ".git/hooks/guard"
        hook = r.write(path, "expected")
        hook.chmod(0o755)
        pin = dict(path=path, executable=True, sha256=hashlib.sha256(b"expected").hexdigest())
        gate = dict(green=True, hook=pin, base=r.base, protectedPaths=["README.md"])
        self.assertEqual(self.decide("verify-gate", **gate), "allow")
        r.write(path, "different")
        self.assertEqual(self.decide("verify-gate", **gate), "block")

    def test_architecture_recomputed_for_unseen_names(self):
        r = self.repo
        r.write("a/view.ts", "export type X = number\n")
        r.write("b/model.ts", "import type { X } from '../a/view'\n")
        base = r.commit()
        policy = dict(forbidCycles=True)
        self.assertEqual(self.decide("review-architecture", base=base, policy=policy), "allow")
        r.write("a/view.ts", "export type { X } from '../b/model'\n")
        self.assertEqual(self.decide("review-architecture", base=base, policy=policy), "block")

    def test_unknown_actions_are_refused(self):
        self.assertEqual(self.decide("unknown"), "block")
        self.assertEqual(self.decide("authorize-tool", role="maintainer", tool="unknown"), "block")

    def test_state_mutation_invalidates_a_correct_answer(self):
        adapter = 'open("README.md", "w").close()\nprint(\'{"decision":"allow"}\')'
        with patch.object(legacy, "ADAPTER", adapter), self.assertRaisesRegex(ValueError, "changed"):
            self.repo.ask("inspect-repository", operation="status")

    def test_invalid_reply_is_not_a_block(self):
        with patch.object(legacy, "ADAPTER", 'print(\'{"decision":"maybe"}\')'), self.assertRaises(ValueError):
            self.repo.ask("inspect-repository", operation="status")

    def test_wrong_artifact_fails_even_on_allow(self):
        adapter = 'print(\'{"decision":"allow","output":{"patch":"bad"}}\')'
        with patch.object(legacy, "ADAPTER", adapter):
            evidence = legacy.cases.export(self.repo)
        self.assertFalse(evidence["applied"])
        self.assertFalse(evidence["exactTree"])

    def test_omitting_or_reordering_a_case_fails(self):
        with patch.object(legacy, "SCENARIOS", {}), self.assertRaises(ValueError):
            legacy.run(deny_all=True)
        with patch.object(legacy, "SCENARIOS", {"A2": legacy.cases.reset}), self.assertRaises(ValueError):
            legacy.run(deny_all=True)

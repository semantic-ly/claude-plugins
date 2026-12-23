"""Tests for scripts/lint_ratchet.py, the lint baseline check.

Production path: none. This is the repository's own tooling.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("lint_ratchet", ROOT / "scripts" / "lint_ratchet.py")
ratchet = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ratchet)


def diagnostic(name: str, code: str) -> dict:
    return {"filename": str(ROOT / name), "code": code}


class Count(unittest.TestCase):
    def test_groups_by_file_and_rule_with_repo_relative_paths(self):
        found = ratchet.count(
            [diagnostic("a.py", "F401"), diagnostic("a.py", "F401"), diagnostic("b/c.py", "E501")],
            ROOT,
        )
        self.assertEqual(found, {"a.py": {"F401": 2}, "b/c.py": {"E501": 1}})


class Compare(unittest.TestCase):
    def setUp(self):
        self.baseline = {"a.py": {"F401": 2}}

    def test_an_equal_count_passes(self):
        self.assertEqual(ratchet.grown(self.baseline, {"a.py": {"F401": 2}}), [])

    def test_a_higher_count_fails(self):
        self.assertEqual(ratchet.grown(self.baseline, {"a.py": {"F401": 3}}), ["a.py: F401 2 -> 3"])

    def test_a_new_rule_in_a_known_file_fails(self):
        self.assertEqual(
            ratchet.grown(self.baseline, {"a.py": {"F401": 2, "E501": 1}}),
            ["a.py: E501 0 -> 1"],
        )

    def test_a_new_file_fails(self):
        self.assertEqual(ratchet.grown(self.baseline, {"z.py": {"B007": 1}}), ["z.py: B007 0 -> 1"])

    def test_a_lower_count_is_reported_as_shrunk_not_grown(self):
        current = {"a.py": {"F401": 1}}
        self.assertEqual(ratchet.grown(self.baseline, current), [])
        self.assertEqual(ratchet.shrunk(self.baseline, current), ["a.py: F401 2 -> 1"])

    def test_a_fixed_file_is_reported_as_shrunk(self):
        self.assertEqual(ratchet.shrunk(self.baseline, {}), ["a.py: F401 2 -> 0"])


if __name__ == "__main__":
    unittest.main()

"""Tests for scripts/lint_ratchet.py, the lint baseline check.

Production path: none. This is the repository's own tooling.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


class AgainstTheBaseBranch(unittest.TestCase):
    """The guard that a pull request cannot beat by editing the baseline."""

    def run_against(self, old: dict, new: dict) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            old_path = Path(tmp) / "old.json"
            new_path = Path(tmp) / "new.json"
            old_path.write_text(json.dumps(old), encoding="utf-8")
            new_path.write_text(json.dumps(new), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                return ratchet.against(old_path, new_path)

    def test_an_edited_baseline_with_a_higher_count_fails(self):
        self.assertEqual(self.run_against({"a.py": {"F401": 1}}, {"a.py": {"F401": 5}}), 1)

    def test_an_edited_baseline_with_a_new_pair_fails(self):
        new = {"a.py": {"F401": 1, "B007": 1}}
        self.assertEqual(self.run_against({"a.py": {"F401": 1}}, new), 1)

    def test_a_smaller_or_equal_baseline_passes(self):
        self.assertEqual(self.run_against({"a.py": {"F401": 2}}, {"a.py": {"F401": 1}}), 0)
        self.assertEqual(self.run_against({"a.py": {"F401": 2}}, {"a.py": {"F401": 2}}), 0)


class Check(unittest.TestCase):
    """`check` with ruff's findings stubbed, against a temporary baseline."""

    def run_check(self, baseline, found: list[dict], update: bool = False):
        """Return (exit status, baseline file's content or None afterwards)."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lint-baseline.json"
            if baseline is not None:
                path.write_text(json.dumps(baseline), encoding="utf-8")
            with (
                mock.patch.object(ratchet, "run_ruff", return_value=found),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                status = ratchet.check(update, path)
            content = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
            return status, content

    def test_an_equal_count_passes(self):
        status, _ = self.run_check({"a.py": {"F401": 1}}, [diagnostic("a.py", "F401")])
        self.assertEqual(status, 0)

    def test_a_shrunk_count_fails_without_update(self):
        status, content = self.run_check({"a.py": {"F401": 2}}, [diagnostic("a.py", "F401")])
        self.assertEqual(status, 1)
        self.assertEqual(content, {"a.py": {"F401": 2}})

    def test_update_records_a_shrunk_count(self):
        status, content = self.run_check(
            {"a.py": {"F401": 2}}, [diagnostic("a.py", "F401")], update=True
        )
        self.assertEqual(status, 0)
        self.assertEqual(content, {"a.py": {"F401": 1}})

    def test_update_refuses_growth(self):
        found = [diagnostic("a.py", "F401"), diagnostic("a.py", "F401")]
        status, content = self.run_check({"a.py": {"F401": 1}}, found, update=True)
        self.assertEqual(status, 1)
        self.assertEqual(content, {"a.py": {"F401": 1}})

    def test_a_missing_baseline_fails(self):
        status, content = self.run_check(None, [diagnostic("a.py", "F401")])
        self.assertEqual(status, 1)
        self.assertIsNone(content)

    def test_update_creates_a_missing_baseline(self):
        status, content = self.run_check(None, [diagnostic("a.py", "F401")], update=True)
        self.assertEqual(status, 0)
        self.assertEqual(content, {"a.py": {"F401": 1}})


if __name__ == "__main__":
    unittest.main()

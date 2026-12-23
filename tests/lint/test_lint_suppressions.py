"""Tests for scripts/lint_suppressions.py, the check that a suppression has a reason.

Production path: none. This is the repository's own tooling.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "lint_suppressions", ROOT / "scripts" / "lint_suppressions.py"
)
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


def problems(text: str) -> int:
    return len(checker.python_problems("a.py", text))


class Noqa(unittest.TestCase):
    def test_codes_with_a_reason_pass(self):
        self.assertEqual(problems("x = 1  # noqa: E501 -- a URL\n"), 0)
        self.assertEqual(problems("x = 1  # noqa: E402, F401 -- set up above\n"), 0)

    def test_codes_without_a_reason_fail(self):
        self.assertEqual(problems("x = 1  # noqa: E501\n"), 1)

    def test_a_bare_noqa_fails(self):
        self.assertEqual(problems("x = 1  # noqa\n"), 1)

    def test_an_empty_reason_fails(self):
        self.assertEqual(problems("x = 1  # noqa: E501 --\n"), 1)

    def test_a_file_level_ruff_noqa_needs_a_reason(self):
        self.assertEqual(problems("# ruff: noqa: F401\n"), 1)
        self.assertEqual(problems("# ruff: noqa\n"), 1)
        self.assertEqual(problems("# ruff: noqa: F401 -- re-exports\n"), 0)

    def test_a_file_level_flake8_noqa_needs_a_reason(self):
        self.assertEqual(problems("# flake8: noqa\n"), 1)
        self.assertEqual(problems("# flake8: noqa: E501 -- generated\n"), 0)

    def test_ruff_disable_and_enable_ranges_need_a_reason(self):
        self.assertEqual(problems("# ruff: disable[E501]\n"), 1)
        self.assertEqual(problems("# ruff: enable[E501]\n"), 1)
        self.assertEqual(problems("# ruff: disable[E501, F401] -- a table\n"), 0)
        self.assertEqual(problems("# ruff: enable[E501] -- end of the table\n"), 0)


def shell(text: str) -> int:
    return len(checker.shell_problems("a.sh", text))


class Shellcheck(unittest.TestCase):
    def test_a_reason_on_the_same_line_passes(self):
        self.assertEqual(shell("# shellcheck disable=SC2034 # read elsewhere\nx=1\n"), 0)

    def test_a_comment_on_the_line_above_is_not_enough(self):
        self.assertEqual(shell("# read elsewhere\n# shellcheck disable=SC2034\nx=1\n"), 1)

    def test_a_bare_disable_fails(self):
        self.assertEqual(shell("# shellcheck disable=SC2034\nx=1\n"), 1)

    def test_disable_after_another_key_is_caught(self):
        self.assertEqual(shell("# shellcheck source=x disable=SC2034\nx=1\n"), 1)
        self.assertEqual(shell("# shellcheck source=x disable=SC2034 # why\nx=1\n"), 0)

    def test_a_directive_without_disable_needs_no_reason(self):
        self.assertEqual(shell("# shellcheck shell=bash\n"), 0)

    def test_shellcheckrc_needs_a_comment_directly_above_each_disable(self):
        self.assertEqual(checker.shellcheckrc_problems("rc", "# why\ndisable=SC1091\n"), [])
        self.assertEqual(len(checker.shellcheckrc_problems("rc", "disable=SC1091\n")), 1)
        self.assertEqual(len(checker.shellcheckrc_problems("rc", "# why\n\ndisable=SC1091\n")), 1)
        self.assertEqual(len(checker.shellcheckrc_problems("rc", "#\ndisable=SC1091\n")), 1)


class Repository(unittest.TestCase):
    def test_every_suppression_in_the_repository_carries_a_reason(self):
        self.assertEqual(checker.check(), [])


if __name__ == "__main__":
    unittest.main()

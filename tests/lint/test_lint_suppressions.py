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


class Noqa(unittest.TestCase):
    def test_codes_with_a_reason_pass(self):
        self.assertEqual(checker.python_problems("a.py", "x = 1  # noqa: E501 -- a URL\n"), [])
        self.assertEqual(
            checker.python_problems("a.py", "x = 1  # noqa: E402, F401 -- set up above\n"), []
        )

    def test_codes_without_a_reason_fail(self):
        self.assertEqual(len(checker.python_problems("a.py", "x = 1  # noqa: E501\n")), 1)

    def test_a_bare_noqa_fails(self):
        self.assertEqual(len(checker.python_problems("a.py", "x = 1  # noqa\n")), 1)

    def test_an_empty_reason_fails(self):
        self.assertEqual(len(checker.python_problems("a.py", "x = 1  # noqa: E501 --\n")), 1)


class Shellcheck(unittest.TestCase):
    def test_a_reason_on_the_same_line_passes(self):
        self.assertEqual(
            checker.shell_problems("a.sh", "# shellcheck disable=SC2034 # read elsewhere\nx=1\n"),
            [],
        )

    def test_a_comment_on_the_line_above_passes(self):
        self.assertEqual(
            checker.shell_problems("a.sh", "# read elsewhere\n# shellcheck disable=SC2034\nx=1\n"),
            [],
        )

    def test_a_bare_disable_fails(self):
        self.assertEqual(
            len(checker.shell_problems("a.sh", "# shellcheck disable=SC2034\nx=1\n")), 1
        )

    def test_another_directive_above_is_not_a_reason(self):
        text = "# shellcheck shell=bash\n# shellcheck disable=SC2034\nx=1\n"
        self.assertEqual(len(checker.shell_problems("a.sh", text)), 1)

    def test_shellcheckrc_needs_a_comment_above_each_disable(self):
        self.assertEqual(checker.shellcheckrc_problems("rc", "# why\ndisable=SC1091\n"), [])
        self.assertEqual(len(checker.shellcheckrc_problems("rc", "disable=SC1091\n")), 1)


class Repository(unittest.TestCase):
    def test_every_suppression_in_the_repository_carries_a_reason(self):
        self.assertEqual(checker.check(), [])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Fail when a lint suppression has no written reason.

Ruff's PGH004 refuses a blanket noqa and RUF100 refuses an unused one, but
neither asks for a reason, so this check does. It also covers the forms those
rules do not reach. Outside tests it requires:

  - Python: every noqa comment, in any of its forms (plain, `ruff: noqa` or
    `flake8: noqa` at file level), and every `ruff: disable[...]` or
    `ruff: enable[...]` range comment, needs codes and then ` -- reason`.
  - Shell: every `# shellcheck ... disable=...` directive needs a `# reason` on
    the same line.
  - `.shellcheckrc`: every `disable=` needs a comment with text on the line
    directly above it.

    python3 scripts/lint_suppressions.py

Stdlib only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOQA = re.compile(r"#\s*(?:(?:ruff|flake8)\s*:\s*)?noqa\b(?P<rest>.*)", re.IGNORECASE)
RUFF_RANGE = re.compile(r"#\s*ruff:\s*(?:disable|enable)\b(?P<rest>.*)", re.IGNORECASE)
CODES = r"[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*"
NOQA_REASON = re.compile(rf"\s*:\s*{CODES}\s+--\s+\S")
RANGE_REASON = re.compile(rf"\s*\[\s*{CODES}\s*\]\s+--\s+\S", re.IGNORECASE)
SHELL_DISABLE = re.compile(r"#\s*shellcheck\b[^#\n]*\bdisable=[A-Za-z0-9,]+[^#\n]*(?P<tail>.*)")


def python_problems(name: str, text: str) -> list[str]:
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        found = NOQA.search(line)
        if found and not NOQA_REASON.match(found.group("rest")):
            problems.append(f"{name}:{number}: noqa without codes and ' -- reason'")
        found = RUFF_RANGE.search(line)
        if found and not RANGE_REASON.match(found.group("rest")):
            problems.append(f"{name}:{number}: ruff disable/enable without codes and ' -- reason'")
    return problems


def shell_problems(name: str, text: str) -> list[str]:
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        found = SHELL_DISABLE.search(line)
        if found and not re.match(r"#\s*\S", found.group("tail")):
            problems.append(f"{name}:{number}: shellcheck disable without a same-line '# reason'")
    return problems


def shellcheckrc_problems(name: str, text: str) -> list[str]:
    problems = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.strip().startswith("disable="):
            continue
        above = lines[index - 1].strip() if index else ""
        if not re.match(r"#\s*\S", above):
            problems.append(f"{name}:{index + 1}: disable= without a comment directly above")
    return problems


def check(root: Path = ROOT) -> list[str]:
    problems = []
    python_files = [
        *root.glob("plugins/**/*.py"),
        *root.glob("scripts/**/*.py"),
        root / "plugins/semanticly/scripts/semanticly",
    ]
    for path in python_files:
        if path.is_file():
            problems += python_problems(
                path.relative_to(root).as_posix(), path.read_text(encoding="utf-8")
            )
    for path in [*root.glob("plugins/**/*.sh"), *root.glob("scripts/*.sh")]:
        problems += shell_problems(path.relative_to(root).as_posix(), path.read_text("utf-8"))
    rc = root / ".shellcheckrc"
    if rc.exists():
        problems += shellcheckrc_problems(".shellcheckrc", rc.read_text(encoding="utf-8"))
    return problems


if __name__ == "__main__":
    found = check()
    print("\n".join(found) if found else "Every suppression carries a reason.")
    sys.exit(1 if found else 0)

#!/usr/bin/env python3
"""Fail when a lint suppression has no written reason.

Checked, outside tests:
  - A Python noqa comment needs codes, then ` -- reason`. A bare one is
    refused by ruff's PGH004 and again here.
  - `# shellcheck disable=...` needs `# reason` after it on the same line, or a
    plain comment on the line above.
  - `disable=` in .shellcheckrc needs a comment on the line above.

    python3 scripts/lint_suppressions.py

Stdlib only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOQA = re.compile(r"#\s*noqa\b(?P<rest>.*)", re.IGNORECASE)
NOQA_WITH_REASON = re.compile(r":\s*[A-Z]+[0-9]+(\s*,\s*[A-Z]+[0-9]+)*\s+--\s+\S")
DISABLE = re.compile(r"#\s*shellcheck\s+disable=[A-Za-z0-9,]+(?P<rest>.*)")
SHELLCHECK_DISABLE = re.compile(r"#\s*shellcheck\s+disable=")


def python_problems(name: str, text: str) -> list[str]:
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        found = NOQA.search(line)
        if found and not NOQA_WITH_REASON.match(found.group("rest")):
            problems.append(f"{name}:{number}: noqa without codes and ' -- reason'")
    return problems


def is_plain_comment(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("#") and not re.match(r"#\s*shellcheck\b", stripped)


def shell_problems(name: str, text: str) -> list[str]:
    problems = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        found = DISABLE.search(line)
        if not found:
            continue
        same_line = re.match(r"\s*#\s*\S", found.group("rest"))
        above = index > 0 and is_plain_comment(lines[index - 1])
        if not (same_line or above):
            problems.append(f"{name}:{index + 1}: shellcheck disable without a reason")
    return problems


def shellcheckrc_problems(name: str, text: str) -> list[str]:
    problems = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip().startswith("disable=") and not (
            index > 0 and lines[index - 1].strip().startswith("#")
        ):
            problems.append(f"{name}:{index + 1}: disable= without a comment above it")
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
    for path in root.glob("plugins/**/*.sh"):
        problems += shell_problems(path.relative_to(root).as_posix(), path.read_text("utf-8"))
    rc = root / ".shellcheckrc"
    if rc.exists():
        problems += shellcheckrc_problems(".shellcheckrc", rc.read_text(encoding="utf-8"))
    return problems


if __name__ == "__main__":
    found = check()
    print("\n".join(found) if found else "Every suppression carries a reason.")
    sys.exit(1 if found else 0)

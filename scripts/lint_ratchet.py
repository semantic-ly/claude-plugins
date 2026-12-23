#!/usr/bin/env python3
"""Fail when ruff finds more violations than lint-baseline.json records.

Ruff has no baseline of its own. The baseline is a checked-in count of
violations per file and rule. New code must be clean, so a count may not rise
and a (file, rule) pair that is not in the baseline may not appear. A count
that falls is fine; run with --update to record it. --update refuses to write
a baseline that has grown.

    python3 scripts/lint_ratchet.py            # check
    python3 scripts/lint_ratchet.py --update   # lower the baseline
    python3 scripts/lint_ratchet.py --against OLD.json
        # fail when lint-baseline.json holds more than OLD.json (CI passes the
        # base branch's copy, so editing the baseline cannot beat the check)

Needs `ruff` on PATH (CI pins the version) and nothing else.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "lint-baseline.json"


def count(diagnostics: list[dict], root: Path) -> dict[str, dict[str, int]]:
    """Group ruff's JSON diagnostics into {file: {rule: count}}."""
    counts: dict[str, Counter] = {}
    for item in diagnostics:
        path = Path(item["filename"]).resolve().relative_to(root).as_posix()
        counts.setdefault(path, Counter())[item["code"] or "syntax-error"] += 1
    return {path: dict(sorted(rules.items())) for path, rules in sorted(counts.items())}


def grown(baseline: dict, current: dict) -> list[str]:
    """One line for each (file, rule) whose count is above the baseline."""
    lines = []
    for path, rules in current.items():
        for rule, number in rules.items():
            allowed = baseline.get(path, {}).get(rule, 0)
            if number > allowed:
                lines.append(f"{path}: {rule} {allowed} -> {number}")
    return lines


def shrunk(baseline: dict, current: dict) -> list[str]:
    """One line for each (file, rule) whose count is below the baseline."""
    lines = []
    for path, rules in baseline.items():
        for rule, allowed in rules.items():
            number = current.get(path, {}).get(rule, 0)
            if number < allowed:
                lines.append(f"{path}: {rule} {allowed} -> {number}")
    return lines


def run_ruff() -> list[dict]:
    done = subprocess.run(
        ["ruff", "check", "--output-format", "json", "--exit-zero", str(ROOT)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if done.returncode != 0:
        sys.stderr.write(done.stderr)
        raise SystemExit(f"ruff failed with exit status {done.returncode}")
    return json.loads(done.stdout)


def against(argv: list[str]) -> int:
    """Compare the checked-in baseline with the base branch's copy."""
    old = json.loads(Path(argv[argv.index("--against") + 1]).read_text(encoding="utf-8"))
    new = json.loads(BASELINE.read_text(encoding="utf-8"))
    worse = grown(old, new)
    if worse:
        print("lint-baseline.json holds more than the base branch's copy:")
        print("\n".join(f"  {line}" for line in worse))
        print("The baseline may only shrink. Fix the violations instead.")
        return 1
    print("lint-baseline.json does not exceed the base branch's copy.")
    return 0


def main(argv: list[str]) -> int:
    if "--against" in argv:
        return against(argv)
    update = "--update" in argv
    first_run = not BASELINE.exists()
    baseline = {} if first_run else json.loads(BASELINE.read_text(encoding="utf-8"))
    current = count(run_ruff(), ROOT)
    total = sum(sum(rules.values()) for rules in current.values())
    worse = grown(baseline, current)
    if worse and not (update and first_run):
        print("Lint violations rose above lint-baseline.json:")
        print("\n".join(f"  {line}" for line in worse))
        print("Fix them. The baseline may only shrink.")
        return 1
    better = shrunk(baseline, current)
    if update:
        BASELINE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {BASELINE.name}: {total} violations.")
        return 0
    if better:
        print("Violations fell below the baseline; run with --update to record it:")
        print("\n".join(f"  {line}" for line in better))
        return 1
    print(f"Lint ratchet holds: {total} baselined violations, none new.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

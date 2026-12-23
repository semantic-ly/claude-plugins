#!/usr/bin/env python3
"""Fail when ruff finds more violations than lint-baseline.json records.

Ruff has no baseline of its own. The baseline is a checked-in count of
violations per file and rule. New code must be clean, so a count may not rise
and a (file, rule) pair that is not in the baseline may not appear. A count
that falls also fails until the baseline is lowered with --update, so the gain
is kept.

    python3 scripts/lint_ratchet.py                  # check
    python3 scripts/lint_ratchet.py --update         # lower the baseline
    python3 scripts/lint_ratchet.py --against OLD    # compare two baselines

--update refuses to write a baseline that has grown. It creates one only when
none exists. --against fails when lint-baseline.json holds more than the file
OLD; CI passes the base branch's copy, so editing the baseline cannot beat the
check. Linting does not run on tests (see ruff.toml).

Needs `ruff` on PATH (the version is pinned in scripts/lint-requirements.txt)
and nothing else.
"""

from __future__ import annotations

import argparse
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


def total(counts: dict) -> int:
    return sum(sum(rules.values()) for rules in counts.values())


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


def report(title: str, lines: list[str]) -> None:
    print(title)
    print("\n".join(f"  {line}" for line in lines))


def against(old_path: Path, new_path: Path) -> int:
    """Compare a baseline with the base branch's copy of it."""
    old = json.loads(old_path.read_text(encoding="utf-8"))
    new = json.loads(new_path.read_text(encoding="utf-8"))
    worse = grown(old, new)
    if worse:
        report("The baseline holds more than the base branch's copy:", worse)
        print("The baseline may only shrink. Fix the violations instead.")
        return 1
    print("The baseline does not exceed the base branch's copy.")
    return 0


def check(update: bool, baseline_path: Path = BASELINE) -> int:
    """Compare ruff's findings with the baseline; with `update`, lower it."""
    if not baseline_path.exists() and not update:
        print(f"{baseline_path.name} is missing. Create it with --update.")
        return 1
    creating_baseline = not baseline_path.exists()
    baseline = {} if creating_baseline else json.loads(baseline_path.read_text(encoding="utf-8"))
    current = count(run_ruff(), ROOT)
    worse = grown(baseline, current)
    if worse and not creating_baseline:
        report("Lint violations rose above the baseline:", worse)
        print("Fix them. The baseline may only shrink.")
        return 1
    if update:
        baseline_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {baseline_path.name}: {total(current)} violations.")
        return 0
    better = shrunk(baseline, current)
    if better:
        report("Violations fell below the baseline; run with --update to record it:", better)
        return 1
    print(f"Lint ratchet holds: {total(current)} baselined violations, none new.")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--update", action="store_true", help="lower the baseline")
    parser.add_argument("--against", type=Path, metavar="OLD", help="the base branch's baseline")
    args = parser.parse_args(argv)
    if args.against:
        return against(args.against, BASELINE)
    return check(args.update)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

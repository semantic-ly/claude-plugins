#!/usr/bin/env bash
# The repository's lint gate. CI's "Lint" job runs this same script.
#
#   scripts/lint.sh
#
# Needs ruff at the version in scripts/lint-requirements.txt
# (`pip install -r scripts/lint-requirements.txt`) and either shellcheck at
# SHELLCHECK_VERSION below or Docker.
set -euo pipefail
cd "$(dirname "$0")/.."

# The one place the shellcheck version is written. The image digest is that
# version's.
SHELLCHECK_VERSION="0.10.0"
SHELLCHECK_IMAGE="koalaman/shellcheck@sha256:2097951f02e735b613f4a34de20c40f937a6c8f18ecb170612c88c34517221fb"
SHELL_FILES=(plugins/semanticly/hooks/*.sh scripts/*.sh)

wanted="$(sed -n 's/^ruff==//p' scripts/lint-requirements.txt)"
have="$(ruff --version | awk '{print $2}')"
if [ "$have" != "$wanted" ]; then
  echo "lint: ruff $have is installed, the pin is $wanted" >&2
  exit 1
fi

echo "== ruff check (against lint-baseline.json)"
# Ruff has no baseline of its own, so the ratchet stands in for a bare
# `ruff check`: it fails on any violation the baseline does not record.
python3 scripts/lint_ratchet.py

echo "== ruff format --check"
ruff format --check .

echo "== suppressions carry a reason"
python3 scripts/lint_suppressions.py

echo "== lint tool unit tests"
python3 -m unittest discover -s tests/lint -t tests/lint

echo "== shellcheck"
if command -v shellcheck >/dev/null 2>&1 \
  && shellcheck --version | grep -q "^version: $SHELLCHECK_VERSION$"; then
  shellcheck "${SHELL_FILES[@]}"
else
  docker run --rm -v "$PWD:/mnt:ro" -w /mnt "$SHELLCHECK_IMAGE" "${SHELL_FILES[@]}"
fi

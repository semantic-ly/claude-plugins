#!/usr/bin/env bash

# Appends one record per hook run to ~/semanticly-hook-probe.log.
# It makes no network request and prints nothing, so no hook output
# reaches the model.

log="${HOME}/semanticly-hook-probe.log"
payload="$(head -c 65536)"

{
  printf '=== %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf 'argc: %s\n' "$#"
  i=1
  for arg in "$@"; do
    printf 'argv[%s]: %s\n' "$i" "$arg"
    i=$((i + 1))
  done
  printf 'uname: %s\n' "$(uname -sm 2>/dev/null)"
  printf 'shell: %s\n' "${BASH_VERSION:-unknown}"
  printf 'pid: %s ppid: %s\n' "$$" "$PPID"
  printf 'CLAUDE_PROJECT_DIR: %s\n' "${CLAUDE_PROJECT_DIR-<unset>}"
  printf 'CLAUDE_PLUGIN_ROOT: %s\n' "${CLAUDE_PLUGIN_ROOT-<unset>}"
  printf 'HOME: %s\n' "$HOME"
  printf 'payload: %s\n' "$payload"
} >> "$log" 2>/dev/null

exit 0

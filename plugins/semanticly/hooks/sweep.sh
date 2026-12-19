#!/usr/bin/env bash
#
# SessionStart, async. Posts every session the project's
# transcript directory holds past the server's cursor, so a session that ended
# without a `SessionEnd` still reaches the repository. The directory is the
# one holding the payload's `transcript_path`, and each `*.jsonl` in it is one
# session whose stem is its id.
#
# The repository comes from the nearest `.semanticly` at or above
# CLAUDE_PROJECT_DIR. With none, the helper reads the record session start left
# for a default, waiting up to 20 seconds for it, and the sweep then runs under
# the default (`--under-default`), so the CLI passes over every transcript that
# belongs to another repository. The helper checks that `login` showed the
# default's statements before this wrapper starts the CLI. With neither source
# the hook does nothing. `"capture": false` ends it first, in silence. Cowork's
# project dir is /private/var/empty and its transcripts are not a Claude Code
# project's, so it runs no sweep.
#
# This wrapper execs the bundled CLI and speaks no HTTP of its own. Every path
# exits 0 with at most one line on stderr, which is the hook log.

set -u

note() { printf 'semanticly[sweep]: %s\n' "$1" >&2; }

COWORK_PROJECT_DIR=/private/var/empty

# hook_inputs.py's EXIT_STOP and EXIT_OFF.
INPUTS_STOP=3
INPUTS_OFF=4

if [ "${CLAUDE_PROJECT_DIR:-}" = "$COWORK_PROJECT_DIR" ]; then
  exit 0
fi

root="${CLAUDE_PLUGIN_ROOT:-}"
if [ -z "$root" ]; then
  root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)" || root=""
fi
cli="$root/scripts/semanticly"

if [ ! -x "$cli" ]; then
  note "no runnable CLI at <plugin root>/scripts/semanticly; nothing swept"
  exit 0
fi

py=""
# Tells the CLI, and each child it starts, that a hook started the run, so a
# keychain call in its fail-closed delete gets the short allowance (Task 4.1).
export SEMANTICLY_FROM_HOOK=1
[ -r "$root/hooks/find-python.sh" ] && . "$root/hooks/find-python.sh"
if [ -z "$py" ]; then
  note "no Python 3.9 or later is on PATH; nothing swept"
  exit 0
fi

# Each child's stderr lands here, so the log carries one line of it and no
# more. The cleanup trap is armed only for a file mktemp made, so the
# /dev/null fallback is never removed.
errlog="$(mktemp)" && trap 'rm -f "$errlog"' EXIT || errlog=/dev/null
last_line() { grep -v '^[[:space:]]*$' "$errlog" | tail -n 1; }

# The repository, the directory of the payload's `transcript_path`,
# `under-default` or nothing, then the payload's session id, one per line.
reader_exit=0
located="$("$py" "$root/hooks/hook_inputs.py" sweep 2>"$errlog")" || reader_exit=$?
case "$reader_exit" in
  0) ;;
  "$INPUTS_OFF") said="$(last_line)"; [ -n "$said" ] && note "$said"; exit 0 ;;
  "$INPUTS_STOP") note "$(last_line)"; exit 0 ;;
  *) note "the hook's input reader failed: $(last_line); nothing swept"; exit 0 ;;
esac
repo="$(printf '%s\n' "$located" | sed -n 1p)"
directory="$(printf '%s\n' "$located" | sed -n 2p)"
under="$(printf '%s\n' "$located" | sed -n 3p)"
session="$(printf '%s\n' "$located" | sed -n 4p)"

if [ -z "$repo" ]; then
  exit 0
fi

if [ -z "$directory" ]; then
  note "the hook payload named no transcript; nothing swept"
  exit 0
fi

# The CLI's stdout is the per-session answer, which nobody reads in a
# background hook.
: >"$errlog"
if [ "$under" = "under-default" ]; then
  "$py" "$cli" ingest --repo="$repo" --sweep "$directory" --surface claude-code \
    --under-default --session-id="$session" >/dev/null 2>"$errlog"
else
  "$py" "$cli" ingest --repo="$repo" --sweep "$directory" --surface claude-code \
    >/dev/null 2>"$errlog"
fi

said="$(last_line)"
if [ -n "$said" ]; then
  note "${said#semanticly: }"
fi

exit 0

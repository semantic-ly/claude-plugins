#!/usr/bin/env bash
#
# SessionStart. Recalls the repository's standing layer into
# `additionalContext` and shows the person one `systemMessage`. One hook output
# carries both.
#
# The repository comes from the nearest `.semanticly` at or above
# CLAUDE_PROJECT_DIR. With none, the helper asks the CLI's start run which
# organization default applies. A default recalls only after `login` showed its
# statements in a terminal. Every other answer, and a failed branch, leaves the
# repository empty, and the message module says why. Cowork's project dir is
# /private/var/empty and its task binds by its own `recall` call, so the hook
# exits there before it reads anything.
#
# This wrapper execs the bundled CLI and does nothing else over the network. It
# speaks no HTTP and reads no database, so the plugin carries one copy of the
# auth rule rather than two. It holds no sentence. `session_message.py` holds
# them all, and the helper writes the log row for each answer.
#
# Every path exits 0 with at most one line on stderr, which is the hook log.
# The whole hook has a deadline, because Claude's first reply waits for it.
# A memory tool that blocks a coding session is worse than one that misses one.

set -u

note() { printf 'semanticly[session-start]: %s\n' "$1" >&2; }

COWORK_PROJECT_DIR=/private/var/empty

# hook_inputs.py's EXIT_STOP.
INPUTS_STOP=3

# Seconds from this line to the hook's end. `SEMANTICLY_HOOK_DEADLINE` can
# only lower it.
HOOK_DEADLINE=25

# `${CLAUDE_PLUGIN_ROOT}` is what hooks.json interpolates into the command, so
# $0 is already absolute. The derivation covers an install that expands the
# command string without exporting the variable.
root="${CLAUDE_PLUGIN_ROOT:-}"
if [ -z "$root" ]; then
  root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)" || root=""
fi
cli="$root/scripts/semanticly"

if [ ! -x "$cli" ]; then
  note "no runnable CLI at <plugin root>/scripts/semanticly; nothing recalled"
  exit 0
fi

py=""
# Tells the CLI, and each child it starts, that a hook started the run, so a
# keychain call in its fail-closed delete gets the short allowance (Task 4.1).
export SEMANTICLY_FROM_HOOK=1
[ -r "$root/hooks/find-python.sh" ] && . "$root/hooks/find-python.sh"
if [ -z "$py" ]; then
  note "no Python 3.9 or later is on PATH; nothing recalled"
  exit 0
fi

if [ "${CLAUDE_PROJECT_DIR:-}" = "$COWORK_PROJECT_DIR" ]; then
  note "Cowork binds by its own recall call; nothing recalled"
  exit 0
fi

# Each child's stderr lands here, so the log carries one line of it and no
# more. The cleanup trap is armed only for a file mktemp made, so the
# /dev/null fallback is never removed.
errlog="$(mktemp)" && trap 'rm -f "$errlog"' EXIT || errlog=/dev/null
last_line() { grep -v '^[[:space:]]*$' "$errlog" | tail -n 1; }

# The repository to recall from, the payload's session id, then one JSON
# context line for the message module, one per line. The repository is empty
# when nothing is to be recalled. The reader's one stderr line is the log row
# of the answer, joined with the start run's own line.
reader_exit=0
located="$("$py" "$root/hooks/hook_inputs.py" session-start "" "$((SECONDS + 1))" 2>"$errlog")" || reader_exit=$?
case "$reader_exit" in
  0) ;;
  "$INPUTS_STOP") note "$(last_line)"; exit 0 ;;
  *) note "the hook's input reader failed: $(last_line); nothing recalled"; exit 0 ;;
esac
said_by_reader="$(last_line)"
repo="${located%%$'\n'*}"
located="${located#*$'\n'}"
session="${located%%$'\n'*}"
context="${located#*$'\n'}"

# A repository with no session id sends nothing.
if [ -n "$repo" ] && [ -z "$session" ]; then
  [ -n "$said_by_reader" ] && note "$said_by_reader"
  exit 0
fi

# The reader bounds its scan of earlier transcripts by the seconds already
# used, rounded up, so the scan and the recall share this wrapper's clock. The
# recall gets the seconds the deadline leaves, and never less than 1. Its
# helper kills it at that cap and answers `{}`, an answer with no standing line.
answer=""
said=""
if [ -n "$repo" ]; then
  deadline="$("$py" "$root/hooks/hook_inputs.py" cap SEMANTICLY_HOOK_DEADLINE "$HOOK_DEADLINE" 2>/dev/null)" \
    || deadline="$HOOK_DEADLINE"
  remaining="$(awk -v d="$deadline" -v s="$((SECONDS + 1))" 'BEGIN { r = d - s; if (r < 1) r = 1; print r }' 2>/dev/null)"
  [ -n "$remaining" ] || remaining=1
  : >"$errlog"
  answer="$("$py" "$root/hooks/hook_inputs.py" run "$remaining" recall --repo="$repo" \
    --session="$session" --standing --json 2>"$errlog")"
  said="$(last_line)"
fi

# The one encoder reads the context line, one newline, then the recall answer.
# It prints the hook's output. A failed encoder prints nothing.
encoded=1
printf '%s\n%s' "$context" "$answer" | "$py" "$root/hooks/session_message.py" 2>/dev/null || encoded=0

# An encoder that failed leaves a session whose start printed nothing. The
# helper deletes its record, unless it is a `file` record, so the later hooks
# send nothing for it.
if [ "$encoded" = 0 ] && [ -n "$session" ]; then
  "$py" "$root/hooks/hook_inputs.py" clear "$session" >/dev/null 2>&1
fi

# The reader's line and the recall's line share the one log line.
message="$said_by_reader"
if [ -n "$said" ]; then
  message="${message:+$message; }${said#semanticly: }"
elif [ "$encoded" = 0 ]; then
  message="${message:+$message; }could not read the recall answer; the session starts without it"
fi
if [ -n "$message" ]; then
  note "$message"
fi

exit 0

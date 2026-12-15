# SessionEnd timing probe

This sheet records how Claude Code ends `SessionEnd` hooks, synchronous and asynchronous, when a session ends. `ingest.sh` and `memory.sh` upload at `SessionEnd`, as asynchronous hooks. §14.3 and B-next of `docs/plans/2026-12-10-apps-capture-and-recall.md` rest on this result.

**Rerun it whenever the plugin's minimum Claude Code version rises,** and record the result below. The documentation and Claude Code 2.1.332 disagree on `claude -p` (see "Results").

## What it settles

| Question | What depends on it |
|---|---|
| Does the 1.5-second `SessionEnd` budget cancel a synchronous hook, and an asynchronous one? | Whether `ingest.sh` can finish its upload at session end |
| Does an asynchronous hook, and a child it starts, outlive Claude Code's exit? | The same, and whether a detached upload would help |
| Does `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` change either? | Whether the README should mention it |
| Is the result the same for `/exit`, a hangup, a closed terminal and `claude -p`? | Each way a person ends a session |

## What the probe does

- The files are in `docs/testing/sessionend-timing/`:
  - `hook.sh` is a throwaway hook. It logs a start line, starts a background child that logs 7 seconds later, sleeps 5 seconds, and then logs an end line.
  - `drive.py` starts one Claude Code session and ends it one of four ways: `/exit`, a SIGHUP to claude, closing the pty, or `claude -p` finishing.
  - `matrix.sh` writes a settings file with two `SessionEnd` hooks, `async` (with `"async": true`) and `sync`. It then runs all four ways twice with the variable unset and twice with it at 10000.
- It sends nothing to Semantic.ly. Each of its 16 sessions sends Claude Code's model the one prompt "Reply with OK.", and nothing else.
- It runs Claude Code with `--setting-sources project --settings <run>/hooks-settings.json` from an empty folder. So no user hook and no plugin hook runs, the `semanticly` plugin's included.

## How to run it

1. Check that `~/.semanticly` is unchanged before and after: `ls -la ~/.semanticly`.
2. Run `docs/testing/sessionend-timing/matrix.sh /path/to/an/empty/folder`. It takes about 8 minutes.
3. Read `<folder>/log.txt`. Each line is an event, a time in milliseconds and the run's tag. A hook has finished when its `end` line is there.

**Caveat.** The first interactive session shows the workspace-trust dialog for the empty `proj` folder, and `drive.py` accepts it. That writes to `~/.claude.json`.

## Results

### 2026-12-15, Claude Code 2.1.332, macOS

The raw log is `docs/testing/sessionend-timing/results/2026-12-15-claude-2.1.332.log`. `claude-platform-expert` ran the probe.

Times are in seconds after the trigger, and each cell gives both runs. For `-p` the trigger is the launch, so its times include about 5 seconds of start-up and the model's answer. Every hook wrote its start line in every run.

| How the session ended | Variable | `async` end written | `sync` end written | claude gone |
|---|---|---|---|---|
| `/exit` | unset | yes, 5.55 / 5.67 | no, cancelled | 2.2 / 2.4 |
| `/exit` | 10000 | yes, 5.51 / 5.57 | yes, 5.51 / 5.56 | 5.8 / 5.9 |
| SIGHUP to claude | unset | yes, 5.45 / 5.52 | no, cancelled | 2.3 / 2.3 |
| SIGHUP to claude | 10000 | yes, 5.47 / 5.48 | yes, 5.47 / 5.48 | 5.8 / 5.8 |
| pty closed | unset | yes, 5.20 / 5.26 | no, cancelled | 2.2 / 2.4 |
| pty closed | 10000 | yes, 5.21 / 5.22 | yes, 5.21 / 5.22 | 5.8 / 5.8 |
| `claude -p` | unset | yes, 10.16 / 9.88 | no, cancelled | 7.2 / 7.0 |
| `claude -p` | 10000 | yes, 10.18 / 10.05 | yes, 10.18 / 10.05 | 10.6 / 10.5 |

- **The 1.5-second budget cancels synchronous `SessionEnd` hooks only.** With the variable unset, claude exited about 1.7 seconds after the hooks started. The synchronous hook was cancelled, and its child died with it. `-p`'s debug log reads `SessionEnd hook [...hook.sh sync] failed: Hook cancelled`.
- **Asynchronous hooks ran to completion in all 16 runs,** and each one's child wrote its line after claude had exited.
- **The variable at 10000 made claude wait for the synchronous hook,** which then finished. Whether claude also waits for an asynchronous hook is not shown, because both hooks ended together.
- **The documentation says `claude -p` kills asynchronous hooks still running at teardown. That did not happen here.** A later version may do it.
- **Not tested:**
  - closing a real terminal window (tmux was not installed, so a pty and SIGHUP stood in);
  - `/clear` and `/resume`;
  - a hook that ignores SIGTERM or detaches;
  - Windows;
  - any other version.

  The 1.5-second figure is inferred from the 1.7 seconds observed.

### The network part of an upload, 2026-12-15 (an estimate)

This is an estimate, not a measured upload. Five GETs to `https://api.semantic.ly/healthz` from the same Mac sent no content.

| GET | Median |
|---|---|
| On a new connection | 0.104 seconds, of which 0.070 seconds was the TLS handshake. The first GET also spent 0.18 seconds on DNS |
| On a reused connection | 0.024 seconds |

- **One handshake and four requests** would take about 0.18 seconds.
- **The CLI takes longer.** It opens a connection for each of an upload's four requests (MCP `initialize`, `notifications/initialized`, the cursor read and the post), so it takes about 0.42 seconds, plus up to 0.18 seconds of DNS.
- **A whole upload usually takes about 0.9 to 1.1 seconds.** That adds the local part measured on 2026-12-15, 0.40 to 0.49 seconds, and a keychain read. The server's own time for the post is not in `/healthz` and is not counted.

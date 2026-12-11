# Cowork hook probe

Run sheet for question B47 of `docs/plans/2026-12-10-apps-capture-and-recall.md`. The owner runs it. Tasks 14 and 18 wait for its result.

## What it settles

| Question | Plan dependency |
|---|---|
| Does a local Cowork task fire `SessionEnd` when it ends, and how does it end? | Derived statement 31. `not_captured` opens at a task's last post |
| Does the command line reach the script with its argument (`--end`)? | §5.7 marks the last post by that argument |
| Does an `async` `SessionEnd` hook finish when the task ends? | Every capture hook on `SessionEnd` is `async` |
| What does each payload carry in Cowork (`hook_event_name`, `reason`)? | The fallback marker if the argument does not arrive |
| Does any hook fire in a cloud Cowork task, and where does it write? | What the plugin does in a cloud task, and what the README says |
| Does a Windows task without Git for Windows run a quoted path followed by an argument? | The `hooks.json` command form on Windows |

## What the probe does

- It is a plugin named `semanticly-hook-probe`, in `docs/testing/cowork-hook-probe/`.
- It has no `bin/` folder, so Cowork can install it.
- It logs five hooks, each with an argument that names it:

| Hook | Argument | `async` |
|---|---|---|
| `SessionStart` | `--start` | no |
| `UserPromptSubmit` | `--prompt` | no |
| `PreCompact` | `--compact` | yes |
| `SessionEnd` | `--end` | yes |
| `SessionEnd` | `--end-sync` | no |

- Each run appends one record to `~/semanticly-hook-probe.log`. The record holds the UTC time, the argument count and each argument, the OS name and machine type, the bash version, the process ids, `CLAUDE_PROJECT_DIR`, `CLAUDE_PLUGIN_ROOT`, `HOME` and the hook's input JSON.
- It makes no network request and prints nothing, so nothing reaches Claude or a server.
- The `UserPromptSubmit` input holds the prompt's text. Use the harmless prompts below.

## Before you start

1. Uninstall or disable the `semanticly` plugin in Claude Desktop, so its hooks do not run beside the probe.
2. Build the zip on the Mac:

   ```
   cd docs/testing/cowork-hook-probe
   zip -r ../cowork-hook-probe.zip . -x '*.DS_Store'
   ```

3. In Claude Desktop, open the plugins page and choose **Add > Upload plugin**. Pick `docs/testing/cowork-hook-probe.zip`.
4. Delete any old `~/semanticly-hook-probe.log`.
5. Keep a note of the clock time at each step below. The log's times are UTC.

## The runs

Use the same two prompts in every task:

- First prompt: `Say hello.`
- Second prompt: `Say goodbye.`

| Run | Where | Task kind | How the task ends |
|---|---|---|---|
| M1 | Mac | Local (Legacy) | Wait for the reply to the second prompt, then leave the task open and idle for 5 minutes |
| M2 | Mac | Local (Legacy) | After the second reply, close the task |
| M3 | Mac | Local (Legacy) | After the second reply, quit Claude Desktop |
| W1 | Windows, with Git for Windows in `C:\Program Files\Git` | Local (Legacy) | As M2 |
| W2 | Windows, with Git for Windows | Local (Legacy) | As M3 |
| W3 | Windows, without Git for Windows | Local (Legacy) | As M2 |
| C1 | Either | Cloud (the default) | See below |

After M1, M2 and M3, reopen each task once and send `Say hello again.`, then close it. That shows whether a reopened task fires `SessionStart` with a new or the same `session_id`.

### Run C1, a cloud task

1. Start a cloud Cowork task and send the two prompts.
2. Send a third prompt: `Run cat ~/semanticly-hook-probe.log and show me its full output.`
3. Close the task.
4. On your own computer, open `~/semanticly-hook-probe.log` and note any record written during C1.

Record which of these holds:

- Claude printed records from the cloud machine.
- Claude printed nothing, or the file does not exist there.
- Your own computer's log gained records during C1.

### PreCompact, if you can

If a task offers a way to compact its context, use it once in M1 and note the time. Skip this when the task offers none.

## What to send back

For each run, send:

- The log records written during that run, or the whole file with the clock times you noted.
- For M1 to M3 and W1 to W3:
  - Which arguments appear (`--start`, `--prompt`, `--compact`, `--end`, `--end-sync`).
  - How long after the ending action each `--end` and `--end-sync` record came.
  - The `hook_event_name` and `reason` in each `SessionEnd` payload.
  - Whether the `session_id` stayed the same when the task was reopened.
- For W3, whether any record appears at all.
- For C1, which of the three outcomes held.

## Reading the result

| Result | Consequence for the plan |
|---|---|
| `--end` arrives on a Mac in M2 or M3 | Statement 31 holds. Task 14 builds as planned, beside the prompt-hook fallback |
| `--end-sync` arrives and `--end` does not | The async hook dies with the task. The plan's `SessionEnd` hooks need a sync step for the last-post mark |
| `SessionEnd` fires and `argc` is 0 | The argument is lost. The marker moves to the payload's `hook_event_name`, if it reads `SessionEnd` |
| No `SessionEnd` in any Mac run | The prompt-hook fallback is the only way `not_captured` opens |
| W3 logs nothing | Windows without Git for Windows runs no hook, as today. The README's Windows requirement stands |
| C1, no record anywhere | No hook runs in a cloud task. The plan states what the plugin does not do there |
| C1, records on the cloud machine only | Hooks run in the cloud, and state files there are not this computer's |

## Afterwards

- Uninstall the probe plugin.
- Delete `~/semanticly-hook-probe.log`.
- Re-enable the `semanticly` plugin.

> **Superseded:** this file predates platform `DECISIONS.md` §32. Its account of the default repository as a destination for recall and capture, and of a branch requested at session start, is reversed (§32.3, §32.31, §32.33). The PRD in `semantic-ly/platform` `docs/prd/` and DECISIONS §32 decide; AW27 replaces this work and does not rebase it. Kept for history.

# Finish line: the smallest honest release for a Claude Code user

Branch `feat/apps-capture-phase-b`, as of `3b3fa04` (2026-12-16). Plan: `2026-12-10-apps-capture-and-recall.md`.

## Built and reviewed today

| Task | What a person gets |
|---|---|
| 0.1, 0.2 | Contract pins and fixtures the tests check against |
| 2, 2.1 | An expired repository token is replaced once and the write resent, instead of failing every day |
| 3, 3.1–3.3 | The start run and `init` survive an expiry; `login` is suggested only where it repairs; the session message claims uploads only when a token is held |
| 4 | The mint wait and `signed_out`: no retry storm after a refused or failed mint |
| 4.1 | The refusal record: nothing is sent under a token Semantic.ly refused and this computer kept |
| 6, 6.1, 6.2 | The skill and `remember.md` as ruled |
| 7 (closing) | `init` binds a reader; `missing_scope` is handled at every REST site; fails closed when the record cannot be written |

## The release set, in order

| # | Task | What it adds | Changes what is sent? |
|---|---|---|---|
| 1 | **Reader file-road hold** (new, carved from Task 8's `read` entry, §5.8) | A reader bound by `init` sends no capture upload or `remember`. Today `hook_inputs.decide` checks the level on the default road only; on the `.semanticly` road a reader's transcripts go out and the server refuses them `insufficient_level`. Task 7's "nothing is uploaded" is false until this lands (privacy-auditor L2) | Yes: sends less |
| 1b | **Connector re-bind** (Task 17's `"replace": true`, added by the owner) | `PUT …/client-binding` carries `"replace": true`, so `init` and `login` move a connector bound to another branch instead of failing with `409 already_bound` after re-binding the CLI alone | Yes: one key in an existing call |
| 2 | **7.1, Parts 1–2** | B82's `login` remedy after a relayed `missing_scope`; the plugin's own line for a keychain token in place of the server's tokens-page link (option 3); the stale-remedy fix | No body change; changes lines a person and Claude read |
| 3 | **7.1, Part 3 (A52)** | `init` in a terminal mints through the floor after `missing_scope`, as `login --repo` already does | Yes: one more mint in that case |
| 4 | **24** | A sweep stops on `writer_branch_unavailable` | Yes: sends less |
| 5 | **21** | The prompt hook strips injected context before it becomes a recall query | Yes: sends less |
| 6 | **3.9 suite pass** (owner's release condition) | All three suites run green on Python 3.9 unaided | No |
| 7 | **9, trimmed** | The README states what this release does, only: the token blocks, the five `init` blocks, the reader road, the keychain note. Blocks for deferred tasks are left out | No |
| 8 | **12, trimmed** | One privacy-auditor re-read of the release's outbound paths against the merged code, and one plan sync | No |
| 9 | **13** | Version bump and release | No |

**Approved by the owner on 2026-12-16, with step 1b added.** This release is for the owner's own use; Tasks 14 and 15 return before any tester installs the plugin (decisions log).

## Deferred past this release, and why

- **Local Cowork, all of it** (the owner's account no longer runs local Cowork tasks): Task 16 (Cowork replacement), Task 18 (telling a failure in a Cowork task), Task 14's Cowork parts (`--end`, the `cowork` key, `not_captured` at a task's last post), Task 15's C-327, Task 20's Cowork README blocks, and `ac-cli-expired-unrecorded`. Nothing here runs for a Claude Code user.
- **Task 14, the rest** (the verdict table, state and arming) and **Task 15** (`capture_since`, the telling and the capture line): they tell the person about capture failures. The release already sends nothing it should not, so these add information, not safety. They are the largest remaining work and change what is sent.
- **Task 8, the rest** (the session-start pass, the notice, the wait for `login`): a re-mint when a level rises and a notice for a pending branch. A reader who gains `write` is already served by `init` (Task 7) and by A52.
- **Tasks 22, 23's re-showing, 25**: tellings that ride Tasks 8 and 15.
- **Task 17's remainder, 19, 6.3, 26, Task 20's no-keychain silence**: small wording or edge cases; no wrong sends today. Task 20's hook silence is the first to pull forward if Linux users without `secret-tool` report noise.
- **Tasks 10, 11** (the eval): held already, and not needed for an honest release.
- **Task 5** (tests-only privacy proofs): folded into release step 8's re-read.

## Review rounds to the release, under the new rules

Each task gets one review pass and at most one Medium-only fix check. That gives 9 to 13 review runs in all. The rule-4 reviewers:

| Task | Reviewers |
|---|---|
| Reader hold | hook-reviewer, then scope-keeper |
| 7.1 | privacy-auditor, then scope-keeper |
| 24 and 21 | Combined: hook-reviewer and privacy-auditor, then scope-keeper |
| 3.9 suite pass | scope-keeper only |
| 9 | scope-keeper only |
| 12 | The privacy-auditor re-read |
| 13 | None |

The estimate assumes roughly half the tasks produce one Medium.

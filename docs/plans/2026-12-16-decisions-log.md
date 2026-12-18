# Decisions log and later-pass list

The owner's working rules of 2026-12-16 replace per-ruling plan passes with this log. The plan
(`2026-12-10-apps-capture-and-recall.md`) is updated once, when each task closes.

## Decisions

| Date | Decision | Source |
|---|---|---|
| 2026-12-16 | Working rules: one review, then one fix round for Medium or higher only, checked once by one reviewer scoped to its diff. Low and Info go to the later-pass list below. Defaults are taken without stopping unless they change what leaves the machine, a sentence a person or model reads, or an owner ruling. privacy-auditor only when what is sent or stored changes; hook-reviewer only when hook scripts or their inputs change; scope-keeper once per task, at its end | Owner |
| 2026-12-16 | Task 7's closing fix: the start run's connector refusal (site 11) reports `token_held` false, written record or deleted token, so the session message promises no upload | scope-keeper's Medium on `33fd268`, built at `3b3fa04` |
| 2026-12-16 | The unrecorded line at `whoami` and at `init`'s floor end (token held before the run) carries statement 95's remedy where no run replaces the token | Owner's answer 2, built at `3b3fa04` |
| 2026-12-16 | A52 (mint through the floor for `init` in a terminal after `missing_scope`) reaches sites 1 and 2 only, not the connector call (site 10) | Owner's answer 3 |
| 2026-12-16 | `provision_both` ends its poll after a refused connector call; pinned by `test_a_pending_provision_is_not_polled_again_after_the_connectors_call_is_refused` | Owner's answer 4, test at `07273a2` |
| 2026-12-16 | **Task 7 closed**: scope-keeper's diff check of `33fd268..3b3fa04` found the Medium closed and nothing Medium or higher | scope-keeper |
| 2026-12-16 | Task 7.1 and Task 14 do not start until the owner answers the finish-line proposal | Owner |
| 2026-12-16 | The finish line's release set and order are approved; A52 stays in | Owner |
| 2026-12-16 | **This release is for the owner's own use.** Tasks 14 and 15 return before any tester installs the plugin, because ruling 15 on the hook roads is not met without them | Owner, item 4 |
| 2026-12-16 | Task 17's `"replace": true` was not built: `bind_connector` sent `{"client_id", "branch"}` alone. With the connector bound to another branch, the server at the pin answers `409 already_bound` (`client_bind.go` at one-shot `9e9f4d34`); `init` had already re-bound the CLI, printed the refusal, wrote no `.semanticly` and exited 1, and `login`'s `bind_both` did the same. The smallest fix, `"replace": true` in `bind_connector`'s body (ruling 25), joins the release set as step 1b, ahead of step 2. D133's "no PUT when the CLI already holds the branch" stays in Task 17's deferred remainder | Owner, item 1; read from the code |
| 2026-12-16 | A52's tests: only a test whose purpose is `init` at a terminal after `missing_scope` changes; every test of the floor in a hook-started run stays. The tests are listed in Task 7.1's defaults table, with no stop | Owner, item 2 |
| 2026-12-16 | Step 7's README describes nothing deferred. It must not say the person is told when capture fails, and it says plainly what happens to a failed upload in this release | Owner, item 3 |
| 2026-12-16 | Step 1, the reader hold, is built as a per-repository level store, not as §5.8's `shown.json`. Every recall stores the `level` it answered in `~/.semanticly/levels.json`, which holds no token. `init` stores the level its repository list answered. Under a `.semanticly` file a stored `read` holds the CLI's `remember`, and off a default it holds the sweep, with the existing `READ_ONLY` line and no request. The transcript and memory arms were already held by the session's recalled level (`capture_allowed`). The next recall lifts a hold | Built at `7b75b9a` and `4076af0`. privacy-auditor's M1 closed by `4076af0` |
| 2026-12-16 | Task 24 built: `writer_branch_unavailable` joins `SWEEP_STOP_CODES` (C-340) | `c0de5fc` |
| 2026-12-16 | **Steps 1 and 1b and Task 24 closed**: scope-keeper's check of `d36a777..df34417` found nothing Medium or higher. Task 24 was built ahead of steps 2 and 3, since it waits on nothing and step 2 waits on B83 | scope-keeper |
| 2026-12-16 | B83's road table is in `2026-12-16-b83-road-table.md`. Part 2 of Task 7.1 waits on the owner's sight of it | privacy-auditor's trace at `7b75b9a` |
| 2026-12-16 | **B83 answered**: both lines approved as shown. F1: the build replaces the stored refusal text, not only the printed string, and the tests cover all eight roads where the tokens link could return. F2, F3 and F4 as proposed. The defaults of steps 1, 1b and Task 24 accepted | Owner |
| 2026-12-16 | **Task 7.1 Parts 1, 2 and 4 built** at `3705a49`, red tests at `09dbe29`, one relay test turned at `8fd2426`. The plugin's line stands in the server's refusal under a keychain token, B82's remedy follows it where no run replaces the token, and a token the run requested gets no remedy. privacy-auditor found it clean | privacy-auditor on `09dbe29..8fd2426` |
| 2026-12-16 | **Task 7.1 Part 3 (A52) built** at `19d3573`, red tests at `56b60c6`, two gate tests corrected at `84342ea`. privacy-auditor found it clean | privacy-auditor on `56b60c6..84342ea` |
| 2026-12-16 | **Task 21 built** at `09b2532`, tests at `c34108e`, the no-backtracking test pinned at `465325b`. hook-reviewer and privacy-auditor found it clean. Its README row (R-56) landed with step 7 | hook-reviewer, privacy-auditor |
| 2026-12-16 | **Step 7, the README**, at `5e1f15a`, `e4c4fd8` and `32d4c88`: what this release does, a section that says plainly what a failed upload does, and six README tests re-pinned with R-56 and an upload-failure test added | tester-docs, test-engineer |
| 2026-12-16 | **Task 7.1 closed**: scope-keeper's check of its six commits found every part's done-check met and nothing Medium or higher | scope-keeper |
| 2026-12-16 | **Step 8 done**: privacy-auditor's re-read of the release at `3cb3d25` found every standing privacy rule kept except the two the owner deferred knowingly (ruling 15 on the hook roads, A26), and one Medium: the README understated the in-run resend. Fixed at `d69988a` and checked closed. The plan's what-is-sent rows now mark what is deferred, and §8.5 and §1.4 hold the levels hold as built | privacy-auditor, spec-writer |
| 2026-12-18 | **D158 answered**: all three gates in Task 13's done-check are set aside for this release, which is for the owner's own use: the README tests R-35 to R-69, which are not written; the 2026-12-12 rule that no version ships Task 6 without Task 8; and the deferred Tasks 6.3, 22 and 25 and Task 23's re-showing. spec-writer rewrites Task 13's done-check to name the tests that exist and each gate set aside | Owner, D158 item 1 |
| 2026-12-18 | The README and the release notes say at the top that this version is not for testers. They name what returns before any tester installs it: Tasks 14 and 15 (telling the person when capture fails), Task 8 (the server's notice and the wait for login), and the three gates above | Owner, D158 item 2 |
| 2026-12-18 | The §10 server waits are met. On 2026-12-15 both were confirmed live on production: PUT …/client-binding accepted `"replace": true` with 200 (server Task 1.4), and a `no_such_ref` message came back cleaned (server Task 2.0) | Owner, D158 item 3 |
| 2026-12-18 | "Tokens last 24 hours" and "20 token requests an hour" are taken from the server's PR #95 as described to the owner, not re-checked | Owner, D158 item 4 |
| 2026-12-18 | Step 9: the version moves to 0.2.0 (`794cb76`) and is released. After the release, work stops, and no deferred task starts | Owner, D158 item 5 |
| 2026-12-18 | Step 9's fix round (scope-keeper's check of `8ae667a..4a0ebfd`): M1, the whole of Task 23 is set aside, since none of it is built, and the notes name its sentence and its re-showing; M2, the release notes state the reader hold exactly (`remember` and the background upload under a file once a recall answered `read`; `remember --repo` and `ingest --file` not held). The Lows on the same bullets were fixed in the same edit: L2 Task 6.3's wording, L3 Task 8's wait named as the one for a rise to write, L4 `login` also sends `"replace": true`. Defaults taken on scope-keeper's questions: Task 23 set aside whole; no prerelease flag, so `releases/latest` serves 0.2.0 for the notes' update steps; Task 5 stays folded into step 8's re-read | scope-keeper; coordinator's defaults |

## Defaults taken in Task 7's closing round

| Question | Default taken | Why no stop was needed |
|---|---|---|
| Which one reviewer checks the closing diff | scope-keeper, as both the diff check and Task 7's end-of-task check | Rules 1 and 4 allow one reviewer; scope-keeper raised the Medium |
| Remedy at the `signed_out` end after the unrecorded line | None added; `ac-cli-mint-signed-out` already names `login` | Unchanged sentence |
| Where the poll-end test lives | `InitFailClosedTests`, both outcomes (record written, token deleted) | Test only |

## Defaults taken in release steps 1, 1b and Task 24

| Question | Default taken | Why no stop was needed |
|---|---|---|
| How the reader hold learns the level on the file road | From each recall's answer and from `init`'s list, stored per repository; no new request | It sends less and adds no request |
| What the hold prints | The existing `READ_ONLY` line, byte for byte | No new sentence |
| Which roads the hold covers | The CLI's `remember` under a file, and the sweep off a default. `remember --repo` and a hand-run `ingest --file` are not held, and the server refuses them | Sends less; the hand-run roads are the person's own call |
| Whether step 1b also skips the PUT when the CLI already holds the branch (D133) | No; that stays in Task 17's deferred remainder | Smallest fix as the owner asked |
| A26's wait for `login` when a reader gains `write` | Stays deferred with Task 8; the hold lifts at the next recall that answers `write`. Before step 1 nothing held that road at all, so no ruling is contradicted | Sends no more than before step 1 |
| Whether Task 24 joins Task 21's review pass | No: scope-keeper's check closes it, as Task 24's own block names scope-keeper alone | One reviewer fewer; nothing built changes |
| The reviewers for steps 1 and 1b | privacy-auditor and hook-reviewer as the one pass, privacy-auditor for the fix's diff check | Rule 4: what is sent and stored changed, and a CLI command a hook calls changed |

## Defaults taken in Task 7.1, Task 21 and step 7

**A52's tests, by the owner's rule** ("only a test whose purpose is init at a terminal after missing_scope changes; any test of the floor in a hook-started run stays"). R is `tests/cli/test_refused_record.py`, I is `tests/cli/test_init.py`.

| # | Test | Purpose | Before | Now | Status |
|---|---|---|---|---|---|
| 1 | I `test_init_in_a_terminal_requests_one_new_token_for_a_listing_refused_missing_scope_inside_the_floor` (was `…_keeps_a_token_refused_missing_scope_within_the_floor_and_says_it_was_refused`) | init at a terminal | Floor line, no mint, exit 1 | One mint, list resent, `.semanticly` written, exit 0 | Turned |
| 2–4 | R `test_a_branch_list` / `binding` / `provision_call_refused_missing_scope_inside_the_floor_is_sent_again_under_one_new_token` (were `…_writes_the_record_and_sends_nothing_under_the_token_after`) | init at a terminal | Record, no mint, exit 1 | Record before the mint, one mint, resend under the new token, exit 0 | Turned |
| 5 | R `test_init_held_token_refused_missing_scope_inside_the_floor_is_replaced_and_the_run_prints_no_refusal` (row 6c) | init at a terminal | Plugin's line with remedy, then the floor line | One mint, resend answered, no refusal printed | Turned |
| 6 | R `test_init_deletes_the_token_and_then_requests_one_new_one_inside_the_floor_when_a_missing_scope_cannot_be_recorded` (the floor-end test, later-pass item 18) | init at a terminal | No mint, unrecorded line with remedy | Delete, then one mint, unrecorded line, the mint's line | Turned |
| 7 | R `test_init_fail_closed_after_missing_scope_inside_the_floor_prints_the_plugins_line_and_never_the_tokens_page` (row 6g) | init at a terminal | Unrecorded line with remedy, no mint | Plugin's line, unrecorded line, the mint's line, no link | Turned |
| 8 | R `test_a_token_refused_token_expired_inside_the_floor_is_kept_where_a_missing_scope_would_be_replaced` | Another code keeps the floor | — | Token kept, no mint | New, guard |
| 9–11 | R `…_under_an_open_signed_out_sends_no_mint…`, `…_whose_mint_lock_another_run_holds_requests_nothing`, `…_whose_mint_the_server_limits_prints_the_limit_and_asks_once` | The gates | — | No mint / MINT_LOCK_HELD / one mint and MINT_LIMITED | New |
| 12 | R `test_an_ingest_refused_missing_scope_inside_the_floor_keeps_the_token_and_requests_none` | Floor in a hook-started run | — | Token kept, the floor line | New, guard |

Kept unchanged: the start run's and `remember`'s floor tests, P-36, the `token_expired` init tests, every test at age 7200, and the no-terminal `init` test.

| Question | Default taken | Why no stop was needed |
|---|---|---|
| The listing's remedy under an open `signed_out` (A52 gate test) | As built: the listing sits outside `remedy_if_held`, so no remedy there | No sentence changes |
| Line order when A52's mint fails after an unwritable record | The plugin's line, then the unrecorded line, then the mint's own line. Outside the floor the plugin's line also prints first now | Approved bytes; order only. Logged for the later pass |
| `REPO_TOKEN_REPOS`, an in-memory token-to-repository map that lets `ApiError` set the plugin's line from the start | Kept as a fail-safe for F1. It writes nothing and sends nothing | Sends nothing; covers a site the helper might miss |
| The `under_held` tag in `renewing_once` | Kept; it is how Part 4 decides at the moment of the refusal | The ruled fix |
| The relay test under `SEMANTICLY_TOKEN` | Turned to expect the variable's line after `missing_scope`, as B83 rules | Follows the ruling |
| Two A52 gate tests as first written | Corrected: a live holder keeps the planted lock fresh, and the 429 line is read unprefixed, as every other test reads it | Test faults, not build faults |
| Task 21's speed test | Widened with deep same-name nesting, so it pins the no-backtracking item | Test only |
| README facts taken from the plan, not the code: a token lasts 24 hours, and 20 token requests an hour | Kept, as the plan words them. **Settled 2026-12-18:** both are taken from the server's PR #95 as it was described to the owner, and were not re-checked against the server | The release is for the owner's own use; the owner saw them at step 9 |

## Later-pass list (Low and Info, no round)

From Task 7's reviews, rounds 1 to 3:

1. No test pins "the `.semanticly` write fails, so no reader line" (privacy-auditor I1, `7e971f8`).
2. Dead `expiry_codes(EXPIRED_CODE, "missing_scope")` patches in `tests/cli/test_refused_record.py` (I4).
3. P-36's docstring says more than the test asserts (I5).
4. §5.5 item 5's `--repo` widening and the owner's empty-list ruling are not recorded in the plan.
5. `last_write_phrase` on Python 3.9 still drops fractional seconds of 1, 2, 4, 5 or 7+ digits and a lowercase `z`; the server at the pin writes whole seconds (`branches.go:53`), so it cannot occur today.
6. Variant 5 names "could not confirm a branch" as the cause in the Q1 case (plan-owned bytes).
7. Nothing drives the keychain-slow branch or `FAIL_CLOSED_ALLOWANCE` at the new record sites (privacy-auditor Info 1, `33fd268`).
8. `replace_refused_token`'s `token_for(cfg, None)` sits outside the `try`; a keychain read failing after the delete hides the delete (Info 2).
9. `start_fail_closed`'s stored `status=` at site 11 is never read (Info 3).
10. A lowered `SEMANTICLY_START_CAP` below about 3 s can kill a start run mid-delete (hook-reviewer Info, `33fd268`; not new).
11. Plan text left stale by the second round: three cells still say Task 7.1's Part 3 is held at A52's default; the status row omits two open owner points; test table row 3 names a test by an older name.
12. `cli-84`'s list of places should add sites 10 and 11 (scope-keeper Low 4) — for Task 7.1.
13. ~~The test suites do not all run on Python 3.9 unaided (`datetime.UTC`, `zip(strict=)`, `enterContext`, `sys.stdlib_module_names`, `match`). Release condition: Task 13 needs all three suites green on 3.9.~~ Closed by release step 6 at `b7bee5b`.

From scope-keeper's closing check of Task 7 (`33fd268..3b3fa04`):

14. `whoami`'s new remedy is untested and probably unreachable: `bound_branch` runs only where a file or an announced default names the repository, so `no_run_replaces` rarely holds there. Add a no-road test or note it unreachable.
15. Both new `remedy=True` sites also reach `keychain_slow_line`, so `ac-cli-refused-keychain-slow` can carry `REMEDY_REPO` there; untested.
16. Docstrings of `renewing_once`, `replace_refused_token` and `bound_branch` do not mention the new remedy.
17. At site 11 the session message picks the no-upload variant with no cause sentence; the start run's stderr line is the only explanation.
18. For Task 7.1: the floor-end remedy test (`test_refused_record.py:3154`) joins the A52 five-test table.

From release steps 1 and 1b (privacy-auditor and hook-reviewer on `d36a777..7b75b9a`):

19. A stored `read` that is out of date after the person gains write prints `READ_ONLY`, which is then untrue, until the next recall. The sweep races the session start's recall, so it can lift one session late. The comment at `LEVELS_FILE` says "next session start", which is inexact both ways (privacy-auditor L1, hook-reviewer 2).
20. `remember --repo` and `ingest --file`/`--kind document` are not held under a stored `read`, while the sweep is held under `--repo` too (privacy-auditor L2, hook-reviewer Info 3).
21. Concurrent `record_level` writes can lose one key's update (hook-reviewer Low 1).
22. The connector's own `remember` is outside any CLI hold (privacy-auditor I1). `renewing_once` can send the client-binding PUT twice after a refusal (I2, the owner's earlier M1).
23. No test that `levels.json` holds no token, that a refused recall leaves the level unchanged, or an end-to-end plugin test of the sweep hold.
24. An orphan `.levels.json.*.tmp` can be left behind if a session-start recall is killed mid-write (hook-reviewer Info 4).
25. C-340 has no subcase with a `503` status (scope-keeper gap 1).
26. `levels.json` is keyed by host and repository with no username, so another account on the machine inherits a stored `read` until its first recall; it only sends less (scope-keeper gap 4).

From Task 7.1 and step 7:

27. Plan audit rows `cli-84` and `sv-12` and B83's citations are stale (privacy-auditor Lows 1 and 2); the plan sync at Task 7.1's close updates them.
28. The owner's answer 2 (the remedy after the unrecorded line at `init`'s floor end) lost its only test when A52 turned it; the road remains for `token_expired` at the listing (scope-keeper gap 3).
29. No A52 test of another run's stored token; it holds by construction (privacy-auditor Low 2 on Part 3).
30. The fail-closed road outside the floor now also prints the plugin's line before the unrecorded line, which `replace_refused_token`'s docstring does not say (privacy-auditor Low 1 on Part 3).
31. The sweep after a re-mint (road row 4a) ends on a bare refusal with no floor line, where `remember` prints one (trace I4).
32. `with_login_remedy`'s docstring still says "expiry" only.
33. The upload-failure README test was not shown red against a README without the section.

From step 8 (privacy-auditor's re-read at `3cb3d25` and its check of `d69988a`):

34. The README says the hour holds for `/semanticly:init`; that run never requests a token at all (L1).
35. `remember.md` and SKILL.md key "stop, no other repository" to `insufficient_level`; the local hold's READ_ONLY falls under the general relay rule (L3). Naming it there is a model-facing wording change, for the owner.
36. The README's resend bullet names only the one-hour floor as an exception; `signed_out`, a mint wait or stop, the variable, Cowork, a failed delete and a held lock also skip it (it describes more resending, never less).
37. `INJECTED_ONLY` says "text the app put there" for a prompt of a block the person typed (I1); the README says "first such block" where any unclosed leading block stops (I2); smaller README wording points I3 to I5.
38. The hook prints no capture line in this release, so the skill's end-of-conversation save is never skipped in a captured Claude Code session (spec-writer, step 8). It is Task 15's.

From step 6 (scope-keeper's check of `b7bee5b`, verdict ready, nothing Medium):

39. On 3.9 `is_stdlib` decides by the files on disk, so on macOS it counts `winreg` and `msvcrt` as outside the standard library. The CLI does not import either by name today, and if it did the test would fail loudly, not pass a bad import (L1).
40. The 3.9 branch of `is_stdlib` has no test of its own and never runs on 3.15 (L2).
41. `fakes.enter_context` does not raise the TypeError that 3.11's `enterContext` raises for an object that is not a context manager. Every caller passes a `mock.patch` object (Info).

Step 6 closed on 2026-12-16 at `b7bee5b`. Only test files changed, ten of them under `tests/cli`; the CLI and hooks are untouched. One new skip on 3.9, `test_the_scan_finds_a_match_statement`, because 3.9 cannot parse the sample; on 3.9 the real floor scan's `ast.parse` still catches a `match`. Suites at `e1e44fa`: Python 3.15 cli 716 OK, plugin 432 OK (1 skipped), smoke 16 OK (3 skipped); Python 3.9.6 with no shim cli 716 OK (1 skipped), plugin 432 OK (1 skipped), smoke 16 OK (3 skipped).

From step 9 (scope-keeper's check of `8ae667a..4a0ebfd`):

42. The six README tests re-pinned at step 7 are given in Task 13's done-check as a count, not by name (L1).
43. Nothing pins the README's top note and the release notes' top note to stay identical (Info).
44. The plan's §10 bullet (about line 6127) still names only the re-showing of Task 23, where gate 3 now sets aside the whole task (L, fix-round check).
45. The release notes' reader bullet starts the hold at a recall's answer; `init` also records the level, so the hold starts earlier than it says (Info). A line break falls mid-sentence in the `replace` bullet (Info).

From Task 4.1's closure (`ef917e8`): its seven-item list stands in the plan's Task 4.1 block.

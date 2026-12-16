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
13. The test suites do not all run on Python 3.9 unaided (`datetime.UTC`, `zip(strict=)`, `enterContext`, `sys.stdlib_module_names`, `match`). Release condition: Task 13 needs all three suites green on 3.9.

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
25. C-340 has no subcase with a `503` status (scope-keeper gap 1).
26. `levels.json` is keyed by host and repository with no username, so another account on the machine inherits a stored `read` until its first recall; it only sends less (scope-keeper gap 4).
24. An orphan `.levels.json.*.tmp` can be left behind if a session-start recall is killed mid-write (hook-reviewer Info 4).

From Task 4.1's closure (`ef917e8`): its seven-item list stands in the plan's Task 4.1 block.

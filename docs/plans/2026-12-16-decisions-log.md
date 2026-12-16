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

## Defaults taken in Task 7's closing round

| Question | Default taken | Why no stop was needed |
|---|---|---|
| Which one reviewer checks the closing diff | scope-keeper, as both the diff check and Task 7's end-of-task check | Rules 1 and 4 allow one reviewer; scope-keeper raised the Medium |
| Remedy at the `signed_out` end after the unrecorded line | None added; `ac-cli-mint-signed-out` already names `login` | Unchanged sentence |
| Where the poll-end test lives | `InitFailClosedTests`, both outcomes (record written, token deleted) | Test only |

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

From Task 4.1's closure (`ef917e8`): its seven-item list stands in the plan's Task 4.1 block.

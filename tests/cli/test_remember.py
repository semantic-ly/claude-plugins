"""Tests for `semanticly remember` over the MCP `remember` tool.

Each test runs `main` against `fakes.FakeMount`, which records every
`tools/call`, so the arguments asserted are the ones that crossed the wire.
"""

from __future__ import annotations

import json
import os
import time
import unittest.mock

import contract
import fakes
from test_ingest import (
    EXPIRED,
    EXPIRED_CODE,
    MINT,
    OLD_SECRET,
    TOKEN_REPLACED_LINE,
    CaptureMintTestCase,
    ExpiryRoadTestCase,
    expiry_codes,
    floor_lines,
    mint_deadline,
)
from test_mcp_client import McpTestCase
from test_resolve import DefaultTestCase, mint_answer, using_note
from test_semanticly import cli

REPO = "acme/support"
REPO_SECRET = "slt_repo_fedcba9876543210fedcba98765432"
UNSCOPED_SECRET = "slt_unscoped_00112233445566778899aabbccdd"
WRITTEN = {"written": [{"id": "F-9", "sha": "f9f9f9"}], "branch": "agent/claude-code/ci"}
NOT_ALLOWED = (
    "supersedes",
    "supports",
    "contradicts",
    "term",
    "aliases",
    "rationale",
    "external_id",
    "external_ids",
)


class RememberTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.fake = self.mount({"remember": fakes.tool_result("F-9 fact:f9f9f9", WRITTEN)})
        os.environ["SEMANTICLY_API_URL"] = self.fake.url
        os.environ["SEMANTICLY_TOKEN"] = "slt_test"

    def remember(self, *flags: str, stdin: str = ""):
        return self.run_cli(["remember", "--repo", REPO, *flags], stdin=stdin)

    def calls(self) -> list[dict]:
        return [
            r["body"]["params"]
            for r in self.fake.requests
            if r["method"] == "POST" and r["body"].get("method") == "tools/call"
        ]

    def sent(self) -> dict:
        calls = self.calls()
        self.assertEqual(calls[-1]["name"], "remember")
        return calls[-1]["arguments"]


class RememberArgumentTests(RememberTestCase):
    def test_remember_sends_topics_session_ref_and_no_unstated_confidence(self):
        """Drives `cmd_remember` → `remember_arguments` → `mcp_call`, with and without flags."""

        code, out, err = self.remember(
            "--topic", "billing", "--topic", "refunds", "--session", "s1", "Refunds are 30 days."
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.sent(),
            {
                "repo": REPO,
                "facts": [{"body": "Refunds are 30 days."}],
                "topics": ["billing", "refunds"],
                "session_ref": "s1",
            },
        )
        self.assertIn("F-9 fact:f9f9f9", out)

        code, _, err = self.remember("--confidence", "0.7", "Refunds.")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.sent(), {"repo": REPO, "facts": [{"body": "Refunds."}], "confidence": 0.7}
        )

        code, _, err = self.remember("Plain.")
        self.assertEqual(code, 0, err)
        sent = self.sent()
        for key in ("topics", "confidence", "session_ref"):
            self.assertNotIn(key, sent)

    def test_remember_sends_one_statement_object(self):
        """Drives `remember_arguments`' `facts`, over arguments and stdin."""

        for stdin, words in (("", ["Refunds", "are", "30", "days."]), ("  From stdin.  \n", [])):
            with self.subTest(stdin=stdin):
                code, _, err = self.remember(*words, stdin=stdin)
                self.assertEqual(code, 0, err)
                sent = self.sent()
                facts = sent["facts"]
                self.assertEqual(len(facts), 1)
                self.assertEqual(list(facts[0]), ["body"])
                for key in NOT_ALLOWED:
                    self.assertNotIn(key, facts[0])
                    self.assertNotIn(key, sent)
        self.assertEqual(self.sent()["facts"], [{"body": "From stdin."}])

    def test_remember_prints_the_structured_body_with_json(self):
        """Drives `cmd_remember`'s `--json` arm."""

        code, out, err = self.remember("--json", "A fact.")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), WRITTEN)

    def test_a_blank_statement_sends_nothing(self):
        """Drives `cmd_remember`'s empty-body refusal."""

        code, _, err = self.remember("  ", stdin="")
        self.assertEqual(code, 2)
        self.assertIn("Nothing to remember", err)
        self.assertEqual(self.fake.requests, [])


class RememberTokenTests(RememberTestCase):
    def test_remember_under_the_unscoped_token_sends_nothing(self):
        """Drives `token_for(write=True)` through `cmd_remember`, with only `*` stored."""

        del os.environ["SEMANTICLY_TOKEN"]
        self.install_keychain()
        cli_module = __import__("test_semanticly").cli
        cli_module.keychain_set("*", UNSCOPED_SECRET, origin=self.fake.url)
        code, _, err = self.remember("A fact.")
        self.assertEqual(code, 2)
        self.assertIn(f"No token for `{REPO}`. Run `semanticly init` in a terminal.", err)
        self.assertEqual(self.fake.requests, [])

    def test_remember_uses_the_repositorys_own_token(self):
        """Drives `token_for(write=True)`'s keychain arm through `cmd_remember`."""

        del os.environ["SEMANTICLY_TOKEN"]
        self.install_keychain()
        cli_module = __import__("test_semanticly").cli
        cli_module.keychain_set(REPO, REPO_SECRET, origin=self.fake.url)
        code, _, err = self.remember("A fact.")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.requests[0]["headers"]["authorization"], f"Bearer {REPO_SECRET}")


class RememberSurfaceTests(RememberTestCase):
    def client_name(self) -> str:
        init = next(r for r in self.fake.requests if r["body"].get("method") == "initialize")
        return init["body"]["params"]["clientInfo"]["name"]

    def test_the_surface_flag_becomes_the_client_name(self):
        """Drives `add_surface_flag` → `cmd_remember` → `McpClient.open`."""

        self.remember("A fact.")
        self.assertEqual(self.client_name(), "claude-code")
        self.fake.requests.clear()
        self.remember("--surface", "cowork", "A fact.")
        self.assertEqual(self.client_name(), "cowork")


PENDING = (
    "This connection's branch in `acme/support` is still being created, so nothing "
    "was written. Send the same call again after `retry_after_seconds`."
)
RECORDED = "Recorded 1 fact on agents/dana in acme/support."


def pending(seconds: object = 1, *, inside: bool = False) -> dict:
    """A `branch_pending` refusal, with the interval beside `error` or inside it."""

    where = (
        {"inside": {"retry_after_seconds": seconds}}
        if inside
        else {"beside": {"retry_after_seconds": seconds}}
    )
    return fakes.refusal("branch_pending", PENDING, **where)


class ResendTests(RememberTestCase):
    """`branch_pending` on `remember`. The total is lowered, and no test waits for 20 seconds."""

    def answers(self, *entries: dict) -> None:
        self.fake.script["remember"] = list(entries)

    def resend_note(self, seconds: object) -> str:
        return (
            f"semanticly: the branch on {REPO} is still being created, so the same call "
            f"goes again in {seconds} seconds.\n"
        )

    def test_branch_pending_is_sent_again_after_the_servers_interval(self):
        """Drives `cmd_remember`'s resend over a `branch_pending` that clears on the second call."""

        self.answers(pending(1), fakes.tool_result(RECORDED, WRITTEN))
        started = time.monotonic()
        code, out, err = self.remember("A fact.")
        waited = time.monotonic() - started
        self.assertEqual((code, out, err), (0, RECORDED + "\n", self.resend_note(1)))
        first, second = self.calls()
        self.assertEqual(first, second, "the call goes again unchanged")
        self.assertGreaterEqual(waited, 1.0, "the wait is the server's interval")

    def test_resends_stop_at_the_total_and_the_refusal_is_relayed(self):
        """Drives the resend total. Three waits of 0.125 fill 0.375 exactly, a fourth does not."""

        self.answers(pending(0.125))
        with unittest.mock.patch.object(cli, "REMEMBER_RESEND_TOTAL", 0.375):
            code, out, err = self.remember("A fact.")
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertEqual(len(self.calls()), 4)
        self.assertEqual(err.splitlines()[-1], f"semanticly: branch_pending — {PENDING}")
        self.assertEqual(err.count("goes again in"), 3)

    def test_a_missing_or_non_numeric_interval_means_no_resend(self):
        """Drives the guard on `retry_after_seconds`, which the CLI never defaults."""

        answers = {
            "absent": fakes.refusal("branch_pending", PENDING),
            "a string": pending("5"),
            "null": pending(None),
            "a list": pending([5]),
        }
        for name, answer in answers.items():
            with self.subTest(interval=name):
                self.fake.requests.clear()
                self.answers(answer)
                code, out, err = self.remember("A fact.")
                self.assertEqual((code, out), (cli.EXIT_API, ""))
                self.assertEqual(err, f"semanticly: branch_pending — {PENDING}\n")
                self.assertEqual(len(self.calls()), 1)

    def test_an_interval_past_the_total_is_not_waited(self):
        """Drives the wait that would pass the total, which is relayed at once."""

        self.answers(pending(5))
        with unittest.mock.patch.object(cli, "REMEMBER_RESEND_TOTAL", 0.2):
            started = time.monotonic()
            code, out, err = self.remember("A fact.")
            waited = time.monotonic() - started
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertEqual(err, f"semanticly: branch_pending — {PENDING}\n")
        self.assertEqual(len(self.calls()), 1)
        self.assertLess(waited, 2.0)

    def test_a_tiny_interval_is_resent_a_bounded_number_of_times(self):
        """Drives the resend count, over a server that always answers `branch_pending`.

        The sum of the waits alone would allow thousands of resends of one
        fact at this interval, each a full MCP session, so the total is
        lowered only to let a CLI without a count limit finish.
        """

        self.answers(pending(0.001))
        with unittest.mock.patch.object(cli, "REMEMBER_RESEND_TOTAL", 0.05):
            code, out, err = self.remember("A fact.")
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertGreater(len(self.calls()), 1, "the call was never sent again")
        self.assertLessEqual(len(self.calls()), 11, "more than ten resends of one fact")
        self.assertEqual(err.splitlines()[-1], f"semanticly: branch_pending — {PENDING}")

    def test_resends_stop_at_the_deadline_however_small_the_waits(self):
        """Drives the wall-clock deadline, which counts the time the calls themselves take."""

        self.answers(pending(0.001))
        with (
            unittest.mock.patch.object(cli, "REMEMBER_RESEND_DEADLINE", 0.0),
            unittest.mock.patch.object(cli, "REMEMBER_RESEND_TOTAL", 0.05),
        ):
            code, out, err = self.remember("A fact.")
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertEqual(err, f"semanticly: branch_pending — {PENDING}\n")
        self.assertEqual(len(self.calls()), 1)

    def test_the_interval_is_read_beside_error_and_never_inside_it(self):
        """Drives the read of `retry_after_seconds` over the misplaced shape."""

        self.answers(pending(0.05, inside=True))
        code, out, err = self.remember("A fact.")
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertEqual(err, f"semanticly: branch_pending — {PENDING}\n")
        self.assertEqual(len(self.calls()), 1)


class RememberDefaultTests(DefaultTestCase):
    def test_remember_under_a_default_prints_the_note_and_the_recorded_line(self):
        """Drives `cmd_remember` under a default with the repository's own token stored."""

        mount = self.start_mount({"remember": fakes.tool_result(RECORDED, WRITTEN)})
        self.announce(mount)
        code, out, err = self.run_cli(["remember", "A fact."])
        self.assertEqual((code, out, err), (0, RECORDED + "\n", using_note("org_default")))
        lookup, write = self.tool_calls(mount)
        self.assertEqual((lookup["name"], write["name"]), ("list_repos", "remember"))
        self.assertEqual(write["arguments"]["repo"], REPO)


class RememberMintTests(CaptureMintTestCase):
    """`remember` under a `.semanticly` file, with the unscoped token alone held (Task 15.183)."""

    FACT = "Refunds take 30 days."

    def remember(self):
        return self.run_cli(["remember", "--repo", REPO, self.FACT])

    def test_remember_under_the_file_with_no_token_mints_stores_and_writes_the_fact(self):
        """C-188. Drives `cmd_remember` → `capture_token`. No session level is recorded."""

        mount = self.start({"remember": fakes.tool_result("F-9 fact:f9f9f9", WRITTEN)})
        code, out, err = self.remember()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["mint", "remember"])
        [mint] = self.mints(mount)
        self.assertEqual(mint["body"], {"repo": REPO})
        self.assertEqual(self.bearers(mount, "remember"), [f"Bearer {REPO_SECRET}"])
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertIn("F-9 fact:f9f9f9", out)

    def test_a_refused_store_says_nothing_was_written_and_writes_the_stop(self):
        """C-189. Drives step 8 from `remember`, with a keychain stand-in that refuses every store."""

        mount = self.start({"remember": fakes.tool_result("F-9 fact:f9f9f9", WRITTEN)})
        self.shim.refuse_store()
        code, out, err = self.remember()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(
            self.said(err), [f"semanticly: {contract.MINT_NOT_STORED_REMEMBER.format(repo=REPO)}"]
        )
        self.assertEqual(self.sequence(mount), ["mint"])
        self.assertTrue(self.stop_path().exists(), "the refused store left no mint stop")
        self.assertIn(self.account(mount), self.stop_path().read_text(encoding="utf-8"))

    def test_a_remember_whose_mint_is_late_says_nothing_was_written_and_writes_no_stop(self):
        """Drives `cmd_remember` → `capture_token` with `MINT_DEADLINE` lowered and a stalled mint."""

        with mint_deadline(2.0):
            mount = self.start(
                {
                    MINT: [fakes.stalled(mint_answer()), mint_answer()],
                    "remember": fakes.tool_result("F-9 fact:f9f9f9", WRITTEN),
                }
            )
            started = time.monotonic()
            code, out, err = self.remember()
            self.assertLess(time.monotonic() - started, 5, "the deadline did not end the run")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(
            self.said(err), [f"semanticly: {contract.MINT_LATE_REMEMBER.format(repo=REPO)}"]
        )
        self.assertFalse(self.stop_path().exists(), "a late mint wrote a stop")
        self.assertIsNone(self.held(mount))
        self.assertNotIn("remember", self.sequence(mount))

    def test_an_empty_remember_sends_nothing(self):
        """Drives `cmd_remember` with no statement, under the file with no token held (F4)."""

        mount = self.start({"remember": fakes.tool_result("F-9 fact:f9f9f9", WRITTEN)})
        code, out, err = self.run_cli(["remember", "--repo", REPO], stdin="  \n")
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertEqual(mount.requests, [], "an empty remember sent a request")
        self.assertIsNone(self.held(mount))

    def test_a_fact_refused_as_expired_deletes_the_token_mints_once_and_is_written_again(self):
        """C-191. Drives the expiry arm on `send_remember`, with `EXPIRED_TOKEN_CODES` patched."""

        mount = self.start(
            {
                "remember": [
                    fakes.http_answer(401, EXPIRED),
                    fakes.tool_result("F-9 fact:f9f9f9", WRITTEN),
                ]
            }
        )
        self.hold(mount, OLD_SECRET)
        with expiry_codes(EXPIRED_CODE):
            code, out, err = self.remember()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertEqual(self.sequence(mount), ["remember", "mint", "remember"])
        self.assertEqual(
            self.bearers(mount, "remember"), [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"]
        )
        refused, resent = (
            c["arguments"] for c in self.tool_calls(mount) if c["name"] == "remember"
        )
        self.assertEqual(resent, refused, "the same fact was not sent again")
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_second_expiry_refusal_on_remember_is_relayed_and_mints_no_more(self):
        """C-191. Drives the arm twice in one `remember`. It runs once and never loops."""

        mount = self.start({"remember": fakes.http_answer(401, EXPIRED)})
        self.hold(mount, OLD_SECRET)
        with expiry_codes(EXPIRED_CODE):
            code, out, err = self.remember()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        said = self.said(err)
        self.assertEqual(len(said), 3, err)
        self.assertEqual(
            said[0], "semanticly: 401 token_expired \N{EM DASH} The token has expired."
        )
        self.assertEqual(said[1], TOKEN_REPLACED_LINE.format(repo=REPO))
        self.assertIn(said[2], floor_lines(REPO, 0, 2), "the floor's line is not the last")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(len(self.shim.deletes()), 1)
        self.assertEqual(self.sequence(mount), ["remember", "mint", "remember"])


class RememberRefusalRoadTests(ExpiryRoadTestCase):
    """`remember` against a mount that refuses its token, on the roads of §5.2's table of places."""

    def test_inside_the_floor_a_remember_deletes_nothing_mints_nothing_and_ends_on_the_floors_line(
        self,
    ):
        """G-b. Drives the arm's floor check under a file and under an announced default."""

        self.check_floor("remember")

    def test_a_second_expiry_in_a_remember_ends_on_the_floors_line_after_the_arms_own(self):
        """G-c. Drives the arm once, then a refusal of the token it stored seconds before."""

        self.check_second_expiry("remember")

    def test_a_remember_refused_under_semanticly_token_ends_on_its_sentence_for_both_codes(self):
        """G-n. Drives a refusal of the variable's token, which `login` cannot repair."""

        self.check_env_refusal("remember")

    def test_a_remember_refused_expired_under_a_file_that_names_the_default_replaces_its_token(
        self,
    ):
        """F-l (a). Drives `remember` under each default basis, with one mint and no read before it."""

        self.check_replaced("remember")

    def test_a_remember_refused_under_a_held_token_deletes_nothing_while_signed_out_is_open(self):
        """C-342 and C-354. Drives a file-road `remember` under an open entry, which sends no mint and no second call.

        The `ac-cli-remember-unsaved` lead is added with Task 4.1, so the line
        asserted here is the arm's alone.
        """

        self.check_signed_out_arm("remember")

    def test_a_remember_refused_invalid_token_keeps_the_remedy_and_replaces_nothing(self):
        """G-p, a guard. Drives a revoked repository token, which `login` repairs."""

        self.check_revoked("remember")

    def test_a_hand_run_repo_prints_the_default_roads_line_without_its_second_sentence(self):
        """C-356. Drives `remember --repo` under an announced default.

        The arm's line is the run's last line. Task 4.1 adds the lead before it.
        """

        self.check_hand_run("remember")


READER_HELD = f"semanticly: You read `{REPO}` and do not write there, so nothing was sent.\n"


class RememberReaderHoldTests(RememberTestCase):
    """Release step 1: a reader's `.semanticly` road sends no `remember`.

    The level is the one the last recall on the repository answered, stored
    per repository in `levels.json`, so a `remember` with no session id reads
    it too.
    """

    def setUp(self):
        super().setUp()
        (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")

    def recall_answers(self, level: str) -> None:
        self.fake.script["recall"] = fakes.tool_result(
            "", {"lines": [], "text": "", "level": level}
        )
        code, _, err = self.run_cli(["recall", "--session", "s1", "--standing"])
        self.assertEqual(code, 0, err)

    def test_a_reader_under_a_file_sends_no_remember(self):
        """Drives `record_level` from a standing recall, then `cmd_remember`'s hold."""

        self.recall_answers("read")
        before = len(self.fake.requests)
        code, out, err = self.run_cli(["remember", "A fact."])
        self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", READER_HELD))
        self.assertEqual(self.fake.requests[before:], [])

    def test_a_recall_that_answers_write_lifts_the_hold(self):
        """Drives `record_level` over a stored `read`, as the next session start does."""

        self.recall_answers("read")
        self.recall_answers("write")
        code, _, err = self.run_cli(["remember", "A fact."])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent()["facts"][0]["body"], "A fact.")

    def test_no_recorded_level_sends_as_today(self):
        """A missing `levels.json` holds nothing, as a cloned project before its first recall."""

        code, _, err = self.run_cli(["remember", "A fact."])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls()[-1]["name"], "remember")

    def test_a_reader_recorded_for_another_repository_does_not_hold(self):
        """Drives the per-repository key."""

        self.fake.script["recall"] = fakes.tool_result(
            "", {"lines": [], "text": "", "level": "read"}
        )
        code, _, err = self.run_cli(["recall", "--repo", "acme/docs", "q"])
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli(["remember", "A fact."])
        self.assertEqual(code, 0, err)

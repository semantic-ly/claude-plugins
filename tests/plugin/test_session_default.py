"""Session start under a default and with neither source (§6.1 to §6.27).

Every test runs the real `session-start.sh` as a subprocess, with the real
bundled CLI, against `fakes.FakeMount`. The strings are the plan's, from
`strings.py`. Until Tasks 7 and later land, session start sends no lookup and
prints none of these sentences, so each test names what it waits for.

This file sits beside `test_session_start.py` and not inside it, because the
proof harness it uses imports that file.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
import unittest
import urllib.parse
from pathlib import Path

from proof import (
    fakes,
    HOOKS,
    ORG_DEFAULT,
    ROWS,
    SESSION_MARK,
    TRANSCRIPT_MARK,
    MEMORY_MARK,
    PROMPT_MARK,
    ProofTestCase,
)
from strings import (
    CAPTURE_OFF,
    EXPIRY_FLOOR_AFTER,
    FOREIGN,
    LOOKUP_SENTENCE,
    MEMORY_SENTENCE,
    NO_TOKEN,
    PENDING_LINE,
    REMINDER,
    REMINDER_AFTER,
    ROW_14,
    ROW_15,
    ROW_16,
    ROW_17,
    ROW_24,
    ROW_NO_TOKEN_HELD,
    SENTENCE_12A,
    SENTENCE_12B,
    SENTENCE_12C,
    SENTENCE_12D,
    SENTENCE_A,
    SENTENCE_B,
    SIGNED_OUT_SENTENCE,
    UNANNOUNCED_LINE,
    VARIANT_1,
    VARIANT_2,
    VARIANT_3,
    VARIANT_4,
    VARIANT_5,
    contract,
    default_header,
    fill,
    logged,
)
from test_session_start import (
    COWORK_PROJECT_DIR,
    REPO,
    cli,
    context,
    line,
    writes,
)

MEMBER_DEFAULT = {"repo": REPO, "repo_basis": "member_default"}
PROVISION = "POST /v1/repos/acme/support/provision"
MINT = "POST /mcp/cli-token"
NO_BRANCH_MESSAGE = (
    "This connection has no branch for `acme/support`. Choose one at "
    "https://console.example/acme/support/connections, or run `semanticly init` "
    "in a terminal."
)
WAIT = "waits for session start's lookup and message module (Task 7)"
NONE_WAIT = "waits for session start's lookup (Task 7)"


def bound() -> dict:
    return fakes.http_answer(200, {"repo": REPO, "branch": "agents/dana"})


def pending() -> dict:
    return fakes.http_answer(202, {"retry_after_seconds": 5})


def failed() -> dict:
    return fakes.http_answer(422, {"error": {"code": "no_branch", "message": NO_BRANCH_MESSAGE}})


def minted() -> dict:
    return fakes.http_answer(
        201,
        {
            "token": "slt_repo_minted_0123",
            "token_id": "t1",
            "repo": REPO,
            "scopes": ["read", "write"],
            "level": "write",
            "expires_at": "2027-02-05T12:00:00Z",
            "console_url": "http://console.test",
            "username": "dana",
        },
    )


def rows_at(level: str) -> list[dict]:
    return [{**ROWS[0], "level": level}, ROWS[1]]


class DefaultTestCase(ProofTestCase):
    """A machine under a default, with every call the start run can make answered."""

    def default(
        self,
        *,
        level: str = "write",
        resolved: object = ORG_DEFAULT,
        announced: bool = True,
        repo_token: bool = True,
        status: dict | None = None,
        config: dict | None = None,
    ) -> None:
        self.sign_in(repo_token=repo_token)
        if announced:
            self.announce(variant="read" if level == "read" else "write")
        self.serve(resolved, rows_at(level))
        self.mount.script[PROVISION] = status or bound()
        self.mount.script[MINT] = minted()
        if config is not None:
            (self.sem / "config.json").write_text(
                json.dumps({"username": "dana", **config}), encoding="utf-8"
            )

    def start(self, source: str = "startup", **env) -> tuple[subprocess.CompletedProcess, dict]:
        result = self.fire("session-start", source=source, **env)
        return result, json.loads(result.stdout or "{}")

    @staticmethod
    def system(out: dict) -> str | None:
        return out.get("systemMessage")

    @staticmethod
    def additional(out: dict) -> str | None:
        return out.get("hookSpecificOutput", {}).get("additionalContext")

    def lines(self, out: dict) -> list[str]:
        return (self.system(out) or "").split("\n")

    def add_transcripts(self, count: int) -> None:
        for n in range(count):
            self.write_transcript(self.store / f"old{n}.jsonl", f"o{n}")

    def other_record(self, stem: str, **fields) -> None:
        """A record for another session of this project."""

        record = {
            "account": f"dana@{self.host()}",
            "basis": "org_default",
            "level": "write",
            "origin": REPO,
            "provision": "bound",
            "reason": None,
            "repo": REPO,
            "written_at": time.time(),
            **fields,
        }
        path = self.sem / "checkpoints" / f"{stem}.repo.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")


class DefaultSentenceTests(DefaultTestCase):
    def test_the_first_request_under_a_default_is_the_argument_less_list_repos(self):
        """Drives `session-start.sh` and reads the mount's first `tools/call`."""

        self.default()
        self.start()
        calls = self.tool_calls()
        self.assertTrue(calls, NONE_WAIT)
        self.assertEqual((calls[0]["name"], calls[0]["arguments"]), ("list_repos", {}))
        self.assertEqual([c["name"] for c in calls][:2], ["list_repos", "recall"])

    def test_a_default_recalls_with_the_repository_named_and_no_query(self):
        """The `recall` arguments are `repo`, `standing` and `session_ref` and nothing else."""

        self.default()
        self.start()
        recalls = [c for c in self.tool_calls() if c["name"] == "recall"]
        self.assertEqual(
            [c["arguments"] for c in recalls],
            [{"repo": REPO, "standing": True, "session_ref": SESSION_MARK}],
            WAIT,
        )

    def test_the_message_names_the_repository_and_says_it_is_the_organizations_default(self):
        """The first line of the `systemMessage` is contract §11.4's sentence, byte for byte."""

        self.default()
        _, out = self.start()
        self.assertEqual(self.lines(out)[0], fill(VARIANT_1, REPO, "org_default"), WAIT)

    def test_a_member_default_says_an_admin_set_it_for_the_person(self):
        self.default(resolved=MEMBER_DEFAULT)
        _, out = self.start()
        self.assertEqual(self.lines(out)[0], fill(VARIANT_1, REPO, "member_default"), WAIT)

    def test_a_reader_is_told_prompts_are_sent_and_nothing_about_upload(self):
        """At `read` the upload clause and its comma are gone."""

        self.default(level="read")
        _, out = self.start()
        self.assertEqual(self.lines(out)[0], fill(VARIANT_2, REPO, "org_default"), WAIT)
        self.assertNotIn("uploaded", self.system(out))

    def test_prompt_recall_false_changes_the_sentence_at_both_levels(self):
        """Variants 3 and 4 print when the setting is false, and say Claude can still search."""

        for level, template in (("write", VARIANT_3), ("read", VARIANT_4)):
            with self.subTest(level=level):
                self.reset()
                self.default(level=level, config={"prompt_recall": False})
                _, out = self.start()
                self.assertEqual(self.lines(out)[0], fill(template, REPO, "org_default"), WAIT)
                self.assertIn(
                    "Claude can still search Semantic.ly itself through the connector "
                    "or `/semanticly:recall`.",
                    self.lines(out)[0],
                )

    def test_the_context_opens_with_the_context_sentence_under_a_default(self):
        """The header starts `Semantic.ly memory from acme/support, your organization's default.`"""

        self.default()
        self.answer(context([line("a1", "Refunds run 30 days.")]))
        _, out = self.start()
        header, block = (
            (self.additional(out) or "").split("\n\n", 1) if self.additional(out) else ("", "")
        )
        self.assertEqual(header, default_header(REPO, "org_default"), WAIT)
        self.assertEqual(block, "[standing] Refunds run 30 days.")

    def test_the_context_sentence_is_emitted_alone_when_no_line_came_back(self):
        """An empty standing layer or a refused recall leaves the sentence alone."""

        for name, answer in (
            ("an empty standing layer", None),
            ("a refused recall", fakes.refusal("insufficient_level", "No.")),
        ):
            with self.subTest(recall=name):
                self.reset()
                self.default()
                if answer is not None:
                    self.mount.script["recall"] = answer
                _, out = self.start()
                self.assertEqual(
                    self.additional(out),
                    fill("Semantic.ly memory from {org}/{slug}, {phrase}.", REPO),
                    WAIT,
                )

    def test_a_refused_recall_still_states_the_default(self):
        """Parts 2 to 4 print when the recall is refused."""

        self.default()
        self.mount.script["recall"] = fakes.refusal("insufficient_level", "No.")
        _, out = self.start()
        lines = self.lines(out)
        self.assertEqual(lines[:2], [fill(VARIANT_1, REPO), fill(MEMORY_SENTENCE, REPO)], WAIT)
        self.assertEqual(lines[-1], fill(SENTENCE_A, REPO, n=1))

    def test_an_unparsed_or_failed_recall_under_a_default_still_states_the_default(self):
        """A recall body that is no JSON, and a `401`, each leave parts 2 to 4 in the message."""

        for name, answer in (
            ("no JSON", fakes.http_answer(200, text="this is not json-rpc")),
            (
                "a 401",
                fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}}),
            ),
        ):
            with self.subTest(recall=name):
                self.reset()
                self.default()
                self.mount.script["recall"] = answer
                before = (self.sem / "announced.json").read_bytes()
                _, out = self.start()
                self.assertEqual(self.lines(out)[0], fill(VARIANT_1, REPO), WAIT)
                self.assertEqual((self.sem / "announced.json").read_bytes(), before)


class DeadlineTests(DefaultTestCase):
    def test_the_whole_hook_ends_inside_its_deadline(self):
        """With the deadline at 2 s and the recall stalled, the hook exits 0 inside 4 s with parts 2 to 4."""

        self.default()
        self.mount.script["recall"] = fakes.stalled(fakes.tool_result("", context([])))
        self._payload = self.payload_for("session-start")
        started = time.monotonic()
        child = subprocess.Popen(
            [str(HOOKS["session-start"])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.home),
            env=self.hook_env(SEMANTICLY_HOOK_DEADLINE="2"),
        )
        try:
            stdout, stderr = child.communicate(self._payload, timeout=12)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            self.fail("the hook outlived its deadline (waits for the hook deadline, Task 7)")
        self.assertEqual(child.returncode, 0, stderr)
        self.assertLess(time.monotonic() - started, 4.0, "the hook ran past its deadline")
        out = json.loads(stdout or "{}")
        self.assertEqual(
            self.lines(out)[:2], [fill(VARIANT_1, REPO), fill(MEMORY_SENTENCE, REPO)], WAIT
        )


class FileFailureTests(DefaultTestCase):
    """Under a `.semanticly` file, and when the helper or the start run fails."""

    ROW_28 = "the recall did not finish inside the hook's deadline; the session starts without it"

    def test_a_revoked_token_under_a_file_still_names_the_files_repository(self):
        """A `401` recall leaves sentence 12a, one log line, and no request after the refused one."""

        self.sign_in(repo_token=True)
        self.bind()
        message = "The token was revoked."
        self.mount.script["initialize"] = fakes.http_answer(
            401, {"error": {"code": "invalid_token", "message": message}}
        )
        result, out = self.start()
        self.assertEqual(
            self.additional(out), fill(SENTENCE_12A, REPO), "waits for the file path's 401 rule"
        )
        shown = self.system(out)
        self.assertTrue(shown is None or message in shown, shown)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertIn("invalid_token", result.stderr)
        self.assertEqual(len(self.mount.requests), 1, "a request followed the refused one")

    def test_a_recall_killed_at_the_deadline_still_prints_the_file_sentence(self):
        """With the recall stalled past `SEMANTICLY_HOOK_DEADLINE`, the context is 12a alone."""

        self.sign_in(repo_token=True)
        self.bind()
        self.mount.script["recall"] = fakes.stalled(fakes.tool_result("", context([])))
        self._payload = self.payload_for("session-start")
        child = subprocess.Popen(
            [str(HOOKS["session-start"])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.home),
            env=self.hook_env(SEMANTICLY_HOOK_DEADLINE="2"),
        )
        try:
            stdout, stderr = child.communicate(self._payload, timeout=12)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            self.fail("the hook outlived its deadline")
        self.assertEqual(child.returncode, 0, stderr)
        out = json.loads(stdout or "{}")
        self.assertEqual(
            out,
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": fill(SENTENCE_12A, REPO),
                }
            },
            "waits for an empty recall answer to count as no standing line",
        )
        self.assertEqual(len(stderr.splitlines()), 1, stderr)
        self.assertIn(self.ROW_28, stderr)

    def later_hooks_send_nothing(self) -> None:
        before = self.connections()
        self.fire("sweep")
        for _ in range(2):
            self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")
        self.assertEqual(self.connections(), before, "a later hook opened a connection")
        self.assert_absent(TRANSCRIPT_MARK, MEMORY_MARK, PROMPT_MARK)

    def test_an_exit_2_start_run_leaves_no_record(self):
        """A start run that exits 2 with nothing written, and one that exits 2 after its record."""

        with self.subTest(case="after it wrote nothing"):
            self.reset()
            self.default()
            self.plant_record()
            (self.sem / "config.json").write_text("{not json", encoding="utf-8")
            self.start()
            self.assertFalse(self.record_path().exists(), "a record stands after exit 2")
            self.later_hooks_send_nothing()
        with self.subTest(case="after it wrote its record"):
            self.reset()
            self.child_plugin("exit2")
            self.default()
            self.start()
            self.assertTrue(
                (self.home / "wrapper.log").exists(), "the start run was never started (Task 7)"
            )
            self.assertFalse(
                self.record_path().exists(),
                "the helper left the record the run wrote before exit 2",
            )
            self.later_hooks_send_nothing()

    def test_the_helper_names_its_own_failure_in_one_log_line(self):
        """H-112. A helper that raises after its reader returned logs row 31 with the type alone."""

        self.default()
        self.plugin_root = self.plugin_with({})
        helper = self.plugin_root / "hooks" / "hook_inputs.py"
        text = helper.read_text(encoding="utf-8")
        marker = '    """The one JSON line `session_message.py` reads, with the fields of §6.13 and no other."""\n'
        self.assertIn(marker, text)
        helper.write_text(
            text.replace(marker, marker + '    raise RuntimeError("secret detail")\n', 1),
            encoding="utf-8",
        )
        result, _ = self.start()
        self.assertEqual(
            result.stderr,
            "semanticly[session-start]: the hook's helper failed (RuntimeError); "
            "nothing recalled\n",
        )
        self.assertNotIn("secret detail", result.stderr)

    def test_a_helper_that_fails_after_the_start_run_clears_the_record(self):
        """With `context_line` raising after the run wrote its record, no record stays."""

        self.default()
        self.plugin_root = self.plugin_with({})
        helper = self.plugin_root / "hooks" / "hook_inputs.py"
        text = helper.read_text(encoding="utf-8")
        probe = 'def context_line(cli, answer: dict, transcript: str, until: float = float("inf")) -> str:\n'
        self.assertIn(probe, text)
        marker = '    """The one JSON line `session_message.py` reads, with the fields of §6.13 and no other."""\n'
        self.assertIn(marker, text)
        helper.write_text(
            text.replace(marker, marker + '    raise RuntimeError("boom")\n', 1), encoding="utf-8"
        )
        self.start()
        self.assertTrue(self.tool_names(), "the start run never ran")
        self.assertFalse(self.record_path().exists(), "a record stands after the helper failed")
        self.later_hooks_send_nothing()


class ExpiryStartTests(DefaultTestCase):
    """G-r. The start run's re-mint arm, as the hook's log and the session message tell it."""

    EXPIRED = {"error": {"code": "token_expired", "message": "The token has expired."}}

    def expired_first(self, mint: dict | None = None) -> None:
        """A default whose first `{}` call is refused `token_expired`, and whose mint answers `mint`."""

        self.default()
        self.mount.script[PROVISION] = [fakes.http_answer(401, self.EXPIRED), bound()]
        if mint is not None:
            self.mount.script[MINT] = mint

    @staticmethod
    def logged(line: str) -> str:
        """`line` as the hook logs it, with its own prefix in the place of the CLI's."""

        return line.removeprefix("semanticly: ")

    def test_after_a_re_mint_that_is_stored_the_log_holds_the_arms_line_and_the_message_does_not(
        self,
    ):
        """Item 6, row 35. Drives a re-mint that the keychain stores.

        The hook's one log line carries `TOKEN_EXPIRED_LINE`. Neither
        `systemMessage` nor `additionalContext` says the token had expired.
        """

        self.expired_first()
        result, out = self.start()
        self.assertIn(self.logged(contract.TOKEN_EXPIRED_LINE.format(repo=REPO)), result.stderr)
        self.assertNotIn("had expired", json.dumps(out))

    def test_inside_the_floor_the_log_holds_the_floors_line_and_the_message_does_not(self):
        """Items 4 and 5, row 12. Drives an expiry for a token recorded a minute old.

        The log's line is the floor's. The message holds neither "abnormal"
        nor the remedy.
        """

        self.expired_first()
        account = cli.keychain_account(REPO, self.origin)
        (self.sem / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 60}}), encoding="utf-8"
        )
        result, out = self.start()
        lines = {
            self.logged(EXPIRY_FLOOR_AFTER.format(repo=REPO, age=age)) for age in range(60, 63)
        }
        self.assertTrue(any(line in result.stderr for line in lines), result.stderr)
        self.assertNotIn("abnormal", json.dumps(out))
        self.assertNotIn("semanticly login", json.dumps(out))

    def test_after_a_re_mint_answered_503_the_message_does_not_send_the_person_to_login(self):
        """Item 3, row 15. Drives a re-mint the server answers `503`.

        No token is held, but `login` repairs nothing, so the message holds no
        step.
        """

        self.expired_first(
            fakes.http_answer(503, {"error": {"code": "internal", "message": "Oops."}})
        )
        _, out = self.start()
        self.assertNotIn("Run `semanticly login` in a terminal.", self.system(out) or "")

    def test_after_a_re_mint_refused_401_the_message_holds_the_no_token_sentence(self):
        """Item 3's exception, row 14. Drives a re-mint under a sign-in the server refuses."""

        self.expired_first(
            fakes.http_answer(
                401,
                {
                    "error": {
                        "code": "invalid_token",
                        "message": "That token is unknown, expired, or revoked.",
                    }
                },
            )
        )
        _, out = self.start()
        self.assertIn(fill(NO_TOKEN, REPO), self.system(out) or "")


class UnannouncedTests(DefaultTestCase):
    def test_an_unannounced_default_sends_the_lookup_alone_and_tells_the_model(self):
        """Drives all four bases and levels with no `announced.json` entry."""

        cases = (
            ("org_default", ORG_DEFAULT, "write"),
            ("org_default", ORG_DEFAULT, "read"),
            ("member_default", MEMBER_DEFAULT, "write"),
            ("member_default", MEMBER_DEFAULT, "read"),
        )
        for basis, resolved, level in cases:
            with self.subTest(basis=basis, level=level):
                self.reset()
                self.default(level=level, resolved=resolved, announced=False)
                result, out = self.start()
                self.assertEqual(
                    self.methods(),
                    ["initialize", "notifications/initialized", "tools/call", "DELETE"],
                    NONE_WAIT,
                )
                self.assertEqual(
                    [(c["name"], c["arguments"]) for c in self.tool_calls()], [("list_repos", {})]
                )
                self.assertEqual(
                    out,
                    {
                        "systemMessage": fill(UNANNOUNCED_LINE, REPO, basis),
                        "hookSpecificOutput": {
                            "hookEventName": "SessionStart",
                            "additionalContext": SENTENCE_12D,
                        },
                    },
                    WAIT,
                )
                self.assertNotIn("acme/support", SENTENCE_12D)
                self.assertFalse((self.sem / "announced.json").exists())
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual(record["provision"], "unannounced")
                self.assertEqual(result.stderr, f"semanticly[session-start]: {ROW_17}\n")

    def test_login_in_a_terminal_turns_the_default_on_at_the_next_session_start(self):
        """With the entry and the repository token planted, the next start prints the default."""

        self.default(announced=False)
        self.start()
        self.assertTrue(self.record_path().exists(), f"no record: {NONE_WAIT}")
        self.assertEqual(
            json.loads(self.record_path().read_text(encoding="utf-8"))["provision"],
            "unannounced",
            NONE_WAIT,
        )
        self.announce()
        self.mount.requests.clear()
        before = self.connections()
        self.fire("prompt")
        self.assertEqual(self.connections(), before, "a prompt left under an unannounced record")
        self.start(source="compact")
        self.assertEqual(
            json.loads(self.record_path().read_text(encoding="utf-8"))["provision"], "bound"
        )
        names = [c["name"] for c in self.tool_calls()]
        self.assertEqual(names, ["list_repos", "recall"])
        self.assertEqual(
            [r["body"] for r in self.mount.requests if r["path"].endswith("/provision")], [{}]
        )
        self.assertEqual([r for r in self.mount.requests if r["path"] == "/mcp/cli-token"], [])
        self.fire("prompt")
        self.assertIn("recall", [c["name"] for c in self.tool_calls()][2:])


class BranchTests(DefaultTestCase):
    def test_a_pending_branch_is_said_in_every_session_inside_the_gap(self):
        """The Pending line prints in the session that minted the token and in a later one."""

        for held in (False, True):
            with self.subTest(token_held=held):
                self.reset()
                self.default(repo_token=held, status=pending())
                _, out = self.start()
                self.assertIn(fill(PENDING_LINE), self.lines(out), WAIT)

    def test_no_session_start_prints_the_bound_line(self):
        for held in (False, True):
            with self.subTest(token_held=held):
                self.reset()
                self.default(repo_token=held)
                _, out = self.start()
                self.assertEqual(self.lines(out)[0], fill(VARIANT_1, REPO), WAIT)
                self.assertNotIn("Your branch on", self.system(out))

    def test_a_failed_branch_prints_the_fifth_variant_and_recalls_nothing(self):
        """With `failed` the message is variant 5 and then the server's `no_branch` sentence."""

        self.default(status=failed())
        result, out = self.start()
        self.assertEqual(self.lines(out)[:2], [fill(VARIANT_5, REPO), NO_BRANCH_MESSAGE], WAIT)
        self.assertNotIn("recall", self.tool_names())
        self.assertEqual(
            self.additional(out), fill("Semantic.ly memory from {org}/{slug}, {phrase}.", REPO)
        )
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn(ROW_24.format(repo=REPO), result.stderr)
        self.assertNotIn(ROW_14, result.stderr)


class EarlierSessionsTests(DefaultTestCase):
    def test_the_earlier_sessions_sentence_counts_the_other_transcripts(self):
        """Sentence A names the count of other `.jsonl` files and holds no "now"."""

        self.default()
        self.add_transcripts(2)
        _, out = self.start()
        sentence = fill(SENTENCE_A, REPO, n=3)
        self.assertIn(sentence, self.lines(out), WAIT)
        self.assertNotIn(" now", sentence)

    def test_the_earlier_sessions_sentence_waits_in_the_gap_alone(self):
        """Sentence B prints in the gap. An `unannounced` record in the folder does not count."""

        self.default(status=pending())
        _, out = self.start()
        self.assertIn(fill(SENTENCE_B, REPO, n=1), self.lines(out), WAIT)

        self.reset()
        self.default()
        self.other_record("earlier", provision="unannounced")
        _, out = self.start()
        self.assertIn(fill(SENTENCE_A, REPO, n=1), self.lines(out), WAIT)

    def test_a_scan_past_the_hook_deadline_leaves_the_earlier_sessions_sentence_out(self):
        """The scan of the transcript folder stops at the hook's deadline and says so in one log line."""

        self.default()
        self.add_transcripts(2)
        result, out = self.start(SEMANTICLY_HOOK_DEADLINE="0.2")
        self.assertNotIn(fill(SENTENCE_A, REPO, n=3), self.lines(out))
        self.assertEqual(self.lines(out)[0], fill(VARIANT_1, REPO))
        self.assertEqual(
            result.stderr,
            "semanticly[session-start]: the scan of earlier sessions "
            "ran past the hook's deadline; their sentence is left out\n",
        )

    def test_no_earlier_sessions_sentence_unless_the_session_uploads(self):
        """Absent for a reader, an empty directory, a later session, a failed branch and more."""

        def setup(name):
            if name == "a reader":
                self.default(level="read")
            elif name == "an empty directory":
                self.default()
                (self.store / "earlier.jsonl").unlink()
            elif name == "a later session":
                self.default()
                self.other_record("earlier")
            elif name == "a failed branch":
                self.default(status=failed())
            elif name == "capture off":
                self.default(config={"capture": False})
            elif name == "a foreign session":
                self.default()
                self.plant_record(origin="acme/other")
            elif name == "a no_token record":
                self.default(repo_token=False)
                self.mount.script[MINT] = fakes.http_answer(
                    401, {"error": {"code": "invalid_token", "message": "No."}}
                )

        for name in (
            "a reader",
            "an empty directory",
            "a later session",
            "a failed branch",
            "capture off",
            "a foreign session",
            "a no_token record",
        ):
            with self.subTest(case=name):
                self.reset()
                setup(name)
                _, out = self.start()
                self.assertNotIn(REMINDER, self.system(out) or "", WAIT)
                self.assertNotIn("Earlier sessions of this project", self.system(out) or "")


class CauseTests(DefaultTestCase):
    def test_the_memory_sentence_follows_an_upload_variant_and_no_other(self):
        """It prints after variants 1 and 3, and is absent in every no-upload state."""

        for name, template in (("variant 1", VARIANT_1), ("variant 3", VARIANT_3)):
            with self.subTest(case=name):
                self.reset()
                self.default(config={"prompt_recall": False} if template is VARIANT_3 else None)
                _, out = self.start()
                self.assertEqual(
                    self.lines(out)[:2], [fill(template, REPO), fill(MEMORY_SENTENCE, REPO)], WAIT
                )
        for name in (
            "a reader",
            "a foreign session",
            "a failed branch",
            "capture off",
            "an unannounced default",
        ):
            with self.subTest(case=name):
                self.reset()
                if name == "a reader":
                    self.default(level="read")
                elif name == "a foreign session":
                    self.default()
                    self.plant_record(origin="acme/other")
                elif name == "a failed branch":
                    self.default(status=failed())
                elif name == "capture off":
                    self.default(config={"capture": False})
                else:
                    self.default(announced=False)
                _, out = self.start()
                self.assertNotIn(REMINDER, self.system(out) or "", WAIT)
                self.assertNotIn(fill(MEMORY_SENTENCE, REPO), self.system(out) or "")

    def test_a_foreign_session_recalls_from_the_default_and_says_it_is_not_uploaded(self):
        """A `compact` start under a foreign record recalls, prints variant 2 and the foreign sentence."""

        def injected():
            path = self.record_path("injected.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {"repo": "acme/other", "level": "write", "standing": [], "fact_ids": []}
                ),
                encoding="utf-8",
            )

        planted = {
            "a file record for another repository": lambda: self.plant_record(
                basis="file",
                level=None,
                provision=None,
                repo="acme/checkout",
                origin="acme/checkout",
            ),
            "a record under another default": lambda: self.plant_record(
                repo="acme/other", origin="acme/other"
            ),
            "an injected file and no record": injected,
        }
        for name, plant in planted.items():
            with self.subTest(case=name):
                self.reset()
                self.default()
                plant()
                _, out = self.start(source="compact")
                self.assertEqual(
                    self.lines(out)[:2], [fill(VARIANT_2, REPO), fill(FOREIGN, REPO)], WAIT
                )
                self.assertIn("recall", self.tool_names())
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual(record["repo"], REPO)
                self.assertNotEqual(record["origin"], REPO, "the origin is kept")

    def test_no_message_says_uploaded_when_nothing_will_be_captured(self):
        """Drives rows 3a to 6 of §6.256 as one table."""

        def foreign():
            self.default()
            self.plant_record(origin="acme/other")

        def no_token():
            self.default(repo_token=False)
            self.mount.script[MINT] = fakes.http_answer(
                401, {"error": {"code": "invalid_token", "message": "No."}}
            )

        rows = (
            (
                "row 3a, unannounced",
                lambda: self.default(announced=False),
                [fill(UNANNOUNCED_LINE, REPO)],
            ),
            (
                "capture off",
                lambda: self.default(config={"capture": False}),
                [fill(VARIANT_2, REPO), CAPTURE_OFF],
            ),
            ("a foreign session", foreign, [fill(VARIANT_2, REPO), fill(FOREIGN, REPO)]),
            ("a no_token record", no_token, [fill(VARIANT_2, REPO), fill(NO_TOKEN, REPO)]),
        )
        for name, setup, expected in rows:
            with self.subTest(row=name):
                self.reset()
                setup()
                _, out = self.start()
                self.assertEqual(self.lines(out)[: len(expected)], expected, WAIT)
                self.assertNotIn("uploaded for extraction", self.system(out))
        for name, answer in (
            (
                "unanswered",
                fakes.http_answer(500, {"error": {"code": "internal", "message": "No."}}),
            ),
            ("unsupported", fakes.http_answer(404, text="404 page not found")),
        ):
            with self.subTest(row=name):
                self.reset()
                self.default(status=answer)
                _, out = self.start()
                self.assertEqual(
                    self.lines(out)[:2], [fill(VARIANT_1, REPO), fill(MEMORY_SENTENCE, REPO)], WAIT
                )
                self.assertNotIn("Your branch on", self.system(out))

    def test_the_message_under_a_default_stays_under_2500_characters(self):
        """The longest message holds variant 1, the memory sentence, the Pending line, B and a receipt."""

        self.default(status=pending())
        self.answer(
            context([line("a1", "One.")], recent_writes=writes(awaiting=3, quota=2, proposals=1))
        )
        _, out = self.start()
        message = self.system(out) or ""
        for part in (
            fill(VARIANT_1, REPO),
            fill(MEMORY_SENTENCE, REPO),
            fill(PENDING_LINE),
            fill(SENTENCE_B, REPO, n=1),
            "await review",
        ):
            self.assertIn(part, message, WAIT)
        self.assertLess(len(message), 2500)


class NoneAnswerTests(DefaultTestCase):
    def test_each_answer_that_is_no_default_recalls_nothing_and_prints_the_right_sentence(self):
        """The reminder for a lookup that answered, the lookup sentence for one that did not."""

        text, structured = fakes.repos_content(ROWS, ORG_DEFAULT)
        unknown = dict(structured, resolved={"repo": REPO, "repo_basis": "team_default"})
        cases = (
            ("an old server", lambda: self.default(resolved=fakes.ABSENT), "reminder", ROW_14),
            ("null", lambda: self.default(resolved=None), "reminder", ROW_14),
            (
                "only_repo",
                lambda: self.default(resolved={"repo": REPO, "repo_basis": "only_repo"}),
                "reminder",
                ROW_14,
            ),
            (
                "an unknown basis",
                lambda: (
                    self.default(),
                    self.mount.script.update(list_repos=fakes.tool_result(text, unknown)),
                ),
                "reminder",
                ROW_14,
            ),
            (
                "a refused lookup",
                lambda: (
                    self.default(),
                    self.mount.script.update(list_repos=fakes.refusal("missing_scope", "No.")),
                ),
                "lookup",
                ROW_16[:34],
            ),
            (
                "an unusable default",
                lambda: self.default(resolved={"repo": "acme/ghost", "repo_basis": "org_default"}),
                "lookup",
                ROW_16[:34],
            ),
        )
        for name, setup, kind, row in cases:
            with self.subTest(answer=name):
                self.reset()
                setup()
                result, out = self.start()
                expected = REMINDER if kind == "reminder" else LOOKUP_SENTENCE
                self.assertEqual(self.system(out), expected, NONE_WAIT)
                self.assertNotIn("recall", self.tool_names())
                self.assertEqual(len(result.stderr.splitlines()), 1)
                self.assertIn(row, result.stderr)
        with self.subTest(answer="signed out"):
            self.reset()
            self.serve(None)
            result, out = self.start()
            self.assertEqual(self.system(out), REMINDER)
            self.assertIn(ROW_15, result.stderr, "waits for the helper's log rows (Task 7)")

    def test_the_reminder_keeps_the_contract_sentence_first(self):
        """H-119. Contract §11.1's reminder opens the message whole, as question D100 ruled (Task 15.13)."""

        self.default(resolved=None)
        result, out = self.start()
        self.assertEqual(result.returncode, 0)
        self.assertLessEqual(len(result.stderr.splitlines()), 1, result.stderr)
        message = self.system(out) or ""
        self.assertTrue(message.startswith(contract.REMINDER), message)
        self.assertEqual(message, REMINDER_AFTER)

    def test_every_none_answer_restrains_the_model(self):
        """Row 12b for `no_default` and `basis_not_default`, row 12c for the rest, nothing on Cowork."""

        cases = (
            ("no_default", lambda: self.default(resolved=None), SENTENCE_12B),
            (
                "basis_not_default",
                lambda: self.default(resolved={"repo": REPO, "repo_basis": "only_repo"}),
                SENTENCE_12B,
            ),
            ("signed out", lambda: self.serve(None), SENTENCE_12C),
            ("an old server", lambda: self.default(resolved=fakes.ABSENT), SENTENCE_12C),
            (
                "a failed lookup",
                lambda: (
                    self.default(),
                    self.mount.script.update(list_repos=fakes.refusal("missing_scope", "No.")),
                ),
                SENTENCE_12C,
            ),
            (
                "an unusable default",
                lambda: self.default(resolved={"repo": "acme/ghost", "repo_basis": "org_default"}),
                SENTENCE_12C,
            ),
        )
        for name, setup, sentence in cases:
            with self.subTest(answer=name):
                self.reset()
                setup()
                _, out = self.start()
                self.assertEqual(self.additional(out), sentence, NONE_WAIT)
        with self.subTest(answer="Cowork"):
            self.reset()
            self.default()
            result, out = self.start(CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR)
            self.assertEqual(result.stdout, "")

    def test_a_failed_or_killed_lookup_prints_the_lookup_sentence(self):
        """A refused lookup, a reset connection, a stalled lookup and a killed start run."""

        def refused():
            self.default()
            self.mount.script["list_repos"] = fakes.refusal("missing_scope", "No.")

        def reset():
            self.default()
            self.mount.reset_first = 2

        def stalled():
            self.default()
            self.mount.script["list_repos"] = fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))

        def killed():
            self.default()
            self.child_plugin("killed")

        for name, setup, env in (
            ("a refused lookup", refused, {}),
            ("a reset connection", reset, {}),
            ("a stalled lookup", stalled, {"SEMANTICLY_START_CAP": "3"}),
            ("a killed start run", killed, {"SEMANTICLY_START_CAP": "3"}),
        ):
            with self.subTest(answer=name):
                self.reset()
                setup()
                _, out = self.start(**env)
                self.assertEqual(self.system(out), LOOKUP_SENTENCE, NONE_WAIT)
                self.assertEqual(self.additional(out), SENTENCE_12C)
                self.assertNotIn(REMINDER, self.system(out))

    def test_the_file_wins_over_a_default_and_makes_no_lookup(self):
        """With both, the recall names the file's repository, and the record reads `file`."""

        log, _ = self.argv_recorder()
        self.default()
        self.sign_in_file_repo("acme/checkout")
        self.bind("acme/checkout")
        self.start()
        self.assertNotIn("list_repos", self.tool_names())
        recalls = [c for c in self.tool_calls() if c["name"] == "recall"]
        self.assertEqual([c["arguments"]["repo"] for c in recalls], ["acme/checkout"])
        record = (
            json.loads(self.record_path().read_text(encoding="utf-8"))
            if self.record_path().exists()
            else {}
        )
        self.assertEqual(
            (record.get("basis"), record.get("origin")),
            ("file", "acme/checkout"),
            "the helper writes the file record (Task 7)",
        )
        self.assertEqual([e for e in self.logged(log) if e["argv"][:1] == ["resolve-repo"]], [])

    def sign_in_file_repo(self, repo: str) -> None:
        from test_session_start import cli

        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account(repo, self.origin), "slt_file_repo"
        )

    def test_a_default_name_opening_with_a_dash_arrives_whole(self):
        """A default named `-acme/support` reaches `recall` as `repo`."""

        from test_session_start import cli

        dash = "-acme/support"
        self.sign_in()
        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account(dash, self.origin), "slt_dash_repo"
        )
        self.announce(dash)
        rows = [
            {"repo": dash, "org": "-acme", "slug": "support", "level": "write", "description": ""}
        ]
        self.serve({"repo": dash, "repo_basis": "org_default"}, rows)
        self.mount.script[f"POST /v1/repos/{'-acme'}/support/provision"] = bound()
        self.start()
        recalls = [c for c in self.tool_calls() if c["name"] == "recall"]
        self.assertEqual([c["arguments"]["repo"] for c in recalls], [dash], WAIT)

        for hook in ("prompt", "ingest", "memory"):
            with self.subTest(hook=hook):
                path = self.record_path("injected.json")
                path.write_text(
                    json.dumps({"repo": dash, "level": "write", "standing": [], "fact_ids": []}),
                    encoding="utf-8",
                )
                before = len(self.tool_calls())
                self.fire(hook)
                names = {"prompt": "recall", "ingest": "ingest", "memory": "ingest"}
                named = [
                    c["arguments"].get("repo")
                    for c in self.tool_calls()[before:]
                    if c["name"] == names[hook]
                ]
                self.assertIn(dash, named, f"{hook} did not name the default whole (K3)")

    def test_cowork_makes_no_lookup(self):
        self.default()
        result, _ = self.start(CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR)
        self.assertEqual((result.stdout, self.connections()), ("", 0))

    def test_two_failing_children_share_one_log_line(self):
        """A record that cannot be written and a refused recall end in one line."""

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes a mode-500 directory")
        self.default()
        self.mount.script["recall"] = fakes.refusal("insufficient_level", "No.")
        directory = self.sem / "checkpoints"
        directory.mkdir()
        directory.chmod(0o500)
        self.addCleanup(directory.chmod, 0o700)
        result, _ = self.start()
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn("insufficient_level", result.stderr, NONE_WAIT)

        self.reset()
        self.default(announced=False)
        self.checkpoint_note()
        result, _ = self.start()
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn(ROW_17, result.stderr, NONE_WAIT)
        self.assertIn("is over", result.stderr, "the start run's note is in the same line")

    def checkpoint_note(self) -> None:
        """An old oversized record, which the start run's cleanup reads and says so."""

        from test_session_start import cli

        directory = self.sem / "checkpoints"
        directory.mkdir(parents=True, exist_ok=True)
        junk = directory / "junk.repo.json"
        junk.write_text(" " * (cli.STATE_FILE_MAX_BYTES + 10), encoding="utf-8")
        old = time.time() - 31 * 86400
        os.utime(junk, (old, old))


class RecordTests(DefaultTestCase):
    def test_a_session_start_with_a_repeated_id_replaces_the_earlier_record(self):
        """For `resume` and `compact`, the record is replaced and its `origin` kept."""

        for source in ("resume", "compact"):
            with self.subTest(source=source, case="a changed default"):
                self.reset()
                self.default()
                planted = self.plant_record(
                    repo="acme/docs", origin="acme/old", written_at=time.time() - 100
                )
                self.start(source=source)
                self.assertTrue(self.record_path().exists())
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual((record["repo"], record["origin"]), (REPO, "acme/old"), WAIT)
                self.assertGreater(record["written_at"], planted["written_at"])
            with self.subTest(source=source, case="a removed default"):
                self.reset()
                self.default(resolved=None)
                self.plant_record(written_at=time.time() - 100)
                self.start(source=source)
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual((record["basis"], record["reason"]), ("none", "no_default"), WAIT)
        with self.subTest(case="a new id"):
            self.reset()
            self.default()
            self.plant_record()
            self._payload = json.dumps(
                {
                    "session_id": "another-id",
                    "transcript_path": str(self.transcript),
                    "cwd": str(self.project),
                    "hook_event_name": "SessionStart",
                    "source": "startup",
                }
            )
            self.run_hook(HOOKS["session-start"], SEMANTICLY_SWEEP_WAIT="2")
            self.assertTrue(self.record_path().exists(), "the other id's record stays")
            other = self.sem / "checkpoints" / "another-id.repo.json"
            self.assertTrue(other.exists(), WAIT)

    def test_no_hook_writes_announced_json(self):
        """Under an unannounced default, all five hooks on the argv recorder copy."""

        for level in ("read", "write"):
            with self.subTest(level=level):
                self.reset()
                log, _ = self.argv_recorder()
                self.default(level=level, announced=False)
                before = {p: t for p, t in self.files_under_sem().items()}
                self.run_together("session-start", "sweep")
                for hook, event in (
                    ("prompt", "UserPromptSubmit"),
                    ("ingest", "PreCompact"),
                    ("memory", "PreCompact"),
                ):
                    self.fire(hook, event=event)
                self.assertFalse((self.sem / "announced.json").exists())
                after = self.files_under_sem()
                changed = {p for p in after if before.get(p) != after[p]}
                self.assertEqual(
                    {Path(p).name for p in changed}, {f"{SESSION_MARK}.repo.json"}, NONE_WAIT
                )
                argv = [e["argv"] for e in self.logged(log)]
                self.assertEqual(argv, [["resolve-repo", f"--session={SESSION_MARK}"]])


class EncoderTests(DefaultTestCase):
    ENCODER = HOOKS["session-start"].parent / "session_message.py"

    def run_encoder(self, stdin: str) -> subprocess.CompletedProcess:
        self.assertTrue(self.ENCODER.exists(), "there is no encoder yet (Task 7)")
        return subprocess.run(
            ["python3", str(self.ENCODER)],
            input=stdin,
            text=True,
            capture_output=True,
            timeout=30,
            env=self.env(),
        )

    def context_line(self, **fields) -> str:
        base = {
            "repo": REPO,
            "basis": "org_default",
            "phrase": fill("{phrase}", REPO),
            "level": "write",
            "why": "",
            "provision": {"status": "bound", "branch": None, "message": None},
            "foreign": False,
            "prompt_recall": True,
            "capture": True,
            "earlier": 0,
            "first_session": False,
            "token_held": True,
        }
        return json.dumps({**base, **fields})

    def test_the_encoder_reads_the_context_and_the_recall_from_stdin(self):
        """It takes no argument, and a hostile fact survives, in its place or not at all."""

        hostile = 'say "hi" \\ and — 見本\nsecond line'
        recall = json.dumps(context([line("a1", hostile)]))
        done = self.run_encoder(self.context_line() + "\n" + recall)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual(out["systemMessage"].split("\n")[0], fill(VARIANT_1, REPO))
        self.assertEqual(
            out["hookSpecificOutput"]["additionalContext"],
            default_header(REPO) + "\n\n[standing] " + hostile,
        )

        bad = self.run_encoder("this is not a context line\n" + recall)
        self.assertEqual((bad.returncode, bad.stdout), (1, ""))


class TokenHeldEncoderTests(DefaultTestCase):
    """G-w. The encoder reads `token_held` from the context line, and a line with no key reads as false."""

    ENCODER = EncoderTests.ENCODER
    run_encoder = EncoderTests.run_encoder
    context_line = EncoderTests.context_line

    def test_a_context_line_with_no_token_held_key_reads_as_not_held(self):
        """Drives the encoder over a bound writer's line with the key left out, then set to true."""

        recall = json.dumps(context([]))
        bare = json.loads(self.context_line())
        bare.pop("token_held")
        with self.subTest(key="absent"):
            done = self.run_encoder(json.dumps(bare) + "\n" + recall)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["systemMessage"], fill(VARIANT_2, REPO))
        with self.subTest(key="true"):
            done = self.run_encoder(self.context_line() + "\n" + recall)
            self.assertEqual(
                json.loads(done.stdout)["systemMessage"].split("\n")[:2],
                [fill(VARIANT_1, REPO), fill(MEMORY_SENTENCE, REPO)],
            )


class TokenHeldMessageTests(DefaultTestCase):
    """G-w. The message says a session is uploaded only when the start run held a token."""

    def refused_mint(self, code: int = 503) -> dict:
        return fakes.http_answer(code, {"error": {"code": "internal", "message": "Oops."}})

    def no_token_held(
        self, case: str, config: dict | None = None, **env
    ) -> tuple[subprocess.CompletedProcess, dict]:
        """A start run that ends `unanswered` with no token held, for `case`."""

        expired = fakes.http_answer(
            401, {"error": {"code": "token_expired", "message": "The token has expired."}}
        )
        if case == "a first mint answered 503":
            self.default(repo_token=False, config=config)
            self.mount.script[MINT] = self.refused_mint()
        elif case == "a re-mint answered 503":
            self.default(config=config)
            self.mount.script[PROVISION] = [expired, bound()]
            self.mount.script[MINT] = self.refused_mint()
        else:
            self.default(config=config)
            self.mount.script[PROVISION] = [expired, bound()]
            self.keychain.slow_store(10)
            env["SEMANTICLY_START_CAP"] = "4"
        return self.start(**env)

    CASES = ("a first mint answered 503", "a re-mint answered 503", "a store past the deadline")

    def test_a_start_that_held_no_token_says_nothing_of_an_upload(self):
        """Drives the start run over each way it ends `unanswered` with no token held.

        The message is variant 2, or variant 4 with per-prompt recall off, and
        nothing else. No `memory` sentence, no sentence on earlier sessions and
        no word of `login` follows it, though other transcripts stand beside this one.
        """

        for case in self.CASES:
            for recall_on in (True, False):
                with self.subTest(case=case, recall=recall_on):
                    self.reset()
                    self.add_transcripts(2)
                    _, out = self.no_token_held(
                        case, None if recall_on else {"prompt_recall": False}
                    )
                    self.assertEqual(
                        self.system(out), fill(VARIANT_2 if recall_on else VARIANT_4, REPO)
                    )
                    self.assertNotIn("uploaded", self.system(out))
                    self.assertNotIn("semanticly login", self.system(out))

    def test_a_start_that_held_a_token_keeps_the_upload_sentences_whatever_the_status(self):
        """Drives a `{}` call answered `503` under a held token, which is `unanswered` with the token held."""

        self.default()
        self.add_transcripts(2)
        self.mount.script[PROVISION] = fakes.http_answer(
            503, {"error": {"code": "internal", "message": "Oops."}}
        )
        _, out = self.start()
        self.assertEqual(self.lines(out)[:2], [fill(VARIANT_1, REPO), fill(MEMORY_SENTENCE, REPO)])

    def test_a_start_whose_mint_was_refused_401_keeps_the_no_token_sentence(self):
        """Drives a first mint refused `401`, which `login` repairs."""

        self.default(repo_token=False)
        self.mount.script[MINT] = fakes.http_answer(
            401, {"error": {"code": "invalid_token", "message": "No."}}
        )
        _, out = self.start()
        self.assertEqual(self.lines(out)[:2], [fill(VARIANT_2, REPO), fill(NO_TOKEN, REPO)])


class SignedOutMessageTests(DefaultTestCase):
    """H-140's subtest for the status `signed_out`, with `sv-4` read from the contract's fixture."""

    def open_entry(self) -> None:
        host = urllib.parse.urlsplit(self.origin).netloc
        now = time.time()
        (self.sem / "conditions.json").write_text(
            json.dumps(
                {
                    "open": {
                        host: {"signed_out": {"opened_at": now, "told_at": None, "read_at": now}}
                    }
                }
            ),
            encoding="utf-8",
        )

    def test_a_token_kept_under_an_open_signed_out_gets_the_contracts_sentence(self):
        """Drives a start run whose `{}` call is refused under a held token, with `signed_out` open.

        The message is variant 2, or variant 4 with per-prompt recall off, and
        then the contract's sentence in the place of the `no token` sentence.
        A later `ingest.sh` run sends nothing and logs the D155 row.
        """

        for recall_on in (True, False):
            with self.subTest(recall=recall_on):
                self.reset()
                self.default(config=None if recall_on else {"prompt_recall": False})
                self.mount.script[PROVISION] = fakes.http_answer(
                    401, {"error": {"code": "token_expired", "message": "The token has expired."}}
                )
                self.open_entry()
                _, out = self.start()
                variant = VARIANT_2 if recall_on else VARIANT_4
                self.assertEqual(self.lines(out)[:2], [fill(variant, REPO), SIGNED_OUT_SENTENCE])
                self.assertNotIn(fill(NO_TOKEN, REPO), self.system(out))
        with self.subTest(case="a later capture hook"):
            before = len(self.mount.requests)
            result = self.fire("ingest", event="SessionEnd")
            self.assertEqual(result.stderr, logged(ROW_NO_TOKEN_HELD, "ingest"))
            self.assertEqual(len(self.mount.requests), before)

    def test_a_token_deleted_because_its_refusal_could_not_be_recorded_still_gets_the_contracts_sentence(
        self,
    ):
        """Drives the A42 fail-closed delete in the start run, with `signed_out` open and `refused` unwritable.

        The start run's status is `signed_out`, so the message is variant 2
        and then the contract's sentence, and the `no token` sentence is absent.
        """

        self.default()
        self.mount.script[PROVISION] = fakes.http_answer(
            401, {"error": {"code": "token_expired", "message": "The token has expired."}}
        )
        self.open_entry()
        (self.sem / "refused").write_text("", encoding="utf-8")
        _, out = self.start()
        self.assertEqual(self.lines(out)[:2], [fill(VARIANT_2, REPO), SIGNED_OUT_SENTENCE])
        self.assertNotIn(fill(NO_TOKEN, REPO), self.system(out))

    def test_no_token_held_under_an_open_signed_out_keeps_the_no_token_sentence(self):
        """Drives a start run that would have sent a first mint, with `signed_out` open."""

        self.default(repo_token=False)
        self.open_entry()
        _, out = self.start()
        self.assertEqual(self.lines(out)[:2], [fill(VARIANT_2, REPO), fill(NO_TOKEN, REPO)])
        self.assertNotIn(SIGNED_OUT_SENTENCE, self.system(out))


class CapTests(DefaultTestCase):
    def cli_module(self):
        from test_session_start import cli

        return cli

    def test_a_cap_variable_that_is_not_finite_is_ignored(self):
        """The CLI's rule in process, then `session-start.sh` with a non-finite deadline."""

        cli = self.cli_module()
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                os.environ["SEMANTICLY_TEST_CAP"] = value
                os.environ["SEMANTICLY_START_CAP"] = value
                self.addCleanup(os.environ.pop, "SEMANTICLY_TEST_CAP", None)
                self.addCleanup(os.environ.pop, "SEMANTICLY_START_CAP", None)
                self.assertEqual(cli.env_cap_seconds("SEMANTICLY_TEST_CAP", 25), 25)
                self.assertEqual(cli.start_deadline(), 13.0)
        self.assert_normal_output("nan")

    def test_a_cap_variable_above_its_built_in_value_is_ignored(self):
        cli = self.cli_module()
        os.environ["SEMANTICLY_TEST_CAP"] = "26"
        self.addCleanup(os.environ.pop, "SEMANTICLY_TEST_CAP", None)
        self.assertEqual(cli.env_cap_seconds("SEMANTICLY_TEST_CAP", 25), 25)
        os.environ["SEMANTICLY_TEST_CAP"] = "3"
        self.assertEqual(cli.env_cap_seconds("SEMANTICLY_TEST_CAP", 25), 3.0)
        self.assert_normal_output("1000")

    def assert_normal_output(self, value: str) -> None:
        """`session-start.sh` under a `.semanticly` file prints its normal output."""

        self.reset()
        self.sign_in(repo_token=True)
        self.bind()
        self.answer(context([line("a1", "One.")]))
        _, out = self.start(SEMANTICLY_HOOK_DEADLINE=value)
        header = (self.additional(out) or "").split("\n\n")[0]
        self.assertTrue(
            header.startswith(fill("This project's .semanticly file names `{repo}`", REPO)),
            "the file sentence leads the context (Task 7)",
        )


if __name__ == "__main__":
    unittest.main()

"""The prompt, slice and memory hooks under a default (§6.3, §6.41, §6.42, §6.6).

Each test runs the real hook as a subprocess against the real bundled CLI and
`fakes.FakeMount`. The hooks read the session record that session start
leaves (§5.35), so a test plants one, as a start run writes it. The assertions
that a hook sends nothing read the mount's own record of every request and
every connection, and never an exit code alone.

The tests sit in their own file beside the per-hook files because they share
the proof harness, which imports `test_session_start`.
"""

from __future__ import annotations

import json
import os
import time
import unittest
from pathlib import Path

from proof import (
    HOOKS,
    MEMORY_MARK,
    ORG_DEFAULT,
    ROWS,
    SESSION_MARK,
    ProofTestCase,
    fakes,
)
from strings import (
    CAPTURE_OFF,
    HOOK_LOG_EXPIRED_DEFAULT_HAND,
    HOOK_LOG_EXPIRED_DEFAULT_HAND_MEMORY,
    HOOK_LOG_EXPIRED_DEFAULT_HAND_PROMPT,
    ROW_14,
    ROW_15,
    ROW_17,
    ROW_18,
    ROW_24,
    ROW_25,
    ROW_26,
    ROW_27,
    ROW_NO_TOKEN_HELD,
    VARIANT_2,
    fill,
    logged,
)
from test_session_start import COWORK_PROJECT_DIR, REPO, cli, context

OTHER = "acme/other"
GATE_WAIT = "waits for the prompt and capture readers (Task 8)"
PENDING_REFUSAL = (
    "This connection's branch in `acme/support` is still being created, so "
    "nothing was written. Send the same call again after `retry_after_seconds`."
)


def rows_at(level: str) -> list[dict]:
    return [{**ROWS[0], "level": level}, ROWS[1]]


class RecordHooks(ProofTestCase):
    """A machine with a default, an announced entry and a session record planted."""

    def serve(self, resolved=ORG_DEFAULT, rows=None) -> None:
        super().serve(resolved, rows)
        self.mount.script["POST /v1/repos/acme/support/provision"] = fakes.http_answer(
            200, {"repo": REPO, "branch": "agents/dana"}
        )

    def ready(self, *, level: str = "write", announced: bool = True, **record) -> None:
        self.sign_in(repo_token=True)
        if announced:
            self.announce(variant="read" if level == "read" else "write")
        self.serve(ORG_DEFAULT, rows_at(level))
        self.plant_record(level=level, **record)
        self.recorded_level(level)

    def recorded_level(self, level: str, repo: str = REPO) -> None:
        """What the session-start recall leaves for the CLI's capture gate."""

        path = self.record_path("injected.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"repo": repo, "level": level, "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def nothing_sent(self, message: str = "") -> None:
        self.assertEqual(self.mount.requests, [], message)
        self.assertEqual(self.connections(), 0, message)

    def assert_sends_nothing(self, hook: str, line: str | None, event: str = "SessionEnd") -> None:
        """`hook` opens no connection, prints nothing, and logs `line` (or nothing)."""

        before = self.connections()
        result = self.fire(hook, event=event)
        self.assertEqual(result.stdout, "", f"{hook} printed")
        self.assertEqual(self.connections(), before, f"{hook} opened a connection")
        self.assertEqual(result.stderr, line or "", f"{hook}: {GATE_WAIT}")

    def posts(self) -> list[dict]:
        return [
            c["arguments"]
            for c in self.tool_calls()
            if c["name"] == "ingest" and "slice" in c["arguments"]
        ]


class ExpiredDefaultTests(RecordHooks):
    """C-356's hook-log rows. The hook's run finds its session record gone when the arm reads it."""

    def check_rows(self, hook: str, rows: tuple[str, ...], **fire) -> None:
        """Run `hook` under a default whose token the server refuses once as expired.

        The record is deleted as the refused request arrives, so the CLI cannot
        see that the repository came from a default. The hook's one log line is
        the short line, with the remedy when a newer default is announced.
        """

        for form, expected in zip(("alone", "repo", "plain"), rows):
            with self.subTest(hook=hook, form=form):
                self.reset()
                self.ready()
                entries = json.loads((self.sem / "announced.json").read_text(encoding="utf-8"))
                [(key, entry)] = entries["announced"].items()
                if form != "alone":
                    newer = key.rsplit(":", 1)[0] + ":acme/docs"
                    entries["announced"][newer] = {**entry, "at": "2026-12-01T10:00:00Z"}
                    (self.sem / "announced.json").write_text(json.dumps(entries), encoding="utf-8")
                if form == "repo":
                    (self.sem / "mint-times.json").write_text(
                        json.dumps(
                            {
                                "minted": {
                                    cli.keychain_account(REPO, self.origin): time.time() - 7200
                                }
                            }
                        ),
                        encoding="utf-8",
                    )
                seen = []

                def refused(arguments):
                    if seen:
                        return {}
                    seen.append(True)
                    self.record_path().unlink(missing_ok=True)
                    return fakes.http_answer(
                        401,
                        {"error": {"code": "token_expired", "message": "The token has expired."}},
                    )

                self.mount.script["initialize"] = refused
                result = self.fire(hook, **fire)
                self.assertEqual(result.stderr.strip(), expected)

    def test_a_capture_hook_whose_record_is_gone_logs_the_short_line_in_each_of_its_forms(self):
        """Drives `ingest.sh`."""

        self.check_rows("ingest", HOOK_LOG_EXPIRED_DEFAULT_HAND, event="SessionEnd")

    def test_the_memory_hook_whose_record_is_gone_logs_the_short_line_in_each_of_its_forms(self):
        """Drives `memory.sh`, which writes the run's last line after its own prefix."""

        self.check_rows("memory", HOOK_LOG_EXPIRED_DEFAULT_HAND_MEMORY, event="SessionEnd")

    def test_the_prompt_hook_whose_record_is_gone_logs_the_short_line_in_each_of_its_forms(self):
        """Drives `prompt-recall.sh`. The recall goes again under the sign-in and is answered."""

        self.check_rows("prompt", HOOK_LOG_EXPIRED_DEFAULT_HAND_PROMPT)


class TokenHeldTests(RecordHooks):
    """G-y. A capture hook, the memory hook and the sweep read `token_held` from the session record."""

    # The sweep comes first, because it only acts on a record written just before it starts.

    CAPTURE = (
        ("sweep", "SessionStart"),
        ("ingest", "PreCompact"),
        ("ingest", "SessionEnd"),
        ("memory", "PreCompact"),
        ("memory", "SessionEnd"),
    )

    def test_a_record_whose_start_held_no_usable_token_ends_every_capture_path_with_the_d155_row(
        self,
    ):
        """Drives the capture hooks, the memory hook and the sweep with `token_held` false.

        Each exits 0 with the row in its after-bytes as its one stderr line,
        runs no CLI and sends no request. That holds with a token in the
        keychain too, which `ready` stores.
        """

        log, _ = self.argv_recorder()
        self.ready(token_held=False)
        for hook, event in self.CAPTURE:
            with self.subTest(hook=hook, event=event):
                result = self.fire(hook, event=event)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, logged(ROW_NO_TOKEN_HELD, hook))
        self.nothing_sent()
        self.assertEqual(self.logged(log), [], "a CLI process started")

    def test_a_record_whose_token_held_is_true_null_or_absent_sends_as_before(self):
        """Drives `ingest.sh` over each value of the key that does not hold a session back."""

        cases = {"true": {"token_held": True}, "null": {"token_held": None}, "absent": {}}
        for name, fields in cases.items():
            with self.subTest(token_held=name):
                self.reset()
                self.ready(**fields)
                result = self.fire("ingest", event="SessionEnd")
                self.assertNotIn("no usable token", result.stderr)
                self.assertTrue(self.posts(), "the slice was not posted")

    def test_the_prompt_hook_recalls_whatever_the_record_says_of_the_token(self):
        """Drives `prompt-recall.sh` over `false`, `true`, `null` and a record with no key."""

        cases = {
            "false": {"token_held": False},
            "true": {"token_held": True},
            "null": {"token_held": None},
            "absent": {},
        }
        for name, fields in cases.items():
            with self.subTest(token_held=name):
                self.reset()
                self.ready(**fields)
                self.fire("prompt")
                self.assertIn("recall", self.tool_names())

    def test_a_reader_whose_record_says_no_token_held_still_logs_the_read_row(self):
        """Drives the three hooks at `read`. The row for the key is checked after `read`."""

        self.ready(level="read", token_held=False)
        for hook, event in (
            ("ingest", "SessionEnd"),
            ("memory", "SessionEnd"),
            ("sweep", "SessionStart"),
        ):
            with self.subTest(hook=hook):
                result = self.fire(hook, event=event)
                self.assertEqual(result.stderr, logged(ROW_18, hook))
                self.assertNotIn("no usable token", result.stderr)

    def test_a_foreign_session_whose_record_says_no_token_held_still_logs_the_foreign_row(self):
        """Drives `ingest.sh` and `memory.sh` for a session that started under another repository."""

        self.ready(origin=OTHER, token_held=False)
        for hook in ("ingest", "memory"):
            with self.subTest(hook=hook):
                result = self.fire(hook, event="SessionEnd")
                self.assertEqual(result.stderr, logged(ROW_25, hook))


class PromptTests(RecordHooks):
    def test_a_default_with_a_record_recalls_without_a_lookup(self):
        """One MCP session, the `recall`, and no `list_repos`."""

        self.ready()
        self.fire("prompt")
        self.assertEqual(
            self.methods(),
            ["initialize", "notifications/initialized", "tools/call", "DELETE"],
            GATE_WAIT,
        )
        self.assertEqual(self.tool_names(), ["recall"])
        self.assertEqual(self.tool_calls()[0]["arguments"]["repo"], REPO)

    def test_a_missing_record_sends_nothing_and_looks_nothing_up(self):
        """With no record and no file, two prompts open no connection and start no child."""

        log, _ = self.argv_recorder()
        self.sign_in(repo_token=True)
        self.serve(ORG_DEFAULT)
        for _ in range(2):
            self.assert_sends_nothing("prompt", None)
        self.assertEqual([e for e in self.logged(log) if e["argv"][:1] == ["resolve-repo"]], [])

    def test_a_prompt_with_no_record_runs_no_keychain_tool(self):
        """H-108. With no record, and with a `file` record whose file is gone, no keychain tool runs."""

        for case in ("no record", "a file record whose file is gone"):
            with self.subTest(case=case):
                self.reset()
                self.sign_in(repo_token=True)
                self.serve(ORG_DEFAULT)
                if case != "no record":
                    self.plant_record(
                        basis="file",
                        level=None,
                        provision=None,
                        repo="acme/checkout",
                        origin="acme/checkout",
                    )
                before = len(self.keychain.calls())
                result = self.fire("prompt")
                self.assertEqual((result.stdout, result.stderr), ("", ""))
                self.assertEqual(
                    self.keychain.calls()[before:], [], "the prompt hook asked the keychain (K1)"
                )
                self.nothing_sent()

    def test_a_none_record_from_a_lookup_that_did_not_answer_logs_row_16(self):
        """H-109. Reasons that mean the lookup did not answer log row 16, the others row 14 or 15."""

        none = dict(basis="none", level=None, provision=None, repo=None, origin=None)
        for reason in ("unavailable", "default_unusable", "lookup_killed"):
            with self.subTest(reason=reason):
                self.reset()
                self.ready()
                self.plant_record(reason=reason, **none)
                result = self.fire("prompt")
                head = (
                    "semanticly[prompt-recall]: the organization default could not be looked up ("
                )
                self.assertTrue(result.stderr.startswith(head), result.stderr)
                self.assertTrue(result.stderr.endswith("); nothing recalled\n"), result.stderr)
                self.nothing_sent()
        for reason, row in (("no_default", ROW_14), ("not_signed_in", ROW_15)):
            with self.subTest(reason=reason):
                self.reset()
                self.ready()
                self.plant_record(reason=reason, **none)
                self.assert_sends_nothing("prompt", logged(row, "prompt"))

    def test_a_file_written_mid_session_applies_at_the_next_prompt(self):
        """A `.semanticly` that appears sends the next prompt to its repository."""

        self.ready()
        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account("acme/checkout", self.origin), "slt_checkout"
        )
        self.bind("acme/checkout")
        self.fire("prompt")
        recalls = [c["arguments"]["repo"] for c in self.tool_calls() if c["name"] == "recall"]
        self.assertEqual(recalls, ["acme/checkout"])
        self.assertNotIn("list_repos", self.tool_names())

    def test_a_file_written_after_a_failed_lookup_applies_at_the_next_prompt(self):
        """H2. A lookup that did not answer silences the hooks only until a `.semanticly` appears."""

        none = dict(basis="none", level=None, provision=None, repo=None, origin=None)
        for reason in ("unavailable", "default_unusable", "lookup_killed"):
            with self.subTest(reason=reason):
                self.reset()
                self.ready()
                self.plant_record(reason=reason, **none)
                self.fire("prompt")
                self.nothing_sent("the prompt before the file sent something")

                self.keychain.put(
                    cli.KEYCHAIN_SERVICE,
                    cli.keychain_account("acme/checkout", self.origin),
                    "slt_checkout",
                )
                self.bind("acme/checkout")
                self.fire("prompt")
                recalls = [
                    c["arguments"]["repo"] for c in self.tool_calls() if c["name"] == "recall"
                ]
                self.assertEqual(recalls, ["acme/checkout"])
                self.assertNotIn("list_repos", self.tool_names())

    def test_prompt_recall_false_reads_nothing_under_a_default(self):
        """No request, no record and no output."""

        self.ready()
        (self.sem / "config.json").write_text(
            json.dumps({"username": "dana", "prompt_recall": False}), encoding="utf-8"
        )
        before = {p: t for p, t in self.files_under_sem().items()}
        result = self.fire("prompt")
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.nothing_sent()
        self.assertEqual(self.files_under_sem(), before, "a file under ~/.semanticly changed")

    def test_a_failed_branch_sends_no_prompt(self):
        """With a `failed` record two prompts open no connection, and the line is row 24."""

        self.ready(provision="failed")
        for _ in range(2):
            self.assert_sends_nothing("prompt", logged(ROW_24, "prompt"))

    def test_a_file_written_after_a_failed_branch_applies_at_the_next_prompt(self):
        """H-121. H3 and fix round 2's V1. A `.semanticly` sends to the repository it names.

        The file may name another repository or the one whose branch failed,
        because the hooks read a live file before the session record.
        """

        with self.subTest(file="another repository"):
            self.ready(provision="failed")
            self.assert_sends_nothing("prompt", logged(ROW_24, "prompt"))
            self.nothing_sent("the prompt before the file sent something")

            self.keychain.put(
                cli.KEYCHAIN_SERVICE, cli.keychain_account(OTHER, self.origin), "slt_other"
            )
            self.bind(OTHER)
            self.fire("prompt")
            recalls = [c["arguments"]["repo"] for c in self.tool_calls() if c["name"] == "recall"]
            self.assertEqual(recalls, [OTHER])
            self.assertNotIn("list_repos", self.tool_names())
            self.assertEqual(
                [r["path"] for r in self.mount.requests if REPO in r["path"]],
                [],
                "a request went to the repository with the failed branch",
            )

        with self.subTest(file="the repository whose branch failed"):
            self.reset()
            self.ready(provision="failed")
            self.assert_sends_nothing("prompt", logged(ROW_24, "prompt"))
            self.nothing_sent("the prompt before the file sent something")

            self.bind(REPO)
            self.fire("prompt")
            recalls = [c["arguments"]["repo"] for c in self.tool_calls() if c["name"] == "recall"]
            self.assertEqual(recalls, [REPO])
            self.assertNotIn("list_repos", self.tool_names())

    def test_a_record_older_than_7_days_sends_nothing(self):
        """Two prompts, a slice and a memory run open no connection and log row 26."""

        self.ready(written_at=time.time() - 8 * 86400)
        self.assert_sends_nothing("prompt", logged(ROW_26, "prompt"))
        self.assert_sends_nothing("prompt", logged(ROW_26, "prompt"))
        self.assert_sends_nothing("ingest", logged(ROW_26, "ingest"))
        self.assert_sends_nothing("memory", logged(ROW_26, "memory"))
        self.nothing_sent()

        self.run_start_with_a_fresh_record()
        before = len(self.tool_calls())
        self.fire("prompt")
        self.assertIn("recall", [c["name"] for c in self.tool_calls()][before:])

    def run_start_with_a_fresh_record(self) -> None:
        self.fire("session-start", source="compact")

    def test_a_record_that_reads_unannounced_sends_nothing_even_after_an_entry_appears(self):
        """H-111. The record, not the entry planted after it, decides until the next session start."""

        self.ready(announced=False, provision="unannounced")
        self.announce()
        for hook in ("prompt", "ingest", "memory"):
            self.assert_sends_nothing(hook, logged(ROW_17, hook))
        self.nothing_sent()

    def test_a_foreign_session_captures_nothing_under_the_default(self):
        """`ingest.sh` and `memory.sh` log row 25. The prompt hook still recalls."""

        self.ready(origin=OTHER)
        for hook in ("ingest", "memory"):
            self.assert_sends_nothing(hook, logged(ROW_25, hook))
        self.nothing_sent()
        self.fire("prompt")
        self.assertIn("recall", self.tool_names(), GATE_WAIT)


class CaptureTests(RecordHooks):
    def test_a_default_at_write_posts_the_slice_with_the_repository_named(self):
        self.ready()
        self.fire("ingest")
        posts = self.posts()
        self.assertEqual(len(posts), 1, GATE_WAIT)
        self.assertEqual((posts[0]["repo"], posts[0]["session_ref"]), (REPO, SESSION_MARK))

    def test_a_default_at_read_ends_before_the_cli(self):
        """The hook logs row 18 and the mount sees nothing."""

        self.ready(level="read")
        self.assert_sends_nothing("ingest", logged(ROW_18, "ingest"))
        self.nothing_sent()

    def test_a_default_that_was_never_shown_captures_nothing(self):
        """With a record and no entry, `ingest.sh` and `memory.sh` log row 17 in its capture form."""

        self.ready(announced=False)
        for hook in ("ingest", "memory"):
            self.assert_sends_nothing(hook, logged(ROW_17, hook))
            self.assertTrue(logged(ROW_17, hook).endswith("nothing captured\n"))
        self.nothing_sent()

    def test_a_capture_hook_with_no_record_posts_nothing(self):
        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT)
        for hook in ("ingest", "memory"):
            self.assert_sends_nothing(hook, None)
        self.nothing_sent()

    def test_the_memory_hook_posts_to_the_default_under_the_projects_session_ref(self):
        self.ready()
        self.fire("memory")
        posts = self.posts()
        self.assertEqual(len(posts), 1, GATE_WAIT)
        self.assertEqual((posts[0]["repo"], posts[0]["kind"]), (REPO, "session"))
        self.assertRegex(posts[0]["session_ref"], r"^claude-code-memory:[0-9a-f]{32}$")

    def test_the_capture_hooks_send_nothing_while_the_branch_is_pending(self):
        """No connection, no CLI process and no output. After `bound` the tail posts from the cursor."""

        log, _ = self.argv_recorder()
        self.ready(provision="pending")
        for hook in ("ingest", "memory"):
            self.assert_sends_nothing(hook, None)
        self.nothing_sent()
        self.assertEqual(self.logged(log), [], "a CLI process started")
        self.plant_record(provision="bound")
        self.fire("ingest")
        posts = self.posts()
        self.assertEqual(len(posts), 1, GATE_WAIT)
        self.assertNotIn("after", posts[0], "the cursor never moved while the branch was pending")

    def test_a_failed_branch_sends_nothing_from_the_capture_hooks(self):
        """H-87 for `ingest.sh` and `memory.sh`: no connection, and row 24."""

        self.ready(provision="failed")
        for hook in ("ingest", "memory"):
            self.assert_sends_nothing(hook, logged(ROW_24, hook))
        self.nothing_sent()

    def bind_after_a_failed_lookup(self) -> None:
        """A `none` record from a lookup that did not answer, then a `.semanticly` for `acme/checkout`."""

        self.ready()
        self.plant_record(
            reason="unavailable", basis="none", level=None, provision=None, repo=None, origin=None
        )
        self.record_path("injected.json").unlink()
        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account("acme/checkout", self.origin), "slt_checkout"
        )
        self.bind("acme/checkout")

    def bind_after_a_failed_branch(self) -> None:
        """A `failed` record whose prompt sent nothing, then a `.semanticly` naming that repository.

        The start run that met the failed branch recalled nothing, so no level is recorded.
        """

        self.ready(provision="failed")
        self.assert_sends_nothing("prompt", logged(ROW_24, "prompt"))
        self.nothing_sent("the prompt before the file sent something")
        self.record_path("injected.json").unlink()
        self.bind(REPO)

    def assert_prompt_then_compaction_upload_everything(self, repo: str) -> None:
        """A prompt, then PreCompact, posts the whole transcript and the memory to `repo` alone."""

        self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")
        posts = self.posts()
        self.assertEqual({p["repo"] for p in posts}, {repo}, posts)
        transcript = [p for p in posts if p["session_ref"] == SESSION_MARK]
        memory = [p for p in posts if p["session_ref"].startswith("claude-code-memory:")]
        self.assertEqual((len(transcript), len(memory), len(posts)), (1, 1, 2), posts)
        self.assertNotIn("after", transcript[0])
        self.assertEqual([m["uuid"] for m in transcript[0]["slice"]], ["u1", "u1a"])
        self.assertIn(MEMORY_MARK, json.dumps(memory[0]["slice"]))

    def test_a_file_bound_after_a_failed_lookup_uploads_the_whole_session_after_a_prompt(self):
        """H-122. D9 and N4. After the prompt's recall, the session and the memory go to the file's repository.

        The transcript's first upload starts at its first message.
        """

        self.bind_after_a_failed_lookup()
        self.assert_prompt_then_compaction_upload_everything("acme/checkout")

    def test_a_file_naming_the_failed_repository_uploads_the_whole_session_after_a_prompt(self):
        """N4, H-122's twin. After a failed branch, a file naming that repository uploads to it.

        The prompt's recall records the level, and the transcript's first upload
        starts at its first message, because nothing was uploaded before.
        """

        self.bind_after_a_failed_branch()
        self.assert_prompt_then_compaction_upload_everything(REPO)

    def test_a_file_bound_after_a_failed_lookup_uploads_nothing_with_prompt_recall_off(self):
        """D9, hook-review 2. With no recall in the session no level is recorded, so nothing is sent."""

        self.bind_after_a_failed_lookup()
        (self.sem / "config.json").write_text(
            json.dumps({"username": "dana", "prompt_recall": False}), encoding="utf-8"
        )
        self.fire("prompt")
        self.nothing_sent("the prompt sent something with prompt_recall false")
        held = "this session has no recorded level on `acme/checkout`, so "
        lines = {
            "ingest": f"semanticly[ingest]: {held}its transcript is not captured.\n",
            "memory": f"semanticly[memory]: {held}the project's memory is not captured.\n",
        }
        for event in ("PreCompact", "SessionEnd"):
            for hook in ("ingest", "memory"):
                with self.subTest(event=event, hook=hook):
                    self.assert_sends_nothing(hook, lines[hook], event=event)
        self.nothing_sent()

    def test_capture_off_stops_the_capture_hooks_and_leaves_recall_on(self):
        """With `"capture": false` the readers read no record and send nothing, under all three sources."""

        for source in ("a file", "a default", "Cowork"):
            with self.subTest(source=source):
                self.reset()
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                (self.sem / "config.json").write_text(
                    json.dumps({"username": "dana", "capture": False}), encoding="utf-8"
                )
                env = {}
                if source == "a file":
                    self.bind()
                elif source == "a default":
                    self.plant_record()
                    self.recorded_level("write")
                else:
                    env["CLAUDE_PROJECT_DIR"] = COWORK_PROJECT_DIR
                for hook in ("ingest", "memory"):
                    result = self.fire(hook, **env)
                    self.assertEqual((result.stdout, result.stderr), ("", ""), hook)
                self.nothing_sent(f"{source}: a capture hook sent with capture off")

        with self.subTest(source="recall stays on"):
            self.reset()
            self.sign_in(repo_token=True)
            self.announce()
            self.serve(ORG_DEFAULT)
            (self.sem / "config.json").write_text(
                json.dumps({"username": "dana", "capture": False}), encoding="utf-8"
            )
            result = self.fire("session-start")
            lines = json.loads(result.stdout or "{}").get("systemMessage", "").split("\n")
            self.assertEqual(lines[:2], [fill(VARIANT_2, REPO), CAPTURE_OFF])
            self.fire("prompt")
            self.assertIn("recall", self.tool_names())


class GuardTests(RecordHooks):
    def test_a_sign_in_as_another_user_mid_session_silences_the_session(self):
        """H-103, a guard. A record written for `dana` stops being read once `config.json` names `lee`."""

        self.ready()
        self.announce_for("lee")
        (self.sem / "config.json").write_text(json.dumps({"username": "lee"}), encoding="utf-8")
        for hook in ("prompt", "ingest", "memory", "sweep"):
            self.fire(hook)
        self.nothing_sent("another account's record was read")

    def announce_for(self, user: str) -> None:
        path = self.sem / "announced.json"
        entries = json.loads(path.read_text(encoding="utf-8"))["announced"]
        entry = next(iter(entries.values()))
        entries[f"{user}@{self.host()}:{REPO}"] = entry
        path.write_text(json.dumps({"announced": entries}), encoding="utf-8")

    def test_the_next_session_start_under_the_new_user_takes_the_default_up(self):
        """A start under `lee` writes a record with `lee`'s account, and the next prompt recalls."""

        self.ready()
        self.announce_for("lee")
        (self.sem / "config.json").write_text(json.dumps({"username": "lee"}), encoding="utf-8")
        self.fire("session-start", source="compact")
        record = json.loads(self.record_path().read_text(encoding="utf-8"))
        self.assertEqual(record["account"], f"lee@{self.host()}")
        before = len(self.tool_calls())
        self.fire("prompt")
        self.assertIn("recall", [c["name"] for c in self.tool_calls()][before:], GATE_WAIT)

    def test_a_record_with_an_empty_username_is_honoured_while_the_name_stays_empty(self):
        self.ready()
        (self.sem / "config.json").write_text(json.dumps({"username": ""}), encoding="utf-8")
        self.plant_record(account=f"@{self.host()}")
        entry = {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": "write"}
        (self.sem / "announced.json").write_text(
            json.dumps({"announced": {f"@{self.host()}:{REPO}": entry}}), encoding="utf-8"
        )
        self.fire("prompt")
        self.assertIn("recall", self.tool_names(), GATE_WAIT)

    def test_a_changed_host_or_a_broken_config_makes_the_record_absent(self):
        """A record for another host, and a `config.json` that does not parse, send nothing and raise nothing."""

        with self.subTest(case="another host"):
            self.reset()
            self.ready()
            self.plant_record(account=f"dana@127.0.0.1:1")
            for hook in ("prompt", "ingest", "memory"):
                self.fire(hook)
            self.nothing_sent()
        with self.subTest(case="a config that does not parse"):
            self.reset()
            self.ready()
            (self.sem / "config.json").write_text("{not json", encoding="utf-8")
            for hook in ("prompt", "ingest", "memory", "sweep"):
                result = self.fire(hook)
                self.assertNotIn("Traceback", result.stderr)
            self.nothing_sent()


class FileRemovedTests(RecordHooks):
    def test_removing_the_file_mid_session_sends_nothing_until_the_next_session_start(self):
        """A `file` record answers no hook. A `compact` start moves prompts to the default alone."""

        self.sign_in(repo_token=True)
        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account("acme/checkout", self.origin), "slt_checkout"
        )
        self.announce()
        self.serve(ORG_DEFAULT)
        self.bind("acme/checkout")
        self.fire("session-start")
        record = json.loads(self.record_path().read_text(encoding="utf-8"))
        self.assertEqual((record["basis"], record["origin"]), ("file", "acme/checkout"))
        (self.project / ".semanticly").unlink()
        before = self.connections()
        for hook in ("prompt", "ingest", "memory"):
            self.fire(hook)
        self.assertEqual(self.connections(), before, "a hook sent with only a file record on disk")

        self.recorded_level("write")
        self.fire("session-start", source="compact")
        calls = len(self.tool_calls())
        self.fire("prompt")
        self.assertIn("recall", [c["name"] for c in self.tool_calls()][calls:], GATE_WAIT)
        self.fire("ingest")
        self.fire("memory")
        self.assertEqual(
            [c for c in self.posts() if c["repo"] == REPO],
            [],
            "a foreign session posted to the default",
        )


if __name__ == "__main__":
    unittest.main()

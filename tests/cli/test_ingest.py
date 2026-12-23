"""Tests for `semanticly ingest` over the MCP `ingest` tool.

Each command test runs `main` against `fakes.FakeMount`, which records every
`tools/call`, so the arguments asserted are the ones that crossed the wire.
The session's recorded level comes from a real `recall --session` call in the
same test, never from a hand-written session file. The slicer tests call
`slice_transcript` over a transcript file, which is its whole production path.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import unittest.mock
import urllib.parse
from pathlib import Path

import contract
import fakes
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET, McpTestCase
from test_resolve import (
    KEYCHAIN_REFUSED,
    MEMBER_DEFAULT,
    ORG_DEFAULT,
    PROVISION_PATH,
    ROWS,
    SCOPE_REFUSED,
    SCOPE_REFUSED_REMEMBER,
    SCOPE_SENTENCE,
    USERNAME,
    DefaultTestCase,
    ResolveRepoTestCase,
    bound_answer,
    mint_answer,
    rows_at,
)
from test_semanticly import CLI_PATH, REPO_ROOT, CliTestCase, cli, load_cli

REPO = "acme/support"
SESSION = "s1"
RECALL_BODY = {"lines": [], "text": "", "level": "write"}
FIXTURE = json.loads(
    (REPO_ROOT / "tests" / "testdata" / "ingest_slice.json").read_text(encoding="utf-8")
)
ACCEPTED = {
    "id": "ib_1",
    "repo": REPO,
    "branch": "agent/claude-code/ci",
    "accepted_through": "u3",
    "status": "queued",
    "note": "extraction is queued; whatever it keeps lands on agent/claude-code/ci",
}
CLI_NO_BRANCH = (
    "This connection has no branch for `acme/support`. Choose one at "
    "http://console.test/acme/support/-/connections, or run `semanticly init` "
    "in a terminal."
)


def row(uuid: str | None, kind: str, content) -> dict:
    """One Claude Code transcript record."""

    record = {
        "type": kind,
        "sessionId": "x",
        "cwd": "/Users/someone",
        "message": {"role": kind, "content": content},
    }
    if uuid is not None:
        record["uuid"] = uuid
    return record


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def wire(uuid: str, role: str, *texts: str) -> dict:
    return {"uuid": uuid, "role": role, "content": [text(t) for t in texts]}


def cursor_answer(cursor: str | None) -> dict:
    return fakes.tool_result("cursor", {"cursor": cursor})


def refusal(code: str, message: str) -> dict:
    return fakes.tool_result(message, {"error": {"code": code, "message": message}}, is_error=True)


class IngestTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.fake = self.mount(
            {
                "recall": fakes.tool_result("", {"lines": [], "text": "", "level": "write"}),
                "ingest": [cursor_answer(None), fakes.tool_result("Accepted.", ACCEPTED)],
            }
        )
        os.environ["SEMANTICLY_API_URL"] = self.fake.url
        os.environ["SEMANTICLY_TOKEN"] = "slt_test"
        self.transcript = self.home / "transcript.jsonl"

    def record_level(self, level: str) -> None:
        """A session-start recall that answers `level`, as the hook runs it."""

        self.fake.script["recall"] = fakes.tool_result(
            "", {"lines": [], "text": "", "level": level}
        )
        code, _, err = self.run_cli(["recall", "--repo", REPO, "--session", SESSION, "--standing"])
        self.assertEqual(code, 0, err)

    def answers(self, *entries: dict) -> None:
        """What the `ingest` calls answer, in order."""

        self.fake.script["ingest"] = list(entries)

    def write_transcript(self, *records: dict | str) -> None:
        lines = [r if isinstance(r, str) else json.dumps(r) for r in records]
        self.transcript.write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    def ingest(self, *flags: str):
        return self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
                *flags,
            ]
        )

    def ingest_calls(self) -> list[dict]:
        return [
            r["body"]["params"]["arguments"]
            for r in self.fake.requests
            if r["method"] == "POST"
            and r["body"].get("method") == "tools/call"
            and r["body"]["params"]["name"] == "ingest"
        ]

    def three_messages(self) -> None:
        self.write_transcript(
            row("u1", "user", "one"),
            row("u2", "assistant", [text("two")]),
            row("u3", "user", "three"),
        )


# --- the slicer ---------------------------------------------------------------


class SlicerTests(IngestTestCase):
    def slice_of(self, *records: dict | str, after: str | None = None) -> list[dict]:
        self.write_transcript(*records)
        return cli.slice_transcript(self.transcript, after)

    def test_the_slicer_matches_the_shared_fixtures_wire(self):
        """Drives `slice_transcript` over `ingest_slice.json`'s `transcript`."""

        self.assertEqual(self.slice_of(*FIXTURE["transcript"]), FIXTURE["wire"])

    def test_a_partial_last_line_stops_the_read(self):
        """Drives `slice_transcript`'s stop at the first line that does not parse."""

        whole = json.dumps(row("u2", "user", "two"))
        self.assertEqual(
            self.slice_of(row("u1", "user", "one"), whole[: len(whole) // 2]),
            [wire("u1", "user", "one")],
        )
        self.assertEqual(
            self.slice_of(row("u1", "user", "one"), "{not json", row("u3", "user", "three")),
            [wire("u1", "user", "one")],
        )

    def test_a_message_without_a_uuid_or_text_is_left_out(self):
        """Drives `wire_message`'s survival rule."""

        tool_use = {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}
        tool_result = {"type": "tool_result", "tool_use_id": "t1", "content": "secret"}
        got = self.slice_of(
            row(None, "user", "no uuid"),
            row("u1", "user", "   \n"),
            row("u2", "assistant", [tool_use]),
            row("u3", "user", [tool_result]),
            row("u4", "assistant", [text("  "), text("")]),
            row("u5", "system", "a system row"),
            {"type": "summary", "uuid": "u6", "summary": "a summary"},
            row("u7", "assistant", [text("kept"), tool_use, text("")]),
        )
        self.assertEqual(got, [wire("u7", "assistant", "kept", "")])

    def test_a_row_whose_uuid_go_refuses_is_dropped(self):
        """Drives `wire_message`'s uuid rule, Go's `UUIDRefused` (`ingest/slice.go`).

        An empty uuid, one over 64 code points, or one holding a C0 or C1
        control would fail the whole post, so the row is dropped and capture
        goes on.
        """

        widest = "a" * 64
        got = self.slice_of(
            row("", "user", "an empty uuid"),
            row("a" * 65, "user", "too wide"),
            row("u\x01x", "user", "a C0 control"),
            row("u\x7fx", "user", "DEL"),
            row("u\u0085x", "user", "a C1 control"),
            row(widest, "user", "kept"),
        )
        self.assertEqual(got, [wire(widest, "user", "kept")])

    def test_string_content_becomes_one_text_block(self):
        """Drives `wire_content`'s string arm, which keeps the text verbatim."""

        self.assertEqual(
            self.slice_of(row("u1", "user", "  hello\n")), [wire("u1", "user", "  hello\n")]
        )

    def test_only_messages_after_the_cursor_are_posted(self):
        """Drives `ingest_transcript` → `read_cursor` → `slice_transcript`'s cut."""

        self.record_level("write")
        self.three_messages()
        self.answers(cursor_answer("u1"), fakes.tool_result("Accepted.", ACCEPTED))
        code, _, err = self.ingest()
        self.assertEqual(code, 0, err)
        posted = self.ingest_calls()[1]
        self.assertEqual(
            posted["slice"], [wire("u2", "assistant", "two"), wire("u3", "user", "three")]
        )
        self.assertEqual(posted["after"], "u1")

    def test_a_cursor_not_in_the_file_posts_everything_and_says_so(self):
        """Drives `cut_after`'s miss, which posts the whole slice."""

        self.record_level("write")
        self.three_messages()
        self.answers(cursor_answer("gone"), fakes.tool_result("Accepted.", ACCEPTED))
        code, _, err = self.ingest()
        self.assertEqual(code, 0, err)
        self.assertEqual([m["uuid"] for m in self.ingest_calls()[1]["slice"]], ["u1", "u2", "u3"])
        self.assertIn("`gone`", err)
        self.assertIn("posts the whole transcript", err)

    def test_a_cursor_on_a_dropped_row_sends_only_the_kept_rows_after_it(self):
        """Drives `ingest_transcript` → `transcript_tail` → `cut_after` over all rows.

        Each dropped row lies between the typed rows, so a cut taken among the
        kept rows alone would miss the cursor and post `u1` again.
        """

        meta = {**row("m1", "user", "meta text"), "isMeta": True}
        sidechain = {**row("s1", "assistant", [text("sidechain text")]), "isSidechain": True}
        stdout = row("c1", "user", "<local-command-stdout>ls</local-command-stdout>")
        self.record_level("write")
        self.write_transcript(
            row("u1", "user", "one"), meta, sidechain, stdout, row("u2", "user", "two")
        )
        miss = "is not in this transcript"
        for cursor in ("m1", "s1", "c1"):
            with self.subTest(cursor=cursor):
                self.fake.requests.clear()
                self.answers(cursor_answer(cursor), fakes.tool_result("Accepted.", ACCEPTED))
                code, _, err = self.ingest()
                self.assertEqual(code, 0, err)
                posted = self.ingest_calls()[1]
                self.assertEqual(posted["slice"], [wire("u2", "user", "two")])
                self.assertEqual(posted["after"], cursor)
                self.assertNotIn(miss, err)
        with self.subTest(cursor="absent"):
            self.fake.requests.clear()
            self.answers(cursor_answer("gone"), fakes.tool_result("Accepted.", ACCEPTED))
            code, _, err = self.ingest()
            self.assertEqual(code, 0, err)
            self.assertEqual(
                self.ingest_calls()[1]["slice"],
                [wire("u1", "user", "one"), wire("u2", "user", "two")],
            )
            self.assertEqual(err.count(miss), 1)


# --- the command --------------------------------------------------------------


class IngestCommandTests(IngestTestCase):
    def test_ingest_reads_the_cursor_before_it_posts(self):
        """Drives `cmd_ingest` → `ingest_transcript`: a cursor read, then one post."""

        self.record_level("write")
        self.three_messages()
        code, out, err = self.ingest()
        self.assertEqual(code, 0, err)
        read, post = self.ingest_calls()
        self.assertEqual(
            read, {"repo": REPO, "session_ref": SESSION, "source_surface": "claude-code"}
        )
        self.assertEqual(
            post,
            {
                "repo": REPO,
                "session_ref": SESSION,
                "kind": "session",
                "source_surface": "claude-code",
                "slice": [
                    wire("u1", "user", "one"),
                    wire("u2", "assistant", "two"),
                    wire("u3", "user", "three"),
                ],
            },
        )
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")

    def test_nothing_new_posts_nothing_and_prints_the_cursor(self):
        """Drives `ingest_transcript`'s empty cut, which renders the cursor."""

        self.record_level("write")
        self.three_messages()
        self.answers(cursor_answer("u3"))
        code, out, err = self.ingest()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.ingest_calls()), 1)
        self.assertEqual(out, "nothing new after u3\n")

    def test_no_level_or_read_level_sends_nothing(self):
        """Drives `capture_allowed` ahead of any touch of the transcript.

        The transcript is absent, so a gate placed after the stat or the open
        would fail with exit 2 instead of returning 0.
        """

        code, out, err = self.ingest()
        self.assertEqual((code, out), (0, ""))
        self.assertIn("is not captured", err)
        self.assertEqual(self.fake.requests, [])

        self.record_level("read")
        self.fake.requests.clear()
        code, out, err = self.ingest()
        self.assertEqual((code, out), (0, ""))
        self.assertIn("`read`", err)
        self.assertEqual(self.fake.requests, [])

    def test_a_missing_transcript_fails_before_the_cursor_read(self):
        """Drives `transcript_tail`'s stat, which runs before `read_cursor`."""

        self.record_level("write")
        code, out, err = self.ingest()
        self.assertEqual((code, out), (2, ""))
        self.assertIn(str(self.transcript), err)
        self.assertEqual(self.ingest_calls(), [])

    def test_a_level_recorded_for_another_repo_sends_nothing(self):
        """Drives `capture_allowed`'s repo match."""

        self.fake.script["recall"] = fakes.tool_result(
            "", {"lines": [], "text": "", "level": "write"}
        )
        self.run_cli(["recall", "--repo", "acme/other", "--session", SESSION, "--standing"])
        self.three_messages()
        self.fake.requests.clear()
        code, _, err = self.ingest()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ingest_calls(), [])

    def test_a_no_branch_refusal_prints_the_cli_sentence_and_posts_nothing(self):
        """Drives `read_cursor` → `mcp_call`'s `isError` arm through `main`."""

        self.record_level("write")
        self.three_messages()
        self.answers(refusal("no_branch", CLI_NO_BRANCH))
        code, out, err = self.ingest()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"no_branch — {CLI_NO_BRANCH}", err)
        self.assertEqual(len(self.ingest_calls()), 1)
        self.assertNotIn("slice", self.ingest_calls()[0])

    def test_a_refused_replay_prints_its_refused_reason(self):
        """Drives `print_ingest_answer`'s refused arm."""

        self.record_level("write")
        self.three_messages()
        note = "this slice was already accepted; nothing was queued a second time"
        self.answers(
            cursor_answer(None),
            fakes.tool_result(
                "Refused.",
                {
                    "id": "ib_1",
                    "status": "refused",
                    "refused_reason": "stranded",
                    "note": note,
                    "cursor": None,
                    "branch": "agent/claude-code/ci",
                },
            ),
        )
        code, out, err = self.ingest()
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"refused: stranded\n{note}\n")

    def test_an_unknown_status_prints_the_status_its_batch_and_the_note(self):
        """Drives `print_ingest_answer`'s arm for a status it does not name."""

        self.record_level("write")
        self.three_messages()
        self.answers(
            cursor_answer(None),
            fakes.tool_result(
                "Replayed.", {"id": "ib_9", "status": "failed", "note": "extraction failed"}
            ),
        )
        code, out, err = self.ingest()
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "failed: batch ib_9\nextraction failed\n")

    def test_the_json_flag_prints_the_body_verbatim(self):
        """Drives `print_ingest_answer`'s `--json` arm."""

        self.record_level("write")
        self.three_messages()
        code, out, err = self.ingest("--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), ACCEPTED)

    def test_slice_too_large_is_reported_not_hidden(self):
        """Drives the post's `isError` arm through `main`."""

        self.record_level("write")
        self.three_messages()
        message = "The slice is over 524288 bytes. Post a shorter one."
        self.answers(cursor_answer(None), refusal("slice_too_large", message))
        code, out, err = self.ingest()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"slice_too_large — {message}", err)

    def test_ingest_sends_no_external_id(self):
        """Drives every `ingest` call's arguments."""

        self.record_level("write")
        self.three_messages()
        self.ingest()
        for arguments in self.ingest_calls():
            self.assertNotIn("external_id", arguments)

    def test_the_surface_flag_reaches_source_surface_and_client_name(self):
        """Drives `add_surface_flag` → `ingest_transcript` → `McpClient.open`."""

        self.record_level("write")
        self.three_messages()
        self.fake.requests.clear()
        self.ingest("--surface", "cowork")
        for arguments in self.ingest_calls():
            self.assertEqual(arguments["source_surface"], "cowork")
        names = {
            r["body"]["params"]["clientInfo"]["name"]
            for r in self.fake.requests
            if r["method"] == "POST" and r["body"].get("method") == "initialize"
        }
        self.assertEqual(names, {"cowork"})


class IngestFileTests(IngestTestCase):
    def test_file_posts_the_prepared_slice_without_a_gate_or_a_cursor_read(self):
        """Drives `cmd_ingest` → `ingest_file`."""

        prepared = self.home / "slice.json"
        prepared.write_text(json.dumps(FIXTURE["wire"]), encoding="utf-8")
        self.answers(fakes.tool_result("Accepted.", ACCEPTED))
        code, out, err = self.run_cli(
            ["ingest", "--repo", REPO, "--session-id", SESSION, "--file", str(prepared)]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.ingest_calls(),
            [
                {
                    "repo": REPO,
                    "session_ref": SESSION,
                    "kind": "session",
                    "source_surface": "claude-code",
                    "slice": FIXTURE["wire"],
                }
            ],
        )
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")

    def test_an_unreadable_file_fails_with_a_message_and_sends_nothing(self):
        """Drives `ingest_file`'s read refusal."""

        for name, content in (("missing.json", None), ("bad.json", "{not json")):
            with self.subTest(name=name):
                path = self.home / name
                if content is not None:
                    path.write_text(content, encoding="utf-8")
                code, _, err = self.run_cli(
                    ["ingest", "--repo", REPO, "--session-id", SESSION, "--file", str(path)]
                )
                self.assertEqual(code, 2)
                self.assertIn(str(Path(path)), err)
                self.assertEqual(self.fake.requests, [])


class IngestSweepTests(IngestTestCase):
    def setUp(self):
        super().setUp()
        self.sweep_dir = self.home / "transcripts"
        self.sweep_dir.mkdir()

    def session_file(self, session: str, *records: dict) -> Path:
        path = self.sweep_dir / f"{session}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        return path

    def sweep(self, *flags: str):
        return self.run_cli(["ingest", "--repo", REPO, "--sweep", str(self.sweep_dir), *flags])

    def test_the_sweep_posts_each_sessions_tail(self):
        """Drives `cmd_ingest` → `ingest_sweep` → `transcript_tail` per file.

        No session level is recorded, so the posts prove the sweep gates on the
        cursor read alone.
        """

        self.session_file("sa", row("a1", "user", "one"), row("a2", "assistant", "two"))
        self.session_file("sb", row("b1", "user", "three"), row("b2", "user", "four"))
        (self.sweep_dir / "notes.txt").write_text("not a transcript", encoding="utf-8")
        self.answers(
            cursor_answer(None),
            fakes.tool_result("Accepted.", ACCEPTED),
            cursor_answer("b1"),
            fakes.tool_result("Accepted.", ACCEPTED),
        )
        code, out, err = self.sweep()
        self.assertEqual(code, 0, err)
        surface = {"source_surface": "claude-code"}
        self.assertEqual(
            self.ingest_calls(),
            [
                {"repo": REPO, "session_ref": "sa", **surface},
                {
                    "repo": REPO,
                    "session_ref": "sa",
                    "kind": "session",
                    **surface,
                    "slice": [wire("a1", "user", "one"), wire("a2", "assistant", "two")],
                },
                {"repo": REPO, "session_ref": "sb", **surface},
                {
                    "repo": REPO,
                    "session_ref": "sb",
                    "kind": "session",
                    **surface,
                    "slice": [wire("b2", "user", "four")],
                    "after": "b1",
                },
            ],
        )
        accepted = "accepted through u3 (batch ib_1)"
        self.assertEqual(out, f"session sa\n{accepted}\nsession sb\n{accepted}\n")

    def test_the_sweep_stops_on_a_403_cursor_read_without_opening_a_transcript(self):
        """Drives `ingest_sweep`'s order, the cursor read before any open.

        Both transcripts are unreadable, so an open ahead of the read would end
        the run with exit 2 and no read at all.
        """

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads a mode-000 file")
        for name in ("sa", "sb"):
            path = self.session_file(name, row("a1", "user", "one"))
            path.chmod(0)
            self.addCleanup(path.chmod, 0o600)
        message = "You hold read on acme/support. Capture needs write."
        self.answers(refusal("insufficient_level", message))
        code, out, err = self.sweep()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"insufficient_level — {message}", err)
        self.assertEqual(
            self.ingest_calls(),
            [{"repo": REPO, "session_ref": "sa", "source_surface": "claude-code"}],
        )

    def test_a_reader_under_a_file_sweeps_nothing(self):
        """Release step 1. Drives `ingest_sweep`'s hold on the level the last recall stored.

        The hook passes `--repo` from the `.semanticly` file and no
        `--under-default`, so the sweep sends no cursor read and mints nothing.
        """

        (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")
        self.session_file("sa", row("a1", "user", "one"))
        self.record_level("read")
        before = len(self.fake.requests)
        code, out, err = self.sweep()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""), err)
        self.assertEqual(
            err, f"semanticly: You read `{REPO}` and do not write there, so nothing was sent.\n"
        )
        self.assertEqual(self.fake.requests[before:], [])

    def test_a_writer_recorded_after_a_reader_sweeps_again(self):
        """Release step 1. Drives the stored level's replacement by the next recall."""

        (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")
        self.session_file("sa", row("a1", "user", "one"))
        self.record_level("read")
        self.record_level("write")
        self.answers(cursor_answer(None), fakes.tool_result("Accepted.", ACCEPTED))
        code, _, err = self.sweep()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.ingest_calls()), 2)

    def test_a_per_file_refusal_skips_that_session_and_the_sweep_goes_on(self):
        """Drives `ingest_sweep`'s skip arm for a refusal `sweep_stops_on` rejects."""

        self.session_file("sa", row("a1", "user", "one"))
        self.session_file("sb", row("b1", "user", "two"))
        message = "The slice is over 524288 bytes. Post a shorter one."
        self.answers(
            cursor_answer(None),
            refusal("slice_too_large", message),
            cursor_answer(None),
            fakes.tool_result("Accepted.", ACCEPTED),
        )
        code, out, err = self.sweep()
        self.assertEqual(code, 1, err)
        self.assertIn(f"session `sa` was skipped — slice_too_large — {message}", err)
        self.assertEqual(out, "session sb\naccepted through u3 (batch ib_1)\n")
        self.assertEqual([c["session_ref"] for c in self.ingest_calls()], ["sa", "sa", "sb", "sb"])

    def test_an_unreadable_transcript_skips_that_session_and_the_sweep_goes_on(self):
        """Drives `ingest_sweep`'s skip arm for a `TranscriptError` from `read_wire`."""

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads a mode-000 file")
        unreadable = self.session_file("sa", row("a1", "user", "one"))
        unreadable.chmod(0)
        self.addCleanup(unreadable.chmod, 0o600)
        self.session_file("sb", row("b1", "user", "two"))
        self.answers(
            cursor_answer(None), cursor_answer(None), fakes.tool_result("Accepted.", ACCEPTED)
        )
        code, out, err = self.sweep()
        self.assertEqual(code, 1, err)
        self.assertIn(f"session `sa` was skipped — Could not read {unreadable}", err)
        self.assertEqual(out, "session sb\naccepted through u3 (batch ib_1)\n")

    def test_ingest_disabled_stops_the_sweep_before_the_next_session(self):
        """Drives `sweep_stops_on`'s code arm, which re-raises out of the loop."""

        self.session_file("sa", row("a1", "user", "one"))
        self.session_file("sb", row("b1", "user", "two"))
        message = "Capture is switched off for acme/support."
        self.answers(refusal("ingest_disabled", message))
        code, out, err = self.sweep()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"ingest_disabled — {message}", err)
        self.assertNotIn("skipped", err)
        self.assertEqual([c["session_ref"] for c in self.ingest_calls()], ["sa"])

    def test_a_sweep_stops_on_token_expired_with_no_status(self):
        """C-261. Drives `sweep_stops_on`'s code arm for a `token_expired` tool error.

        The refusal arrives as an `isError` result on a 200, so it has no
        status. `SEMANTICLY_TOKEN` is set, so no expiry arm answers it first.
        """

        self.session_file("sa", row("a1", "user", "one"))
        self.session_file("sb", row("b1", "user", "two"))
        message = "The token has expired."
        self.answers(refusal(contract.TOKEN_EXPIRED, message))
        code, out, err = self.sweep()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"{contract.TOKEN_EXPIRED} — {message}", err)
        self.assertNotIn("skipped", err)
        self.assertEqual([c["session_ref"] for c in self.ingest_calls()], ["sa"])

    def test_a_sweep_stops_on_writer_branch_unavailable_with_no_status(self):
        """C-340 (Task 24). Drives `sweep_stops_on`'s code arm at the cursor read and at the post.

        The refusal arrives as an `isError` result, with no status, so only the
        code can end the sweep. No later transcript is posted.
        """

        message = "The writer's branch is not available."
        cases = {
            "cursor read": [refusal("writer_branch_unavailable", message)],
            "post": [cursor_answer(None), refusal("writer_branch_unavailable", message)],
        }
        for where, entries in cases.items():
            with self.subTest(where=where):
                self.session_file("sa", row("a1", "user", "one"))
                self.session_file("sb", row("b1", "user", "two"))
                before = len(self.ingest_calls())
                self.answers(*entries)
                code, out, err = self.sweep()
                self.assertEqual((code, out), (1, ""))
                self.assertIn(f"writer_branch_unavailable — {message}", err)
                self.assertNotIn("skipped", err)
                self.assertEqual(
                    [c["session_ref"] for c in self.ingest_calls()[before:]], ["sa"] * len(entries)
                )

    def test_the_json_flag_prints_one_object_per_line(self):
        """Drives `print_sweep_answer`'s JSON Lines arm."""

        self.session_file("sa", row("a1", "user", "one"))
        self.session_file("sb", row("b1", "user", "two"))
        self.answers(
            cursor_answer(None), fakes.tool_result("Accepted.", ACCEPTED), cursor_answer("b1")
        )
        code, out, err = self.sweep("--json")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertEqual(
            [json.loads(line) for line in lines],
            [
                {"session": "sa", "answer": ACCEPTED},
                {"session": "sb", "answer": {"cursor": "b1"}},
            ],
        )

    def test_a_directory_with_no_transcripts_posts_nothing(self):
        """Drives `ingest_sweep`'s empty listing."""

        (self.sweep_dir / "notes.txt").write_text("not a transcript", encoding="utf-8")
        code, out, err = self.sweep()
        self.assertEqual((code, out), (0, ""), err)
        self.assertEqual(self.fake.requests, [])

    def test_a_missing_directory_fails_and_sends_nothing(self):
        """Drives `ingest_sweep`'s directory check."""

        self.sweep_dir.rmdir()
        code, _, err = self.sweep()
        self.assertEqual(code, 2)
        self.assertIn(str(self.sweep_dir), err)
        self.assertEqual(self.fake.requests, [])


class IngestDocumentTests(IngestTestCase):
    def test_a_document_posts_the_whole_file_and_prints_confirm_url(self):
        """Drives `cmd_ingest` → `ingest_document` → `print_ingest_answer`.

        No session level is recorded, because a person's explicit post is not
        gated. The status is `queued`, so the confirm arm must win over the
        accepted one.
        """

        document = self.home / "runbook.md"
        content = "# Runbook\n\nRefunds take 30 days.\n"
        document.write_text(content, encoding="utf-8")
        url = "http://console.test/acme/support/-/import/imp_1"
        note = "nothing is written until a person confirms the preview at confirm_url"
        self.answers(
            fakes.tool_result(
                "Confirm.",
                {
                    "import": "imp_1",
                    "repo": "support",
                    "branch": "agent/claude-code/ci",
                    "status": "queued",
                    "confirm_url": url,
                    "note": note,
                },
            )
        )
        code, out, err = self.run_cli(
            ["ingest", "--repo", REPO, "--kind", "document", "--file", str(document)]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.ingest_calls(),
            [{"repo": REPO, "kind": "document", "slice": content, "source_surface": "claude-code"}],
        )
        self.assertEqual(out, f"confirm at {url} (import imp_1)\n{note}\n")

    def test_an_unreadable_document_fails_and_sends_nothing(self):
        """Drives `read_document`'s refusal."""

        path = self.home / "missing.md"
        code, _, err = self.run_cli(
            ["ingest", "--repo", REPO, "--kind", "document", "--file", str(path)]
        )
        self.assertEqual(code, 2)
        self.assertIn(str(path), err)
        self.assertEqual(self.fake.requests, [])


class IngestMemoryTests(IngestTestCase):
    """Production path: `cmd_ingest` → `ingest_memory` → `memory_entries`."""

    PROJECT_ENTRY = "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n"

    def setUp(self):
        super().setUp()
        self.memory = self.home / "projects" / "-Users-someone-app" / "memory"
        self.memory.mkdir(parents=True)
        self.answers(fakes.tool_result("Accepted.", ACCEPTED))

    def ingest_memory(self, *flags: str):
        return self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--memory-dir",
                str(self.memory),
                *flags,
            ]
        )

    def test_memory_posts_one_slice_under_the_projects_session_ref(self):
        self.record_level("write")
        self.fake.requests.clear()
        (self.memory / "release.md").write_text(self.PROJECT_ENTRY, encoding="utf-8")
        code, out, err = self.ingest_memory()
        self.assertEqual(code, 0, err)
        (call,) = self.ingest_calls()
        digest = hashlib.sha256(b"-Users-someone-app").hexdigest()[:32]
        self.assertEqual(call["session_ref"], f"claude-code-memory:{digest}")
        self.assertNotIn("someone", json.dumps(call), "the local path left the machine")
        self.assertEqual(call["source_surface"], "claude-code-memory")
        self.assertEqual(call["kind"], "session")
        self.assertEqual(
            call["slice"][0]["content"][0]["text"], "type: project\n" + self.PROJECT_ENTRY.strip()
        )
        names = {
            r["body"]["params"]["clientInfo"]["name"]
            for r in self.fake.requests
            if r["method"] == "POST" and r["body"].get("method") == "initialize"
        }
        self.assertEqual(names, {"claude-code-memory"})
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")

    def test_memory_below_write_reads_no_file_and_sends_nothing(self):
        """The gate runs first, so a missing directory is never reached."""

        self.record_level("read")
        self.fake.requests.clear()
        self.memory.rmdir()
        code, out, err = self.ingest_memory()
        self.assertEqual((code, out), (0, ""))
        self.assertIn("the project's memory is not captured", err)
        self.assertEqual(self.fake.requests, [])

    def test_a_missing_memory_directory_posts_nothing(self):
        self.record_level("write")
        self.fake.requests.clear()
        self.memory.rmdir()
        code, out, err = self.ingest_memory()
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertEqual(self.fake.requests, [])


PENDING = (
    "This connection's branch in `acme/support` is still being created, so nothing "
    "was written. Send the same call again after `retry_after_seconds`."
)


def pending() -> dict:
    """A `branch_pending` refusal, the interval beside `error`."""

    return fakes.refusal("branch_pending", PENDING, beside={"retry_after_seconds": 5})


class BranchPendingTests(IngestTestCase):
    """A refusal that holds the cursor. `ingest` relays it at once and never waits."""

    RELAYED = f"semanticly: branch_pending — {PENDING}\n"

    def test_branch_pending_on_the_post_is_relayed_at_once(self):
        """Drives `transcript_tail`'s post meeting `branch_pending`."""

        self.record_level("write")
        self.three_messages()
        self.answers(cursor_answer(None), pending())
        started = time.monotonic()
        code, out, err = self.ingest()
        self.assertEqual((code, out, err), (1, "", self.RELAYED))
        self.assertLess(time.monotonic() - started, 2.0, "the CLI waited")
        read, post = self.ingest_calls()
        self.assertNotIn("slice", read)
        self.assertIn("slice", post)

    def test_the_next_run_reads_the_same_cursor_and_posts_the_same_slice(self):
        """Drives two runs against a mount that keeps the cursor, as the server does."""

        self.record_level("write")
        server = {"cursor": None, "posts": [], "refuse": True}

        def ingest(arguments):
            if "slice" not in arguments:
                return cursor_answer(server["cursor"])
            server["posts"].append(arguments)
            if server["refuse"]:
                server["refuse"] = False
                return pending()
            server["cursor"] = arguments["slice"][-1]["uuid"]
            return fakes.tool_result("Accepted.", ACCEPTED)

        self.fake.script["ingest"] = ingest
        self.write_transcript(row("u1", "user", "one"), row("u2", "assistant", [text("two")]))
        code, _, err = self.ingest()
        self.assertEqual((code, err), (1, self.RELAYED))

        self.write_transcript(
            row("u1", "user", "one"),
            row("u2", "assistant", [text("two")]),
            row("u3", "user", "three"),
        )
        code, _, err = self.ingest()
        self.assertEqual(code, 0, err)
        refused, accepted = server["posts"]
        self.assertEqual(accepted["slice"], [*refused["slice"], wire("u3", "user", "three")])
        for post in (refused, accepted):
            self.assertNotIn("after", post, "no cursor moved while the post was refused")

    def test_a_memory_post_refused_branch_pending_is_relayed(self):
        """Drives `ingest_memory`'s post meeting `branch_pending`."""

        self.record_level("write")
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(
            "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n", encoding="utf-8"
        )
        self.answers(pending())
        code, out, err = self.run_cli(
            ["ingest", "--repo", REPO, "--session-id", SESSION, "--memory-dir", str(memory)]
        )
        self.assertEqual((code, out, err), (1, "", self.RELAYED))
        self.assertEqual(len(self.ingest_calls()), 1)

    def test_branch_pending_stops_the_sweep_at_the_first_session(self):
        """Drives `sweep_stops_on`, which stops a sweep on a refusal that holds for every file."""

        sweep = self.home / "transcripts"
        sweep.mkdir()
        for session in ("sa", "sb"):
            (sweep / f"{session}.jsonl").write_text(
                json.dumps(row(f"{session}1", "user", "one")) + "\n", encoding="utf-8"
            )
        self.answers(pending())
        code, out, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
        self.assertEqual((code, out, err), (1, "", self.RELAYED))
        self.assertEqual([c["session_ref"] for c in self.ingest_calls()], ["sa"])


class IngestUsageTests(IngestTestCase):
    def test_flags_an_arm_does_not_take_are_refused(self):
        """Drives `checked_ingest_flags`."""

        prepared = str(self.home / "slice.json")
        cases = {
            "memory without a session": ["--memory-dir", str(self.home)],
            "memory with a surface": [
                "--memory-dir",
                str(self.home),
                "--session-id",
                SESSION,
                "--surface",
                "cowork",
            ],
            "a document from a transcript": [
                "--kind",
                "document",
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ],
            "a sweep with a session": ["--sweep", str(self.home), "--session-id", SESSION],
            "a document with a session": [
                "--kind",
                "document",
                "--file",
                prepared,
                "--session-id",
                SESSION,
            ],
            "a transcript without a session": ["--transcript", str(self.transcript)],
            "a slice without a session": ["--file", prepared],
        }
        for name, flags in cases.items():
            with self.subTest(name):
                code, _, err = self.run_cli(["ingest", "--repo", REPO, *flags])
                self.assertEqual(code, 2, err)
                self.assertIn("semanticly:", err)
                self.assertEqual(self.fake.requests, [])


# --- the sweep under a default -------------------------------------------

OTHER = "acme/other"
ROW_26 = "semanticly: the session record changed during the sweep, so the sweep stopped.\n"
MAIN = "main-session"


class SweepUnderDefaultTests(ResolveRepoTestCase):
    """`ingest --sweep` passes over a transcript that belongs to another repository.

    The sweep's repository comes from a default, either because the hook says
    so (`--under-default` with `--session-id`) or because a hand-run sweep named
    none and resolved the default at step 3. The fake answers each cursor read
    with no cursor and each post with `Accepted.`, so a session that was not
    passed over shows one read and one post.
    """

    def setUp(self):
        super().setUp()
        self.sweep_dir = self.home / "transcripts"
        self.sweep_dir.mkdir()

    def serve(self, on_post=None) -> fakes.FakeMount:
        def ingest(arguments):
            if "slice" not in arguments:
                return cursor_answer(None)
            if on_post:
                on_post(arguments["session_ref"])
            return fakes.tool_result("Accepted.", ACCEPTED)

        mount = self.start_mount({"ingest": ingest})
        self.announce(mount)
        return mount

    def transcript(self, session: str, directory: Path | None = None) -> None:
        path = (directory or self.sweep_dir) / f"{session}.jsonl"
        path.write_text(json.dumps(row(f"{session}-1", "user", "one")) + "\n", encoding="utf-8")

    def injected(self, session: str, repo: str) -> None:
        path = self.record_path(session, "injected.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"repo": repo, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def swept(self, mount: fakes.FakeMount) -> dict[str, list[str]]:
        """Per session, what the mount received: `read` for a cursor read and `post` for a slice."""

        seen: dict[str, list[str]] = {}
        for call in self.tool_calls(mount):
            if call["name"] == "ingest":
                arguments = call["arguments"]
                seen.setdefault(arguments["session_ref"], []).append(
                    "post" if "slice" in arguments else "read"
                )
        return seen

    def run_ingest(self, argv: list[str]) -> tuple[object, str, str]:
        """`main`, with a usage error read as its exit code and not raised."""

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv)
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def flagged(self, directory: Path | None = None) -> tuple[int, str, str]:
        """The sweep as the hook runs it, with the session's own fresh default record."""

        self.plant(MAIN)
        return self.run_ingest(
            [
                "ingest",
                "--repo",
                REPO,
                "--under-default",
                "--session-id",
                MAIN,
                "--sweep",
                str(directory or self.sweep_dir),
            ]
        )

    def hand_run(self, directory: Path | None = None) -> tuple[int, str, str]:
        return self.run_cli(["ingest", "--sweep", str(directory or self.sweep_dir)])

    def test_a_sweep_under_a_default_passes_over_transcripts_that_belong_elsewhere(self):
        """Drives `ingest_sweep` over a foreign record, a foreign injected file and a bare file."""

        for mode, run in (("the flag", self.flagged), ("a hand run", self.hand_run)):
            with self.subTest(run=mode):
                mount = self.serve()
                tag = mode.replace(" ", "-")
                names = {key: f"{tag}-{key}" for key in ("record", "injected", "own", "bare")}
                for name in names.values():
                    self.transcript(name)
                self.plant(names["record"], origin=OTHER)
                self.injected(names["injected"], OTHER)
                self.plant(names["own"], origin=REPO)
                code, out, err = run()
                self.assertEqual(code, 0, err)
                got = self.swept(mount)
                self.assertEqual(got.get(names["own"]), ["read", "post"])
                for key in ("record", "injected", "bare"):
                    self.assertNotIn(names[key], got, f"{key} was not passed over")

                clean = self.home / f"clean-{tag}"
                clean.mkdir()
                mount.requests.clear()
                for key in ("bare", "own"):
                    self.transcript(f"{tag}-clean-{key}", clean)
                self.plant(f"{tag}-clean-own", origin=REPO)
                code, _, err = run(clean)
                self.assertEqual(code, 0, err)
                got = self.swept(mount)
                self.assertEqual(
                    sorted(got),
                    [f"{tag}-clean-bare", f"{tag}-clean-own"],
                    "with nothing foreign in the directory, a bare one uploads",
                )

        for mode, run in (("the flag", self.flagged), ("a hand run", self.hand_run)):
            with self.subTest(run=mode, record="one that does not parse"):
                mount = self.serve()
                tag = mode.replace(" ", "-") + "-broken"
                directory = self.home / tag
                directory.mkdir()
                for key in ("broken", "bare", "own"):
                    self.transcript(f"{tag}-{key}", directory)
                self.record_path(f"{tag}-broken").parent.mkdir(parents=True, exist_ok=True)
                self.record_path(f"{tag}-broken").write_text("{not json", encoding="utf-8")
                self.plant(f"{tag}-own", origin=REPO)
                code, _, err = run(directory)
                self.assertEqual(code, 0, err)
                self.assertEqual(
                    sorted(self.swept(mount)),
                    [f"{tag}-own"],
                    "a record that does not parse is foreign, and rule 3 follows",
                )

        with self.subTest(run="a repository named by --repo"):
            mount = self.serve()
            for key in ("record", "injected"):
                self.transcript(f"named-{key}")
            self.plant("named-record", origin=OTHER)
            self.injected("named-injected", OTHER)
            code, _, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(self.sweep_dir)])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                sorted(self.swept(mount)),
                sorted(p.stem for p in self.sweep_dir.glob("*.jsonl")),
                "a named repository applies no rule, as today",
            )

        with self.subTest(run="a .semanticly file"):
            mount = self.serve()
            (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")
            code, _, err = self.hand_run()
            self.assertEqual(code, 0, err)
            self.assertEqual(
                sorted(self.swept(mount)), sorted(p.stem for p in self.sweep_dir.glob("*.jsonl"))
            )

    def test_the_folder_rule_row_by_row(self):
        """Drives `ingest_sweep` over §5.24's four rows, two ages, and each run twice."""

        day = 86400
        # (name, record, injected, what else the directory holds, expected)
        rows = (
            ("rule 1", {"origin": OTHER}, None, (), "passed"),
            ("rule 1, record 8 days old", {"origin": OTHER, "age": 8 * day}, None, (), "passed"),
            ("rule 1, record 31 days old", {"origin": OTHER, "age": 31 * day}, None, (), "passed"),
            ("rule 2, no record", None, OTHER, (), "passed"),
            (
                "rule 2, record names none",
                {"origin": None, "basis": "none", "level": None, "repo": None, "provision": None},
                OTHER,
                (),
                "passed",
            ),
            ("rule 3, beside a rule 1 transcript", None, None, ("rule1",), "passed"),
            ("rule 3, beside a rule 2 transcript", None, None, ("rule2",), "passed"),
            ("rule 3, nothing foreign", None, None, (), "uploaded"),
            ("rule 4, record", {"origin": REPO}, None, (), "uploaded"),
            ("rule 4, record 8 days old", {"origin": REPO, "age": 8 * day}, None, (), "uploaded"),
            (
                "rule 4, injected file",
                {"origin": None, "basis": "none", "level": None, "repo": None, "provision": None},
                REPO,
                (),
                "uploaded",
            ),
            ("rule 4, injected file and no record", None, REPO, (), "uploaded"),
        )
        for mode, run in (("the flag", self.flagged), ("a hand run", self.hand_run)):
            for n, (name, record, injected, extras, expected) in enumerate(rows):
                with self.subTest(row=name, run=mode):
                    mount = self.serve()
                    directory = self.home / f"row-{mode.replace(' ', '-')}-{n}"
                    directory.mkdir()
                    subject = f"subject-{mode.replace(' ', '-')}-{n}"
                    self.transcript(subject, directory)
                    if record is not None:
                        fields = dict(record)
                        age = fields.pop("age", 0)
                        self.plant(subject, age=age, **fields)
                    if injected:
                        self.injected(subject, injected)
                    for extra in extras:
                        other = f"{subject}-{extra}"
                        self.transcript(other, directory)
                        if extra == "rule1":
                            self.plant(other, origin=OTHER)
                        else:
                            self.injected(other, OTHER)
                    code, _, err = run(directory)
                    self.assertEqual(code, 0, err)
                    got = self.swept(mount)
                    if expected == "passed":
                        self.assertNotIn(subject, got)
                    else:
                        self.assertEqual(got.get(subject), ["read", "post"])

    def test_the_sweep_re_reads_the_record_before_each_upload(self):
        """Drives `ingest_sweep --under-default --session-id` with the record changed mid-sweep."""

        changes = {
            "the record deleted": lambda: self.record_path(MAIN).unlink(),
            "a none record": lambda: self.plant(
                MAIN,
                basis="none",
                level=None,
                repo=None,
                origin=None,
                provision=None,
                reason="no_default",
            ),
            "a default record for another repository": lambda: self.plant(
                MAIN, repo=OTHER, origin=OTHER
            ),
            "a pending record": lambda: self.plant(MAIN, provision="pending"),
            "a failed record": lambda: self.plant(MAIN, provision="failed"),
            "a no_token record": lambda: self.plant(MAIN, provision="no_token"),
            "an unannounced record": lambda: self.plant(MAIN, provision="unannounced"),
            "a read level": lambda: self.plant(MAIN, level="read"),
            "a file basis": lambda: self.plant(MAIN, basis="file", level=None, provision=None),
            "a file record for another repository": lambda: self.plant(
                MAIN, basis="file", level=None, provision=None, repo=OTHER, origin=OTHER
            ),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                directory = self.home / ("re-read-" + name.replace(" ", "-"))
                directory.mkdir()
                for session in ("sa", "sb"):
                    self.transcript(session, directory)

                def on_post(session):
                    if session == "sa":
                        change()

                mount = self.serve(on_post)
                code, out, err = self.flagged(directory)
                self.assertEqual((code, err), (0, ROW_26))
                self.assertEqual(
                    self.swept(mount),
                    {"sa": ["read", "post"]},
                    "the second transcript gets no cursor read",
                )

        with self.subTest(change="capture turned off mid-sweep"):
            directory = self.home / "re-read-capture"
            directory.mkdir()
            for session in ("sa", "sb"):
                self.transcript(session, directory)

            def switch_off(session):
                if session == "sa":
                    (self.home / "config.json").write_text(
                        json.dumps({"username": "dana", "capture": False}), encoding="utf-8"
                    )

            mount = self.serve(switch_off)
            code, out, err = self.flagged(directory)
            self.assertEqual((code, err), (0, ROW_26))
            self.assertEqual(self.swept(mount), {"sa": ["read", "post"]})

        for name, extra in (("no --session-id", []), ("an empty --session-id", ["--session-id="])):
            with self.subTest(flag="--under-default with " + name):
                directory = self.home / ("no-id-" + name.replace(" ", "-"))
                directory.mkdir()
                self.transcript("sa", directory)
                mount = self.serve()
                code, out, err = self.run_ingest(
                    ["ingest", "--repo", REPO, "--under-default", *extra, "--sweep", str(directory)]
                )
                self.assertEqual(self.swept(mount), {}, "nothing is read or posted")
                self.assertNotIn("--under-default", err, "no line names the hidden flag")


# --- the capture mint, plan Task 15.18 ----------------------------------------

MINT = "POST /mcp/cli-token"
NO_REPO_TOKEN = f"No token for `{REPO}`. Run `semanticly init` in a terminal."
OLD_SECRET = "slt_repo_old_00112233445566778899aabbcc"
ENV_SECRET = "slt_env_99887766554433221100ffeeddcc"

EXPIRED_CODE = contract.TOKEN_EXPIRED
EXPIRED = {"error": {"code": EXPIRED_CODE, "message": "The token has expired."}}
INVALID_TOKEN = {
    "error": {"code": "invalid_token", "message": "That token is unknown, expired, or revoked."}
}
BRANCH_PATHS = ("/provision", "/binding", "/client-binding")

# The plan's `ac-cli-expired-default-after`, `ac-cli-expiry-floor-after`,
# `ac-cli-env-token-refused` and `ac-cli-remedy-repo` blocks, §5.2. `contract.py` does
# not hold them. `{repo}` is `org/slug`, and `{age}` is whole seconds.
EXPIRED_DEFAULT_LINE = (
    "semanticly: Semantic.ly refused the token for `{repo}`, so it was deleted from the "
    "keychain. The next session start requests a new one."
)
EXPIRY_FLOOR_LINE = (
    "semanticly: Semantic.ly said the token for `{repo}` had expired {age} seconds after "
    "its request, which is abnormal, so the token was kept and no new one was requested."
)
# The plan's floor line for a code other than `token_expired`, the fix round's Q2. The code
# names `FLOOR_REFUSED_LINE`, and the text is the owner's.
FLOOR_REFUSED_LINE = (
    "semanticly: Semantic.ly refused the token for `{repo}` {age} seconds after its request, "
    "which is abnormal, so the token was kept and no new one was requested."
)
# The start run's one line when a fresh token is refused `missing_scope` though the lookup said
# `write`, the fix round's Q1. The code names `MISSING_SCOPE_FRESH_LINE`; the text is the owner's.
MISSING_SCOPE_FRESH_LINE = (
    "semanticly: Semantic.ly refused the new token for `{repo}` for a missing scope, though the "
    "lookup said you write there, which is abnormal. The hooks send nothing until the next session start."
)
ENV_TOKEN_REFUSED = (
    "SEMANTICLY_TOKEN holds the token Semantic.ly refused. The person who set it can "
    "replace it or unset it."
)
REMEDY_REPO = "Run `semanticly login --repo={repo}`."
# §5.2's `ac-cli-token-replaced`, the file road's arm line since the owner's answers of 2026-12-13.
TOKEN_REPLACED_LINE = (
    "semanticly: Semantic.ly refused the token for `{repo}`, "
    "so one new token was requested and stored in its place."
)
# §5.2's `ac-cli-expired-default-hand` block, and its three forms for `acme/support`.
EXPIRED_DEFAULT_HAND = (
    "semanticly: Semantic.ly refused the token for `{repo}`, so it was deleted from the keychain."
)
HAND_ALONE = (
    "semanticly: Semantic.ly refused the token for `acme/support`, so it was deleted "
    "from the keychain."
)
HAND_REPO = (
    "semanticly: Semantic.ly refused the token for `acme/support`, so it was deleted "
    "from the keychain. Run `semanticly login --repo=acme/support`."
)
HAND_PLAIN = (
    "semanticly: Semantic.ly refused the token for `acme/support`, so it was deleted "
    "from the keychain. Run `semanticly login`."
)
LOGIN_REMEDY = "Run `semanticly login`."
# §5.3's three lines of the mint wait and its sign-in. `{minutes}` is the wait in minutes, rounded up.
MINT_WAITING = (
    "semanticly: Semantic.ly is limiting token requests for this account, so no token "
    "was requested for `{repo}`. Requests start again in about {minutes} minutes."
)
MINT_WAITING_FAILED = (
    "semanticly: the last token request to Semantic.ly failed, so no token was requested "
    "for `{repo}`. Requests start again in about {minutes} minutes."
)
MINT_LIMITED = (
    "Semantic.ly is limiting token requests for your account. Run the command again in "
    "about {minutes} minutes."
)
MINT_SIGNED_OUT = (
    "semanticly: Semantic.ly refused this computer's sign-in at the last token request, "
    "so no token was requested for `{repo}`. Run `semanticly login`."
)


def expiry_codes(*codes: str):
    """`EXPIRED_TOKEN_CODES` as question S8 would fill it. It ships empty."""

    return unittest.mock.patch.object(cli, "EXPIRED_TOKEN_CODES", codes, create=True)


def floor_lines(repo: str, low: int, high: int) -> set[str]:
    """`EXPIRY_FLOOR_LINE` for `repo` at each whole-second age from `low` to `high`."""

    return {EXPIRY_FLOOR_LINE.format(repo=repo, age=age) for age in range(low, high + 1)}


def floor_refused_lines(repo: str, low: int, high: int) -> set[str]:
    """`FLOOR_REFUSED_LINE` for `repo` at each whole-second age from `low` to `high`."""

    return {FLOOR_REFUSED_LINE.format(repo=repo, age=age) for age in range(low, high + 1)}


def mint_deadline(seconds: float):
    """`MINT_DEADLINE`, lowered in process as Task 15.183 says tests lower it."""

    return unittest.mock.patch.object(cli, "MINT_DEADLINE", seconds, create=True)


class CaptureMintTestCase(DefaultTestCase):
    """A project whose `.semanticly` names `acme/support`, with the unscoped token alone held.

    The mount answers `list_repos` with no default, the mint with
    REPO_SECRET, `recall` at `write`, and `ingest` with a cursor read and then
    an accepted post. Each run passes `--repo`, as every hook does, so only
    the file can let a run mint. What left the machine is read off the mount.
    """

    def setUp(self):
        super().setUp()
        self.transcript = self.home / "transcript.jsonl"
        self.transcript.write_text(
            "".join(
                json.dumps(r) + "\n"
                for r in (
                    row("u1", "user", "one"),
                    row("u2", "assistant", [text("two")]),
                    row("u3", "user", "three"),
                )
            ),
            encoding="utf-8",
        )

    def start(
        self,
        script: dict | None = None,
        *,
        resolved: object = None,
        repo_token: bool = False,
        bind: str | None = REPO,
    ) -> fakes.FakeMount:
        mount = self.start_mount(
            {
                MINT: mint_answer(),
                "recall": fakes.tool_result("", {"lines": [], "text": "", "level": "write"}),
                "ingest": [cursor_answer(None), fakes.tool_result("Accepted.", ACCEPTED)],
                "remember": fakes.tool_result(
                    "F-9 fact:f9f9f9",
                    {"written": [{"id": "F-9", "sha": "f9f9f9"}], "branch": "agent/claude-code/ci"},
                ),
                **(script or {}),
            },
            resolved=resolved,
            repo_token=repo_token,
        )
        if bind is not None:
            (self.project / ".semanticly").write_text(bind + "\n", encoding="utf-8")
        return mount

    def record_level(self, mount: fakes.FakeMount) -> None:
        """The session-start recall that records `write`, as the hook runs it."""

        code, _, err = self.run_cli(["recall", "--repo", REPO, "--session", SESSION, "--standing"])
        self.assertEqual(code, 0, err)
        mount.requests.clear()

    def ingest_transcript(self, *flags: str):
        return self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
                *flags,
            ]
        )

    def account(self, mount: fakes.FakeMount) -> str:
        return cli.keychain_account(REPO, mount.url)

    def held(self, mount: fakes.FakeMount) -> str | None:
        """The repository's token in the keychain stand-in, or None."""

        return self.shim.entries().get(("semanticly", self.account(mount)))

    def hold(self, mount: fakes.FakeMount, secret: str) -> None:
        self.shim.put("semanticly", self.account(mount), secret)

    @staticmethod
    def mints(mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["path"] == "/mcp/cli-token"]

    @staticmethod
    def sequence(mount: fakes.FakeMount) -> list[str]:
        """What the run asked for, in order, without the MCP plumbing."""

        labels = []
        for request in mount.requests:
            body = request["body"] or {}
            if request["path"] == "/mcp":
                if body.get("method") == "tools/call":
                    labels.append(body["params"]["name"])
            elif request["path"] == "/mcp/cli-token":
                labels.append("mint")
            else:
                labels.append(f"{request['method']} {request['path']}")
        return labels

    def bearers(self, mount: fakes.FakeMount, tool: str) -> list[str]:
        return [call["bearer"] for call in self.tool_calls(mount) if call["name"] == tool]

    def ingest_arguments(self, mount: fakes.FakeMount) -> list[dict]:
        return [call["arguments"] for call in self.tool_calls(mount) if call["name"] == "ingest"]

    @staticmethod
    def branch_requests(mount: fakes.FakeMount) -> list[str]:
        return [r["path"] for r in mount.requests if r["path"].endswith(BRANCH_PATHS)]

    def stop_path(self) -> Path:
        return self.home / "mint-stop.json"

    def plant_stop(self, mount: fakes.FakeMount) -> None:
        """A mint stop for the repository's account, as a refused store leaves one."""

        self.stop_path().write_text(
            json.dumps({"stops": {self.account(mount): {"written_at": time.time()}}}),
            encoding="utf-8",
        )

    @staticmethod
    def said(err: str) -> list[str]:
        """The `semanticly` lines of stderr, without a 3.15 `ResourceWarning`."""

        return [line for line in err.splitlines() if line.startswith("semanticly")]

    def assert_no_token_shown(self, *streams: str) -> None:
        """Neither token is in `streams` or in `mint-stop.json`."""

        stop = self.stop_path().read_text(encoding="utf-8") if self.stop_path().exists() else ""
        for secret in (REPO_SECRET, UNSCOPED_SECRET):
            for where, shown in (*enumerate(streams), ("mint-stop.json", stop)):
                self.assertNotIn(secret, shown, f"a token was shown in {where}")

    def stops(self, mount: fakes.FakeMount) -> bool:
        """Whether a mint stop stands for the repository's account."""

        if not self.stop_path().exists():
            return False
        return self.account(mount) in self.stop_path().read_text(encoding="utf-8")


class CaptureMintTests(CaptureMintTestCase):
    def test_a_transcript_upload_under_the_file_with_no_token_mints_one_and_uploads_under_it(self):
        """C-172. Drives `ingest_transcript` → `capture_token` → the cursor read and the post."""

        mount = self.start()
        self.record_level(mount)
        code, out, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])
        self.assertNotIn("list_repos", self.tool_names(mount), "the mint sent a `list_repos` read")
        [mint] = self.mints(mount)
        self.assertEqual(mint["method"], "POST")
        self.assertEqual(mint["body"], {"repo": REPO})
        self.assertEqual(mint["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"] * 2)
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")
        self.assert_no_token_shown(out, err)

    def test_a_capture_mint_sends_no_provision_or_binding_request(self):
        """C-173. Drives a capture mint, then reads every path the mount was sent."""

        mount = self.start()
        self.record_level(mount)
        code, _, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.mints(mount)), 1, "no capture mint was made")
        self.assertEqual(self.branch_requests(mount), [])
        self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])

    def test_semanticly_token_is_used_and_nothing_is_minted(self):
        """C-174, a guard. Drives `capture_token` step 1 through `token_for`'s first arm."""

        mount = self.start()
        os.environ["SEMANTICLY_TOKEN"] = ENV_SECRET
        self.record_level(mount)
        stores = len(self.shim.calls())
        code, _, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["ingest", "ingest"])
        for request in mount.requests:
            self.assertEqual(request["headers"]["authorization"], f"Bearer {ENV_SECRET}")
        self.assertEqual(len(self.shim.calls()), stores, "the keychain was touched")
        self.assertIsNone(self.held(mount))

    def test_a_cowork_upload_mints_nothing_and_uses_a_held_token(self):
        """C-175, a guard. Drives `capture_token` step 2b with `--surface cowork`."""

        mount = self.start()
        self.record_level(mount)
        with self.subTest(token="none held"):
            code, out, err = self.ingest_transcript("--surface", "cowork")
            self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
            self.assertIn(NO_REPO_TOKEN, err)
            self.assertEqual(mount.requests, [])
            self.assertIsNone(self.held(mount))
        with self.subTest(token="held"):
            self.hold(mount, OLD_SECRET)
            code, _, err = self.ingest_transcript("--surface", "cowork")
            self.assertEqual(code, 0, err)
            self.assertEqual(self.sequence(mount), ["ingest", "ingest"])
            self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {OLD_SECRET}"] * 2)

    def test_a_failed_capture_gate_sends_nothing_and_reads_no_keychain(self):
        """C-176, a guard. Drives `capture_allowed` ahead of `capture_token` in both gated arms."""

        mount = self.start()
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")
        arms = {
            "transcript": ["--transcript", str(self.transcript)],
            "memory": ["--memory-dir", str(memory)],
        }
        for arm, flags in arms.items():
            with self.subTest(arm=arm):
                calls = len(self.shim.calls())
                code, out, err = self.run_cli(
                    ["ingest", "--repo", REPO, "--session-id", SESSION, *flags]
                )
                self.assertEqual((code, out), (0, ""))
                self.assertIn("is not captured", err)
                self.assertEqual(mount.requests, [])
                self.assertEqual(len(self.shim.calls()), calls, "the keychain was read")

    def test_a_repository_no_file_names_mints_nothing_and_says_run_init(self):
        """C-177, a guard. Drives `capture_token` step 2e, where `--repo` alone never mints."""

        for name, content in (
            ("no file", None),
            ("a file naming another", "acme/docs\n"),
            ("a file that does not read", "slt_not_a_repo\nsecond\n"),
        ):
            with self.subTest(case=name):
                (self.project / ".semanticly").unlink(missing_ok=True)
                mount = self.start(bind=None)
                if content is not None:
                    (self.project / ".semanticly").write_text(content, encoding="utf-8")
                self.record_level(mount)
                code, out, err = self.ingest_transcript()
                self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                self.assertIn(NO_REPO_TOKEN, err)
                self.assertNotIn("must hold org/slug", err)
                self.assertNotIn("slt_not_a_repo", err)
                self.assertEqual(mount.requests, [])

    def test_a_standing_mint_stop_sends_nothing(self):
        """C-178, a guard. Drives `capture_token` step 2c over a stop a refused store left."""

        mount = self.start()
        self.record_level(mount)
        self.plant_stop(mount)
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertIn(NO_REPO_TOKEN, err)
        self.assertEqual(mount.requests, [])

    def test_no_keychain_sends_nothing(self):
        """C-179, a guard. Drives `capture_token` step 2d with no keychain tool on `PATH`."""

        mount = self.start()
        self.record_level(mount)
        for tool in fakes.KEYCHAIN_TOOLS:
            (self.tools / tool).unlink()
        self.assertIsNone(cli.keychain_backend())
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertIn(NO_REPO_TOKEN, err)
        self.assertEqual(mount.requests, [])

    def test_a_held_repository_token_is_used_with_no_lookup_and_no_mint(self):
        """C-180, a guard. Drives `capture_token` step 1 through the keychain's token."""

        mount = self.start(repo_token=True)
        self.record_level(mount)
        code, _, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["ingest", "ingest"])
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"] * 2)

    def test_a_repository_the_list_names_as_a_default_is_minted_with_no_list_read(self):
        """C-181, inverted by A35 and D147. Drives `capture_token` under a file that names the default too.

        The capture mint no longer reads the list, so it sends the mint and
        goes on, under each default basis.
        """

        for resolved in (ORG_DEFAULT, MEMBER_DEFAULT):
            with self.subTest(basis=resolved["repo_basis"]):
                mount = self.start(resolved=resolved)
                self.record_level(mount)
                code, out, err = self.ingest_transcript()
                self.assertEqual(code, 0, err)
                self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])
                self.assertEqual(self.held(mount), REPO_SECRET)
                self.shim.forget("semanticly", self.account(mount))

    def test_an_old_servers_answer_goes_on_to_the_mint_as_every_answer_does(self):
        """C-182, with its list read gone. A server that sends no `resolved` is minted from as any is."""

        mount = self.start(resolved=fakes.ABSENT)
        self.record_level(mount)
        code, _, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_mint_the_server_refuses_or_never_answers_says_its_own_failure(self):
        """C-182, moved to the mint. Drives the mint into a `403` and into a reset connection."""

        with self.subTest(mint="refused"):
            mount = self.start(
                {
                    MINT: fakes.http_answer(
                        403, {"error": {"code": "missing_scope", "message": "No mint."}}
                    )
                }
            )
            self.record_level(mount)
            code, out, err = self.ingest_transcript()
            self.assertEqual((code, out), (cli.EXIT_API, ""))
            self.assertIn("missing_scope", err)
            self.assertNotIn(NO_REPO_TOKEN, err)
            self.assertEqual(self.sequence(mount), ["mint"])
            self.assertIsNone(self.held(mount))
        with self.subTest(mint="unanswered"):
            mount = self.start({MINT: fakes.reset()})
            self.record_level(mount)
            code, out, err = self.ingest_transcript()
            self.assertNotEqual(code, 0)
            self.assertEqual(out, "")
            self.assertEqual(len(self.mints(mount)), 1)
            self.assertNotIn(NO_REPO_TOKEN, err)
            self.assertIsNone(self.held(mount))

    def test_a_refused_store_writes_the_stop_says_so_and_the_next_run_sends_nothing(self):
        """C-183. Drives step 8 with a keychain stand-in that refuses every store."""

        mount = self.start()
        self.record_level(mount)
        self.shim.refuse_store()
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(
            self.said(err), [f"semanticly: {contract.MINT_NOT_STORED.format(repo=REPO)}"]
        )
        self.assertEqual(self.sequence(mount), ["mint"])
        self.assertTrue(self.stop_path().exists(), "the refused store left no mint stop")
        self.assertIn(self.account(mount), self.stop_path().read_text(encoding="utf-8"))
        self.assert_no_token_shown(out, err)

        mount.requests.clear()
        self.shim.refuse_store(False)
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertIn(NO_REPO_TOKEN, err)
        self.assertEqual(mount.requests, [])

    def test_a_mint_or_a_store_past_the_deadline_says_so_writes_no_stop_and_the_next_run_follows_what_it_wrote(
        self,
    ):
        """C-184. Drives steps 3 and 9 with `MINT_DEADLINE` lowered, a stalled mint and a slow store."""

        for late in ("the mint", "the keychain store"):
            with self.subTest(late=late), mint_deadline(2.0):
                script = (
                    {MINT: [fakes.stalled(mint_answer()), mint_answer()]}
                    if late == "the mint"
                    else {}
                )
                mount = self.start(script)
                self.record_level(mount)
                if late == "the keychain store":
                    self.shim.slow_store(10)
                started = time.monotonic()
                code, out, err = self.ingest_transcript()
                self.assertLess(time.monotonic() - started, 5, "the deadline did not end the run")
                self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                self.assertEqual(
                    self.said(err), [f"semanticly: {contract.MINT_LATE.format(repo=REPO)}"]
                )
                self.assertFalse(self.stop_path().exists(), "a late mint wrote a stop")
                self.assertIsNone(self.held(mount))
                self.assertEqual(self.ingest_arguments(mount), [])

                self.shim.slow_store(None)
                mount.requests.clear()
                code, _, err = self.ingest_transcript()
                if late == "the mint":
                    # A request the run's own deadline cut off after it went writes the wait.

                    self.assertEqual(mount.requests, [], "the next run sent a request")
                    self.assertEqual(
                        self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5)
                    )
                    continue
                self.assertEqual(code, 0, err)
                self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])
                self.assertEqual(self.held(mount), REPO_SECRET)
                self.shim.forget("semanticly", self.account(mount))

    def test_a_memory_upload_under_the_file_with_no_token_mints_once_and_posts(self):
        """C-185. Drives `ingest_memory` → `capture_allowed`, the entries, then `capture_token`."""

        mount = self.start({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
        self.record_level(mount)
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")
        code, _, err = self.run_cli(
            ["ingest", "--repo", REPO, "--session-id", SESSION, "--memory-dir", str(memory)]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["mint", "ingest"])
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"])
        self.assertEqual(self.held(mount), REPO_SECRET)


class CaptureMintSweepTests(CaptureMintTestCase):
    """`ingest --sweep` under the file. No session level is recorded, because the sweep reads none."""

    def setUp(self):
        super().setUp()
        self.sweep_dir = self.home / "transcripts"
        self.sweep_dir.mkdir()
        for session in ("sa", "sb"):
            (self.sweep_dir / f"{session}.jsonl").write_text(
                json.dumps(row(f"{session}-1", "user", "one")) + "\n", encoding="utf-8"
            )

    def sweep(self):
        return self.run_cli(["ingest", "--repo", REPO, "--sweep", str(self.sweep_dir)])

    @staticmethod
    def answering(arguments):
        if "slice" not in arguments:
            return cursor_answer(None)
        return fakes.tool_result("Accepted.", ACCEPTED)

    def test_the_sweep_mints_once_before_its_first_cursor_read_and_sweeps_under_that_token(self):
        """C-186. Drives `ingest_sweep` → `capture_token` ahead of the first `transcript_tail`."""

        mount = self.start({"ingest": self.answering})
        code, _, err = self.sweep()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest", "ingest", "ingest"])
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"] * 4)
        self.assertEqual(
            [a["session_ref"] for a in self.ingest_arguments(mount)], ["sa", "sa", "sb", "sb"]
        )

    def test_a_minted_token_refused_as_a_reader_ends_the_sweep_and_the_next_sweep_mints_nothing(
        self,
    ):
        """C-186. A cursor read refused `insufficient_level` keeps the minted token."""

        message = "You hold read on acme/support. Capture needs write."
        mount = self.start({"ingest": fakes.refusal("insufficient_level", message)})
        code, out, err = self.sweep()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertIn(f"insufficient_level — {message}", err)
        self.assertEqual(self.sequence(mount), ["mint", "ingest"])
        self.assertEqual(self.held(mount), REPO_SECRET, "the minted token was not kept")

        mount.requests.clear()
        code, _, err = self.sweep()
        self.assertEqual(code, cli.EXIT_API)
        self.assertEqual(self.sequence(mount), ["ingest"])
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"])


class CaptureMintExplicitPostTests(CaptureMintTestCase):
    def test_a_prepared_slice_and_a_document_each_mint_once_and_post(self):
        """C-187. Drives `ingest_file` and `ingest_document` → `capture_token`, which run no gate."""

        prepared = self.home / "slice.json"
        prepared.write_text(json.dumps(FIXTURE["wire"]), encoding="utf-8")
        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        arms = {
            "--file": ["--session-id", SESSION, "--file", str(prepared)],
            "--kind document": ["--kind", "document", "--file", str(document)],
        }
        for arm, flags in arms.items():
            with self.subTest(arm=arm):
                mount = self.start({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
                self.shim.forget("semanticly", self.account(mount))
                code, _, err = self.run_cli(["ingest", "--repo", REPO, *flags])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.sequence(mount), ["mint", "ingest"])
                self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"])
                self.assertEqual(self.held(mount), REPO_SECRET)


class CaptureMintRefusalTests(CaptureMintTestCase):
    def test_a_no_branch_after_a_mint_is_relayed_and_the_cursor_holds(self):
        """C-194. Drives the first cursor read under a minted token into `no_branch`."""

        mount = self.start({"ingest": refusal("no_branch", CLI_NO_BRANCH)})
        self.record_level(mount)
        for run in ("first", "next"):
            with self.subTest(run=run):
                mount.requests.clear()
                code, out, err = self.ingest_transcript()
                self.assertEqual((code, out), (cli.EXIT_API, ""))
                self.assertIn(f"no_branch — {CLI_NO_BRANCH}", err)
                expected = ["mint", "ingest"] if run == "first" else ["ingest"]
                self.assertEqual(self.sequence(mount), expected)
                [read] = self.ingest_arguments(mount)
                self.assertNotIn("slice", read, "a slice was posted past a held cursor")
                self.assertEqual(self.branch_requests(mount), [])
                self.assertEqual(self.held(mount), REPO_SECRET)


class ExpiryTests(CaptureMintTestCase):
    """Task 15.184. The arm is idle until question S8 names a code, so these patch the set."""

    def test_an_upload_refused_as_expired_deletes_the_token_mints_once_and_sends_it_again(self):
        """C-190. Drives the expiry arm from the post, then a fresh cursor read and the same post."""

        mount = self.start(
            {
                "ingest": [
                    cursor_answer(None),
                    fakes.http_answer(401, EXPIRED),
                    cursor_answer(None),
                    fakes.tool_result("Accepted.", ACCEPTED),
                ]
            }
        )
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        with expiry_codes(EXPIRED_CODE):
            code, out, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertEqual(self.sequence(mount), ["ingest", "ingest", "mint", "ingest", "ingest"])
        self.assertEqual(
            self.bearers(mount, "ingest"),
            [f"Bearer {OLD_SECRET}"] * 2 + [f"Bearer {REPO_SECRET}"] * 2,
        )
        refused, resent = (a for a in self.ingest_arguments(mount) if "slice" in a)
        self.assertEqual(resent, refused, "the same upload was not sent again")
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")

    def test_an_expired_upload_re_mints_with_the_code_as_shipped(self):
        """C-252. Drives the expiry arm with `EXPIRED_TOKEN_CODES` unpatched."""

        mount = self.start(
            {
                "ingest": [
                    cursor_answer(None),
                    fakes.http_answer(401, EXPIRED),
                    cursor_answer(None),
                    fakes.tool_result("Accepted.", ACCEPTED),
                ]
            }
        )
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        code, out, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.sequence(mount), ["ingest", "ingest", "mint", "ingest", "ingest"])
        self.assertEqual(
            self.bearers(mount, "ingest"),
            [f"Bearer {OLD_SECRET}"] * 2 + [f"Bearer {REPO_SECRET}"] * 2,
        )
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertEqual(out, "accepted through u3 (batch ib_1)\n")

    def test_an_expiry_inside_the_floor_keeps_the_token_and_mints_nothing(self):
        """C-259. Drives the expiry arm against a token `mint-times.json` records as minutes old."""

        mount = self.start({"ingest": fakes.http_answer(401, EXPIRED)})
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
        )
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_API, ""), err)
        self.assertIn(
            self.said(err)[-1],
            floor_lines(REPO, 60, 62),
            "the floor's line is not the run's last line",
        )
        self.assertIn(contract.TOKEN_EXPIRED, err)
        self.assertNotIn("semanticly login", err)
        self.assertEqual(self.shim.deletes(), [], "the token was deleted inside the floor")
        self.assertEqual(self.mints(mount), [], "a mint was sent inside the floor")
        self.assertEqual(self.held(mount), OLD_SECRET)
        self.assertNotIn(TOKEN_REPLACED_LINE.format(repo=REPO), err)

    def test_a_second_expiry_refusal_in_the_run_is_relayed_and_mints_no_more(self):
        """C-190. Drives the arm twice in one run. It runs once and never loops."""

        mount = self.start({"ingest": fakes.http_answer(401, EXPIRED)})
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        with expiry_codes(EXPIRED_CODE):
            code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        said = self.said(err)
        self.assertEqual(len(said), 3, err)
        self.assertIn(EXPIRED_CODE, said[0])
        self.assertNotIn("semanticly login", said[0])
        self.assertEqual(said[1], TOKEN_REPLACED_LINE.format(repo=REPO))
        self.assertIn(said[2], floor_lines(REPO, 0, 2), "the floor's line is not the last")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(len(self.shim.deletes()), 1)
        self.assertEqual(self.sequence(mount), ["ingest", "mint", "ingest"])

    def test_an_expiry_under_a_default_deletes_the_token_and_mints_nothing(self):
        """C-256, was C-192. Drives an expiry refusal where `capture_token` could not mint.

        Under a default the token is deleted, and under `SEMANTICLY_TOKEN` the
        keychain is left alone.
        """

        prepared = self.home / "slice.json"
        prepared.write_text(json.dumps(FIXTURE["wire"]), encoding="utf-8")
        with self.subTest(source="a default"), expiry_codes(EXPIRED_CODE):
            mount = self.start(
                {"ingest": fakes.http_answer(401, EXPIRED)},
                resolved=ORG_DEFAULT,
                repo_token=True,
                bind=None,
            )
            self.announce(mount)
            code, _, err = self.run_cli(
                ["ingest", "--session-id", SESSION, "--file", str(prepared)]
            )
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertIn(EXPIRED_CODE, err)
            self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
            self.assertEqual(self.mints(mount), [])
            self.assertIsNone(self.held(mount), "the expired token is still held")
            self.assertEqual(
                err.strip().splitlines()[-1],
                EXPIRED_DEFAULT_LINE.format(repo=REPO),
                "the default line is not the run's last stderr line",
            )
        with self.subTest(source="SEMANTICLY_TOKEN"), expiry_codes(EXPIRED_CODE):
            mount = self.start({"ingest": fakes.http_answer(401, EXPIRED)})
            self.hold(mount, OLD_SECRET)
            os.environ["SEMANTICLY_TOKEN"] = ENV_SECRET
            self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)

            # The shim's log spans the whole test, so count only this subtest's deletes.

            before = len(self.shim.deletes())
            code, _, err = self.run_cli(
                ["ingest", "--repo", REPO, "--session-id", SESSION, "--file", str(prepared)]
            )
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(len(self.shim.deletes()), before)
            self.assertEqual(self.mints(mount), [])
            self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_plain_401_deletes_nothing_and_mints_nothing(self):
        """C-251, was C-193. Drives `invalid_token` with `EXPIRED_TOKEN_CODES` as it ships."""

        self.assertEqual(
            tuple(getattr(cli, "EXPIRED_TOKEN_CODES", ())),
            (contract.TOKEN_EXPIRED, "missing_scope"),
        )
        mount = self.start({"ingest": fakes.http_answer(401, INVALID_TOKEN)})
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertIn("invalid_token", err)
        self.assertIn("Run `semanticly login`.", err)
        self.assertEqual(self.shim.deletes(), [])
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(self.sequence(mount), ["ingest"])
        self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_remint_that_fails_after_the_delete_leaves_no_token_and_the_next_run_waits(self):
        """Drives the arm's delete, then a re-mint that ends late."""

        expired = [
            cursor_answer(None),
            fakes.http_answer(401, EXPIRED),
            cursor_answer(None),
            fakes.tool_result("Accepted.", ACCEPTED),
        ]
        cases = {
            "late": ({MINT: [fakes.stalled(mint_answer()), mint_answer()]}, mint_deadline(2.0)),
        }
        for name, (script, bound) in cases.items():
            with self.subTest(remint=name), bound:
                mount = self.start({"ingest": list(expired), **script})
                self.hold(mount, OLD_SECRET)
                self.record_level(mount)
                deletes = len(self.shim.deletes())
                with expiry_codes(EXPIRED_CODE):
                    code, out, err = self.ingest_transcript()
                self.assertNotEqual(code, 0, err)
                self.assertEqual(out, "")
                self.assertEqual(len(self.said(err)), 1, err)
                if name == "late":
                    self.assertIn(contract.MINT_LATE.format(repo=REPO), err)
                self.assertEqual(
                    len(self.shim.deletes()), deletes + 1, "the expired token was not deleted"
                )
                self.assertIsNone(self.held(mount), "a token was left after the failed re-mint")
                self.assertFalse(self.stops(mount), "the failed re-mint wrote a stop")

                # The cut-off mint wrote the wait, so the next run sends no mint.

                mount.requests.clear()
                with expiry_codes(EXPIRED_CODE):
                    code, _, err = self.ingest_transcript()
                self.assertEqual(mount.requests, [], "the next run sent a request")
                self.assertEqual(
                    self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5)
                )


SERVER_MESSAGE = "The token has expired. See https://console.semantic.ly/tokens."
FILE_ROAD = "a file"
DEFAULT_ROAD = "an announced default"
ROADS = (FILE_ROAD, DEFAULT_ROAD)


def refused_with(code: str, message: str = SERVER_MESSAGE) -> dict:
    """The `401` the mount answers to a token it refuses, with the server's own sentence."""

    return fakes.http_answer(401, {"error": {"code": code, "message": message}})


def refusal_text(code: str, message: str = SERVER_MESSAGE) -> str:
    """The line `ApiError` prints for `refused_with(code, message)`, before any ending."""

    return f"semanticly: 401 {code} \N{EM DASH} {message}"


class ExpiryRoadTestCase(CaptureMintTestCase):
    """What one tool prints and does when the mount refuses its token, on each road.

    The `check_` methods take a tool name and run it against each road they
    name, so `test_ingest.py`, `test_recall.py` and `test_remember.py` each
    hold one short test per behaviour. A hook runs `--repo` for the announced
    default with no `.semanticly`, which is the default road. A hand run for
    any other repository is on no road.
    """

    OTHER_DEFAULT = {"repo": "acme/docs", "repo_basis": "org_default"}
    FACT = "Refunds take 30 days."

    def prepared(self) -> Path:
        path = self.home / "slice.json"
        path.write_text(json.dumps(FIXTURE["wire"]), encoding="utf-8")
        return path

    def commands(self, repo: str | None) -> dict[str, list[str]]:
        flags = ["--repo", repo] if repo else []
        return {
            "recall": ["recall", *flags, "refunds"],
            "remember": ["remember", *flags, self.FACT],
            "ingest": ["ingest", *flags, "--session-id", SESSION, "--file", str(self.prepared())],
        }

    def refusal_line(self, err: str) -> str:
        [line] = [line for line in err.splitlines() if EXPIRED_CODE in line]
        return line

    def refused_by_code(self, err: str, code: str) -> str:
        [line] = [line for line in self.said(err) if f" {code} " in line]
        return line

    def road(self, name: str, initialize) -> fakes.FakeMount:
        """A mount for the road `name`, with the keychain holding a token for the repository.

        `initialize` is the script entry, or list of entries, that answers
        each session the run opens.
        """

        (self.project / ".semanticly").unlink(missing_ok=True)
        if name == FILE_ROAD:
            mount = self.start({"initialize": initialize})
            self.hold(mount, OLD_SECRET)
        else:
            mount = self.start(
                {"initialize": initialize}, resolved=ORG_DEFAULT, repo_token=True, bind=None
            )
            self.announce(mount)
        return mount

    def mint_times(self, mount: fakes.FakeMount, value) -> None:
        """`mint-times.json` holding `value` for the repository's account."""

        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(mount): value}}), encoding="utf-8"
        )

    # The newest entry of `announced.json` decides the form of the short line (statement 139).
    HAND_FORMS = {"alone": HAND_ALONE, "repo": HAND_REPO, "plain": HAND_PLAIN}
    NEWER = "acme/docs"

    def announce_as(self, mount: fakes.FakeMount, form: str) -> None:
        """`announced.json` and `mint-times.json` for one form of the short line.

        `alone` has the repository as the newest entry. The other two add a
        newer entry for another repository, `repo` with a usable time for the
        repository in `mint-times.json` and `plain` without one.
        """

        host = urllib.parse.urlsplit(mount.url).netloc
        entry = {"statements": 1, "variant": "write"}
        entries = {f"{USERNAME}@{host}:{REPO}": {"at": "2026-11-26T18:04:11Z", **entry}}
        if form != "alone":
            entries[f"{USERNAME}@{host}:{self.NEWER}"] = {"at": "2026-12-01T10:00:00Z", **entry}
        (self.home / "announced.json").write_text(
            json.dumps({"announced": entries}), encoding="utf-8"
        )
        (self.home / "mint-times.json").unlink(missing_ok=True)
        if form == "repo":
            self.mint_times(mount, time.time() - 7200)

    def announce_keys(self, mount: fakes.FakeMount, keys: dict[str, str]) -> None:
        """`announced.json` holding exactly `keys`, each as `account:repo` with its `at`."""

        entry = {"statements": 1, "variant": "write"}
        (self.home / "announced.json").write_text(
            json.dumps({"announced": {key: {"at": at, **entry} for key, at in keys.items()}}),
            encoding="utf-8",
        )
        (self.home / "mint-times.json").unlink(missing_ok=True)

    def account_key(self, mount: fakes.FakeMount, repo: str = REPO) -> str:
        """The key `login` writes for `repo` under this sign-in name and API host."""

        return f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{repo}"

    def default_mount(
        self, initialize, form: str = "alone", *, resolved: object = ORG_DEFAULT
    ) -> fakes.FakeMount:
        """A default announced in the form `form`, with no `.semanticly` and its token held."""

        (self.project / ".semanticly").unlink(missing_ok=True)
        mount = self.start(
            {"initialize": initialize}, resolved=resolved, repo_token=True, bind=None
        )
        self.announce_as(mount, form)
        return mount

    def session_record(self, mount: fakes.FakeMount, session: str = SESSION, **fields) -> None:
        """A session record a start run wrote, which names the repository under `org_default`."""

        record = {
            "account": f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}",
            "basis": "org_default",
            "level": "write",
            "origin": REPO,
            "provision": "bound",
            "reason": None,
            "repo": REPO,
            "written_at": time.time(),
            **fields,
        }
        path = self.home / "checkpoints" / f"{urllib.parse.quote(session, safe='')}.repo.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")

    def assert_arm_line(self, err: str, expected: str, mount: fakes.FakeMount, before: int) -> None:
        """The token was deleted, none was minted, and `expected` is the run's last line.

        The relayed refusal holds no remedy, and `login` is named once at most.
        """

        said = self.said(err)
        self.assertEqual(said[-1], expected, err)
        if expected in (HAND_ALONE, HAND_REPO, HAND_PLAIN):
            self.assertNotIn("The next session start", err)
        self.assertLessEqual(err.count("semanticly login"), 1, err)
        for line in said[:-1]:
            if EXPIRED_CODE in line and expected != EXPIRED_DEFAULT_LINE.format(repo=REPO):
                self.assertNotIn("semanticly login", line)
        self.assertEqual(len(self.shim.deletes()), before + 1, "the token was not deleted")
        self.assertEqual(self.mints(mount), [], "a mint was sent")
        self.assertIsNone(self.held(mount), "the refused token is still held")

    def check_hand_run(self, tool: str) -> None:
        """A hand-run `--repo` under an announced default prints the short line, in each of its forms."""

        for form, expected in self.HAND_FORMS.items():
            with self.subTest(tool=tool, form=form):
                mount = self.default_mount([refused_with(EXPIRED_CODE), {}], form)
                before = len(self.shim.deletes())
                self.run_cli(self.commands(REPO)[tool])
                self.assert_arm_line(self.last_err, expected, mount, before)

    def session_argv(self, tool: str) -> list[str]:
        """`tool` as a hook runs it, with `--repo` and the session it belongs to."""

        if tool == "recall":
            return ["recall", "--repo", REPO, "--session", SESSION, "refunds"]
        return self.commands(REPO)[tool]

    def check_session_record(self, tool: str) -> None:
        """A record that holds the repository under a default keeps the whole line, and any other record the short one."""

        cases = {
            "the record holds the repository": (None, EXPIRED_DEFAULT_LINE.format(repo=REPO)),
            "the record is gone": ("gone", HAND_ALONE),
            "the record names another repository": (
                {"repo": self.NEWER, "origin": self.NEWER},
                HAND_ALONE,
            ),
        }
        for name, (record, expected) in cases.items():
            with self.subTest(tool=tool, case=name):
                mount = self.default_mount([refused_with(EXPIRED_CODE), {}])
                if record != "gone":
                    self.session_record(mount, **(record or {}))
                before = len(self.shim.deletes())
                self.run_cli(self.session_argv(tool))
                self.assert_arm_line(self.last_err, expected, mount, before)

    def check_resolved_default(self, tool: str) -> None:
        """A run with no `--repo` resolved the default itself, so it prints the whole line."""

        mount = self.default_mount([{}, refused_with(EXPIRED_CODE), {}])
        before = len(self.shim.deletes())
        self.run_cli(self.commands(None)[tool])
        self.assert_arm_line(self.last_err, EXPIRED_DEFAULT_LINE.format(repo=REPO), mount, before)

    def run_cli(self, argv, stdin: str = ""):
        result = super().run_cli(argv, stdin)
        self.last_err = result[2]
        return result

    DEFAULTS = (ORG_DEFAULT, MEMBER_DEFAULT)

    def file_default(
        self,
        initialize=None,
        basis: object = ORG_DEFAULT,
        *,
        held: str | None = OLD_SECRET,
        script: dict | None = None,
    ) -> fakes.FakeMount:
        """A project whose `.semanticly` names R, where R is also the person's default.

        The lookup of a start run sets that up, and the capture mint asks for
        none of it. `held` is the token the keychain holds for R, or none.
        """

        entries = {
            **({"initialize": initialize} if initialize is not None else {}),
            **(script or {}),
        }
        mount = self.start(entries, resolved=basis)
        if held:
            self.hold(mount, held)
        return mount

    def plant_level(self) -> None:
        """The level a session-start recall records for the capture gate."""

        path = self.home / "checkpoints" / f"{SESSION}.injected.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"repo": REPO, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def sweep_argv(self) -> list[str]:
        sweep = self.home / "sweep"
        sweep.mkdir(exist_ok=True)
        (sweep / "sa.jsonl").write_text(
            json.dumps(row("sa-1", "user", "one")) + "\n", encoding="utf-8"
        )
        return ["ingest", "--repo", REPO, "--sweep", str(sweep)]

    def check_replaced(self, tool: str) -> None:
        """F-l (a). A refused token is deleted, one mint goes with nothing ahead of it, and the call goes again."""

        for basis in self.DEFAULTS:
            with self.subTest(tool=tool, basis=basis["repo_basis"]):
                mount = self.file_default([refused_with(EXPIRED_CODE), {}], basis)
                before = len(self.shim.deletes())
                code, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
                self.assertNotIn("had expired", err)
                self.assertEqual(len(self.shim.deletes()), before + 1)
                [mint] = self.mints(mount)
                self.assertEqual(mint["body"], {"repo": REPO})
                self.assertEqual(
                    self.sequence(mount), ["mint", tool], "a request went ahead of the mint"
                )
                self.assertEqual(self.held(mount), REPO_SECRET)
                self.assertEqual(self.bearers(mount, tool), [f"Bearer {REPO_SECRET}"])
                recorded = json.loads((self.home / "mint-times.json").read_text(encoding="utf-8"))
                self.assertGreater(recorded["minted"][self.account(mount)], time.time() - 30)

    def check_first_mint(self, tool: str) -> None:
        """F-l (b). With no token held, the mint goes with nothing ahead of it and the call goes on."""

        for basis in self.DEFAULTS:
            with self.subTest(tool=tool, basis=basis["repo_basis"]):
                self.plant_level()
                mount = self.file_default(basis=basis, held=None)
                argv = {
                    "transcript": [
                        "ingest",
                        "--repo",
                        REPO,
                        "--session-id",
                        SESSION,
                        "--transcript",
                        str(self.transcript),
                    ],
                    "sweep": self.sweep_argv(),
                    "remember": self.commands(REPO)["remember"],
                }[tool]
                code, out, err = self.run_cli(argv)
                self.assertEqual(code, 0, err)
                names = self.sequence(mount)
                self.assertEqual(names[0], "mint", "a request went ahead of the mint")
                self.assertNotIn("list_repos", names)
                self.assertEqual(len(self.mints(mount)), 1)
                self.assertEqual(self.held(mount), REPO_SECRET)
                self.shim.forget("semanticly", self.account(mount))

    # --- Task 4: the mint wait and `signed_out`

    @staticmethod
    def minutes(seconds: float) -> int:
        """`{minutes}` of a wait with `seconds` to run, rounded up and at least 1."""

        return max(1, math.ceil(seconds / 60))

    def host_of(self, mount: fakes.FakeMount) -> str:
        return urllib.parse.urlsplit(mount.url).netloc

    def signin_account(self, mount: fakes.FakeMount) -> str:
        """The keychain account of the sign-in token, which keys the wait."""

        return f"{self.host_of(mount)}:*"

    def times_state(self) -> dict:
        try:
            return json.loads((self.home / "mint-times.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def plant_wait(
        self, mount: fakes.FakeMount, seconds: float = 600, why: str | None = None
    ) -> None:
        """A wait for the sign-in's account that ends in `seconds`, with the key `wait_why` when `why`."""

        state = self.times_state()
        account = self.signin_account(mount)
        state.setdefault("wait", {})[account] = time.time() + seconds
        state.setdefault("wait_why", {}).pop(account, None)
        if why:
            state["wait_why"][account] = why
        (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")

    def read_wait(self, mount: fakes.FakeMount) -> tuple[float | None, str | None]:
        """The end of the wait for the sign-in's account, and why it was written."""

        state, account = self.times_state(), self.signin_account(mount)
        return (state.get("wait", {}).get(account), state.get("wait_why", {}).get(account))

    def assert_wait(self, mount: fakes.FakeMount, seconds: float, why: str | None) -> None:
        end, written_why = self.read_wait(mount)
        self.assertIsNotNone(end, "no wait was written")
        self.assertAlmostEqual(end - time.time(), seconds, delta=15)
        self.assertEqual(written_why, why)
        self.assertFalse(self.stops(mount), "the wait came with a stop")

    def conditions(self) -> dict:
        try:
            return json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def signed_out_entries(self, mount: fakes.FakeMount) -> list[dict]:
        """The `signed_out` entry of `conditions.json` for this API host, as a list of none or one.

        §5.7 keys an open condition by its scope and then its name, so the
        entry is `open["<host>"]["signed_out"]` and no other form is read.
        """

        scope = (self.conditions().get("open") or {}).get(self.host_of(mount))
        entry = scope.get("signed_out") if isinstance(scope, dict) else None
        return [entry] if isinstance(entry, dict) else []

    def plant_signed_out(self, mount: fakes.FakeMount, read_at: float | None = None) -> None:
        """An open `signed_out` entry for the host, whose `read_at` is now unless given."""

        now = time.time()
        state = self.conditions()
        state.setdefault("open", {})[self.host_of(mount)] = {
            "signed_out": {
                "opened_at": now,
                "told_at": None,
                "read_at": now if read_at is None else read_at,
            }
        }
        (self.home / "conditions.json").write_text(json.dumps(state), encoding="utf-8")

    def start_run(self, session: str = "w-1") -> tuple[dict, str]:
        """The session-start run, as its JSON line and its stderr."""

        code, out, err = self.run_cli(["resolve-repo", f"--session={session}"])
        self.assertEqual(code, 0, err)
        return json.loads(out), err

    def under_default(
        self, script: dict | None = None, *, held: str | None = None, form: str = "alone"
    ) -> fakes.FakeMount:
        """A default announced as `form`, with no file, and the repository's token `held` if given."""

        (self.project / ".semanticly").unlink(missing_ok=True)
        mount = self.start(script or {}, resolved=ORG_DEFAULT, bind=None)
        self.announce_as(mount, form)
        if held:
            self.hold(mount, held)
        return mount

    def check_signed_out_arm(self, tool: str) -> None:
        """C-342 and C-354. A refusal under a held token, with `signed_out` open, deletes nothing on the file road."""

        mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
        self.hold(mount, OLD_SECRET)
        self.plant_signed_out(mount)
        before = len(self.shim.deletes())
        mount.requests.clear()
        code, out, err = self.run_cli(self.commands(REPO)[tool])
        self.assertEqual((code, out), (cli.EXIT_API, ""), err)
        self.assertEqual(self.said(err)[-1], MINT_SIGNED_OUT.format(repo=REPO))
        self.assertEqual(len(self.shim.deletes()), before, "the arm deleted a token")
        self.assertEqual(self.mints(mount), [], "a mint was sent")
        self.assertEqual(len(mount.requests), 1, "a second request was sent")
        self.assertEqual(self.held(mount), OLD_SECRET)

    def check_floor(self, tool: str) -> None:
        """Inside the floor nothing is deleted or minted, and the floor's line ends the run."""

        for road in ROADS:
            with self.subTest(tool=tool, road=road):
                mount = self.road(road, refused_with(EXPIRED_CODE))
                self.mint_times(mount, time.time() - 60)
                before = len(self.shim.deletes())
                code, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertNotIn("semanticly login", err)
                self.assertIn(self.said(err)[-1], floor_lines(REPO, 60, 62), err)
                self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")

    def check_second_expiry(self, tool: str) -> None:
        """A second expiry after the arm's re-mint ends on the floor's line, or on the arm's own.

        The arm's mint sends no read ahead of it, so the run opens one session
        for the refused call and one for the call sent again.
        """

        refused = refused_with(EXPIRED_CODE)
        with self.subTest(tool=tool, record="written"):
            mount = self.road(FILE_ROAD, [refused, refused])
            code, out, err = self.run_cli(self.commands(REPO)[tool])
            self.assertEqual((code, out), (cli.EXIT_API, ""), err)
            said = self.said(err)
            self.assertEqual(
                said[:2], [refusal_text(EXPIRED_CODE), TOKEN_REPLACED_LINE.format(repo=REPO)], err
            )
            self.assertEqual(len(said), 3, err)
            self.assertIn(said[2], floor_lines(REPO, 0, 2), err)
            self.assertEqual(len(self.mints(mount)), 1)
            self.assertEqual(len(self.shim.deletes()), 1)
        with self.subTest(tool=tool, record="not written"):
            # A folder where the record's file belongs makes its write fail.

            (self.home / "mint-times.json").unlink()
            (self.home / "mint-times.json").mkdir()
            mount = self.road(FILE_ROAD, [refused, refused])
            code, out, err = self.run_cli(self.commands(REPO)[tool])
            self.assertEqual((code, out), (cli.EXIT_API, ""), err)
            self.assertEqual(
                self.said(err),
                [refusal_text(EXPIRED_CODE), TOKEN_REPLACED_LINE.format(repo=REPO)],
                err,
            )
            self.assertEqual(len(self.mints(mount)), 1)

    def check_env_refusal(self, tool: str) -> None:
        """A refusal of `SEMANTICLY_TOKEN` ends on `ENV_TOKEN_REFUSED`, for each code."""

        for code in (EXPIRED_CODE, "invalid_token"):
            with self.subTest(tool=tool, code=code):
                mount = self.start({"initialize": refused_with(code)})
                self.hold(mount, OLD_SECRET)
                os.environ["SEMANTICLY_TOKEN"] = ENV_SECRET
                self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                before = len(self.shim.deletes())
                status, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual((status, out), (cli.EXIT_API, ""), err)
                self.assertEqual(
                    self.refused_by_code(err, code), f"{refusal_text(code)} {ENV_TOKEN_REFUSED}"
                )
                self.assertNotIn("semanticly login", err)
                self.assertNotIn(ENV_SECRET, err)
                self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.held(mount), OLD_SECRET)

    def check_revoked(self, tool: str) -> None:
        """`invalid_token` under the repository's token keeps the remedy, and nothing is replaced."""

        for road in ROADS:
            with self.subTest(tool=tool, road=road):
                mount = self.road(road, refused_with("invalid_token"))
                held = self.held(mount)
                before = len(self.shim.deletes())
                code, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertEqual(
                    self.refused_by_code(err, "invalid_token"),
                    f"{refusal_text('invalid_token')} {LOGIN_REMEDY}",
                )
                self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.held(mount), held)

    # What a record of `mint-times.json` makes of the remedy, as derived statement 95 has it.
    RECORDS = {
        "a time for the repository": ("time", REMEDY_REPO.format(repo=REPO)),
        "no file": ("none", LOGIN_REMEDY),
        "a file that does not read": ("unreadable", LOGIN_REMEDY),
        "no entry for the repository": ("other repository", LOGIN_REMEDY),
        "a boolean": ("boolean", LOGIN_REMEDY),
        "a time under another host": ("other host", LOGIN_REMEDY),
    }

    def plant_record(self, mount: fakes.FakeMount, kind: str) -> None:
        path = self.home / "mint-times.json"
        old = time.time() - 7200
        planted = {
            "time": {"minted": {self.account(mount): old}},
            "unreadable": "{not json",
            "other repository": {"minted": {cli.keychain_account("acme/other", mount.url): old}},
            "boolean": {"minted": {self.account(mount): True}},
            "other host": {"minted": {f"elsewhere.example:{REPO}": old}},
        }.get(kind)
        if planted is not None:
            path.write_text(
                planted if isinstance(planted, str) else json.dumps(planted), encoding="utf-8"
            )

    def no_road(self, name: str, tool: str) -> tuple[fakes.FakeMount, list[str]]:
        """A mount where `tool`'s repository is on no road, and the argv that runs it there."""

        argv = self.commands(REPO)[tool]
        (self.project / ".semanticly").unlink(missing_ok=True)
        if name == "a hand-run --repo":
            mount = self.start(
                {"initialize": refused_with(EXPIRED_CODE)}, resolved=self.OTHER_DEFAULT, bind=None
            )
            self.announce(mount, repo="acme/docs")
        elif name == "a file naming another repository":
            mount = self.start({"initialize": refused_with(EXPIRED_CODE)}, bind="acme/other")
        else:
            mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
            argv = [*argv, "--surface", "cowork"]
        self.hold(mount, OLD_SECRET)
        return mount, argv

    def check_no_road_remedy(self, tool: str, roads: tuple[str, ...], records) -> None:
        """On a road with no arm the refusal keeps the remedy, in the form the record gives it."""

        for name in roads:
            for record in records:
                with self.subTest(tool=tool, road=name, record=record):
                    mount, argv = self.no_road(name, tool)
                    kind, remedy = self.RECORDS[record]
                    self.plant_record(mount, kind)
                    before = len(self.shim.deletes())
                    code, out, err = self.run_cli(argv)
                    self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                    self.assertEqual(
                        self.refused_by_code(err, EXPIRED_CODE),
                        f"{refusal_text(EXPIRED_CODE)} {remedy}",
                    )
                    self.assertNotIn("which is abnormal", err)
                    self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                    self.assertEqual(self.mints(mount), [], "a mint was sent")
                    self.assertEqual(self.held(mount), OLD_SECRET)

    def scope_refused(self, mount: fakes.FakeMount, tool: str, before=None) -> None:
        """`tool`'s call is refused `missing_scope` with the server's whole sentence, link included.

        `before` runs as the refusal is answered, for a stop another run writes mid-run.
        """

        mount.script.pop("initialize", None)
        answer = fakes.refusal("missing_scope", SCOPE_SENTENCE)

        def refused(_):
            if before:
                before()
            return answer

        mount.script[tool] = refused

    def check_no_road_scope_remedy(
        self, tools: tuple[str, ...], roads: tuple[str, ...], records
    ) -> None:
        """Task 7.1, part 1. A `missing_scope` on a road with no arm ends on the plugin's line and the remedy.

        The remedy takes the form the record gives it, and the line holds no tokens page.
        """

        for tool in tools:
            line = (SCOPE_REFUSED_REMEMBER if tool == "remember" else SCOPE_REFUSED).format(
                repo=REPO
            )
            for name in roads:
                for record in records:
                    with self.subTest(tool=tool, road=name, record=record, code="missing_scope"):
                        mount, argv = self.no_road(name, tool)
                        self.scope_refused(mount, tool)
                        kind, remedy = self.RECORDS[record]
                        self.plant_record(mount, kind)
                        before = len(self.shim.deletes())
                        code, out, err = self.run_cli(argv)
                        self.assertEqual(code, cli.EXIT_API, err)
                        self.assertEqual(self.said(err)[-1], f"{line} {remedy}", err)
                        self.assertNotIn("/-/tokens", err)
                        self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                        self.assertEqual(self.mints(mount), [], "a mint was sent")
                        self.assertEqual(self.held(mount), OLD_SECRET)

    def plant_lock(self) -> None:
        """The lock of a run that is minting, taken just now by a process that lives."""

        path = self.home / "mint.lock"
        path.write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time(), "nonce": "planted"}),
            encoding="utf-8",
        )

    def check_scope_stop_and_lock(self, tools: tuple[str, ...]) -> None:
        """Task 7.1, part 1. A `missing_scope` keeps the remedy under a stop and drops it while another run holds the lock."""

        for tool in tools:
            line = (SCOPE_REFUSED_REMEMBER if tool == "remember" else SCOPE_REFUSED).format(
                repo=REPO
            )
            with self.subTest(tool=tool, cause="a mint stop stands", code="missing_scope"):
                self.stop_path().unlink(missing_ok=True)
                mount = self.start()
                self.hold(mount, OLD_SECRET)
                self.scope_refused(mount, tool, before=lambda: self.plant_stop(mount))
                code, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err)[-1], f"{line} {LOGIN_REMEDY}", err)
                self.assertNotIn("/-/tokens", err)
                self.assertEqual(self.mints(mount), [])
            with (
                self.subTest(tool=tool, cause="another run holds the lock", code="missing_scope"),
                mint_deadline(1.0),
            ):
                self.stop_path().unlink(missing_ok=True)
                mount = self.start()
                self.hold(mount, OLD_SECRET)
                self.scope_refused(mount, tool)
                self.plant_lock()
                code, out, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err)[-1], line, err)
                self.assertNotIn("semanticly login", err)
                self.assertNotIn("/-/tokens", err)
                self.assertEqual(self.mints(mount), [])

    def check_stop_and_lock(self, tool: str) -> None:
        """A stop that stands keeps the remedy, and a lock another run holds does not."""

        with self.subTest(tool=tool, cause="a mint stop stands"):
            # Another run writes the stop after this call read its token.

            mount = self.start()
            self.hold(mount, OLD_SECRET)
            mount.script["initialize"] = lambda _: (
                self.plant_stop(mount),
                refused_with(EXPIRED_CODE),
            )[1]
            code, out, err = self.run_cli(self.commands(REPO)[tool])
            self.assertEqual((code, out), (cli.EXIT_API, ""), err)
            self.assertEqual(
                self.refused_by_code(err, EXPIRED_CODE),
                f"{refusal_text(EXPIRED_CODE)} {LOGIN_REMEDY}",
            )
            self.assertEqual(self.mints(mount), [])
        with self.subTest(tool=tool, cause="another run holds the lock"), mint_deadline(1.0):
            self.stop_path().unlink(missing_ok=True)
            mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
            self.hold(mount, OLD_SECRET)
            self.plant_lock()
            code, out, err = self.run_cli(self.commands(REPO)[tool])
            self.assertEqual((code, out), (cli.EXIT_API, ""), err)
            self.assertEqual(self.refused_by_code(err, EXPIRED_CODE), refusal_text(EXPIRED_CODE))
            self.assertNotIn("semanticly login", err)
            self.assertEqual(self.mints(mount), [])

    def check_default_line(self, tool: str) -> None:
        """After a default-road delete the run prints the line that says the token was refused.

        The run is one the CLI can see came from a default. A `remember`
        resolves the default itself, and a hook's run names a session whose
        record holds the repository under `org_default`.
        """

        with self.subTest(tool=tool):
            if tool == "remember":
                mount = self.default_mount([{}, refused_with(EXPIRED_CODE), {}])
                argv = self.commands(None)[tool]
            else:
                mount = self.default_mount([refused_with(EXPIRED_CODE), {}])
                self.session_record(mount)
                argv = self.session_argv(tool)
            code, _, err = self.run_cli(argv)
            self.assertIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), self.said(err), err)
            self.assertNotIn("had expired", err)
            self.assertIsNone(self.held(mount), "the refused token is still held")
            self.assertEqual(self.mints(mount), [])


class ExpiryScopeTests(ExpiryRoadTestCase):
    """Which expiries take the default road, and what each relayed refusal says.

    A hook runs `--repo` for the announced default with no `.semanticly`,
    which is the default road. A hand run for any other repository is not.
    """

    def test_a_hand_run_for_a_repository_that_is_not_the_announced_default_deletes_and_mints_nothing(
        self,
    ):
        """Item 8. Drives `expiry_road` for `--repo` naming a repository with no announcement.

        There is no `.semanticly`, and the announced default is another
        repository, so the run is not on the default road. The refusal is
        relayed with the remedy and the keychain is left alone.
        """

        for tool, argv in self.commands(REPO).items():
            with self.subTest(tool=tool):
                mount = self.start(
                    {"initialize": fakes.http_answer(401, EXPIRED)},
                    resolved=self.OTHER_DEFAULT,
                    bind=None,
                )
                self.announce(mount, repo="acme/docs")
                self.hold(mount, OLD_SECRET)
                before = len(self.shim.deletes())
                code, _, err = self.run_cli(argv)
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(len(self.shim.deletes()), before, "the token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertNotIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), err)
                self.assertIn(LOGIN_REMEDY, self.refusal_line(err))
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_hook_shaped_run_on_the_default_road_deletes_mints_nothing_and_ends_on_the_arm_s_line(
        self,
    ):
        """N4. Drives a run the CLI can see came from a default, for each tool.

        A hook passes `--repo` and its session, and the session's record holds
        the repository under `org_default`. A `remember` is no hook's, so it
        resolves the default itself. The token is deleted, nothing is minted,
        and the whole line is last. `recall` is refused at `initialize` and its
        sign-in resend is accepted, so the line is last there too.
        """

        for tool in ("ingest", "remember", "recall"):
            with self.subTest(tool=tool):
                if tool == "remember":
                    mount = self.default_mount([{}, refused_with(EXPIRED_CODE), {}])
                    argv = self.commands(None)[tool]
                else:
                    mount = self.default_mount([refused_with(EXPIRED_CODE), {}])
                    self.session_record(mount)
                    argv = self.session_argv(tool)
                before = len(self.shim.deletes())
                code, _, err = self.run_cli(argv)
                self.assertIsNone(self.held(mount), "the expired token is still held")
                self.assertEqual(len(self.shim.deletes()), before + 1, "the token was not deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(
                    err.strip().splitlines()[-1], EXPIRED_DEFAULT_LINE.format(repo=REPO)
                )
                if tool != "recall":
                    self.assertEqual(code, cli.EXIT_API, err)
                    self.assertNotIn(LOGIN_REMEDY, err)

    def test_a_refusal_relayed_after_a_default_road_delete_carries_no_remedy(self):
        """Item 14. Drives the default road for `ingest` and `remember`, and the roads that keep the remedy.

        After the delete the next session start mints the token, so the
        refusal must not send the person to `login`. The floor's relay holds none
        either, and a run under `SEMANTICLY_TOKEN` ends on its own sentence.
        """

        for tool in ("ingest", "remember"):
            with self.subTest(road="the default road", tool=tool):
                # The first session is the default's lookup. The next one is refused.

                mount = self.start(
                    {"initialize": [{}, fakes.http_answer(401, EXPIRED)]},
                    resolved=ORG_DEFAULT,
                    repo_token=True,
                    bind=None,
                )
                self.announce(mount)
                code, _, err = self.run_cli(self.commands(None)[tool])
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), err)
                self.assertIsNone(self.held(mount), "the expired token is still held")
                self.assertNotIn(LOGIN_REMEDY, self.refusal_line(err))
        with self.subTest(road="the floor"):
            mount = self.start({"initialize": fakes.http_answer(401, EXPIRED)})
            self.hold(mount, OLD_SECRET)
            (self.home / "mint-times.json").write_text(
                json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
            )
            code, _, err = self.run_cli(self.commands(REPO)["ingest"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertIn(err.strip().splitlines()[-1], floor_lines(REPO, 60, 62))
            self.assertNotIn(LOGIN_REMEDY, self.refusal_line(err))
        with self.subTest(road="SEMANTICLY_TOKEN"):
            mount = self.start({"initialize": fakes.http_answer(401, EXPIRED)})
            os.environ["SEMANTICLY_TOKEN"] = ENV_SECRET
            self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
            code, _, err = self.run_cli(self.commands(REPO)["ingest"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertTrue(self.refusal_line(err).endswith(f" {ENV_TOKEN_REFUSED}"), err)
            self.assertNotIn(LOGIN_REMEDY, err)


class IngestRefusalRoadTests(ExpiryRoadTestCase):
    """`ingest` against a mount that refuses its token, on the roads of §5.2's table of places."""

    def test_inside_the_floor_an_ingest_deletes_nothing_mints_nothing_and_ends_on_the_floors_line(
        self,
    ):
        """G-b. Drives the arm's floor check under a file and under an announced default."""

        self.check_floor("ingest")

    def test_a_second_expiry_in_an_ingest_ends_on_the_floors_line_after_the_arms_own(self):
        """G-c. Drives the arm once, then a refusal of the token it stored seconds before."""

        self.check_second_expiry("ingest")

    def test_an_ingest_refused_under_semanticly_token_ends_on_its_sentence_for_both_codes(self):
        """G-n. Drives a refusal of the variable's token, which `login` cannot repair."""

        self.check_env_refusal("ingest")

    def test_an_ingest_refused_invalid_token_keeps_the_remedy_and_replaces_nothing(self):
        """G-p, a guard. Drives a revoked repository token, which `login` repairs."""

        self.check_revoked("ingest")

    def test_an_ingest_on_a_road_with_no_arm_keeps_the_remedy_in_the_form_the_record_gives(self):
        """G-o. Drives a hand-run `--repo` and a file naming another repository."""

        self.check_no_road_remedy(
            "ingest",
            ("a hand-run --repo", "a file naming another repository"),
            ("a time for the repository", "no file", "a time under another host"),
        )
        self.check_no_road_scope_remedy(
            ("ingest", "remember"),
            ("a hand-run --repo", "a file naming another repository", "a Cowork run"),
            ("a time for the repository", "no file", "a time under another host"),
        )

    def test_an_ingest_keeps_the_remedy_under_a_stop_and_drops_it_while_another_run_holds_the_lock(
        self,
    ):
        """G-u. Drives the two causes of row 6 that differ, a stop that stands and a lock not had."""

        self.check_stop_and_lock("ingest")
        self.check_scope_stop_and_lock(("ingest", "remember"))

    def test_a_hand_run_repo_prints_the_default_roads_line_without_its_second_sentence(self):
        """C-356. Drives `ingest --repo` under an announced default, with no session named.

        The short line ends at "from the keychain." in each of its three
        forms. `login` is named once at most, and never on the refusal's line.
        """

        self.check_hand_run("ingest")

    def test_an_ingest_prints_the_whole_line_where_the_cli_can_see_the_default_and_the_short_one_where_it_cannot(
        self,
    ):
        """C-356. Drives `ingest --repo --session-id` over each state of the session's record.

        A record that holds the repository under `org_default` keeps the whole
        line. A record that is gone, and one that names another repository, give
        the short line. A run with no `--repo` resolved the default itself.
        """

        self.check_session_record("ingest")
        with self.subTest(tool="ingest", case="no --repo"):
            self.check_resolved_default("ingest")

    def test_a_sweep_under_default_prints_the_whole_line(self):
        """C-356. Drives `ingest --sweep --under-default`, which a hook passes with its session."""

        mount = self.default_mount([refused_with(EXPIRED_CODE), {}])
        self.session_record(mount, "main-session")
        sweep = self.home / "sweep"
        sweep.mkdir()
        (sweep / "sa.jsonl").write_text(
            json.dumps(row("sa-1", "user", "one")) + "\n", encoding="utf-8"
        )
        before = len(self.shim.deletes())
        self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--under-default",
                "--session-id",
                "main-session",
                "--sweep",
                str(sweep),
            ]
        )
        self.assert_arm_line(self.last_err, EXPIRED_DEFAULT_LINE.format(repo=REPO), mount, before)

    def test_a_mint_refused_401_inside_the_arm_is_relayed_with_the_remedy_and_writes_no_stop(self):
        """G-e. Drives the arm's mint under the sign-in token, refused with each code.

        The sign-in token was refused, so `login` is the repair. The mint's
        refusal is the run's one line, and no stop is written.
        """

        for code in (EXPIRED_CODE, "invalid_token"):
            with self.subTest(code=code):
                message = "The sign-in is no longer good."
                mount = self.start(
                    {
                        "initialize": [refused_with(EXPIRED_CODE), {}],
                        MINT: fakes.http_answer(401, {"error": {"code": code, "message": message}}),
                    }
                )
                self.hold(mount, OLD_SECRET)
                self.stop_path().unlink(missing_ok=True)
                status, out, err = self.run_cli(self.commands(REPO)["ingest"])
                self.assertEqual((status, out), (cli.EXIT_API, ""), err)
                self.assertEqual(
                    self.said(err), [f"{refusal_text(code, message)} {LOGIN_REMEDY}"], err
                )
                self.assertFalse(self.stops(mount), "the refused mint wrote a stop")

    def test_the_default_roads_line_says_the_token_was_refused(self):
        """C-351. Drives the default road's delete for `ingest` and `remember`.

        The line is the after-bytes of D152, and no stderr line says the token
        had expired. A refusal other than an expiry takes the same line when
        the arm answers its code. The file road's line stays as it was.
        """

        with self.subTest(constant="EXPIRED_DEFAULT_LINE"):
            self.assertEqual(cli.EXPIRED_DEFAULT_LINE, EXPIRED_DEFAULT_LINE)
        self.check_default_line("ingest")
        self.check_default_line("remember")
        with self.subTest(code="missing_scope"):
            mount = self.default_mount([{}])
            mount.script["remember"] = fakes.refusal(
                "missing_scope", "This token lacks the `write` scope."
            )
            code, _, err = self.run_cli(self.commands(None)["remember"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(self.said(err)[-1], EXPIRED_DEFAULT_LINE.format(repo=REPO), err)
            self.assertNotIn("had expired", err)
            self.assertIsNone(self.held(mount), "the refused token is still held")
        with self.subTest(road="the file road"):
            mount = self.road(FILE_ROAD, [refused_with(EXPIRED_CODE), {}])
            code, _, err = self.run_cli(self.commands(REPO)["ingest"])
            self.assertEqual(code, 0, err)
            self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])


class FileDefaultMintTests(ExpiryRoadTestCase):
    """F-l (a) to (l), Task 2.1. A `.semanticly` file that names the default too, and the capture mint under it.

    No `list_repos` request is sent in any subtest. The deferrals to Task 4's
    round are (d), the `signed_out` half of (h) and the second half of (i).
    """

    def test_an_ingest_refused_expired_under_a_file_that_names_the_default_replaces_its_token(self):
        """F-l (a). Drives `ingest` under each default basis."""

        self.check_replaced("ingest")

    def test_a_first_mint_for_a_transcript_a_sweep_and_a_fact_goes_ahead_with_no_read_before_it(
        self,
    ):
        """F-l (b). Drives the three captures with no token held, under each default basis."""

        for tool in ("transcript", "sweep", "remember"):
            self.check_first_mint(tool)

    def test_no_token_is_deleted_or_minted_where_the_arm_does_not_answer(self):
        """F-l (c), (e), (f) and (g). Drives the floor, a stop, `invalid_token`, the variable and Cowork."""

        def stop_then_refuse(holder):
            def answer(_):
                self.plant_stop(holder["mount"])
                return refused_with(EXPIRED_CODE)

            return answer

        cases = ("the floor", "a stop", "invalid_token", "SEMANTICLY_TOKEN", "Cowork")
        for name in cases:
            with self.subTest(case=name):
                self.stop_path().unlink(missing_ok=True)
                holder = {}
                code = "invalid_token" if name == "invalid_token" else EXPIRED_CODE
                initialize = stop_then_refuse(holder) if name == "a stop" else refused_with(code)
                mount = self.file_default(initialize)
                holder["mount"] = mount
                argv = self.commands(REPO)["ingest"]
                if name == "the floor":
                    self.mint_times(mount, time.time() - 60)
                elif name == "SEMANTICLY_TOKEN":
                    os.environ["SEMANTICLY_TOKEN"] = ENV_SECRET
                    self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                elif name == "Cowork":
                    argv = [*argv, "--surface", "cowork"]
                before = len(self.shim.deletes())
                status, _, err = self.run_cli(argv)
                self.assertEqual(status, cli.EXIT_API, err)
                self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_sign_in_the_server_refuses_is_refused_at_the_mint_with_the_remedy(self):
        """F-l (h), without its `signed_out` half, which is Task 4's. The run sends that one request."""

        mount = self.file_default(
            held=None,
            script={
                MINT: fakes.http_answer(
                    401,
                    {
                        "error": {
                            "code": "invalid_token",
                            "message": "The sign-in is no longer good.",
                        }
                    },
                )
            },
        )
        self.plant_level()
        status, out, err = self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ]
        )
        self.assertEqual((status, out), (cli.EXIT_API, ""), err)
        self.assertEqual(
            self.said(err),
            [f"{refusal_text('invalid_token', 'The sign-in is no longer good.')} {LOGIN_REMEDY}"],
            err,
        )
        self.assertEqual(self.sequence(mount), ["mint"], "a request went ahead of the mint")
        self.assertFalse(self.stops(mount), "the refused mint wrote a stop")

    def test_while_a_mint_wait_stands_nothing_is_deleted_and_no_mint_is_sent(self):
        """F-l (d), deferred from Task 2.1 to Task 4. Drives the arm under a file that names the default too.

        The wait is each of the two kinds, so the line is the first or the
        failed one. The token stays and the call is not sent again.
        """

        for why, template in ((None, MINT_WAITING), ("failed", MINT_WAITING_FAILED)):
            with self.subTest(why=why):
                mount = self.file_default(refused_with(EXPIRED_CODE))
                self.plant_wait(mount, 600, why)
                before = len(self.shim.deletes())
                mount.requests.clear()
                status, _, err = self.run_cli(self.commands(REPO)["ingest"])
                self.assertEqual(status, cli.EXIT_API, err)
                self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.said(err)[-1], template.format(repo=REPO, minutes=10))
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_sign_in_the_server_refuses_opens_signed_out_at_the_capture_mint(self):
        """F-l (h), the `signed_out` half deferred to Task 4. The `401` is the first refusal under a dead sign-in."""

        mount = self.file_default(
            held=None,
            script={
                MINT: fakes.http_answer(
                    401,
                    {
                        "error": {
                            "code": "invalid_token",
                            "message": "The sign-in is no longer good.",
                        }
                    },
                )
            },
        )
        self.plant_level()
        self.run_cli(
            [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ]
        )
        self.assertEqual(self.sequence(mount), ["mint"])
        self.assertEqual(len(self.signed_out_entries(mount)), 1, "no `signed_out` entry was opened")

    def test_after_a_mint_that_failed_inside_the_arm_the_wait_and_signed_out_hold_the_next_runs(
        self,
    ):
        """F-l (i), second half, deferred to Task 4. Drives the arm's mint into a `503`, a `401` and a dropped connection.

        After each the keychain holds no token and no stop is written. After
        the `503` and the drop the next transcript, sweep and `remember` send
        no request and print `ac-cli-mint-waiting-failed`. After the `401`
        they send none and print `ac-cli-mint-signed-out`. The next `recall`
        goes under the sign-in and sends no mint. With the sign-in refused
        too, that `recall` is refused at `initialize` and no request holds its query.
        """

        failures = {
            "503": (
                fakes.http_answer(503, {"error": {"code": "unavailable", "message": "Try again."}}),
                MINT_WAITING_FAILED.replace("{minutes}", "5"),
            ),
            "401": (
                fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}}),
                MINT_SIGNED_OUT,
            ),
            "a dropped connection": (fakes.reset(), MINT_WAITING_FAILED.replace("{minutes}", "5")),
        }
        for name, (failure, line) in failures.items():
            with self.subTest(mint=name):
                for leftover in ("conditions.json", "mint-times.json"):
                    (self.home / leftover).unlink(missing_ok=True)
                self.plant_level()
                mount = self.file_default([refused_with(EXPIRED_CODE), {}], script={MINT: failure})
                status, _, _ = self.run_cli(self.commands(REPO)["ingest"])
                self.assertNotEqual(status, 0)
                self.assertIsNone(self.held(mount), "the keychain holds a token")
                self.assertFalse(self.stops(mount), "the failed mint wrote a stop")
                for label, argv in (
                    (
                        "transcript",
                        [
                            "ingest",
                            "--repo",
                            REPO,
                            "--session-id",
                            SESSION,
                            "--transcript",
                            str(self.transcript),
                        ],
                    ),
                    ("sweep", self.sweep_argv()),
                    ("remember", self.commands(REPO)["remember"]),
                ):
                    mount.requests.clear()
                    self.run_cli(argv)
                    self.assertEqual(mount.requests, [], label)
                    self.assertEqual(self.said(self.last_err)[-1], line.format(repo=REPO), label)
                mount.requests.clear()
                code, _, err = self.run_cli(self.commands(REPO)["recall"])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.mints(mount), [])
                self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {UNSCOPED_SECRET}"])
        with self.subTest(sign_in="refused too"):
            mount = self.file_default(refused_with(EXPIRED_CODE), held=None)
            self.plant_signed_out(mount)
            mount.requests.clear()
            status, _, err = self.run_cli(self.commands(REPO)["recall"])
            self.assertNotEqual(status, 0, err)
            self.assertEqual(
                [sent for sent in mount.wire() if b"refunds" in sent.blob()],
                [],
                "a request held the query",
            )

    def test_a_refusal_of_missing_scope_or_wrong_repo_is_replaced_once_the_tuple_holds_it(self):
        """F-l (j). Drives `403 missing_scope` and `403 wrong_repo` with `EXPIRED_TOKEN_CODES` patched."""

        for code in ("missing_scope", "wrong_repo"):
            with self.subTest(code=code), expiry_codes(EXPIRED_CODE, "missing_scope", "wrong_repo"):
                refused = fakes.http_answer(403, {"error": {"code": code, "message": "Refused."}})
                mount = self.file_default([refused, {}])
                before = len(self.shim.deletes())
                status, _, err = self.run_cli(self.commands(REPO)["ingest"])
                self.assertEqual(status, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
                self.assertEqual(len(self.shim.deletes()), before + 1)
                self.assertEqual(self.sequence(mount), ["mint", "ingest"])

    def test_a_recall_refused_no_such_repo_at_the_call_is_not_sent_again_when_the_mint_fails(self):
        """F-l (k), as the owner's B81 rules it (statement 65). Drives a `recall` refused `no_such_repo`, then a mint answered `503`.

        The query left the machine once. The run relays the mint's own line,
        which is the whole of stderr, and the mint wrote the wait.
        """

        with expiry_codes(EXPIRED_CODE, "no_such_repo"):
            mount = self.file_default(
                script={
                    "recall": [fakes.mcp_no_such_repo(), fakes.tool_result("", RECALL_BODY)],
                    MINT: fakes.http_answer(
                        503, {"error": {"code": "unavailable", "message": "Try again."}}
                    ),
                }
            )
            status, out, err = self.run_cli(self.commands(REPO)["recall"])
        self.assertEqual((status, out), (cli.EXIT_API, ""), err)
        self.assertEqual(
            self.said(err), ["semanticly: 503 unavailable \N{EM DASH} Try again."], err
        )
        left = [sent for sent in mount.wire() if b"refunds" in sent.blob()]
        self.assertEqual(len(left), 1, "the query left the machine more than once")
        self.assert_wait(mount, 300, "failed")

    def test_an_unannounced_default_gets_the_lookup_alone_though_a_file_project_holds_its_token(
        self,
    ):
        """F-l (l). Drives a session start in a folder with no file, under an unannounced default R.

        The keychain holds R's token from a file project. The run sends the
        lookup and nothing more, so no `{}` call, no mint and no recall goes
        under that token.
        """

        (self.project / ".semanticly").unlink(missing_ok=True)
        mount = self.start({}, resolved=ORG_DEFAULT, repo_token=True, bind=None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["resolve-repo", "--session=l-1"]), 0)
        self.assertEqual(self.tool_names(mount), ["list_repos"])
        self.assertEqual(self.mints(mount), [])
        self.assertEqual([r for r in mount.requests if r["path"].endswith("/provision")], [])


class MissingScopeArmTests(ExpiryRoadTestCase):
    """C-272, Task 7. A write refused `403 missing_scope` under the keychain's token takes the expiry arm of §5.2.

    The unpatched tuple answers it. The refusal is a tool error at the call, after
    the fact or the file went, as the server sends it.
    """

    SCOPE = refusal("missing_scope", "This token lacks the `write` scope.")
    HELD_LINE = (
        "semanticly: Semantic.ly refused the token this computer holds for `{repo}`, "
        "so nothing was saved."
    )

    def accepted_fact(self) -> dict:
        return fakes.tool_result(
            "F-9 fact:f9f9f9",
            {"written": [{"id": "F-9", "sha": "f9f9f9"}], "branch": "agent/claude-code/ci"},
        )

    def test_a_missing_scope_on_a_write_re_mints_once(self):
        """C-272. Drives `remember` and a prepared-slice upload refused `missing_scope` at the call.

        On the file road the arm deletes, mints once with nothing ahead of it and sends the
        write again under the new token. A file that names the default too does the same
        and prints `ac-cli-token-replaced`. Under a default the arm deletes and mints
        nothing. A resend refused again sends no second mint. A `remember` refused inside
        the floor keeps the token, writes the record, and the next one sends nothing under it.
        """

        for tool in ("remember", "ingest"):
            with self.subTest(road="a file", tool=tool):
                mount = self.start(
                    {
                        tool: [
                            self.SCOPE,
                            self.accepted_fact()
                            if tool == "remember"
                            else fakes.tool_result("Accepted.", ACCEPTED),
                        ]
                    }
                )
                self.hold(mount, OLD_SECRET)
                before = len(self.shim.deletes())
                code, _, err = self.run_cli(self.commands(REPO)[tool])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
                self.assertEqual(len(self.shim.deletes()), before + 1)
                [mint] = self.mints(mount)
                self.assertEqual(mint["body"], {"repo": REPO})
                self.assertEqual(self.sequence(mount), [tool, "mint", tool])
                self.assertEqual(
                    self.bearers(mount, tool), [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"]
                )
                self.assertEqual(self.held(mount), REPO_SECRET)
        for basis in self.DEFAULTS:
            with self.subTest(road="a file that names the default too", basis=basis["repo_basis"]):
                mount = self.file_default(
                    script={"remember": [self.SCOPE, self.accepted_fact()]}, basis=basis
                )
                before = len(self.shim.deletes())
                code, _, err = self.run_cli(self.commands(REPO)["remember"])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
                self.assertEqual(len(self.shim.deletes()), before + 1)
                self.assertEqual(len(self.mints(mount)), 1)
                self.assertEqual(self.sequence(mount), ["remember", "mint", "remember"])
                self.assertEqual(self.held(mount), REPO_SECRET)
        with self.subTest(road="an announced default"):
            mount = self.default_mount([{}])
            mount.script["remember"] = self.SCOPE
            before = len(self.shim.deletes())
            code, _, err = self.run_cli(self.commands(None)["remember"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(len(self.shim.deletes()), before + 1, "the token was not deleted")
            self.assertEqual(self.mints(mount), [], "a mint was sent under a default")
            self.assertIsNone(self.held(mount))
        with self.subTest(road="a file", resend="refused again"):
            mount = self.start({"remember": [self.SCOPE, self.SCOPE]})
            self.hold(mount, OLD_SECRET)
            code, _, err = self.run_cli(self.commands(REPO)["remember"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(len(self.mints(mount)), 1, "a second token was requested")
        with self.subTest(road="a file", token="minted inside the floor"):
            mount = self.start({"remember": self.SCOPE})
            self.hold(mount, OLD_SECRET)
            (self.home / "mint-times.json").write_text(
                json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
            )
            before = len(self.shim.deletes())
            code, _, err = self.run_cli(self.commands(REPO)["remember"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(self.mints(mount), [], "a mint went inside the floor")
            self.assertEqual(
                len(self.shim.deletes()), before, "the token was deleted inside the floor"
            )
            self.assertEqual(self.held(mount), OLD_SECRET)
            self.assertIn(self.said(err)[-1], floor_refused_lines(REPO, 60, 62), err)
            mount.requests.clear()
            mount.script["remember"] = self.accepted_fact()
            code, _, err = self.run_cli(self.commands(REPO)["remember"])
            under = [
                r
                for r in mount.requests
                if r["headers"].get("authorization") == f"Bearer {OLD_SECRET}"
            ]
            self.assertEqual(under, [], "the next remember went under the refused token")
            self.assertIn(self.HELD_LINE.format(repo=REPO), self.said(err), err)
            self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_floor_that_keeps_a_token_refused_missing_scope_says_the_server_refused_it(self):
        """Q2. A `remember` refused `missing_scope` for a token recorded a minute old keeps it.

        The run's last line is `FLOOR_REFUSED_LINE`, which says Semantic.ly refused the token
        and holds no word of an expiry. A `token_expired` refusal keeps the bytes of
        `EXPIRY_FLOOR_LINE` (`check_floor`).
        """

        mount = self.start({"remember": self.SCOPE})
        self.hold(mount, OLD_SECRET)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
        )
        code, _, err = self.run_cli(self.commands(REPO)["remember"])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.mints(mount), [], "a mint went inside the floor")
        self.assertEqual(self.held(mount), OLD_SECRET)
        self.assertIn(self.said(err)[-1], floor_refused_lines(REPO, 60, 62), err)
        self.assertNotIn("had expired", err)


class MintWaitTests(ExpiryRoadTestCase):
    """Task 4, §5.3 steps 1 to 8. What a mint that failed writes, and what the roads do under it."""

    OTHER = "acme/other"

    def limited(self, seconds: object = None, header: str | None = None) -> dict:
        body = {"error": {"code": "rate_limited", "message": "Too many tokens were requested."}}
        if seconds is not None:
            body["retry_after_seconds"] = seconds
        return fakes.http_answer(429, body, {"Retry-After": header} if header else None)

    def capture_run(self, mount: fakes.FakeMount) -> tuple[int, str, str]:
        self.record_level(mount)
        mount.requests.clear()
        return self.ingest_transcript()

    def second_project_runs(self, mount: fakes.FakeMount, line: str) -> None:
        """An upload, a sweep and a `remember` for another repository send nothing and end on `line`."""

        (self.project / ".semanticly").write_text(self.OTHER + "\n", encoding="utf-8")
        sweep = self.home / "sweep"
        sweep.mkdir(exist_ok=True)
        (sweep / "sa.jsonl").write_text(
            json.dumps(row("sa-1", "user", "one")) + "\n", encoding="utf-8"
        )
        for label, argv in (
            ("upload", self.commands(self.OTHER)["ingest"]),
            ("sweep", ["ingest", "--repo", self.OTHER, "--sweep", str(sweep)]),
            ("remember", self.commands(self.OTHER)["remember"]),
        ):
            with self.subTest(second_project=label):
                mount.requests.clear()
                self.run_cli(argv)
                self.assertEqual(mount.requests, [], f"the {label} sent a request")
                self.assertEqual(self.said(self.last_err)[-1], line.format(repo=self.OTHER))

    def test_a_429_on_a_mint_writes_the_wait_from_the_body_then_the_header(self):
        """C-262. Drives the capture mint into a `429` that names its seconds in the body, in the header, or as a date.

        The body wins over the header. With no number in the body the header
        gives whole seconds, and a date-form header gives the default.
        """

        cases = {
            "the body": (self.limited(45, "99"), 45),
            "the header": (self.limited(None, "120"), 120),
            "a date-form header": (self.limited(None, "Wed, 21 Oct 2026 07:28:00 GMT"), 300),
        }
        for name, (answer, seconds) in cases.items():
            with self.subTest(wait=name):
                mount = self.start({MINT: answer})
                code, out, err = self.capture_run(mount)
                self.assertNotEqual(code, 0, err)
                self.assert_wait(mount, seconds, None)

    def test_no_hook_road_mints_while_the_wait_stands(self):
        """C-263. Drives the capture mint, the expiry arm and the start run under a standing wait.

        Each sends no mint and ends on `ac-cli-mint-waiting`. A wait that a 5xx
        or a missing answer wrote ends on `ac-cli-mint-waiting-failed` in its
        place. The arm deletes nothing. A file with no `wait_why` entry reads
        as the first.
        """

        for why, template in ((None, MINT_WAITING), ("failed", MINT_WAITING_FAILED)):
            line = template.format(repo=REPO, minutes=10)
            with self.subTest(road="the capture mint", why=why):
                mount = self.start()
                self.plant_wait(mount, 600, why)
                code, out, err = self.capture_run(mount)
                self.assertEqual(mount.requests, [], "a request was sent")
                self.assertEqual(self.said(err)[-1], line)
            with self.subTest(road="the expiry arm", why=why):
                mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
                self.hold(mount, OLD_SECRET)
                self.plant_wait(mount, 600, why)
                before = len(self.shim.deletes())
                code, out, err = self.run_cli(self.commands(REPO)["ingest"])
                self.assertEqual(len(self.shim.deletes()), before, "the arm deleted a token")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.said(err)[-1], line)
                self.assertEqual(self.held(mount), OLD_SECRET)
            with self.subTest(road="the start run", why=why):
                mount = self.under_default()
                self.plant_wait(mount, 600, why)
                mount.requests.clear()
                _, err = self.start_run(f"c263-{why}")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.said(err), [line])

    def test_a_wait_never_passes_an_hour_and_defaults_to_five_minutes(self):
        """C-266. Drives a `429` whose number is above 3,600, absent, zero, negative or a boolean."""

        cases = {
            "above an hour": (7200, 3600),
            "no number": (None, 300),
            "zero": (0, 300),
            "a negative": (-5, 300),
            "a boolean": (True, 300),
        }
        for name, (number, seconds) in cases.items():
            with self.subTest(number=name):
                mount = self.start({MINT: self.limited(number)})
                self.capture_run(mount)
                self.assert_wait(mount, seconds, None)

    def test_a_mint_that_met_a_5xx_or_no_answer_writes_the_wait(self):
        """C-341, capture mint. Drives each failure step 7 names, then a second project and the wait's end.

        Each writes the wait with `wait_why` `failed` and no stop. The next
        upload, sweep and `remember` in a second project send no mint and end
        on `ac-cli-mint-waiting-failed`. After the wait's end the next run mints.
        """

        gone = {"error": {"code": "unavailable", "message": "Try again."}}
        cases = {
            "a 503 with Retry-After 120": (
                fakes.http_answer(503, gone, {"Retry-After": "120"}),
                120,
            ),
            "a 503 with none": (fakes.http_answer(503, gone), 300),
            "a 503 with Retry-After 7200": (
                fakes.http_answer(503, gone, {"Retry-After": "7200"}),
                3600,
            ),
            "a reset connection": (fakes.reset(), 300),
            "a 408": (
                fakes.http_answer(408, {"error": {"code": "request_timeout", "message": "Slow."}}),
                300,
            ),
            "an answer with no token": (fakes.http_answer(201, {"repo": REPO}), 300),
        }
        for name, (answer, seconds) in cases.items():
            with self.subTest(failure=name):
                mount = self.start({MINT: [answer, mint_answer()]})
                self.capture_run(mount)
                self.assert_wait(mount, seconds, "failed")
                self.second_project_runs(
                    mount, MINT_WAITING_FAILED.replace("{minutes}", str(self.minutes(seconds)))
                )
                self.plant_wait(mount, -5, "failed")
                (self.project / ".semanticly").write_text(REPO + "\n", encoding="utf-8")
                mount.requests.clear()
                code, _, err = self.ingest_transcript()
                self.assertEqual(code, 0, err)
                self.assertEqual(self.sequence(mount)[0], "mint", "no mint after the wait's end")
                self.shim.forget("semanticly", self.account(mount))
        with self.subTest(failure="a request the run's own deadline cut off"), mint_deadline(2.0):
            mount = self.start({MINT: fakes.stalled(mint_answer())})
            self.capture_run(mount)
            self.assert_wait(mount, 300, "failed")

    def test_a_mint_answered_with_a_refused_redirect_or_an_unusable_answer_writes_the_wait(self):
        """L1, capture road. Drives a mint answered `302` and one whose answer `http.client` cannot read.

        Each is no answer, so each writes the wait for 300 seconds with
        `wait_why` `failed` and no stop. The next run sends nothing and ends
        on `ac-cli-mint-waiting-failed`.
        """

        cases = {
            "a refused redirect": fakes.http_answer(
                302, None, {"Location": "http://elsewhere.test/mint"}
            ),
            "an unusable answer": fakes.http_answer(
                201, {"repo": REPO}, {"Transfer-Encoding": "chunked"}
            ),
        }
        for name, answer in cases.items():
            with self.subTest(answer=name):
                mount = self.start({MINT: answer})
                self.capture_run(mount)
                self.assert_wait(mount, 300, "failed")
                mount.requests.clear()
                code, _, err = self.ingest_transcript()
                self.assertEqual(mount.requests, [], "the next run sent a request")
                self.assertEqual(
                    self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5)
                )

    def test_no_token_is_left_in_any_file_under_the_home_by_a_refused_or_limited_mint(self):
        """T1. Drives a mint refused `401` and one refused `429`, then reads every file under the home.

        `conditions.json`, `mint-times.json` and every other file hold neither
        the sign-in token nor the repository's.
        """

        refused = fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}})
        for name, answer in (("a 401", refused), ("a 429", self.limited(60))):
            with self.subTest(mint=name):
                mount = self.start({MINT: answer})
                self.capture_run(mount)
                for path in self.home.rglob("*"):
                    if path.is_file():
                        data = path.read_bytes()
                        for secret in (UNSCOPED_SECRET, REPO_SECRET):
                            self.assertNotIn(secret.encode(), data, f"a token is in {path.name}")

    def test_a_wait_whose_end_lies_past_the_cap_lapses_within_an_hour(self):
        """§5.3 step 2, "never later than 3,600 seconds". Drives a wait ending 1e9 and 1e300 seconds ahead.

        Such an end can come from a clock that was ahead or from a hand edit.
        The next hook road must not be held past 3,600 seconds from its read.
        Either it sends its mint, or it says at most 60 minutes and the file
        holds an end no later than 3,600 seconds ahead. The plan does not say
        which, so the test pins neither.
        """

        for seconds in (1e9, 1e300):
            with self.subTest(end=f"{seconds:g} seconds ahead"):
                mount = self.start()
                self.plant_wait(mount, seconds, "failed")
                code, out, err = self.capture_run(mount)
                if self.mints(mount):
                    continue
                said = self.said(err)[-1]
                self.assertLessEqual(int(said.rsplit("about ", 1)[1].split(" ", 1)[0]), 60)
                end, _ = self.read_wait(mount)
                self.assertTrue(
                    end is None or end <= time.time() + 3600 + 15,
                    "the wait still ends past the cap, so it never lapses",
                )

    def test_a_mint_that_was_never_sent_writes_no_wait(self):
        """C-341. Drives a lock that another run holds, and a keychain read that failed ahead of the mint."""

        with self.subTest(never_sent="a lock not had"), mint_deadline(1.0):
            mount = self.start()
            self.record_level(mount)
            self.plant_lock()
            self.ingest_transcript()
            self.assertEqual(self.mints(mount), [])
            self.assertIsNone(self.read_wait(mount)[0], "a wait was written")
        with self.subTest(never_sent="a keychain read that failed"):
            (self.home / "mint.lock").unlink(missing_ok=True)
            mount = self.start()
            self.record_level(mount)
            self.shim.answer_read(self.account(mount), 1, "locked")
            self.addCleanup(self.shim.answer_read, None)
            self.ingest_transcript()
            self.assertEqual(self.mints(mount), [])
            self.assertIsNone(self.read_wait(mount)[0], "a wait was written")

    def test_a_default_road_arm_deletes_under_a_wait_and_ends_on_the_short_line(self):
        """C-354, under a mint wait. Drives the default road with the repository the newest default.

        The upload and the `remember` delete the token and send nothing after
        the refusal. `recall` deletes it too. No line of the wait prints. With
        a newer default announced the line carries the remedy.
        """

        for form in ("alone", "plain"):
            for tool in ("ingest", "remember", "recall"):
                with self.subTest(tool=tool, form=form):
                    mount = self.under_default(held=OLD_SECRET, form=form)
                    mount.script["initialize"] = [refused_with(EXPIRED_CODE), {}]
                    self.plant_wait(mount, 600, "failed")
                    before = len(self.shim.deletes())
                    self.run_cli(self.commands(REPO)[tool])
                    expected = HAND_ALONE if form == "alone" else HAND_PLAIN
                    self.assert_arm_line(self.last_err, expected, mount, before)
                    self.assertNotIn("Requests start again", self.last_err)

    def test_a_file_road_arm_deletes_nothing_under_a_wait(self):
        """C-354, under a mint wait on the file road. The arm deletes nothing and the wait's line ends the run."""

        mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
        self.hold(mount, OLD_SECRET)
        self.plant_wait(mount, 600, None)
        before = len(self.shim.deletes())
        self.run_cli(self.commands(REPO)["ingest"])
        self.assertEqual(len(self.shim.deletes()), before)
        self.assertEqual(self.said(self.last_err)[-1], MINT_WAITING.format(repo=REPO, minutes=10))


class SignedOutTests(ExpiryRoadTestCase):
    """Task 4, §5.3 steps 9, 10, 13 and 14. A mint refused `401` opens `signed_out`, and `login` ends it."""

    def refused_mint(self, code: str) -> dict:
        return fakes.http_answer(
            401, {"error": {"code": code, "message": "The sign-in is refused."}}
        )

    def test_a_mint_refused_401_opens_signed_out_and_no_hook_road_mints(self):
        """C-342, the capture road. Drives a capture mint refused `401` with each code.

        The run sends exactly the mint and prints its refusal with the remedy.
        It writes an `open` entry with `told_at` null and no stop and no wait.
        After it an upload, a sweep and a `remember`, for this repository and
        for a second one, send nothing and end on `ac-cli-mint-signed-out`.
        """

        for code_name in ("invalid_token", "token_expired"):
            with self.subTest(code=code_name):
                (self.home / "conditions.json").unlink(missing_ok=True)
                (self.project / ".semanticly").write_text(REPO + "\n", encoding="utf-8")
                mount = self.start({MINT: self.refused_mint(code_name)})
                self.record_level(mount)
                mount.requests.clear()
                code, out, err = self.ingest_transcript()
                self.assertEqual(
                    self.said(err),
                    [f"{refusal_text(code_name, 'The sign-in is refused.')} {LOGIN_REMEDY}"],
                    err,
                )
                self.assertEqual(self.sequence(mount), ["mint"], "the run sent more than its mint")
                entries = self.signed_out_entries(mount)
                self.assertEqual(len(entries), 1, "no `signed_out` entry was opened")
                self.assertIsNone(entries[0]["told_at"])
                self.assertFalse(self.stops(mount), "the refusal wrote a stop")
                self.assertIsNone(self.read_wait(mount)[0], "the refusal wrote a wait")
                sweep = self.home / "sweep"
                sweep.mkdir(exist_ok=True)
                (sweep / "sa.jsonl").write_text(
                    json.dumps(row("sa-1", "user", "one")) + "\n", encoding="utf-8"
                )
                for repo in (REPO, "acme/other"):
                    (self.project / ".semanticly").write_text(repo + "\n", encoding="utf-8")
                    for label, argv in (
                        ("upload", self.commands(repo)["ingest"]),
                        ("sweep", ["ingest", "--repo", repo, "--sweep", str(sweep)]),
                        ("remember", self.commands(repo)["remember"]),
                    ):
                        with self.subTest(repo=repo, run=label):
                            mount.requests.clear()
                            self.run_cli(argv)
                            self.assertEqual(mount.requests, [])
                            self.assertEqual(
                                self.said(self.last_err)[-1], MINT_SIGNED_OUT.format(repo=repo)
                            )

    def test_a_refusal_under_a_held_token_deletes_nothing_while_signed_out_is_open(self):
        """C-342 and C-354, the file road. Drives an upload refused `token_expired` under an open entry.

        It deletes nothing, sends no mint and no second call, and ends on
        `ac-cli-mint-signed-out` after the refusal, which holds no remedy.
        """

        mount = self.start({"initialize": refused_with(EXPIRED_CODE)})
        self.hold(mount, OLD_SECRET)
        self.plant_signed_out(mount)
        before = len(self.shim.deletes())
        mount.requests.clear()
        code, _, err = self.run_cli(self.commands(REPO)["ingest"])
        self.assertEqual(code, cli.EXIT_API, err)
        said = self.said(err)
        self.assertEqual(said[0], refusal_text(EXPIRED_CODE))
        self.assertEqual(said[-1], MINT_SIGNED_OUT.format(repo=REPO))
        self.assertEqual(len(self.shim.deletes()), before)
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(len(mount.requests), 1, "a second call was sent")
        self.assertEqual(self.held(mount), OLD_SECRET)

    def test_no_arm_deletes_a_token_while_signed_out_is_open_on_the_default_road(self):
        """C-354, the default road. An upload and a `remember` delete nothing, and a `recall` sends no second request.

        `ac-cli-expired-default` is nowhere on stderr. With an entry that
        `login`'s time makes stale, the arm deletes as with no entry.
        """

        for tool in ("ingest", "remember", "recall"):
            with self.subTest(tool=tool):
                mount = self.under_default(held=OLD_SECRET)
                mount.script["initialize"] = [refused_with(EXPIRED_CODE), {}]
                self.plant_signed_out(mount)
                before = len(self.shim.deletes())
                mount.requests.clear()
                self.run_cli(self.commands(REPO)[tool])
                self.assertEqual(len(self.shim.deletes()), before, "the arm deleted a token")
                self.assertNotIn("had been", self.last_err)
                self.assertNotIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), self.last_err)
                self.assertEqual(self.said(self.last_err)[-1], MINT_SIGNED_OUT.format(repo=REPO))
                self.assertEqual(
                    len(
                        [
                            r
                            for r in mount.requests
                            if (r["body"] or {}).get("method") == "initialize"
                        ]
                    ),
                    1,
                    "a second request was sent",
                )
                self.assertEqual(self.held(mount), OLD_SECRET)
        with self.subTest(case="an entry that login's time makes stale"):
            mount = self.under_default(held=OLD_SECRET)
            mount.script["initialize"] = [refused_with(EXPIRED_CODE), {}]
            now = time.time()
            self.plant_signed_out(mount, read_at=now - 100)
            (self.home / "config.json").write_text(
                json.dumps({"username": USERNAME, "signed_in": {self.host_of(mount): now}}),
                encoding="utf-8",
            )
            before = len(self.shim.deletes())
            self.run_cli(self.commands(REPO)["recall"])
            self.assertEqual(len(self.shim.deletes()), before + 1, "a stale entry held the arm")

    def test_a_signed_out_entry_from_before_login_is_ignored_and_removed(self):
        """C-353, the capture road's side. Drives entries by their `read_at` against `signed_in`.

        An entry whose `read_at` is earlier than `signed_in` is ignored, so the
        next run sends its mint. With no `signed_in` an entry with a usable
        `read_at` counts as open, and one with no `read_at`, a boolean or a
        string is ignored. With `signed_in` an hour ahead a new entry is ignored.
        """

        now = time.time()
        cases = {
            "read before login": (now - 50, {"signed_in": "host:now"}, False),
            "read after login": (now, {"signed_in": "host:before"}, True),
            "no signed_in": (now, {}, True),
            "no read_at": (None, {}, False),
            "a boolean read_at": (True, {}, False),
            "a string read_at": ("yesterday", {}, False),
            "signed_in an hour ahead": (now, {"signed_in": "host:ahead"}, False),
        }
        for name, (read_at, config, open_) in cases.items():
            with self.subTest(entry=name):
                mount = self.start()
                self.record_level(mount)
                host = self.host_of(mount)
                times = {"host:now": now, "host:before": now - 500, "host:ahead": now + 3600}
                state = {"username": USERNAME}
                if config:
                    state["signed_in"] = {host: times[config["signed_in"]]}
                (self.home / "config.json").write_text(json.dumps(state), encoding="utf-8")
                entry = {"opened_at": now, "told_at": None}
                if read_at is not None:
                    entry["read_at"] = read_at
                (self.home / "conditions.json").write_text(
                    json.dumps({"open": {host: {"signed_out": entry}}}), encoding="utf-8"
                )
                mount.requests.clear()
                code, _, err = self.ingest_transcript()
                if open_:
                    self.assertEqual(self.mints(mount), [])
                    self.assertEqual(self.said(err)[-1], MINT_SIGNED_OUT.format(repo=REPO))
                else:
                    self.assertEqual(len(self.mints(mount)), 1, err)
                    self.assertNotIn("Semantic.ly refused this computer's sign-in", err)
                    self.assertEqual(
                        self.signed_out_entries(mount),
                        [],
                        "the locked writer left an ignored entry",
                    )
                self.shim.forget("semanticly", self.account(mount))
                (self.home / "conditions.json").unlink(missing_ok=True)


class ConditionsLockTests(ExpiryRoadTestCase):
    """Task 4, §5.3's block "The lock on `conditions.json`". C-349's cases of the capture road."""

    def plant_conditions_lock(
        self, age: float = 0.0, keep_fresh_for: float = 0.0
    ) -> threading.Event:
        """`conditions.lock` as a run that is alive leaves it, `age` seconds old.

        With `keep_fresh_for` a thread touches it every 0.2 seconds for that
        long, as a holder that is working does. The returned event stops it,
        and a test sets it when its case ends, so the thread never touches the
        next case's lock.
        """

        path = self.home / "conditions.lock"
        path.write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time() - age, "nonce": "planted"}),
            encoding="utf-8",
        )
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        stop = threading.Event()
        if keep_fresh_for:
            until = time.monotonic() + keep_fresh_for

            def touch():
                while not stop.is_set() and time.monotonic() < until and path.exists():
                    now = time.time()
                    try:
                        os.utime(path, (now, now))
                    except OSError:
                        return
                    stop.wait(0.2)

            thread = threading.Thread(target=touch, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 5)
            self.addCleanup(stop.set)
        return stop

    def refused_capture(self) -> tuple[fakes.FakeMount, float]:
        """A capture run whose mint is refused `401`, and the seconds it took."""

        mount = self.start({MINT: refused_with("invalid_token")})
        self.record_level(mount)
        started = time.monotonic()
        code, _, err = self.ingest_transcript()
        self.refused_status = code
        return mount, time.monotonic() - started

    def test_conditions_json_is_written_under_its_own_lock(self):
        """C-349. Drives the write that opens `signed_out` against `conditions.lock`.

        No request is sent under the lock, and the lock is gone afterwards. A
        lock another process keeps fresh makes the write give up after about a
        second, with nothing written and nothing printed. A lock 6 seconds old
        is taken over. One 3 seconds old is not.
        """

        with self.subTest(case="no request under the lock"):
            seen = []
            mount = self.start()

            def mint(body):
                seen.append((self.home / "conditions.lock").exists())
                return refused_with("invalid_token")

            mount.script[MINT] = mint
            self.record_level(mount)
            self.ingest_transcript()
            self.assertEqual(seen, [False], "a request was sent under the lock")
            self.assertEqual(len(self.signed_out_entries(mount)), 1)
            self.assertFalse((self.home / "conditions.lock").exists(), "the lock was left behind")
        (self.home / "conditions.json").unlink(missing_ok=True)
        with self.subTest(case="a lock another process keeps fresh"):
            stop = self.plant_conditions_lock(keep_fresh_for=4)
            try:
                mount, took = self.refused_capture()
            finally:
                stop.set()
            self.assertEqual(self.signed_out_entries(mount), [], "the write went ahead")
            self.assertGreater(took, 0.9, "the writer did not wait for the lock")
            self.assertLess(took, 4.0, "the writer waited for the lock past its bound")
            self.assertEqual(self.refused_status, cli.EXIT_API, "the exit code changed")
            (self.home / "conditions.lock").unlink(missing_ok=True)
        with self.subTest(case="a lock 6 seconds old"):
            self.plant_conditions_lock(age=6)
            mount, _ = self.refused_capture()
            self.assertEqual(len(self.signed_out_entries(mount)), 1, "the lock was not taken over")
            self.assertFalse((self.home / "conditions.lock").exists())
        (self.home / "conditions.json").unlink(missing_ok=True)
        with self.subTest(case="a lock that is not stale"):
            # 1 second old, so it is no stale lock even after the writer's one second of waiting.

            self.plant_conditions_lock(age=1)
            mount, _ = self.refused_capture()
            self.assertEqual(
                self.signed_out_entries(mount), [], "a lock that is not stale was taken"
            )
            (self.home / "conditions.lock").unlink(missing_ok=True)

    def test_a_mint_answered_with_a_token_leaves_conditions_json_alone_when_it_holds_no_entry(self):
        """C-349, delete only when present. Drives a mint that succeeds over a file with no `signed_out` entry.

        The file's bytes and its modification time stay, and no lock is taken.
        """

        mount = self.start()
        self.record_level(mount)
        path = self.home / "conditions.json"
        path.write_text(json.dumps({"open": {}, "watch": {}}), encoding="utf-8")
        old = time.time() - 1000
        os.utime(path, (old, old))
        before = path.read_bytes()
        seen = []
        script = mount.script[MINT]

        def mint(body):
            seen.append((self.home / "conditions.lock").exists())
            return script

        mount.script[MINT] = mint
        code, _, err = self.ingest_transcript()
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mtime, old, "the file was rewritten")
        self.assertFalse((self.home / "conditions.lock").exists())


class MintRecordTests(CaptureMintTestCase):
    """What `mint-times.json` may hold. A value that is no usable time reads as no record."""

    def expire_with_record(self, value):
        """An upload refused as expired, for a token whose recorded time is `value`."""

        mount = self.start(
            {
                "ingest": [
                    cursor_answer(None),
                    fakes.http_answer(401, EXPIRED),
                    cursor_answer(None),
                    fakes.tool_result("Accepted.", ACCEPTED),
                ]
            }
        )
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(mount): value}}), encoding="utf-8"
        )
        try:
            code, out, err = self.ingest_transcript()
        except Exception as exc:
            self.fail(f"the run raised {exc!r} for the record {value!r}")
        return mount, code, out, err

    def assert_treated_as_old(self, value) -> None:
        before = len(self.shim.deletes())
        mount, code, out, err = self.expire_with_record(value)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.shim.deletes()), before + 1, "the token was kept")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertNotIn("which is abnormal", err)

    def test_a_huge_integer_in_the_mint_times_reads_as_no_record(self):
        """Item 3. Drives `inside_expiry_floor` with `10**400`, which no float holds."""

        self.assert_treated_as_old(10**400)

    def test_a_future_date_a_string_a_boolean_and_nan_in_the_mint_times_each_read_as_old(self):
        """Item 12. Drives `inside_expiry_floor` with each record that is no past time."""

        cases = {
            "a future time": time.time() + 7200,
            "a string": "yesterday",
            "true": True,
            "NaN": float("nan"),
        }
        for name, value in cases.items():
            with self.subTest(record=name):
                self.assert_treated_as_old(value)


class ExpiryArmTests(CaptureMintTestCase):
    """Task 15.184 step 5 in the arms the transcript test does not reach."""

    def setUp(self):
        super().setUp()
        self.memory = self.home / "projects" / "-Users-someone-app" / "memory"
        self.memory.mkdir(parents=True)
        (self.memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")

    def test_a_sweep_refused_as_expired_remints_once_and_sends_the_refused_session_then_the_rest(
        self,
    ):
        """Drives `ingest_sweep` → `resent_on_expiry` around the first session's `transcript_tail`."""

        for session in ("sa", "sb"):
            (self.home / "sweep").mkdir(exist_ok=True)
            (self.home / "sweep" / f"{session}.jsonl").write_text(
                json.dumps(row(f"{session}-1", "user", "one")) + "\n", encoding="utf-8"
            )
        posts = []

        def ingest(arguments):
            if "slice" not in arguments:
                return cursor_answer(None)
            posts.append(arguments["session_ref"])
            if posts == ["sa"]:
                return fakes.http_answer(401, EXPIRED)
            return fakes.tool_result("Accepted.", ACCEPTED)

        mount = self.start({"ingest": ingest})
        self.hold(mount, OLD_SECRET)
        with expiry_codes(EXPIRED_CODE):
            code, _, err = self.run_cli(
                ["ingest", "--repo", REPO, "--sweep", str(self.home / "sweep")]
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(
            self.sequence(mount),
            ["ingest", "ingest", "mint", "ingest", "ingest", "ingest", "ingest"],
        )
        self.assertEqual(
            [a["session_ref"] for a in self.ingest_arguments(mount)],
            ["sa", "sa", "sa", "sa", "sb", "sb"],
        )
        self.assertEqual(
            self.bearers(mount, "ingest"),
            [f"Bearer {OLD_SECRET}"] * 2 + [f"Bearer {REPO_SECRET}"] * 4,
        )
        self.assertEqual(posts, ["sa", "sa", "sb"])
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_sweep_ends_on_a_code_the_arm_relays(self):
        """C-350, Task 7's subtests for `missing_scope`. Drives `sweep_stops_on` and `resent_on_expiry` over three transcripts.

        The first cursor read is refused as a tool error, which carries no status.
        Where the arm relays, because the token was minted inside the floor, the sweep
        sends no request for the second and third transcripts. Where it re-mints and
        the resend is answered, no refusal escapes and the sweep goes on.
        """

        sweep = self.home / "sweep"
        sweep.mkdir(exist_ok=True)
        for session in ("sa", "sb", "sc"):
            (sweep / f"{session}.jsonl").write_text(
                json.dumps(row(f"{session}-1", "user", "one")) + "\n", encoding="utf-8"
            )
        refused = []

        def ingest(arguments):
            if not refused:
                refused.append(arguments["session_ref"])
                return refusal("missing_scope", "This token lacks the `write` scope.")
            if "slice" not in arguments:
                return cursor_answer(None)
            return fakes.tool_result("Accepted.", ACCEPTED)

        with self.subTest(guard="the tuple names the code"):
            self.assertIn("missing_scope", cli.SWEEP_STOP_CODES)
        with self.subTest(arm="relays inside the floor"):
            mount = self.start({"ingest": ingest})
            self.hold(mount, OLD_SECRET)
            (self.home / "mint-times.json").write_text(
                json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
            )
            code, _, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(
                [a["session_ref"] for a in self.ingest_arguments(mount)],
                ["sa"],
                "the sweep sent a request for a later transcript",
            )
            self.assertEqual(self.mints(mount), [], "a mint went inside the floor")
            self.assertEqual(self.held(mount), OLD_SECRET)
        with self.subTest(arm="re-mints and the sweep goes on"):
            refused.clear()
            (self.home / "mint-times.json").unlink(missing_ok=True)
            mount = self.start({"ingest": ingest})
            self.hold(mount, OLD_SECRET)
            code, _, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
            self.assertEqual(code, 0, err)
            self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
            self.assertEqual(len(self.mints(mount)), 1)
            self.assertEqual(
                [a["session_ref"] for a in self.ingest_arguments(mount)],
                ["sa", "sa", "sa", "sb", "sb", "sc", "sc"],
            )
            self.assertEqual(
                self.bearers(mount, "ingest"),
                [f"Bearer {OLD_SECRET}"] + [f"Bearer {REPO_SECRET}"] * 6,
            )

    def test_a_memory_upload_refused_as_expired_remints_once_and_posts_the_same_slice(self):
        """Drives `ingest_memory` → `resent_on_expiry` around `post_slice`."""

        mount = self.start(
            {"ingest": [fakes.http_answer(401, EXPIRED), fakes.tool_result("Accepted.", ACCEPTED)]}
        )
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        with expiry_codes(EXPIRED_CODE):
            code, _, err = self.run_cli(
                [
                    "ingest",
                    "--repo",
                    REPO,
                    "--session-id",
                    SESSION,
                    "--memory-dir",
                    str(self.memory),
                ]
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(self.sequence(mount), ["ingest", "mint", "ingest"])
        self.assertEqual(
            self.bearers(mount, "ingest"), [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"]
        )
        refused, resent = self.ingest_arguments(mount)
        self.assertEqual(resent, refused, "the same upload was not sent again")
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_prepared_slice_and_a_document_refused_as_expired_each_remint_once_and_post_again(
        self,
    ):
        """Drives `ingest_file` and `ingest_document` → `resent_on_expiry` around `post_slice`."""

        prepared = self.home / "slice.json"
        prepared.write_text(json.dumps(FIXTURE["wire"]), encoding="utf-8")
        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        arms = {
            "--file": ["--session-id", SESSION, "--file", str(prepared)],
            "--kind document": ["--kind", "document", "--file", str(document)],
        }
        for arm, flags in arms.items():
            with self.subTest(arm=arm):
                mount = self.start(
                    {
                        "ingest": [
                            fakes.http_answer(401, EXPIRED),
                            fakes.tool_result("Accepted.", ACCEPTED),
                        ]
                    }
                )
                self.hold(mount, OLD_SECRET)
                deletes = len(self.shim.deletes())
                with expiry_codes(EXPIRED_CODE):
                    code, _, err = self.run_cli(["ingest", "--repo", REPO, *flags])
                self.assertEqual(code, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
                self.assertEqual(len(self.shim.deletes()), deletes + 1)
                self.assertEqual(self.sequence(mount), ["ingest", "mint", "ingest"])
                self.assertEqual(
                    self.bearers(mount, "ingest"), [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"]
                )
                refused, resent = self.ingest_arguments(mount)
                self.assertEqual(resent, refused, "the same post was not sent again")
                self.assertEqual(self.held(mount), REPO_SECRET)


class ExpiryLineTests(CaptureMintTestCase):
    """`ac-cli-token-replaced` is said once the new token is stored, just before the resend.

    The build departs from Task 15.184, which says the line first. Each
    failure before the store therefore says one line, its own, and never
    this one.
    """

    def expire(self, script: dict | None = None, **kwargs):
        """A held token whose upload is refused as expired, run through the transcript arm."""

        mount = self.start(
            {
                "ingest": [
                    cursor_answer(None),
                    fakes.http_answer(401, EXPIRED),
                    cursor_answer(None),
                    fakes.tool_result("Accepted.", ACCEPTED),
                ],
                **(script or {}),
            },
            **kwargs,
        )
        self.hold(mount, OLD_SECRET)
        self.record_level(mount)
        return mount

    def run_expired(self):
        with expiry_codes(EXPIRED_CODE):
            return self.ingest_transcript()

    def assert_one_line_without_the_replaced_line(self, err: str) -> None:
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertNotIn(TOKEN_REPLACED_LINE.format(repo=REPO), err)

    def test_a_delete_that_fails_says_only_the_refusal_and_mints_nothing(self):
        """Drives the arm's `keychain_delete` into a failed exit and into a read-back that finds the token."""

        for name, exit_code in (("an exit of 51", 51), ("a read-back that finds it", 0)):
            with self.subTest(delete=name):
                mount = self.expire()
                self.shim.answer_delete(exit_code, keep=True)
                self.addCleanup(self.shim.answer_delete, None)
                code, out, err = self.run_expired()
                self.assertEqual((code, out), (cli.EXIT_API, ""))
                self.assert_one_line_without_the_replaced_line(err)
                self.assertIn(EXPIRED_CODE, err)
                self.assertEqual(self.sequence(mount), ["ingest", "ingest"])
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_re_mint_under_a_file_that_names_the_default_too_goes_ahead(self):
        """Inverted by A35 and D147. The arm mints under each default basis, with no read of the list."""

        for resolved in (ORG_DEFAULT, MEMBER_DEFAULT):
            with self.subTest(basis=resolved["repo_basis"]):
                mount = self.expire(resolved=resolved)
                code, out, err = self.run_expired()
                self.assertEqual(code, 0, err)
                self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
                self.assertEqual(
                    self.sequence(mount), ["ingest", "ingest", "mint", "ingest", "ingest"]
                )
                self.assertEqual(len(self.mints(mount)), 1)

    def test_a_mint_that_fails_says_only_its_own_failure(self):
        """Moved to the mint with the list read. Drives the arm's mint into a `403 missing_scope`."""

        mount = self.expire(
            {
                MINT: fakes.http_answer(
                    403, {"error": {"code": "missing_scope", "message": "No mint."}}
                )
            }
        )
        code, out, err = self.run_expired()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assert_one_line_without_the_replaced_line(err)
        self.assertIn("missing_scope", err)
        self.assertEqual(self.sequence(mount), ["ingest", "ingest", "mint"])

    def test_a_new_token_that_is_not_stored_says_only_why(self):
        """Drives the arm's store into a refusal and into the lowered `MINT_DEADLINE`."""

        with self.subTest(store="refused"):
            mount = self.expire()
            self.shim.refuse_store()
            self.addCleanup(self.shim.refuse_store, False)
            code, out, err = self.run_expired()
            self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
            self.assertEqual(
                self.said(err), [f"semanticly: {contract.MINT_NOT_STORED.format(repo=REPO)}"]
            )
        with self.subTest(store="late"), mint_deadline(2.0):
            self.shim.refuse_store(False)
            mount = self.expire()
            self.shim.slow_store(10)
            self.addCleanup(self.shim.slow_store, None)
            code, out, err = self.run_expired()
            self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
            self.assertEqual(
                self.said(err), [f"semanticly: {contract.MINT_LATE.format(repo=REPO)}"]
            )
            self.assertEqual(self.sequence(mount), ["ingest", "ingest", "mint"])

    def test_the_expired_line_comes_before_the_resent_calls_own_refusal(self):
        """Drives the resend under the new token into `no_branch`, as question S7's default has it."""

        mount = self.expire(
            {
                "ingest": [
                    cursor_answer(None),
                    fakes.http_answer(401, EXPIRED),
                    refusal("no_branch", CLI_NO_BRANCH),
                ]
            }
        )
        code, out, err = self.run_expired()
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        said = self.said(err)
        self.assertEqual(said[:1], [TOKEN_REPLACED_LINE.format(repo=REPO)], err)
        self.assertEqual(len(said), 2, err)
        self.assertIn("no_branch", said[1])
        self.assertEqual(self.sequence(mount), ["ingest", "ingest", "mint", "ingest"])


class CaptureTokenStepOneTests(CaptureMintTestCase):
    """`capture_token` mints only after `token_for` refuses for want of a repository token."""

    def test_a_corrupt_repository_entry_mints_nothing_and_stays_as_it_was(self):
        """Drives step 1 into `keychain_get`'s "is not a token" refusal."""

        mount = self.start()
        self.record_level(mount)
        self.hold(mount, "not a token")
        code, out, err = self.ingest_transcript()
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(
            self.said(err),
            [
                f"semanticly: The keychain entry for `{REPO}` is not a token. "
                "Run `semanticly login`."
            ],
        )
        self.assertEqual(mount.requests, [])
        self.assertEqual(self.held(mount), "not a token")

    def test_a_repository_token_read_that_never_answers_mints_nothing_and_leaves_the_entry(self):
        """Drives step 1 into a keychain read of the repository's token that outlasts KEYCHAIN_TIMEOUT.

        The unscoped token reads at once, as a macOS item with no access
        prompt does beside one whose prompt waits.
        """

        mount = self.start()
        self.record_level(mount)
        self.hold(mount, OLD_SECRET)
        self.shim.slow_read(self.account(mount), 5)
        self.addCleanup(self.shim.slow_read, None)
        with unittest.mock.patch.object(cli, "KEYCHAIN_TIMEOUT", 1.0):
            code, out, err = self.ingest_transcript()
        self.shim.slow_read(None)
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertEqual(self.mints(mount), [], "a read that never answered was taken as no token")
        self.assertEqual(self.held(mount), OLD_SECRET)
        self.assertEqual(self.ingest_arguments(mount), [])
        self.assertEqual(mount.requests, [])

    def test_a_repository_token_read_the_keychain_refuses_mints_nothing_and_leaves_the_entry(self):
        """Drives step 1 into a read of the repository's token that a locked keychain refuses.

        Only `security` exit 44, or `secret-tool` exit 1 with empty stderr,
        says no entry exists. Each refusal here says something else.
        """

        refusals = {
            "security": (
                51,
                "security: SecKeychainSearchCopyNext: User interaction is not allowed.\n",
            ),
            "secret-tool": (1, "secret-tool: Cannot get secret of a locked object\n"),
        }
        for tool, (exit_code, stderr) in refusals.items():
            with self.subTest(tool=tool):
                if tool == "security" and sys.platform != "darwin":
                    self.skipTest("`security` is the backend on macOS alone")
                if tool == "secret-tool" and sys.platform == "darwin":
                    (self.tools / "security").unlink(missing_ok=True)
                self.assertEqual(Path(cli.keychain_backend()).name, tool)
                mount = self.start()
                self.record_level(mount)
                self.hold(mount, OLD_SECRET)
                self.shim.answer_read(self.account(mount), exit_code, stderr)
                self.addCleanup(self.shim.answer_read, None)
                code, out, err = self.ingest_transcript()
                self.shim.answer_read(None)
                self.assertNotEqual(code, 0, err)
                self.assertEqual(out, "")
                self.assertEqual(len(self.said(err)), 1, err)
                self.assertEqual(mount.requests, [], "a refused read was taken as no token")
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_refused_repository_read_says_the_keychain_did_not_read_the_token_byte_for_byte(self):
        """Drives step 1's strict read into each tool's refusal, then reads its one line."""

        refusals = {
            "security": (51, "security: User interaction is not allowed.\n"),
            "secret-tool": (1, "secret-tool: Cannot get secret of a locked object\n"),
        }
        for tool, (exit_code, stderr) in refusals.items():
            with self.subTest(tool=tool):
                if tool == "security" and sys.platform != "darwin":
                    self.skipTest("`security` is the backend on macOS alone")
                if tool == "secret-tool" and sys.platform == "darwin":
                    (self.tools / "security").unlink(missing_ok=True)
                mount = self.start()
                self.record_level(mount)
                self.hold(mount, OLD_SECRET)
                self.shim.answer_read(self.account(mount), exit_code, stderr)
                self.addCleanup(self.shim.answer_read, None)
                code, _, err = self.ingest_transcript()
                self.shim.answer_read(None)
                self.assertNotEqual(code, 0, err)
                self.assertEqual(
                    self.said(err),
                    [f"semanticly: {contract.KEYCHAIN_NOT_READ.format(tool=tool, repo=REPO)}"],
                )

    def test_a_failed_credential_manager_read_says_it_did_not_read_the_token_byte_for_byte(self):
        """Drives step 1's strict read into `wincred_read` raising KeychainUnread.

        As in `WindowsExpiryDeleteTests`, the backend and the Credential
        Manager calls are patched over a dict, so it runs on every OS.
        """

        mount = self.start()
        target = lambda scope: cli.wincred_target(cli.keychain_account(scope, mount.url))
        store = {target(cli.UNSCOPED): UNSCOPED_SECRET, target(REPO): OLD_SECRET}

        def read(name: str):
            if name == target(REPO):
                raise cli.KeychainUnread()
            return store.get(name)

        for name, value in (
            ("keychain_backend", lambda: cli.WINDOWS_CREDENTIALS),
            ("wincred_read", read),
        ):
            fakes.enter_context(self, unittest.mock.patch.object(cli, name, value))
        self.record_level(mount)
        code, _, err = self.ingest_transcript()
        self.assertNotEqual(code, 0, err)
        self.assertEqual(
            self.said(err),
            [f"semanticly: {contract.CREDENTIAL_MANAGER_NOT_READ.format(repo=REPO)}"],
        )
        self.assertEqual(mount.requests, [])


class CaptureDefaultCheckTests(CaptureMintTestCase):
    def test_a_default_whose_row_has_no_level_is_minted_too(self):
        """Inverted by A35 and D147. No read of the list stands between the file and the mint."""

        rows = [{"repo": REPO, "org": "acme", "slug": "support", "description": "", "held": True}]
        for resolved in (ORG_DEFAULT, MEMBER_DEFAULT):
            with self.subTest(basis=resolved["repo_basis"]):
                mount = self.start(
                    {"list_repos": fakes.tool_result("", {"repos": rows, "resolved": resolved})}
                )
                self.record_level(mount)
                code, out, err = self.ingest_transcript()
                self.assertEqual(code, 0, err)
                self.assertEqual(self.sequence(mount), ["mint", "ingest", "ingest"])
                self.assertEqual(self.held(mount), REPO_SECRET)
                self.shim.forget("semanticly", self.account(mount))


class CaptureMintBoundTests(CaptureMintTestCase):
    def test_a_mint_that_stalls_inside_the_mint_deadline_says_late_writes_the_wait_and_no_stop(
        self,
    ):
        """Drives the capture mint into a stall with `MINT_DEADLINE` lowered, then runs again."""

        with mint_deadline(2.0):
            mount = self.start({MINT: [fakes.stalled(mint_answer()), mint_answer()]})
            self.record_level(mount)
            started = time.monotonic()
            code, out, err = self.ingest_transcript()
            self.assertLess(time.monotonic() - started, 5, "the deadline did not end the run")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(self.said(err), [f"semanticly: {contract.MINT_LATE.format(repo=REPO)}"])
        self.assertEqual(self.sequence(mount), ["mint"])
        self.assertFalse(self.stop_path().exists(), "a late mint wrote a stop")
        self.assertIsNone(self.held(mount))

        # A mint the deadline cut off after it went writes the wait (D150), so the next run waits.

        mount.requests.clear()
        code, _, err = self.ingest_transcript()
        self.assertEqual(mount.requests, [], "the next run sent a request")
        self.assertEqual(self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5))


class WindowsExpiryDeleteTests(CaptureMintTestCase):
    """The arm's delete on the Credential Manager, bounded by `bound_wincred`.

    As in `test_resolve.WindowsKeychainBoundTests`, the backend and the three
    Credential Manager calls are patched over a dict, so it runs on every OS.
    """

    HANG = 6.0

    def test_a_credential_manager_delete_that_hangs_ends_the_arm_at_the_mint_deadline(self):
        """Drives `resent_on_expiry` → `keychain_delete` → `bound_wincred` with `wincred_delete` hung."""

        mount = self.start({"ingest": [cursor_answer(None), fakes.http_answer(401, EXPIRED)]})
        target = lambda scope: cli.wincred_target(cli.keychain_account(scope, mount.url))
        store = {target(cli.UNSCOPED): UNSCOPED_SECRET, target(REPO): OLD_SECRET}
        release = threading.Event()
        self.addCleanup(release.set)

        def delete(name: str) -> bool:
            release.wait(self.HANG)
            store.pop(name, None)
            return True

        def write(name: str, account: str, secret: str) -> bool:
            store[name] = secret
            return True

        for name, value in (
            ("keychain_backend", lambda: cli.WINDOWS_CREDENTIALS),
            ("wincred_read", store.get),
            ("wincred_write", write),
            ("wincred_delete", delete),
        ):
            fakes.enter_context(self, unittest.mock.patch.object(cli, name, value))
        self.record_level(mount)
        started = time.monotonic()
        with mint_deadline(2.0), expiry_codes(EXPIRED_CODE):
            code, out, err = self.ingest_transcript()
        self.assertLess(time.monotonic() - started, 4, "the run waited for the delete")
        self.assertEqual((code, out), (cli.EXIT_API, ""))
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertIn(EXPIRED_CODE, err)
        self.assertEqual(self.sequence(mount), ["ingest", "ingest"])
        self.assertEqual(store[target(REPO)], OLD_SECRET)
        self.assertFalse(self.stop_path().exists())


def answering(arguments):
    """A cursor read answers no cursor, and a post with a slice is accepted."""

    if "slice" not in arguments:
        return cursor_answer(None)
    return fakes.tool_result("Accepted.", ACCEPTED)


class ConcurrentRunsTestCase(CaptureMintTestCase):
    """Runs in their own processes, as hooks start them together.

    Each run is the real CLI file in a child process that shares
    `SEMANTICLY_HOME`, the keychain stand-in and the mount. Where a run must
    give up waiting, the child is a copy whose MINT_DEADLINE is lowered. A
    run held inside its mint is frozen with SIGSTOP, so its process stays
    alive and the outcome turns on the lock's age alone. Nothing here names
    the lock file or reads it.
    """

    SLOW_MINT = 2.0
    DEADLINE = 2.0

    def setUp(self):
        super().setUp()
        self.document = self.home / "runbook.md"
        self.document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")

    def spawn(
        self, *argv: str, cli_path: Path = CLI_PATH, cwd: Path | None = None, **env: str
    ) -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, str(cli_path), *argv],
            env={**os.environ, **env},
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.end, process)
        return process

    @staticmethod
    def end(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=30)

    @staticmethod
    def finish(process: subprocess.Popen) -> tuple[int, str, str]:
        out, err = process.communicate(timeout=60)
        return process.returncode, out, err

    def lowered_cli(self) -> Path:
        """A copy of the CLI whose MINT_DEADLINE is DEADLINE."""

        probe = "MINT_DEADLINE = 10.0\n"
        source = CLI_PATH.read_text(encoding="utf-8")
        self.assertIn(probe, source, "the CLI holds no `MINT_DEADLINE = 10.0`")
        copy = self.home / "lowered" / "semanticly"
        copy.parent.mkdir(exist_ok=True)
        copy.write_text(
            source.replace(probe, f"MINT_DEADLINE = {self.DEADLINE}\n"), encoding="utf-8"
        )
        return copy

    def document_run(self, cli_path: Path) -> subprocess.Popen:
        return self.spawn(
            "ingest",
            "--repo",
            REPO,
            "--kind",
            "document",
            "--file",
            str(self.document),
            cli_path=cli_path,
        )

    def frozen_inside_its_mint(self, mount: fakes.FakeMount, cli_path: Path) -> float:
        """Start a run, freeze it once its mint reaches the mount, and answer when that was."""

        return self.freeze_inside_its_mint(mount, self.document_run(cli_path))

    def freeze_inside_its_mint(self, mount: fakes.FakeMount, held: subprocess.Popen) -> float:
        """Freeze `held` once its mint reaches the mount, and answer when that was."""

        self.await_mint(mount, held)
        seen = time.monotonic()
        os.kill(held.pid, signal.SIGSTOP)
        return seen

    def await_mint(self, mount: fakes.FakeMount, run: subprocess.Popen) -> None:
        """Return once a mint reaches the mount while `run` is still going."""

        until = time.monotonic() + 20
        while not self.mints(mount):
            self.assertLess(time.monotonic(), until, "the first run sent no mint")
            self.assertIsNone(run.poll(), "the first run ended before its mint")
            time.sleep(0.02)


class ConditionsWriterTests(CliTestCase):
    """C-349's cases that call the writer in process, on a copy of the CLI loaded as `load_cli` does.

    The writer is `flush_conditions`, which a run calls once at its end, and
    `queue_signed_out` and `queue_signed_out_close` give it its change. The
    plan names no function, so these tests name the built ones.
    """

    HOST = "127.0.0.1:9"

    def setUp(self):
        super().setUp()
        self.mod = load_cli()
        self.cfg = self.mod.Config(f"http://{self.HOST}")
        self.lock = self.home / "conditions.lock"
        self.path = self.home / "conditions.json"

    def entry_there(self) -> bool:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        scope = (state.get("open") or {}).get(self.HOST)
        return isinstance(scope, dict) and isinstance(scope.get("signed_out"), dict)

    def plant_entry(self, **more) -> None:
        now = time.time()
        self.path.write_text(
            json.dumps(
                {
                    "open": {
                        self.HOST: {
                            "signed_out": {"opened_at": now, "told_at": None, "read_at": now}
                        }
                    },
                    **more,
                }
            ),
            encoding="utf-8",
        )

    def plant_lock(self, age: float = 0.0) -> None:
        self.lock.write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time() - age, "nonce": "planted"}),
            encoding="utf-8",
        )
        stamp = time.time() - age
        os.utime(self.lock, (stamp, stamp))

    def flush(self) -> tuple[float, str, str]:
        """`flush_conditions`, with the seconds it took and what it printed."""

        out, err = io.StringIO(), io.StringIO()
        started = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.mod.flush_conditions()
        return time.monotonic() - started, out.getvalue(), err.getvalue()

    def test_a_hook_roads_write_gives_up_after_one_second_and_says_nothing(self):
        """C-349, the bound. Times the writer in process while another process keeps the lock fresh.

        It gives up between 0.9 and 1.5 seconds, writes nothing and prints
        nothing. The run's own start is not counted.
        """

        self.plant_lock()
        stop = threading.Event()

        def keep_fresh():
            while not stop.wait(0.2):
                now = time.time()
                try:
                    os.utime(self.lock, (now, now))
                except OSError:
                    return

        thread = threading.Thread(target=keep_fresh, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(stop.set)
        self.mod.queue_signed_out(self.cfg, time.time())
        took, out, err = self.flush()
        self.assertGreaterEqual(took, 0.9)
        self.assertLessEqual(took, 1.5)
        self.assertEqual((out, err), ("", ""))
        self.assertFalse(self.entry_there(), "the write went ahead")

    def test_a_conditions_lock_goes_stale_after_five_seconds_and_a_mint_lock_after_twenty(self):
        """C-349, the stale ages. A lock 6 seconds old is taken over for `conditions.lock` and not for `mint.lock`."""

        mint = self.home / "mint.lock"
        mint.write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time() - 6, "nonce": "planted"}),
            encoding="utf-8",
        )
        old = time.time() - 6
        os.utime(mint, (old, old))
        with self.assertRaises(self.mod.MintLockLate):
            self.mod.take_mint_lock(mint, time.monotonic() + 0.5)
        self.assertTrue(mint.exists(), "a `mint.lock` 6 seconds old was taken over")
        self.plant_lock(age=6)
        self.mod.take_mint_lock(self.lock, time.monotonic() + 0.5, self.mod.CONDITIONS_LOCK_STALE)
        self.assertTrue(self.lock.exists())

    def test_a_holder_slowed_past_the_stale_age_skips_its_write_and_leaves_the_new_holders_lock(
        self,
    ):
        """C-349, the slow holder. The lock is taken over while the writer sits between its read and its write.

        The writer finds the stamp no longer its own. It writes nothing and
        deletes no lock, so the new holder's lock stands.
        """

        self.plant_entry()
        self.mod.queue_signed_out_close(self.cfg)
        real, taken = self.mod.read_state_file, {}

        def slowed(path):
            if "stamp" not in taken:
                # The holder is slowed past 5 seconds, and another run takes the lock over.

                old = time.time() - 6
                os.utime(self.lock, (old, old))
                taken["stamp"] = self.mod.take_mint_lock(
                    self.lock, time.monotonic() + 1, self.mod.CONDITIONS_LOCK_STALE
                )
            return real(path)

        with unittest.mock.patch.object(self.mod, "read_state_file", slowed):
            self.flush()
        self.assertIn("stamp", taken, "the lock was never taken over")
        self.assertTrue(self.lock.exists(), "the slowed holder deleted the new holder's lock")
        self.assertEqual(self.lock.read_text(encoding="utf-8"), taken["stamp"])
        self.assertTrue(self.entry_there(), "the slowed holder wrote its change")

    def test_a_hook_paused_before_it_takes_the_lock_reads_the_file_again_under_it(self):
        """C-349, `login` against a hook. A hook reads the file with `signed_out` open, then `login` deletes the entry.

        The paused hook takes the lock, reads again, and writes nothing of the
        entry it had seen. The key `login`'s write left stays.
        """

        self.plant_entry()
        self.mod.queue_signed_out_close(self.cfg)
        self.assertTrue(self.mod.CONDITION_CHANGES, "the hook queued no change")

        # `login` stores a new sign-in and deletes the entry, and another run adds a key.

        self.path.write_text(json.dumps({"open": {}, "watch": {"kept": 1}}), encoding="utf-8")
        self.flush()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(self.entry_there(), "the hook wrote the entry back")
        self.assertEqual(
            state.get("watch"), {"kept": 1}, "the hook wrote its stale copy of the file"
        )
        self.assertFalse(self.lock.exists(), "the lock was left behind")


class SignedOutRaceTests(ConcurrentRunsTestCase, ExpiryRoadTestCase):
    """C-353, the race and its other order. `login`'s time and the entry's `read_at`.

    The tests write `signed_in` into `config.json` where `login` would, which
    is what the gate reads. `test_login.py` holds that `login` writes it.
    """

    def entries(self, mount: fakes.FakeMount) -> list:
        try:
            state = json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        host = urllib.parse.urlsplit(mount.url).netloc
        scope = (state.get("open") or {}).get(host)
        entry = scope.get("signed_out") if isinstance(scope, dict) else None
        return [entry] if isinstance(entry, dict) else []

    def sign_in_at(self, mount: fakes.FakeMount, when: float) -> None:
        host = urllib.parse.urlsplit(mount.url).netloc
        state = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        state["signed_in"] = {host: when}
        (self.home / "config.json").write_text(json.dumps(state), encoding="utf-8")

    def test_a_signed_out_entry_from_a_hook_that_read_the_old_sign_in_is_ignored(self):
        """C-353, the race. A hook reads the sign-in token and sends its mint, and `login` stores a new one.

        The server then answers the held mint `401`, and the hook writes its
        entry with a `read_at` earlier than `signed_in`. The next runs send
        their mint, and none prints the signed-out line.
        """

        release, reached = threading.Event(), threading.Event()
        mount = self.start()

        def mint(body):
            reached.set()
            release.wait(30)
            return refused_with("invalid_token")

        mount.script[MINT] = mint
        self.record_level(mount)
        run = self.spawn(
            "ingest", "--repo", REPO, "--session-id", SESSION, "--transcript", str(self.transcript)
        )
        self.assertTrue(reached.wait(30), "the hook's mint never reached the mount")
        self.sign_in_at(mount, time.time())
        release.set()
        self.finish(run)
        mount.script[MINT] = mint_answer()
        for label, argv in (
            ("upload", self.commands(REPO)["ingest"]),
            ("remember", self.commands(REPO)["remember"]),
        ):
            with self.subTest(next_run=label):
                self.shim.forget("semanticly", self.account(mount))
                mount.requests.clear()
                code, _, err = self.run_cli(argv)
                self.assertEqual(len(self.mints(mount)), 1, err)
                self.assertNotIn("Semantic.ly refused this computer's sign-in", err)
        self.assertEqual(self.entries(mount), [], "an ignored entry stands after a locked write")

    def test_a_refusal_of_a_sign_in_read_after_login_opens_an_entry_the_next_run_honours(self):
        """C-353, the other order. A run that reads the token after `login` and is refused `401` writes a standing entry."""

        mount = self.start({MINT: refused_with("invalid_token")})
        self.record_level(mount)
        self.sign_in_at(mount, time.time() - 5)
        self.ingest_transcript()
        entries = self.entries(mount)
        self.assertEqual(len(entries), 1, "no `signed_out` entry was opened")
        entry = entries[0]
        host = urllib.parse.urlsplit(mount.url).netloc
        signed_in = json.loads((self.home / "config.json").read_text(encoding="utf-8"))[
            "signed_in"
        ][host]
        self.assertGreaterEqual(entry["read_at"], signed_in)
        mount.requests.clear()
        self.ingest_transcript()
        self.assertEqual(mount.requests, [], "the next run sent a request")


class ConcurrentMintTests(ConcurrentRunsTestCase):
    """Capture runs in their own processes, as PreCompact and SessionEnd start them together."""

    def assert_late_and_nothing_sent(self, mount: fakes.FakeMount, cli_path: Path) -> None:
        """A run that finds the mint held ends MINT_LATE, mints nothing and writes no stop."""

        started = time.monotonic()
        code, out, err = self.finish(self.document_run(cli_path))
        self.assertEqual(self.said(err), [f"semanticly: {contract.MINT_LATE.format(repo=REPO)}"])
        self.assertLess(
            time.monotonic() - started, self.DEADLINE + 4, "the wait outlasted the mint window"
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(out, "")
        self.assertEqual(len(self.mints(mount)), 1, "a run minted while another held the mint")
        self.assertFalse(self.stops(mount), "a run that waited wrote a stop")
        self.assertIsNone(self.held(mount))
        self.assertEqual(self.ingest_arguments(mount), [])

    def test_two_capture_runs_started_together_mint_once_and_both_upload_under_that_token(self):
        """Drives `ingest --transcript` and `ingest --memory-dir` at once against a slow mint."""

        tokens: list[str] = []
        count = threading.Lock()

        def slow_mint(body):
            time.sleep(self.SLOW_MINT)
            with count:
                tokens.append(f"slt_repo_race{len(tokens)}_00112233445566778899aabb")
                token = tokens[-1]
            return fakes.http_answer(201, {**mint_answer()["body"], "token": token})

        mount = self.start({MINT: slow_mint, "ingest": answering})
        self.record_level(mount)
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")
        runs = [
            self.spawn(
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ),
            self.spawn(
                "ingest", "--repo", REPO, "--session-id", SESSION, "--memory-dir", str(memory)
            ),
        ]
        results = [self.finish(run) for run in runs]
        self.assertEqual(len(self.mints(mount)), 1, f"each run minted its own token: {results}")
        for code, _, err in results:
            self.assertEqual(code, 0, err)
        self.assertEqual(self.held(mount), tokens[0])
        self.assertFalse(self.stops(mount), "a run wrote a mint stop")
        self.assertEqual(set(self.bearers(mount, "ingest")), {f"Bearer {tokens[0]}"})
        posts = [a for a in self.ingest_arguments(mount) if "slice" in a]
        self.assertEqual(
            sorted(a["source_surface"] for a in posts), ["claude-code", "claude-code-memory"]
        )

    def test_a_run_that_finds_the_mint_held_past_its_window_says_late_and_writes_no_stop(self):
        """Drives a run while another, frozen inside its mint, holds the mint."""

        lowered = self.lowered_cli()
        mount = self.start(
            {MINT: [fakes.stalled(mint_answer()), mint_answer()], "ingest": answering}
        )
        self.frozen_inside_its_mint(mount, lowered)
        self.assert_late_and_nothing_sent(mount, lowered)

    def test_a_mint_held_longer_than_twice_the_deadline_is_taken_over_and_the_run_uploads(self):
        """Drives a run after the frozen holder's lock passes 2 x MINT_DEADLINE.

        A run inside the window ends late first, which shows the lock was
        held and makes the later mint a takeover.
        """

        lowered = self.lowered_cli()
        mount = self.start(
            {MINT: [fakes.stalled(mint_answer()), mint_answer()], "ingest": answering}
        )
        seen = self.frozen_inside_its_mint(mount, lowered)
        self.assert_late_and_nothing_sent(mount, lowered)
        stale = seen + 2 * self.DEADLINE + 1.0
        while time.monotonic() < stale:
            time.sleep(0.05)
        code, out, err = self.finish(self.document_run(lowered))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.mints(mount)), 2, "the stale holder's mint was not taken over")
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertFalse(self.stops(mount))
        self.assertEqual(self.bearers(mount, "ingest"), [f"Bearer {REPO_SECRET}"])


class StartMintLockTests(ConcurrentRunsTestCase):
    """Session-start runs mint under the lock that capture runs take (commit cb6e9a3).

    A start run mints only under an announced default and sends nothing under
    a `.semanticly`, so it runs in `elsewhere`, a project with no file. A
    capture run mints only under the file, so it runs in `project`. Both share
    the config folder, the keychain stand-in and the mount, as two sessions
    on one machine do.
    """

    START_TOKEN = "slt_repo_start0_00112233445566778899aabb"

    def setUp(self):
        super().setUp()
        self.elsewhere = self.home / "elsewhere"
        self.elsewhere.mkdir()

    def default_mount(self, mint, *, level: str = "write") -> fakes.FakeMount:
        """A mount whose `list_repos` names REPO as the organization default at `level`."""

        mount = self.start(
            {
                MINT: mint,
                f"POST {PROVISION_PATH}": bound_answer(),
                "ingest": answering,
                "list_repos": fakes.repos_answer(rows_at(level), ORG_DEFAULT),
            }
        )
        self.announce(mount, variant="read" if level == "read" else "write")
        return mount

    def start_run(self, session: str, **env: str) -> subprocess.Popen:
        return self.spawn(
            "resolve-repo",
            f"--session={session}",
            cwd=self.elsewhere,
            CLAUDE_PROJECT_DIR=str(self.elsewhere),
            **env,
        )

    def slow_mint(self, tokens: list[str]):
        """A mint that answers after SLOW_MINT with a new token each time, kept in `tokens`."""

        count = threading.Lock()

        def mint(body):
            time.sleep(self.SLOW_MINT)
            with count:
                tokens.append(f"slt_repo_start{len(tokens)}_00112233445566778899aabb")
                token = tokens[-1]
            return fakes.http_answer(201, {**mint_answer()["body"], "token": token})

        return mint

    @staticmethod
    def provision_bearers(mount: fakes.FakeMount) -> set[str]:
        return {
            r["headers"]["authorization"]
            for r in mount.requests
            if r["path"].endswith("/provision")
        }

    def assert_no_false_refusal(self, *streams: str) -> None:
        for err in streams:
            self.assertNotIn(KEYCHAIN_REFUSED.strip(), err, "a stored token was called unstored")
            self.assertNotIn("did not store", err)

    def test_a_start_run_and_a_capture_run_started_together_mint_once_and_share_its_token(self):
        """Drives `repository_token` → `start_mint` beside `capture_mint`, one lock between them.

        The capture run starts once the start run's mint is on the wire, so it
        finds the lock held and waits. A default that names the repository
        keeps a capture run from minting it, so without the lock it would end
        with no token.
        """

        tokens: list[str] = []
        mount = self.default_mount(self.slow_mint(tokens))
        self.record_level(mount)
        start = self.start_run("s-start")
        self.await_mint(mount, start)
        capture = self.spawn(
            "ingest", "--repo", REPO, "--session-id", SESSION, "--transcript", str(self.transcript)
        )
        start_code, start_out, start_err = self.finish(start)
        code, out, err = self.finish(capture)
        self.assertEqual(start_code, 0, start_err)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.mints(mount)), 1, f"the runs minted {tokens}")
        self.assertEqual(self.held(mount), tokens[0])
        self.assertFalse(self.stops(mount), "a run wrote a mint stop")
        self.assert_no_false_refusal(start_err, err)
        self.assertEqual(json.loads(start_out)["provision"]["status"], "bound")
        self.assertEqual(set(self.bearers(mount, "ingest")), {f"Bearer {tokens[0]}"})

    def test_two_start_runs_started_together_mint_once_and_both_provision_under_its_token(self):
        """Drives `repository_token` → `start_mint` in two sessions that start at once."""

        tokens: list[str] = []
        mount = self.default_mount(self.slow_mint(tokens))
        runs = [self.start_run("s-one"), self.start_run("s-two")]
        results = [self.finish(run) for run in runs]
        self.assertEqual(len(self.mints(mount)), 1, f"each run minted its own token: {results}")
        self.assertEqual(self.held(mount), tokens[0])
        self.assertFalse(self.stops(mount), "a run wrote a mint stop")
        for code, out, err in results:
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["provision"]["status"], "bound")
        self.assert_no_false_refusal(*(err for _, _, err in results))
        self.assertEqual(self.provision_bearers(mount), {f"Bearer {tokens[0]}"})

    def assert_late_start(self, level: str, status: str) -> None:
        """A start run that finds the mint held past its deadline says so and sends no mint."""

        mount = self.default_mount([fakes.stalled(mint_answer()), mint_answer()], level=level)
        self.freeze_inside_its_mint(mount, self.start_run("s-holder"))
        started = time.monotonic()
        code, out, err = self.finish(self.start_run("s-late", SEMANTICLY_START_CAP="4"))
        self.assertLess(time.monotonic() - started, 4, "the run outlasted its cap")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [contract.MINT_LOCK_TIMED_OUT.format(repo=REPO)])
        self.assertEqual(json.loads(out)["provision"]["status"], status)
        self.assertEqual(len(self.mints(mount)), 1, "the late run sent a mint")
        self.assertFalse(self.stops(mount), "the late run wrote a mint stop")
        self.assertIsNone(self.held(mount))
        self.assertEqual(self.provision_bearers(mount), set())

    def test_a_start_run_that_cannot_take_the_lock_by_its_deadline_is_unanswered(self):
        """Drives `start_provision`'s MintLockLate arm for a writer."""

        self.assert_late_start("write", "unanswered")

    def test_a_reader_whose_start_run_cannot_take_the_lock_by_its_deadline_is_a_reader(self):
        """Drives `start_provision`'s MintLockLate arm for a reader."""

        self.assert_late_start("read", "reader")


class MintLockContentsTests(ConcurrentRunsTestCase):
    """What the mint's lock file holds while its run has a token in hand."""

    STORE_WAIT = 3.0

    def test_the_lock_file_holds_no_token_while_its_run_mints_and_stores(self):
        """Reads the lock of a document upload in its own process at its mint and in its store.

        At the mint the run holds the unscoped token, and in the stalled
        store it holds the minted one.
        """

        lock = self.home / cli.MINT_LOCK
        seen: dict[str, bytes | None] = {}

        def mint(body):
            seen["at the mint"] = lock.read_bytes() if lock.exists() else None
            return mint_answer()

        mount = self.start({MINT: mint, "ingest": answering})
        self.shim.slow_store(self.STORE_WAIT, account=self.account(mount))
        self.addCleanup(self.shim.slow_store, None)
        run = self.document_run(CLI_PATH)
        self.await_mint(mount, run)
        time.sleep(self.STORE_WAIT / 3)
        self.assertIsNone(run.poll(), "the run ended before its store")
        seen["in the store"] = lock.read_bytes() if lock.exists() else None
        code, _, err = self.finish(run)

        self.assertEqual(code, 0, err)
        self.assertEqual(self.held(mount), REPO_SECRET)
        for moment, content in seen.items():
            with self.subTest(moment=moment):
                self.assertIsNotNone(content, f"no lock file {moment}")
                for secret in (UNSCOPED_SECRET, REPO_SECRET):
                    self.assertNotIn(secret.encode(), content)
                self.assertNotIn(b"slt_", content)
        self.assertFalse(lock.exists(), "the run left its lock")


class MintLockWindowsRaceTests(CliTestCase):
    """The mint's lock against the refusals Windows gives a file whose delete is pending.

    The POSIX stand-ins cannot make Windows' sharing rules, so each test
    drives `mint_lock` in process with `os.open`, `Path.exists` or
    `Path.unlink` refusing on the lock file alone, in the order Windows
    refuses. Every other file goes through untouched. The create tests read
    `sys.platform` as Windows', because the CLI retries a refused create there
    alone.
    """

    REAL_OPEN = staticmethod(os.open)
    REAL_EXISTS = staticmethod(Path.exists)
    REAL_UNLINK = staticmethod(Path.unlink)

    def lock_path(self) -> Path:
        return cli.config_home() / cli.MINT_LOCK

    def refusing_create(self, times: int):
        """`os.open` refusing the lock's exclusive create `times` times, as a pending delete does."""

        refused = [0]

        def fake(path, flags, *args, **kwargs):
            if Path(path).name == cli.MINT_LOCK and flags & os.O_EXCL and refused[0] < times:
                refused[0] += 1
                raise PermissionError(13, "Access is denied", str(path))
            return self.REAL_OPEN(path, flags, *args, **kwargs)

        return unittest.mock.patch.object(cli.os, "open", side_effect=fake)

    def exists_answering(self, *answers):
        """`Path.exists` on the lock answering `answers` in turn, an exception raised, then the truth."""

        left = list(answers)

        def fake(path, *args, **kwargs):
            if path.name == cli.MINT_LOCK and left:
                answer = left.pop(0)
                if isinstance(answer, BaseException):
                    raise answer
                return answer
            return self.REAL_EXISTS(path, *args, **kwargs)

        return unittest.mock.patch.object(Path, "exists", autospec=True, side_effect=fake)

    def refusing_delete(self, times: int):
        """`Path.unlink` refusing the lock's delete `times` times, as an open handle does."""

        refused = [0]

        def fake(path, *args, **kwargs):
            if path.name == cli.MINT_LOCK and refused[0] < times:
                refused[0] += 1
                raise PermissionError(13, "Access is denied", str(path))
            return self.REAL_UNLINK(path, *args, **kwargs)

        return unittest.mock.patch.object(Path, "unlink", autospec=True, side_effect=fake)

    @staticmethod
    def on_windows():
        """`sys.platform` read as Windows', where a refused create means a pending delete."""

        return unittest.mock.patch.object(cli.sys, "platform", "win32")

    def assert_had(self, wait: float = 2.0) -> None:
        """The lock is had within `wait` seconds."""

        try:
            with cli.mint_lock(time.monotonic() + wait):
                pass
        except (cli.CliError, OSError) as exc:
            self.fail(f"the lock was not had: {exc!r}")

    def test_a_lock_create_refused_while_no_file_is_there_is_retried_and_the_lock_is_had(self):
        """Drives `take_mint_lock`'s PermissionError arm with `exists()` False, B24 §5."""

        with self.on_windows(), self.refusing_create(1), self.exists_answering(False):
            self.assert_had()

    def test_a_lock_create_refused_while_the_check_for_the_file_fails_is_retried_and_the_lock_is_had(
        self,
    ):
        """Drives `take_mint_lock`'s PermissionError arm with `exists()` raising, B24 §5."""

        with (
            self.on_windows(),
            self.refusing_create(1),
            self.exists_answering(PermissionError(13, "Access is denied")),
        ):
            self.assert_had()

    def test_a_release_whose_delete_is_refused_twice_still_frees_the_lock_for_the_next_run(self):
        """Drives `mint_lock`'s release with the delete refused twice, B24 §6.2.

        A lock left behind is fresh, so the next run would wait it out.
        """

        with self.refusing_delete(2):
            self.assert_had()
        self.assert_had(0.5)

    def test_a_stale_lock_whose_delete_is_refused_twice_is_still_taken_over(self):
        """Drives `take_over_stale` with the delete refused twice, B24 §6.2.

        `mint_lock`'s own wait tries the takeover again on its next poll, so
        the takeover's retry shows only here.
        """

        path = self.lock_path()
        path.write_text("a lock left by a run that stopped", encoding="utf-8")
        old = time.time() - 3 * cli.MINT_DEADLINE
        os.utime(path, (old, old))
        with self.refusing_delete(2):
            cli.take_over_stale(path)
        self.assertFalse(path.exists(), "the stale lock was kept")


@unittest.skipIf(sys.platform == "win32", "a read-only folder is a POSIX permission")
@unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root writes a read-only folder")
class LockCreateRefusedTests(CaptureMintTestCase):
    """A config folder that refuses the lock's create on POSIX (fix round 3, H3).

    The folder is made read-only before the run, so the refusal is the
    filesystem's own. A run says "Could not write" at once and waits for no
    lock, because only Windows refuses a create for a pending delete.
    """

    def read_only_home(self) -> None:
        self.home.chmod(0o555)
        self.addCleanup(self.home.chmod, 0o700)

    def assert_could_not_write(self, err: str) -> None:
        [line] = self.said(err)
        lock = self.home / cli.MINT_LOCK
        self.assertTrue(line.startswith(f"semanticly: Could not write {lock}: "), line)
        self.assertNotIn("lock on token requests", err)
        self.assertNotIn(contract.MINT_LATE.format(repo=REPO), err)

    def test_a_capture_run_whose_lock_create_is_refused_says_could_not_write_at_once(self):
        """Drives `capture_mint` → `take_mint_lock` into a create the read-only folder refuses."""

        mount = self.start({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
        document = self.project / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        self.read_only_home()
        started = time.monotonic()
        with mint_deadline(2.0):
            code, out, err = self.run_cli(
                ["ingest", "--repo", REPO, "--kind", "document", "--file", str(document)]
            )
        elapsed = time.monotonic() - started
        self.assert_could_not_write(err)
        self.assertLess(elapsed, 1.5, "the run waited for the lock")
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(self.ingest_arguments(mount), [])

    def test_a_start_run_whose_lock_create_is_refused_says_could_not_write_and_mints_nothing(self):
        """Drives `repository_token` → `mint_lock` into a create the read-only folder refuses."""

        mount = self.start(
            {f"POST {PROVISION_PATH}": bound_answer()}, resolved=ORG_DEFAULT, bind=None
        )
        self.announce(mount)
        (self.home / "checkpoints").mkdir()
        os.environ["SEMANTICLY_START_CAP"] = "3"
        self.addCleanup(os.environ.pop, "SEMANTICLY_START_CAP", None)
        self.read_only_home()
        started = time.monotonic()
        code, out, err = self.run_cli(["resolve-repo", "--session=h3-start"])
        elapsed = time.monotonic() - started
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1, out)
        self.assert_could_not_write(err)
        self.assertLess(elapsed, 1.5, "the run waited for the lock")
        self.assertNotIn(contract.MINT_LOCK_TIMED_OUT.format(repo=REPO), err)
        self.assertEqual(self.mints(mount), [])


class MintRefusalStopTests(CaptureMintTestCase):
    """What a mint the server answers with a failure leaves for the next run (fix round 1, F3)."""

    def test_a_mint_refused_with_a_4xx_writes_the_stop_relays_the_refusal_and_the_next_run_sends_nothing(
        self,
    ):
        """Drives `request_repo_token` into a 403 and a 404, then runs again."""

        for status, code_name in ((403, "insufficient_level"), (404, "not_found")):
            with self.subTest(status=status):
                message = f"Refused with {status}."
                mount = self.start(
                    {
                        MINT: fakes.http_answer(
                            status, {"error": {"code": code_name, "message": message}}
                        )
                    }
                )
                self.record_level(mount)
                code, out, err = self.ingest_transcript()
                self.assertEqual((code, out), (cli.EXIT_API, ""))
                [line] = self.said(err)
                self.assertIn(code_name, line)
                self.assertIn(message, line)
                self.assertTrue(self.stops(mount), "a refused mint wrote no stop")

                mount.requests.clear()
                code, out, err = self.ingest_transcript()
                self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                self.assertIn(NO_REPO_TOKEN, err)
                self.assertEqual(mount.requests, [], "a run after a refused mint sent a request")

    def test_a_mint_refused_with_a_401_or_408_writes_no_stop_and_the_next_run_sends_no_mint(self):
        """C-267, changed by the owner's item 5. Drives `mint_or_stop` over a `401` and a `408`, then runs again.

        Neither writes a stop. After the `401` the next run sends no mint and
        ends on `ac-cli-mint-signed-out`. After the `408` it sends none until
        the wait ends, and ends on `ac-cli-mint-waiting-failed`. The `429`
        subtest is C-263's.
        """

        for status, code_name in ((401, "invalid_token"), (408, "request_timeout")):
            with self.subTest(status=status):
                refused = fakes.http_answer(
                    status, {"error": {"code": code_name, "message": f"Refused with {status}."}}
                )
                mount = self.start({MINT: [refused, mint_answer()]})
                self.record_level(mount)
                code, out, err = self.ingest_transcript()
                self.assertNotEqual(code, 0, err)
                self.assertEqual(out, "")
                [line] = self.said(err)
                self.assertIn(code_name, line)
                self.assertFalse(self.stops(mount), f"a {status} wrote a stop")
                self.assertIsNone(self.held(mount))
                self.assertEqual(self.ingest_arguments(mount), [])

                mount.requests.clear()
                code, out, err = self.ingest_transcript()
                self.assertEqual(mount.requests, [], "the next run sent a request")
                if status == 401:
                    self.assertEqual(self.said(err)[-1], MINT_SIGNED_OUT.format(repo=REPO))
                else:
                    self.assertEqual(
                        self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5)
                    )

    def test_a_mint_that_fails_with_a_5xx_or_a_reset_writes_no_stop_and_the_next_run_sends_no_mint(
        self,
    ):
        """Drives `request_repo_token` into a 503 and into a reset connection, then runs again.

        Each writes the wait, so the next run sends no mint and says why.
        """

        unavailable = fakes.http_answer(
            503, {"error": {"code": "unavailable", "message": "Try again."}}
        )
        for name, failure in (("503", unavailable), ("reset", fakes.reset())):
            with self.subTest(failure=name):
                mount = self.start({MINT: [failure, mint_answer()]})
                self.record_level(mount)
                code, out, _ = self.ingest_transcript()
                self.assertNotEqual(code, 0)
                self.assertEqual(out, "")
                self.assertFalse(self.stops(mount), f"a {name} wrote a stop")
                self.assertIsNone(self.held(mount))

                mount.requests.clear()
                code, _, err = self.ingest_transcript()
                self.assertEqual(mount.requests, [], "the next run sent a request")
                self.assertEqual(
                    self.said(err)[-1], MINT_WAITING_FAILED.format(repo=REPO, minutes=5)
                )


class LocalChecksBeforeTheMintTests(CaptureMintTestCase):
    """A run that fails a check on this machine sends nothing, the mint included (fix round 1, F4)."""

    def assert_nothing_sent(self, mount: fakes.FakeMount, code: int, out: str, err: str) -> None:
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertEqual(mount.requests, [], "a run that failed a local check sent a request")
        self.assertIsNone(self.held(mount))

    def test_a_missing_transcript_sends_nothing(self):
        """Drives `ingest_transcript` with the transcript gone, under the file with no token."""

        mount = self.start()
        self.record_level(mount)
        self.transcript.unlink()
        self.assert_nothing_sent(mount, *self.ingest_transcript())

    def test_an_unreadable_prepared_slice_sends_nothing(self):
        """Drives `ingest_file` with a `--file` that does not read."""

        mount = self.start()
        self.assert_nothing_sent(
            mount,
            *self.run_cli(
                [
                    "ingest",
                    "--repo",
                    REPO,
                    "--session-id",
                    SESSION,
                    "--file",
                    str(self.home / "missing.json"),
                ]
            ),
        )

    def test_an_unreadable_document_sends_nothing(self):
        """Drives `ingest_document` with a `--file` that does not read."""

        mount = self.start()
        self.assert_nothing_sent(
            mount,
            *self.run_cli(
                [
                    "ingest",
                    "--repo",
                    REPO,
                    "--kind",
                    "document",
                    "--file",
                    str(self.home / "missing.md"),
                ]
            ),
        )


class TransportResetTests(CaptureMintTestCase):
    """A connection reset mid-call ends the run in one line (fix round 1, F6)."""

    def test_an_upload_whose_connection_resets_ends_in_one_could_not_reach_line_with_no_traceback(
        self,
    ):
        """Drives the real CLI file into a post the mount resets, with the repository's token held."""

        mount = self.start({"ingest": [cursor_answer(None), fakes.reset()]}, repo_token=True)
        self.record_level(mount)
        result = subprocess.run(
            [
                sys.executable,
                str(CLI_PATH),
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ],
            env=dict(os.environ),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        [line] = [line for line in result.stderr.splitlines() if line.strip()]
        self.assertTrue(
            line.startswith(f"semanticly: Could not reach {cli.safe_url(mount.url)}: "), line
        )
        self.assertEqual(len(self.ingest_arguments(mount)), 2, "the post was never sent")

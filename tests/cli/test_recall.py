"""Tests for `semanticly recall` over the MCP `recall` tool.

Each test runs `main` against `fakes.FakeMount`, which records every
`tools/call`, so the arguments asserted are the ones that crossed the wire.
The session file is produced by earlier recalls in the same test, except
where the file itself is the input under test.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest.mock
import urllib.parse
from pathlib import Path

import contract
import fakes
from test_ingest import (
    DEFAULT_ROAD,
    ENV_TOKEN_REFUSED,
    EXPIRED,
    EXPIRED_CODE,
    EXPIRED_DEFAULT_LINE,
    FILE_ROAD,
    HAND_ALONE,
    HAND_PLAIN,
    LOGIN_REMEDY,
    MINT,
    OLD_SECRET,
    TOKEN_REPLACED_LINE,
    USERNAME,
    CaptureMintTestCase,
    ConcurrentRunsTestCase,
    ExpiryRoadTestCase,
    expiry_codes,
    floor_lines,
    mint_deadline,
    refused_with,
    refusal_text,
)
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET, McpTestCase
from test_resolve import ORG_DEFAULT, DefaultTestCase, mint_answer
from test_semanticly import REPO_ROOT, cli

REPO = "acme/support"


def line(sha: str, layer: str = "semantic", label: str | None = None) -> dict:
    """One `/context` line as the server prints it."""

    return {
        "n": 1,
        "layer": layer,
        "label": label or layer,
        "display_id": "F-1",
        "sha": sha,
        "body": f"fact {sha}",
        "repo": REPO,
    }


def context(lines: list[dict], level: str = "write") -> dict:
    """A `/context` body, the structured content `recall` relays verbatim."""

    text = "\n".join(row["body"] for row in lines)
    return {
        "lines": lines,
        "text": text,
        "level": level,
        "recent_writes": {
            "awaiting_review": 0,
            "waiting_on_quota": 0,
            "open_proposals": 0,
            "url": "",
        },
    }


def standing(*shas: str) -> list[dict]:
    return [line(sha, "standing", "standing") for sha in shas]


def semantic(*shas: str) -> list[dict]:
    return [line(sha) for sha in shas]


class RecallTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.fake = self.mount({"recall": fakes.tool_result("", context([]))})
        os.environ["SEMANTICLY_API_URL"] = self.fake.url
        os.environ["SEMANTICLY_TOKEN"] = "slt_test"

    def answer(self, body: dict) -> None:
        """What the next `recall` answers."""

        self.fake.script["recall"] = fakes.tool_result(body["text"], body)

    def recall(self, *flags: str, body: dict | None = None, repo: str = REPO):
        if body is not None:
            self.answer(body)
        return self.run_cli(["recall", "--repo", repo, *flags])

    def sent(self, index: int = -1) -> dict:
        """The arguments of one recorded `tools/call`."""

        calls = [
            r["body"]["params"]
            for r in self.fake.requests
            if r["method"] == "POST" and r["body"].get("method") == "tools/call"
        ]
        self.assertEqual(calls[index]["name"], "recall")
        return calls[index]["arguments"]

    def session_file(self, session: str = "s1") -> dict:
        path = cli.injected_path(session)
        return json.loads(path.read_text(encoding="utf-8"))


class RecallArgumentTests(RecallTestCase):
    def test_recall_always_sends_standing(self):
        """Drives `cmd_recall` → `recall_arguments` → `mcp_call`, with and without the flag."""

        code, _, err = self.recall("refunds")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent(), {"repo": REPO, "query": "refunds", "standing": False})

        code, _, err = self.recall("--standing")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent(), {"repo": REPO, "standing": True})

    def test_recall_sends_no_withdrawn_argument(self):
        """Drives `recall_arguments` with every flag, and `build_parser`'s refusals."""

        code, _, err = self.recall(
            "--ref", "v1.4", "--token-budget", "600", "--session", "s1", "refunds"
        )
        self.assertEqual(code, 0, err)
        arguments = self.sent()
        self.assertEqual(
            set(arguments), {"repo", "query", "standing", "ref", "token_budget", "session_ref"}
        )
        self.assertEqual(arguments["ref"], "v1.4")
        self.assertEqual(arguments["token_budget"], 600)
        self.assertEqual(arguments["session_ref"], "s1")
        for withdrawn in ("top_k", "topic", "include_terms"):
            self.assertNotIn(withdrawn, arguments)

        for flag in ("--topic", "--top-k"):
            with self.subTest(flag=flag):
                done = self.run_process(["recall", "--repo", REPO, flag, "3", "q"])
                self.assertEqual(done.returncode, cli.EXIT_USAGE)
                self.assertIn(f"unrecognized arguments: {flag}", done.stderr)


class SessionFileTests(RecallTestCase):
    def test_a_standing_recall_sends_no_exclusions_and_replaces_the_file(self):
        """Drives `session_exclusions`' standing arm and `record_recall`'s replace."""

        self.recall("--session", "s1", "q", body=context(semantic("a1", "b2")))
        self.assertEqual(self.session_file()["fact_ids"], ["a1", "b2"])

        code, _, err = self.recall(
            "--session", "s1", "--standing", body=context(standing("s1") + semantic("c3"))
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn("exclude_facts", self.sent())
        self.assertEqual(
            self.session_file(),
            {"repo": REPO, "level": "write", "standing": ["s1"], "fact_ids": ["c3"]},
        )

    def test_a_later_recall_excludes_standing_then_tail(self):
        """Drives `session_exclusions`' order and `record_recall`'s append."""

        self.recall(
            "--session", "s1", "--standing", body=context(standing("s1", "s2") + semantic("t1"))
        )
        self.recall("--session", "s1", "q", body=context(semantic("t2")))
        self.assertEqual(self.sent()["exclude_facts"], ["s1", "s2", "t1"])

        self.recall("--session", "s1", "q", body=context([]))
        self.assertEqual(self.sent()["exclude_facts"], ["s1", "s2", "t1", "t2"])
        self.assertEqual(self.session_file()["standing"], ["s1", "s2"])

    def test_ids_from_another_repo_are_dropped(self):
        """Drives `session_exclusions`' repo match and `record_recall`'s restart."""

        self.recall("--session", "s1", "--standing", body=context(standing("s1") + semantic("t1")))
        code, _, err = self.recall(
            "--session", "s1", "q", repo="acme/other", body=context(semantic("o1"))
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn("exclude_facts", self.sent())
        self.assertEqual(
            self.session_file(),
            {"repo": "acme/other", "level": "write", "standing": [], "fact_ids": ["o1"]},
        )

    def test_the_tail_drops_oldest_and_standing_never_drops(self):
        """Drives `record_recall`'s tail bound and its one stderr line."""

        held = cli.MAX_SESSION_EXCLUSIONS - 3
        tail = [f"t{i}" for i in range(held + 1)]
        self.recall("--session", "s1", "--standing", body=context(standing("s1", "s2", "s3")))
        code, _, err = self.recall("--session", "s1", "q", body=context(semantic(*tail)))
        self.assertEqual(code, 0, err)
        self.assertEqual(err.count("semanticly:"), 1, err)
        self.assertIn("the 1 oldest", err)

        stored = self.session_file()
        self.assertEqual(stored["standing"], ["s1", "s2", "s3"])
        self.assertEqual(stored["fact_ids"], tail[1:])

        self.recall("--session", "s1", "q", body=context([]))
        self.assertEqual(self.sent()["exclude_facts"], ["s1", "s2", "s3", *tail[1:]])

    def test_standing_past_500_sends_the_newest_500_and_logs_once(self):
        """Drives `session_exclusions`' server cut (Review Focus 5)."""

        ids = [f"s{i}" for i in range(cli.SERVER_MAX_EXCLUSIONS + 100)]
        _, _, err = self.recall(
            "--session", "s1", "--standing", body=context(standing(*ids) + semantic("t1"))
        )
        self.assertEqual(self.session_file()["fact_ids"], [], "the tail empties first")
        self.assertEqual(err.count("semanticly:"), 1, err)
        self.assertEqual(len(self.session_file()["standing"]), len(ids))

        code, _, err = self.recall("--session", "s1", "q", body=context([]))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent()["exclude_facts"], ids[-cli.SERVER_MAX_EXCLUSIONS :])
        self.assertEqual(err.count("semanticly:"), 1, err)
        self.assertIn(f"newest {cli.SERVER_MAX_EXCLUSIONS}", err)

    def test_the_session_bound_sits_under_the_server_s_ceiling(self):
        self.assertLess(cli.MAX_SESSION_EXCLUSIONS, cli.SERVER_MAX_EXCLUSIONS)

    def test_the_level_is_recorded(self):
        """Drives `record_recall`'s level from the result."""

        self.recall("--session", "s1", "--standing", body=context(standing("s1"), level="read"))
        self.assertEqual(self.session_file()["level"], "read")
        self.recall("--session", "s1", "q", body=context([], level="write"))
        self.assertEqual(self.session_file()["level"], "write")

    def test_an_old_shape_session_file_reads_as_empty(self):
        """Drives `read_injected` on the older shape, which the file itself supplies."""

        path = cli.injected_path("s1")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"repo": REPO, "fact_ids": ["F-1", "F-2"]}), encoding="utf-8")
        code, _, err = self.recall("--session", "s1", "q")
        self.assertEqual(code, 0, err)
        self.assertNotIn("exclude_facts", self.sent())

    def test_an_oversized_session_file_is_skipped_and_said(self):
        """Drives `read_injected` → `read_state_file`'s cap."""

        path = cli.injected_path("s1")
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {
                    "repo": REPO,
                    "level": "write",
                    "standing": ["x" * cli.STATE_FILE_MAX_BYTES],
                    "fact_ids": [],
                }
            ),
            encoding="utf-8",
        )
        code, _, err = self.recall("--session", "s1", "q")
        self.assertEqual(code, 0, err)
        self.assertNotIn("exclude_facts", self.sent())
        self.assertEqual(err.count("was not read"), 1)


class RecallSurfaceTests(RecallTestCase):
    def test_the_surface_flag_becomes_the_client_name(self):
        """Drives `add_surface_flag` → `cmd_recall` → `McpClient.open`."""

        names = []
        for flags in ((), ("--surface", "cowork")):
            self.fake.requests.clear()
            code, _, err = self.recall(*flags, "q")
            self.assertEqual(code, 0, err)
            init = next(r for r in self.fake.requests if r["body"].get("method") == "initialize")
            names.append(init["body"]["params"]["clientInfo"]["name"])
        self.assertEqual(names, ["claude-code", "cowork"])


class RecallOutputTests(RecallTestCase):
    def test_a_block_with_no_term_or_semantic_line_prints_nothing_in_a_session(self):
        """Drives `print_recall` on each arm, and `--json`'s verbatim echo."""

        quiet = context([line("e1", "expansion")])
        code, out, err = self.recall("--session", "s1", "q", body=quiet)
        self.assertEqual((code, out), (0, ""), err)

        code, out, _ = self.recall("--session", "s1", "--json", "q", body=quiet)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), quiet)

        for layer in ("term", "semantic"):
            with self.subTest(layer=layer):
                _, out, _ = self.recall("--session", "s1", "q", body=context([line("x1", layer)]))
                self.assertEqual(out, "fact x1\n")

        _, out, _ = self.recall("--session", "s1", "--standing", body=context(standing("s1")))
        self.assertEqual(out, "fact s1\n")

        _, out, _ = self.recall("q", body=quiet)
        self.assertEqual(out, "fact e1\n", "outside a session the text always prints")

    def test_a_refusal_under_json_prints_its_envelope_and_exits_1(self):
        """Drives `cmd_recall`'s refusal arm, which a hook reads instead of stderr."""

        envelope = {"error": {"code": "no_branch", "message": "This connection has no branch."}}
        self.fake.script["recall"] = fakes.tool_result(
            "no_branch: This connection has no branch.", envelope, is_error=True
        )
        code, out, err = self.recall("--session", "s1", "--standing", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), envelope)
        self.assertIn("no_branch — This connection has no branch.", err)
        self.assertFalse(cli.injected_path("s1").exists(), "a refusal records nothing")

        code, out, _ = self.recall("--standing")
        self.assertEqual((code, out), (1, ""), "without --json stdout stays empty")


class SourceTests(RecallTestCase):
    def test_no_file_under_plugins_names_recall_text_go(self):
        """Pins the deleted Go file out of every comment and document here."""

        name = "recall_text" + ".go"
        named = []
        for root, dirs, files in os.walk(REPO_ROOT / "plugins"):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for file in files:
                path = os.path.join(root, file)
                with open(path, "rb") as handle:
                    if name.encode() in handle.read():
                        named.append(os.path.relpath(path, REPO_ROOT))
        self.assertEqual(named, [])


class OldServerOutputTests(RecallTestCase):
    """A server without the resolution round sends no first-call line and no new keys."""

    TEXT = (
        "Context from acme/support@main · 1 line · 12 of 800 tokens · 1 standing\n"
        "[standing] f-101 · Always answer in English. · acme/support\n"
        "closure: complete"
    )
    BODY = {
        "lines": [
            {
                "n": 1,
                "layer": "standing",
                "label": "standing",
                "display_id": "f-101",
                "sha": "a1",
                "body": "Always answer in English.",
                "repo": REPO,
            }
        ],
        "text": TEXT,
        "level": "write",
    }
    JSON_BYTES = """{
  "level": "write",
  "lines": [
    {
      "body": "Always answer in English.",
      "display_id": "f-101",
      "label": "standing",
      "layer": "standing",
      "n": 1,
      "repo": "acme/support",
      "sha": "a1"
    }
  ],
  "text": "Context from acme/support@main \\u00b7 1 line \\u00b7 12 of 800 tokens \\u00b7 1 standing\\n[standing] f-101 \\u00b7 Always answer in English. \\u00b7 acme/support\\nclosure: complete"
}
"""

    def test_an_answer_with_no_first_call_line_prints_the_text_byte_for_byte(self):
        code, out, err = self.recall("refunds", body=self.BODY)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, self.TEXT + "\n")

    def test_an_answer_with_no_new_keys_prints_its_json_byte_for_byte(self):
        code, out, err = self.recall("--json", "refunds", body=self.BODY)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, self.JSON_BYTES)


class TermAnchorOutputTests(RecallTestCase):
    """Server PR #89 puts the other side's display id in two term labels (Task 23).

    The shape follows the PR's `ops/testdata/context.json`. The structured
    `label` holds the id with no brackets, and `anchor` holds the id alone.
    """

    TEXT = (
        "Context from acme/support@main · 2 lines · 30 of 800 tokens · 0 standing\n"
        "[term:superseded_by f-12] f-40 · Letters of credit now follow the UCP 600 rules. · "
        "acme/support\n"
        "[term:use_instead f-40] f-41 · UCP 600 names the documents a bank checks. · "
        "acme/support\n"
        "closure: complete"
    )
    LINES = [
        {
            "n": 1,
            "layer": "term",
            "label": "term:superseded_by f-12",
            "anchor": "f-12",
            "display_id": "f-40",
            "sha": "s40",
            "body": "Letters of credit now follow the UCP 600 rules.",
            "repo": REPO,
        },
        {
            "n": 2,
            "layer": "term",
            "label": "term:use_instead f-40",
            "anchor": "f-40",
            "display_id": "f-41",
            "sha": "s41",
            "body": "UCP 600 names the documents a bank checks.",
            "repo": REPO,
        },
    ]

    def test_recall_prints_a_term_label_with_an_anchor_unchanged(self):
        """C-162. Drives `print_recall` and `record_recall` over both label forms."""

        body = {"lines": self.LINES, "text": self.TEXT, "level": "write"}
        code, out, err = self.recall("credit", body=body)
        self.assertEqual((code, out, err), (0, self.TEXT + "\n", ""))

        code, out, err = self.recall("--session", "s1", "credit", body=body)
        self.assertEqual((code, out, err), (0, self.TEXT + "\n", ""))
        self.assertEqual(self.session_file()["fact_ids"], ["s40", "s41"])

        code, out, err = self.recall("--json", "credit", body=body)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([row["anchor"] for row in json.loads(out)["lines"]], ["f-12", "f-40"])

        bare_text = self.TEXT.replace(" f-12]", "]").replace(" f-40]", "]")
        bare_lines = [
            {key: value for key, value in row.items() if key != "anchor"} for row in self.LINES
        ]
        for row in bare_lines:
            row["label"] = row["label"].split(" ")[0]
        bare = {"lines": bare_lines, "text": bare_text, "level": "write"}
        code, out, err = self.recall("credit", body=bare)
        self.assertEqual((code, out, err), (0, bare_text + "\n", ""))


def first_call_line(basis: str = "named", phrase: str | None = None) -> str:
    """The server's first-call line, built from contract §3 and §5.1."""

    return contract.FIRST_CALL_SHAPE.format(
        org="acme", slug="support", basis=basis, phrase=phrase or contract.PHRASES[basis][0]
    )


class FirstCallLineTests(RecallTestCase):
    TEXT = OldServerOutputTests.TEXT
    BODY = OldServerOutputTests.BODY

    def recall_text(self, text: str, *flags: str, body: dict | None = None):
        """A `recall` whose tool result holds `text`, and whose structured body holds `body`."""

        self.fake.script["recall"] = fakes.tool_result(text, body or self.BODY)
        return self.run_cli(["recall", "--repo", REPO, *flags, "refunds"])

    def test_the_first_call_line_is_removed_before_the_block_prints(self):
        """Drives `cmd_recall`'s strip between `mcp_call` and `print_recall`, for every basis."""

        for basis, phrases in contract.PHRASES.items():
            for phrase in phrases:
                with self.subTest(basis=basis, phrase=phrase):
                    code, out, err = self.recall_text(
                        first_call_line(basis, phrase) + "\n" + self.TEXT
                    )
                    self.assertEqual((code, err), (0, ""))
                    self.assertEqual(out, self.TEXT + "\n")

    def test_a_first_line_that_only_resembles_the_line_is_left_alone(self):
        """Drives the strip's full-line match with four near misses."""

        line = first_call_line()
        near = {
            "a trailing space": line + " ",
            "an unknown basis": first_call_line("named").replace("basis named", "basis sixth"),
            "a missing bracket": line.removesuffix("]"),
            "a trailing carriage return": line + "\r",
        }
        for name, first in near.items():
            with self.subTest(first_line=name):
                code, out, err = self.recall_text(first + "\n" + self.TEXT)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(out, first + "\n" + self.TEXT + "\n")

    def test_json_prints_the_structured_body_verbatim_with_repo_and_repo_basis(self):
        """Drives `print_recall`'s `--json` arm over a body that carries both new keys."""

        body = {**self.BODY, "repo": REPO, "repo_basis": "named"}
        code, out, err = self.recall_text(first_call_line() + "\n" + self.TEXT, "--json", body=body)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), body)
        self.assertEqual(out, json.dumps(body, indent=2, sort_keys=True) + "\n")

    def test_the_session_file_is_keyed_on_the_repository_sent(self):
        """Drives `record_recall` over an answer that names the repository differently."""

        renamed = {**context(standing("s1")), "repo": "acme/renamed", "repo_basis": "named"}
        renamed["lines"] = [{**row, "repo": "acme/renamed"} for row in renamed["lines"]]
        code, _, err = self.recall("--session", "s1", "--standing", body=renamed)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.session_file()["repo"], REPO)

    def test_a_text_that_is_the_first_call_line_alone_prints_nothing(self):
        """Drives the strip over a result the server answered for a query that matched nothing.

        The session case carries a new semantic line, so only the strip can
        keep it silent. The prompt hook's encoder is tested with the hooks.
        """

        line = first_call_line()
        with self.subTest(run="plain"):
            code, out, err = self.recall_text(line, body=context([]))
            self.assertEqual((code, out, err), (0, "", ""))
        with self.subTest(run="in a session"):
            code, out, err = self.recall_text(line, "--session", "s1", body=context(semantic("a1")))
            self.assertEqual((code, out, err), (0, "", ""))


class RecallDefaultTests(DefaultTestCase):
    def test_a_recall_under_a_default_with_no_repository_token_uses_the_unscoped_token(self):
        """Drives `token_for` for a read under a default, with no token stored for the repository."""

        mount = self.start_mount({"recall": fakes.tool_result("", context([]))}, repo_token=False)
        self.announce(mount)
        code, _, err = self.run_cli(["recall", "refunds"])
        self.assertEqual(code, 0, err)
        lookup, recall = self.tool_calls(mount)
        self.assertEqual((lookup["name"], recall["name"]), ("list_repos", "recall"))
        self.assertEqual(recall["bearer"], f"Bearer {UNSCOPED_SECRET}")


class WriteInjectedTests(RecallTestCase):
    def test_two_writers_of_one_session_file_share_no_temp_name(self):
        """Drives `write_injected` from two threads held between writing and renaming."""

        path = cli.injected_path("s1")
        records = [
            {"repo": "acme/a", "level": "write", "standing": [], "fact_ids": ["a"]},
            {"repo": "acme/b", "level": "write", "standing": [], "fact_ids": ["b"]},
        ]
        together = threading.Barrier(2, timeout=10)
        real_replace = os.replace

        def held(source, target, *args, **kwargs):
            together.wait()
            return real_replace(source, target, *args, **kwargs)

        said = io.StringIO()
        writers = [
            threading.Thread(target=cli.write_injected, args=(path, record)) for record in records
        ]
        with unittest.mock.patch.object(os, "replace", held), contextlib.redirect_stderr(said):
            for writer in writers:
                writer.start()
            for writer in writers:
                writer.join(timeout=20)
        self.assertEqual(said.getvalue(), "")
        self.assertIn(json.loads(path.read_text(encoding="utf-8")), records)
        self.assertEqual(
            [p.name for p in path.parent.iterdir()], [path.name], "a temp file stayed behind"
        )


class RecallExpiryTestCase(CaptureMintTestCase):
    """`recall` against a mount that refuses `initialize` as an expired token, as the real one does.

    The refused attempt carries no query, because the mount answers before the
    tool call. `expiries` says, in the order the run opens its sessions,
    which `initialize` is refused. The last entry answers every one after it.
    """

    @staticmethod
    def expiries(*refused: bool) -> list[dict]:
        return [
            fakes.http_answer(contract.TOKEN_EXPIRED_STATUS, EXPIRED) if expired else {}
            for expired in refused
        ]

    @staticmethod
    def initialize_bearers(mount: fakes.FakeMount) -> list[str]:
        return [
            r["headers"]["authorization"]
            for r in mount.requests
            if (r["body"] or {}).get("method") == "initialize"
        ]

    def recalls(self, mount: fakes.FakeMount) -> list[dict]:
        return [call for call in self.tool_calls(mount) if call["name"] == "recall"]


class RecallExpiryTests(RecallExpiryTestCase):
    def test_an_expired_recall_under_a_file_re_mints_and_recalls_once_more(self):
        """C-253. Drives `cmd_recall` around the refused `initialize` into the expiry arm.

        The first session opens under the old token and is refused. The mint
        sends no read ahead of it, so the recall opens the second under the new
        token, and the query goes once.
        """

        mount = self.start({"initialize": self.expiries(True, False)})
        self.hold(mount, OLD_SECRET)
        code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(
            self.initialize_bearers(mount), [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"]
        )
        self.assertEqual(self.sequence(mount), ["mint", "recall"])
        [recall] = self.recalls(mount)
        self.assertEqual(recall["bearer"], f"Bearer {REPO_SECRET}")
        self.assertEqual(recall["arguments"]["query"], "refunds")
        self.assertEqual(recall["arguments"]["repo"], REPO, "the resend names another repository")
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_an_expired_recall_under_a_default_deletes_the_token_and_recalls_under_the_sign_in(
        self,
    ):
        """C-254. Drives the expiry arm where `capture_token` could not mint, for `recall`.

        The lookup opens the first session, the repository's token is refused
        on the second, and the recall goes once more under the sign-in token.
        """

        mount = self.start(
            {"initialize": self.expiries(False, True, False)},
            resolved=ORG_DEFAULT,
            repo_token=True,
            bind=None,
        )
        self.announce(mount)
        code, _, err = self.run_cli(["recall", "refunds"])
        self.assertEqual(code, 0, err)
        self.assertIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), self.said(err))
        self.assertEqual(self.mints(mount), [], "a default's token was minted outside a start")
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertIsNone(self.held(mount), "the expired token is still held")
        self.assertEqual(
            self.initialize_bearers(mount),
            [f"Bearer {UNSCOPED_SECRET}", f"Bearer {REPO_SECRET}", f"Bearer {UNSCOPED_SECRET}"],
        )
        [recall] = self.recalls(mount)
        self.assertEqual(recall["bearer"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(recall["arguments"]["query"], "refunds")
        self.assertEqual(recall["arguments"]["repo"], REPO, "the resend names another repository")

    def test_a_second_expiry_in_one_run_is_relayed(self):
        """C-258. Drives the arm twice in one `recall`. It runs once and never loops."""

        mount = self.start({"initialize": self.expiries(True, True)})
        self.hold(mount, OLD_SECRET)
        code, out, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual((code, out), (cli.EXIT_API, ""), err)
        said = self.said(err)
        self.assertEqual(len(said), 3, err)
        self.assertEqual(
            said[0], "semanticly: 401 token_expired \N{EM DASH} The token has expired."
        )
        self.assertEqual(said[1], TOKEN_REPLACED_LINE.format(repo=REPO))
        self.assertIn(said[2], floor_lines(REPO, 0, 2), "the floor's line is not the last")
        self.assertEqual(len(self.shim.deletes()), 1, "a second token was deleted")
        self.assertEqual(len(self.mints(mount)), 1, "a second token was requested")
        self.assertEqual(self.recalls(mount), [], "a query was sent under a refused token")
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_no_arm_fires_for_semanticly_token_or_for_an_unrecorded_cowork_repository(self):
        """C-274. Drives `cmd_recall` where `mint_allowed` refuses, for both roads.

        Each refusal is relayed with the `login` remedy, and the one under
        `SEMANTICLY_TOKEN` ends on its own sentence. The keychain's token is
        kept, and no mint is sent.
        """

        roads = {
            "SEMANTICLY_TOKEN": {"env": "slt_env_00112233445566778899aabbccddeeff", "flags": []},
            "an unrecorded Cowork repository": {"env": None, "flags": ["--surface", "cowork"]},
            "Cowork with no .semanticly": {
                "env": None,
                "flags": ["--surface", "cowork"],
                "bind": None,
            },
        }
        for road, case in roads.items():
            with self.subTest(road=road):
                mount = self.start({"initialize": self.expiries(True)}, bind=case.get("bind", REPO))
                if "bind" in case:
                    (self.project / ".semanticly").unlink(missing_ok=True)
                self.hold(mount, OLD_SECRET)
                if case["env"]:
                    os.environ["SEMANTICLY_TOKEN"] = case["env"]
                    self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                self.assertFalse((self.home / "mint-times.json").exists())
                code, out, err = self.run_cli(["recall", "--repo", REPO, *case["flags"], "refunds"])
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertIn(contract.TOKEN_EXPIRED, err)
                if road == "SEMANTICLY_TOKEN":
                    self.assertTrue(self.said(err)[-1].endswith(f" {ENV_TOKEN_REFUSED}"), err)
                    self.assertNotIn("semanticly login", err)
                else:
                    self.assertIn(LOGIN_REMEDY, err)
                self.assertEqual(self.shim.deletes(), [], "the token was deleted")
                self.assertEqual(self.mints(mount), [], "a mint was sent")
                self.assertEqual(self.held(mount), OLD_SECRET)
                self.assertEqual(len(self.initialize_bearers(mount)), 1)
                os.environ.pop("SEMANTICLY_TOKEN", None)


RECALLED = {"lines": [], "text": "", "level": "write"}


class RecallExpiryFixTests(RecallExpiryTestCase):
    """The expiry arm's limits for `recall`, each read off what the mount received."""

    def last_line(self, err: str) -> str:
        return err.strip().splitlines()[-1]

    def test_a_recall_refused_token_expired_as_a_tool_error_is_never_sent_twice(self):
        """Item 1. Drives the arm from a `recall` refused as an `isError` result, with no status.

        The refused call carried the query, so the arm re-mints and relays
        the refusal. A second `recall` would send the query twice.
        """

        refused = fakes.refusal(contract.TOKEN_EXPIRED, "The token has expired.")
        mount = self.start({"recall": [refused, fakes.tool_result("", RECALLED)]})
        self.hold(mount, OLD_SECRET)
        code, out, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual((code, out), (cli.EXIT_API, ""), err)
        self.assertIn(contract.TOKEN_EXPIRED, err)
        self.assertEqual(len(self.shim.deletes()), 1, "the expired token was not deleted")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.held(mount), REPO_SECRET)
        [only] = self.recalls(mount)
        self.assertEqual(only["arguments"]["repo"], REPO)
        left = [sent for sent in mount.wire() if b"refunds" in sent.blob()]
        self.assertEqual(len(left), 1, "the query left the machine more than once")

    def test_a_recall_refused_at_tools_call_with_a_status_is_never_sent_twice(self):
        """N2. Drives the arm with `initialize` answering and the `tools/call` POST refused 401.

        The query is in the refused request, so neither road may send it
        again. The file road would re-mint and the default road would resend
        under the sign-in token. The refusal is relayed.
        """

        refused = fakes.http_answer(contract.TOKEN_EXPIRED_STATUS, EXPIRED)
        for road in ("the file road", "the default road"):
            with self.subTest(road=road):
                (self.project / ".semanticly").unlink(missing_ok=True)
                if road == "the file road":
                    mount = self.start({"recall": refused})
                    self.hold(mount, OLD_SECRET)
                    argv = ["recall", "--repo", REPO, "refunds"]
                else:
                    mount = self.start(
                        {"recall": refused}, resolved=ORG_DEFAULT, repo_token=True, bind=None
                    )
                    self.announce(mount)
                    argv = ["recall", "refunds"]
                code, out, err = self.run_cli(argv)
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertIn(contract.TOKEN_EXPIRED, err)
                left = [sent for sent in mount.wire() if b"refunds" in sent.blob()]
                self.assertEqual(len(left), 1, "the query left the machine more than once")

    def test_a_recall_run_ends_within_its_own_deadline_arm_and_resend_included(self):
        """Item 2. Drives `cmd_recall` through the arm with the mint, and then the resend, stalled.

        The hook's cap is 10 seconds, so the run ends inside 8.0. The run
        ends non-zero with its last line saying why. The test expects a module
        constant `RECALL_DEADLINE = 8.0`, which the CLI does not hold yet.
        """

        stalls = {
            "the mint": ({MINT: fakes.stalled(mint_answer())}, self.expiries(True, False)),
            "the resend": (
                {"recall": fakes.stalled(fakes.tool_result("", RECALLED))},
                self.expiries(True, False, False),
            ),
        }
        for name, (script, initialize) in stalls.items():
            with self.subTest(stall=name):
                mount = self.start({"initialize": initialize, **script})
                self.hold(mount, OLD_SECRET)
                started = time.monotonic()
                code, out, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
                self.assertLess(time.monotonic() - started, 9.0, "the run outlasted its deadline")
                self.assertNotEqual(code, 0, err)
                self.assertEqual(out, "")
                if name == "the mint":
                    self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertEqual(getattr(cli, "RECALL_DEADLINE", None), 8.0)

    def test_the_arm_s_line_is_the_last_stderr_line_when_the_refusal_is_relayed(self):
        """Item 4. Drives the floor's relay and the default road's, for `recall`.

        A hook keeps only the last line, and an expiry is no reason to send
        the person to `login`.
        """

        with self.subTest(road="the floor"):
            mount = self.start({"initialize": self.expiries(True)})
            self.hold(mount, OLD_SECRET)
            (self.home / "mint-times.json").write_text(
                json.dumps({"minted": {self.account(mount): time.time() - 60}}), encoding="utf-8"
            )
            code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertIn(contract.TOKEN_EXPIRED, err)
            self.assertNotIn("semanticly login", err)
            self.assertIn(self.last_line(err), floor_lines(REPO, 60, 62))
        with self.subTest(road="the default road"):
            (self.project / ".semanticly").unlink(missing_ok=True)
            mount = self.start(
                {"initialize": self.expiries(False, True, True)},
                resolved=ORG_DEFAULT,
                repo_token=True,
                bind=None,
            )
            self.announce(mount)
            code, _, err = self.run_cli(["recall", "refunds"])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), err)

            # The sign-in resend was refused too, so `login` is the repair and its line comes last.

            self.assertIn(contract.TOKEN_EXPIRED, self.last_line(err))
            self.assertTrue(self.last_line(err).endswith(LOGIN_REMEDY), err)

    def test_a_recall_refusal_relayed_after_a_default_road_delete_carries_no_remedy(self):
        """F4. Drives `cmd_recall` on the default road into a relayed expiry, by both ways it ends.

        A tool error with no status deletes the token, and the next session
        start mints one, so the line holds the server's code, message and link
        with no `login` remedy, and the arm's line comes last. A sign-in resend
        refused again means the sign-in token itself expired, so the remedy
        stays and the refusal comes last.
        """

        message = "The token has expired. See https://console.semantic.ly/tokens."
        expired = {"error": {"code": contract.TOKEN_EXPIRED, "message": message}}
        refused = [fakes.http_answer(contract.TOKEN_EXPIRED_STATUS, expired)]
        roads = {
            "a tool error": {
                "recall": [
                    fakes.refusal(contract.TOKEN_EXPIRED, message),
                    fakes.tool_result("", RECALLED),
                ]
            },
            "a refused resend": {"initialize": [{}, *refused, *refused]},
        }
        for road, script in roads.items():
            with self.subTest(road=road):
                (self.project / ".semanticly").unlink(missing_ok=True)
                mount = self.start(script, resolved=ORG_DEFAULT, repo_token=True, bind=None)
                self.announce(mount)
                code, out, err = self.run_cli(["recall", "refunds"])
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertIsNone(self.held(mount), "the expired token is still held")
                [line] = [line for line in err.splitlines() if contract.TOKEN_EXPIRED in line]
                self.assertIn(f"{contract.TOKEN_EXPIRED} — {message}", line)
                if road == "a tool error":
                    self.assertNotIn(LOGIN_REMEDY, err)
                    self.assertEqual(self.last_line(err), EXPIRED_DEFAULT_LINE.format(repo=REPO))
                else:
                    self.assertIn(EXPIRED_DEFAULT_LINE.format(repo=REPO), err)
                    self.assertEqual(self.last_line(err), line)
                    self.assertTrue(line.endswith(LOGIN_REMEDY), err)

    def test_a_recall_whose_re_mint_fails_relays_the_expiry_and_not_the_upload_message(self):
        """Item 9. Drives the arm into a store the keychain refuses and into a late mint.

        `MINT_NOT_STORED` and `MINT_LATE` describe uploads, so the run's last
        line is the refusal the person's recall met.
        """

        cases = {
            "a refused store": (None, contextlib.nullcontext()),
            "a late mint": ({MINT: fakes.stalled(mint_answer())}, mint_deadline(2.0)),
        }
        for name, (script, bound) in cases.items():
            with self.subTest(failure=name), bound:
                self.shim.refuse_store(False)
                mount = self.start({"initialize": self.expiries(True, False), **(script or {})})
                self.hold(mount, OLD_SECRET)
                self.shim.refuse_store(script is None)
                self.addCleanup(self.shim.refuse_store, False)
                code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
                self.assertNotEqual(code, 0, err)
                self.assertIn(contract.TOKEN_EXPIRED, self.last_line(err))
                for said in (contract.MINT_NOT_STORED, contract.MINT_LATE):
                    self.assertNotIn(said.format(repo=REPO), err)


class RecallRefusalRoadTests(ExpiryRoadTestCase):
    """`recall` against a mount that refuses its token, on the roads of §5.2's table of places."""

    def test_inside_the_floor_a_recall_deletes_nothing_mints_nothing_and_ends_on_the_floors_line(
        self,
    ):
        """G-b. Drives the arm's floor check under a file and under an announced default."""

        self.check_floor("recall")

    def test_a_second_expiry_in_a_recall_ends_on_the_floors_line_after_the_arms_own(self):
        """G-c. Drives the arm once, then a refusal of the token it stored seconds before."""

        self.check_second_expiry("recall")

    def test_a_recall_refused_under_semanticly_token_ends_on_its_sentence_for_both_codes(self):
        """G-n. Drives a refusal of the variable's token, which `login` cannot repair."""

        self.check_env_refusal("recall")

    def test_a_recall_refused_invalid_token_keeps_the_remedy_and_replaces_nothing(self):
        """G-p, a guard. Drives a revoked repository token, which `login` repairs."""

        self.check_revoked("recall")

    def test_a_recall_on_a_road_with_no_arm_keeps_the_remedy_in_the_form_the_record_gives(self):
        """G-o. Drives a Cowork run, a hand-run `--repo` and a file naming another repository."""

        self.check_no_road_remedy(
            "recall",
            ("a Cowork run", "a hand-run --repo", "a file naming another repository"),
            tuple(self.RECORDS),
        )

    def test_a_recall_refused_under_a_held_token_deletes_nothing_while_signed_out_is_open(self):
        """C-342 and C-354. Drives a file-road `recall` under an open entry, which sends no mint and no second call."""

        self.check_signed_out_arm("recall")

    def test_a_recall_with_no_repository_token_goes_under_the_sign_in_and_ends_with_the_remedy(
        self,
    ):
        """G-o. Drives a hand-run `--repo` where the keychain holds the sign-in token alone."""

        mount = self.start(
            {"initialize": refused_with(EXPIRED_CODE)}, resolved=self.OTHER_DEFAULT, bind=None
        )
        self.announce(mount, repo="acme/docs")
        self.mint_times(mount, time.time() - 7200)
        code, out, err = self.run_cli(self.commands(REPO)["recall"])
        self.assertEqual((code, out), (cli.EXIT_API, ""), err)
        self.assertEqual(
            self.refused_by_code(err, EXPIRED_CODE), f"{refusal_text(EXPIRED_CODE)} {LOGIN_REMEDY}"
        )
        self.assertEqual(self.shim.deletes(), [])
        self.assertEqual(self.mints(mount), [])

    def test_a_recall_keeps_the_remedy_under_a_stop_and_drops_it_while_another_run_holds_the_lock(
        self,
    ):
        """G-u. Drives the two causes of row 6 that differ, a stop that stands and a lock not had."""

        self.check_stop_and_lock("recall")

    def test_a_hand_run_repo_prints_the_default_roads_line_without_its_second_sentence(self):
        """C-356. Drives `recall --repo` under an announced default, with no session named."""

        self.check_hand_run("recall")

    def test_a_recall_prints_the_whole_line_where_the_cli_can_see_the_default_and_the_short_one_where_it_cannot(
        self,
    ):
        """C-356. Drives `recall --repo --session` over each state of the session's record."""

        self.check_session_record("recall")
        with self.subTest(tool="recall", case="no --repo"):
            self.check_resolved_default("recall")

    def hand_run_with(self, keys: dict[str, str]) -> None:
        """A hand-run `recall --repo` whose `announced.json` holds `keys`, which the run reads."""

        mount = self.default_mount([refused_with(EXPIRED_CODE), {}])
        self.announce_keys(
            mount,
            {
                key.format(
                    own=self.account_key(mount),
                    host=urllib.parse.urlsplit(mount.url).netloc,
                    name=USERNAME,
                ): at
                for key, at in keys.items()
            },
        )
        before = len(self.shim.deletes())
        self.run_cli(self.commands(REPO)["recall"])
        self.arm = (mount, before)

    OWN, OLDER, NEWER_AT = "2026-11-26T18:04:11Z", "2026-11-20T09:00:00Z", "2026-12-01T10:00:00Z"

    def test_a_newer_entry_of_another_name_another_host_or_another_port_is_no_newer_default(self):
        """C-356, statement 139. Drives a hand-run `recall` over entries it must not read.

        The run reads the entries of its sign-in name and API host alone. A
        later entry for another name, another host, or the same host on
        another port leaves the short line without a remedy.
        """

        others = {
            "another sign-in name": "someone@{host}:acme/docs",
            "another host": "{name}@elsewhere.test:8443:acme/docs",
            "another port": "{name}@127.0.0.1:1:acme/docs",
        }
        for name, key in others.items():
            with self.subTest(entry=name):
                self.hand_run_with({"{own}": self.OWN, key: self.NEWER_AT})
                mount, before = self.arm
                self.assert_arm_line(self.last_err, HAND_ALONE, mount, before)

    def test_the_newer_default_check_does_not_read_another_port_of_a_host_with_no_port(self):
        """C-356, statement 139. Calls `newer_default_announced` for an API URL with no port.

        No mount serves port 80, so the run cannot be driven end to end. The
        prefix of the run's account ends at the host, so an entry for the same
        host on port 8443 must not read as an entry of this host. A control
        entry on the host itself does count.
        """

        os.environ["SEMANTICLY_API_URL"] = "http://api.example"
        (self.home / "config.json").write_text(json.dumps({"username": USERNAME}), encoding="utf-8")
        cfg = cli.Config("http://api.example")

        def announced(**newer: str) -> None:
            entries = {f"{USERNAME}@api.example:{REPO}": {"at": self.OWN}}
            entries.update({key: {"at": self.NEWER_AT} for key in newer.values()})
            (self.home / "announced.json").write_text(
                json.dumps({"announced": entries}), encoding="utf-8"
            )

        announced(port=f"{USERNAME}@api.example:8443:acme/docs")
        self.assertFalse(cli.newer_default_announced(cfg, REPO))
        announced(host=f"{USERNAME}@api.example:acme/docs")
        self.assertTrue(cli.newer_default_announced(cfg, REPO))

    def test_an_announced_time_that_does_not_parse_counts_as_the_oldest(self):
        """C-356, statement 139. Drives a hand-run `recall` over each side of the comparison.

        The run's own entry with no usable `at` is older than any other entry,
        so the remedy prints. Another entry with no usable `at` is older than
        the run's own, and an equal `at` is no newer, so neither prints one.
        """

        cases = {
            "the run's own at does not parse": ("not a time", self.NEWER_AT, HAND_PLAIN),
            "another entry's at does not parse": (self.OWN, "not a time", HAND_ALONE),
            "the two are equal": (self.OWN, self.OWN, HAND_ALONE),
        }
        for name, (own, other, expected) in cases.items():
            with self.subTest(case=name):
                self.hand_run_with({"{own}": own, "{name}@{host}:acme/docs": other})
                mount, before = self.arm
                self.assert_arm_line(self.last_err, expected, mount, before)

    def test_a_recall_whose_resend_is_refused_too_prints_the_short_line_ahead_of_it_with_no_remedy(
        self,
    ):
        """C-356. Drives a hand-run `recall` whose resend under the sign-in token is refused.

        The sign-in's refusal carries the remedy, so the short line holds none
        of its own, even where a newer default makes the remedy apply to it.
        """

        for form in ("alone", "plain"):
            with self.subTest(form=form):
                self.default_mount(refused_with(EXPIRED_CODE), form)
                code, out, err = self.run_cli(self.commands(REPO)["recall"])
                self.assertEqual((code, out), (cli.EXIT_API, ""), err)
                self.assertEqual(
                    self.said(err),
                    [HAND_ALONE, f"{refusal_text(EXPIRED_CODE)} {LOGIN_REMEDY}"],
                    err,
                )
                self.assertEqual(err.count("semanticly login"), 1, err)

    def test_a_recall_refused_expired_under_a_file_that_names_the_default_replaces_its_token(self):
        """F-l (a). Drives `recall` under each default basis, with one mint and no read before it."""

        self.check_replaced("recall")

    def test_the_default_roads_line_says_the_token_was_refused(self):
        """C-351. Drives the default road's delete for `recall`, and a resend that is refused too.

        The line is the after-bytes of D152, and no stderr line says the token
        had expired. A resend under the sign-in token that the server refuses
        too still prints the line, ahead of that refusal.
        """

        self.check_default_line("recall")
        with self.subTest(resend="refused too"):
            mount = self.default_mount(refused_with(EXPIRED_CODE))
            self.session_record(mount)
            code, out, err = self.run_cli(self.session_argv("recall"))
            self.assertEqual((code, out), (cli.EXIT_API, ""), err)
            said = self.said(err)
            self.assertEqual(said[0], EXPIRED_DEFAULT_LINE.format(repo=REPO), err)
            self.assertEqual(said[-1], f"{refusal_text(EXPIRED_CODE)} {LOGIN_REMEDY}", err)
            self.assertNotIn("had expired", err)


class RecallExpiryLockTests(ConcurrentRunsTestCase, RecallExpiryTestCase):
    """The arm against `mint.lock`, planted as another run leaves it."""

    def plant_lock(self, *, age: float, pid: int) -> tuple[Path, str]:
        path = self.home / "mint.lock"
        stamp = json.dumps({"pid": pid, "taken_at": time.time() - age, "nonce": "planted"})
        path.write_text(stamp, encoding="utf-8")
        touched = time.time() - age
        os.utime(path, (touched, touched))
        return path, stamp

    @staticmethod
    def dead_pid() -> int:
        done = subprocess.Popen([sys.executable, "-c", "pass"])
        done.wait()
        return done.pid

    def test_a_run_that_meets_an_expiry_waits_for_the_lock_before_it_deletes_anything(self):
        """Item 5. Drives a run B in its own process while a planted lock stands for run A.

        A then stores a fresh token and frees the lock. B read the old
        token before A stored, so B must neither delete the fresh token nor
        mint. It uses the stored token or relays.
        """

        mount = self.start({"initialize": self.expiries(True, False)})
        self.hold(mount, OLD_SECRET)
        path, _ = self.plant_lock(age=0, pid=os.getpid())
        run = self.spawn("recall", "--repo", REPO, "refunds")
        until = time.monotonic() + 20
        while not mount.requests:
            self.assertLess(time.monotonic(), until, "run B sent nothing")
            time.sleep(0.02)
        time.sleep(1.0)
        self.assertEqual(self.shim.deletes(), [], "run B deleted a token while run A held the lock")

        self.hold(mount, REPO_SECRET)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(mount): time.time()}}), encoding="utf-8"
        )
        path.unlink()
        code, _, err = self.finish(run)
        self.assertEqual(self.shim.deletes(), [], "run B deleted run A's token")
        self.assertEqual(self.mints(mount), [], "run B minted again")
        self.assertEqual(self.held(mount), REPO_SECRET)
        for call in self.recalls(mount):
            self.assertEqual(call["bearer"], f"Bearer {REPO_SECRET}")

    def test_a_lock_left_by_a_killed_hook_is_taken_over_after_twenty_seconds_untouched(self):
        """Item 6. Recovery is takeover: `take_over_stale` deletes a lock untouched for 2 x MINT_DEADLINE.

        The lock is 25 seconds old and holds a pid that no longer lives. The
        run takes it over and mints. This is likely a guard that passes today.
        """

        mount = self.start({"initialize": self.expiries(True, False)})
        self.hold(mount, OLD_SECRET)
        self.plant_lock(age=25, pid=self.dead_pid())
        started = time.monotonic()
        code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual(code, 0, err)
        self.assertLess(time.monotonic() - started, 8.0)
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_lock_five_seconds_old_ends_the_run_inside_its_deadline_and_stays(self):
        """Item 6. Recovery is takeover after 20 seconds untouched, so a younger lock is never taken.

        The run gives up inside the recall deadline, mints nothing, writes no
        stop, relays the expiry and leaves the lock where it was.
        """

        mount = self.start({"initialize": self.expiries(True, False)})
        self.hold(mount, OLD_SECRET)
        path, stamp = self.plant_lock(age=5, pid=self.dead_pid())
        started = time.monotonic()
        code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertLess(time.monotonic() - started, 9.0, "the run outlasted the recall deadline")
        self.assertNotEqual(code, 0, err)
        self.assertEqual(self.mints(mount), [])
        self.assertFalse(self.stops(mount), "the run wrote a stop")
        self.assertEqual(path.read_text(encoding="utf-8"), stamp, "the lock was taken")
        self.assertIn(contract.TOKEN_EXPIRED, err.strip().splitlines()[-1])
        self.assertEqual(self.held(mount), OLD_SECRET)

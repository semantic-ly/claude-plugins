"""Tests for which repository a call goes to when neither the flag nor a file names one.

`recall`, `remember` and `ingest` take the repository from `--repo`, then the
nearest `.semanticly`, then the default `list_repos` reports. Each test runs
the CLI against `fakes.FakeMount` and asserts on the requests the mount
received, so what left the machine is read from the mount's record.

`DefaultTestCase` is the base other files import. It signs the CLI in through
the keychain stand-in, which is how a person's CLI holds its tokens.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

import contract
import fakes
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET, McpTestCase, plan
from test_semanticly import CLI_PATH, cli

REPO = "acme/support"
USERNAME = "dana"
ROWS = [
    {"repo": "acme/support", "org": "acme", "slug": "support", "level": "write", "description": ""},
    {"repo": "acme/docs", "org": "acme", "slug": "docs", "level": "read", "description": ""},
]
ORG_DEFAULT = {"repo": REPO, "repo_basis": "org_default"}
MEMBER_DEFAULT = {"repo": REPO, "repo_basis": "member_default"}
ACCEPTED = {
    "id": "ib_1",
    "repo": REPO,
    "branch": "agents/dana",
    "accepted_through": "u1",
    "status": "queued",
    "note": "queued",
}
RECALLED = {"lines": [], "text": "", "level": "write"}

# The strings below are the plan's §5.91 rows, which the client contract does
# not pin, so `contract.py` does not hold them.
NOT_SIGNED_IN = "Not signed in. Run `semanticly login`."
NO_REPO = (
    "No repo. Neither --repo nor a .semanticly file names one, and no organization "
    "default applies. A repository chosen in Cowork or on Claude.ai does not apply to "
    "this CLI, which the plugin's hooks and commands run in Claude Code. Run `semanticly "
    "init` in a terminal to write a .semanticly file at the project root."
)
NO_REPO_EXPORT = (
    "No repo. Neither --repo nor a .semanticly file names one, and `export` "
    "does not read an organization default. A repository chosen in Cowork or on "
    "Claude.ai does not apply to this CLI, which the plugin's hooks and commands "
    "run in Claude Code. Run `semanticly init` in a terminal to write a "
    ".semanticly file at the project root."
)
NOT_ANNOUNCED = (
    "An organization default applies to you, and you have not yet been shown what "
    "the plugin sends under it, so this call was not made. Run `semanticly login` "
    "in a terminal."
)
READ_ONLY = "You read `acme/docs` and do not write there, so nothing was sent."
NO_TOKEN_RUN_LOGIN = "No token for `acme/support`. Run `semanticly login` in a terminal."


def using_note(basis: str) -> str:
    """The stderr line a call prints when the default chose its repository."""

    phrase = contract.CLIENT_PHRASES[basis].format(org="acme")
    return f"semanticly: using {REPO}, {phrase}.\n"


class DefaultTestCase(McpTestCase):
    """A signed-in CLI, a mount that answers `list_repos`, and the announced state."""

    def setUp(self):
        super().setUp()
        self.shim = self.install_keychain()

    def start_mount(
        self,
        script: dict | None = None,
        *,
        resolved: object = ORG_DEFAULT,
        signed_in: bool = True,
        repo_token: bool = True,
    ) -> fakes.FakeMount:
        """A mount the CLI is pointed at, with its tokens in the keychain stand-in.

        `resolved` is what `list_repos` reports. `repo_token` stores the
        repository's own token beside the unscoped one. A `script` entry for
        `list_repos` replaces the answer built from `resolved`.
        """

        mount = self.mount({"list_repos": fakes.repos_answer(ROWS, resolved), **(script or {})})
        os.environ["SEMANTICLY_API_URL"] = mount.url
        os.environ.pop("SEMANTICLY_TOKEN", None)
        (self.home / "config.json").write_text(json.dumps({"username": USERNAME}), encoding="utf-8")
        if signed_in:
            cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=mount.url)
            if repo_token:
                cli.keychain_set(REPO, REPO_SECRET, origin=mount.url)
        return mount

    def announce(self, mount: fakes.FakeMount, repo: str = REPO, variant: str = "write") -> None:
        """Record that the statements were shown for `repo`, as `login` does."""

        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{repo}"
        entry = {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": variant}
        (self.home / "announced.json").write_text(
            json.dumps({"announced": {key: entry}}), encoding="utf-8"
        )

    @staticmethod
    def tool_calls(mount: fakes.FakeMount) -> list[dict]:
        """Each `tools/call` the mount received, as `{name, arguments, bearer}`."""

        return [
            {**r["body"]["params"], "bearer": r["headers"]["authorization"]}
            for r in mount.requests
            if (r["body"] or {}).get("method") == "tools/call"
        ]

    def tool_names(self, mount: fakes.FakeMount) -> list[str]:
        return [call["name"] for call in self.tool_calls(mount)]

    def assert_never_sent(self, mount: fakes.FakeMount, mark: str) -> None:
        """Fails when `mark`, an ASCII word, is in any target, header value or body the mount got."""

        for sent in mount.wire():
            self.assertNotIn(mark.encode(), sent.blob(), "the query left the machine")


POSIX_STAND_INS = "the keychain stand-ins are POSIX scripts that Windows cannot run"
PROVISION_PATH = "/v1/repos/acme/support/provision"
KEYS = ["announced", "basis", "level", "origin", "provision", "reason", "repo", "token_held"]
ROW_23 = "Semantic.ly could not replace this session's record on this machine."
KEYCHAIN_REFUSED = (
    "semanticly: the keychain did not store the token for `acme/support`, so no "
    "new one is minted at session start until `semanticly login` stores one.\n"
)
NO_BRANCH = {
    "error": {
        "code": "no_branch",
        "message": "This connection has no branch for "
        "`acme/support`. Choose one at https://app.semantic.ly/acme/support/"
        "connections, or run `semanticly init` in a terminal.",
    }
}
MISSING_SCOPE = {
    "error": {"code": "missing_scope", "message": "This token lacks the `write` scope."}
}
EXPIRED = {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}
# Task 7.1 Part 2, B83. The server's sentence with the tokens page it names, and the two lines of
# the plan's `ac-cli-scope-refused` block, byte for byte, with `{repo}` for the repository.
SCOPE_SENTENCE = (
    "This token lacks the `write` scope. A token's owner sets its scopes in the "
    "console: https://app.semantic.ly/acme/-/tokens."
)
SCOPE_LINKED = {"error": {"code": "missing_scope", "message": SCOPE_SENTENCE}}
SCOPE_REFUSED = "semanticly: Semantic.ly refused the token for `{repo}` for a missing scope."
SCOPE_REFUSED_REMEMBER = (
    "semanticly: Semantic.ly refused the token for `{repo}` for a missing "
    "scope, so nothing was saved."
)
OLD_SECRET = "slt_repo_old_00112233445566778899aabbcc"
UNAUTHORIZED = {
    "error": {"code": "invalid_token", "message": "That token is unknown, expired, or revoked."}
}


def mint_answer() -> dict:
    return fakes.http_answer(
        201,
        {
            "token": REPO_SECRET,
            "token_id": "tok-1",
            "repo": REPO,
            "scopes": ["read", "write"],
            "level": "write",
            "expires_at": "2027-02-05T12:00:00Z",
            "console_url": "http://console.test",
            "username": USERNAME,
        },
    )


def bound_answer() -> dict:
    return fakes.http_answer(200, {"repo": REPO, "branch": "agents/dana"})


def rows_at(level: str) -> list[dict]:
    return [{**ROWS[0], "level": level}, ROWS[1]]


class ResolveRepoTestCase(DefaultTestCase):
    """`resolve-repo` runs against a mount that also answers the mint and the provision calls."""

    SESSION = "sess-1"

    def start_mount(self, script: dict | None = None, **kwargs) -> fakes.FakeMount:
        return super().start_mount(
            {
                "POST /mcp/cli-token": mint_answer(),
                f"POST {PROVISION_PATH}": bound_answer(),
                **(script or {}),
            },
            **kwargs,
        )

    def run_resolve(self, *argv: str) -> tuple[object, str, str]:
        """`resolve-repo`, with a usage error read as its exit code and not raised."""

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["resolve-repo", *argv])
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue(), err.getvalue()

    def start(self, session: str | None = None) -> tuple[dict, str]:
        """The start run for `session`, its JSON line and its stderr."""

        code, out, err = self.run_resolve(f"--session={session or self.SESSION}")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1, out)
        return json.loads(out), err

    def checkpoints(self):
        return self.home / "checkpoints"

    def record_path(self, session: str | None = None, kind: str = "repo.json"):
        name = urllib.parse.quote(session or self.SESSION, safe="")
        return self.checkpoints() / f"{name}.{kind}"

    def record(self, session: str | None = None) -> dict:
        self.assertTrue(self.record_path(session).exists(), "the run left no record")
        return json.loads(self.record_path(session).read_text(encoding="utf-8"))

    def account(self) -> str:
        return f"{USERNAME}@{urllib.parse.urlsplit(os.environ['SEMANTICLY_API_URL']).netloc}"

    def plant(
        self, session: str | None = None, *, age: float = 0, kind: str = "repo.json", **fields
    ) -> dict:
        """A default record for `session`, written `age` seconds ago, as a start run leaves it."""

        record = {
            "account": self.account(),
            "basis": "org_default",
            "level": "write",
            "origin": REPO,
            "provision": "bound",
            "reason": None,
            "repo": REPO,
            "written_at": time.time() - age,
            **fields,
        }
        path = self.record_path(session, kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    @staticmethod
    def said(err: str) -> list[str]:
        """The `semanticly:` lines of stderr. Python 3.15 adds a `ResourceWarning` for an
        unclosed `HTTPError` under `unittest`, which production does not print."""

        return [line for line in err.splitlines() if line.startswith("semanticly")]

    def other_requests(self, mount: fakes.FakeMount) -> list[str]:
        """Every request that is not part of the MCP session, as `METHOD path`."""

        return [f"{r['method']} {r['path']}" for r in mount.requests if r["path"] != "/mcp"]

    def provisions(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["path"].endswith("/provision")]

    def mints(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["path"] == "/mcp/cli-token"]

    def cap(self, seconds: str) -> None:
        os.environ["SEMANTICLY_START_CAP"] = seconds
        self.addCleanup(os.environ.pop, "SEMANTICLY_START_CAP", None)

    def files_under_home(self) -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}


class ResolveOrderTests(ResolveRepoTestCase):
    def test_a_default_answers_when_neither_the_flag_nor_a_file_names_a_repository(self):
        """Drives `cmd_recall` → `resolve` → `list_repos`, then the call under the default."""

        for resolved, basis in ((ORG_DEFAULT, "org_default"), (MEMBER_DEFAULT, "member_default")):
            with self.subTest(basis=basis):
                mount = self.start_mount(
                    {"recall": fakes.tool_result("", RECALLED)}, resolved=resolved
                )
                self.announce(mount)
                code, _, err = self.run_cli(["recall", "refunds"])
                self.assertEqual(err, using_note(basis))
                self.assertEqual(code, 0)
                lookup, recall = self.tool_calls(mount)
                self.assertEqual((lookup["name"], lookup["arguments"]), ("list_repos", {}))
                self.assertEqual(lookup["bearer"], f"Bearer {UNSCOPED_SECRET}")
                self.assertEqual(recall["name"], "recall")
                self.assertEqual(recall["arguments"]["repo"], REPO)
                self.assertEqual(recall["arguments"]["query"], "refunds")
                self.assertEqual(recall["bearer"], f"Bearer {REPO_SECRET}")

    def test_the_flag_and_the_file_each_win_over_a_default_and_make_no_lookup(self):
        """Drives `resolve`'s first two steps, which make no request of their own."""

        mount = self.start_mount(
            {"recall": fakes.tool_result("", RECALLED)},
            resolved={"repo": "acme/docs", "repo_basis": "org_default"},
        )
        self.announce(mount, "acme/docs")
        code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([c["name"] for c in self.tool_calls(mount)], ["recall"])
        self.assertEqual(self.tool_calls(mount)[0]["arguments"]["repo"], REPO)

        mount.requests.clear()
        (self.project / ".semanticly").write_text("acme/checkout\n", encoding="utf-8")
        code, _, err = self.run_cli(["recall", "refunds"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([c["name"] for c in self.tool_calls(mount)], ["recall"])
        self.assertEqual(self.tool_calls(mount)[0]["arguments"]["repo"], "acme/checkout")

    def test_each_answer_that_is_no_default_is_refused_and_sends_no_query(self):
        """Drives `resolve`'s fail-closed arm for every `list_repos` answer that names no default.

        The `default_unusable` answers are held here through `recall` alone, a
        malformed name, a name with no row and a row whose level is unknown.
        Their subtests through `resolve-repo` are added with it in Task 4. A
        `resolved` that is neither an object nor `null` is no default either.
        """

        text, structured = fakes.repos_content(ROWS, ORG_DEFAULT)
        structured["resolved"] = {"repo": REPO, "repo_basis": "some_new_basis"}
        malformed = "acme/support!"
        malformed_rows = [
            *ROWS,
            {
                "repo": malformed,
                "org": "acme",
                "slug": "support!",
                "level": "write",
                "description": "",
            },
        ]
        ghost = "acme/ghost"
        unknown_level = [{**ROWS[0], "level": "owner"}, ROWS[1]]
        answers = {
            "no resolved key": fakes.repos_answer(ROWS, fakes.ABSENT),
            "resolved null": fakes.repos_answer(ROWS, None),
            "named": fakes.repos_answer(ROWS, {"repo": REPO, "repo_basis": "named"}),
            "chosen": fakes.repos_answer(ROWS, {"repo": REPO, "repo_basis": "chosen"}),
            "only_repo": fakes.repos_answer(ROWS, {"repo": REPO, "repo_basis": "only_repo"}),
            "an unknown basis": fakes.tool_result(text, structured),
            "a malformed default name": fakes.repos_answer(
                malformed_rows, {"repo": malformed, "repo_basis": "org_default"}
            ),
            "a default with no row": fakes.repos_answer(
                ROWS, {"repo": ghost, "repo_basis": "org_default"}
            ),
            "a row with an unknown level": fakes.repos_answer(unknown_level, ORG_DEFAULT),
            "resolved a string": fakes.repos_answer(ROWS, REPO),
            "resolved a list": fakes.repos_answer(ROWS, [REPO]),
        }
        announced = {"a malformed default name": malformed, "a default with no row": ghost}
        for name, answer in answers.items():
            with self.subTest(answer=name):
                mount = self.start_mount(
                    {"list_repos": answer, "recall": fakes.tool_result("", RECALLED)}
                )
                # A name the answer made up is announced too, so only the rule stands in the way.
                self.announce(mount, announced.get(name, REPO))
                code, out, err = self.run_cli(["recall", "zq7query_c12"])
                self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NO_REPO}\n"))
                self.assertEqual(self.tool_names(mount), ["list_repos"])
                self.assert_never_sent(mount, "zq7query_c12")

        for name in (
            "a malformed default name",
            "a default with no row",
            "a row with an unknown level",
        ):
            with self.subTest(through="resolve-repo", answer=name):
                mount = self.start_mount({"list_repos": answers[name]})
                self.announce(mount, announced.get(name, REPO))
                code, out, err = self.run_resolve()
                self.assertEqual((code, self.said(err)), (0, []))
                line = json.loads(out)
                self.assertEqual(
                    (line["basis"], line["reason"], line["repo"]),
                    ("none", "default_unusable", None),
                )
                self.assertEqual(self.tool_names(mount), ["list_repos"])

    def test_a_signed_out_call_with_no_repo_says_run_login_and_makes_no_request(self):
        """Drives `resolve`'s lookup through `token_for(cfg, None)` with an empty keychain."""

        mount = self.start_mount(signed_in=False)
        code, out, err = self.run_cli(["recall", "refunds"])
        self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_SIGNED_IN}\n"))
        self.assertEqual(mount.connections, 0)

    def test_a_failed_lookup_relays_the_servers_words_and_sends_no_query(self):
        """Drives `resolve`'s lookup failing as a refusal, as an HTTP error and as no connection."""

        sentence = "This token lacks the `write` scope."
        refused = {"list_repos": fakes.refusal("missing_scope", sentence)}
        unavailable = {
            "initialize": fakes.http_answer(
                503, {"error": {"code": "queue_unavailable", "message": "Try again later."}}
            )
        }
        for name, script, expected in (
            ("a refusal", refused, f"semanticly: missing_scope — {sentence}\n"),
            (
                "an HTTP error",
                unavailable,
                "semanticly: 503 queue_unavailable — Try again later.\n",
            ),
        ):
            with self.subTest(failure=name):
                mount = self.start_mount({"recall": fakes.tool_result("", RECALLED), **script})
                self.announce(mount)
                code, out, err = self.run_cli(["recall", "zq7query_c14"])
                self.assertEqual((code, out), (cli.EXIT_API, ""))
                self.assertEqual(err.splitlines()[0] + "\n", expected)
                self.assertNotIn("recall", self.tool_names(mount))
                self.assert_never_sent(mount, "zq7query_c14")

        with self.subTest(failure="no connection"):
            mount = self.start_mount({"recall": fakes.tool_result("", RECALLED)})
            self.announce(mount)
            mount.close()
            code, out, err = self.run_cli(["recall", "refunds"])
            self.assertNotEqual(code, 0)
            self.assertEqual(out, "")
            self.assertIn("Could not reach", err)
            self.assertEqual(self.tool_names(mount), [])


class AnnouncedTests(DefaultTestCase):
    def test_the_announced_key_holds_the_user_and_the_statements_version(self):
        """Drives `announced_entry` over `announced.json`, as a hook's allow-list calls it."""

        mount = self.start_mount()
        self.announce(mount)
        entry = cli.announced_entry(REPO, "write")
        self.assertEqual(entry, {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": "write"})

        (self.home / "config.json").write_text(json.dumps({"username": "kim"}), encoding="utf-8")
        self.assertIsNone(cli.announced_entry(REPO, "write"), "a second user on this host")

        (self.home / "config.json").write_text(json.dumps({"username": USERNAME}), encoding="utf-8")
        self.assertIsNotNone(cli.announced_entry(REPO, "write"))
        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        stale = {"at": "2026-11-26T18:04:11Z", "statements": 0, "variant": "write"}
        (self.home / "announced.json").write_text(
            json.dumps({"announced": {key: stale}}), encoding="utf-8"
        )
        self.assertIsNone(cli.announced_entry(REPO, "write"), "statements below the version")

    def test_the_variant_and_the_level_decide_whether_an_entry_counts(self):
        """Drives `announced_entry` over every variant and level, and over a bad version."""

        mount = self.start_mount()
        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"

        def entry_for(variant: object, level: str | None, statements: object = 1):
            entry = {"at": "2026-11-26T18:04:11Z", "statements": statements, "variant": variant}
            (self.home / "announced.json").write_text(
                json.dumps({"announced": {key: entry}}), encoding="utf-8"
            )
            return cli.announced_entry(REPO, level)

        counts = {
            ("write", "read"): True,
            ("write", "write"): True,
            ("write", "admin"): True,
            ("read", "read"): True,
            ("read", "write"): False,
            ("read", "admin"): False,
        }
        for (variant, level), expected in counts.items():
            with self.subTest(variant=variant, level=level):
                self.assertEqual(entry_for(variant, level) is not None, expected)
        for variant in ("", "admin", "other", None, 1, ["write"]):
            with self.subTest(variant=variant):
                self.assertIsNone(entry_for(variant, "write"))
        with self.subTest(level="none"):
            self.assertIsNone(entry_for("read", None))
        for statements in (True, "1", 1.5, None, 0, -1):
            with self.subTest(statements=statements):
                self.assertIsNone(entry_for("write", "write", statements))

    def test_a_hand_run_sweep_under_a_default_needs_the_announcement_and_then_runs_the_rule(self):
        """Drives `cmd_ingest`'s `--sweep` arm with the repository from a default."""

        sweep = self.home / "transcripts"
        sweep.mkdir()
        record = {"type": "user", "uuid": "sa1", "message": {"role": "user", "content": "one"}}
        (sweep / "sa.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
        mount = self.start_mount({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
        with self.subTest(announced=False):
            code, out, err = self.run_cli(["ingest", "--sweep", str(sweep)])
            self.assertEqual(
                (code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n")
            )
            self.assertEqual(self.tool_names(mount), ["list_repos"])

        with self.subTest(announced=True):
            mount.requests.clear()
            self.announce(mount)
            code, _, err = self.run_cli(["ingest", "--sweep", str(sweep)])
            self.assertEqual(code, 0, err)
            self.assertIn(
                "ingest",
                self.tool_names(mount),
                "a transcript with no trace and nothing foreign beside it uploads",
            )

        with self.subTest(source="the flag"):
            mount.requests.clear()
            code, _, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
            self.assertEqual(code, 0, err)
            self.assertIn("ingest", self.tool_names(mount))

    def write_calls(self) -> dict:
        """The writing calls, by name, as the argv each runs."""

        prepared = self.home / "slice.json"
        prepared.write_text('[{"uuid": "u1", "role": "user", "content": []}]', encoding="utf-8")
        document = self.home / "doc.md"
        document.write_text("A document.", encoding="utf-8")
        transcript = self.home / "s1.jsonl"
        record = {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "one"}}
        transcript.write_text(json.dumps(record) + "\n", encoding="utf-8")
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "release.md").write_text(
            "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n", encoding="utf-8"
        )
        return {
            "remember": ["remember", "a fact"],
            "ingest --file": ["ingest", "--session-id", "s1", "--file", str(prepared)],
            "ingest --kind document": ["ingest", "--kind", "document", "--file", str(document)],
            "ingest --transcript": [
                "ingest",
                "--session-id",
                "s1",
                "--transcript",
                str(transcript),
            ],
            "ingest --memory-dir": ["ingest", "--session-id", "s1", "--memory-dir", str(memory)],
        }

    def test_a_write_needs_the_write_statements_and_a_read_entry_does_not_count(self):
        """Drives `cmd_remember` and `cmd_ingest` where the level is `write` and the entry is `read`."""

        mount = self.start_mount(
            {
                "remember": fakes.tool_result(
                    "Recorded 1 fact on agents/dana in acme/support.", {"written": []}
                ),
                "ingest": fakes.tool_result("Accepted.", ACCEPTED),
            }
        )
        self.announce(mount, REPO, "read")
        for name, argv in self.write_calls().items():
            with self.subTest(call=name):
                mount.requests.clear()
                code, out, err = self.run_cli(argv)
                self.assertEqual(
                    (code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n")
                )
                self.assertEqual(self.tool_names(mount), ["list_repos"])

    def test_a_reader_is_told_they_do_not_write_there_and_is_sent_to_no_login(self):
        """Drives `cmd_remember` and `cmd_ingest` where the default's level is `read`.

        The reader holds the `read` entry, which is all `login` writes for a
        reader, so row 20 and its `login` remedy could never clear.
        """

        docs = "acme/docs"
        mount = self.start_mount(
            {
                "recall": fakes.tool_result("", RECALLED),
                "remember": fakes.tool_result("Recorded.", {"written": []}),
                "ingest": fakes.tool_result("Accepted.", ACCEPTED),
            },
            resolved={"repo": docs, "repo_basis": "org_default"},
        )
        cli.keychain_set(docs, REPO_SECRET, origin=mount.url)
        for variant in ("read", None):
            (self.home / "announced.json").unlink(missing_ok=True)
            if variant:
                self.announce(mount, docs, variant)
            for name, argv in self.write_calls().items():
                with self.subTest(call=name, entry=variant):
                    mount.requests.clear()
                    code, out, err = self.run_cli(argv)
                    self.assertEqual(
                        (code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {READ_ONLY}\n")
                    )
                    self.assertNotIn("login", err)
                    self.assertEqual(self.tool_names(mount), ["list_repos"])

        with self.subTest(call="recall"):
            mount.requests.clear()
            self.announce(mount, docs, "read")
            code, _, err = self.run_cli(["recall", "refunds"])
            self.assertEqual(code, 0, err)
            self.assertEqual(self.tool_names(mount), ["list_repos", "recall"])

    def test_the_transcript_and_memory_arms_send_nothing_under_an_unannounced_default(self):
        """Drives `cmd_ingest`'s `--transcript` and `--memory-dir` arms with a level on record."""

        mount = self.start_mount({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
        cli.write_injected(
            cli.injected_path("s1"),
            {"repo": REPO, "level": "write", "standing": [], "fact_ids": []},
        )
        transcript = self.home / "s1.jsonl"
        record = {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "one"}}
        transcript.write_text(json.dumps(record) + "\n", encoding="utf-8")
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(
            "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n", encoding="utf-8"
        )
        arms = {
            "--transcript": ["--transcript", str(transcript)],
            "--memory-dir": ["--memory-dir", str(memory)],
        }
        for name, flags in arms.items():
            with self.subTest(arm=name):
                mount.requests.clear()
                code, out, err = self.run_cli(["ingest", "--session-id", "s1", *flags])
                self.assertEqual(
                    (code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n")
                )
                self.assertEqual(self.tool_names(mount), ["list_repos"])

        self.announce(mount)
        for name, flags in arms.items():
            with self.subTest(arm=name, announced=True):
                mount.requests.clear()
                code, _, err = self.run_cli(["ingest", "--session-id", "s1", *flags])
                self.assertEqual(code, 0, err)
                self.assertIn("ingest", self.tool_names(mount))

    def test_a_direct_call_under_a_default_that_was_never_announced_is_refused(self):
        """Drives `require_announced` through `recall`, `remember` and `ingest --file`.

        A call that passes `--repo` or has a `.semanticly` file never meets the check.
        """

        prepared = self.home / "slice.json"
        prepared.write_text('[{"uuid": "u1", "role": "user", "content": []}]', encoding="utf-8")
        mount = self.start_mount(
            {
                "recall": fakes.tool_result("", RECALLED),
                "remember": fakes.tool_result(
                    "Recorded 1 fact on agents/dana in acme/support.", {"written": []}
                ),
                "ingest": fakes.tool_result("Accepted.", ACCEPTED),
            }
        )
        calls = {
            "recall": ["recall", "refunds"],
            "remember": ["remember", "a fact"],
            "ingest": ["ingest", "--session-id", "s1", "--file", str(prepared)],
        }

        for tool, argv in calls.items():
            with self.subTest(tool=tool, announced=False):
                mount.requests.clear()
                code, out, err = self.run_cli(argv)
                self.assertEqual(
                    (code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n")
                )
                self.assertEqual(self.tool_names(mount), ["list_repos"])

        with self.subTest(source="the flag"):
            mount.requests.clear()
            code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(self.tool_names(mount), ["recall"])

        with self.subTest(source="the file"):
            mount.requests.clear()
            (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")
            code, _, err = self.run_cli(["recall", "refunds"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(self.tool_names(mount), ["recall"])
            (self.project / ".semanticly").unlink()

        self.announce(mount)
        for tool, argv in calls.items():
            with self.subTest(tool=tool, announced=True):
                mount.requests.clear()
                code, _, err = self.run_cli(argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.tool_names(mount), ["list_repos", tool])


# --- `resolve-repo`, the two runs --------------------------------------------


class ResolveRepoOutputTests(ResolveRepoTestCase):
    def test_resolve_repo_prints_one_json_line_with_every_key_sorted(self):
        """Drives `cmd_resolve_repo` in the read-only run and in the start run."""

        mount = self.start_mount()
        self.announce(mount)
        for name, argv in (("read-only", []), ("start", ["--session=c15"])):
            with self.subTest(run=name):
                code, out, err = self.run_resolve(*argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(
                    (out.count("\n"), out.endswith("\n"), "\r" in out), (1, True, False)
                )
                line = json.loads(out)
                self.assertEqual(list(line), KEYS, "eight keys, sorted")
                self.assertNotIn("announce", line)
                self.assertEqual(
                    (line["basis"], line["repo"], line["level"]), ("org_default", REPO, "write")
                )
                self.assertIs(line["announced"], True)
                if name == "read-only":
                    self.assertIsNone(line["provision"])
                    self.assertIsNone(line["origin"])
                else:
                    self.assertEqual(list(line["provision"]), ["branch", "message", "status"])
                    self.assertEqual(line["origin"], REPO)
        self.assertNotIn("announced_now", self.record("c15"))

    def test_resolve_repo_under_a_flag_or_a_file_sends_nothing(self):
        """Drives `resolve-repo`'s first two steps, which make no request."""

        mount = self.start_mount()
        code, out, err = self.run_resolve("--repo", "acme/x")
        self.assertEqual((code, self.said(err)), (0, []))
        line = json.loads(out)
        self.assertEqual(
            (line["basis"], line["repo"], line["level"], line["announced"], line["provision"]),
            ("flag", "acme/x", None, None, None),
        )
        self.assertFalse(self.checkpoints().exists(), "the read-only run writes no record")

        (self.project / ".semanticly").write_text("acme/checkout\n", encoding="utf-8")
        code, out, err = self.run_resolve()
        self.assertEqual((code, json.loads(out)["basis"]), (0, "file"))
        self.assertFalse(self.checkpoints().exists())

        line, err = self.start("c16")
        self.assertEqual(
            (line["basis"], line["repo"], line["origin"]),
            ("file", "acme/checkout", "acme/checkout"),
        )
        record = self.record("c16")
        self.assertEqual(
            (
                record["basis"],
                record["repo"],
                record["origin"],
                record["level"],
                record["provision"],
                record["reason"],
            ),
            ("file", "acme/checkout", "acme/checkout", None, None, None),
        )
        self.assertEqual(record["account"], self.account())
        self.assertIsInstance(record["written_at"], float)
        self.assertEqual(mount.requests, [], "no run under a flag or a file sent a request")

    def test_resolve_repo_never_exits_1(self):
        """Drives `resolve-repo` over a refusal, an HTTP error and no connection."""

        sentence = "This token lacks the `write` scope."
        cases = (
            ("a refusal", {"list_repos": fakes.refusal("missing_scope", sentence)}, sentence),
            (
                "an HTTP error",
                {
                    "initialize": fakes.http_answer(
                        503, {"error": {"code": "queue_unavailable", "message": "Try again."}}
                    )
                },
                "queue_unavailable",
            ),
        )
        for name, script, expected in cases:
            with self.subTest(failure=name):
                self.start_mount(script)
                code, out, err = self.run_resolve()
                self.assertEqual(code, 0)
                line = json.loads(out)
                self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
                self.assertEqual(len(self.said(err)), 1, err)
                self.assertIn(expected, err)
        with self.subTest(failure="no connection"):
            mount = self.start_mount()
            mount.close()
            with mock.patch.object(cli, "START_LOOKUP_RETRY_WAIT", 0.01):
                line, err = self.start("c17")
            self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
            self.assertEqual(len(self.said(err)), 1, err)

    def test_a_malformed_file_or_config_exits_2_and_writes_no_record(self):
        """Drives `resolve-repo` over a `.semanticly` and a `config.json` that do not parse."""

        for name in ("a malformed file", "a malformed config"):
            with self.subTest(case=name):
                self.start_mount()
                self.plant("c18")
                marker = self.project / ".semanticly"
                marker.unlink(missing_ok=True)
                if name == "a malformed file":
                    marker.write_text("not a repo\n", encoding="utf-8")
                else:
                    (self.home / "config.json").write_text("{not json", encoding="utf-8")
                for argv, record_stays in (([], True), (["--session=c18"], False)):
                    self.plant("c18")
                    code, out, err = self.run_resolve(*argv)
                    self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                    self.assertEqual(len(self.said(err)), 1, err)
                    self.assertEqual(self.record_path("c18").exists(), record_stays)
                self.record_path("c18").unlink(missing_ok=True)

    def test_the_read_only_run_reads_and_writes_no_record(self):
        """Drives `resolve-repo` with no `--session` over a planted default record."""

        mount = self.start_mount()
        self.announce(mount)
        self.plant("c19", origin="acme/old")
        before = self.files_under_home()
        code, out, err = self.run_resolve()
        self.assertEqual(code, 0, err)
        line = json.loads(out)
        self.assertEqual((line["origin"], line["provision"]), (None, None))
        self.assertEqual(self.tool_names(mount), ["list_repos"], "a fresh lookup, not the record")
        self.assertEqual(self.files_under_home(), before)

    def test_repo_with_session_is_a_usage_error(self):
        """Drives `resolve-repo`'s flag check, which comes before any request."""

        mount = self.start_mount()
        planted = self.plant("c21")
        code, out, err = self.run_resolve("--repo=acme/x", "--session=c21")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertTrue("--repo" in err and "--session" in err, "the line names both flags")
        self.assertEqual(mount.requests, [])
        self.assertEqual(self.record("c21"), planted)

    def test_every_none_answer_is_recorded_with_its_reason(self):
        """Drives the start run over the six reasons a default is no answer."""

        text, structured = fakes.repos_content(ROWS, ORG_DEFAULT)
        ghost = {"repo": "acme/ghost", "repo_basis": "org_default"}
        cases = {
            "not_signed_in": ({}, {"signed_in": False}),
            "old_server": ({"list_repos": fakes.repos_answer(ROWS, fakes.ABSENT)}, {}),
            "no_default": ({"list_repos": fakes.repos_answer(ROWS, None)}, {}),
            "basis_not_default": (
                {"list_repos": fakes.repos_answer(ROWS, {"repo": REPO, "repo_basis": "only_repo"})},
                {},
            ),
            "default_unusable": ({"list_repos": fakes.repos_answer(ROWS, ghost)}, {}),
            "unavailable": ({"list_repos": fakes.refusal("missing_scope", "No.")}, {}),
        }
        for reason, (script, kwargs) in cases.items():
            with self.subTest(reason=reason):
                mount = self.start_mount(script, **kwargs)
                line, err = self.start(f"c22-{reason}")
                self.assertEqual(
                    (line["basis"], line["reason"], line["repo"]), ("none", reason, None)
                )
                if reason == "unavailable":
                    self.assertEqual(len(self.said(err)), 1, err)
                else:
                    self.assertEqual(self.said(err), [])
                record = self.record(f"c22-{reason}")
                self.assertEqual(
                    (
                        record["basis"],
                        record["reason"],
                        record["repo"],
                        record["origin"],
                        record["provision"],
                        record["level"],
                    ),
                    ("none", reason, None, None, None, None),
                )
                self.assertEqual(record["account"], self.account())
                if reason == "not_signed_in":
                    self.assertEqual(mount.connections, 0)

    def test_no_line_record_or_log_carries_a_token(self):
        """Drives a minting start run, and one the keychain refuses, then reads every file."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        output = []
        line, err = self.start("c24a")
        output += [json.dumps(line), err]
        self.assertEqual(len(self.mints(mount)), 1, "the run minted")
        mount2 = self.start_mount(repo_token=False)
        self.announce(mount2)
        self.shim.refuse_store()
        line, err = self.start("c24b")
        output += [json.dumps(line), err]
        for path, content in self.files_under_home().items():
            output.append(content.decode("utf-8", "replace"))
        everything = "\n".join(output)
        for secret in (UNSCOPED_SECRET, REPO_SECRET):
            self.assertNotIn(secret, everything)
        self.assertTrue(
            any("mint-stop" in path for path in self.files_under_home()),
            "the refused store left a mint stop to read",
        )

        with self.subTest(token="SEMANTICLY_TOKEN"):
            sentinel = "slt_sentinel_c24_0123456789abcdef"
            mount = self.start_mount(signed_in=False)
            self.announce(mount)
            os.environ["SEMANTICLY_TOKEN"] = sentinel
            self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
            seen = []
            for session, script in (
                ("c24-ok", None),
                ("c24-refused", fakes.refusal("missing_scope", "No.")),
            ):
                if script:
                    mount.script["list_repos"] = script
                code, out, err = self.run_resolve(f"--session={session}")
                self.assertEqual(code, 0, err)
                seen += [out, err]
            for path, content in self.files_under_home().items():
                seen.append(content.decode("utf-8", "replace"))
            self.assertNotIn(sentinel, "\n".join(seen))
            self.assertTrue(self.record_path("c24-ok").exists())


class ResolveRepoProvisionTests(ResolveRepoTestCase):
    def test_the_start_run_mints_once_and_provisions_both_connections_without_polling(self):
        """Drives the start run under an announced default with no repository token."""

        for name, answer, status in (
            ("200", bound_answer(), "bound"),
            ("202", fakes.http_answer(202, {"retry_after_seconds": 0.05}), "pending"),
        ):
            with self.subTest(answer=name):
                mount = self.start_mount({f"POST {PROVISION_PATH}": answer}, repo_token=False)
                self.announce(mount)
                line, _ = self.start(f"c25-{name}")
                self.assertEqual(line["provision"]["status"], status)
                self.assertEqual([r["body"] for r in self.mints(mount)], [{"repo": REPO}])
                self.assertEqual(
                    self.mints(mount)[0]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}"
                )
                bodies = [r["body"] for r in self.provisions(mount)]
                self.assertEqual(bodies, [{}, {"client_id": cli.CLAUDE_CODE_CLIENT_ID}])
                for request in self.provisions(mount):
                    self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
                self.assertEqual(self.tool_names(mount), ["list_repos"])

    def test_a_later_session_sends_one_empty_provision_call_and_no_mint(self):
        """Drives the start run with the repository token held."""

        mount = self.start_mount()
        self.announce(mount)
        line, _ = self.start()
        self.assertEqual(
            line["provision"], {"branch": "agents/dana", "message": None, "status": "bound"}
        )
        self.assertEqual(self.mints(mount), [])
        self.assertEqual([r["body"] for r in self.provisions(mount)], [{}])
        self.assertEqual(
            self.provisions(mount)[0]["headers"]["authorization"], f"Bearer {REPO_SECRET}"
        )

    def test_provision_reports_each_of_its_seven_statuses(self):
        """Drives the start run over each answer of the `{}` call and each way it is not made."""

        refused_mint = fakes.http_answer(401, UNAUTHORIZED)
        cases = (
            ("bound", {}, {}, "bound", "agents/dana", None),
            (
                "pending",
                {f"POST {PROVISION_PATH}": fakes.http_answer(202, {"retry_after_seconds": 5})},
                {},
                "pending",
                None,
                None,
            ),
            (
                "no_branch",
                {f"POST {PROVISION_PATH}": fakes.http_answer(422, NO_BRANCH)},
                {},
                "failed",
                None,
                NO_BRANCH["error"]["message"],
            ),
            # `missing_scope` is in EXPIRED_TOKEN_CODES (Task 7), so the arm takes the first
            # refusal, re-mints and sends `{}` again. The mount refuses that one too, which
            # is failure points row g and §5.2 row 13. The lookup said `write`, so the
            # second refusal is abnormal and the run reports `failed` (the owner's ruling,
            # the fix round's Q1).
            (
                "403",
                {f"POST {PROVISION_PATH}": fakes.http_answer(403, MISSING_SCOPE)},
                {},
                "failed",
                None,
                None,
            ),
            (
                "500",
                {
                    f"POST {PROVISION_PATH}": fakes.http_answer(
                        500, {"error": {"code": "internal", "message": "Oops."}}
                    )
                },
                {},
                "unanswered",
                None,
                None,
            ),
            (
                "a refused mint",
                {"POST /mcp/cli-token": refused_mint},
                {"repo_token": False},
                "no_token",
                None,
                None,
            ),
            (
                "a reader",
                {"list_repos": fakes.repos_answer(rows_at("read"), ORG_DEFAULT)},
                {},
                "reader",
                None,
                None,
            ),
        )
        for name, script, kwargs, status, branch, message in cases:
            with self.subTest(case=name):
                mount = self.start_mount(script, **kwargs)
                self.announce(mount, variant="read" if name == "a reader" else "write")
                line, _ = self.start(f"c27-{name}")
                self.assertEqual(
                    line["provision"], {"branch": branch, "message": message, "status": status}
                )
                self.assertEqual(self.record(f"c27-{name}")["provision"], status)
                if name in ("a refused mint", "a reader"):
                    self.assertEqual(self.provisions(mount), [])

        with self.subTest(case="a stalled answer"):
            self.cap("2.6")
            mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.stalled(bound_answer())})
            self.announce(mount)
            started = time.monotonic()
            line, _ = self.start("c27-stalled")
            self.assertLess(time.monotonic() - started, 2.5)
            self.assertEqual(line["provision"]["status"], "unanswered")

    def test_an_unannounced_default_sends_the_lookup_alone_and_writes_no_entry(self):
        """Drives step 2a of the start run, at both levels, with and without SEMANTICLY_TOKEN."""

        for level in ("read", "write"):
            for token_set in (False, True):
                with self.subTest(level=level, token_set=token_set):
                    mount = self.start_mount(
                        {"list_repos": fakes.repos_answer(rows_at(level), ORG_DEFAULT)},
                        repo_token=False,
                    )
                    if token_set:
                        os.environ["SEMANTICLY_TOKEN"] = "slt_ci_0123456789"
                        self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                    session = f"c28-{level}-{token_set}"
                    line, _ = self.start(session)
                    self.assertIs(line["announced"], False)
                    self.assertEqual(
                        line["provision"],
                        {"branch": None, "message": None, "status": "unannounced"},
                    )
                    self.assertEqual(self.record(session)["provision"], "unannounced")
                    self.assertEqual(self.tool_names(mount), ["list_repos"])
                    self.assertEqual(self.other_requests(mount), [])
                    self.assertFalse((self.home / "announced.json").exists())
                    os.environ.pop("SEMANTICLY_TOKEN", None)

        with self.subTest(entry="planted by login"):
            mount = self.start_mount(repo_token=False)
            self.announce(mount)
            line, _ = self.start("c28-planted")
            self.assertIs(line["announced"], True)
            self.assertEqual(len(self.mints(mount)), 1)
            self.assertEqual(len(self.provisions(mount)), 2)

    def test_a_default_announced_at_read_is_unannounced_at_write(self):
        """Drives step 2a over a stored `read` variant and a level of `write`."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount, variant="read")
        line, _ = self.start()
        self.assertEqual((line["announced"], line["provision"]["status"]), (False, "unannounced"))
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))

    def test_a_changed_basis_on_the_same_repository_stays_announced(self):
        """Drives step 2a over an entry written under `org_default` and a `member_default` answer."""

        mount = self.start_mount(resolved=MEMBER_DEFAULT)
        self.announce(mount)
        line, _ = self.start()
        self.assertEqual((line["basis"], line["announced"]), ("member_default", True))

    def test_a_failed_mint_or_provision_still_prints_the_line(self):
        """Drives the start run into a refused mint, a `422` and a `500`."""

        cases = (
            (
                "a refused mint",
                {"POST /mcp/cli-token": fakes.http_answer(401, UNAUTHORIZED)},
                {"repo_token": False},
                "no_token",
            ),
            ("a 422", {f"POST {PROVISION_PATH}": fakes.http_answer(422, NO_BRANCH)}, {}, "failed"),
            (
                "a 500",
                {
                    f"POST {PROVISION_PATH}": fakes.http_answer(
                        500, {"error": {"code": "internal", "message": "Oops."}}
                    )
                },
                {},
                "unanswered",
            ),
        )
        for name, script, kwargs, status in cases:
            with self.subTest(case=name):
                mount = self.start_mount(script, **kwargs)
                self.announce(mount)
                line, err = self.start(f"c31-{name}")
                self.assertEqual(line["provision"]["status"], status)
                self.assertEqual(len(self.said(err)), 1, err)

    def test_semanticly_token_skips_the_mint_and_the_provision(self):
        """Drives the start run under an announced default with SEMANTICLY_TOKEN and no keychain."""

        mount = self.start_mount(signed_in=False)
        self.announce(mount)
        os.environ["SEMANTICLY_TOKEN"] = "slt_ci_0123456789"
        self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
        line, _ = self.start()
        self.assertIsNone(line["provision"])
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))

    def test_resolve_repo_writes_neither_config_json_nor_semanticly(self):
        """Drives a minting start run and compares `config.json` and the project's files."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        config = (self.home / "config.json").read_bytes()
        project = sorted(p.name for p in self.project.iterdir())
        self.start()
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual((self.home / "config.json").read_bytes(), config)
        self.assertEqual(sorted(p.name for p in self.project.iterdir()), project)

    def test_only_the_start_run_mints(self):
        """Drives the read-only run, and a start run under an unannounced default."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        code, _, err = self.run_resolve()
        self.assertEqual(code, 0, err)
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))
        mount = self.start_mount(repo_token=False)
        line, _ = self.start("c34")
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))

    def test_only_the_start_run_writes_the_record(self):
        """Drives the read-only run and `recall --session`, then the start run's write."""

        mount = self.start_mount({"recall": fakes.tool_result("", RECALLED)})
        self.announce(mount)
        self.plant("c35")
        before = self.record_path("c35").read_bytes()
        self.run_resolve()
        code, _, err = self.run_cli(["recall", "--session", "c35", "refunds"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.record_path("c35").read_bytes(), before)

        calls = []
        real = os.replace

        def spy(source, target, *args, **kwargs):
            calls.append((str(source), str(target)))
            return real(source, target, *args, **kwargs)

        with mock.patch.object(os, "replace", spy):
            self.start("c35")
        written = [(s, t) for s, t in calls if t.endswith("c35.repo.json")]
        self.assertEqual(len(written), 1)
        self.assertEqual(os.path.dirname(written[0][0]), os.path.dirname(written[0][1]))
        self.assertEqual(
            [p.name for p in self.checkpoints().glob("*c35.repo.json*")],
            ["c35.repo.json"],
            "no temp file is left",
        )

    def test_no_resolve_repo_run_writes_announced_json(self):
        """Drives both runs, both levels and both states, then every flag the parser lacks."""

        for announced in (True, False):
            for level in ("read", "write"):
                with self.subTest(announced=announced, level=level):
                    mount = self.start_mount(
                        {"list_repos": fakes.repos_answer(rows_at(level), ORG_DEFAULT)}
                    )
                    (self.home / "announced.json").unlink(missing_ok=True)
                    if announced:
                        self.announce(mount, variant=level)
                    path = self.home / "announced.json"
                    before = path.read_bytes() if path.exists() else None
                    self.run_resolve()
                    self.start(f"c36-{announced}-{level}")
                    self.assertEqual(path.read_bytes() if path.exists() else None, before)
        for flag in ("--provision", "--mark-announced", "--under-default"):
            with self.subTest(flag=flag):
                mount = self.start_mount()
                code, out, err = self.run_resolve(flag)
                self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                self.assertEqual(mount.requests, [])

    def test_no_run_deletes_an_announced_entry(self):
        """Drives start runs over another default, no default and a return to the first."""

        mount = self.start_mount()
        self.announce(mount)
        path = self.home / "announced.json"
        entries = json.loads(path.read_text(encoding="utf-8"))
        host = urllib.parse.urlsplit(mount.url).netloc
        entries["announced"][f"{USERNAME}@{host}:acme/old"] = {
            "at": "2026-11-20T10:00:00Z",
            "statements": 1,
            "variant": "write",
        }
        path.write_text(json.dumps(entries), encoding="utf-8")
        before = path.read_bytes()
        docs_rows = [ROWS[0], {**ROWS[1], "level": "write"}]
        mount.script["list_repos"] = fakes.repos_answer(
            docs_rows, {"repo": "acme/docs", "repo_basis": "org_default"}
        )
        line, _ = self.start("c38-a")
        self.assertEqual((line["repo"], line["announced"]), ("acme/docs", False))
        mount.script["list_repos"] = fakes.repos_answer(ROWS, None)
        self.start("c38-b")
        self.assertEqual(path.read_bytes(), before)
        mount.script["list_repos"] = fakes.repos_answer(ROWS, ORG_DEFAULT)
        line, _ = self.start("c38-c")
        self.assertEqual((line["repo"], line["announced"]), (REPO, True))

    def test_a_bare_404_from_provision_reads_as_unsupported(self):
        """Drives the start run over a `404` with no envelope, an empty `405` and an enveloped `404`."""

        cases = (
            ("a bare 404", fakes.http_answer(404, text="404 page not found"), "unsupported"),
            ("an empty 405", fakes.http_answer(405), "unsupported"),
            (
                "an enveloped 404",
                fakes.http_answer(
                    404, {"error": {"code": "no_such_repo", "message": "No repository."}}
                ),
                "failed",
            ),
        )
        for name, answer, status in cases:
            with self.subTest(answer=name):
                mount = self.start_mount({f"POST {PROVISION_PATH}": answer})
                self.announce(mount)
                line, err = self.start(f"c63-{name}")
                self.assertEqual(line["provision"]["status"], status)
                if status == "unsupported":
                    self.assertEqual(
                        (self.said(err), line["provision"]["message"], line["provision"]["branch"]),
                        ([], None, None),
                    )

    def test_a_401_on_the_repository_token_gets_no_new_mint(self):
        """Drives the start run over a `401` on the `{}` call, then the stop it leaves."""

        mount = self.start_mount(
            {
                f"POST {PROVISION_PATH}": fakes.http_answer(401, UNAUTHORIZED),
                "recall": fakes.tool_result("", RECALLED),
            }
        )
        self.announce(mount)
        line, _ = self.start("c65")
        self.assertEqual(line["provision"], {"branch": None, "message": None, "status": "no_token"})
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(len(self.provisions(mount)), 1)
        stop = self.home / "mint-stop.json"
        self.assertTrue(stop.exists())
        self.assertIn(
            f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}", stop.read_text(encoding="utf-8")
        )

        mount.requests.clear()
        self.start("c65-again")
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))

        mount.requests.clear()
        code, _, err = self.run_cli(["recall", "refunds"])
        self.assertEqual(code, 0, err)
        [recall] = [c for c in self.tool_calls(mount) if c["name"] == "recall"]
        self.assertEqual(recall["bearer"], f"Bearer {UNSCOPED_SECRET}")
        code, _, err = self.run_cli(["remember", "a fact"])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn(NO_TOKEN_RUN_LOGIN, err)

    def test_the_start_run_re_mints_after_an_expired_provision_and_writes_no_stop(self):
        """C-255. Drives the start run over a `401 token_expired` on the `{}` call.

        The held token is replaced by one mint under the sign-in token, and the
        `{}` call goes once more under the new one. The mint leaves no stop.
        The run's one stderr line is `TOKEN_EXPIRED_LINE`, and no
        `{"client_id"}` call follows the re-mint.
        """

        mount = self.start_mount(
            {f"POST {PROVISION_PATH}": [fakes.http_answer(401, EXPIRED), bound_answer()]}
        )
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        line, err = self.start("c255")
        self.assertEqual(
            line["provision"], {"branch": "agents/dana", "message": None, "status": "bound"}
        )
        self.assertEqual(self.said(err), [contract.TOKEN_EXPIRED_LINE.format(repo=REPO)], err)
        self.assertEqual(
            [r["body"] for r in self.provisions(mount)],
            [{}, {}],
            "a call other than the two `{}` calls followed the re-mint",
        )
        self.assertEqual(
            [r["body"] for r in self.mints(mount)],
            [{"repo": REPO}],
            "the expired token was not replaced by exactly one mint",
        )
        self.assertEqual(
            self.mints(mount)[0]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}"
        )
        empty = [r for r in self.provisions(mount) if r["body"] == {}]
        self.assertEqual(
            [r["headers"]["authorization"] for r in empty],
            [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"],
        )
        order = [
            r["path"]
            for r in mount.requests
            if r["path"] != "/mcp" and (r["path"] == "/mcp/cli-token" or r["body"] == {})
        ]
        self.assertEqual(order, [PROVISION_PATH, "/mcp/cli-token", PROVISION_PATH])
        self.assertFalse((self.home / "mint-stop.json").exists(), "the expiry wrote a stop")
        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        self.assertEqual(self.shim.entries()[("semanticly", account)], REPO_SECRET)

    def test_the_start_run_keeps_one_deadline_for_the_second_provision_call_after_a_re_mint(self):
        """Task 3 done-check. Drives the start run with the second `{}` call stalled.

        The deadline is 4.0 s, so the arm's seven keychain runs fit before the
        stalled call. The call that follows the re-mint is the last request
        the run sends, and a call that gets no answer is `unanswered`.
        """

        self.cap("6.0")
        mount = self.start_mount(
            {
                f"POST {PROVISION_PATH}": [
                    fakes.http_answer(401, EXPIRED),
                    fakes.stalled(bound_answer()),
                ]
            }
        )
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        started = time.monotonic()
        line, _ = self.start("t3-deadline")
        self.assertLess(time.monotonic() - started, 5.9)
        self.assertEqual(line["provision"]["status"], "unanswered")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(
            [r["body"] for r in self.provisions(mount)],
            [{}, {}],
            "no request starts after the deadline",
        )

    def test_a_second_expiry_in_the_start_run_reports_unanswered_and_mints_no_more(self):
        """Section 5.2, the start run's row. Drives two `401 token_expired` answers to the `{}` call.

        The arm runs once. The second refusal is `unanswered`, and the run
        writes no stop.
        """

        mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(401, EXPIRED)})
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        line, err = self.start("t3-second")
        self.assertEqual(line["provision"]["status"], "unanswered")
        [said] = self.said(err)
        self.assertIn(said, plan().floor_lines(REPO, 0, 2), "the arm's last line is not the run's")
        self.assertNotIn("semanticly login", err)
        self.assertNotIn(contract.TOKEN_EXPIRED, err, "the refusal reached stderr")
        self.assertEqual(len(self.mints(mount)), 1, "a second token was requested")
        self.assertEqual([r["body"] for r in self.provisions(mount) if r["body"] == {}], [{}, {}])
        self.assertFalse((self.home / "mint-stop.json").exists(), "the expiry wrote a stop")

        # The change reaches the arm's line alone. A lookup that fails and a record
        # that cannot be replaced still print what they printed.

        with self.subTest(case="a lookup that fails"):
            mount = self.start_mount(
                {
                    "initialize": fakes.http_answer(
                        503, {"error": {"code": "internal", "message": "Oops."}}
                    )
                }
            )
            self.announce(mount)
            line, err = self.start("t3-lookup")
            self.assertEqual(self.said(err), ["semanticly: 503 internal \N{EM DASH} Oops."])
        with self.subTest(case="a record whose delete fails"):
            mount = self.start_mount()
            self.announce(mount)
            self.plant("t3-record")
            real = os.unlink

            def refuse(path, *args, **kwargs):
                if str(path).endswith(".repo.json"):
                    raise PermissionError(13, "in use")
                return real(path, *args, **kwargs)

            with mock.patch.object(os, "unlink", refuse), mock.patch.object(os, "remove", refuse):
                line, err = self.start("t3-record")
            self.assertEqual(
                self.said(err),
                [
                    "semanticly: could not delete this session's earlier record (in use), so the "
                    "session sends nothing until its next session start."
                ],
            )

    def test_the_start_run_keeps_a_token_minted_within_the_floor_and_mints_nothing(self):
        """Section 5.2, the floor. Drives an expiry for a token `mint-times.json` records as a minute old."""

        mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(401, EXPIRED)})
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 60}}), encoding="utf-8"
        )
        line, err = self.start("t3-floor")
        self.assertEqual(line["provision"]["status"], "unanswered")
        [said] = self.said(err)
        self.assertIn(said, plan().floor_lines(REPO, 60, 62))
        self.assertFalse((self.home / "mint-stop.json").exists(), "the floor wrote a stop")
        self.assertEqual(self.mints(mount), [], "a mint was sent inside the floor")
        self.assertEqual(self.shim.deletes(), [], "the token was deleted inside the floor")
        self.assertEqual(self.shim.entries()[("semanticly", account)], OLD_SECRET)
        self.assertEqual(
            [r["headers"]["authorization"] for r in self.provisions(mount)],
            [f"Bearer {OLD_SECRET}"],
        )

    def test_a_mint_the_keychain_refuses_is_not_repeated_at_the_next_start(self):
        """Drives the start run with a keychain stand-in that refuses every store."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.shim.refuse_store()
        line, err = self.start("c66")
        self.assertEqual(line["provision"]["status"], "no_token")
        self.assertEqual(self.said(err), [KEYCHAIN_REFUSED.strip()])
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.provisions(mount), [])
        self.assertTrue((self.home / "mint-stop.json").exists())

        mount.requests.clear()
        self.start("c66-again")
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))
        for path, content in self.files_under_home().items():
            self.assertNotIn(REPO_SECRET.encode(), content, path)


OTHER_RUN_SECRET = "slt_repo_other_run_00112233445566778899aabbcc"
EXPIRED_REFUSAL = "semanticly: 401 token_expired \N{EM DASH} The token has expired."


class StartRunExpiryTests(ResolveRepoTestCase):
    """The start run's re-mint arm, and the status and the one stderr line each way it ends."""

    def expired_start(self, *, mint: dict | None = None, first=None) -> fakes.FakeMount:
        """A start run whose first `{}` call is refused `token_expired` under a held old token.

        `first` replaces that refusal, and `mint` replaces the mint's answer.
        """

        script = {
            f"POST {PROVISION_PATH}": [first or fakes.http_answer(401, EXPIRED), bound_answer()]
        }
        if mint is not None:
            script["POST /mcp/cli-token"] = mint
        mount = self.start_mount(script)
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        return mount

    def stop_path(self):
        return self.home / "mint-stop.json"

    def plant_stop(self, mount: fakes.FakeMount) -> None:
        """A mint stop for the repository's account, as another run leaves one."""

        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        self.stop_path().write_text(
            json.dumps({"stops": {account: {"written_at": time.time()}}}), encoding="utf-8"
        )

    def empty_calls(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in self.provisions(mount) if r["body"] == {}]

    def test_the_start_run_names_the_replacement_line_after_a_new_token_for_missing_scope(self):
        """Statement 109. A `{}` call refused `missing_scope`, re-minted and answered, prints `ac-cli-token-replaced`.

        The run's one stderr line is `TOKEN_REPLACED_LINE`, and it is not the line that says a
        token had expired, because Semantic.ly said no such thing.
        """

        mount = self.expired_start(first=fakes.http_answer(403, MISSING_SCOPE))
        line, err = self.start("s109")
        self.assertEqual(line["provision"]["status"], "bound")
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.said(err), [plan().TOKEN_REPLACED_LINE.format(repo=REPO)], err)

    def test_a_second_missing_scope_after_a_new_token_fails_with_one_abnormal_line_and_the_record(
        self,
    ):
        """Q1. The lookup said `write`, the arm minted a new token, and `{}` is refused `missing_scope` again.

        The status is `failed` with no message. The run's one stderr line is
        `MISSING_SCOPE_FRESH_LINE`, which says the second refusal is abnormal and is neither the
        floor's line nor the expiry's. The refusal record is written for the new token.
        """

        mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(403, MISSING_SCOPE)})
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        line, err = self.start("q1")
        self.assertEqual(line["provision"], {"branch": None, "message": None, "status": "failed"})
        self.assertEqual(len(self.mints(mount)), 1, "a second token was requested")
        name = hashlib.sha256(
            f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}".encode()
        ).hexdigest()[:32]
        record = json.loads((self.home / "refused" / f"{name}.json").read_text(encoding="utf-8"))
        self.assertEqual((record["code"], record["carried"]), ("missing_scope", True))
        for age in range(0, 3):
            self.assertNotIn(plan().EXPIRY_FLOOR_LINE.format(repo=REPO, age=age), err)
            self.assertNotIn(plan().FLOOR_REFUSED_LINE.format(repo=REPO, age=age), err)
        [said] = self.said(err)
        self.assertEqual(said, plan().MISSING_SCOPE_FRESH_LINE.format(repo=REPO))
        self.assertIn(f"`{REPO}`", said)
        self.assertIn("abnormal", said)
        self.assertNotEqual(said, contract.TOKEN_EXPIRED_LINE.format(repo=REPO))
        for age in range(0, 3):
            self.assertNotEqual(said, plan().EXPIRY_FLOOR_LINE.format(repo=REPO, age=age))

    def connector_refused_start(self):
        """A start run with no token held: the mint and the `{}` call succeed and the connector's call is refused `missing_scope`."""

        def provision(body):
            if isinstance(body, dict) and "client_id" in body:
                return fakes.http_answer(403, MISSING_SCOPE)
            return bound_answer()

        mount = self.start_mount({f"POST {PROVISION_PATH}": provision}, repo_token=False)
        self.announce(mount)
        return mount

    def refusal_file(self, mount: fakes.FakeMount) -> "Path":
        name = hashlib.sha256(
            f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}".encode()
        ).hexdigest()[:32]
        return self.home / "refused" / f"{name}.json"

    def test_a_connector_call_refused_missing_scope_in_the_start_run_writes_the_record_and_prints_one_line(
        self,
    ):
        """A51. The record is written with `carried` true and the run still prints exactly one stderr line."""

        mount = self.connector_refused_start()
        line, err = self.start("a51")
        # The record holds every capture back for the hour, so no token is usable for
        # uploads: the run reports none held (scope-keeper's Medium on 33fd268).
        self.assertIs(line["token_held"], False, line)
        self.assertTrue(self.refusal_file(mount).exists(), "the refusal left no record")
        record = json.loads(self.refusal_file(mount).read_text(encoding="utf-8"))
        self.assertEqual((record["code"], record["carried"]), ("missing_scope", True))
        self.assertEqual(len(self.said(err)), 1, err)

    def test_a_connector_call_refused_in_the_start_run_with_no_record_written_deletes_the_token_and_prints_the_unrecorded_line_alone(
        self,
    ):
        """A51. The write fails: the token is deleted, and the run's one stderr line is `ac-cli-refused-unrecorded`."""

        mount = self.connector_refused_start()
        (self.home / "refused").write_text("", encoding="utf-8")
        line, err = self.start("a51-unrecorded")
        self.assertIs(line["token_held"], False, line)
        unrecorded = (
            f"semanticly: Semantic.ly refused the token for `{REPO}`, and the plugin could not "
            "record that, so it was deleted from the keychain."
        )
        self.assertEqual(self.said(err), [unrecorded], err)
        self.assertIsNone(cli.keychain_get(REPO, origin=mount.url), "the refused token was kept")

    def test_the_abnormal_line_for_a_second_missing_scope_is_the_owners_text_to_the_byte(self):
        """cli-81. The line is compared with the owner's bytes, not with the CLI's own constant.

        It says the hooks send nothing until the next session start, which is true of the
        session's record and not of a later start.
        """

        from test_ingest import MISSING_SCOPE_FRESH_LINE as OWNERS_LINE

        mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(403, MISSING_SCOPE)})
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        _, err = self.start("cli-81")
        self.assertEqual(self.said(err), [OWNERS_LINE.format(repo=REPO)])
        self.assertTrue(
            OWNERS_LINE.endswith("The hooks send nothing until the next session start.")
        )

    def test_a_second_start_in_the_same_session_after_the_abnormal_refusal_sends_nothing_under_the_refused_token(
        self,
    ):
        """cli-81. A compaction or a resume runs the start again with the record standing.

        The first start ends `failed` with the abnormal line. The second sends no `{}` call and
        no mint, reports `unanswered`, and says nothing under the refused token goes out. A
        `recall` after it goes under the sign-in token, never the refused one.
        """

        from test_ingest import MISSING_SCOPE_FRESH_LINE as OWNERS_LINE

        mount = self.start_mount(
            {
                f"POST {PROVISION_PATH}": fakes.http_answer(403, MISSING_SCOPE),
                "recall": fakes.tool_result("", RECALLED),
            }
        )
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        first, err = self.start("cli-81-twice")
        self.assertEqual(first["provision"]["status"], "failed")
        self.assertEqual(self.said(err), [OWNERS_LINE.format(repo=REPO)])
        self.assertEqual(len(self.mints(mount)), 1)

        mount.requests.clear()
        second, err = self.start("cli-81-twice")
        self.assertEqual(second["provision"]["status"], "unanswered")
        self.assertIs(second["token_held"], False)
        self.assertEqual(
            (self.mints(mount), self.provisions(mount)),
            ([], []),
            "the second start sent a mint or a provision call",
        )
        refused = [
            r
            for r in mount.requests
            if r["headers"].get("authorization") == f"Bearer {REPO_SECRET}"
        ]
        self.assertEqual(refused, [], "a request went under the refused token")

        mount.requests.clear()
        code, _, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
        self.assertEqual(code, 0, err)
        bearers = {c["bearer"] for c in self.tool_calls(mount)}
        self.assertNotIn(f"Bearer {REPO_SECRET}", bearers)
        self.assertEqual(bearers, {f"Bearer {UNSCOPED_SECRET}"})

    def test_the_start_run_keeps_a_token_refused_missing_scope_inside_the_floor_and_says_it_was_refused(
        self,
    ):
        """Q2. A floor that keeps a token for a code other than `token_expired` says the server refused it.

        The line is `FLOOR_REFUSED_LINE`, which holds no word of an expiry. The token is kept and
        nothing is minted.
        """

        mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(403, MISSING_SCOPE)})
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 60}}), encoding="utf-8"
        )
        line, err = self.start("q2")
        self.assertEqual(line["provision"]["status"], "unanswered")
        [said] = self.said(err)
        self.assertIn(
            said,
            {plan().FLOOR_REFUSED_LINE.format(repo=REPO, age=age) for age in range(60, 63)},
            err,
        )
        self.assertEqual(self.mints(mount), [], "a mint was sent inside the floor")
        self.assertEqual(self.shim.entries()[("semanticly", account)], OLD_SECRET)

    def test_a_mint_refused_inside_the_arm_ends_on_its_refusal_with_the_remedy_and_writes_no_stop(
        self,
    ):
        """G-e. Drives a re-mint refused `401`, with each code, under the sign-in token.

        The sign-in token was refused, so `login` is the repair. The status is
        `no_token`, no stop is written and no second `{}` call goes.
        """

        for code in ("token_expired", "invalid_token"):
            with self.subTest(code=code):
                message = "The sign-in is no longer good."
                mount = self.expired_start(
                    mint=fakes.http_answer(401, {"error": {"code": code, "message": message}})
                )
                line, err = self.start(f"g-e-{code}")
                self.assertEqual(line["provision"]["status"], "no_token")
                self.assertEqual(
                    self.said(err),
                    [f"semanticly: 401 {code} \N{EM DASH} {message} {plan().LOGIN_REMEDY}"],
                )
                self.assertFalse(self.stop_path().exists(), "the refused mint wrote a stop")
                self.assertEqual(len(self.empty_calls(mount)), 1, "a second `{}` call went")

    def test_a_token_the_keychain_will_not_store_writes_the_stop_and_one_that_is_late_does_not(
        self,
    ):
        """G-h. Drives the arm's store into a refusal and into the run's deadline.

        A refused store is `no_token` with a stop, because `login` lifts it. A
        store that runs late is `unanswered` with none, because the next
        session start reads the keychain again. Neither sends a second `{}`.
        """

        with self.subTest(store="refused"):
            mount = self.expired_start()
            self.shim.refuse_store()
            self.addCleanup(self.shim.refuse_store, False)
            line, err = self.start("g-h-refused")
            self.assertEqual(line["provision"]["status"], "no_token")
            self.assertEqual(self.said(err), [KEYCHAIN_REFUSED.strip()])
            self.assertTrue(self.stop_path().exists(), "no stop was written")
            self.assertEqual(len(self.empty_calls(mount)), 1, "a second `{}` call went")
        with self.subTest(store="late"):
            self.shim.refuse_store(False)
            self.stop_path().unlink(missing_ok=True)
            self.cap("4")
            mount = self.expired_start()
            self.shim.slow_store(10)
            self.addCleanup(self.shim.slow_store, None)
            with mock.patch.object(cli, "KEYCHAIN_TIMEOUT", 6.0):
                line, err = self.start("g-h-late")
            self.assertEqual(line["provision"]["status"], "unanswered")
            [said] = self.said(err)
            self.assertIn("did not answer in time", said)
            self.assertFalse(self.stop_path().exists(), "a store that ran late wrote a stop")
            self.assertEqual(len(self.empty_calls(mount)), 1, "a second `{}` call went")

    def test_a_mint_that_fails_for_anything_but_a_401_leaves_the_session_unanswered_and_names_no_login(
        self,
    ):
        """G-i. Drives a re-mint, and a first mint with no token held, over each failure but `401`.

        No stop is written, because the next session start requests a token
        again, and `login` repairs nothing there.
        """

        failures = {
            "403": fakes.http_answer(403, MISSING_SCOPE),
            "429": fakes.mint_rate_limited(30),
            "503": fakes.http_answer(503, {"error": {"code": "internal", "message": "Oops."}}),
            "a dropped connection": fakes.reset(),
            "an answer with no token": fakes.http_answer(201, {"repo": REPO}),
            "a redirect": fakes.http_answer(302, None, {"Location": "http://elsewhere.test/mint"}),
            # A chunked answer whose body is no chunk stream raises an `HTTPException`,
            # which the CLI words as an unusable API URL.
            "an unusable answer": fakes.http_answer(
                201, {"repo": REPO}, {"Transfer-Encoding": "chunked"}
            ),
        }
        for group in ("a re-mint", "a first mint"):
            for name, answer in failures.items():
                with self.subTest(group=group, failure=name):
                    if group == "a re-mint":
                        mount = self.expired_start(mint=answer)
                    else:
                        mount = self.start_mount({"POST /mcp/cli-token": answer}, repo_token=False)
                        self.announce(mount)
                    line, err = self.start(f"g-i-{group}-{name}".replace(" ", "-"))
                    self.assertEqual(line["provision"]["status"], "unanswered")
                    self.assertFalse(self.stop_path().exists(), "the failed mint wrote a stop")
                    self.assertNotIn("semanticly login", err)
                    self.assertEqual(
                        len(self.empty_calls(mount)),
                        0 if group == "a first mint" else 1,
                        "a `{}` call followed the failed mint",
                    )

    def refused_while_another_run_stores(self, holder: dict):
        """A first `{}` answer `token_expired`, beside another run that stores a token a second later.

        The start run has written its record of the refusal by then. The other
        run holds the mint's lock until it has stored `OTHER_RUN_SECRET` and its
        mint time, so the time is later than the record's and the record does
        not stand for that token (statement 155).
        """

        (self.home / "mint.lock").write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time(), "nonce": "planted"}),
            encoding="utf-8",
        )

        def store() -> None:
            account = f"{holder['mount'].url.removeprefix('http://')}:{REPO}"
            self.shim.put("semanticly", account, OTHER_RUN_SECRET)
            path = self.home / "mint-times.json"
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            state.setdefault("minted", {})[account] = time.time()
            path.write_text(json.dumps(state), encoding="utf-8")
            (self.home / "mint.lock").unlink(missing_ok=True)

        def refused(body):
            timer = threading.Timer(1.0, store)
            timer.daemon = True
            self.addCleanup(timer.cancel)
            timer.start()
            return fakes.http_answer(401, EXPIRED)

        return refused

    def test_a_token_another_run_stored_is_used_and_a_delete_that_does_not_take_relays_no_remedy(
        self,
    ):
        """G-j. Drives the arm's read of the keychain after a refused `{}` call.

        A token another run stored with no mint time is one the first refusal's
        record stands for, so the arm deletes it and mints, and the run says
        TOKEN_EXPIRED_LINE (statements 125, 134 and 155). A token stored with a
        later mint time is used, in the test after this one. A delete that does
        not take relays the first refusal with no remedy. An arm that reports no
        line leaves the run's one line to a file read's note.
        """

        with self.subTest(case="another run stored a token"):
            holder = {}

            def refused(body):
                self.shim.put(
                    "semanticly",
                    f"{holder['mount'].url.removeprefix('http://')}:{REPO}",
                    OTHER_RUN_SECRET,
                )
                return fakes.http_answer(401, EXPIRED)

            holder["mount"] = mount = self.expired_start(first=refused)
            line, err = self.start("g-j-stored")

            # The first refusal wrote a record, and the stored token has no mint
            # time, so the record stands for it (statements 154 and 155). Nothing
            # goes under it, and the arm replaces it.

            self.assertEqual(line["provision"]["status"], "bound")
            self.assertEqual(self.said(err), [contract.TOKEN_EXPIRED_LINE.format(repo=REPO)], err)
            [deleted] = self.shim.deletes()
            account = f"{mount.url.removeprefix('http://')}:{REPO}"
            self.assertIn(account, deleted["argv"], "the delete named another account")
            self.assertEqual(len(self.mints(mount)), 1)
            self.assertEqual(
                [r["headers"]["authorization"] for r in self.empty_calls(mount)],
                [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"],
            )
        with self.subTest(case="a delete that does not take"):
            mount = self.expired_start()
            self.shim.answer_delete(51, keep=True)
            self.addCleanup(self.shim.answer_delete, None)
            line, err = self.start("g-j-delete")
            self.assertEqual(line["provision"]["status"], "unanswered")
            self.assertEqual(self.said(err), [EXPIRED_REFUSAL], err)
            self.assertEqual(self.mints(mount), [], "a mint was sent")
            self.assertEqual(len(self.empty_calls(mount)), 1)
            self.shim.answer_delete(None)
        with self.subTest(case="a note from a file read, and no line from the arm"):
            holder = {}

            # The other run stores its token and a mint time later than the record's
            # `at`, so the record does not stand and the arm uses the token silently.

            holder["mount"] = mount = self.expired_start(
                first=self.refused_while_another_run_stores(holder)
            )
            self.stop_path().write_text(" " * (cli.STATE_FILE_MAX_BYTES + 10), encoding="utf-8")
            line, err = self.start("g-j-note")
            self.assertEqual(line["provision"]["status"], "bound")
            [said] = self.said(err)
            self.assertIn("mint-stop.json", said)
            self.assertIn("was not read", said)

    def test_a_token_another_run_stored_after_the_refusal_was_recorded_is_used(self):
        """G-j with statement 155. Another run stores a token and its mint time after the first refusal was recorded.

        The time is later than the record's `at`, so the record does not stand
        for it. The token is used with no delete, no mint and no line.
        """

        holder: dict = {}
        holder["mount"] = mount = self.expired_start(
            first=self.refused_while_another_run_stores(holder)
        )
        line, err = self.start("g-j-stored-late")
        self.assertEqual(line["provision"]["status"], "bound")
        self.assertEqual(self.said(err), [], err)
        self.assertEqual(self.shim.deletes(), [], "the other run's token was deleted")
        self.assertEqual(self.mints(mount), [], "a mint was sent")
        self.assertEqual(
            [r["headers"]["authorization"] for r in self.empty_calls(mount)],
            [f"Bearer {OLD_SECRET}", f"Bearer {OTHER_RUN_SECRET}"],
        )

    def test_a_lookup_refused_under_semanticly_token_ends_on_its_sentence_for_both_codes(self):
        """G-n. Drives the start run's lookup under the variable's token.

        The line ends with the sentence for the variable. The session message
        is the `lookup` sentence, and nothing is deleted or minted.
        """

        for code in ("token_expired", "invalid_token"):
            with self.subTest(code=code):
                mount = self.start_mount(
                    {
                        "initialize": fakes.http_answer(
                            401, {"error": {"code": code, "message": "The token has expired."}}
                        )
                    }
                )
                self.announce(mount)
                os.environ["SEMANTICLY_TOKEN"] = OLD_SECRET
                self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                line, err = self.start(f"g-n-{code}")
                self.assertEqual(line["reason"], "unavailable")
                self.assertEqual(
                    self.said(err),
                    [
                        f"semanticly: 401 {code} \N{EM DASH} The token has expired. "
                        f"{plan().ENV_TOKEN_REFUSED}"
                    ],
                )
                self.assertNotIn(OLD_SECRET, err)
                self.assertEqual(self.shim.deletes(), [])
                self.assertEqual(self.mints(mount), [])

    def test_a_stop_another_run_wrote_before_the_arm_read_keeps_the_remedy_and_is_unanswered(self):
        """G-u. Drives the arm's read of the stop, which another run wrote after the first `{}` call.

        No run requests a token while the stop stands, and `login` lifts it,
        so the run's one line is the first refusal with the remedy.
        """

        holder = {}

        def refused(body):
            self.plant_stop(holder["mount"])
            return fakes.http_answer(401, EXPIRED)

        holder["mount"] = mount = self.expired_start(first=refused)
        line, err = self.start("g-u-stop")
        self.assertEqual(line["provision"]["status"], "unanswered")
        self.assertEqual(self.said(err), [f"{EXPIRED_REFUSAL} {plan().LOGIN_REMEDY}"], err)
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(self.shim.deletes(), [])
        with self.subTest(code="missing_scope", part="Task 7.1, parts 1 and 2, row 5d"):
            self.shim.forget(
                "semanticly", f"{urllib.parse.urlsplit(holder['mount'].url).netloc}:{REPO}"
            )
            self.stop_path().unlink(missing_ok=True)

            def scope_refused(body):
                self.plant_stop(holder["mount"])
                return fakes.http_answer(403, SCOPE_LINKED)

            holder["mount"] = mount = self.expired_start(first=scope_refused)
            line, err = self.start("g-u-stop-scope")
            self.assertEqual(line["provision"]["status"], "unanswered")
            self.assertEqual(
                self.said(err), [f"{SCOPE_REFUSED.format(repo=REPO)} {plan().LOGIN_REMEDY}"], err
            )
            self.assertNotIn("/-/tokens", err)
            self.assertEqual(self.mints(mount), [])
            self.assertEqual(self.shim.deletes(), [])


class TokenHeldTests(ResolveRepoTestCase):
    """G-v and G-x. The start run's JSON line and its record say whether the run held a token.

    The tests name the key and count no others, because Task 23 adds `restate`
    beside it. The record holds the value the line holds.
    """

    def account_key(self, mount: fakes.FakeMount) -> str:
        return f"{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"

    def plant_stop(self, mount: fakes.FakeMount) -> None:
        (self.home / "mint-stop.json").write_text(
            json.dumps({"stops": {self.account_key(mount): {"written_at": time.time()}}}),
            encoding="utf-8",
        )

    def run_case(self, name: str, session: str) -> tuple[dict, str]:
        """The start run for `name`, a way a run can end, as its line and its stderr."""

        provision = f"POST {PROVISION_PATH}"
        expired = fakes.http_answer(401, EXPIRED)
        refused = fakes.http_answer(401, UNAUTHORIZED)
        failing = fakes.http_answer(503, {"error": {"code": "internal", "message": "Oops."}})

        def stale(script: dict | None = None, **kwargs) -> fakes.FakeMount:
            """A held old token, whose `{}` call is refused `token_expired` first."""

            mount = self.start_mount(
                {provision: [expired, bound_answer()], **(script or {})}, **kwargs
            )
            self.announce(mount)
            cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
            return mount

        def fresh(script: dict | None = None) -> fakes.FakeMount:
            """No token held, so the run mints one."""

            mount = self.start_mount(script, repo_token=False)
            self.announce(mount)
            return mount

        if name == "a `{}` call answered 200":
            self.announce(self.start_mount())
        elif name == "a `{}` call answered 202":
            self.announce(
                self.start_mount({provision: fakes.http_answer(202, {"retry_after_seconds": 5})})
            )
        elif name == "a `{}` call with no answer":
            self.cap("2.6")
            self.announce(self.start_mount({provision: fakes.stalled(bound_answer())}))
        elif name == "a `{}` call answered 503":
            self.announce(self.start_mount({provision: failing}))
        elif name == "SEMANTICLY_TOKEN":
            self.announce(self.start_mount(signed_in=False))
            os.environ["SEMANTICLY_TOKEN"] = "slt_ci_0123456789"
            self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
        elif name == "a first mint refused 401":
            fresh({"POST /mcp/cli-token": refused})
        elif name == "a re-mint refused 401":
            stale({"POST /mcp/cli-token": refused})
        elif name == "a first mint answered 503":
            fresh({"POST /mcp/cli-token": failing})
        elif name == "a re-mint answered 503":
            stale({"POST /mcp/cli-token": failing})
        elif name == "a store the keychain refused":
            fresh()
            self.shim.refuse_store()
        elif name == "a store past the deadline":
            self.cap("4")
            stale()
            self.shim.slow_store(10)
        elif name == "a keychain read past the deadline":
            self.cap("8")
            mount = self.start_mount()
            self.announce(mount)
            self.shim.slow_read(cli.keychain_account(REPO, mount.url), 5)
        elif name == "a standing stop":
            mount = self.start_mount()
            self.announce(mount)
            self.plant_stop(mount)
        elif name == "the floor":
            mount = self.start_mount({provision: expired})
            self.announce(mount)
            cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
            (self.home / "mint-times.json").write_text(
                json.dumps({"minted": {self.account_key(mount): time.time() - 60}}),
                encoding="utf-8",
            )
        elif name == "a second expiry":
            mount = self.start_mount({provision: expired})
            self.announce(mount)
            cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        elif name == "a delete that did not take":
            stale()
            self.shim.answer_delete(51, keep=True)
        elif name == "a stop another run wrote during the arm":
            holder = {}

            def stopping(body):
                self.plant_stop(holder["mount"])
                return expired

            holder["mount"] = stale({provision: [stopping, bound_answer()]})
        elif name == "a file":
            (self.project / ".semanticly").write_text("acme/checkout\n", encoding="utf-8")
            self.start_mount()
        elif name == "no default":
            self.start_mount(resolved=None)
        else:
            raise AssertionError(name)
        keychain_timeout = (
            0.5 if name == "a keychain read past the deadline" else cli.KEYCHAIN_TIMEOUT
        )
        try:
            with mock.patch.object(cli, "KEYCHAIN_TIMEOUT", keychain_timeout):
                return self.start(session)
        finally:
            self.shim.refuse_store(False)
            self.shim.slow_store(None)
            self.shim.slow_read(None)
            self.shim.answer_delete(None)

    def assert_held(self, names: tuple[str, ...], expected: object) -> None:
        for name in names:
            with self.subTest(run=name):
                session = "tv-" + "".join(c if c.isalnum() else "-" for c in name)
                line, _ = self.run_case(name, session)
                self.assertIn("token_held", line, "the line has no `token_held`")
                self.assertIs(line["token_held"], expected)
                self.assertIs(
                    self.record(session)["token_held"],
                    expected,
                    "the record holds another value than the line",
                )

    def test_the_start_run_holds_a_token_after_a_call_that_went_under_one_and_was_not_refused(self):
        """G-v. Drives a `{}` call answered 200, 202, 503 and not at all, and `SEMANTICLY_TOKEN`."""

        self.assert_held(
            (
                "a `{}` call answered 200",
                "a `{}` call answered 202",
                "a `{}` call with no answer",
                "a `{}` call answered 503",
                "SEMANTICLY_TOKEN",
            ),
            True,
        )

    def test_the_start_run_holds_no_token_where_none_was_requested_stored_or_kept_usable(self):
        """G-v. Drives each way a run ends with no usable token.

        A mint refused or failed, a store the keychain refused or ran late, a
        keychain read that ran late, a standing stop, and a token Semantic.ly
        has just refused, which the floor, a second expiry, a delete that did
        not take and a stop another run wrote all keep.
        """

        self.assert_held(
            (
                "a first mint refused 401",
                "a re-mint refused 401",
                "a first mint answered 503",
                "a re-mint answered 503",
                "a store the keychain refused",
                "a store past the deadline",
                "a keychain read past the deadline",
                "a standing stop",
                "the floor",
                "a second expiry",
                "a delete that did not take",
                "a stop another run wrote during the arm",
            ),
            False,
        )

    def test_the_start_run_has_no_token_held_to_report_under_a_file_or_with_no_default(self):
        """G-v. Drives a run that sent nothing for a token, where the key is `null`."""

        self.assert_held(("a file", "no default"), None)

    def test_the_session_record_keeps_its_other_keys_and_still_reads_without_the_new_one(self):
        """G-x. Drives a bound start run, then a record written before the key existed.

        The record's other keys are as they were, `usable_record` takes it,
        and a record with no `token_held` reads.
        """

        self.announce(self.start_mount())
        self.start("g-x")
        record = self.record("g-x")
        self.assertEqual(
            sorted(record),
            [
                "account",
                "basis",
                "level",
                "origin",
                "provision",
                "reason",
                "repo",
                "token_held",
                "written_at",
            ],
        )
        self.assertIs(record["token_held"], True)
        self.assertTrue(cli.usable_record(record))
        old = self.plant("g-x-old")
        self.assertNotIn("token_held", old)
        self.assertEqual(cli.read_session_repo("g-x-old")["repo"], REPO)


class StartRunMintWaitTests(ResolveRepoTestCase):
    """Task 4, §5.3. The start run's mint under a wait, after a failure, and under `signed_out`."""

    def netloc(self, mount: fakes.FakeMount) -> str:
        return urllib.parse.urlsplit(mount.url).netloc

    def plant_wait(self, mount: fakes.FakeMount, seconds: float, why: str | None = None) -> None:
        state = {"wait": {f"{self.netloc(mount)}:*": time.time() + seconds}}
        if why:
            state["wait_why"] = {f"{self.netloc(mount)}:*": why}
        (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")

    def wait_of(self, mount: fakes.FakeMount) -> tuple[float | None, str | None]:
        try:
            state = json.loads((self.home / "mint-times.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, None
        account = f"{self.netloc(mount)}:*"
        return state.get("wait", {}).get(account), state.get("wait_why", {}).get(account)

    def plant_open(self, mount: fakes.FakeMount) -> None:
        now = time.time()
        (self.home / "conditions.json").write_text(
            json.dumps(
                {
                    "open": {
                        self.netloc(mount): {
                            "signed_out": {"opened_at": now, "told_at": None, "read_at": now}
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    def open_entries(self, mount: fakes.FakeMount) -> list:
        try:
            state = json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        scope = (state.get("open") or {}).get(self.netloc(mount))
        entry = scope.get("signed_out") if isinstance(scope, dict) else None
        return [entry] if isinstance(entry, dict) else []

    def fresh(self, script: dict | None = None) -> fakes.FakeMount:
        """A default announced, with no token held, so the run would mint."""

        mount = self.start_mount(script, repo_token=False)
        self.announce(mount)
        return mount

    def stale(self, script: dict | None = None) -> fakes.FakeMount:
        """A held old token whose `{}` call is refused `token_expired`."""

        mount = self.start_mount(
            {f"POST {PROVISION_PATH}": fakes.http_answer(401, EXPIRED), **(script or {})}
        )
        self.announce(mount)
        cli.keychain_set(REPO, OLD_SECRET, origin=mount.url)
        return mount

    def test_the_start_run_reports_unanswered_for_a_limited_mint(self):
        """C-264. A `429` and a standing wait each report `unanswered` and write no stop.

        A `503` and a dropped connection write the wait and report `unanswered`
        too. A `401`, and an open `signed_out`, each report `no_token` with
        `token_held` `false`, and the second sends no mint.
        """

        limited = fakes.http_answer(
            429,
            {"error": {"code": "rate_limited", "message": "Slow."}, "retry_after_seconds": 60},
            {"Retry-After": "60"},
        )
        failing = fakes.http_answer(503, {"error": {"code": "internal", "message": "Oops."}})
        for name, answer in (
            ("a 429", limited),
            ("a 503", failing),
            ("a dropped connection", fakes.reset()),
        ):
            with self.subTest(mint=name):
                mount = self.fresh({"POST /mcp/cli-token": answer})
                line, err = self.start(f"c264-{name}".replace(" ", "-"))
                self.assertEqual(line["provision"]["status"], "unanswered")
                self.assertFalse((self.home / "mint-stop.json").exists(), "the mint wrote a stop")
                self.assertIsNotNone(self.wait_of(mount)[0], "no wait was written")
        with self.subTest(mint="a standing wait"):
            mount = self.fresh()
            self.plant_wait(mount, 600)
            line, err = self.start("c264-wait")
            self.assertEqual(line["provision"]["status"], "unanswered")
            self.assertEqual(self.mints(mount), [])
        refused = fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}})
        with self.subTest(mint="a 401, then an open signed_out"):
            mount = self.fresh({"POST /mcp/cli-token": refused})
            line, _ = self.start("c264-401")
            self.assertEqual((line["provision"]["status"], line["token_held"]), ("no_token", False))
            self.assertEqual(len(self.open_entries(mount)), 1, "no `signed_out` entry was opened")
            mount.requests.clear()
            line, _ = self.start("c264-open")
            self.assertEqual((line["provision"]["status"], line["token_held"]), ("no_token", False))
            self.assertEqual(self.mints(mount), [], "a mint was sent under an open entry")

    def test_a_standing_wait_prints_its_line_in_the_start_run(self):
        """C-263, the start run. Each kind of wait prints its own line and sends no mint."""

        for why, template in ((None, plan().MINT_WAITING), ("failed", plan().MINT_WAITING_FAILED)):
            with self.subTest(why=why):
                mount = self.fresh()
                self.plant_wait(mount, 600, why)
                _, err = self.start(f"c263-{why}")
                self.assertEqual(self.mints(mount), [])
                self.assertEqual(self.said(err), [template.format(repo=REPO, minutes=10)])

    def test_a_mint_that_met_a_5xx_or_no_answer_writes_the_wait(self):
        """C-341, the start run's mint. Each failure writes the wait with `wait_why` `failed` and no stop.

        The next start run sends no mint and prints `ac-cli-mint-waiting-failed`.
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
                mount = self.fresh({"POST /mcp/cli-token": answer})
                self.start(f"c341-{name}".replace(" ", "-"))
                end, why = self.wait_of(mount)
                self.assertIsNotNone(end, "no wait was written")
                self.assertAlmostEqual(end - time.time(), seconds, delta=15)
                self.assertEqual(why, "failed")
                self.assertFalse((self.home / "mint-stop.json").exists())
                mount.requests.clear()
                _, err = self.start(f"c341-again-{name}".replace(" ", "-"))
                self.assertEqual(self.mints(mount), [], "the next start run sent a mint")
                self.assertEqual(
                    self.said(err),
                    [
                        plan().MINT_WAITING_FAILED.format(
                            repo=REPO, minutes=math.ceil((seconds - 5) / 60)
                        )
                    ],
                )

    def test_a_mint_answered_with_a_refused_redirect_or_an_unusable_answer_writes_the_wait(self):
        """L1, the start run. Drives a mint answered `302` and one whose answer `http.client` cannot read.

        Each writes the wait for 300 seconds with `wait_why` `failed`, reports
        `unanswered`, and the next start run sends no mint and prints
        `ac-cli-mint-waiting-failed`.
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
                mount = self.fresh({"POST /mcp/cli-token": answer})
                line, _ = self.start(f"l1-{name}".replace(" ", "-"))
                self.assertEqual(line["provision"]["status"], "unanswered")
                end, why = self.wait_of(mount)
                self.assertIsNotNone(end, "no wait was written")
                self.assertAlmostEqual(end - time.time(), 300, delta=15)
                self.assertEqual(why, "failed")
                mount.requests.clear()
                _, err = self.start(f"l1-again-{name}".replace(" ", "-"))
                self.assertEqual(self.mints(mount), [], "the next start run sent a mint")
                self.assertEqual(
                    self.said(err), [plan().MINT_WAITING_FAILED.format(repo=REPO, minutes=5)]
                )

    def test_a_mint_refused_401_opens_signed_out_and_no_hook_road_mints(self):
        """C-342, the start run. A `401` opens the entry, and a lookup refused `401` opens none.

        Under an open entry a run with no token sends no mint and reports
        `no_token`. A run that reads a token sends its `{}` call as today.
        """

        with self.subTest(case="no token held"):
            mount = self.fresh()
            self.plant_open(mount)
            line, _ = self.start("c342-none")
            self.assertEqual(self.mints(mount), [])
            self.assertEqual((line["provision"]["status"], line["token_held"]), ("no_token", False))
        with self.subTest(case="a token held"):
            mount = self.start_mount()
            self.announce(mount)
            self.plant_open(mount)
            line, _ = self.start("c342-held")
            self.assertEqual(len(self.provisions(mount)), 1, "the `{}` call was not sent")
            self.assertEqual(line["provision"]["status"], "bound")
        with self.subTest(case="a lookup refused 401"):
            mount = self.start_mount({"initialize": fakes.http_answer(401, UNAUTHORIZED)})
            self.announce(mount)
            self.start("c342-lookup")
            self.assertEqual(self.open_entries(mount), [], "a lookup opened `signed_out`")

    def test_no_arm_deletes_a_token_while_signed_out_is_open(self):
        """C-354, the start run. With a token held the status is `signed_out` and `token_held` `false`.

        The `{}` call is refused `token_expired`, and the run deletes nothing,
        sends no mint, prints the one line, and leaves the keychain's token.
        With no token held the status is `no_token`.
        """

        mount = self.stale()
        self.plant_open(mount)
        line, err = self.start("c354-held")
        self.assertEqual(line["provision"]["status"], "signed_out")
        self.assertIs(line["token_held"], False)
        self.assertEqual(self.said(err), [plan().MINT_SIGNED_OUT.format(repo=REPO)])
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(self.shim.deletes(), [])
        self.assertEqual(
            self.shim.entries()[("semanticly", f"{self.netloc(mount)}:{REPO}")], OLD_SECRET
        )


class ClosedPortTests(ResolveRepoTestCase):
    def test_a_closed_port_on_the_empty_provision_call_reports_unanswered(self):
        """Drives the start run through a front that stops listening once the lookup is done."""

        mount = self.start_mount()
        front = ResettingFront(mount, resets=0, refuse_after=4)
        self.addCleanup(front.close)
        os.environ["SEMANTICLY_API_URL"] = front.url
        cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=front.url)
        cli.keychain_set(REPO, REPO_SECRET, origin=front.url)
        self.announce(SimpleNamespace(url=front.url))
        line, err = self.start("c27-closed")
        self.assertEqual(self.tool_names(mount), ["list_repos"], "the lookup went through")
        self.assertEqual(
            line["provision"], {"branch": None, "message": None, "status": "unanswered"}
        )
        self.assertEqual(self.record("c27-closed")["provision"], "unanswered")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertEqual(self.provisions(mount), [])


class DripServer:
    """A server that sends a `200` header and then one body byte every `pause` seconds."""

    def __init__(self, pause: float, length: int = 8, drip_headers: bool = False) -> None:
        self.pause, self.length, self.drip_headers = pause, length, drip_headers
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.listener.getsockname()[1]}"

    def close(self) -> None:
        self.listener.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            seen = b""
            while b"\r\n\r\n" not in seen:
                chunk = client.recv(65536)
                if not chunk:
                    return
                seen += chunk
            if self.drip_headers:
                for byte in b"HTTP/1.1 200 OK\r\n\r\n":
                    time.sleep(self.pause)
                    client.sendall(bytes([byte]))
                return
            client.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Connection: close\r\nContent-Length: %d\r\n\r\n" % self.length
            )
            for _ in range(self.length):
                time.sleep(self.pause)
                client.sendall(b" ")
        except OSError:
            pass
        finally:
            client.close()


class StartRunBoundTests(ResolveRepoTestCase):
    def count_lookups(self):
        """A context manager that records each `list_repos` call and shortens the retry wait."""

        calls, real = [], cli.mcp_call

        def spy(cfg, repo, tool, *args, **kwargs):
            if tool == "list_repos":
                calls.append(tool)
            return real(cfg, repo, tool, *args, **kwargs)

        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(cli, "mcp_call", spy))
        stack.enter_context(mock.patch.object(cli, "START_LOOKUP_RETRY_WAIT", 0.01))
        stack.calls = calls
        return stack

    def test_the_start_lookup_retries_on_transport_errors_alone(self):
        """Drives the start run over three transport errors and three errors that are none."""

        cases = {
            "a reset connection": 2,
            "an unreachable host": 2,
            "a timeout": 2,
            "a refused redirect": 1,
            "a malformed body": 1,
            "an unusable URL": 1,
        }
        for name, expected in cases.items():
            with self.subTest(failure=name), self.count_lookups() as spy:
                session = "c141-" + name.replace(" ", "-")
                if name == "a reset connection":
                    mount = self.start_mount()
                    front = ResettingFront(mount, resets=2)
                    self.addCleanup(front.close)
                    origin = front.url
                elif name == "an unreachable host":
                    mount = self.start_mount()
                    mount.close()
                    origin = mount.url
                elif name == "a timeout":
                    mount = self.start_mount(
                        {"list_repos": fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))}
                    )
                    origin = mount.url
                    fakes.enter_context(self, mock.patch.object(cli, "START_LOOKUP_TIMEOUT", 0.3))
                elif name == "a refused redirect":
                    mount = self.start_mount(
                        {
                            "initialize": fakes.http_answer(
                                302, None, {"Location": "http://elsewhere.invalid/mcp"}
                            )
                        }
                    )
                    origin = mount.url
                elif name == "a malformed body":
                    mount = self.start_mount(
                        {"initialize": fakes.http_answer(200, text="<html>not json</html>")}
                    )
                    origin = mount.url
                else:
                    mount = self.start_mount()
                    origin = "http://127.0.0.1:notaport"
                if origin != mount.url:
                    os.environ["SEMANTICLY_API_URL"] = origin
                    if name == "an unusable URL":
                        os.environ["SEMANTICLY_TOKEN"] = "slt_c141_0123456789"
                        self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                    else:
                        cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=origin)
                line, err = self.start(session)
                self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
                self.assertEqual(len(spy.calls), expected, f"{name}: {len(spy.calls)} lookups")

    def test_no_request_or_keychain_call_outlives_the_start_deadline(self):
        """Drives the start run with a 2 s deadline, a dripping answer and a hanging keychain."""

        self.cap("4")
        with self.subTest(stall="a dripping answer"):
            drip = DripServer(pause=0.5, length=8)
            self.addCleanup(drip.close)
            mount = self.start_mount()
            os.environ["SEMANTICLY_API_URL"] = drip.url
            cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=drip.url)
            started = time.monotonic()
            line, err = self.start("c142-drip")
            self.assertLess(time.monotonic() - started, 3.0)
            self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))

        with self.subTest(stall="a keychain that hangs"):
            if sys.platform == "win32":
                self.skipTest(POSIX_STAND_INS)
            mount = self.start_mount(repo_token=False)
            self.announce(mount)
            snippet = (
                "import sys, time\n"
                "_a = sys.argv[1:]\n"
                "if ('find-generic-password' in _a or 'lookup' in _a) and any("
                "x.endswith(':acme/support') for x in _a):\n"
                "    time.sleep(20)\n"
            )
            for tool in fakes.KEYCHAIN_TOOLS:
                path = self.tools / tool
                head, _, rest = path.read_text(encoding="utf-8").partition("\n")
                path.write_text(head + "\n" + snippet + rest, encoding="utf-8")
            started = time.monotonic()
            with mock.patch.object(cli, "KEYCHAIN_TIMEOUT", 6.0):
                line, err = self.start("c142-keychain")
            self.assertLess(time.monotonic() - started, 3.5)
            self.assertEqual(line["provision"]["status"], "unanswered")
            self.assertEqual(self.mints(mount), [], "no mint after a read cut at the deadline")
            self.assertFalse((self.home / "mint-stop.json").exists())

    def hang_keychain(self, condition: str) -> None:
        """Make the keychain stand-ins sleep 20 s whenever `condition`, an expression on `_a`, holds."""

        snippet = f"import sys, time\n_a = sys.argv[1:]\nif {condition}:\n    time.sleep(20)\n"
        for tool in fakes.KEYCHAIN_TOOLS:
            path = self.tools / tool
            head, _, rest = path.read_text(encoding="utf-8").partition("\n")
            path.write_text(head + "\n" + snippet + rest, encoding="utf-8")

    def test_a_server_that_drips_its_status_line_is_cut_off_at_the_deadline(self):
        """Drives the start run against a server that sends its headers one byte at a time."""

        self.cap("4")
        drip = DripServer(pause=0.3, drip_headers=True)
        self.addCleanup(drip.close)
        self.start_mount()
        os.environ["SEMANTICLY_API_URL"] = drip.url
        cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=drip.url)
        started = time.monotonic()
        line, err = self.start("d1-drip")
        self.assertLess(time.monotonic() - started, 3.5)
        self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))

    def test_a_refusal_that_arrives_as_the_cutoff_fires_keeps_its_status(self):
        """Drives the start run with the cutoff marked as fired once each answer is in."""

        real = cli.Cutoff.start

        def fired_on_arrival(self, response):
            real(self, response)
            self.fired = True

        with (
            self.subTest(answer="a 401 on the empty provision call"),
            mock.patch.object(cli.Cutoff, "start", fired_on_arrival),
        ):
            mount = self.start_mount(
                {f"POST {PROVISION_PATH}": fakes.http_answer(401, UNAUTHORIZED)}
            )
            self.announce(mount)
            line, _ = self.start("d2-401")
            self.assertEqual(line["provision"]["status"], "no_token")
            self.assertTrue((self.home / "mint-stop.json").exists())
        with (
            self.subTest(answer="a 422 on the empty provision call"),
            mock.patch.object(cli.Cutoff, "start", fired_on_arrival),
        ):
            mount = self.start_mount({f"POST {PROVISION_PATH}": fakes.http_answer(422, NO_BRANCH)})
            self.announce(mount)
            line, _ = self.start("d2-422")
            self.assertEqual(
                (line["provision"]["status"], line["provision"]["message"]),
                ("failed", NO_BRANCH["error"]["message"]),
            )
        with (
            self.subTest(answer="an HTTP refusal of the lookup"),
            self.count_lookups() as spy,
            mock.patch.object(cli.Cutoff, "start", fired_on_arrival),
        ):
            self.start_mount({"initialize": fakes.http_answer(403, MISSING_SCOPE)})
            line, _ = self.start("d2-lookup")
            self.assertEqual(line["reason"], "unavailable")
            self.assertEqual(len(spy.calls), 1, "a refusal with a status is not retried")

    def test_a_start_run_that_exits_2_writes_one_stderr_line(self):
        """Drives the start run into a malformed `.semanticly` after an oversized earlier record."""

        self.start_mount()
        self.checkpoints().mkdir(parents=True, exist_ok=True)
        self.record_path("d3").write_text(" " * (cli.STATE_FILE_MAX_BYTES + 10), encoding="utf-8")
        (self.project / ".semanticly").write_text("not a repo\n", encoding="utf-8")
        code, out, err = self.run_resolve("--session=d3")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertIn(".semanticly", err, "the line is the refusal")

    @unittest.skipIf(sys.platform == "win32", POSIX_STAND_INS)
    def test_a_keychain_write_cut_short_by_the_deadline_writes_no_mint_stop(self):
        """Drives the start run with a store that hangs past a 2 s deadline."""

        self.cap("4")
        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.hang_keychain("'-i' in _a or 'store' in _a")
        started = time.monotonic()
        with mock.patch.object(cli, "KEYCHAIN_TIMEOUT", 6.0):
            line, _ = self.start("d4")
        self.assertLess(time.monotonic() - started, 3.5)
        self.assertEqual(len(self.mints(mount)), 1, "the run minted")
        stop = self.home / "mint-stop.json"
        self.assertFalse(
            stop.exists() and REPO in stop.read_text(encoding="utf-8"),
            "a tool that never finished is no failed store",
        )

    @unittest.skipIf(sys.platform == "win32", POSIX_STAND_INS)
    def test_a_keychain_read_that_times_out_is_not_an_empty_keychain(self):
        """Drives the start run with a read that hangs past the keychain's own timeout."""

        self.cap("8")
        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.hang_keychain(
            "('find-generic-password' in _a or 'lookup' in _a) and any("
            "x.endswith(':acme/support') for x in _a)"
        )
        with mock.patch.object(cli, "KEYCHAIN_TIMEOUT", 0.5):
            line, _ = self.start("d5")
        self.assertEqual(self.mints(mount), [], "no mint after a read that never answered")
        self.assertEqual(
            line["provision"]["status"],
            "unanswered",
            "a transient fault does not send the person to `semanticly login`",
        )

    def test_no_request_leaves_after_the_deadline_when_a_connection_completes_late(self):
        """Drives the start run with a slow name lookup that finishes after a 0.6 s deadline."""

        received = []
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.addCleanup(listener.close)

        def serve():
            while True:
                try:
                    client, _ = listener.accept()
                except OSError:
                    return

                def read(sock=client):
                    try:
                        data = sock.recv(65536)
                        if data:
                            received.append(data)
                    except OSError:
                        pass

                threading.Thread(target=read, daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        self.cap("2.6")
        self.start_mount()
        os.environ["SEMANTICLY_API_URL"] = origin
        cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=origin)
        real = socket.getaddrinfo

        def slow(*args, **kwargs):
            time.sleep(1.0)
            return real(*args, **kwargs)

        with mock.patch.object(socket, "getaddrinfo", slow):
            line, _ = self.start("e1")
            self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
            time.sleep(1.0)
        self.assertEqual(received, [], "a request line left after the deadline")

    def test_the_start_figures_hold_at_their_real_values(self):
        """C-151: drives the start run with no cap variable and reads its deadline and timeout."""

        self._unset("SEMANTICLY_START_CAP")
        mount = self.start_mount()
        self.announce(mount)
        seen, real = [], cli.mcp_call

        def spy(cfg, repo, tool, *args, **kwargs):
            if tool == "list_repos":
                seen.append((cfg.timeout, cfg.deadline))
            return real(cfg, repo, tool, *args, **kwargs)

        began = time.monotonic()
        with mock.patch.object(cli, "mcp_call", spy):
            self.start("c151")

        self.assertEqual(cli.START_LOOKUP_TIMEOUT, 5.0)
        self.assertEqual(cli.start_deadline(), 13.0)
        [(timeout, deadline)] = seen
        self.assertEqual(timeout, 5.0, "the lookup's per-request timeout")
        self.assertGreaterEqual(deadline - began, 13.0)
        self.assertLess(deadline - began, 14.0, "the run's deadline is 13 seconds out")

    def test_a_connect_that_finishes_a_few_milliseconds_late_sends_no_request_byte(self):
        """Drives `DeadlineHTTPConnection` with the deadline passing right after its connect."""

        received = []
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.addCleanup(listener.close)

        def serve():
            while True:
                try:
                    client, _ = listener.accept()
                except OSError:
                    return

                def read(sock=client):
                    try:
                        data = sock.recv(65536)
                        if data:
                            received.append(data)
                    except OSError:
                        pass

                threading.Thread(target=read, daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        deadline = time.monotonic() + 0.3
        cli.ACTIVE.deadline = deadline
        self.addCleanup(delattr, cli.ACTIVE, "deadline")
        real, checks = cli.refuse_past_deadline, []

        def late(connection):
            checks.append(1)
            real(connection)
            if len(checks) == 1:
                time.sleep(max(deadline - time.monotonic(), 0) + 0.01)

        connection = cli.DeadlineHTTPConnection("127.0.0.1", listener.getsockname()[1])
        self.addCleanup(connection.close)
        with mock.patch.object(cli, "refuse_past_deadline", late):
            with self.assertRaises(cli.TransportError):
                connection.request("POST", "/v1/x", body=b"{}")
        time.sleep(0.3)
        self.assertEqual(received, [], "a request byte left after the deadline")
        self.assertEqual(len(checks), 2, "the connect and the send each check")

    def test_the_cutoff_closes_the_duplicate_it_made_when_the_socket_wrapper_fails(self):
        """Drives `Cutoff.start` with `socket.socket` raising after `socket.dup` made a descriptor."""

        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        made, real_dup = [], socket.dup

        def dup(fd):
            made.append(real_dup(fd))
            return made[-1]

        cutoff = cli.Cutoff(time.monotonic() + 5, "the server")
        with (
            mock.patch.object(socket, "dup", dup),
            mock.patch.object(socket, "socket", side_effect=OSError(22, "refused")),
        ):
            cutoff.start(SimpleNamespace(fileno=left.fileno))
        self.assertIsNone(cutoff.sock)
        self.assertEqual(len(made), 1)
        try:
            os.fstat(made[0])
        except OSError:
            return
        os.close(made[0])
        self.fail("the duplicated descriptor stayed open")

    def test_the_cleanup_is_skipped_past_the_deadline(self):
        """Drives the start run with its lookup stalled past a 0.3 s deadline, then a quick run."""

        self.cap("2.3")
        mount = self.start_mount(
            {"list_repos": fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))}
        )
        self.announce(mount)
        old = 31 * 86400
        self.plant("c144-old", age=old)
        with mock.patch.object(cli, "START_LOOKUP_TIMEOUT", 0.4):
            line, _ = self.start("c144-slow")
        self.assertEqual(line["reason"], "unavailable")
        self.assertTrue(self.record_path("c144-old").exists(), "the cleanup waited")

        mount.script["list_repos"] = fakes.repos_answer(ROWS, ORG_DEFAULT)
        os.environ.pop("SEMANTICLY_START_CAP")
        self.start("c144-quick")
        self.assertFalse(self.record_path("c144-old").exists(), "a quick run cleans up")

    def test_a_start_run_writes_at_most_one_stderr_line(self):
        """Drives the start run over a refusal with an oversized file in each directory it reads."""

        cap = cli.STATE_FILE_MAX_BYTES
        mount = self.start_mount({"list_repos": fakes.refusal("missing_scope", "No.")})
        self.checkpoints().mkdir(parents=True, exist_ok=True)
        junk = self.checkpoints() / "junk.repo.json"
        junk.write_text(" " * (cap + 10), encoding="utf-8")
        old = time.time() - 31 * 86400
        os.utime(junk, (old, old))
        (self.home / "announced.json").write_text(" " * (cap + 10), encoding="utf-8")
        line, err = self.start("c145-failed")
        self.assertEqual(line["reason"], "unavailable")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertIn("missing_scope", err, "the line is the lookup's cause")

        with self.subTest(run="no failure"):
            mount.script["list_repos"] = fakes.repos_answer(ROWS, ORG_DEFAULT)
            line, err = self.start("c145-ok")
            self.assertLessEqual(len(self.said(err)), 1, err)


class WindowsKeychainBoundTests(ResolveRepoTestCase):
    """The start run bounds a Credential Manager call by the deadline, as it bounds a keychain tool.

    The Credential Manager calls are in-process, so no subprocess timeout
    reaches them. Each test patches `wincred_read` or `wincred_write` to hang,
    and `keychain_backend` to choose the Credential Manager, so it runs on
    every OS and needs no stand-in script.
    """

    HANG = 6.0

    def credential_manager(
        self, mount: fakes.FakeMount, *, hang_read: bool = False, hang_write: bool = False
    ) -> dict[str, str]:
        """Patch the backend and the two calls over a dict that holds the unscoped token."""

        def target(scope: str) -> str:
            return cli.wincred_target(cli.keychain_account(scope, origin=mount.url))

        store = {target(cli.UNSCOPED): UNSCOPED_SECRET}
        release = threading.Event()
        self.addCleanup(release.set)

        def read(name: str):
            if hang_read and name == target(REPO):
                release.wait(self.HANG)
            return store.get(name)

        def write(name: str, account: str, secret: str) -> bool:
            if hang_write:
                release.wait(self.HANG)
            store[name] = secret
            return True

        for name, value in (
            ("keychain_backend", lambda: cli.WINDOWS_CREDENTIALS),
            ("wincred_read", read),
            ("wincred_write", write),
        ):
            fakes.enter_context(self, mock.patch.object(cli, name, value))
        return store

    def test_a_credential_manager_read_that_hangs_ends_the_start_run_at_the_deadline(self):
        """Drives the start run with a 2 s deadline and a read of the repository's token that hangs."""

        self.cap("4")
        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.credential_manager(mount, hang_read=True)
        started = time.monotonic()
        line, _ = self.start("w1")
        self.assertLess(time.monotonic() - started, 3.5, "the run waited for the read")
        self.assertEqual(
            line["provision"]["status"],
            "unanswered",
            "a read that never answered is not an empty keychain",
        )
        self.assertEqual(self.mints(mount), [], "no mint after a read cut at the deadline")
        self.assertFalse((self.home / "mint-stop.json").exists())

    def test_a_credential_manager_write_that_hangs_ends_the_start_run_and_writes_no_mint_stop(self):
        """Drives the start run with a 2 s deadline and a store of the minted token that hangs."""

        self.cap("4")
        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.credential_manager(mount, hang_write=True)
        started = time.monotonic()
        self.start("w2")
        self.assertLess(time.monotonic() - started, 3.5, "the run waited for the store")
        self.assertEqual(len(self.mints(mount)), 1, "the run minted")
        stop = self.home / "mint-stop.json"
        self.assertFalse(
            stop.exists() and REPO in stop.read_text(encoding="utf-8"),
            "a store that never finished is no failed store",
        )


class StartRunRefusedReadTests(ResolveRepoTestCase):
    """A start run whose read of the repository's token fails for a reason other than not-found.

    Only `security` exit 44, `secret-tool` exit 1 with empty stderr, and the
    Credential Manager's ERROR_NOT_FOUND say no entry exists. Each refusal
    here says something else, as a locked or denied keychain does.
    """

    REFUSALS = {
        "security": (51, "security: SecKeychainSearchCopyNext: User interaction is not allowed.\n"),
        "secret-tool": (1, "secret-tool: Cannot get secret of a locked object\n"),
    }

    def account(self, mount: fakes.FakeMount) -> str:
        return cli.keychain_account(REPO, mount.url)

    def refuse(self, tool: str, mount: fakes.FakeMount, *, after: int = 0) -> None:
        """Make `tool` the backend and refuse the repository's read `after` reads in."""

        if sys.platform == "win32":
            self.skipTest(POSIX_STAND_INS)
        if tool == "security" and sys.platform != "darwin":
            self.skipTest("`security` is the backend on macOS alone")
        if tool == "secret-tool" and sys.platform == "darwin":
            (self.tools / "security").unlink(missing_ok=True)
        self.assertEqual(os.path.basename(cli.keychain_backend()), tool)
        exit_code, stderr = self.REFUSALS[tool]
        self.shim.answer_read(self.account(mount), exit_code, stderr, after=after)
        self.addCleanup(self.shim.answer_read, None)

    def assert_refused_start(self, mount: fakes.FakeMount, session: str, status: str) -> None:
        """The start run mints nothing, writes no stop, reports `status` and says one line at most."""

        code, out, err = self.run_resolve(f"--session={session}")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.mints(mount), [], "a refused read was taken as no token")
        self.assertEqual(self.provisions(mount), [])
        stop = self.home / "mint-stop.json"
        self.assertFalse(
            stop.exists() and self.account(mount) in stop.read_text(encoding="utf-8"),
            "a refused read wrote a mint stop",
        )
        self.assertEqual(json.loads(out)["provision"]["status"], status)
        self.assertLessEqual(len(self.said(err)), 1, err)

    def test_a_start_run_whose_repository_read_is_refused_mints_nothing_writes_no_stop_and_is_unanswered(
        self,
    ):
        """Drives `repository_token`'s read before the lock into each keychain's refusal."""

        for tool in self.REFUSALS:
            with self.subTest(tool=tool):
                mount = self.start_mount()
                self.announce(mount)
                self.refuse(tool, mount)
                self.assert_refused_start(mount, f"h1-writer-{tool}", "unanswered")
                self.assertEqual(
                    self.shim.entries()[("semanticly", self.account(mount))], REPO_SECRET
                )

    def test_a_readers_start_run_whose_repository_read_is_refused_mints_nothing_and_is_a_reader(
        self,
    ):
        """Drives `repository_token`'s read for a reader, whose run mints a read token."""

        for tool in self.REFUSALS:
            with self.subTest(tool=tool):
                mount = self.start_mount(
                    {"list_repos": fakes.repos_answer(rows_at("read"), ORG_DEFAULT)}
                )
                self.announce(mount, variant="read")
                self.refuse(tool, mount)
                self.assert_refused_start(mount, f"h1-reader-{tool}", "reader")

    def test_a_start_run_whose_repository_read_under_the_lock_is_refused_mints_nothing_and_is_unanswered(
        self,
    ):
        """Drives `start_mint`'s read, the second of the run, after a first that found no entry."""

        for tool in self.REFUSALS:
            with self.subTest(tool=tool):
                mount = self.start_mount(repo_token=False)
                self.announce(mount)
                self.refuse(tool, mount, after=1)
                self.assert_refused_start(mount, f"h1-locked-{tool}", "unanswered")
                self.assertNotIn(("semanticly", self.account(mount)), self.shim.entries())

    def test_a_start_run_whose_credential_manager_read_fails_mints_nothing_and_is_unanswered(self):
        """Drives `repository_token`'s read into `wincred_read` raising KeychainUnread.

        The backend and the Credential Manager calls are patched over a dict,
        as in `WindowsKeychainBoundTests`, so it runs on every OS.
        """

        mount = self.start_mount(repo_token=False)
        self.announce(mount)

        def target(scope: str) -> str:
            return cli.wincred_target(cli.keychain_account(scope, origin=mount.url))

        store = {target(cli.UNSCOPED): UNSCOPED_SECRET, target(REPO): REPO_SECRET}

        def read(name: str):
            if name == target(REPO):
                raise cli.KeychainUnread()
            return store.get(name)

        def write(name: str, account: str, secret: str) -> bool:
            store[name] = secret
            return True

        for name, value in (
            ("keychain_backend", lambda: cli.WINDOWS_CREDENTIALS),
            ("wincred_read", read),
            ("wincred_write", write),
        ):
            fakes.enter_context(self, mock.patch.object(cli, name, value))
        self.assert_refused_start(mount, "h1-wincred", "unanswered")
        self.assertEqual(store[target(REPO)], REPO_SECRET)


class StartRunKillTests(ResolveRepoTestCase):
    def test_the_start_run_deletes_the_earlier_record_before_it_looks_anything_up(self):
        """Drives the start run with its lookup stalled, then killed, then timed out."""

        seen = []

        def lookup(arguments):
            seen.append([p.name for p in self.checkpoints().glob("*") if "c20" in p.name])
            return fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))

        mount = self.start_mount({"list_repos": lookup})
        self.announce(mount)
        self.plant("c20")
        with (
            mock.patch.object(cli, "START_LOOKUP_TIMEOUT", 0.3),
            mock.patch.object(cli, "START_LOOKUP_RETRY_WAIT", 0.01),
        ):
            line, err = self.start("c20")
        self.assertTrue(seen)
        self.assertEqual(seen[0], [], "no record stood while the lookup was stalled")
        self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
        self.assertEqual(self.record("c20")["reason"], "unavailable")

        self.plant("c20-killed")
        lookups = lambda: len(
            [r for r in mount.requests if (r["body"] or {}).get("method") == "tools/call"]
        )
        already = lookups()
        process = subprocess.Popen(
            [sys.executable, str(CLI_PATH), "resolve-repo", "--session=c20-killed"],
            env=dict(os.environ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and lookups() == already:
            time.sleep(0.05)
        process.kill()
        process.communicate()
        self.assertFalse(
            self.record_path("c20-killed").exists(),
            "a run killed during the stall leaves no record",
        )


class LookupRetryTests(ResolveRepoTestCase):
    def test_the_start_lookup_is_sent_again_once_after_a_transport_error(self):
        """Drives the start run through a front that resets its first connections."""

        for resets, expect in ((1, "answer"), (2, "unavailable")):
            with self.subTest(resets=resets):
                mount = self.start_mount()
                front = ResettingFront(mount, resets)
                self.addCleanup(front.close)
                os.environ["SEMANTICLY_API_URL"] = front.url
                cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=front.url)
                cli.keychain_set(REPO, REPO_SECRET, origin=front.url)
                self.announce(SimpleNamespace(url=front.url))
                with mock.patch.object(cli, "START_LOOKUP_RETRY_WAIT", 0.05):
                    line, err = self.start(f"c129-{resets}")
                if expect == "answer":
                    self.assertEqual((line["basis"], line["repo"]), ("org_default", REPO))
                    self.assertEqual(self.tool_names(mount), ["list_repos"])
                else:
                    self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
                    self.assertEqual(front.accepted, 2, "two attempts and no third")
                    self.assertEqual(mount.requests, [])

        with self.subTest(refusal="a status"):
            mount = self.start_mount(
                {
                    "initialize": fakes.http_answer(
                        503, {"error": {"code": "queue_unavailable", "message": "Try again."}}
                    )
                }
            )
            line, _ = self.start("c129-503")
            self.assertEqual(line["reason"], "unavailable")
            self.assertEqual(mount.rpc_methods().count("initialize"), 1, "not retried")

    def test_the_start_run_keeps_one_deadline_for_all_its_requests(self):
        """Drives the start run with `SEMANTICLY_START_CAP` lowered, so its deadline is 0.6 s."""

        self.cap("2.6")
        with self.subTest(stall="the lookup"):
            self.start_mount({"list_repos": fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))})
            started = time.monotonic()
            line, err = self.start("c136-a")
            self.assertLess(time.monotonic() - started, 2.5)
            self.assertEqual((line["basis"], line["reason"]), ("none", "unavailable"))
            self.assertEqual(self.record("c136-a")["reason"], "unavailable")
        with self.subTest(stall="the empty provision call"):
            mount = self.start_mount(
                {f"POST {PROVISION_PATH}": fakes.stalled(bound_answer())}, repo_token=False
            )
            self.announce(mount)
            started = time.monotonic()
            line, err = self.start("c136-b")
            self.assertLess(time.monotonic() - started, 2.5)
            self.assertEqual(line["provision"]["status"], "unanswered")
            self.assertEqual(self.record("c136-b")["provision"], "unanswered")
            self.assertEqual(
                [r["body"] for r in self.provisions(mount)],
                [{}],
                "no request starts after the deadline",
            )


class ResettingFront:
    """A TCP front for a mount that resets its first `resets` connections and relays the rest."""

    def __init__(self, mount: fakes.FakeMount, resets: int, refuse_after: int = 0) -> None:
        self.refuse_after = refuse_after
        self.upstream = urllib.parse.urlsplit(mount.url).port
        self.resets, self.accepted = resets, 0
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.listener.getsockname()[1]}"

    def close(self) -> None:
        self.listener.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            self.accepted += 1
            if self.accepted <= self.resets:
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                client.close()
                continue
            server = socket.create_connection(("127.0.0.1", self.upstream))
            for source, sink in ((client, server), (server, client)):
                threading.Thread(target=self._pipe, args=(source, sink), daemon=True).start()
            if self.refuse_after and self.accepted >= self.refuse_after:
                self.listener.close()
                return

    @staticmethod
    def _pipe(source: socket.socket, sink: socket.socket) -> None:
        try:
            while chunk := source.recv(65536):
                sink.sendall(chunk)
        except OSError:
            pass
        finally:
            try:
                sink.shutdown(socket.SHUT_WR)
            except OSError:
                pass

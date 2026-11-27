"""Tests for which repository a call goes to when neither the flag nor a file names one.

`recall`, `remember` and `ingest` take the repository from `--repo`, then the
nearest `.semanticly`, then the default `list_repos` reports. Each test runs
the CLI against `fakes.FakeMount` and asserts on the requests the mount
received, so what left the machine is read from the mount's record.

`DefaultTestCase` is the base other files import. It signs the CLI in through
the keychain stand-in, which is how a person's CLI holds its tokens.
"""

from __future__ import annotations

import json
import os
import urllib.parse

import contract
import fakes
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET, McpTestCase
from test_semanticly import cli

REPO = "acme/support"
USERNAME = "dana"
ROWS = [
    {"repo": "acme/support", "org": "acme", "slug": "support", "level": "write",
     "description": ""},
    {"repo": "acme/docs", "org": "acme", "slug": "docs", "level": "read", "description": ""},
]
ORG_DEFAULT = {"repo": REPO, "repo_basis": "org_default"}
MEMBER_DEFAULT = {"repo": REPO, "repo_basis": "member_default"}
ACCEPTED = {"id": "ib_1", "repo": REPO, "branch": "agents/dana", "accepted_through": "u1",
            "status": "queued", "note": "queued"}
RECALLED = {"lines": [], "text": "", "level": "write"}

# The strings below are the plan's §5.91 rows, which the client contract does
# not pin, so `contract.py` does not hold them.
NOT_SIGNED_IN = "Not signed in. Run `semanticly login`."
NO_REPO = ("No repo. Neither --repo nor a .semanticly file names one, and no organization "
           "default applies. Run `semanticly init` in a terminal to write a .semanticly file "
           "at the project root.")
NO_REPO_EXPORT = ("No repo. Neither --repo nor a .semanticly file names one, and `export` "
                  "does not read an organization default. Run `semanticly init` in a terminal "
                  "to write a .semanticly file at the project root.")
NOT_ANNOUNCED = ("An organization default applies to you, and you have not yet been shown what "
                 "the plugin sends under it, so this call was not made. Run `semanticly login` "
                 "in a terminal.")
NO_SWEEP = ("`ingest --sweep` is not available under an organization default, so no "
            "transcript was sent.")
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

    def start_mount(self, script: dict | None = None, *, resolved: object = ORG_DEFAULT,
                    signed_in: bool = True, repo_token: bool = True) -> fakes.FakeMount:
        """A mount the CLI is pointed at, with its tokens in the keychain stand-in.

        `resolved` is what `list_repos` reports. `repo_token` stores the
        repository's own token beside the unscoped one. A `script` entry for
        `list_repos` replaces the answer built from `resolved`.
        """

        mount = self.mount({"list_repos": fakes.repos_answer(ROWS, resolved), **(script or {})})
        os.environ["SEMANTICLY_API_URL"] = mount.url
        os.environ.pop("SEMANTICLY_TOKEN", None)
        (self.home / "config.json").write_text(json.dumps({"username": USERNAME}),
                                               encoding="utf-8")
        if signed_in:
            cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=mount.url)
            if repo_token:
                cli.keychain_set(REPO, REPO_SECRET, origin=mount.url)
        return mount

    def announce(self, mount: fakes.FakeMount, repo: str = REPO, variant: str = "write") -> None:
        """Record that the statements were shown for `repo`, as `login` does."""

        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{repo}"
        entry = {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": variant}
        (self.home / "announced.json").write_text(json.dumps({"announced": {key: entry}}),
                                                  encoding="utf-8")

    @staticmethod
    def tool_calls(mount: fakes.FakeMount) -> list[dict]:
        """Each `tools/call` the mount received, as `{name, arguments, bearer}`."""

        return [{**r["body"]["params"], "bearer": r["headers"]["authorization"]}
                for r in mount.requests if (r["body"] or {}).get("method") == "tools/call"]

    def tool_names(self, mount: fakes.FakeMount) -> list[str]:
        return [call["name"] for call in self.tool_calls(mount)]

    def assert_never_sent(self, mount: fakes.FakeMount, mark: str) -> None:
        """Fails when `mark`, an ASCII word, is in any target, header value or body the mount got."""

        for sent in mount.wire():
            self.assertNotIn(mark.encode(), sent.blob(), "the query left the machine")


class ResolveOrderTests(DefaultTestCase):
    def test_a_default_answers_when_neither_the_flag_nor_a_file_names_a_repository(self):
        """Drives `cmd_recall` → `resolve` → `list_repos`, then the call under the default."""

        for resolved, basis in ((ORG_DEFAULT, "org_default"), (MEMBER_DEFAULT, "member_default")):
            with self.subTest(basis=basis):
                mount = self.start_mount({"recall": fakes.tool_result("", RECALLED)},
                                         resolved=resolved)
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

        mount = self.start_mount({"recall": fakes.tool_result("", RECALLED)},
                                 resolved={"repo": "acme/docs", "repo_basis": "org_default"})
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
        malformed_rows = [*ROWS, {"repo": malformed, "org": "acme", "slug": "support!",
                                  "level": "write", "description": ""}]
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
                malformed_rows, {"repo": malformed, "repo_basis": "org_default"}),
            "a default with no row": fakes.repos_answer(
                ROWS, {"repo": ghost, "repo_basis": "org_default"}),
            "a row with an unknown level": fakes.repos_answer(unknown_level, ORG_DEFAULT),
            "resolved a string": fakes.repos_answer(ROWS, REPO),
            "resolved a list": fakes.repos_answer(ROWS, [REPO]),
        }
        announced = {"a malformed default name": malformed, "a default with no row": ghost}
        for name, answer in answers.items():
            with self.subTest(answer=name):
                mount = self.start_mount({"list_repos": answer,
                                          "recall": fakes.tool_result("", RECALLED)})
                # A name the answer made up is announced too, so only the rule stands in the way.
                self.announce(mount, announced.get(name, REPO))
                code, out, err = self.run_cli(["recall", "zq7query_c12"])
                self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NO_REPO}\n"))
                self.assertEqual(self.tool_names(mount), ["list_repos"])
                self.assert_never_sent(mount, "zq7query_c12")

    def test_a_signed_out_call_with_no_repo_says_run_login_and_makes_no_request(self):
        """Drives `resolve`'s lookup through `token_for(cfg, None)` with an empty keychain."""

        mount = self.start_mount(signed_in=False)
        code, out, err = self.run_cli(["recall", "refunds"])
        self.assertEqual((code, out, err),
                         (cli.EXIT_USAGE, "", f"semanticly: {NOT_SIGNED_IN}\n"))
        self.assertEqual(mount.connections, 0)

    def test_a_failed_lookup_relays_the_servers_words_and_sends_no_query(self):
        """Drives `resolve`'s lookup failing as a refusal, as an HTTP error and as no connection."""

        sentence = "This token lacks the `write` scope."
        refused = {"list_repos": fakes.refusal("missing_scope", sentence)}
        unavailable = {"initialize": fakes.http_answer(
            503, {"error": {"code": "queue_unavailable", "message": "Try again later."}})}
        for name, script, expected in (
                ("a refusal", refused, f"semanticly: missing_scope — {sentence}\n"),
                ("an HTTP error", unavailable,
                 "semanticly: 503 queue_unavailable — Try again later.\n")):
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
        self.assertEqual(entry, {"at": "2026-11-26T18:04:11Z", "statements": 1,
                                 "variant": "write"})

        (self.home / "config.json").write_text(json.dumps({"username": "kim"}),
                                               encoding="utf-8")
        self.assertIsNone(cli.announced_entry(REPO, "write"), "a second user on this host")

        (self.home / "config.json").write_text(json.dumps({"username": USERNAME}),
                                               encoding="utf-8")
        self.assertIsNotNone(cli.announced_entry(REPO, "write"))
        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"
        stale = {"at": "2026-11-26T18:04:11Z", "statements": 0, "variant": "write"}
        (self.home / "announced.json").write_text(json.dumps({"announced": {key: stale}}),
                                                  encoding="utf-8")
        self.assertIsNone(cli.announced_entry(REPO, "write"), "statements below the version")

    def test_the_variant_and_the_level_decide_whether_an_entry_counts(self):
        """Drives `announced_entry` over every variant and level, and over a bad version."""

        mount = self.start_mount()
        key = f"{USERNAME}@{urllib.parse.urlsplit(mount.url).netloc}:{REPO}"

        def entry_for(variant: object, level: str | None, statements: object = 1):
            entry = {"at": "2026-11-26T18:04:11Z", "statements": statements, "variant": variant}
            (self.home / "announced.json").write_text(
                json.dumps({"announced": {key: entry}}), encoding="utf-8")
            return cli.announced_entry(REPO, level)

        counts = {("write", "read"): True, ("write", "write"): True, ("write", "admin"): True,
                  ("read", "read"): True, ("read", "write"): False, ("read", "admin"): False}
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

    def test_a_sweep_under_a_default_is_refused_before_any_cursor_read_or_slice(self):
        """Drives `cmd_ingest`'s `--sweep` arm with the repository from a default."""

        sweep = self.home / "transcripts"
        sweep.mkdir()
        record = {"type": "user", "uuid": "sa1", "message": {"role": "user", "content": "one"}}
        (sweep / "sa.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
        mount = self.start_mount({"ingest": fakes.tool_result("Accepted.", ACCEPTED)})
        for announced in (False, True):
            with self.subTest(announced=announced):
                mount.requests.clear()
                if announced:
                    self.announce(mount)
                code, out, err = self.run_cli(["ingest", "--sweep", str(sweep)])
                self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NO_SWEEP}\n"))
                self.assertEqual(self.tool_names(mount), ["list_repos"])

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
            "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n",
            encoding="utf-8")
        return {
            "remember": ["remember", "a fact"],
            "ingest --file": ["ingest", "--session-id", "s1", "--file", str(prepared)],
            "ingest --kind document": ["ingest", "--kind", "document", "--file", str(document)],
            "ingest --transcript": ["ingest", "--session-id", "s1", "--transcript",
                                    str(transcript)],
            "ingest --memory-dir": ["ingest", "--session-id", "s1", "--memory-dir", str(memory)],
        }

    def test_a_write_needs_the_write_statements_and_a_read_entry_does_not_count(self):
        """Drives `cmd_remember` and `cmd_ingest` where the level is `write` and the entry is `read`."""

        mount = self.start_mount({
            "remember": fakes.tool_result("Recorded 1 fact on agents/dana in acme/support.",
                                          {"written": []}),
            "ingest": fakes.tool_result("Accepted.", ACCEPTED),
        })
        self.announce(mount, REPO, "read")
        for name, argv in self.write_calls().items():
            with self.subTest(call=name):
                mount.requests.clear()
                code, out, err = self.run_cli(argv)
                self.assertEqual((code, out, err),
                                 (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n"))
                self.assertEqual(self.tool_names(mount), ["list_repos"])

    def test_a_reader_is_told_they_do_not_write_there_and_is_sent_to_no_login(self):
        """Drives `cmd_remember` and `cmd_ingest` where the default's level is `read`.

        The reader holds the `read` entry, which is all `login` writes for a
        reader, so row 20 and its `login` remedy could never clear.
        """

        docs = "acme/docs"
        mount = self.start_mount({
            "recall": fakes.tool_result("", RECALLED),
            "remember": fakes.tool_result("Recorded.", {"written": []}),
            "ingest": fakes.tool_result("Accepted.", ACCEPTED),
        }, resolved={"repo": docs, "repo_basis": "org_default"})
        cli.keychain_set(docs, REPO_SECRET, origin=mount.url)
        for variant in ("read", None):
            (self.home / "announced.json").unlink(missing_ok=True)
            if variant:
                self.announce(mount, docs, variant)
            for name, argv in self.write_calls().items():
                with self.subTest(call=name, entry=variant):
                    mount.requests.clear()
                    code, out, err = self.run_cli(argv)
                    self.assertEqual((code, out, err),
                                     (cli.EXIT_USAGE, "", f"semanticly: {READ_ONLY}\n"))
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
        cli.write_injected(cli.injected_path("s1"), {"repo": REPO, "level": "write",
                                                     "standing": [], "fact_ids": []})
        transcript = self.home / "s1.jsonl"
        record = {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "one"}}
        transcript.write_text(json.dumps(record) + "\n", encoding="utf-8")
        memory = self.home / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True)
        (memory / "release.md").write_text(
            "---\nname: release\ntype: project\n---\n\nThe release is Friday.\n",
            encoding="utf-8")
        arms = {"--transcript": ["--transcript", str(transcript)],
                "--memory-dir": ["--memory-dir", str(memory)]}
        for name, flags in arms.items():
            with self.subTest(arm=name):
                mount.requests.clear()
                code, out, err = self.run_cli(["ingest", "--session-id", "s1", *flags])
                self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n"))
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
        mount = self.start_mount({
            "recall": fakes.tool_result("", RECALLED),
            "remember": fakes.tool_result("Recorded 1 fact on agents/dana in acme/support.",
                                          {"written": []}),
            "ingest": fakes.tool_result("Accepted.", ACCEPTED),
        })
        calls = {"recall": ["recall", "refunds"], "remember": ["remember", "a fact"],
                 "ingest": ["ingest", "--session-id", "s1", "--file", str(prepared)]}

        for tool, argv in calls.items():
            with self.subTest(tool=tool, announced=False):
                mount.requests.clear()
                code, out, err = self.run_cli(argv)
                self.assertEqual((code, out, err),
                                 (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n"))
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

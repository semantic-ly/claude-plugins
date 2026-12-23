"""Tests for `hooks/ingest.sh`, the plugin's capture hook.

Every test runs the real hook as a subprocess against the real bundled CLI,
which speaks Streamable HTTP to `fakes.FakeMount`. The token sits in the fake
keychain, whose directory leads the hook's `PATH`. The session's recorded
level comes from a real `recall --session` call through the bundled CLI, the
road the session-start and prompt hooks take. The mount's recorded `ingest`
arguments are the bytes the hook caused to be sent, and the hook log is its
one stderr line.

`tests/testdata/ingest_slice.json` is a cross-suite contract. This file reads
its `transcript` and `wire`. The server's tests read `wire` and `slice` from
their own copy, so a change here needs the same change there.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from tempfile import TemporaryDirectory

from proof import (
    BRANCH_PATHS,
    CAPTURE_TOKEN,
    MINT,
    ORG_DEFAULT,
    ROWS,
    ProofTestCase,
    bearers,
    capture_minted,
    mints,
)
from strings import ROW_17, ROW_20, ROW_21, contract, logged
from test_session_start import (
    CLI_NO_BRANCH,
    CLI_PATH,
    COWORK_PROJECT_DIR,
    PLUGIN,
    REPO,
    REPO_ROOT,
    SESSION,
    UNSCOPED_TOKEN,
    SessionStartTestCase,
    cli,
    context,
    fakes,
)

INGEST = PLUGIN / "hooks" / "ingest.sh"
SESSION_REPO = PLUGIN / "hooks" / "session_repo.py"
FIXTURE = json.loads(
    (REPO_ROOT / "tests" / "testdata" / "ingest_slice.json").read_text(encoding="utf-8")
)
OTHER_REPO = "acme/other"
NOT_SIGNED_IN = "Not signed in. Run `semanticly login`."
ACCEPTED = {
    "id": "ib_1",
    "repo": REPO,
    "branch": "agent/claude-code/ci",
    "accepted_through": "u3",
    "status": "queued",
    "note": "extraction is queued; whatever it keeps lands on agent/claude-code/ci",
}
GATE_READ = (
    f"semanticly[ingest]: this session holds `read` on `{REPO}`, so its transcript is not captured."
)


def record(uuid: str | None, kind: str, content) -> dict:
    """One Claude Code transcript row, carrying the local fields a real row carries."""

    row = {
        "type": kind,
        "sessionId": "x",
        "cwd": "/Users/someone",
        "message": {"role": kind, "content": content},
    }
    if uuid is not None:
        row["uuid"] = uuid
    return row


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def wire(uuid: str, role: str, value: str) -> dict:
    return {"uuid": uuid, "role": role, "content": [text(value)]}


def recall_call(
    repo: object, name: str = "mcp__semanticly__recall", tool_id: str = "toolu_1"
) -> dict:
    """An assistant row whose tool call names `repo`, as a Cowork task's recall does.

    A `repo` of `None` leaves the argument out, as the skill has the model do.
    """

    arguments = {"query": "refunds"} if repo is None else {"repo": repo, "query": "refunds"}
    return record(
        "t" + tool_id[len("toolu_") :],
        "assistant",
        [
            text("Let me recall."),
            {"type": "tool_use", "id": tool_id, "name": name, "input": arguments},
        ],
    )


def first_line(repo: str, basis: str = "named", why: str = "named on this call") -> str:
    """The first-call line a server of this round puts first in a `recall` result (contract §5.1)."""

    return f"[semanticly \u00b7 repository {repo} \u00b7 basis {basis} \u00b7 {why}]"


def recall_result(
    content: object, tool_use_id: str = "toolu_1", is_error: bool = False, **row_fields
) -> dict:
    """The user row that answers a `recall_call`, as a Cowork transcript stores it (§6.53).

    `content` is a string or a list of blocks. `row_fields` ride on the row
    beside `message`, as a `toolUseResult` copy would.
    """

    block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error:
        block["is_error"] = True
    return {**record("r" + tool_use_id[len("toolu_") :], "user", [block]), **row_fields}


def answered(
    repo: object,
    basis: str = "named",
    facts: str = "Refunds run 30 days.",
    line_repo: str | None = None,
) -> list[dict]:
    """A recall call and its result with a first-call line for `line_repo`, else `repo`."""

    return [
        recall_call(repo),
        recall_result(first_line(line_repo or str(repo), basis) + "\n" + facts),
    ]


def cursor(value: str | None) -> dict:
    return fakes.tool_result("cursor", {"cursor": value})


THREE = (
    record("u1", "user", "one"),
    record("u2", "assistant", [text("two")]),
    record("u3", "user", "three"),
)


def announce_under(case: SessionStartTestCase, variant: str | None, repo: str = REPO) -> None:
    """The entry `login` writes for `repo`, `read` or `write`, or none, as the CLI keys it."""

    home = case.home / "semanticly"
    home.mkdir(exist_ok=True)
    (home / "config.json").write_text(json.dumps({"username": "dana"}), encoding="utf-8")
    entries = {}
    if variant:
        host = urllib.parse.urlsplit(case.origin).netloc
        entries[f"dana@{host}:{repo}"] = {
            "at": "2026-11-26T18:04:11Z",
            "statements": 1,
            "variant": variant,
        }
    (home / "announced.json").write_text(json.dumps({"announced": entries}), encoding="utf-8")


class IngestHookTestCase(SessionStartTestCase):
    """The session-start harness, aimed at the capture hook and its transcript."""

    def setUp(self):
        super().setUp()
        self.transcript = self.home / "transcript.jsonl"
        self.payload_extra: dict = {}
        self.answers(cursor(None), fakes.tool_result("Accepted.", ACCEPTED))

    def payload(self) -> str:
        body = {
            "session_id": SESSION,
            "transcript_path": str(self.transcript),
            "cwd": str(self.project),
            "hook_event_name": "SessionEnd",
        }
        body.update(self.payload_extra)
        return json.dumps(body)

    def answers(self, *entries: dict) -> None:
        """What the `ingest` calls answer, in order."""

        self.mount.script["ingest"] = list(entries)

    def write_transcript(self, *records: dict) -> None:
        self.transcript.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
        )

    def record_level(self, level: str, repo: str = REPO) -> None:
        """A `recall --session` through the bundled CLI that answers `level` for `repo`."""

        self.answer(context([], level=level))
        result = subprocess.run(
            [str(CLI_PATH), "recall", "--repo", repo, "--session", SESSION, "--standing"],
            env=self.env(),
            cwd=str(self.home),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.mount.requests.clear()

    def ready(self, level: str = "write") -> None:
        """A bound project, its token and a recorded level."""

        self.bind()
        self.store_token()
        self.record_level(level)

    def run_ingest(self, script: Path = INGEST, **env) -> subprocess.CompletedProcess:
        return self.run_hook(script, **env)

    def ingest_calls(self) -> list[dict]:
        return [c["arguments"] for c in self.tool_calls() if c["name"] == "ingest"]

    def posted_slice(self) -> list[dict]:
        posts = [c for c in self.ingest_calls() if "slice" in c]
        self.assertEqual(len(posts), 1, self.ingest_calls())
        return posts[0]["slice"]


class SharedFixture(IngestHookTestCase):
    """The producer half of `ingest_slice.json`."""

    def test_the_hook_posts_the_shared_fixtures_wire(self):
        """Drives `ingest.sh` → `ingest --transcript` over the fixture's `transcript`.

        Equality on whole messages, so a local field riding along beside
        `uuid`, `role` and `content` fails here.
        """

        self.ready()
        self.write_transcript(*FIXTURE["transcript"])
        self.run_ingest()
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
                "slice": FIXTURE["wire"],
            },
        )

    def test_the_shared_fixtures_transcript_is_still_adversarial(self):
        """Guards the test above from passing on a transcript already in wire shape."""

        rows = FIXTURE["transcript"]
        contents = [row["message"]["content"] for row in rows]
        block_types = {b.get("type") for c in contents if isinstance(c, list) for b in c}
        self.assertLessEqual({"tool_use", "tool_result"}, block_types)
        self.assertTrue(
            block_types - {"text", "tool_use", "tool_result"},
            "no row carries a non-text block beside the tool blocks",
        )
        self.assertTrue(any("uuid" not in row for row in rows), "every row carries a uuid")
        self.assertTrue(any(isinstance(c, str) for c in contents))
        carried = set().union(*(set(row) for row in rows))
        self.assertLessEqual({"cwd", "sessionId", "parentUuid", "version"}, carried)


class Capture(IngestHookTestCase):
    def test_an_accepted_post_logs_how_far_it_reaches_and_its_batch(self):
        self.ready()
        self.write_transcript(*THREE)
        result = self.run_ingest()
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "semanticly[ingest]: accepted through u3 (batch ib_1)\n")
        self.assertEqual(
            self.posted_slice(),
            [
                wire("u1", "user", "one"),
                wire("u2", "assistant", "two"),
                wire("u3", "user", "three"),
            ],
        )

    def test_only_what_follows_the_servers_cursor_is_posted(self):
        """Drives the CLI's cut at the cursor the server answered."""

        self.ready()
        self.write_transcript(*THREE)
        self.answers(cursor("u1"), fakes.tool_result("Accepted.", ACCEPTED))
        self.run_ingest()
        post = self.ingest_calls()[1]
        self.assertEqual(post["after"], "u1")
        self.assertEqual([m["uuid"] for m in post["slice"]], ["u2", "u3"])

    def test_nothing_past_the_cursor_posts_nothing_and_logs_the_cursor(self):
        self.ready()
        self.write_transcript(*THREE)
        self.answers(cursor("u3"))
        result = self.run_ingest()
        self.assertEqual(result.stderr, "semanticly[ingest]: nothing new after u3\n")
        self.assertEqual(len(self.ingest_calls()), 1)

    def test_a_refused_batch_logs_its_reason(self):
        """Drives the hook's log of the CLI's `--json` body through `ingest_headline`."""

        self.ready()
        self.write_transcript(*THREE)
        self.answers(
            cursor(None),
            fakes.tool_result(
                "Refused.",
                {
                    "id": "ib_1",
                    "status": "refused",
                    "refused_reason": "stranded",
                    "note": "this slice was already accepted",
                    "cursor": None,
                },
            ),
        )
        result = self.run_ingest()
        self.assertEqual(result.stderr, "semanticly[ingest]: refused: stranded\n")

    def test_no_branch_ends_at_exit_0_with_the_sentence_and_no_post(self):
        """The cursor read's refusal reaches the log verbatim, and no slice is sent."""

        self.ready()
        self.write_transcript(*THREE)
        self.answers(
            fakes.tool_result(
                CLI_NO_BRANCH,
                {"error": {"code": "no_branch", "message": CLI_NO_BRANCH}},
                is_error=True,
            )
        )
        result = self.run_ingest()
        self.assertEqual(result.stderr, f"semanticly[ingest]: no_branch — {CLI_NO_BRANCH}\n")
        self.assertEqual(len(self.ingest_calls()), 1)
        self.assertNotIn("slice", self.ingest_calls()[0])

    def test_trigger_and_reason_change_nothing(self):
        """PreCompact's `trigger` and SessionEnd's `reason` reach no argument."""

        self.ready()
        self.write_transcript(*THREE)
        posted = []
        for extra in (
            {"hook_event_name": "PreCompact", "trigger": "manual"},
            {"hook_event_name": "PreCompact", "trigger": "auto"},
            {"hook_event_name": "SessionEnd", "reason": "clear"},
            {"hook_event_name": "SessionEnd", "reason": "logout"},
        ):
            self.payload_extra = extra
            self.mount.requests.clear()
            self.answers(cursor(None), fakes.tool_result("Accepted.", ACCEPTED))
            self.run_ingest()
            posted.append(self.ingest_calls())
        self.assertTrue(all(calls == posted[0] for calls in posted), posted)


class BelowWrite(IngestHookTestCase):
    """Review Focus 1. A session below `write` opens no transcript and sends nothing."""

    def watch_for_a_reader(self, fifo: Path) -> tuple[threading.Event, threading.Event]:
        """Flags `opened` when anything opens `fifo` to read it."""

        opened, stop = threading.Event(), threading.Event()

        def watch():
            while not stop.is_set():
                try:
                    fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                except OSError as exc:
                    if exc.errno != errno.ENXIO:
                        raise
                    stop.wait(0.005)
                    continue
                opened.set()
                os.close(fd)
                return

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(stop.set)
        return opened, stop

    def test_a_session_below_write_opens_no_transcript(self):
        """Drives the CLI's capture gate, which `ingest.sh` reaches before any read."""

        self.ready(level="read")
        os.mkfifo(self.transcript)
        opened, stop = self.watch_for_a_reader(self.transcript)
        result = self.run_ingest()
        stop.set()
        self.assertFalse(opened.is_set(), "the transcript was opened")
        self.assertEqual(result.stderr, GATE_READ + "\n")
        self.assertEqual(self.mount.requests, [])

    def test_no_recorded_level_sends_nothing(self):
        self.bind()
        self.store_token()
        self.write_transcript(*THREE)
        result = self.run_ingest()
        self.assertIn("has no recorded level", result.stderr)
        self.assertEqual(self.mount.requests, [])


class Cowork(IngestHookTestCase):
    """The Cowork arm. Each test runs a plugin copy whose `.semanticly` lookup succeeds.

    Under `/private/var/empty` no file can be bound, so the lookup alone would
    send nothing. The copy finds a binding, which leaves the hook's Cowork arm
    as the only thing that picks the repository.
    """

    def setUp(self):
        super().setUp()
        self.plugin_root = self.plugin_that_finds_the_binding_anywhere()

    def run_cowork(self) -> subprocess.CompletedProcess:
        return self.run_ingest(
            self.plugin_root / "hooks" / "ingest.sh", CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR
        )

    def test_cowork_posts_to_the_repository_its_first_result_names(self):
        """H-40. The call leaves `repo` out, so only the result's line names the repository."""

        self.bind(OTHER_REPO)
        self.store_token(REPO)
        self.record_level("write", REPO)
        announce_under(self, "write")
        self.write_transcript(
            record("c1", "user", "What is the refund window?"),
            *answered(None, "org_default", line_repo=REPO),
            record("c2", "assistant", "Thirty days."),
        )
        self.run_cowork()
        calls = self.ingest_calls()
        self.assertEqual({c["repo"] for c in calls}, {REPO})
        self.assertEqual({c["source_surface"] for c in calls}, {"cowork"})
        self.assertEqual([m["uuid"] for m in self.posted_slice()], ["c1", "t1", "c2"])
        names = {
            r["body"]["params"]["clientInfo"]["name"]
            for r in self.mount.requests
            if r["method"] == "POST" and r["body"].get("method") == "initialize"
        }
        self.assertEqual(names, {"cowork"})

    def test_a_cowork_task_with_no_successful_recall_posts_nothing(self):
        """H-41. A call with no result yet names nothing, so only the Cowork arm stops the post."""

        self.ready()
        self.write_transcript(record("c1", "user", "hello"), recall_call(REPO))
        result = self.run_cowork()
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(result.stderr, logged(ROW_20, "ingest"))

    def test_a_cowork_capture_never_rides_only_repo(self):
        """H-77. Under `only_repo` the hook logs row 21 and the mount sees nothing."""

        self.ready()
        self.write_transcript(
            record("c1", "user", "hello"), *answered(None, "only_repo", line_repo=REPO)
        )
        result = self.run_cowork()
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(result.stderr, f"semanticly[ingest]: {ROW_21}\n")

    def test_a_cowork_capture_posts_under_each_of_the_four_bases(self):
        """H-78. Each of the four bases posts to the line's repository with surface `cowork`."""

        for basis in ("named", "chosen", "member_default", "org_default"):
            with self.subTest(basis=basis):
                self.mount.requests.clear()
                self.ready()
                self.answers(cursor(None), fakes.tool_result("Accepted.", ACCEPTED))
                announce_under(self, "write")
                self.write_transcript(
                    record("c1", "user", "hello"),
                    *answered(None, basis, line_repo=REPO),
                    record("c2", "assistant", "Thirty days."),
                )
                self.run_cowork()
                calls = self.ingest_calls()
                self.assertEqual({c["repo"] for c in calls}, {REPO})
                self.assertEqual({c["source_surface"] for c in calls}, {"cowork"})
                self.assertEqual([m["uuid"] for m in self.posted_slice()], ["c1", "t1", "c2"])

    def test_cowork_capture_under_a_default_needs_an_announced_write_entry(self):
        """H-38's capture half. A `member_default` or `org_default` line sends nothing until `login` ran."""

        for basis in ("member_default", "org_default"):
            for entry, posts in ((None, False), ("read", False), ("write", True)):
                with self.subTest(basis=basis, entry=entry):
                    self.mount.requests.clear()
                    self.ready()
                    self.answers(cursor(None), fakes.tool_result("Accepted.", ACCEPTED))
                    announce_under(self, entry)
                    self.write_transcript(
                        record("c1", "user", "hello"), *answered(None, basis, line_repo=REPO)
                    )
                    result = self.run_cowork()
                    if posts:
                        self.assertEqual({c["repo"] for c in self.ingest_calls()}, {REPO})
                    else:
                        self.assertEqual(self.mount.requests, [])
                        self.assertEqual(result.stderr, logged(ROW_17, "ingest"))

    def test_a_cowork_capture_under_named_or_chosen_needs_no_entry(self):
        """The announcement rule is for a default alone."""

        for basis in ("named", "chosen"):
            with self.subTest(basis=basis):
                self.mount.requests.clear()
                self.ready()
                self.answers(cursor(None), fakes.tool_result("Accepted.", ACCEPTED))
                announce_under(self, None)
                self.write_transcript(
                    record("c1", "user", "hello"), *answered(None, basis, line_repo=REPO)
                )
                self.run_cowork()
                self.assertEqual({c["repo"] for c in self.ingest_calls()}, {REPO})


class ExitsZero(IngestHookTestCase):
    """Each case breaks one thing the hook depends on. `run_hook` asserts exit 0 and one line."""

    def test_an_unbound_project_sends_nothing_and_says_nothing(self):
        self.store_token()
        self.write_transcript(*THREE)
        result = self.run_ingest()
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(self.mount.requests, [])

    def test_a_malformed_file_is_said_once_and_never_sent(self):
        (self.project / ".semanticly").write_text("slt_not_a_repo\nsecond\n", encoding="utf-8")
        self.store_token()
        result = self.run_ingest()
        self.assertIn("semanticly[ingest]:", result.stderr)
        self.assertNotIn("slt_not_a_repo", result.stderr)
        self.assertEqual(self.mount.requests, [])

    def test_a_malformed_payload_exits_0_with_one_line(self):
        self.ready()
        result = subprocess.run(
            [str(INGEST)],
            input="not json",
            env=self.env(),
            cwd=str(self.home),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertIn("session", result.stderr)
        self.assertEqual(self.mount.requests, [])

    def test_a_payload_without_a_session_exits_0_with_one_line(self):
        self.ready()
        self.payload_extra = {"session_id": ""}
        result = self.run_ingest()
        self.assertIn("named no session", result.stderr)
        self.assertEqual(self.mount.requests, [])

    def test_a_missing_transcript_exits_0_with_one_line(self):
        self.ready()
        result = self.run_ingest()
        self.assertIn(str(self.transcript), result.stderr)
        self.assertEqual(self.ingest_calls(), [])

    def test_no_token_and_no_sign_in_under_the_file_exits_0_with_the_not_signed_in_line(self):
        """`capture_token` may mint under the file, so the missing unscoped token is what ends it."""

        self.ready()
        self.keychain.store.write_text(json.dumps({"entries": {}, "calls": []}), encoding="utf-8")
        self.write_transcript(*THREE)
        result = self.run_ingest()
        self.assertEqual(result.stderr, f"semanticly[ingest]: {NOT_SIGNED_IN}\n")
        self.assertEqual(self.mount.requests, [])

    def test_a_revoked_token_exits_0_with_one_line(self):
        """Review Focus 2. The mount's 401 reaches the log as one line."""

        self.ready()
        self.write_transcript(*THREE)
        self.mount.script["initialize"] = fakes.http_answer(
            401, {"error": {"code": "invalid_token", "message": "The token was revoked."}}
        )
        result = self.run_ingest()
        self.assertIn("invalid_token", result.stderr)
        self.assertEqual(self.ingest_calls(), [])

    def test_a_cli_that_is_not_executable_exits_0_with_one_line(self):
        copied = self.home / "plugin"
        shutil.copytree(PLUGIN, copied, ignore=shutil.ignore_patterns("__pycache__"))
        (copied / "scripts" / "semanticly").chmod(0o644)
        self.plugin_root = copied
        self.bind()
        result = self.run_ingest(copied / "hooks" / "ingest.sh")
        self.assertIn("no runnable CLI", result.stderr)

    def test_an_unset_plugin_root_still_reaches_the_cli(self):
        self.ready()
        self.write_transcript(*THREE)
        result = self.run_ingest(CLAUDE_PLUGIN_ROOT=None)
        self.assertIn("accepted through u3", result.stderr)

    def test_the_hook_never_removes_the_fallback_log(self):
        """A failed `mktemp` leaves `/dev/null` as the log, and no trap removes it."""

        self.ready()
        self.write_transcript(*THREE)
        shims = self.home / "shims"
        shims.mkdir()
        log = self.home / "rm.log"
        (shims / "mktemp").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (shims / "rm").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n', encoding="utf-8")
        for name in ("mktemp", "rm"):
            (shims / name).chmod(0o755)
        self.run_ingest(PATH=f"{shims}{os.pathsep}{self.env()['PATH']}")
        self.assertEqual(len(self.ingest_calls()), 2)
        self.assertNotIn("/dev/null", log.read_text(encoding="utf-8") if log.exists() else "")


class BranchPendingTests(IngestHookTestCase):
    """The gap refusal of §6.6, under a `.semanticly` file."""

    def test_branch_pending_on_a_slice_holds_the_cursor_and_exits_0(self):
        """Run 1 relays the refusal in one line, run 2 posts the same slice, run 3 finds nothing new."""

        self.ready()
        self.write_transcript(*THREE)
        pending = (
            "This connection's branch in `acme/support` is still being created, so "
            "nothing was written. Send the same call again after `retry_after_seconds`."
        )
        server = {"cursor": None, "refuse": True, "posts": []}

        def ingest(arguments):
            if "slice" not in arguments:
                return cursor(server["cursor"])
            server["posts"].append(arguments)
            if server["refuse"]:
                server["refuse"] = False
                return fakes.refusal("branch_pending", pending, beside={"retry_after_seconds": 5})
            server["cursor"] = arguments["slice"][-1]["uuid"]
            return fakes.tool_result("Accepted.", ACCEPTED)

        self.mount.script["ingest"] = ingest
        started = time.monotonic()
        first = self.run_ingest()
        self.assertLess(time.monotonic() - started, 5, "the hook waited")
        self.assertEqual(
            (first.stdout, first.stderr), ("", f"semanticly[ingest]: branch_pending — {pending}\n")
        )
        self.assertEqual(len(server["posts"]), 1)
        second = self.run_ingest()
        self.assertEqual(len(server["posts"]), 2)
        self.assertEqual(server["posts"][1], server["posts"][0], "the same slice, `after` included")
        self.assertEqual(second.stdout, "")
        third = self.run_ingest()
        self.assertIn("nothing new after u3", third.stderr)


class CaptureMintTestCase(IngestHookTestCase):
    """A project whose `.semanticly` names the repository, with the unscoped token alone held."""

    def mint_ready(self) -> None:
        self.bind()
        self.sign_in()
        self.mount.script["list_repos"] = fakes.repos_answer(ROWS, None)
        self.mount.script[MINT] = capture_minted()
        self.record_level("write")
        self.write_transcript(*THREE)

    def held(self) -> str | None:
        return self.keychain.entries().get(
            (cli.KEYCHAIN_SERVICE, cli.keychain_account(REPO, self.origin))
        )


class CaptureMint(CaptureMintTestCase):
    def test_the_hook_mints_a_token_uploads_under_it_and_logs_one_line(self):
        """H-125. Drives `ingest.sh` → `ingest --transcript` → `capture_token`."""

        self.mint_ready()
        result = self.run_ingest()
        self.assertEqual(
            (result.stdout, result.stderr),
            ("", "semanticly[ingest]: accepted through u3 (batch ib_1)\n"),
        )
        [mint] = mints(self.mount)
        self.assertEqual(mint["body"], {"repo": REPO})
        self.assertEqual(self.held(), CAPTURE_TOKEN)
        self.assertEqual(bearers(self.mount, "ingest"), [f"Bearer {CAPTURE_TOKEN}"] * 2)
        self.assertEqual([r for r in self.mount.requests if r["path"].endswith(BRANCH_PATHS)], [])
        stop = self.home / "semanticly" / "mint-stop.json"
        stopped = stop.read_text(encoding="utf-8") if stop.exists() else ""
        for secret in (CAPTURE_TOKEN, UNSCOPED_TOKEN):
            for where, shown in (
                ("stdout", result.stdout),
                ("the hook log", result.stderr),
                ("mint-stop.json", stopped),
            ):
                self.assertNotIn(secret, shown, f"a token was shown in {where}")

    def test_a_mint_past_its_deadline_ends_the_hook_at_exit_0_with_one_line(self):
        """H-128. Drives a stalled mint in a plugin copy whose `MINT_DEADLINE` is lowered."""

        probe = "MINT_DEADLINE = 10.0\n"
        if probe not in CLI_PATH.read_text(encoding="utf-8"):
            self.fail(
                "the CLI holds no `MINT_DEADLINE = 10.0` (Task 15.183), "
                "so no mint deadline bounds the hook"
            )
        self.plugin_root = self.plugin_with({probe: "MINT_DEADLINE = 2.0\n"})
        self.mint_ready()
        self.mount.script[MINT] = fakes.stalled(capture_minted())
        started = time.monotonic()
        result = self.run_ingest(self.plugin_root / "hooks" / "ingest.sh")
        self.assertLess(time.monotonic() - started, 10, "the deadline did not end the hook")
        self.assertEqual(
            result.stderr, "semanticly[ingest]: " + contract.MINT_LATE.format(repo=REPO) + "\n"
        )
        self.assertIsNone(self.held())
        self.assertEqual(self.ingest_calls(), [])


class CaptureMintCowork(CaptureMintTestCase):
    """H-127, a guard. The copy's lookup finds the file, so only `--surface cowork` stops the mint."""

    def test_a_cowork_task_mints_nothing_and_uploads_under_a_held_token(self):
        self.plugin_root = self.plugin_that_finds_the_binding_anywhere()
        self.mint_ready()
        self.write_transcript(
            record("c1", "user", "What is the refund window?"),
            *answered(REPO),
            record("c2", "assistant", "Thirty days."),
        )
        hook = self.plugin_root / "hooks" / "ingest.sh"
        with self.subTest(token="none held"):
            result = self.run_ingest(hook, CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR)
            self.assertIn(f"No token for `{REPO}`", result.stderr)
            self.assertEqual(mints(self.mount), [])
            self.assertEqual(self.mount.requests, [])
        with self.subTest(token="held"):
            self.store_token()
            result = self.run_ingest(hook, CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR)
            self.assertIn("accepted through", result.stderr)
            self.assertEqual(mints(self.mount), [])
            self.assertEqual({c["source_surface"] for c in self.ingest_calls()}, {"cowork"})
            self.assertEqual(bearers(self.mount, "ingest"), ["Bearer slt_test"] * 2)


class DecoyOnPath(ProofTestCase):
    """A `semanticly` found on PATH is never run by a hook (§7.44)."""

    def test_no_hook_runs_a_semanticly_found_on_path(self):
        """Drives all five hooks, with a decoy first on PATH under each source of the repository."""

        for state in ("a file", "an announced default", "neither"):
            with self.subTest(state=state):
                self.reset()
                decoy = self.home / "decoy"
                decoy.mkdir()
                marker = self.home / "decoy-ran"
                script = decoy / "semanticly"
                script.write_text(f"#!/bin/sh\ntouch {str(marker)!r}\nexit 97\n", encoding="utf-8")
                script.chmod(0o755)
                self.sign_in(repo_token=True)
                self.serve(ORG_DEFAULT if state != "neither" else None)
                if state == "a file":
                    self.bind()
                if state == "an announced default":
                    self.announce()
                path = os.pathsep.join(
                    [str(decoy), str(self.keychain.bin), os.environ.get("PATH", "/usr/bin:/bin")]
                )
                for hook in ("session-start", "sweep", "prompt", "ingest", "memory"):
                    self.fire(hook, PATH=path)
                self.assertFalse(marker.exists(), "a hook ran the decoy `semanticly`")


if __name__ == "__main__":
    unittest.main()

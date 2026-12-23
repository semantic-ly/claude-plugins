"""Task 4.1, the refusal record (§5.2's block "A refused token that this computer kept").

A refusal under the keychain's token, with a code the arm answers, is recorded
in `~/.semanticly/refused/<name>.json` before the arm acts. While the record
stands no request goes under that token, and each call takes the arm from the
record. The tests patch `EXPIRED_TOKEN_CODES` to hold `missing_scope`, as F-l (j)
does, and use `token_expired` as a tool error for the code the tree already
answers. They live in this one file, where the plan names five.

Every expected string is a block of the plan, held line by line in
`refused_strings.py`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import unittest
import unittest.mock
import subprocess
import types
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import contract
import fakes
import refused_strings as S
from test_ingest import (
    EXPIRED_CODE,
    ENV_TOKEN_REFUSED,
    EXPIRED_DEFAULT_LINE,
    HAND_ALONE,
    HAND_PLAIN,
    HAND_REPO,
    LOGIN_REMEDY,
    MINT,
    MINT_LIMITED,
    MINT_SIGNED_OUT,
    MINT_WAITING,
    MINT_WAITING_FAILED,
    OLD_SECRET,
    REMEDY_REPO,
    REPO,
    SESSION,
    TOKEN_REPLACED_LINE,
    IngestMemoryTests,
    floor_lines,
    floor_refused_lines,
    ExpiryRoadTestCase,
    cursor_answer,
    row,
    expiry_codes,
    mint_deadline,
    refused_with,
)
from test_init import (
    BINDING_PATH,
    BRANCHES_PATH,
    CLIENT_BINDING_PATH,
    CONSOLE,
    PROVISION_PATH,
    REPOS,
    TERMINAL_SENTENCE,
    InitTestCase,
    branch_rows,
    provision_bound,
    provision_pending,
    provision_route,
)
from test_init import bound_answer as init_bound_answer
from test_login import (
    CLI_TOKEN_PATH,
    LoginDefaultTestCase,
    LoginTestCase,
    repo_answer,
    unscoped_answer,
)

# The login tests in this module sign in through the fake browser, as `test_login` does. These
# two names make `unittest` set and restore BROWSER for this module, alone or in the suite.
from test_login import setUpModule, tearDownModule  # noqa: F401
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET
from test_remember import pending
from test_resolve import (
    ORG_DEFAULT,
    SCOPE_REFUSED,
    SCOPE_REFUSED_REMEMBER,
    SCOPE_SENTENCE,
    bound_answer,
    mint_answer,
)
from test_semanticly import cli

SCOPE_REFUSAL = fakes.refusal("missing_scope", "This token lacks the `write` scope.")
ACCEPTED_FACT = fakes.tool_result(
    "F-9 fact:f9f9f9",
    {"written": [{"id": "F-9", "sha": "f9f9f9"}], "branch": "agent/claude-code/ci"},
)
FIVE_MINUTES = 5


def lines(block: tuple[str, ...], repo: str = REPO) -> list[str]:
    """The lines of a plan block, with `{repo}` filled."""

    return [line.format(repo=repo) if "{repo}" in line else line for line in block]


OTHER_RUN_SECRET = "slt_repo_other_run_99887766554433221100ffee"


def plant_lock(home: Path) -> None:
    """`mint.lock` as a run that is minting leaves it, taken just now by a process that lives."""

    (home / "mint.lock").write_text(
        json.dumps({"pid": os.getpid(), "taken_at": time.time(), "nonce": "planted"}),
        encoding="utf-8",
    )


def lock_freed_after(test, seconds: float, action) -> None:
    """The mint's lock held by another run until `seconds` from now, when `action` runs and the lock goes."""

    plant_lock(test.home)

    def release() -> None:
        try:
            action()
        finally:
            (test.home / "mint.lock").unlink(missing_ok=True)

    timer = threading.Timer(seconds, release)
    timer.daemon = True
    test.addCleanup(timer.cancel)
    timer.start()


def lock_freed_after_the_lookup(test, mount: fakes.FakeMount, action) -> None:
    """The lock held as above, released one second after the mount's first `list_repos`.

    A run reads the keychain right after its lookup, so it holds no token
    when `action` runs and waits on the lock while `action` stores one.
    """

    plant_lock(test.home)
    answer = mount.script["list_repos"]
    started: list[bool] = []

    def release() -> None:
        try:
            action()
        finally:
            (test.home / "mint.lock").unlink(missing_ok=True)

    def lookup(arguments):
        if not started:
            started.append(True)
            timer = threading.Timer(1.0, release)
            timer.daemon = True
            test.addCleanup(timer.cancel)
            timer.start()
        return answer(arguments) if callable(answer) else answer

    mount.script["list_repos"] = lookup


def other_run_stores(
    home: Path, shim: fakes.KeychainShim, account: str, secret: str, *, age: float = 7200
) -> None:
    """What another run leaves after it stores `secret` and has it refused.

    The keychain holds `secret`, `mint-times.json` holds its time, and the
    account's record names that time and stands.
    """

    shim.put("semanticly", account, secret)
    path = home / "mint-times.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    minted = time.time() - age
    state.setdefault("minted", {})[account] = minted
    path.write_text(json.dumps(state), encoding="utf-8")
    (home / "refused").mkdir(exist_ok=True)
    name = hashlib.sha256(account.encode("utf-8")).hexdigest()[:32]
    (home / "refused" / f"{name}.json").write_text(
        json.dumps(
            {
                "account": account,
                "minted": minted,
                "code": "token_expired",
                "carried": True,
                "at": time.time(),
            }
        ),
        encoding="utf-8",
    )


class RecordTestCase(ExpiryRoadTestCase):
    """A file road whose token is held, with helpers that write and read the record."""

    def setUp(self):
        super().setUp()
        self.memory = self.home / "projects" / "-Users-someone-app" / "memory"
        self.memory.mkdir(parents=True)
        (self.memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")
        self.document = self.home / "runbook.md"
        self.document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")

    # --- the record's file ---------------------------------------------------

    def record_path(self, mount: fakes.FakeMount) -> Path:
        name = hashlib.sha256(self.account(mount).encode("utf-8")).hexdigest()[:32]
        return self.home / "refused" / f"{name}.json"

    def record(self, mount: fakes.FakeMount) -> dict | None:
        try:
            return json.loads(self.record_path(mount).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def stamp(self, mount: fakes.FakeMount, when: object) -> None:
        """`mint-times.json` holding `when` for the repository's account."""

        state = self.times_state()
        state.setdefault("minted", {})[self.account(mount)] = when
        (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")

    def plant_record(
        self,
        mount: fakes.FakeMount,
        *,
        minted: object = "match",
        code: str = "missing_scope",
        carried: bool = True,
        at: float | None = None,
        account: str | None = None,
    ) -> None:
        """A record as a refusal leaves it. `minted` `"match"` is the time `mint-times.json` holds."""

        if minted == "match":
            minted = self.times_state().get("minted", {}).get(self.account(mount))
        self.record_path(mount).parent.mkdir(parents=True, exist_ok=True)
        self.record_path(mount).write_text(
            json.dumps(
                {
                    "account": account or self.account(mount),
                    "minted": minted,
                    "code": code,
                    "carried": carried,
                    "at": time.time() if at is None else at,
                }
            ),
            encoding="utf-8",
        )

    def held_road(
        self, script: dict | None = None, *, age: float = 60, carried: bool = True, **record
    ) -> fakes.FakeMount:
        """A file road holding the old token, minted `age` seconds ago, with a record that stands."""

        mount = self.start(script)
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - age)
        self.plant_record(mount, carried=carried, **record)
        return mount

    # --- the calls -----------------------------------------------------------

    def argv(self, call: str, repo: str = REPO) -> list[str]:
        return {
            "remember": ["remember", "--repo", repo, self.FACT],
            "file": [
                "ingest",
                "--repo",
                repo,
                "--session-id",
                SESSION,
                "--file",
                str(self.prepared()),
            ],
            "document": [
                "ingest",
                "--repo",
                repo,
                "--kind",
                "document",
                "--file",
                str(self.document),
            ],
            "memory": [
                "ingest",
                "--repo",
                repo,
                "--session-id",
                SESSION,
                "--memory-dir",
                str(self.memory),
            ],
            "transcript": [
                "ingest",
                "--repo",
                repo,
                "--session-id",
                SESSION,
                "--transcript",
                str(self.transcript),
            ],
            "recall": ["recall", "--repo", repo, "refunds"],
        }[call]

    def held_line(self, call: str) -> str:
        return (S.REFUSED_HELD_REMEMBER if call == "remember" else S.REFUSED_HELD)[0].format(
            repo=REPO
        )

    def under(self, mount: fakes.FakeMount, secret: str) -> list[dict]:
        """Every request that carried `secret` as its bearer."""

        return [
            r for r in mount.requests if r["headers"].get("authorization") == f"Bearer {secret}"
        ]

    def files_hold(self, secret: str) -> list[str]:
        """Which files under the home hold `secret`, 8 characters of it, or a SHA-256 of it."""

        marks = {secret[i : i + 8] for i in range(len(secret) - 7)}
        for text in (secret, f"{secret}\n"):
            digest = hashlib.sha256(text.encode()).hexdigest()
            marks |= {digest, digest[:32], digest[:16]}
        found = []
        for path in self.home.rglob("*"):
            if path.is_file():
                data = path.read_bytes().decode("utf-8", "replace")
                if any(mark in data for mark in marks):
                    found.append(path.name)
        return found


class RecordWriteTests(RecordTestCase):
    """C-344. What a refusal under the keychain's token writes, and where."""

    def refuse_remember(self, *, age: float = 60, stamp: object = "now") -> fakes.FakeMount:
        mount = self.start({"remember": SCOPE_REFUSAL})
        self.hold(mount, OLD_SECRET)
        if stamp == "now":
            self.stamp(mount, time.time() - age)
        elif stamp != "none":
            self.stamp(mount, stamp)
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            self.run_cli(self.argv("remember"))
        return mount

    def test_a_refusal_under_the_keychains_token_is_recorded_against_its_mint_time(self):
        """C-344. Drives a `remember` refused `missing_scope` at the call, inside the floor.

        The file holds exactly `account`, `minted`, `code`, `carried` and `at`.
        `minted` is the number `mint-times.json` holds, and `carried` is true.
        No file under the home holds the token, 8 characters of it, or a SHA-256 of it.
        """

        started = time.time()
        mount = self.refuse_remember()
        record = self.record(mount)
        self.assertIsNotNone(record, "no record was written")
        self.assertEqual(sorted(record), ["account", "at", "carried", "code", "minted"])
        self.assertEqual(record["account"], self.account(mount))
        self.assertEqual(record["code"], "missing_scope")
        self.assertIs(record["carried"], True)
        self.assertEqual(record["minted"], self.times_state()["minted"][self.account(mount)])
        self.assertGreaterEqual(record["at"], started)
        for secret in (OLD_SECRET, REPO_SECRET):
            self.assertEqual(self.files_hold(secret), [], "a file holds a token or a mark of one")

    def test_a_record_names_no_mint_time_when_the_account_has_none(self):
        """C-344. With no `mint-times.json`, one that does not read, and a boolean time, `minted` is `null`."""

        cases = {"no file": "none", "a file that does not read": "garbage", "a boolean": True}
        for name, stamp in cases.items():
            with self.subTest(file=name):
                (self.home / "mint-times.json").unlink(missing_ok=True)
                (self.home / "mint.lock").unlink(missing_ok=True)

                # A token with no time is replaced at once, and the resend's refusal
                # is recorded against the new time. A lock another run holds keeps
                # the arm from its delete, so the first record is the one left.

                self.plant_lock()
                with mint_deadline(1.0):
                    if stamp == "garbage":
                        (self.home / "mint-times.json").write_text("{not json", encoding="utf-8")
                        mount = self.start({"remember": SCOPE_REFUSAL})
                        self.hold(mount, OLD_SECRET)
                        with expiry_codes(EXPIRED_CODE, "missing_scope"):
                            self.run_cli(self.argv("remember"))
                    else:
                        mount = self.refuse_remember(stamp=stamp)
                (self.home / "mint.lock").unlink(missing_ok=True)
                record = self.record(mount)
                self.assertIsNotNone(record, "no record was written")
                self.assertIsNone(record["minted"])

    def test_a_refusal_that_is_not_the_keychains_or_not_the_arms_writes_no_record(self):
        """C-344. A refusal under the sign-in token, under `SEMANTICLY_TOKEN`, and a code outside the tuple."""

        with (
            self.subTest(refused="under the sign-in token"),
            expiry_codes(EXPIRED_CODE, "missing_scope"),
        ):
            mount = self.start({"initialize": refused_with("missing_scope")})
            self.run_cli(self.argv("recall"))
            self.assertIsNone(self.record(mount))
        with (
            self.subTest(refused="under SEMANTICLY_TOKEN"),
            expiry_codes(EXPIRED_CODE, "missing_scope"),
        ):
            mount = self.start({"remember": SCOPE_REFUSAL})
            self.hold(mount, OLD_SECRET)
            os.environ["SEMANTICLY_TOKEN"] = "slt_env_99887766554433221100ffeeddccbb"
            self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
            self.run_cli(self.argv("remember"))
            self.assertIsNone(self.record(mount))
            os.environ.pop("SEMANTICLY_TOKEN", None)
        with self.subTest(refused="a code outside the tuple"):
            mount = self.start({"remember": fakes.refusal("insufficient_level", "Read only.")})
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            with expiry_codes(EXPIRED_CODE, "missing_scope"):
                self.run_cli(self.argv("remember"))
            self.assertIsNone(self.record(mount))

    def test_the_resends_refusal_is_recorded_against_the_new_tokens_time(self):
        """C-344, finding H1. The first send is refused, the arm stores a new token, and the resend is refused again."""

        mount = self.start({"remember": [SCOPE_REFUSAL, SCOPE_REFUSAL]})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        started = time.time()
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            self.run_cli(self.argv("remember"))
        record = self.record(mount)
        self.assertIsNotNone(record, "no record was written")
        self.assertGreaterEqual(record["minted"], started, "the record names the old token's time")
        self.assertEqual(record["minted"], self.times_state()["minted"][self.account(mount)])

    def test_a_refusal_met_after_the_arm_ran_in_a_sweep_is_recorded(self):
        """C-344, finding L5. A sweep takes the arm at its first transcript and is refused at its second.

        The second transcript's refusal is met after `cfg.reminted` is set, and
        the file holds the new token's time.
        """

        sweep = self.home / "sweep"
        sweep.mkdir()
        for session in ("sa", "sb"):
            (sweep / f"{session}.jsonl").write_text(
                json.dumps(
                    {
                        "uuid": f"{session}-1",
                        "type": "user",
                        "sessionId": "x",
                        "cwd": "/Users/someone",
                        "message": {"role": "user", "content": "one"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        posts = []
        accepted = fakes.tool_result(
            "Accepted.",
            {
                "id": "ib_1",
                "repo": REPO,
                "status": "queued",
                "accepted_through": "u1",
                "branch": "b",
                "note": "queued",
            },
        )

        def ingest(arguments):
            if "slice" not in arguments:
                return cursor_answer(None)
            posts.append(arguments["session_ref"])

            # The first post is refused, its resend under the new token is accepted, and
            # the second transcript's post under that token is refused.

            return accepted if len(posts) == 2 else SCOPE_REFUSAL

        mount = self.start({"ingest": ingest})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        started = time.time()
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
        record = self.record(mount)
        self.assertIsNotNone(record, "no record was written")
        self.assertGreaterEqual(record["minted"], started)

    def test_the_record_is_on_disk_before_the_arm_takes_the_lock(self):
        """C-344. A run whose lock another process holds has still left the record."""

        mount = self.start({"remember": SCOPE_REFUSAL})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_lock()
        with expiry_codes(EXPIRED_CODE, "missing_scope"), mint_deadline(1.0):
            self.run_cli(self.argv("remember"))
        self.assertIsNotNone(self.record(mount), "the record waited for the lock")


class RecordGateTests(RecordTestCase):
    """C-345. While a record stands, no request goes under the token it names."""

    CALLS = ("remember", "file", "document", "memory")

    def run_call(self, mount: fakes.FakeMount, call: str) -> tuple[int, str]:
        self.plant_level()
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv(call))
        return code, err

    def unread_line(self, call: str) -> str:
        return S.REFUSED_UNREAD[1 if call == "remember" else 0].format(repo=REPO)

    def assert_held(
        self, mount: fakes.FakeMount, call: str, *tail: str, line: str | None = None
    ) -> None:
        """The call sent nothing, printed the held line (or `line`) and what follows it, and exited 1."""

        before = len(self.shim.deletes())
        code, err = self.run_call(mount, call)
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(mount.requests, [], f"the {call} sent a request")
        self.assertEqual(self.said(err), [line or self.held_line(call), *tail], err)
        self.assertEqual(len(self.shim.deletes()), before, "a token was deleted")
        self.assertEqual(self.held(mount), OLD_SECRET)

    def assert_goes(self, mount: fakes.FakeMount, call: str) -> None:
        code, err = self.run_call(mount, call)
        self.assertTrue(self.under(mount, OLD_SECRET), f"the {call} sent nothing under the token")
        self.assertNotIn("refused the token this computer holds", err)

    def test_no_text_goes_under_a_token_the_record_names(self):
        """C-345. A `remember`, an `ingest --file`, a document and a memory upload send no request at all.

        Each prints `ac-cli-refused-held`, in its `remember` form for a
        `remember`, exits 1, and leaves the token in the keychain.
        """

        for call in self.CALLS:
            with self.subTest(call=call):
                self.assert_held(self.held_road(), call)

    def test_a_standing_wait_or_signed_out_or_a_held_lock_follows_the_held_line(self):
        """C-345. Under a mint wait, an open `signed_out` and a lock another process holds, the same calls send nothing."""

        for call in self.CALLS:
            with self.subTest(call=call, gate="a failed wait"):
                mount = self.held_road()
                self.plant_wait(mount, 600, "failed")
                self.assert_held(mount, call, MINT_WAITING_FAILED.format(repo=REPO, minutes=10))
            with self.subTest(call=call, gate="a limiting wait"):
                mount = self.held_road()
                self.plant_wait(mount, 600)
                self.assert_held(mount, call, MINT_WAITING.format(repo=REPO, minutes=10))
            with self.subTest(call=call, gate="signed_out"):
                mount = self.held_road()
                self.plant_signed_out(mount)
                self.assert_held(mount, call, MINT_SIGNED_OUT.format(repo=REPO))
            with self.subTest(call=call, gate="a lock held by another process"), mint_deadline(1.0):
                mount = self.held_road(age=7200)
                self.plant_lock()
                self.assert_held(mount, call)
                (self.home / "mint.lock").unlink(missing_ok=True)

    def test_a_transcript_upload_and_a_sweep_send_no_cursor_read_under_the_record(self):
        """C-345, by D156. Neither sends a cursor read under the held token, and no slice is posted."""

        sweep = self.home / "sweep"
        sweep.mkdir()
        (sweep / "sa.jsonl").write_text(
            json.dumps(
                {
                    "uuid": "sa-1",
                    "type": "user",
                    "sessionId": "x",
                    "cwd": "/",
                    "message": {"role": "user", "content": "one"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        for name, argv in (
            ("a transcript", self.argv("transcript")),
            ("a sweep", ["ingest", "--repo", REPO, "--sweep", str(sweep)]),
        ):
            with self.subTest(upload=name):
                mount = self.held_road()
                self.plant_level()
                mount.requests.clear()
                self.run_cli(argv)
                self.assertEqual(
                    self.under(mount, OLD_SECRET), [], "a request went under the token"
                )
                self.assertEqual(self.ingest_arguments(mount), [], "a cursor read or a slice went")

    def test_a_recall_goes_under_the_sign_in_token_while_a_record_stands(self):
        """C-345. A `recall` sends its one request under the sign-in token and prints nothing for it."""

        mount = self.held_road()
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("recall"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the held token")
        self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {UNSCOPED_SECRET}"])
        self.assertEqual(self.said(err), [])

    def test_a_record_that_names_another_time_or_the_variables_token_holds_nothing_back(self):
        """C-345. A record for another token's time, and `SEMANTICLY_TOKEN` with the same record, send as today."""

        for call in ("remember", "memory"):
            with self.subTest(call=call, record="another time"):
                mount = self.held_road(minted=time.time() - 9999)
                self.assert_goes(mount, call)
            with self.subTest(call=call, record="the variable's token"):
                mount = self.held_road()
                os.environ["SEMANTICLY_TOKEN"] = "slt_env_99887766554433221100ffeeddccbb"
                self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                self.plant_level()
                mount.requests.clear()
                code, _, err = self.run_cli(self.argv(call))
                os.environ.pop("SEMANTICLY_TOKEN", None)
                self.assertTrue(mount.requests, "nothing was sent under the variable's token")
                self.assertNotIn("refused the token this computer holds", err)

    def test_a_record_with_no_mint_time_stands_by_derived_statements_151_and_155(self):
        """C-345. `minted` null stands with no account time, and with a time no later than `at`. A later time ends it.

        A token with no time counts as old (statements 125 and 134), so while
        the record stands nothing goes under it and the arm replaces it, and
        the call goes once under the new token. A time 100 seconds old is inside
        the floor, so the token is kept and the call is held.
        """

        now = time.time()
        for name, stamp, expected in (
            ("no time for the account", None, "replaced"),
            ("a time before `at`", now - 100, "held"),
            ("a time after `at`", now + 100, "goes"),
        ):
            with self.subTest(account_time=name):
                mount = self.start({"remember": ACCEPTED_FACT})
                self.hold(mount, OLD_SECRET)
                if stamp is not None:
                    self.stamp(mount, stamp)
                self.plant_record(mount, minted=None, at=now)
                if expected == "held":
                    self.assert_held(mount, "remember")
                elif expected == "replaced":
                    self.run_call(mount, "remember")
                    self.assertEqual(
                        self.under(mount, OLD_SECRET), [], "a request went under the old token"
                    )
                    self.assertEqual(len(self.mints(mount)), 1)
                    self.assertEqual(self.bearers(mount, "remember"), [f"Bearer {REPO_SECRET}"])
                else:
                    self.assert_goes(mount, "remember")

    def test_a_record_does_not_lapse_by_age_while_it_stands(self):
        """C-345, by A38. A record 31 days old whose `minted` matches holds each call.

        One that names another account counts as unread by statement 148's case
        4, so it holds each call and prints `ac-cli-refused-unread`.
        """

        old = time.time() - 31 * 86400
        for call in self.CALLS:
            with self.subTest(call=call, record="31 days old and matching"):
                self.assert_held(self.held_road(at=old), call)
            with self.subTest(call=call, record="another account"):
                mount = self.held_road(account="elsewhere.example:acme/support")
                self.assert_held(mount, call, line=self.unread_line(call))

    def test_a_record_that_does_not_stand_is_deleted_by_the_next_run_that_reads_it(self):
        """C-345. A record 31 days old whose usable `minted` differs from the account's time is deleted, and the call goes."""

        mount = self.held_road(minted=time.time() - 12345, at=time.time() - 31 * 86400)
        self.assert_goes(mount, "remember")
        self.assertIsNone(self.record(mount), "a record that does not stand was kept")

    def test_a_held_call_writes_nothing(self):
        """C-346. After a `remember` the record held back, the file's bytes and its modification time are as they were."""

        mount = self.held_road()
        path = self.record_path(mount)
        old = time.time() - 500
        os.utime(path, (old, old))
        before = path.read_bytes()
        self.run_call(mount, "remember")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mtime, old)


class RecordArmTests(RecordTestCase):
    """C-346. The arm from the record, and what a `2xx` leaves."""

    def test_the_arm_runs_from_the_record_and_a_2xx_never_clears_it(self):
        """C-346, the file road. With the token over an hour old the arm deletes it, mints, and sends the fact once.

        No request under the old token holds the fact. The record is gone after
        the store, and `ac-cli-refused-held` is nowhere on stderr.
        """

        mount = self.held_road({"remember": ACCEPTED_FACT}, age=7200)
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.said(err), [TOKEN_REPLACED_LINE.format(repo=REPO)])
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the old token")
        self.assertEqual(self.bearers(mount, "remember"), [f"Bearer {REPO_SECRET}"])
        self.assertIsNone(self.record(mount), "the store left the record")

    def test_the_default_roads_arm_from_the_record_prints_the_lead_and_its_own_line(self):
        """C-346 and C-352 row 8. After the default road's delete the run sends no mint and no fact.

        Its stderr is `ac-cli-remember-row-8-after`, which is the resolution
        line, `ac-cli-remember-unsaved` and `ac-cli-expired-default`.
        """

        mount = self.under_default(held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_record(mount)
        mount.requests.clear()
        code, _, err = self.run_cli(["remember", self.FACT])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.mints(mount), [])
        self.assertEqual(self.bearers(mount, "remember"), [])
        self.assertEqual(self.said(err), lines(S.ROW_8_AFTER), err)
        self.assertIsNone(self.held(mount))

    def test_a_file_road_delete_whose_mint_fails_prints_the_lead_and_the_mints_line(self):
        """C-346 and C-352 row 9. The fact is not sent, and the held line is nowhere."""

        failures = {
            "a 503": fakes.http_answer(
                503, {"error": {"code": "unavailable", "message": "Try again."}}
            ),
            "a 401": fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}}),
            "a cut-off connection": fakes.reset(),
        }
        for name, answer in failures.items():
            with self.subTest(mint=name):
                mount = self.held_road({MINT: answer}, age=7200)
                mount.requests.clear()
                code, _, err = self.run_cli(self.argv("remember"))
                said = self.said(err)
                self.assertEqual(
                    code, cli.EXIT_API if name != "a cut-off connection" else code, err
                )
                self.assertEqual(said[:1], [S.REMEMBER_UNSAVED[0].format(repo=REPO)], err)
                self.assertNotIn("refused the token this computer holds", err)
                self.assertEqual(self.bearers(mount, "remember"), [], "the fact was sent")
                self.assertIsNone(self.held(mount))

    def test_a_2xx_leaves_the_record_as_it_was(self):
        """C-346, finding H2. A `recall` answered under the sign-in token leaves the file's bytes and time alone."""

        mount = self.held_road()
        path = self.record_path(mount)
        old = time.time() - 500
        os.utime(path, (old, old))
        before = path.read_bytes()
        self.run_cli(self.argv("recall"))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mtime, old)

    def test_under_an_open_signed_out_the_default_road_deletes_nothing_and_ends_on_row_3(self):
        """C-346 and C-352 row 3. The default road keeps the token under an open entry.

        Its stderr is `ac-cli-remember-row-3-default`.
        """

        mount = self.under_default(held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_record(mount)
        self.plant_signed_out(mount)
        mount.requests.clear()
        code, _, err = self.run_cli(["remember", self.FACT])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.said(err), lines(S.ROW_3_DEFAULT), err)
        self.assertEqual(self.held(mount), OLD_SECRET)


class RecordRecallFlagTests(RecordTestCase):
    """C-348. A refusal at `initialize` moves `recall` to the sign-in and holds every other call."""

    def refused_at_initialize(self, mount: fakes.FakeMount) -> None:
        """A `recall` under the held token, refused `token_expired` at `initialize`."""

        mount.script["initialize"] = [refused_with(EXPIRED_CODE), {}]
        self.run_cli(self.argv("recall"))
        mount.script["initialize"] = {}
        mount.requests.clear()

    def test_a_refusal_at_initialize_moves_recall_to_the_sign_in(self):
        """C-348. Under a mint wait a `recall` refused at `initialize` deletes nothing and writes `carried` false.

        The next `recall` sends its one request under the sign-in token and is
        answered. A `remember` and a transcript upload send nothing under the
        held token.
        """

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_wait(mount, 600, "failed")
        before = len(self.shim.deletes())
        self.refused_at_initialize(mount)
        self.assertEqual(len(self.shim.deletes()), before, "the arm deleted a token under the wait")
        self.assertEqual(self.mints(mount), [])
        record = self.record(mount)
        self.assertIsNotNone(record, "no record was written")
        self.assertIs(record["carried"], False)
        code, _, err = self.run_cli(self.argv("recall"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.under(mount, OLD_SECRET), [])
        self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {UNSCOPED_SECRET}"])
        for call in ("remember", "transcript"):
            mount.requests.clear()
            self.plant_level()
            self.run_cli(self.argv(call))
            self.assertEqual(self.under(mount, OLD_SECRET), [], f"the {call} sent under the token")

    def test_after_the_waits_end_an_upload_takes_the_arm_and_the_next_recall_goes_under_the_new_token(
        self,
    ):
        """C-348's last sentence. Once the wait is over, an upload deletes the held token and mints.

        Nothing goes under the old token. The store deletes the record, and the
        next `recall` goes under the new token.
        """

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_wait(mount, 600, "failed")
        self.refused_at_initialize(mount)
        self.assertIsNotNone(self.record(mount), "no record was written")
        state = self.times_state()
        state.pop("wait", None)
        state.pop("wait_why", None)
        (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")
        self.plant_level()
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("file"))
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the old token")
        self.assertEqual(len(self.mints(mount)), 1, err)
        self.assertEqual(self.held(mount), REPO_SECRET)
        self.assertIsNone(self.record(mount), "the store left the record")
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("recall"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {REPO_SECRET}"])

    def test_a_refusal_that_carried_nothing_does_not_write_over_one_that_did(self):
        """C-348. A record that stands with `carried` true keeps it when a later refusal carried nothing."""

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        self.plant_record(mount, carried=True)
        mount.script["initialize"] = refused_with(EXPIRED_CODE)
        mount.script["remember"] = ACCEPTED_FACT
        self.run_cli(self.argv("recall"))
        self.assertIs(self.record(mount)["carried"], True)

    def test_under_signed_out_the_recall_goes_under_the_sign_in_and_a_refused_sign_in_holds_the_query(
        self,
    ):
        """C-348, `scope-keeper`'s gap 7. A sign-in the fake takes answers it. One it refuses at `initialize` sees no query."""

        mount = self.held_road(carried=False)
        self.plant_signed_out(mount)
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("recall"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {UNSCOPED_SECRET}"])
        mount = self.held_road(carried=False)
        self.plant_signed_out(mount)
        mount.script["initialize"] = refused_with(EXPIRED_CODE)
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("recall"))
        self.assertNotEqual(code, 0)
        self.assertEqual(
            [sent for sent in mount.wire() if b"refunds" in sent.blob()],
            [],
            "a request held the query",
        )

    def test_no_file_is_written_or_read_under_semanticly_token(self):
        """C-348. With the variable set, a refusal writes no record and a standing one holds nothing."""

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        os.environ["SEMANTICLY_TOKEN"] = "slt_env_99887766554433221100ffeeddccbb"
        self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
        mount.script["initialize"] = refused_with(EXPIRED_CODE)
        self.run_cli(self.argv("recall"))
        self.assertIsNone(self.record(mount))


class RememberNotSentTests(RecordTestCase):
    """C-352. Each row of §5.2's table "A `remember` that was not sent", by the final bytes.

    A run is one command, so the hand-run and the `/semanticly:remember` runs
    are one subtest each here, with no terminal on either.
    """

    UNSAVED = S.REMEMBER_UNSAVED[0].format(repo=REPO)
    EXPIRED_TOOL_ERROR = "semanticly: token_expired \N{EM DASH} The token has expired."

    def run_remember(self, mount: fakes.FakeMount, *flags: str) -> tuple[int, list[str]]:
        mount.requests.clear()
        code, _, err = self.run_cli(
            ["remember", *flags, self.FACT] if not flags else ["remember", *flags, self.FACT]
        )
        return code, self.said(err)

    def refusal_lines(self, block: tuple[str, ...]) -> list[str]:
        return [
            self.EXPIRED_TOOL_ERROR if "<the refusal>" in line else line for line in lines(block)
        ]

    def test_a_remember_that_was_not_sent_says_nothing_was_saved_on_the_file_road(self):
        """C-352, rows 1, 2, 3, 5, 6 and 7 on a `.semanticly` file, and a hand-run `--repo` with no arm."""

        with self.subTest(row=1):
            code, said = self.run_remember(self.held_road(), "--repo", REPO)
            self.assertEqual((code, said), (cli.EXIT_API, lines(S.ROW_1)))
        with self.subTest(row=2):
            mount = self.held_road()
            self.plant_wait(mount, 300, "failed")
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual((code, said), (cli.EXIT_API, lines(S.ROW_2)))
        with self.subTest(row=3):
            mount = self.held_road()
            self.plant_signed_out(mount)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual((code, said), (cli.EXIT_API, lines(S.ROW_3)))
        with self.subTest(row=5):
            mount = self.held_road(age=7200)
            self.shim.answer_delete(51, keep=True)
            self.addCleanup(self.shim.answer_delete, None)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.shim.answer_delete(None)
            self.assertEqual((code, said), (cli.EXIT_API, lines(S.ROW_1)))
        with self.subTest(row=6):
            (self.project / ".semanticly").unlink(missing_ok=True)
            mount = self.start(resolved=self.OTHER_DEFAULT, bind=None)
            self.announce(mount, repo="acme/docs")
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            self.plant_record(mount)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual(
                (code, said),
                (cli.EXIT_API, [f"{lines(S.ROW_1)[0]} {REMEDY_REPO.format(repo=REPO)}"]),
            )
        with self.subTest(row=7), mint_deadline(1.0):
            mount = self.held_road(age=7200)
            self.plant_lock()
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual((code, said), (cli.EXIT_API, lines(S.ROW_1)))

    def test_a_remember_that_was_not_sent_says_nothing_was_saved_on_the_default_road(self):
        """C-352, rows 1, 3, 8, 10 and 12 for a run that resolved the default, with the resolution line first."""

        with self.subTest(row=1):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            self.plant_record(mount)
            self.assertEqual(self.run_remember(mount), (cli.EXIT_API, lines(S.ROW_1_DEFAULT)))
        with self.subTest(row=3):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            self.plant_record(mount)
            self.plant_signed_out(mount)
            self.assertEqual(self.run_remember(mount), (cli.EXIT_API, lines(S.ROW_3_DEFAULT)))
        with self.subTest(row=8):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_record(mount)
            self.assertEqual(self.run_remember(mount), (cli.EXIT_API, lines(S.ROW_8_AFTER)))
        with self.subTest(row=10), expiry_codes(EXPIRED_CODE):
            mount = self.under_default(
                {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")}, held=OLD_SECRET
            )
            self.stamp(mount, time.time() - 7200)
            self.assertEqual(
                self.run_remember(mount), (cli.EXIT_API, self.refusal_lines(S.ROW_10_AFTER))
            )
        read_gone = 44 if sys.platform == "darwin" else 1
        with self.subTest(row=12):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_record(mount)

            # The token is read once, and then another process has deleted it.
            # ASSUMPTION for cli-developer: `after=1` models one read ahead of the
            # arm's read under the lock. Move `after` if the build reads the
            # keychain a different number of times before that read.

            self.shim.answer_read(self.account(mount), read_gone, "", after=1)
            self.addCleanup(self.shim.answer_read, None)
            self.assertEqual(
                self.run_remember(mount), (cli.EXIT_API, lines(S.ROW_12_DEFAULT_AFTER))
            )

    def test_a_hand_run_remember_for_an_announced_default_ends_on_each_form_of_the_short_line(self):
        """C-352, `privacy-auditor`'s finding L6. Rows 8 and 10 with `--repo` end on the three forms, with no resolution line."""

        for form, expected in self.HAND_FORMS.items():
            with self.subTest(row=8, form=form):
                mount = self.under_default(held=OLD_SECRET, form=form)
                if form != "plain":
                    self.stamp(mount, time.time() - 7200)
                self.plant_record(mount)
                code, said = self.run_remember(mount, "--repo", REPO)
                self.assertEqual((code, said), (cli.EXIT_API, [self.UNSAVED, expected]))
            with self.subTest(row=10, form=form), expiry_codes(EXPIRED_CODE):
                mount = self.under_default(
                    {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")},
                    held=OLD_SECRET,
                    form=form,
                )
                if form != "plain":
                    self.stamp(mount, time.time() - 7200)
                code, said = self.run_remember(mount, "--repo", REPO)
                self.assertEqual(said, [self.UNSAVED, self.EXPIRED_TOOL_ERROR, expected])
        with self.subTest(row=12):
            read_gone = 44 if sys.platform == "darwin" else 1
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_record(mount)

            # ASSUMPTION for cli-developer: `after=1` as in row 12 above.

            self.shim.answer_read(self.account(mount), read_gone, "", after=1)
            self.addCleanup(self.shim.answer_read, None)
            self.assertEqual(
                self.run_remember(mount, "--repo", REPO), (cli.EXIT_API, lines(S.ROW_12_HAND))
            )

    def test_a_remember_whose_mint_failed_after_the_delete_prints_the_lead_first(self):
        """C-352, rows 9 and 11 on the file road. The lead comes first and the mint's own line last."""

        failure = fakes.http_answer(
            503, {"error": {"code": "unavailable", "message": "Try again."}}
        )
        with self.subTest(row=9):
            mount = self.held_road({MINT: failure}, age=7200)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual((code, said[:1]), (cli.EXIT_API, [self.UNSAVED]))
            self.assertIn("503 unavailable", "".join(said[-1:]))
        with self.subTest(row=11), expiry_codes(EXPIRED_CODE):
            mount = self.start(
                {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired."), MINT: failure}
            )
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertEqual(said[:1], [self.UNSAVED])
            self.assertIn("503 unavailable", "".join(said[-1:]))

    def test_where_a_gate_kept_the_token_a_refusal_in_this_run_prints_no_lead(self):
        """C-352, D153. A refusal in this run where the floor kept the token, or the delete did not take, has no lead."""

        with self.subTest(end="the floor kept the token"), expiry_codes(EXPIRED_CODE):
            mount = self.start({"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")})
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.assertNotIn(self.UNSAVED, said)
            self.assertEqual(said[:1], [self.EXPIRED_TOOL_ERROR])
        with self.subTest(end="the delete did not take"), expiry_codes(EXPIRED_CODE):
            mount = self.start({"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")})
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.shim.answer_delete(51, keep=True)
            code, said = self.run_remember(mount, "--repo", REPO)
            self.shim.answer_delete(None)
            self.assertEqual(said, [self.EXPIRED_TOOL_ERROR])

    def test_an_upload_prints_neither_the_lead_nor_the_saved_form(self):
        """C-352, `privacy-auditor`'s finding F7. A hand-run `ingest --file` in the ends of rows 1 and 8 prints the lines for a sent call."""

        with self.subTest(row=1):
            mount = self.held_road()
            mount.requests.clear()
            code, _, err = self.run_cli(self.argv("file"))
            self.assertEqual(self.said(err), [S.REFUSED_HELD[0].format(repo=REPO)])
        with self.subTest(row=8):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_record(mount)
            code, _, err = self.run_cli(self.argv("file"))
            self.assertEqual(self.said(err), [HAND_ALONE])


BRANCHES = "GET /v1/repos/acme/support/branches"
WHOAMI_ROUTE = "GET /v1/whoami"


class KeptTokenDuringAWaitTests(RecordTestCase):
    """C-357. Nothing goes under a refused token this computer kept, and a record that cannot be read or written is no loophole."""

    def refuse_dir(self) -> None:
        """`~/.semanticly/refused` as a file, so no record can be written."""

        (self.home / "refused").write_text("", encoding="utf-8")

    def test_nothing_goes_under_a_kept_refused_token_during_a_mint_wait(self):
        """C-357. Under a file with a wait standing and the record standing with `carried` true, four calls send nothing under it.

        A `remember` and a document print the held line and then the wait's
        line. A `recall` sends its one request under the sign-in token. An
        upload sends nothing. The keychain holds the same token afterwards.
        """

        for call in ("remember", "document"):
            with self.subTest(call=call):
                mount = self.held_road(age=7200)
                self.plant_wait(mount, 600, "failed")
                self.plant_level()
                mount.requests.clear()
                self.run_cli(self.argv(call))
                self.assertEqual(self.under(mount, OLD_SECRET), [])
                self.assertEqual(
                    self.said(self.last_err),
                    [self.held_line(call), MINT_WAITING_FAILED.format(repo=REPO, minutes=10)],
                )
                self.assertEqual(self.held(mount), OLD_SECRET)
        with self.subTest(call="recall"):
            mount = self.held_road(age=7200)
            self.plant_wait(mount, 600, "failed")
            mount.requests.clear()
            self.run_cli(self.argv("recall"))
            self.assertEqual(self.bearers(mount, "recall"), [f"Bearer {UNSCOPED_SECRET}"])
            self.assertEqual(self.under(mount, OLD_SECRET), [])
        for call in ("memory", "transcript"):
            with self.subTest(call=call):
                mount = self.held_road(age=7200)
                self.plant_wait(mount, 600, "failed")
                self.plant_level()
                mount.requests.clear()
                self.run_cli(self.argv(call))
                self.assertEqual(self.under(mount, OLD_SECRET), [])
                self.assertEqual(self.held(mount), OLD_SECRET)

    def test_a_start_run_under_a_standing_record_sends_no_call_under_the_held_token(self):
        """C-357, by D156. An announced default with a record standing sends no `{}` call under the token."""

        mount = self.under_default(held=OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        self.plant_record(mount)
        mount.requests.clear()
        self.start_run("c357-start")
        self.assertEqual([r for r in mount.requests if r["path"].endswith("/provision")], [])
        self.assertEqual(self.under(mount, OLD_SECRET), [])

    def test_a_record_with_carried_false_holds_the_four_calls_back_too(self):
        """C-357, by A41. The four calls run again with `carried` false and send no `initialize` under the held token."""

        for call in ("remember", "document", "memory", "transcript"):
            with self.subTest(call=call):
                mount = self.held_road(age=7200, carried=False)
                self.plant_wait(mount, 600, "failed")
                self.plant_level()
                mount.requests.clear()
                self.run_cli(self.argv(call))
                self.assertEqual(self.under(mount, OLD_SECRET), [])

    def test_a_record_that_cannot_be_written_deletes_the_token_it_would_keep(self):
        """C-357, the owner's item 6. With `refused` unwritable, a `remember` refused `token_expired` deletes the token.

        It prints `ac-cli-remember-unsaved`, `ac-cli-refused-unrecorded` and the
        wait's line, and the next `remember`, upload and recall send nothing
        under the old token.
        """

        self.refuse_dir()
        mount = self.start({"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_wait(mount, 300, "failed")
        code, _, err = self.run_cli(self.argv("remember"))
        said = self.said(err)
        self.assertEqual(said[:1], [S.REMEMBER_UNSAVED[0].format(repo=REPO)], err)
        self.assertIn(S.REFUSED_UNRECORDED[0].format(repo=REPO), said)
        self.assertEqual(said[-1:], [MINT_WAITING_FAILED.format(repo=REPO, minutes=5)])
        self.assertIsNone(self.held(mount), "the token was kept")
        for call in ("remember", "file", "recall"):
            mount.requests.clear()
            self.run_cli(self.argv(call))
            self.assertEqual(self.under(mount, OLD_SECRET), [], call)

    def test_the_delete_reaches_every_road_where_the_token_would_be_kept(self):
        """C-357, by A42. The floor on both roads, a lock another process holds, and a road with no arm delete the token.

        `ac-cli-refused-unrecorded` follows the refusal, the floor's line is
        absent, and a road with no arm ends with the remedy.
        """

        refusal = fakes.refusal(EXPIRED_CODE, "The token has expired.")
        unrecorded = S.REFUSED_UNRECORDED[0].format(repo=REPO)
        with expiry_codes(EXPIRED_CODE):
            self.refuse_dir()
            with self.subTest(road="the file road inside the floor"):
                mount = self.start({"remember": refusal})
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 60)
                code, _, err = self.run_cli(self.argv("remember"))
                self.assertIn(unrecorded, self.said(err))
                self.assertNotIn("which is abnormal", err)
                self.assertIsNone(self.held(mount))
            with self.subTest(road="the default road inside the floor"):
                mount = self.under_default({"remember": refusal}, held=OLD_SECRET)
                self.stamp(mount, time.time() - 60)
                code, _, err = self.run_cli(["remember", self.FACT])
                self.assertIn(unrecorded, self.said(err))
                self.assertIsNone(self.held(mount))
            with self.subTest(road="a road with no arm"):
                (self.project / ".semanticly").unlink(missing_ok=True)
                mount = self.start({"remember": refusal}, resolved=self.OTHER_DEFAULT, bind=None)
                self.announce(mount, repo="acme/docs")
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 60)
                code, _, err = self.run_cli(self.argv("remember"))
                self.assertEqual(
                    self.said(err)[-1], f"{unrecorded} {REMEDY_REPO.format(repo=REPO)}"
                )
                self.assertIsNone(self.held(mount))
            with self.subTest(road="a lock another process holds"), mint_deadline(1.0):
                mount = self.start({"remember": refusal})
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 7200)
                self.plant_lock()
                self.run_cli(self.argv("remember"))
                self.assertIsNone(self.held(mount))
                (self.home / "mint.lock").unlink(missing_ok=True)

    def test_a_signed_out_does_not_keep_a_token_whose_refusal_cannot_be_recorded(self):
        """C-354, A42's subtest. With `signed_out` open and `refused` unwritable, the token is deleted on each road.

        stderr is `ac-cli-unrecorded-signed-out` for a posted file,
        `ac-cli-remember-unrecorded-signed-out` for a `remember` under a file
        and `…-default` for one that resolved a default, filled with the refusal.
        """

        tool_error = "semanticly: token_expired \N{EM DASH} The token has expired."
        http_error = "semanticly: 401 token_expired \N{EM DASH} The token has expired."

        def fill(block, refusal=tool_error):
            return [
                refusal
                if "<the refusal>" in line
                else line.format(repo=REPO)
                if "{repo}" in line
                else line
                for line in block
            ]

        self.refuse_dir()
        with expiry_codes(EXPIRED_CODE):
            with self.subTest(call="a posted file"):
                mount = self.start(
                    {"initialize": refused_with(EXPIRED_CODE, "The token has expired.")}
                )
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 7200)
                self.plant_signed_out(mount)
                self.run_cli(self.argv("file"))
                self.assertEqual(
                    self.said(self.last_err), fill(S.UNRECORDED_SIGNED_OUT, http_error)
                )
                self.assertIsNone(self.held(mount), "the token was kept")
            with self.subTest(call="a remember under a file"):
                mount = self.start(
                    {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")}
                )
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 7200)
                self.plant_signed_out(mount)
                self.run_cli(self.argv("remember"))
                self.assertEqual(self.said(self.last_err), fill(S.REMEMBER_UNRECORDED_SIGNED_OUT))
                self.assertIsNone(self.held(mount))
            with self.subTest(call="a remember that resolved a default"):
                mount = self.under_default(
                    {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")},
                    held=OLD_SECRET,
                )
                self.stamp(mount, time.time() - 7200)
                self.plant_signed_out(mount)
                self.run_cli(["remember", self.FACT])
                self.assertEqual(
                    self.said(self.last_err), fill(S.REMEMBER_UNRECORDED_SIGNED_OUT_DEFAULT)
                )
                self.assertIsNone(self.held(mount))

    def test_a_record_that_does_not_read_holds_every_call_and_prints_the_unread_line(self):
        """C-357, by A44. Bytes that are no JSON, a record with `minted` missing, and a path that cannot be read hold the calls.

        A call that ends with the token held prints `ac-cli-refused-unread`, in
        its `remember` form for a `remember`.
        """

        def broken(mount, how):
            path = self.record_path(mount)
            path.parent.mkdir(parents=True, exist_ok=True)
            if how == "no json":
                path.write_text("{not json", encoding="utf-8")
            elif how == "minted missing":
                path.write_text(
                    json.dumps(
                        {
                            "account": self.account(mount),
                            "code": "missing_scope",
                            "carried": True,
                            "at": time.time(),
                        }
                    ),
                    encoding="utf-8",
                )
            else:
                path.mkdir()

        for how in ("no json", "minted missing", "a read that is refused"):
            for call in ("remember", "document", "memory"):
                with self.subTest(file=how, call=call):
                    mount = self.start()
                    self.hold(mount, OLD_SECRET)
                    self.stamp(mount, time.time() - 60)
                    broken(mount, how)
                    self.plant_level()
                    mount.requests.clear()
                    self.run_cli(self.argv(call))
                    self.assertEqual(self.under(mount, OLD_SECRET), [])
                    form = S.REFUSED_UNREAD[1 if call == "remember" else 0].format(repo=REPO)
                    self.assertEqual(self.said(self.last_err), [form])
        with self.subTest(case="a token stored after the file's time"):
            mount = self.start({"remember": ACCEPTED_FACT})
            self.hold(mount, OLD_SECRET)
            broken(mount, "no json")
            old = time.time() - 5000
            os.utime(self.record_path(mount), (old, old))
            self.stamp(mount, time.time() - 60)
            self.run_cli(self.argv("remember"))
            self.assertTrue(self.under(mount, OLD_SECRET), "a newer token was held back")

    def test_a_record_that_names_the_wrong_kinds_of_value_holds_the_calls(self):
        """C-357, unread case 4 and the wrong kinds. `minted` as a string, `carried` as a number and `at` as a string each hold."""

        wrong = {
            "minted as a string": {"minted": "yesterday"},
            "carried as a number": {"carried": 1},
            "at as a string": {"at": "now"},
        }
        for name, change in wrong.items():
            with self.subTest(record=name):
                mount = self.start()
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 60)
                self.plant_record(mount)
                body = json.loads(self.record_path(mount).read_text(encoding="utf-8"))
                self.record_path(mount).write_text(json.dumps({**body, **change}), encoding="utf-8")
                mount.requests.clear()
                self.run_cli(self.argv("remember"))
                self.assertEqual(self.under(mount, OLD_SECRET), [])

    def test_a_start_runs_refused_provision_inside_the_floor_writes_the_record(self):
        """C-357, finding M1. A `{}` call refused under the keychain's token inside the floor writes the record, `carried` true.

        The next memory upload and transcript upload send nothing under it.
        """

        refused = {"token_expired": EXPIRED_CODE, "missing_scope": "missing_scope"}
        for name, code in refused.items():
            with self.subTest(code=name), expiry_codes(EXPIRED_CODE, "missing_scope"):
                mount = self.under_default(
                    {
                        "POST /v1/repos/acme/support/provision": fakes.http_answer(
                            401 if code == EXPIRED_CODE else 403,
                            {"error": {"code": code, "message": "Refused."}},
                        )
                    },
                    held=OLD_SECRET,
                )
                self.stamp(mount, time.time() - 60)
                self.start_run(f"c357-{name}")
                record = self.record(mount)
                self.assertIsNotNone(record, "the start run wrote no record")
                self.assertIs(record["carried"], True)
                for call in ("memory", "transcript"):
                    self.plant_level()
                    mount.requests.clear()
                    self.run_cli(self.argv(call))
                    self.assertEqual(self.under(mount, OLD_SECRET), [], call)

    def test_a_store_for_another_repository_leaves_the_record_standing(self):
        """C-357, finding 1. A store for another repository rewrites `mint-times.json`, and the calls are still held."""

        mount = self.held_road()
        other = cli.keychain_account("acme/other", mount.url)
        state = self.times_state()
        state["minted"][other] = time.time()
        (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")
        mount.requests.clear()
        self.run_cli(self.argv("remember"))
        self.assertEqual(self.under(mount, OLD_SECRET), [])


class BranchReadsUnderARecordTests(RecordTestCase):
    """C-357 and C-358. `export`, `whoami` and `init` read nothing under a token the record names, or one behind a stop."""

    def whoami_mount(self) -> fakes.FakeMount:
        mount = self.under_default(
            {
                WHOAMI_ROUTE: fakes.http_answer(
                    200, {"agent": None, "org": "acme", "scopes": ["read"], "token": "dana-cli"}
                ),
                BRANCHES: fakes.http_answer(200, {"branches": []}),
            },
            held=REPO_SECRET,
        )
        return mount

    def branch_reads(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["path"].endswith("/branches")]

    def test_whoami_sends_no_branch_read_under_a_refused_token_and_says_so(self):
        """C-357, finding 4. With a record standing `whoami` prints `branch —` and `ac-cli-whoami-refused` and exits 0."""

        mount = self.whoami_mount()
        self.stamp(mount, time.time() - 60)
        self.plant_record(mount)
        mount.requests.clear()
        code, out, err = self.run_cli(["whoami"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.branch_reads(mount), [])
        self.assertIn("branch —", out)
        self.assertEqual(self.said(err), [S.WHOAMI_REFUSED[0].format(repo=REPO)])

    def test_whoami_with_a_record_that_does_not_read_prints_the_second_line_and_reads_no_branch(
        self,
    ):
        """C-357, the sixteenth pass. An unreadable record gives the second line of `ac-cli-whoami-refused`.

        The plain form prints `branch —` and exits 0. With `--json`,
        `resolution.branch` is null and the code is 0. No branch read goes out.
        """

        mount = self.whoami_mount()
        self.stamp(mount, time.time() - 60)
        self.plant_record(mount)
        self.record_path(mount).write_text("{not json", encoding="utf-8")
        second = [S.WHOAMI_REFUSED[1].format(repo=REPO)]
        with self.subTest(form="plain"):
            mount.requests.clear()
            code, out, err = self.run_cli(["whoami"])
            self.assertEqual(code, 0, err)
            self.assertIn("branch —", out)
            self.assertEqual(self.said(err), second)
            self.assertEqual(self.branch_reads(mount), [])
        with self.subTest(form="json"):
            mount.requests.clear()
            code, out, err = self.run_cli(["whoami", "--json"])
            self.assertEqual(code, 0, err)
            self.assertIsNone(json.loads(out)["resolution"]["branch"])
            self.assertEqual(self.said(err), second)
            self.assertEqual(self.branch_reads(mount), [])

    def test_no_branch_read_goes_under_a_token_behind_a_stop(self):
        """C-358. With a mint stop standing and the keychain holding the token, `whoami` and `init` read no branch list under it.

        `whoami` prints `branch —`. With no stop the read goes, and under
        `SEMANTICLY_TOKEN` it goes under the variable's token.
        """

        mount = self.whoami_mount()
        self.plant_stop(mount)
        mount.requests.clear()
        code, out, err = self.run_cli(["whoami"])
        self.assertEqual(self.branch_reads(mount), [], "`whoami` read a branch list behind a stop")
        self.assertIn("branch —", out)
        with self.subTest(case="no stop"):
            self.stop_path().unlink()
            mount.requests.clear()
            self.run_cli(["whoami"])
            self.assertEqual(len(self.branch_reads(mount)), 1)

    def test_export_goes_under_the_sign_in_token_while_a_record_stands(self):
        """C-357, the owner's answer on `export`. The `GET` goes under the sign-in token, with its `--topic`."""

        mount = self.held_road(
            {
                "GET /v1/repos/acme%2Fsupport/facts": fakes.http_answer(
                    200,
                    {
                        "repo": "support",
                        "ref": "main",
                        "branch": "main",
                        "facts": [],
                        "has_more": False,
                    },
                )
            }
        )
        mount.requests.clear()
        self.run_cli(["export", "--repo", REPO, "--topic", "billing"])
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the held token")


class NoMarkGoesUnderARefusedTokenTests(RecordTestCase):
    """P-36, at the CLI. A planted mark never rides under a token Semantic.ly refused, across the next runs."""

    def test_no_planted_mark_goes_under_a_token_semanticly_refused(self):
        """P-36. A fact, a file, a document, a memory entry and a prompt each carry a mark and are refused at the call.

        The first run of each is refused `missing_scope` inside the floor.
        Across the five next runs of each, no request under that token holds a
        mark, and a prompt's mark goes under the sign-in token alone.
        """

        marks = {
            "remember": "zq7factmark",
            "file": "zq7filemark",
            "document": "zq7docmark",
            "memory": "zq7memorymark",
            "recall": "zq7promptmark",
        }
        self.prepared().write_text(
            json.dumps(
                [
                    {
                        "uuid": "u1",
                        "role": "user",
                        "content": [{"type": "text", "text": marks["file"]}],
                    }
                ]
            ),
            encoding="utf-8",
        )
        self.document.write_text(f"# Runbook\n\n{marks['document']}\n", encoding="utf-8")
        (self.memory / "release.md").write_text(
            IngestMemoryTests.PROJECT_ENTRY.replace("Refunds", marks["memory"]), encoding="utf-8"
        )
        refusal = SCOPE_REFUSAL
        mount = self.start({"remember": refusal, "ingest": refusal, "recall": refusal})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        self.plant_level()
        argv = {
            "remember": ["remember", "--repo", REPO, marks["remember"]],
            "recall": ["recall", "--repo", REPO, marks["recall"]],
            **{k: self.argv(k) for k in ("file", "document", "memory")},
        }
        for call, words in argv.items():
            self.run_cli(words)
        mount.requests.clear()
        mount.script["recall"] = fakes.tool_result("", {"lines": [], "text": "", "level": "write"})
        for _ in range(5):
            for call, words in argv.items():
                self.run_cli(words)
        under_old = [
            r for r in mount.requests if r["headers"].get("authorization") == f"Bearer {OLD_SECRET}"
        ]
        for request in under_old:
            for name, mark in marks.items():
                self.assertNotIn(
                    mark.encode(), request["raw"], f"{name}'s mark went under the token"
                )
        for secret in (OLD_SECRET, REPO_SECRET):
            self.assertEqual(self.files_hold(secret), [], "a file holds a token or a mark of one")


class InitUnderARecordTests(InitTestCase):
    """C-357 and C-358, `init`. A record turns a held token into one `init` does not trust."""

    def account(self) -> str:
        return f"{os.environ['SEMANTICLY_API_URL'].removeprefix('http://')}:{REPO}"

    def hold_with_a_record(self, age: float) -> None:
        cli.keychain_set(REPO, OLD_SECRET)
        minted = time.time() - age
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account(): minted}}), encoding="utf-8"
        )
        name = hashlib.sha256(self.account().encode()).hexdigest()[:32]
        (self.home / "refused").mkdir(exist_ok=True)
        (self.home / "refused" / f"{name}.json").write_text(
            json.dumps(
                {
                    "account": self.account(),
                    "minted": minted,
                    "code": "missing_scope",
                    "carried": True,
                    "at": time.time(),
                }
            ),
            encoding="utf-8",
        )

    def test_init_mints_before_it_reads_a_branch_while_a_record_stands(self):
        """C-357, the owner's answer on A43. `init` treats the held token as not held and mints through `mint_repo_token`.

        Its branch read goes under the new token.
        """

        mount = self.mount()
        self.sign_in(repo_token=False)
        self.hold_with_a_record(7200)
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        order = [
            r["path"] for r in mount.requests if r["path"] in ("/mcp/cli-token", BRANCHES_PATH)
        ]
        self.assertEqual(order[:2], ["/mcp/cli-token", BRANCHES_PATH], "a branch read came first")
        for request in self.requests_to(mount, "GET", BRANCHES_PATH):
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")

    def test_init_deletes_the_record_when_it_stores_a_token(self):
        """C-357, statement 118. The mint `init` makes while a record stands is stored, and the store deletes the file."""

        self.mount()
        self.sign_in(repo_token=False)
        self.hold_with_a_record(7200)
        name = hashlib.sha256(self.account().encode()).hexdigest()[:32]
        self.assertTrue((self.home / "refused" / f"{name}.json").exists())
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(cli.keychain_get(REPO), REPO_SECRET, "no token was stored")
        self.assertFalse(
            (self.home / "refused" / f"{name}.json").exists(), "the store left the record"
        )

    def test_init_mints_over_a_token_another_run_stored_while_it_waited_when_a_record_stands(self):
        """C-357, statement 152. `mint_repo_token` treats a token another run stored, with a record standing, as the one before.

        It mints, and the branch read goes under the new token. Nothing goes
        under the token the other run stored.
        """

        mount = self.mount()
        self.sign_in(repo_token=False)
        lock_freed_after_the_lookup(
            self,
            mount,
            lambda: other_run_stores(self.home, self.shim, self.account(), OTHER_RUN_SECRET),
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        under_other = [
            r
            for r in mount.requests
            if r["headers"].get("authorization") == f"Bearer {OTHER_RUN_SECRET}"
        ]
        self.assertEqual(under_other, [], "a request went under the token another run stored")
        self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
        reads = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual([r["headers"]["authorization"] for r in reads], [f"Bearer {REPO_SECRET}"])

    def test_init_inside_the_floor_reads_nothing_and_prints_the_held_line(self):
        """C-357. Inside the floor `init` prints `ac-cli-refused-held`, sends no mint and no branch read, and writes no file."""

        mount = self.mount()
        self.sign_in(repo_token=False)
        self.hold_with_a_record(60)
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 1, err)
        self.assertIn(S.REFUSED_HELD[0].format(repo=REPO), err)
        self.assertNotIn("had expired", err)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assertEqual(self.requests_to(mount, "GET", BRANCHES_PATH), [])
        self.assertFalse(self.marker().exists())

    def test_no_branch_read_goes_under_a_token_behind_a_stop(self):
        """C-358, `init`. With a mint stop standing and the token held, `init` with no terminal reads no branch list.

        It prints `TERMINAL_SENTENCE`. With no stop the read goes as today.
        """

        mount = self.mount()
        self.sign_in(repo_token=True)
        (self.home / "mint-stop.json").write_text(
            json.dumps({"stops": {self.account(): {"written_at": time.time()}}}), encoding="utf-8"
        )
        code, out, err = self.run_cli(["init", "--repo", REPO])
        self.assertEqual(
            self.requests_to(mount, "GET", BRANCHES_PATH),
            [],
            "`init` read a branch list behind a stop",
        )
        self.assertIn(TERMINAL_SENTENCE, out)
        (self.home / "mint-stop.json").unlink()
        self.run_cli(["init", "--repo", REPO])
        self.assertEqual(len(self.requests_to(mount, "GET", BRANCHES_PATH)), 1)

    def test_init_with_no_terminal_reads_no_branch_list_while_a_record_stands(self):
        """C-357. `init_read_only` treats the token as not held, prints `TERMINAL_SENTENCE` and reads nothing under it."""

        mount = self.mount()
        self.sign_in(repo_token=False)
        self.hold_with_a_record(60)
        code, out, err = self.run_cli(["init", "--repo", REPO])
        self.assertEqual(self.requests_to(mount, "GET", BRANCHES_PATH), [])
        self.assertIn(TERMINAL_SENTENCE, out)


class TakeoverTestCase(RecordTestCase):
    """Another run stores a token while this one waits for the lock, or between its read and its arm."""

    def other_run_stores(self, mount: fakes.FakeMount) -> None:
        other_run_stores(self.home, self.shim, self.account(mount), OTHER_RUN_SECRET)


class TokenTakenOverUnderTheLockTests(TakeoverTestCase):
    """C-357, statement 152. The start run reads the record for a token it finds under the lock."""

    PROVISION = "POST /v1/repos/acme/support/provision"
    REFUSED = fakes.http_answer(
        401, {"error": {"code": EXPIRED_CODE, "message": "The token has expired."}}
    )

    def test_a_start_run_that_takes_over_another_runs_token_after_a_refusal_reads_its_record(self):
        """C-357, `renewed_start_token`. Another run stores a token with a record standing before the arm reads the keychain.

        The start run sends no `{}` under that token, and takes the arm from the
        record, which deletes it and mints.
        """

        holder: dict = {}

        def refused(body):
            self.other_run_stores(holder["mount"])
            return self.REFUSED

        holder["mount"] = mount = self.under_default(
            {self.PROVISION: [refused, bound_answer()]}, held=OLD_SECRET
        )
        self.stamp(mount, time.time() - 7200)
        mount.requests.clear()
        self.start_run("c357-takeover-arm")
        self.assertEqual(
            self.under(mount, OTHER_RUN_SECRET),
            [],
            "a call went under the token another run stored",
        )
        self.assertEqual(len(self.mints(mount)), 1, "the arm did not mint over it")
        self.assertEqual(self.held(mount), REPO_SECRET)

    def test_a_start_run_that_finds_another_runs_token_once_it_has_the_lock_reads_its_record(self):
        """C-357, `start_provision` after `repository_token`. The keychain is empty until another run stores a token under the lock.

        The start run sends no `{}` under that token, because its record stands.
        """

        mount = self.under_default({self.PROVISION: bound_answer()})
        lock_freed_after_the_lookup(self, mount, lambda: self.other_run_stores(mount))
        mount.requests.clear()
        self.start_run("c357-takeover-lock")
        self.assertEqual(
            self.under(mount, OTHER_RUN_SECRET),
            [],
            "a call went under the token another run stored",
        )


class RecordReadDuringARunTests(TakeoverTestCase):
    """C-345 and C-352 row 4. A record or a stop that appears while a run is under way."""

    def test_a_stop_written_after_the_run_read_its_token_keeps_the_token_and_ends_on_the_held_line_with_the_remedy(
        self,
    ):
        """C-352 row 4. The record held the call, and a stop appears before the arm has the lock.

        The fact is not sent, the token stays, and the line is the `remember`
        form of `ac-cli-refused-held` with the remedy of statement 95.
        """

        mount = self.held_road(age=7200)
        lock_freed_after(self, 1.0, lambda: self.plant_stop(mount))
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(mount.requests, [], "a request went out")
        self.assertEqual(
            self.said(err),
            [f"{S.REFUSED_HELD_REMEMBER[0].format(repo=REPO)} {REMEDY_REPO.format(repo=REPO)}"],
            err,
        )
        self.assertEqual(self.held(mount), OLD_SECRET)
        self.assertEqual(self.shim.deletes(), [])

    def test_a_resend_under_a_token_another_run_stored_reads_the_record_for_it(self):
        """C-345, finding M1. Run A is refused under T1 while another run stores T2 and a record that stands for T2.

        A sends no fact under T2. A `recall` in its place goes under the
        sign-in token.
        """

        with self.subTest(call="remember"):
            mount = self.start()
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 7200)

            def refused(arguments):
                self.other_run_stores(mount)
                return fakes.refusal(EXPIRED_CODE, "The token has expired.")

            mount.script["remember"] = [refused, ACCEPTED_FACT]
            self.run_cli(self.argv("remember"))
            self.assertEqual(self.bearers(mount, "remember")[:1], [f"Bearer {OLD_SECRET}"])
            self.assertEqual(
                self.under(mount, OTHER_RUN_SECRET),
                [],
                "a request went under the token another run stored",
            )
        with self.subTest(call="recall"):
            mount = self.start()
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            answered = mount.script["recall"]

            def refused(arguments):
                self.other_run_stores(mount)
                return fakes.refusal(EXPIRED_CODE, "The token has expired.")

            mount.script["recall"] = [refused, answered]
            code, _, err = self.run_cli(self.argv("recall"))
            self.assertEqual(
                self.bearers(mount, "recall"),
                [f"Bearer {OLD_SECRET}", f"Bearer {UNSCOPED_SECRET}"],
                err,
            )
            self.assertEqual(
                self.under(mount, OTHER_RUN_SECRET),
                [],
                "a request went under the token another run stored",
            )

    def test_a_branch_pending_resend_is_not_sent_once_a_record_comes_to_stand(self):
        """C-357, `send_remember`. The first send is answered `branch_pending`, and a record for the token appears.

        The loop reads the record before it sends again, so the fact goes once.
        """

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 60)

        def pending_then_a_record(arguments):
            self.plant_record(mount)
            return pending(0.2)

        mount.script["remember"] = [pending_then_a_record, ACCEPTED_FACT]
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(
            self.bearers(mount, "remember"),
            [f"Bearer {OLD_SECRET}"],
            "the resend went out under the token the record names",
        )
        self.assertEqual(code, cli.EXIT_API, err)


class UnreadStateTests(RecordTestCase):
    """C-357, statements 148, 151 and 155. A state file that does not read holds, and is never written over."""

    HOWS = ("no JSON", "no object", "past the size cap", "a directory")
    OTHER = "acme/other"

    def break_times(self, how: str) -> bytes | None:
        """`mint-times.json` made unreadable as `how` says, and its bytes, or None for a directory."""

        path = self.home / "mint-times.json"
        if path.is_dir():
            path.rmdir()
        path.unlink(missing_ok=True)
        if how == "a directory":
            path.mkdir()
            return None
        data = {
            "no JSON": b"{not json",
            "no object": b"[1, 2]",
            "past the size cap": b"{" + b" " * cli.STATE_FILE_MAX_BYTES + b"}",
        }[how]
        path.write_bytes(data)
        return data

    def test_a_record_that_reads_stands_while_mint_times_does_not_read(self):
        """C-357, statement 151. Each kind of unreadable `mint-times.json` leaves the record standing.

        Nothing goes under the old token. It has no usable time, so the arm
        replaces it and the call goes once under the new one.
        """

        for how in self.HOWS:
            for call in ("remember", "document"):
                with self.subTest(mint_times=how, call=call):
                    mount = self.start()
                    self.hold(mount, OLD_SECRET)
                    self.break_times(how)
                    self.plant_record(mount, minted=time.time() - 60)
                    self.plant_level()
                    mount.requests.clear()
                    code, _, err = self.run_cli(self.argv(call))

                    # No usable time makes the token old, so the arm replaces it and the
                    # call goes once, under the new token.

                    tool = "remember" if call == "remember" else "ingest"
                    self.assertEqual(self.under(mount, OLD_SECRET), [])
                    self.assertEqual(len(self.mints(mount)), 1, err)
                    self.assertEqual(set(self.bearers(mount, tool)), {f"Bearer {REPO_SECRET}"}, err)

    def test_another_repositorys_store_leaves_an_unreadable_mint_times_as_it_was(self):
        """C-357, statement 151. `record_mint_time` skips its write over a file that exists and does not read."""

        for how in self.HOWS:
            with self.subTest(mint_times=how):
                mount = self.start(bind=self.OTHER)
                before = self.break_times(how)
                mount.requests.clear()
                code, _, err = self.run_cli(["remember", "--repo", self.OTHER, self.FACT])
                self.assertEqual(len(self.mints(mount)), 1, err)
                self.assertEqual(
                    self.shim.entries().get(
                        ("semanticly", cli.keychain_account(self.OTHER, mount.url))
                    ),
                    REPO_SECRET,
                    "no token was stored",
                )
                path = self.home / "mint-times.json"
                if before is None:
                    self.assertTrue(path.is_dir())
                else:
                    self.assertEqual(path.read_bytes(), before)

    def test_another_repositorys_store_writes_a_missing_or_an_empty_mint_times(self):
        """C-357, statement 151. A missing file and a valid `{}` file are each written, with the account's time."""

        for how, data in (("a missing file", None), ("a valid empty object", b"{}")):
            with self.subTest(mint_times=how):
                mount = self.start(bind=self.OTHER)
                path = self.home / "mint-times.json"
                path.unlink(missing_ok=True)
                if data is not None:
                    path.write_bytes(data)
                self.run_cli(["remember", "--repo", self.OTHER, self.FACT])
                minted = json.loads(path.read_text(encoding="utf-8")).get("minted", {})
                self.assertIn(cli.keychain_account(self.OTHER, mount.url), minted)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a closed folder")
    def test_a_record_whose_modification_time_cannot_be_read_holds_every_token_a_new_one_too(self):
        """C-357, statement 148's bound. With the folder closed the file's time is unknown.

        A token stored just now is held, and the call prints the unread line in
        its `remember` form.
        """

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time())
        self.plant_record(mount)
        self.record_path(mount).parent.chmod(0)
        self.addCleanup(self.record_path(mount).parent.chmod, 0o700)
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the token")
        self.assertEqual(self.said(err), [S.REFUSED_UNREAD[1].format(repo=REPO)], err)


class SignedOutWithARecordTests(RecordTestCase):
    """C-354's subtest with the record standing, which Task 4.1's red commit holds."""

    def test_with_signed_out_open_and_a_record_standing_a_remember_sends_nothing_on_each_road(self):
        """C-354, C-352 row 3. A `remember` on each road sends nothing under the token and prints the held line and then `ac-cli-mint-signed-out`.

        No token is deleted, and no mint goes.
        """

        with self.subTest(road="the file road"):
            mount = self.held_road(age=7200)
            self.plant_signed_out(mount)
            mount.requests.clear()
            code, _, err = self.run_cli(self.argv("remember"))
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(mount.requests, [], "a request went out")
            self.assertEqual(self.said(err), lines(S.ROW_3), err)
            self.assertEqual(self.shim.deletes(), [])
            self.assertEqual(self.held(mount), OLD_SECRET)
        with self.subTest(road="the default road"):
            mount = self.under_default(held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_record(mount)
            self.plant_signed_out(mount)
            mount.requests.clear()
            code, _, err = self.run_cli(["remember", self.FACT])
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(self.under(mount, OLD_SECRET), [], "a request went under the token")
            self.assertEqual(self.mints(mount), [])
            self.assertEqual(self.bearers(mount, "remember"), [])
            self.assertEqual(self.said(err), lines(S.ROW_3_DEFAULT), err)
            self.assertEqual(self.shim.deletes(), [])
            self.assertEqual(self.held(mount), OLD_SECRET)


class LoginUnderARecordTests(LoginTestCase):
    """C-357. `login --repo` reads the record for a token it takes over, and its store deletes the record."""

    def account(self) -> str:
        return f"{self.host()}:{REPO}"

    def record_file(self) -> Path:
        name = hashlib.sha256(self.account().encode("utf-8")).hexdigest()[:32]
        return self.home / "refused" / f"{name}.json"

    def mount_for_login(self) -> fakes.FakeMount:
        mount = self.login_mount(self.authkit())
        self.sign_in(repo_token=False)
        self.marker().write_text(f"{REPO}\n", encoding="utf-8")
        return mount

    def repo_mints(self, mount: fakes.FakeMount) -> list[dict]:
        return [r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]]

    def test_login_with_a_repo_mints_over_a_token_another_run_stored_when_a_record_stands(self):
        """C-357, statement 152. The token another run stored is `before` for `mint_repo_token` when its record stands.

        `login` mints, and no request goes under the other run's token.
        """

        mount = self.mount_for_login()
        lock_freed_after_the_lookup(
            self,
            mount,
            lambda: other_run_stores(self.home, self.shim, self.account(), OTHER_RUN_SECRET),
        )
        code, _, err = self.run_tty(["login", "--repo", REPO], typed="2\n")
        self.assertEqual(code, 0, err)
        under_other = [
            r
            for r in mount.requests
            if r["headers"].get("authorization") == f"Bearer {OTHER_RUN_SECRET}"
        ]
        self.assertEqual(under_other, [], "a request went under the token another run stored")
        self.assertEqual(self.repo_mints(mount), [{"repo": REPO}])

    def test_login_with_a_repo_deletes_the_record_when_it_stores_a_token(self):
        """C-357, statement 118. A held token with a record standing is replaced, and the store deletes the file."""

        mount = self.mount_for_login()
        other_run_stores(self.home, self.shim, self.account(), OLD_SECRET)
        self.assertTrue(self.record_file().exists())
        code, _, err = self.run_tty(["login", "--repo", REPO], typed="2\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.repo_mints(mount), [{"repo": REPO}])
        self.assertFalse(self.record_file().exists(), "the store left the record")


class StartRunFailClosedTests(RecordTestCase):
    """C-357 and C-354, A42. A start run whose `{}` refusal cannot be recorded deletes the token it would keep."""

    PROVISION = "POST /v1/repos/acme/support/provision"
    REFUSED = fakes.http_answer(
        401, {"error": {"code": EXPIRED_CODE, "message": "The token has expired."}}
    )
    UNRECORDED = S.REFUSED_UNRECORDED[0].format(repo=REPO)

    def run_blocked(self, mount: fakes.FakeMount, name: str) -> tuple[dict, list[str]]:
        """A start run with `refused` a file, so its record cannot be written."""

        (self.home / "refused").write_text("", encoding="utf-8")
        line, err = self.start_run(name)
        return line, self.said(err)

    def test_inside_the_floor_the_start_run_deletes_the_token_and_says_it_could_not_record_the_refusal(
        self,
    ):
        """Status `unanswered`, `token_held` false, the unrecorded line alone, no floor line, and the token deleted."""

        mount = self.under_default({self.PROVISION: self.REFUSED}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        line, said = self.run_blocked(mount, "fc-floor")
        self.assertEqual(line["provision"]["status"], "unanswered")
        self.assertIs(line["token_held"], False)
        self.assertEqual(said, [self.UNRECORDED])
        self.assertIsNone(self.held(mount), "the token was kept")

    def test_under_an_open_signed_out_the_start_run_deletes_the_token_and_prints_the_unrecorded_line_alone(
        self,
    ):
        """The owner's answer of 2026-12-14. The run's one stderr line is `ac-cli-refused-unrecorded`, compared whole.

        The status is `signed_out`, so the session message carries the
        `signed_out` sentence. The token is deleted.
        """

        mount = self.under_default({self.PROVISION: self.REFUSED}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.plant_signed_out(mount)
        line, said = self.run_blocked(mount, "fc-signed-out")
        self.assertEqual(line["provision"]["status"], "signed_out")
        self.assertEqual(said, [self.UNRECORDED])
        self.assertIsNone(self.held(mount), "the token was kept")

    def test_a_second_expiry_after_the_arms_mint_deletes_the_new_token_too_and_sends_one_mint(self):
        """Status `unanswered`, the unrecorded line, the token deleted, and one mint sent."""

        mount = self.under_default({self.PROVISION: self.REFUSED}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        line, said = self.run_blocked(mount, "fc-second")
        self.assertEqual(line["provision"]["status"], "unanswered")
        self.assertEqual(said[-1:], [self.UNRECORDED])
        self.assertEqual(len(self.mints(mount)), 1)
        self.assertIsNone(self.held(mount), "the token was kept")

    def test_a_stop_another_run_wrote_after_the_start_run_read_its_token_ends_on_the_unrecorded_line_with_the_remedy(
        self,
    ):
        """Status `no_token`, the unrecorded line with the `login` remedy, and the token deleted.

        A stop at session start sends no `{}`, so the stop is written by the
        `{}` answer, as another run's would be between the read and the arm.
        """

        holder: dict = {}

        def refused(body):
            self.plant_stop(holder["mount"])
            return self.REFUSED

        holder["mount"] = mount = self.under_default({self.PROVISION: refused}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        line, said = self.run_blocked(mount, "fc-stop")
        self.assertEqual(line["provision"]["status"], "no_token")
        self.assertEqual(said[-1:], [f"{self.UNRECORDED} {REMEDY_REPO.format(repo=REPO)}"])
        self.assertIsNone(self.held(mount), "the token was kept")


class FailClosedAfterTheArmTests(RecordTestCase):
    """C-357, `privacy-auditor`'s review of Task 4.1 as built, and the owner's answers of 2026-12-15.

    A refusal met after the arm, at the resend or at a sweep's next
    transcript, fails closed as the first refusal does. The fail-closed delete
    removes only the token that was refused. A stand-in refusal never prints
    an empty line, and no file holds a token the run minted.
    """

    UNRECORDED = S.REFUSED_UNRECORDED[0].format(repo=REPO)

    def refuse_dir(self) -> None:
        """`~/.semanticly/refused` as a file, so no record can be written."""

        (self.home / "refused").write_text("", encoding="utf-8")

    def assert_no_file_holds_a_token(self) -> None:
        for secret in (OLD_SECRET, REPO_SECRET, OTHER_RUN_SECRET):
            self.assertEqual(self.files_hold(secret), [], "a file holds a token or a mark of one")

    def test_a_resend_refused_with_no_record_written_deletes_the_new_token(self):
        """Medium. A `remember` refused at the first send and at the resend, with `refused` unwritable.

        The new token is deleted. stderr opens with `ac-cli-remember-unsaved`
        and ends with `ac-cli-refused-unrecorded`, and the floor's line is absent.
        """

        self.refuse_dir()
        mount = self.start({"remember": [SCOPE_REFUSAL, SCOPE_REFUSAL]})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            code, _, err = self.run_cli(self.argv("remember"))
        said = self.said(err)
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(len(self.mints(mount)), 1, err)
        self.assertIsNone(self.held(mount), "the resend's token was kept")
        self.assertEqual(said[:1], [S.REMEMBER_UNSAVED[0].format(repo=REPO)], err)
        self.assertEqual(said[-1:], [self.UNRECORDED], err)
        self.assertNotIn("was kept", err)
        self.assert_no_file_holds_a_token()

    def test_a_sweeps_next_transcript_refused_with_no_record_written_deletes_the_token(self):
        """Medium. A sweep refused at its first transcript takes the arm, and is refused again at the next.

        With `refused` unwritable, the token the arm stored is deleted, the
        sweep ends there with nothing posted for the sessions after it, and the
        run ends with `ac-cli-refused-unrecorded`.
        """

        sweep = self.home / "sweep"
        sweep.mkdir()
        for name in ("sa", "sb", "sc"):
            (sweep / f"{name}.jsonl").write_text(
                json.dumps(
                    {
                        "uuid": f"{name}-1",
                        "type": "user",
                        "sessionId": "x",
                        "cwd": "/Users/someone",
                        "message": {"role": "user", "content": "one"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        posts = []
        accepted = fakes.tool_result(
            "Accepted.",
            {
                "id": "ib_1",
                "repo": REPO,
                "status": "queued",
                "accepted_through": "u1",
                "branch": "b",
                "note": "queued",
            },
        )

        def ingest(arguments):
            if "slice" not in arguments:
                return cursor_answer(None)
            posts.append(arguments["session_ref"])
            return accepted if len(posts) == 2 else SCOPE_REFUSAL

        mount = self.start({"ingest": ingest})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.refuse_dir()
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            code, _, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
        self.assertEqual(posts, ["sa", "sa", "sb"], err)
        self.assertEqual(len(self.mints(mount)), 1, err)
        self.assertIsNone(self.held(mount), "the arm's token was kept")
        self.assertEqual(self.said(err)[-1:], [self.UNRECORDED], err)
        self.assert_no_file_holds_a_token()

    def test_a_token_another_run_stored_is_not_deleted_when_the_record_cannot_be_written(self):
        """Low 1, the owner's answer of 2026-12-15. Another run stores its token while the call is refused.

        With `refused` unwritable, the fail-closed delete finds the keychain no
        longer holds the refused token and deletes nothing. The other run's
        token survives, no mint is sent, and neither `ac-cli-refused-unrecorded`
        nor any line saying a token was deleted prints.
        """

        holder: dict = {}

        def refused(arguments):
            self.shim.put("semanticly", self.account(holder["mount"]), OTHER_RUN_SECRET)
            return SCOPE_REFUSAL

        self.refuse_dir()
        holder["mount"] = mount = self.start({"remember": refused})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(self.held(mount), OTHER_RUN_SECRET, "the other run's token was deleted")
        self.assertEqual(self.mints(mount), [], err)
        self.assertNotIn(self.UNRECORDED, err)
        self.assertNotIn("deleted", err)
        self.assertEqual(self.shim.deletes(), [], "a delete was sent")

    def test_a_stop_written_after_the_arms_delete_ends_on_the_no_token_line_and_never_an_empty_one(
        self,
    ):
        """Low 2. The arm from a standing record deletes the token, and a stop stands by the time it would mint.

        The stand-in refusal never reaches stderr as an empty line. The run
        ends on "No token for `acme/support`." with statement 95's remedy,
        exits 1 and sends no mint.
        """

        mount = self.held_road(age=7200)
        real_delete = cli.keychain_delete

        def delete_then_stop(*args, **kwargs):
            deleted = real_delete(*args, **kwargs)
            self.plant_stop(mount)
            return deleted

        with unittest.mock.patch.object(cli, "keychain_delete", delete_then_stop):
            code, _, err = self.run_cli(self.argv("remember"))
        self.assertNotIn("", [line.strip() for line in err.splitlines()], repr(err))

        # The second fix round: under the stop no later run requests a token, so
        # the line carries statement 95's remedy, and the run exits 1 as the
        # record's other ends do.

        self.assertEqual(
            self.said(err)[-1:],
            [f"semanticly: No token for `{REPO}`. {REMEDY_REPO.format(repo=REPO)}"],
            err,
        )
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.mints(mount), [], err)


class SecondFixRoundTests(RecordTestCase):
    """C-357, the second fix round of Task 4.1 (the owner's answers of 2026-12-15).

    `privacy-auditor`'s findings 1 and 2 on `aed2049`, and `hook-reviewer`'s
    findings on `cc94e49`.
    """

    STEP = 0.08

    def slow_keychain(self, store: dict, deadlines: list, step: float | None = None):
        """A keychain tool that takes `step` seconds a call, STEP by default, and times out as `run_keychain_tool` does."""

        step = self.STEP if step is None else step

        def run(argv, stdin, deadline=None):
            deadlines.append(deadline)
            left = (
                cli.KEYCHAIN_TIMEOUT
                if deadline is None
                else min(cli.KEYCHAIN_TIMEOUT, deadline - time.monotonic())
            )
            if left < step:
                if deadline is not None:
                    raise cli.KeychainTimeout(cli.KEYCHAIN_SLOW)
                return None
            time.sleep(step)
            if "find-generic-password" in argv:
                return subprocess.CompletedProcess(
                    argv, 0 if store["v"] else 44, store["v"] or "", ""
                )
            store["v"] = None
            return subprocess.CompletedProcess(argv, 0, "", "")

        return run

    def hook_started(self) -> None:
        """The marker every hook wrapper exports, for the rest of the test."""

        patcher = unittest.mock.patch.dict(os.environ, {cli.HOOK_MARKER: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def person_started(self) -> None:
        patcher = unittest.mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(cli.HOOK_MARKER, None)

    def test_the_fail_closed_delete_takes_at_each_time_left_in_a_run_a_hook_started(self):
        """`privacy-auditor`'s finding 1. A slow keychain, at 0.05, 0.15 and 0.25 seconds left, in a run a hook started.

        The read, the delete and the read-back share one allowance that ends
        FAIL_CLOSED_ALLOWANCE past the later of the run's deadline and the
        delete's start. Each case deletes the token, and every keychain call
        has a bound.
        """

        self.hook_started()
        for left in (0.05, 0.15, 0.25):
            with self.subTest(time_left=left):
                store, deadlines = {"v": OLD_SECRET}, []
                started = time.monotonic()
                cfg = types.SimpleNamespace(
                    api_url="https://api.example", token=OLD_SECRET, deadline=started + left
                )
                with (
                    unittest.mock.patch.object(
                        cli, "run_keychain_tool", self.slow_keychain(store, deadlines)
                    ),
                    unittest.mock.patch.object(
                        cli, "keychain_backend", lambda: "/usr/bin/security"
                    ),
                ):
                    deleted = cli.fail_closed_delete(cfg, REPO)
                self.assertTrue(deleted, deadlines)
                self.assertIsNone(store["v"], "the refused token was kept")
                self.assertNotIn(None, deadlines, "a keychain call ran with no bound")
                bound = started + left + cli.FAIL_CLOSED_ALLOWANCE
                self.assertLessEqual(max(deadlines), bound + 0.05, deadlines)

    def test_a_run_a_hook_started_with_no_deadline_gives_up_within_the_allowance(self):
        """The owner's answer of 2026-12-15. A hook-started run with no deadline, and a keychain of 1.5 seconds a call.

        The run does not hang: it gives up on the delete within about
        FAIL_CLOSED_ALLOWANCE, and the token stays, as the double fault of §14.3.
        """

        self.hook_started()
        store, deadlines = {"v": OLD_SECRET}, []
        cfg = types.SimpleNamespace(api_url="https://api.example", token=OLD_SECRET, deadline=None)
        started = time.monotonic()
        with (
            unittest.mock.patch.object(
                cli, "run_keychain_tool", self.slow_keychain(store, deadlines, step=1.5)
            ),
            unittest.mock.patch.object(cli, "keychain_backend", lambda: "/usr/bin/security"),
        ):
            deleted = cli.fail_closed_delete(cfg, REPO)
        self.assertLess(time.monotonic() - started, cli.FAIL_CLOSED_ALLOWANCE + 0.3)
        self.assertFalse(deleted)
        self.assertEqual(store["v"], OLD_SECRET)
        self.assertNotIn(None, deadlines, "a keychain call ran with no bound")

    def test_a_run_the_person_started_deletes_through_a_keychain_that_takes_seconds(self):
        """The owner's answers of 2026-12-15. A run the person started has FAIL_CLOSED_PERSON_CAP, not the allowance.

        A person may be at a macOS keychain prompt, so each of the three calls
        takes 1.5 seconds, past FAIL_CLOSED_ALLOWANCE, and the token is still
        deleted, with no deadline and with one that has passed. Each call runs
        under the cap from the step's start, whatever the run's deadline (item 4
        of the third fix round, which replaced KEYCHAIN_TIMEOUT alone).
        """

        self.person_started()
        for name, deadline in (("no deadline", None), ("a deadline that has passed", 0.0)):
            with self.subTest(run=name):
                store, deadlines = {"v": OLD_SECRET}, []
                cfg = types.SimpleNamespace(
                    api_url="https://api.example",
                    token=OLD_SECRET,
                    deadline=None if deadline is None else time.monotonic(),
                )
                started = time.monotonic()
                with (
                    unittest.mock.patch.object(
                        cli, "run_keychain_tool", self.slow_keychain(store, deadlines, step=1.5)
                    ),
                    unittest.mock.patch.object(
                        cli, "keychain_backend", lambda: "/usr/bin/security"
                    ),
                ):
                    deleted = cli.fail_closed_delete(cfg, REPO)
                self.assertTrue(deleted, deadlines)
                self.assertIsNone(store["v"], "the refused token was kept")
                self.assertNotIn(None, deadlines, "a keychain call ran with no bound")
                self.assertLessEqual(max(deadlines), started + cli.FAIL_CLOSED_PERSON_CAP + 0.05)

    def test_a_no_token_arm_under_a_stop_carries_the_remedy_and_exits_1(self):
        """`privacy-auditor`'s finding 2, `no_token_arm`. A run from the record finds no token and a stop stands at the mint.

        The line is "No token for `<repo>`." with statement 95's remedy, and the run exits 1.
        """

        mount = self.start()
        self.stamp(mount, time.time() - 7200)
        self.plant_stop(mount)
        cfg = cli.load_config()
        with (
            unittest.mock.patch.object(cli, "mint_allowed", lambda *args: True),
            self.assertRaises(cli.CliError) as raised,
        ):
            cli.no_token_arm(cfg, REPO, cli.DEFAULT_SURFACE, remember=False, recall=False)
        message = getattr(raised.exception, "lines", None) or [str(raised.exception)]
        self.assertEqual(
            [line.removeprefix("semanticly: ") for line in "\n".join(message).splitlines()],
            [f"No token for `{REPO}`. {REMEDY_REPO.format(repo=REPO)}"],
        )
        self.assertEqual(raised.exception.exit_code, cli.EXIT_API)

    def test_a_late_refusal_of_a_replaced_token_writes_no_record_for_the_new_one(self):
        """`hook-reviewer`'s Medium. Another run replaces the token while this run's call is in flight.

        The call's `token_expired` answer comes back after the other run has
        stored its token and mint time. No record is written for the new token,
        and the next call goes under it.
        """

        holder: dict = {}

        def refused(arguments):
            account = self.account(holder["mount"])
            self.shim.put("semanticly", account, OTHER_RUN_SECRET)
            self.stamp(holder["mount"], time.time())
            return fakes.refusal(EXPIRED_CODE, "The token has expired.")

        holder["mount"] = mount = self.start({"remember": [refused, ACCEPTED_FACT]})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.run_cli(self.argv("remember"))
        self.assertIsNone(self.record(mount), "a record was written for the other run's token")
        self.assertEqual(self.held(mount), OTHER_RUN_SECRET)
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(self.bearers(mount, "remember"), [f"Bearer {OTHER_RUN_SECRET}"], err)

    def test_a_deeply_nested_state_file_reads_as_one_that_does_not_read(self):
        """`hook-reviewer`'s Info. A record, and a `mint-times.json`, of nested brackets under the size cap.

        Neither escapes as a traceback. The record counts as one that does not
        read, so it holds the call and prints `ac-cli-refused-unread` (statement
        148). With `mint-times.json` so, the record stands (statement 151).
        """

        nested = b"[" * 200_000
        self.assertLess(len(nested), cli.STATE_FILE_MAX_BYTES)
        with self.subTest(file="the record"):
            mount = self.held_road()
            self.record_path(mount).write_bytes(nested)
            self.plant_level()
            mount.requests.clear()
            code, _, err = self.run_cli(self.argv("remember"))
            self.assertNotIn("Traceback", err)
            self.assertNotIn("RecursionError", err)
            self.assertEqual(code, cli.EXIT_API, err)
            self.assertEqual(self.under(mount, OLD_SECRET), [])
            self.assertIn(S.REFUSED_UNREAD[1].format(repo=REPO), self.said(err))
        with self.subTest(file="mint-times.json"):
            mount = self.start()
            self.hold(mount, OLD_SECRET)
            self.plant_record(mount, minted=time.time() - 60)
            (self.home / "mint-times.json").write_bytes(nested)
            self.plant_level()
            mount.requests.clear()
            code, _, err = self.run_cli(self.argv("document"))
            self.assertNotIn("Traceback", err)
            self.assertNotIn("RecursionError", err)
            self.assertEqual(self.under(mount, OLD_SECRET), [])


class LateRefusalRecordTests(RecordTestCase):
    """C-357, `privacy-auditor`'s audit of the second fix round at `e94948b`.

    A late refusal skips its record only where the keychain reads another
    token and the account has a usable time, which is that token's. A keychain
    that reads no entry while the refused token stays, and a `mint-times.json`
    that holds no time for the account, both keep the record. The keychain
    read ahead of the record is bounded, and the fail-closed allowance fits
    inside each hook's limit.
    """

    READ_GONE = 44 if sys.platform == "darwin" else 1

    def test_a_keychain_that_reads_no_entry_while_the_token_stays_keeps_the_record(self):
        """M1. A locked or denied keychain answers "no entry" from the refusal on, while the refused token stays.

        The record is written, and once the keychain reads again the next call
        sends nothing under the refused token.
        """

        holder: dict = {}

        def refused(arguments):
            self.shim.answer_read(self.account(holder["mount"]), self.READ_GONE, "")
            return fakes.refusal(EXPIRED_CODE, "The token has expired.")

        self.addCleanup(self.shim.answer_read, None)
        holder["mount"] = mount = self.start({"remember": [refused, ACCEPTED_FACT]})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.run_cli(self.argv("remember"))
        self.shim.answer_read(None)
        self.assertIsNotNone(self.record(mount), "no record was written for the refused token")
        self.assertEqual(self.held(mount), OLD_SECRET)
        mount.requests.clear()
        self.run_cli(self.argv("remember"))
        self.assertEqual(self.under(mount, OLD_SECRET), [], "a call went under the refused token")

    def test_a_late_refusal_with_no_time_for_the_account_keeps_the_record_for_an_untimed_token(
        self,
    ):
        """L1, row 19's rule (statement 155) where `mint-times.json` holds only another account.

        Another run stores a token with no time while the call is in flight.
        The record names `minted` null and stands for that token, so the next
        call sends nothing under it, and goes under the token the arm mints.
        """

        holder: dict = {}

        def refused(arguments):
            self.shim.put("semanticly", self.account(holder["mount"]), OTHER_RUN_SECRET)
            return fakes.refusal(EXPIRED_CODE, "The token has expired.")

        holder["mount"] = mount = self.start({"remember": [refused, ACCEPTED_FACT, ACCEPTED_FACT]})
        self.hold(mount, OLD_SECRET)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {"elsewhere.example:acme/other": time.time()}}), encoding="utf-8"
        )
        self.run_cli(self.argv("remember"))
        record = self.record(mount)
        self.assertIsNotNone(record, "no record was written")
        self.assertIsNone(record["minted"])
        mount.requests.clear()
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(self.under(mount, OTHER_RUN_SECRET), [], err)
        self.assertEqual(self.bearers(mount, "remember"), [f"Bearer {REPO_SECRET}"], err)

    def test_the_keychain_read_ahead_of_the_record_follows_who_started_the_run(self):
        """L2, with the owner's answers of 2026-12-15. In a hook-started run the record's keychain read is bounded.

        By the run's deadline where it has one, and by FAIL_CLOSED_ALLOWANCE
        where it has none. In a run the person started it opens the step's
        bound, FAIL_CLOSED_PERSON_CAP, whatever the run's deadline (item 4 of
        the third fix round, which replaced the keychain's own limit).
        """

        mount = self.start()
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        cfg = cli.load_config()
        cfg.token = OLD_SECRET
        cfg.deadline = None
        cli.note_repo_token(OLD_SECRET)
        self.addCleanup(cli.REPO_TOKENS.discard, OLD_SECRET)
        refusal = cli.ApiError(
            401, {"error": {"code": EXPIRED_CODE, "message": "expired"}}, OLD_SECRET
        )
        seen, real_get = [], cli.keychain_get

        def get(*args, **kwargs):
            seen.append(kwargs.get("deadline"))
            return real_get(*args, **kwargs)

        with unittest.mock.patch.object(cli, "keychain_get", get):
            with unittest.mock.patch.dict(os.environ, {cli.HOOK_MARKER: "1"}):
                with self.subTest(run="a hook's, with no deadline"):
                    cfg.deadline = None
                    started = time.monotonic()
                    cli.write_refusal_record(cfg, REPO, refusal)
                    self.assertEqual(len(seen), 1)
                    self.assertIsNotNone(seen[0], "the read ran with no bound")
                    self.assertLessEqual(seen[0], started + cli.FAIL_CLOSED_ALLOWANCE + 0.05)
                with self.subTest(run="a hook's, with a deadline"):
                    seen.clear()
                    cfg.deadline = time.monotonic() + 5
                    cli.write_refusal_record(cfg, REPO, refusal)
                    self.assertEqual(
                        seen, [cfg.deadline], "the read was not bounded by the run's deadline"
                    )
            os.environ.pop(cli.HOOK_MARKER, None)
            for name, deadline in (("no deadline", None), ("a deadline", 5.0)):
                with self.subTest(run=f"the person's, with {name}"):
                    seen.clear()
                    cfg.deadline = None if deadline is None else time.monotonic() + deadline
                    started = time.monotonic()
                    cli.write_refusal_record(cfg, REPO, refusal)
                    self.assertEqual(len(seen), 1)
                    self.assertIsNotNone(seen[0], "the read ran with no bound")
                    self.assertLessEqual(seen[0], started + cli.FAIL_CLOSED_PERSON_CAP + 0.05)
                    self.assertGreaterEqual(
                        seen[0],
                        started + cli.FAIL_CLOSED_PERSON_CAP - 1,
                        "the read took the run's deadline, not the cap",
                    )

    def test_the_allowance_fits_inside_each_hooks_limit(self):
        """L3. The prompt hook's timeout and the session-start helper's kill each exceed the deadline plus the allowance."""

        hooks = json.loads(
            (
                Path(__file__).resolve().parents[2]
                / "plugins"
                / "semanticly"
                / "hooks"
                / "hooks.json"
            ).read_text(encoding="utf-8")
        )
        [prompt] = [h for m in hooks["hooks"]["UserPromptSubmit"] for h in m["hooks"]]
        self.assertLess(cli.RECALL_DEADLINE + cli.FAIL_CLOSED_ALLOWANCE, prompt["timeout"])
        self.assertLess(cli.FAIL_CLOSED_ALLOWANCE, cli.START_DEADLINE_MARGIN)

    def test_every_hook_wrapper_exports_the_marker_before_it_runs_python(self):
        """The CLI knows a hook started it by the marker each wrapper exports, ahead of finding Python."""

        hooks = Path(__file__).resolve().parents[2] / "plugins" / "semanticly" / "hooks"
        line = f"export {cli.HOOK_MARKER}=1"
        for name in ("session-start.sh", "sweep.sh", "prompt-recall.sh", "ingest.sh", "memory.sh"):
            with self.subTest(hook=name):
                text = (hooks / name).read_text(encoding="utf-8")
                self.assertIn(line, text.splitlines())
                self.assertLess(text.index(line), text.index("find-python.sh"))


class ThirdFixRoundTests(RecordTestCase):
    """C-357, the third fix round of Task 4.1 (the owner's answers of 2026-12-15).

    `privacy-auditor`'s Lows 1 and 2 on `769a13f`. A delete counts as taken
    only when a strict read-back finds no entry, and a record's keychain read
    cut off at the run's deadline writes the record.
    """

    hook_started = SecondFixRoundTests.hook_started
    person_started = SecondFixRoundTests.person_started

    def test_a_read_back_that_does_not_read_is_a_delete_that_did_not_take(self):
        """Low 1. In a run the person started, the delete's read-back times out, or a locked keychain fails it.

        The token is still in the keychain, so the delete has not taken: the
        fail-closed delete answers False, and nothing says the token was
        deleted.
        """

        self.person_started()
        locked = subprocess.CompletedProcess([], 1, "", "User interaction is not allowed.")
        for name, read_back in (
            ("a read-back that timed out", None),
            ("a read-back a locked keychain failed", locked),
        ):
            with self.subTest(read_back=name):
                finds = []

                def run(argv, stdin, deadline=None):
                    if "find-generic-password" in argv:
                        finds.append(argv)
                        if len(finds) == 1:
                            return subprocess.CompletedProcess(argv, 0, OLD_SECRET, "")
                        return read_back
                    return subprocess.CompletedProcess(argv, 0, "", "")

                cfg = types.SimpleNamespace(
                    api_url="https://api.example", token=OLD_SECRET, deadline=None
                )
                with (
                    unittest.mock.patch.object(cli, "run_keychain_tool", run),
                    unittest.mock.patch.object(
                        cli, "keychain_backend", lambda: "/usr/bin/security"
                    ),
                ):
                    deleted = cli.fail_closed_delete(cfg, REPO)
                self.assertEqual(len(finds), 2, "the delete was not read back")
                self.assertFalse(deleted, "a read-back that did not read counted as a delete")

    def test_a_record_read_cut_off_at_the_deadline_writes_the_record(self):
        """Low 2. In a run a hook started, the keychain read ahead of the record is cut off.

        The keychain holds another run's token and the account has a usable
        time, so a read that answered would skip the record. A read cut off at
        the run's deadline, or not started because the deadline has passed,
        cannot say which token is held, so the record is written.
        """

        self.hook_started()
        cli.note_repo_token(OLD_SECRET)
        self.addCleanup(cli.REPO_TOKENS.discard, OLD_SECRET)
        refusal = cli.ApiError(
            401, {"error": {"code": EXPIRED_CODE, "message": "expired"}}, OLD_SECRET
        )

        def cut_off(*args, **kwargs):
            raise cli.KeychainTimeout(cli.KEYCHAIN_SLOW)

        for name, left, get in (
            ("a read cut off", 5.0, cut_off),
            ("a deadline that has passed", -1.0, None),
        ):
            with self.subTest(read=name):
                mount = self.start()
                self.hold(mount, OTHER_RUN_SECRET)
                self.stamp(mount, time.time() - 60)
                cfg = cli.load_config()
                cfg.token = OLD_SECRET
                cfg.deadline = time.monotonic() + left
                patch = (
                    unittest.mock.patch.object(cli, "keychain_get", get)
                    if get
                    else contextlib.nullcontext()
                )
                with patch:
                    self.assertTrue(cli.write_refusal_record(cfg, REPO, refusal))
                record = self.record(mount)
                self.assertIsNotNone(record, "a read cut off skipped the record")
                self.assertEqual(record["code"], EXPIRED_CODE)


class KeychainCapTests(RecordTestCase):
    """C-357, Task 4.1's third fix round, item 4 (the owner's answers of 2026-12-15 on `hook-reviewer`'s Low at `769a13f`).

    In a run the person started, the fail-closed step's keychain calls share
    FAIL_CLOSED_PERSON_CAP. Where it is reached, the run prints
    `ac-cli-refused-keychain-slow`, with REMEDY_REPO after it only where that
    remedy repairs the case. A run a hook started prints nothing new.
    """

    SLOW = S.REFUSED_KEYCHAIN_SLOW[0].format(repo=REPO)
    CAP = 1.0
    TOOL_LIMIT = 2.0

    hook_started = SecondFixRoundTests.hook_started
    person_started = SecondFixRoundTests.person_started
    refuse_dir = FailClosedAfterTheArmTests.refuse_dir

    def hang_in_the_step(self, locked: bool = False) -> None:
        """Every keychain call inside the record's write or the fail-closed delete hangs, as a keychain that never answers.

        A call waits out its bound as `run_keychain_tool` does. The cap and
        the tool's own limit are lowered for the test. With `locked`, each
        such call answers at once as a locked keychain does instead: it exits
        1 and the entry stays.
        """

        inside = [0]
        real_tool, real_write, real_delete = (
            cli.run_keychain_tool,
            cli.write_refusal_record,
            cli.fail_closed_delete,
        )

        def tool(argv, stdin, deadline=None):
            if not inside[0]:
                return real_tool(argv, stdin, deadline)
            if locked:
                return subprocess.CompletedProcess(argv, 1, "", "User interaction is not allowed.")
            left = (
                cli.KEYCHAIN_TIMEOUT
                if deadline is None
                else min(cli.KEYCHAIN_TIMEOUT, deadline - time.monotonic())
            )
            if left <= 0:
                raise cli.KeychainTimeout(cli.KEYCHAIN_SLOW)
            time.sleep(left)
            if deadline is not None:
                raise cli.KeychainTimeout(cli.KEYCHAIN_SLOW)
            return None

        def within(real):
            def run(*args, **kwargs):
                inside[0] += 1
                try:
                    return real(*args, **kwargs)
                finally:
                    inside[0] -= 1

            return run

        for name, value in (
            ("run_keychain_tool", tool),
            ("write_refusal_record", within(real_write)),
            ("fail_closed_delete", within(real_delete)),
            ("KEYCHAIN_TIMEOUT", self.TOOL_LIMIT),
        ):
            patcher = unittest.mock.patch.object(cli, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = unittest.mock.patch.object(cli, "FAIL_CLOSED_PERSON_CAP", self.CAP, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def no_arm(self, stamped: bool):
        (self.project / ".semanticly").unlink(missing_ok=True)
        mount = self.start(
            {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")},
            resolved=self.OTHER_DEFAULT,
            bind=None,
        )
        self.announce(mount, repo="acme/docs")
        self.hold(mount, OLD_SECRET)
        if stamped:
            self.stamp(mount, time.time() - 7200)
        return mount

    def test_the_cap_reached_on_a_road_with_no_arm_prints_the_line_and_the_remedy_that_repairs(
        self,
    ):
        """A road with no arm, a record that cannot be written and a keychain that never answers, in a run the person started.

        The run ends within the cap, prints `ac-cli-refused-keychain-slow`
        last, and adds REMEDY_REPO only where a mint time makes that the
        remedy. The plain `semanticly login` would not replace the token here,
        so with no mint time no remedy follows.
        """

        self.person_started()
        self.refuse_dir()
        self.hang_in_the_step()
        for stamped, last in (
            (True, f"{self.SLOW} {REMEDY_REPO.format(repo=REPO)}"),
            (False, self.SLOW),
        ):
            with self.subTest(mint_time=stamped):
                mount = self.no_arm(stamped)
                started = time.monotonic()
                with expiry_codes(EXPIRED_CODE):
                    code, _, err = self.run_cli(self.argv("remember"))
                self.assertLess(time.monotonic() - started, self.CAP + 3.0, err)
                said = self.said(err)
                self.assertEqual(said[-1], last, err)
                self.assertEqual(sum(self.SLOW in line for line in said), 1, err)
                self.assertNotIn(S.REFUSED_UNRECORDED[0].format(repo=REPO), said)
                self.assertNotEqual(code, 0, err)

    def test_the_cap_reached_at_the_resend_prints_the_line_with_no_remedy(self):
        """A `remember` refused at the first send and at the resend, with `refused` unwritable and a keychain that never answers in the step.

        The resend went under a token this run minted, so no remedy follows
        (statement 94). The line is the run's last.
        """

        self.person_started()
        self.refuse_dir()
        self.hang_in_the_step()
        mount = self.start({"remember": [SCOPE_REFUSAL, SCOPE_REFUSAL]})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        with expiry_codes(EXPIRED_CODE, "missing_scope"):
            code, _, err = self.run_cli(self.argv("remember"))
        said = self.said(err)
        self.assertEqual(said[:1], [S.REMEMBER_UNSAVED[0].format(repo=REPO)], err)
        self.assertEqual(said[-1:], [self.SLOW], err)
        self.assertEqual(code, cli.EXIT_API, err)

    def test_a_run_a_hook_started_prints_nothing_new(self):
        """The same road with no arm, started by a hook. The allowance ends the step and no new line prints."""

        self.hook_started()
        self.refuse_dir()
        self.hang_in_the_step()
        self.no_arm(True)
        with expiry_codes(EXPIRED_CODE):
            code, _, err = self.run_cli(self.argv("remember"))
        self.assertNotIn(self.SLOW, err)
        self.assertNotIn("may still be in the keychain", err)

    def test_one_answered_prompt_fits_inside_the_cap(self):
        """The first call waits most of the cap, as a prompt the person answers, and the delete still takes.

        Every call is bounded by the cap from the step's start.
        """

        self.person_started()
        store, deadlines, calls = {"v": OLD_SECRET}, [], []

        def run(argv, stdin, deadline=None):
            deadlines.append(deadline)
            calls.append(argv)
            time.sleep(0.55 if len(calls) == 1 else 0.02)
            if "find-generic-password" in argv:
                return subprocess.CompletedProcess(
                    argv, 0 if store["v"] else 44, store["v"] or "", ""
                )
            store["v"] = None
            return subprocess.CompletedProcess(argv, 0, "", "")

        cfg = types.SimpleNamespace(api_url="https://api.example", token=OLD_SECRET, deadline=None)
        started = time.monotonic()
        with (
            unittest.mock.patch.object(cli, "run_keychain_tool", run),
            unittest.mock.patch.object(cli, "keychain_backend", lambda: "/usr/bin/security"),
            unittest.mock.patch.object(cli, "FAIL_CLOSED_PERSON_CAP", 0.9, create=True),
        ):
            deleted = cli.fail_closed_delete(cfg, REPO)
        self.assertTrue(deleted, deadlines)
        self.assertIsNone(store["v"])
        self.assertNotIn(None, deadlines, "a keychain call ran with no bound")
        self.assertLessEqual(max(deadlines), started + 0.9 + 0.05)
        self.assertFalse(getattr(cfg, "fail_closed_slow", False))

    def test_the_cap_leaves_room_for_one_prompt_and_ends_a_recall_under_the_bash_tools_limit(self):
        """The real numbers. A prompt answered at the keychain tool's limit leaves 10 seconds or more, and a `recall` ends well under 120."""

        self.assertGreaterEqual(cli.FAIL_CLOSED_PERSON_CAP - cli.KEYCHAIN_TIMEOUT, 10)
        self.assertLess(cli.RECALL_DEADLINE + cli.FAIL_CLOSED_PERSON_CAP + 10, 120)


class FourthFixRoundTests(RecordTestCase):
    """C-357, Task 4.1's fourth fix round (the owner's answers of 2026-12-15 on the reviews of `613454b`).

    `privacy-auditor`'s L1, Info 1 and Info 3. The keychain line ends a start
    run the person started, which reports `unanswered`. The arm's own deletes
    read back strictly. A locked keychain prints nothing new, and the gate's
    line follows the keychain line where the floor's does not.
    """

    SLOW = KeychainCapTests.SLOW
    CAP = KeychainCapTests.CAP
    TOOL_LIMIT = KeychainCapTests.TOOL_LIMIT
    PROVISION = StartRunFailClosedTests.PROVISION
    REFUSED = StartRunFailClosedTests.REFUSED
    DELETED = "deleted from the keychain"

    hook_started = SecondFixRoundTests.hook_started
    person_started = SecondFixRoundTests.person_started
    refuse_dir = FailClosedAfterTheArmTests.refuse_dir
    hang_in_the_step = KeychainCapTests.hang_in_the_step
    no_arm = KeychainCapTests.no_arm

    def test_the_keychain_line_ends_a_start_run_the_person_started(self):
        """L1. A hand-run start run whose record cannot be written and whose keychain does not answer in the step.

        The keychain line is the run's one line, with the `--repo` remedy
        where a stop leaves no run to replace the token, and the run reports
        `unanswered`, whatever status the delete would have reported.
        """

        self.person_started()
        self.hang_in_the_step()
        with self.subTest(gate="an open signed_out"):
            mount = self.under_default({self.PROVISION: self.REFUSED}, held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_signed_out(mount)
            self.refuse_dir()
            line, err = self.start_run("slow-signed-out")
            self.assertEqual(line["provision"]["status"], "unanswered", err)
            self.assertEqual(self.said(err), [self.SLOW])
        with self.subTest(gate="a stop another run wrote"):
            holder: dict = {}

            def refused(body):
                self.plant_stop(holder["mount"])
                return self.REFUSED

            holder["mount"] = mount = self.under_default({self.PROVISION: refused}, held=OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.refuse_dir()
            line, err = self.start_run("slow-stop")
            self.assertEqual(line["provision"]["status"], "unanswered", err)
            self.assertEqual(self.said(err), [f"{self.SLOW} {REMEDY_REPO.format(repo=REPO)}"])

    def fail_read_back(self) -> None:
        """Every delete exits 0 and keeps the entry, and every keychain read after a delete fails as a locked keychain's does."""

        self.shim.answer_delete(0, keep=True)
        real_tool, deleted = cli.run_keychain_tool, [False]

        def tool(argv, stdin, deadline=None):
            if deleted[0] and ("find-generic-password" in argv or "lookup" in argv):
                return subprocess.CompletedProcess(argv, 1, "", "User interaction is not allowed.")
            done = real_tool(argv, stdin, deadline)
            if "delete-generic-password" in argv or "clear" in argv:
                deleted[0] = True
            return done

        patcher = unittest.mock.patch.object(cli, "run_keychain_tool", tool)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_arms_delete_whose_read_back_fails_does_not_say_the_token_was_deleted(self):
        """Info 1, `renewed_start_token`. The default road's arm in the start run, with a read-back a locked keychain fails.

        The token is still in the keychain, so no line says it was deleted,
        and no new token is requested.
        """

        mount = self.under_default({self.PROVISION: self.REFUSED}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        self.fail_read_back()
        line, err = self.start_run("read-back-start")
        self.assertNotIn(self.DELETED, err)
        self.assertEqual(self.mints(mount), [], err)
        self.assertEqual(self.shim.entries().get(("semanticly", self.account(mount))), OLD_SECRET)

    def test_a_remembers_arm_whose_read_back_fails_does_not_say_the_token_was_deleted(self):
        """Info 1, `renewed_after_expiry`. The default road's arm in a `remember`, with a read-back a locked keychain fails."""

        mount = self.under_default(
            {"remember": fakes.refusal(EXPIRED_CODE, "The token has expired.")}, held=OLD_SECRET
        )
        self.stamp(mount, time.time() - 7200)
        self.fail_read_back()
        with expiry_codes(EXPIRED_CODE):
            code, _, err = self.run_cli(["remember", "A fact."])
        self.assertNotIn(self.DELETED, err)
        self.assertNotEqual(code, 0, err)
        self.assertEqual(self.mints(mount), [], err)

    def test_a_locked_keychain_in_the_step_prints_nothing_new(self):
        """Info 3. In a run the person started, the step's keychain answers as a locked one does, at once.

        That is no timeout, so neither the keychain line nor the unrecorded
        line prints, and the token stays, as the double fault of §14.3.
        """

        self.person_started()
        self.refuse_dir()
        self.hang_in_the_step(locked=True)
        mount = self.no_arm(True)
        with expiry_codes(EXPIRED_CODE):
            code, _, err = self.run_cli(self.argv("remember"))
        self.assertNotIn(self.SLOW, err)
        self.assertNotIn(S.REFUSED_UNRECORDED[0].format(repo=REPO), err)
        self.assertEqual(self.held(mount), OLD_SECRET)

    def test_the_gate_line_follows_the_keychain_line_and_the_floor_line_does_not(self):
        """Info 3. `end_arm` under an open `signed_out`, and inside the floor, in a run the person started.

        The signed-out line follows the keychain line. Inside the floor the
        keychain line is the last, with no floor line after it.
        """

        self.person_started()
        self.refuse_dir()
        self.hang_in_the_step()
        refusal = fakes.refusal(EXPIRED_CODE, "The token has expired.")
        with self.subTest(gate="an open signed_out"):
            mount = self.start({"remember": refusal})
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 7200)
            self.plant_signed_out(mount)
            with expiry_codes(EXPIRED_CODE):
                code, _, err = self.run_cli(self.argv("remember"))
            said = self.said(err)
            self.assertEqual(said[-2:], [self.SLOW, cli.MINT_SIGNED_OUT.format(repo=REPO)], err)
        with self.subTest(gate="inside the floor"):
            mount = self.start({"remember": refusal})
            self.hold(mount, OLD_SECRET)
            self.stamp(mount, time.time() - 60)
            with expiry_codes(EXPIRED_CODE):
                code, _, err = self.run_cli(self.argv("remember"))
            said = self.said(err)
            self.assertEqual(said[-1], self.SLOW, err)
            self.assertNotIn("which is abnormal", err)


# --- Task 7's fix round: a `missing_scope` at a REST call site writes the record ----------

SCOPE_403 = fakes.http_answer(
    403, {"error": {"code": "missing_scope", "message": "This token lacks the `write` scope."}}
)
# Task 7.1, part 2. The refusal as the server words it, with the tokens page it names.
SCOPE_403_LINKED = fakes.http_answer(
    403, {"error": {"code": "missing_scope", "message": SCOPE_SENTENCE}}
)
SCOPE_TOOL_LINKED = fakes.refusal("missing_scope", SCOPE_SENTENCE)
READER_SECRET = "slt_repo_reader_00112233445566778899aabbccdd"


class AfterAScopeRefusal:
    """What a refusal leaves, and the two calls that must then send nothing under the token."""

    def refusal_file(self, mount: fakes.FakeMount, repo: str = REPO) -> Path:
        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{repo}"
        return (
            Path(os.environ["SEMANTICLY_HOME"])
            / "refused"
            / f"{hashlib.sha256(account.encode('utf-8')).hexdigest()[:32]}.json"
        )

    def stored_record(self, mount: fakes.FakeMount, repo: str = REPO) -> dict | None:
        try:
            return json.loads(self.refusal_file(mount, repo).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def assert_recorded(self, mount: fakes.FakeMount, repo: str = REPO) -> None:
        record = self.stored_record(mount, repo)
        self.assertIsNotNone(record, "the refusal left no record")
        self.assertEqual((record["code"], record["carried"]), ("missing_scope", True))

    def assert_nothing_goes_under(self, mount: fakes.FakeMount, secret: str) -> None:
        """The next memory upload and the next `remember` send no request carrying `secret`."""

        memory = Path(os.environ["SEMANTICLY_HOME"]) / "projects" / "-Users-someone-app" / "memory"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "release.md").write_text(IngestMemoryTests.PROJECT_ENTRY, encoding="utf-8")
        level = Path(os.environ["SEMANTICLY_HOME"]) / "checkpoints" / f"{SESSION}.injected.json"
        level.parent.mkdir(parents=True, exist_ok=True)
        level.write_text(
            json.dumps({"repo": REPO, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )
        calls = {
            "a memory upload": [
                "ingest",
                "--repo",
                REPO,
                "--session-id",
                SESSION,
                "--memory-dir",
                str(memory),
            ],
            "a remember": ["remember", "--repo", REPO, "Refunds take 30 days."],
        }
        for name, argv in calls.items():
            with self.subTest(next=name):
                mount.requests.clear()
                self.run_cli(argv)
                under = [
                    r
                    for r in mount.requests
                    if r["headers"].get("authorization") == f"Bearer {secret}"
                ]
                self.assertEqual(under, [], f"{name} went under the refused token")


class InitScopeRefusalTests(InitTestCase, AfterAScopeRefusal):
    """Task 7's fix round, M1. A `missing_scope` at one of `init`'s REST calls writes the record."""

    def account_name(self) -> str:
        return f"{os.environ['SEMANTICLY_API_URL'].removeprefix('http://')}:{REPO}"

    def hold_old(self, age: float) -> None:
        """The keychain holds the old token, minted `age` seconds ago."""

        cli.keychain_set(REPO, OLD_SECRET)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account_name(): time.time() - age}}), encoding="utf-8"
        )

    def no_floor_line(self, err: str, low: int = 0, high: int = 70) -> None:
        self.assertEqual(
            [line for line in self.said(err) if line in floor_refused_lines(REPO, low, high)],
            [],
            err,
        )

    def test_a_branch_list_refused_missing_scope_inside_the_floor_is_sent_again_under_one_new_token(
        self,
    ):
        """A52, site (a), `init_interactive`'s list, the token minted a minute ago.

        The record is on disk before the mint, one token is requested, and the list goes again
        under it. No line of the run is the floor's.
        """

        mount, on_disk = self.outside_the_floor_run(
            {
                f"GET {BRANCHES_PATH}": [
                    SCOPE_403,
                    fakes.http_answer(200, {"branches": branch_rows(datetime.now(timezone.utc))}),
                ]
            },
            age=60,
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, BRANCHES_PATH)
        self.no_floor_line(err)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{REPO}\n")

    def test_a_branch_list_refused_missing_scope_whose_new_token_is_refused_leaves_the_record_and_no_file(
        self,
    ):
        """Site (a), with the mint refused. The old token stays and its record stands."""

        mount = self.mount(
            **{
                f"GET {BRANCHES_PATH}": SCOPE_403,
                "POST /mcp/cli-token": fakes.http_answer(
                    503, {"error": {"code": "unavailable", "message": "Try again."}}
                ),
            }
        )
        self.sign_in(repo_token=False)
        self.hold_old(7200)
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
        self.assertFalse(self.marker().exists())
        self.assert_recorded(mount)

    def test_a_binding_refused_missing_scope_inside_the_floor_is_sent_again_under_one_new_token(
        self,
    ):
        """A52, site (b), `remedy_if_held` around `init_branch`'s `PUT`, the token minted a minute ago."""

        mount, on_disk = self.outside_the_floor_run(
            {f"PUT {BINDING_PATH}": [SCOPE_403, init_bound_answer("agents/tester/claude-code")]},
            age=60,
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, BINDING_PATH)
        self.no_floor_line(err)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{REPO}\n")

    def test_a_provision_call_refused_missing_scope_inside_the_floor_is_sent_again_under_one_new_token(
        self,
    ):
        """A52, site (b), `provision_both`'s `{}` call, the token minted a minute ago."""

        mount, on_disk = self.outside_the_floor_run(
            {"kind": "new", "provision": [SCOPE_403, provision_bound()]}, age=60
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, "/v1/repos/acme/support/provision")
        self.no_floor_line(err)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{REPO}\n")

    def test_init_held_token_refused_missing_scope_inside_the_floor_is_replaced_and_the_run_prints_no_refusal(
        self,
    ):
        """A52, row 6c. The server's linked refusal at the binding, the token minted a minute ago.

        The token is replaced and the binding answered under the new one, so stderr holds no
        line of the refusal, no tokens page, no remedy and no floor's line.
        """

        mount, on_disk = self.outside_the_floor_run(
            {
                f"PUT {BINDING_PATH}": [
                    SCOPE_403_LINKED,
                    init_bound_answer("agents/tester/claude-code"),
                ]
            },
            age=60,
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, BINDING_PATH)
        self.assertEqual(self.said(err), [], err)
        self.assertNotIn("/-/tokens", err)

    def test_init_under_semanticly_token_relays_the_servers_sentence_and_link_and_ends_on_the_variables_line(
        self,
    ):
        """Task 7.1, part 2, row 6h. Under the variable a REST refusal keeps the server's sentence and its link, and the ending follows."""

        self.mount(**{f"GET {BRANCHES_PATH}": SCOPE_403_LINKED})
        self.sign_in(repo_token=False)
        os.environ["SEMANTICLY_TOKEN"] = "slt_env_99887766554433221100ffeeddccbb"
        self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
        code, _, err = self.run_cli(["init", "--repo", REPO])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(
            self.said(err)[-1],
            f"semanticly: 403 missing_scope \N{EM DASH} {SCOPE_SENTENCE} {ENV_TOKEN_REFUSED}",
            err,
        )

    def test_a_token_this_run_requested_gets_no_login_remedy_when_a_later_call_is_refused(self):
        """Task 7.1, part 4. The binding is refused `missing_scope` outside the floor, so one new token is stored and the binding answered under it.

        The client binding under the new token is then refused `token_expired`. The token is the
        run's own, so no line of the run says `Run `semanticly login`.
        """

        mount = self.mount(
            **{
                f"PUT {BINDING_PATH}": [SCOPE_403, init_bound_answer("agents/tester/claude-code")],
                f"PUT {CLIENT_BINDING_PATH}": self.expired_answer(),
            }
        )
        self.sign_in(repo_token=False)
        self.hold_old(7200)
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1, err)
        self.assertEqual(
            [r["headers"]["authorization"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
            [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"],
        )
        self.assertEqual(
            [
                r["headers"]["authorization"]
                for r in self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)
            ],
            [f"Bearer {REPO_SECRET}"],
        )
        self.assertTrue([line for line in self.said(err) if "token_expired" in line], err)
        self.assertNotIn("Run `semanticly login", err)

    def outside_the_floor_run(self, script: dict, *, mint=None, age: float = 7200):
        """`init` in a terminal over a token minted `age` seconds ago, two hours by default. Returns the mount, what was on disk at each mint, and the run."""

        on_disk: list[bool] = []
        holder: list[fakes.FakeMount] = []

        def minted(_):
            on_disk.append(self.refusal_file(holder[0]).exists())
            return mint or fakes.http_answer(
                201,
                {
                    "token": REPO_SECRET,
                    "token_id": "tok-1",
                    "repo": REPO,
                    "scopes": ["read", "write"],
                    "level": "write",
                    "expires_at": "2027-02-05T12:00:00Z",
                    "console_url": CONSOLE,
                    "username": "tester",
                },
            )

        mount = (
            self.new_server(**script, **{"POST /mcp/cli-token": minted})
            if "new" in script.pop("kind", "")
            else self.mount(**script, **{"POST /mcp/cli-token": minted})
        )
        holder.append(mount)
        self.sign_in(repo_token=False)
        self.hold_old(age)
        return mount, on_disk

    def assert_replaced_once(self, mount, on_disk, route: str) -> None:
        self.assertEqual(on_disk, [True], "the record was not on disk when the token was requested")
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "POST", "/mcp/cli-token")],
            [{"repo": REPO}],
            "the run did not request exactly one new token",
        )
        bearers = [r["headers"].get("authorization") for r in mount.requests if r["path"] != "/mcp"]
        mint_at = next(
            i
            for i, r in enumerate([r for r in mount.requests if r["path"] != "/mcp"])
            if r["path"] == "/mcp/cli-token"
        )
        self.assertNotIn(
            f"Bearer {OLD_SECRET}",
            bearers[mint_at + 1 :],
            "a request went under the old token after the refusal",
        )
        calls = [r for r in mount.requests if r["path"] == route]
        self.assertEqual(
            [r["headers"]["authorization"] for r in calls][-1],
            f"Bearer {REPO_SECRET}",
            "the call was not retried under the new token",
        )
        self.assertEqual(len(calls) >= 2, True)

    def test_a_binding_refused_missing_scope_outside_the_floor_is_retried_under_one_new_token(self):
        """Site (b), the token minted two hours ago. The record is on disk before the mint, and the `PUT` goes again under the new token."""

        mount, on_disk = self.outside_the_floor_run(
            {f"PUT {BINDING_PATH}": [SCOPE_403, init_bound_answer("agents/tester/claude-code")]}
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, BINDING_PATH)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{REPO}\n")

    def test_a_provision_call_refused_missing_scope_outside_the_floor_is_retried_under_one_new_token(
        self,
    ):
        """Site (b), the token minted two hours ago. The record is on disk before the mint, and `{}` goes again under the new token."""

        mount, on_disk = self.outside_the_floor_run(
            {"kind": "new", "provision": [SCOPE_403, provision_bound()]}
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertEqual(code, 0, err)
        self.assert_replaced_once(mount, on_disk, "/v1/repos/acme/support/provision")
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{REPO}\n")

    def test_a_binding_refused_missing_scope_outside_the_floor_whose_new_token_is_refused_keeps_the_record_and_writes_no_file(
        self,
    ):
        """Site (b), the mint answered `429`. The gate's line is printed, the record stands and no `.semanticly` is written."""

        limited = fakes.http_answer(
            429, {"error": {"code": "rate_limited", "message": "Too many tokens were requested."}}
        )
        mount, on_disk = self.outside_the_floor_run(
            {f"PUT {BINDING_PATH}": SCOPE_403}, mint=limited
        )
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assertNotEqual(code, 0)
        self.assertEqual(on_disk, [True])
        self.assertIn("Semantic.ly is limiting token requests", err)
        self.assert_recorded(mount)
        self.assertFalse(self.marker().exists())

    def test_a_read_only_runs_branch_read_refused_missing_scope_writes_the_record_and_mints_nothing(
        self,
    ):
        """Site (e), `init_read_only`. The run has no terminal, so it sends no mint."""

        mount = self.mount(**{f"GET {BRANCHES_PATH}": SCOPE_403})
        self.sign_in(repo_token=False)
        self.hold_old(7200)
        code, _, err = self.run_cli(["init", "--repo", REPO])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assert_recorded(mount)
        self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_a_reader_who_gained_write_gets_one_new_token_and_no_request_under_the_old_one_after_the_refusal(
        self,
    ):
        """The path of a reader who gained write. `init` binds a reader, the lookup then says `write`, and one `init` run follows.

        The branch list under the reader's token is refused `missing_scope`, the record is on
        disk when the one new token is requested, and the run binds under that token. After the
        refusal no request carries the reader's token.
        """

        docs = "acme/docs"
        levels = {"docs": "read"}
        rows = [dict(row) for row in REPOS["repos"]]

        def listing(_):
            return fakes.tool_result(
                "",
                {
                    "repos": [
                        {**row, "level": levels["docs"]} if row["repo"] == docs else row
                        for row in rows
                    ]
                },
            )

        def minted(secret: str, scopes: list[str], level: str) -> dict:
            return fakes.http_answer(
                201,
                {
                    "token": secret,
                    "token_id": "tok-9",
                    "repo": docs,
                    "scopes": scopes,
                    "level": level,
                    "expires_at": "2027-02-05T12:00:00Z",
                    "console_url": CONSOLE,
                    "username": "tester",
                },
            )

        on_disk: list[bool] = []

        def writer_mint(_):
            on_disk.append(self.refusal_file(mount, docs).exists())
            return minted(REPO_SECRET, ["read", "write"], "write")

        branches = fakes.http_answer(200, {"branches": branch_rows(datetime.now(timezone.utc))})
        mount = self.mount(
            **{
                "list_repos": listing,
                "POST /mcp/cli-token": [minted(READER_SECRET, ["read"], "read"), writer_mint],
                "GET /v1/repos/acme/docs/branches": [SCOPE_403, branches],
                "PUT /v1/repos/acme/docs/binding": init_bound_answer("agents/team/shared"),
                "PUT /v1/repos/acme/docs/client-binding": init_bound_answer("agents/team/shared"),
            }
        )
        self.sign_in(repo_token=False)
        code, _, err = self.run_tty(["init", "--repo", docs])
        self.assertEqual(code, 0, err)
        self.assertEqual(cli.keychain_get(docs), READER_SECRET)

        levels["docs"] = "write"
        account = f"{urllib.parse.urlsplit(mount.url).netloc}:{docs}"
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 7200}}), encoding="utf-8"
        )
        mount.requests.clear()
        code, _, err = self.run_tty(["init", "--repo", docs], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "POST", "/mcp/cli-token")],
            [{"repo": docs}],
            "the run did not request exactly one new token",
        )
        self.assertEqual(on_disk, [True], "the record was not on disk when the token was requested")
        bearers = [r["headers"].get("authorization") for r in mount.requests if r["path"] != "/mcp"]
        refused = bearers.index(f"Bearer {READER_SECRET}")
        self.assertEqual(
            bearers.count(f"Bearer {READER_SECRET}"),
            1,
            "more than the one refused request went under the old token",
        )
        self.assertNotIn(f"Bearer {READER_SECRET}", bearers[refused + 1 :])
        self.assertEqual(cli.keychain_get(docs), REPO_SECRET)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{docs}\n")
        for request in self.puts(mount):
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")


class LoginScopeRefusalTests(LoginTestCase, AfterAScopeRefusal):
    """Task 7's fix round, M1, site (c). `login_choose`'s branch list."""

    def test_a_login_whose_branch_list_is_refused_missing_scope_writes_the_record_and_prints_the_floors_line(
        self,
    ):
        """The token `login` has just requested is inside the floor, so it is kept and no second repository token is requested."""

        mount = self.login_mount(self.authkit(), **{f"GET {BRANCHES_PATH}": SCOPE_403})
        self.sign_in(repo_token=False)
        self.marker().write_text(f"{REPO}\n", encoding="utf-8")
        code, _, err = self.run_tty(["login", "--repo", REPO], typed="2\n")
        self.assertNotEqual(code, 0)
        repo_mints = [r for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]]
        self.assertEqual([r["body"] for r in repo_mints], [{"repo": REPO}])
        self.assert_recorded(mount)
        self.assertIn(self.said(err)[-1], floor_refused_lines(REPO, 0, 2), err)
        self.assert_nothing_goes_under(mount, REPO_SECRET)


class WhoamiScopeRefusalTests(RecordTestCase, AfterAScopeRefusal):
    """Task 7's fix round, M1, site (d). `whoami`'s branch read."""

    def test_whoami_writes_the_record_when_its_branch_read_is_refused_missing_scope_and_prints_the_refused_line(
        self,
    ):
        mount = self.under_default(
            {
                WHOAMI_ROUTE: fakes.http_answer(
                    200, {"agent": None, "org": "acme", "scopes": ["read"], "token": "dana-cli"}
                ),
                BRANCHES: SCOPE_403,
            },
            held=REPO_SECRET,
        )
        self.stamp(mount, time.time() - 7200)
        mount.requests.clear()
        code, out, err = self.run_cli(["whoami"])
        self.assertEqual(code, 0, err)
        self.assertIn("branch —", out)
        self.assertEqual(self.said(err), [S.WHOAMI_REFUSED[0].format(repo=REPO)])
        self.assertEqual(self.mints(mount), [], "`whoami` requested a token")
        self.assert_recorded(mount)
        self.assert_nothing_goes_under(mount, REPO_SECRET)


# --- Task 7's second fix round: the record sites fail closed, and login's calls join them ----------


class SiteAssertions(AfterAScopeRefusal):
    """What a record site leaves, with the record writable and with it not."""

    UNRECORDED = S.REFUSED_UNRECORDED[0].format(repo=REPO)

    def refuse_dir(self) -> None:
        """`~/.semanticly/refused` as a file, so no record can be written."""

        (Path(os.environ["SEMANTICLY_HOME"]) / "refused").write_text("", encoding="utf-8")

    def reset_site_state(self) -> None:
        """What an earlier subtest left: the keychain, the record, the stops and times, and the marker."""

        home = Path(os.environ["SEMANTICLY_HOME"])
        for service, account in list(self.shim.entries()):
            self.shim.forget(service, account)
        for name in (
            "refused",
            "conditions.json",
            "mint-times.json",
            "mint-stop.json",
            "mint.lock",
            "announced.json",
        ):
            path = home / name
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        (Path(os.environ["CLAUDE_PROJECT_DIR"]) / ".semanticly").unlink(missing_ok=True)

    def assert_last_under(
        self, mount: fakes.FakeMount, secret: str, route: tuple[str, str]
    ) -> None:
        """The refused call was the last request that carried `secret`."""

        under = [
            r for r in mount.requests if r["headers"].get("authorization") == f"Bearer {secret}"
        ]
        self.assertTrue(under, "no request went under the token")
        self.assertEqual(
            (under[-1]["method"], under[-1]["path"]),
            route,
            "a request went under the token after its refusal",
        )

    def assert_failed_closed(
        self,
        mount,
        err: str,
        *,
        tail: tuple[str, ...] = (),
        remedy: bool = False,
        secret: str,
        repo: str = REPO,
        route: tuple[str, str],
    ) -> None:
        """The plan's table for a failed write, as one run's stderr and what it left.

        The refusal comes first and carries no remedy. Then comes `ac-cli-refused-unrecorded`,
        with statement 95's remedy after it only where `remedy` is set, and then exactly the
        lines in `tail`, which are the gates whose sentences stay true after the delete.
        `ac-cli-floor-refused` never follows, because it says the token was kept. The token is
        gone from the keychain and no later request goes under it.
        """

        said = self.said(err)
        unrecorded = S.REFUSED_UNRECORDED[0].format(repo=repo)
        if remedy:
            unrecorded += " " + REMEDY_REPO.format(repo=repo)
        self.assertIn(unrecorded, said, err)
        at = said.index(unrecorded)
        self.assertEqual(said[at + 1 :], list(tail), err)
        self.assertEqual(at, 1, err)
        self.assertNotIn("semanticly login", said[0], "the refusal carried a remedy")
        self.assertEqual([line for line in said if "which is abnormal" in line], [], err)
        self.assertIsNone(cli.keychain_get(repo), "the refused token was kept in the keychain")
        self.assert_last_under(mount, secret, route)
        self.assert_nothing_goes_under(mount, secret)


FLOOR_AGES = lambda low, high: floor_refused_lines(REPO, low, high)  # noqa: E731


class InitFailClosedTests(InitTestCase, SiteAssertions):
    """Task 7's second fix round, Q1. `init`'s record sites delete the token whose refusal cannot be recorded."""

    SITES = {
        "the branch list": ("GET", BRANCHES_PATH),
        "the provision call": ("POST", PROVISION_PATH),
        "the binding call": ("PUT", BINDING_PATH),
    }

    def account_name(self) -> str:
        return f"{os.environ['SEMANTICLY_API_URL'].removeprefix('http://')}:{REPO}"

    def hold_old(self, age: float) -> None:
        cli.keychain_set(REPO, OLD_SECRET)
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {self.account_name(): time.time() - age}}), encoding="utf-8"
        )

    def plant_signed_out(self) -> None:
        now = time.time()
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        (self.home / "conditions.json").write_text(
            json.dumps(
                {
                    "open": {
                        host: {"signed_out": {"opened_at": now, "told_at": None, "read_at": now}}
                    }
                }
            ),
            encoding="utf-8",
        )

    def site_mount(self, site: str, answer, **overrides) -> fakes.FakeMount:
        method, path = self.SITES[site]
        if site == "the provision call":
            return self.new_server(provision=answer, **overrides)
        return self.mount(**{f"{method} {path}": answer, **overrides})

    def run_site(
        self,
        site: str,
        answer,
        *,
        age: float,
        signed_out: bool = False,
        unwritable: bool = True,
        **overrides,
    ):
        mount = self.site_mount(site, answer, **overrides)
        self.sign_in(repo_token=False)
        self.hold_old(age)
        if signed_out:
            self.plant_signed_out()
        if unwritable:
            self.refuse_dir()
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        return mount, code, err

    def test_init_deletes_the_token_and_then_requests_one_new_one_inside_the_floor_when_a_missing_scope_cannot_be_recorded(
        self,
    ):
        """A52, the floor-end test turned. Each site is refused `missing_scope` for a token minted a minute ago.

        The record cannot be written, so the token is deleted first and then the one mint is
        sent, as it is outside the floor. The mint is refused, so the refusal, the unrecorded
        line and the mint's line follow, with no floor's line.
        """

        limited = fakes.http_answer(
            429, {"error": {"code": "rate_limited", "message": "Too many tokens were requested."}}
        )
        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                held_at_mint: list = []

                def mint(_):
                    held_at_mint.append(cli.keychain_get(REPO))
                    return limited

                mount, code, err = self.run_site(
                    site, SCOPE_403, age=60, **{"POST /mcp/cli-token": mint}
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(
                    held_at_mint, [None], "the mint was not sent once, after the delete"
                )
                self.assertFalse(self.marker().exists())
                said = self.said(err)
                self.assertIn(self.UNRECORDED, said, err)
                self.assertIn("is limiting token requests", err)
                self.assertEqual([line for line in said if line in FLOOR_AGES(0, 70)], [], err)
                self.assertIsNone(cli.keychain_get(REPO), "the refused token was kept")
                self.assert_last_under(mount, OLD_SECRET, route)
                self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_init_fail_closed_after_missing_scope_inside_the_floor_prints_the_plugins_line_and_never_the_tokens_page(
        self,
    ):
        """A52, row 6g turned. The refusal's stored text is the plugin's line, so the end after the delete cannot bring the link back.

        The token was minted a minute ago, so the run deletes it and requests one token, which
        the server refuses with a 429. The first line is the plugin's, and no line holds the link.
        """

        limited = fakes.http_answer(
            429, {"error": {"code": "rate_limited", "message": "Too many tokens were requested."}}
        )
        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(
                    site, SCOPE_403_LINKED, age=60, **{"POST /mcp/cli-token": limited}
                )
                self.assertNotEqual(code, 0, err)
                said = self.said(err)
                self.assertEqual(said[0], SCOPE_REFUSED.format(repo=REPO), err)
                self.assertEqual(said[1], self.UNRECORDED, err)
                self.assertNotIn("/-/tokens", err)
                self.assertIn("is limiting token requests", err)
                self.assertIsNone(cli.keychain_get(REPO), "the refused token was kept")
                self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_init_deletes_the_token_it_would_keep_under_an_open_signed_out_when_the_refusal_cannot_be_recorded(
        self,
    ):
        """Q1. The open `signed_out` end prints the unrecorded line and then `ac-cli-mint-signed-out`, with no mint sent."""

        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, SCOPE_403, age=7200, signed_out=True)
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
                self.assertFalse(self.marker().exists())
                self.assert_failed_closed(
                    mount,
                    err,
                    tail=(MINT_SIGNED_OUT.format(repo=REPO),),
                    secret=OLD_SECRET,
                    route=route,
                )

    def test_init_deletes_the_token_before_its_one_mint_and_prints_the_unrecorded_line_before_a_refused_mints_own_line(
        self,
    ):
        """Q1, outside every gate. The write fails, the token is deleted and then one mint is sent.

        The keychain holds no token when the mint arrives. The mint is refused, so the run prints
        `ac-cli-refused-unrecorded` and then the mint's own refusal with its line.
        """

        limited = fakes.http_answer(
            429, {"error": {"code": "rate_limited", "message": "Too many tokens were requested."}}
        )
        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                held_at_mint: list = []

                def mint(_):
                    held_at_mint.append(cli.keychain_get(REPO))
                    return limited

                mount, code, err = self.run_site(
                    site, SCOPE_403, age=7200, **{"POST /mcp/cli-token": mint}
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(
                    held_at_mint, [None], "the mint was not sent exactly once, after the delete"
                )
                self.assertFalse(self.marker().exists())
                self.assertIn(self.UNRECORDED, self.said(err), err)
                self.assertIn("is limiting token requests", err)
                self.assertLess(
                    err.index(self.UNRECORDED),
                    err.index("is limiting token requests"),
                    "the mint's line came before the unrecorded line",
                )
                self.assertNotIn("which is abnormal", err)
                self.assertIsNone(cli.keychain_get(REPO), "the refused token was kept")
                self.assert_last_under(mount, OLD_SECRET, route)
                self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_init_deletes_the_token_when_a_token_expired_at_the_provision_or_binding_call_cannot_be_recorded(
        self,
    ):
        """Q1. A `token_expired` there is relayed with no mint. The unrecorded line follows with statement 95's remedy, because the token was held before the run and no run replaces it."""

        for site in ("the provision call", "the binding call"):
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, self.expired_answer(), age=7200)
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
                self.assertFalse(self.marker().exists())
                self.assert_failed_closed(
                    mount, err, remedy=True, secret=OLD_SECRET, route=self.SITES[site]
                )

    def test_init_deletes_the_new_token_too_when_its_refusal_cannot_be_recorded(self):
        """Q1. Outside every gate the first failed write prints nothing and the delete comes before the one mint.

        The new token is refused too and its record cannot be written either, so it is deleted,
        no second mint is sent, and the run ends on the refusal and the unrecorded line with no
        floor's line and no remedy (this run requested that token).
        """

        for site in ("the provision call", "the binding call"):
            with self.subTest(site=site):
                self.reset_site_state()
                held_at_mint: list = []

                def mint(_):
                    held_at_mint.append(cli.keychain_get(REPO))
                    return fakes.http_answer(
                        201,
                        {
                            "token": REPO_SECRET,
                            "token_id": "tok-1",
                            "repo": REPO,
                            "scopes": ["read", "write"],
                            "level": "write",
                            "expires_at": "2027-02-05T12:00:00Z",
                            "console_url": CONSOLE,
                            "username": "tester",
                        },
                    )

                mount, code, err = self.run_site(
                    site, [SCOPE_403, SCOPE_403], age=7200, **{"POST /mcp/cli-token": mint}
                )
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(
                    held_at_mint, [None], "the mint was not sent once, after the delete"
                )
                self.assertFalse(self.marker().exists())
                said = self.said(err)
                self.assertEqual(said.count(self.UNRECORDED), 1, err)
                self.assertEqual(said[-1], self.UNRECORDED, err)
                self.assertNotIn("which is abnormal", err)
                self.assertNotIn("semanticly login", said[-2])
                self.assertIsNone(cli.keychain_get(REPO), "the new token was kept")
                self.assert_last_under(mount, REPO_SECRET, self.SITES[site])
                self.assert_last_under(mount, OLD_SECRET, self.SITES[site])
                self.assert_nothing_goes_under(mount, REPO_SECRET)

    # --- A51: the connector's `{"client_id"}` provision call inside `provision_both` ---

    def connector_route(self):
        """`POST …/provision` answering the `{}` call and refusing the connector's call `missing_scope`."""

        return provision_route([provision_bound()], [SCOPE_403])

    def test_init_records_a_connector_call_refused_missing_scope_and_sends_nothing_more_under_the_token(
        self,
    ):
        """A51. The connector's call is refused under the held token inside the floor: the record is written."""

        mount = self.new_server(provision=self.connector_route())
        self.sign_in(repo_token=False)
        self.hold_old(60)
        self.run_tty(["init", "--repo", REPO], typed="1\n")
        self.assert_recorded(mount)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assert_last_under(mount, OLD_SECRET, ("POST", PROVISION_PATH))
        self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_a_pending_provision_is_not_polled_again_after_the_connectors_call_is_refused(self):
        """A51, the poll end (later-pass item 12, the owner's default of 2026-12-16).

        The `{}` call answers `202`, so `provision_both` would poll it again. The connector's call
        is refused `missing_scope`, and the record holds the token from then on, so no second
        `{}` call goes, written record or deleted token.
        """

        for unwritable in (False, True):
            with self.subTest(unwritable=unwritable):
                self.reset_site_state()
                mount = self.new_server(
                    provision=provision_route([provision_pending(), provision_bound()], [SCOPE_403])
                )
                self.sign_in(repo_token=False)
                self.hold_old(60)
                if unwritable:
                    self.refuse_dir()
                self.run_tty(["init", "--repo", REPO], typed="1\n")
                plain = [
                    r
                    for r in self.requests_to(mount, "POST", PROVISION_PATH)
                    if "client_id" not in (r.get("body") or {})
                ]
                self.assertEqual(len(plain), 1, "the `{}` call was polled after the refusal")
                self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_init_deletes_the_token_when_the_connector_calls_refusal_cannot_be_recorded(self):
        """A51. The write fails: the token is deleted and the unrecorded line is printed, with no line that the delete makes false."""

        mount = self.new_server(provision=self.connector_route())
        self.sign_in(repo_token=False)
        self.hold_old(60)
        self.refuse_dir()
        _, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        said = self.said(err)
        self.assertIn(self.UNRECORDED, said, err)
        self.assertEqual([line for line in said if "was kept" in line], [], err)
        self.assertIsNone(cli.keychain_get(REPO), "the refused token was kept")
        self.assert_last_under(mount, OLD_SECRET, ("POST", PROVISION_PATH))
        self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_a_run_with_no_terminal_deletes_the_token_when_its_branch_read_refusal_cannot_be_recorded(
        self,
    ):
        """Q1, site 5, `remedy_if_held` with `record`. The run deletes the token, requests none, and prints the refusal and the unrecorded line with statement 95's remedy, because no run replaces the token."""

        mount = self.mount(**{f"GET {BRANCHES_PATH}": SCOPE_403})
        self.sign_in(repo_token=False)
        self.hold_old(60)
        self.refuse_dir()
        code, _, err = self.run_cli(["init", "--repo", REPO])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assert_failed_closed(
            mount, err, remedy=True, secret=OLD_SECRET, route=("GET", BRANCHES_PATH)
        )

    # --- item 4: the gates with the record written ---------------------------

    def test_the_provision_and_binding_calls_under_an_open_signed_out_send_no_mint_and_keep_the_token(
        self,
    ):
        """Q3/B59. With the record written and `signed_out` open, a `missing_scope` ends on `ac-cli-mint-signed-out`. The token stays."""

        for site in ("the provision call", "the binding call"):
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(
                    site, SCOPE_403, age=7200, signed_out=True, unwritable=False
                )
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err)[-1], MINT_SIGNED_OUT.format(repo=REPO), err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
                self.assertFalse(self.marker().exists())
                self.assert_recorded(mount)
                self.assertEqual(cli.keychain_get(REPO), OLD_SECRET)
                self.assert_last_under(mount, OLD_SECRET, self.SITES[site])
                self.assert_nothing_goes_under(mount, OLD_SECRET)

    def test_a_second_refusal_under_the_new_token_at_the_provision_or_binding_call_records_it_and_ends_on_the_floors_line(
        self,
    ):
        """Q1. The new token is refused `missing_scope` too: the record is written, the floor's line ends the run, no second mint, nothing more under either token."""

        for site in ("the provision call", "the binding call"):
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(
                    site, [SCOPE_403, SCOPE_403], age=7200, unwritable=False
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
                self.assertIn(self.said(err)[-1], FLOOR_AGES(0, 3), err)
                self.assertFalse(self.marker().exists())
                self.assert_recorded(mount)
                self.assertEqual(self.requests_to(mount, "PUT", CLIENT_BINDING_PATH), [])
                self.assert_last_under(mount, REPO_SECRET, self.SITES[site])
                self.assert_last_under(mount, OLD_SECRET, self.SITES[site])
                self.assert_nothing_goes_under(mount, REPO_SECRET)
                self.assert_nothing_goes_under(mount, OLD_SECRET)


class InitMintsThroughTheFloorTests(InitTestCase, SiteAssertions):
    """A52. `init` in a terminal, after its keychain token is refused `missing_scope`, requests one new token whatever the floor says.

    It does so under the gates `login --repo` has: a terminal, a keychain, `signed_out` not open,
    the mint lock and the server's cap. Every other refusal code keeps the floor.
    """

    SITES = InitFailClosedTests.SITES
    account_name = InitFailClosedTests.account_name
    hold_old = InitFailClosedTests.hold_old
    plant_signed_out = InitFailClosedTests.plant_signed_out
    site_mount = InitFailClosedTests.site_mount

    def run_site(
        self, site: str, answer, *, age: float = 60, signed_out: bool = False, **overrides
    ):
        mount = self.site_mount(site, answer, **overrides)
        self.sign_in(repo_token=False)
        self.hold_old(age)
        if signed_out:
            self.plant_signed_out()
        code, _, err = self.run_tty(["init", "--repo", REPO], typed="1\n")
        return mount, code, err

    def no_floor_line(self, err: str) -> None:
        self.assertEqual([line for line in self.said(err) if line in FLOOR_AGES(0, 70)], [], err)

    def test_a_token_refused_token_expired_inside_the_floor_is_kept_where_a_missing_scope_would_be_replaced(
        self,
    ):
        """A52 does not reach another code. The token was minted a minute ago and each site is refused `token_expired`.

        No mint is sent and the token stays. The listing ends on the floor's line, which is the
        floor for `token_expired`. The provision and binding calls relay the refusal as they did.
        """

        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, self.expired_answer())
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [], err)
                self.assertEqual(cli.keychain_get(REPO), OLD_SECRET)
                self.assertFalse(self.marker().exists())
                self.assert_last_under(mount, OLD_SECRET, route)
                self.assertEqual(
                    [line for line in self.said(err) if line in FLOOR_AGES(0, 70)],
                    [],
                    "the line for a refused token, said of an expiry",
                )
                if site == "the branch list":
                    self.assertIn(self.said(err)[-1], floor_lines(REPO, 60, 62), err)

    def test_a_missing_scope_inside_the_floor_under_an_open_signed_out_sends_no_mint_and_keeps_the_token(
        self,
    ):
        """A52's gate. With `signed_out` open the token stays, the record is written, and the plugin's line and then the signed-out line end the run.

        No line holds the tokens page or the floor's line. The token was held before the run, so
        the `login` remedy follows the plugin's line at the provision and binding calls.
        """

        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, SCOPE_403_LINKED, signed_out=True)
                self.assertEqual(code, cli.EXIT_API, err)
                said = self.said(err)
                # The listing sits outside `remedy_if_held`, so only the calls after it carry the remedy.
                remedy = "" if site == "the branch list" else f" {REMEDY_REPO.format(repo=REPO)}"
                self.assertEqual(said[0], f"{SCOPE_REFUSED.format(repo=REPO)}{remedy}", err)
                self.assertEqual(said[-1], MINT_SIGNED_OUT.format(repo=REPO), err)
                self.assertNotIn("/-/tokens", err)
                self.no_floor_line(err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
                self.assertFalse(self.marker().exists())
                self.assert_recorded(mount)
                self.assertEqual(cli.keychain_get(REPO), OLD_SECRET)
                self.assert_last_under(mount, OLD_SECRET, route)

    def test_a_missing_scope_inside_the_floor_whose_mint_lock_another_run_holds_requests_nothing(
        self,
    ):
        """A52's gate. Another live run holds the lock past this run's wait, so no token is requested.

        The run ends on the lock's line, not the floor's. The record stands and the old token stays.
        """

        before, after = contract.MINT_LOCK_HELD.format(path="\0", seconds="3", repo=REPO).split(
            "\0"
        )
        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                lock = Path(os.environ["SEMANTICLY_HOME"]) / "mint.lock"
                plant_lock(lock.parent)
                # A lock untouched for twice MINT_DEADLINE is taken over as stale, and
                # the wait is longer than that, so a live holder keeps touching it.
                done = threading.Event()

                def hold(lock=lock, done=done):
                    while not done.wait(0.2):
                        try:
                            os.utime(lock)
                        except OSError:
                            return

                holder = threading.Thread(target=hold, daemon=True)
                holder.start()
                try:
                    with mint_deadline(1.0):
                        mount, code, err = self.run_site(site, SCOPE_403)
                finally:
                    done.set()
                    holder.join()
                self.assertNotEqual(code, 0, err)
                held = [line for line in self.said(err) if line.startswith(f"semanticly: {before}")]
                self.assertEqual(len(held), 1, err)
                self.assertTrue(held[0].endswith(after), held[0])
                self.no_floor_line(err)
                self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
                self.assertFalse(self.marker().exists())
                self.assert_recorded(mount)
                self.assertEqual(cli.keychain_get(REPO), OLD_SECRET)
                self.assert_last_under(mount, OLD_SECRET, route)

    def test_a_missing_scope_inside_the_floor_whose_mint_the_server_limits_prints_the_limit_and_asks_once(
        self,
    ):
        """A52's gate, the server's cap. One mint is sent and answered `429`, so the run ends on the limit's line.

        The floor's line does not follow, since the run did ask. No `.semanticly` is written.
        """

        limited = fakes.http_answer(
            429,
            {
                "error": {"code": "rate_limited", "message": "Too many tokens were requested."},
                "retry_after_seconds": 120,
            },
            {"Retry-After": "120"},
        )
        for site, route in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(
                    site, SCOPE_403, **{"POST /mcp/cli-token": limited}
                )
                self.assertNotEqual(code, 0, err)
                self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
                # The limit's line is the 429 trailer's second line, printed unprefixed.
                self.assertIn(MINT_LIMITED.format(minutes=2), err)
                self.no_floor_line(err)
                self.assertFalse(self.marker().exists())
                self.assert_recorded(mount)
                self.assert_last_under(mount, OLD_SECRET, route)


class HookStartedRunsKeepTheFloorForMissingScopeTests(RecordTestCase):
    """A52 changes `init` at a terminal alone. A run a hook starts keeps its token inside the floor."""

    def test_an_ingest_refused_missing_scope_inside_the_floor_keeps_the_token_and_requests_none(
        self,
    ):
        """The file road's `ingest`, with the token minted a minute ago, is refused `missing_scope`.

        No mint is sent, the keychain keeps the token, and the last line is `FLOOR_REFUSED_LINE`.
        """

        self.prepared().write_text(
            json.dumps(
                [
                    {
                        "uuid": "u1",
                        "role": "user",
                        "content": [{"type": "text", "text": "Refunds take 30 days."}],
                    }
                ]
            ),
            encoding="utf-8",
        )
        mount = self.start({"ingest": SCOPE_REFUSAL})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        self.plant_level()
        code, _, err = self.run_cli(self.argv("file"))
        self.assertEqual(self.mints(mount), [], "a mint went inside the floor")
        self.assertEqual(self.held(mount), OLD_SECRET)
        self.assertIn(self.said(err)[-1], floor_refused_lines(REPO, 60, 62), err)


class WhoamiFailClosedTests(RecordTestCase, SiteAssertions):
    """Task 7's second fix round, Q1, site (d). `whoami`'s branch read."""

    def test_whoami_deletes_the_token_when_its_branch_read_refusal_cannot_be_recorded(self):
        """The unrecorded line is the run's one stderr line, in the place of `ac-cli-whoami-refused`, which says the token is held. The token is deleted."""

        mount = self.under_default(
            {
                WHOAMI_ROUTE: fakes.http_answer(
                    200, {"agent": None, "org": "acme", "scopes": ["read"], "token": "dana-cli"}
                ),
                BRANCHES: SCOPE_403,
            },
            held=REPO_SECRET,
        )
        self.stamp(mount, time.time() - 7200)
        self.refuse_dir()
        mount.requests.clear()
        code, out, err = self.run_cli(["whoami"])
        self.assertEqual(code, 0, err)
        self.assertIn("branch —", out)
        self.assertEqual(self.said(err), [self.UNRECORDED], err)
        self.assertEqual(self.mints(mount), [], "`whoami` requested a token")
        self.assertIsNone(self.held(mount), "the refused token was kept")
        self.assert_last_under(mount, REPO_SECRET, ("GET", "/v1/repos/acme/support/branches"))
        self.assert_nothing_goes_under(mount, REPO_SECRET)


class LoginRecordSiteTests(LoginDefaultTestCase, SiteAssertions):
    """Task 7's second fix round, Q1 and Q3. `login`'s branch list, provision and binding calls are record sites.

    The token `login` has just requested is inside the floor, so a refusal writes the record,
    requests no second token and ends on the floor's line. With the record unwritable the
    token is deleted first.
    """

    OWN_ROW = {"list_repos": fakes.repos_answer(REPOS["repos"], None)}
    SITES = {
        "the branch list": (("GET", BRANCHES_PATH), ["login", "--repo", REPO], "2\n"),
        "login_default's provision call": (("POST", PROVISION_PATH), ["login"], ""),
        "login_choose's provision call": (
            ("POST", PROVISION_PATH),
            ["login", "--repo", REPO],
            "1\n",
        ),
        "bind_cli's binding call": (("PUT", BINDING_PATH), ["login", "--repo", REPO], "1\n"),
        "bind_both's binding call": (("PUT", BINDING_PATH), ["login", "--repo", REPO], "2\n"),
        "bind_both's connector call": (
            ("PUT", CLIENT_BINDING_PATH),
            ["login", "--repo", REPO],
            "2\n",
        ),
    }

    def site_mount(self, site: str, answer) -> fakes.FakeMount:
        (method, path), _, _ = self.SITES[site]
        if site == "login_default's provision call":
            return self.default_mount(plain=[answer])
        script = {f"{method} {path}": answer}
        if site in (
            "login_choose's provision call",
            "bind_both's binding call",
            "bind_both's connector call",
        ):
            script = {**self.OWN_ROW, **script}
        return self.login_mount(self.authkit(), **script)

    def run_site(self, site: str, answer, *, unwritable: bool):
        mount = self.site_mount(site, answer)
        if unwritable:
            self.refuse_dir()
        _, argv, typed = self.SITES[site]
        code, _, err = self.run_tty(argv, typed=typed)
        return mount, code, err

    def test_a_login_call_refused_missing_scope_writes_the_record_requests_no_second_token_and_ends_on_the_floors_line(
        self,
    ):
        """Q3. Each of login's provision and binding calls, and its branch list, ends as the branch list does."""

        for site, (route, _, _) in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, SCOPE_403, unwritable=False)
                self.assertEqual(code, cli.EXIT_API, err)
                repo_mints = [
                    r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]
                ]
                self.assertEqual(repo_mints, [{"repo": REPO}], "a second token was requested")
                self.assert_recorded(mount)
                self.assertIn(self.said(err)[-1], FLOOR_AGES(0, 3), err)
                self.assertEqual(cli.keychain_get(REPO), REPO_SECRET, "the token was not kept")
                self.assert_last_under(mount, REPO_SECRET, route)
                self.assert_nothing_goes_under(mount, REPO_SECRET)

    def test_a_login_call_refused_missing_scope_deletes_the_token_when_the_refusal_cannot_be_recorded(
        self,
    ):
        """Q1. The refusal and the unrecorded line, with no floor's line and no remedy (this run requested the token), the new token deleted and no request after under it."""

        for site, (route, _, _) in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, SCOPE_403, unwritable=True)
                self.assertEqual(code, cli.EXIT_API, err)
                repo_mints = [
                    r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]
                ]
                self.assertEqual(repo_mints, [{"repo": REPO}], "a second token was requested")
                self.assert_failed_closed(mount, err, secret=REPO_SECRET, route=route)

    def test_login_fail_closed_after_missing_scope_prints_the_plugins_line_and_never_the_tokens_page(
        self,
    ):
        """Task 7.1, part 2, row 7c. The new token is deleted and the refusal that precedes the unrecorded line is the plugin's own."""

        for site, (route, _, _) in self.SITES.items():
            with self.subTest(site=site):
                self.reset_site_state()
                mount, code, err = self.run_site(site, SCOPE_403_LINKED, unwritable=True)
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err)[0], SCOPE_REFUSED.format(repo=REPO), err)
                self.assertNotIn("/-/tokens", err)
                self.assert_failed_closed(mount, err, secret=REPO_SECRET, route=route)

    def default_connector_mount(self):
        return self.default_mount(plain=[provision_bound("agents/tester")], connector=[SCOPE_403])

    def test_a_login_default_connector_call_refused_missing_scope_writes_the_record(self):
        """A51. The connector's call inside `provision_both` writes the record, and nothing more goes under the token."""

        mount = self.default_connector_mount()
        self.run_tty(["login"])
        self.assert_recorded(mount)
        repo_mints = [
            r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]
        ]
        self.assertEqual(repo_mints, [{"repo": REPO}])
        self.assert_last_under(mount, REPO_SECRET, ("POST", PROVISION_PATH))
        self.assert_nothing_goes_under(mount, REPO_SECRET)

    def test_a_login_default_connector_call_whose_refusal_cannot_be_recorded_deletes_the_token(
        self,
    ):
        """A51. The unrecorded line is printed, the token is deleted and no floor's line follows."""

        mount = self.default_connector_mount()
        self.refuse_dir()
        _, _, err = self.run_tty(["login"])
        said = self.said(err)
        self.assertIn(self.UNRECORDED, said, err)
        self.assertEqual([line for line in said if "which is abnormal" in line], [], err)
        self.assertIsNone(cli.keychain_get(REPO), "the refused token was kept")
        self.assert_last_under(mount, REPO_SECRET, ("POST", PROVISION_PATH))
        self.assert_nothing_goes_under(mount, REPO_SECRET)

    def test_login_keeps_the_settled_token_expired_ends_and_fails_closed_only_for_the_unrecorded_one(
        self,
    ):
        """Statement 147. A `token_expired` at login's branch list ends with no floor's line. Unrecorded, the token is deleted and the unrecorded line alone ends the run."""

        mount = self.login_mount(self.authkit(), **{f"GET {BRANCHES_PATH}": self.expired_answer()})
        self.refuse_dir()
        code, _, err = self.run_tty(["login", "--repo", REPO], typed="2\n")
        self.assertEqual(code, cli.EXIT_API, err)
        self.assert_failed_closed(mount, err, secret=REPO_SECRET, route=("GET", BRANCHES_PATH))


class ScopeRefusedLineTests(RecordTestCase):
    """Task 7.1, part 2 and B83. A `missing_scope` under the keychain's token prints the plugin's line and never the tokens page.

    The server's sentence names a page where a token's scopes are widened. Each road of
    `privacy-auditor`'s table where that page could come back onto stderr has a test here, and
    the server answers with the page in its sentence every time.
    """

    LEAD = S.REMEMBER_UNSAVED[0].format(repo=REPO)
    P = SCOPE_REFUSED.format(repo=REPO)
    PS = SCOPE_REFUSED_REMEMBER.format(repo=REPO)

    def refuse_dir(self) -> None:
        (self.home / "refused").write_text("", encoding="utf-8")

    def fresh(self) -> None:
        """What an earlier subtest left: the record, the times and the stops."""

        shutil.rmtree(self.home / "refused", ignore_errors=True)
        (self.home / "refused").unlink(missing_ok=True)
        for name in ("mint-times.json", "mint-stop.json", "mint.lock", "announced.json"):
            (self.home / name).unlink(missing_ok=True)

    def test_a_write_refused_missing_scope_inside_the_floor_prints_the_plugins_line_then_the_floors(
        self,
    ):
        """Task 7.1, row 1c, the file road. A `remember` and an upload, the token a minute old, are kept and the line replaces the refusal."""

        for tool, call, line in (("remember", "remember", self.PS), ("ingest", "file", self.P)):
            with self.subTest(tool=tool):
                self.fresh()
                mount = self.start({tool: SCOPE_TOOL_LINKED})
                self.hold(mount, OLD_SECRET)
                self.stamp(mount, time.time() - 60)
                code, _, err = self.run_cli(self.argv(call))
                self.assertEqual(code, cli.EXIT_API, err)
                said = self.said(err)
                self.assertEqual(said[0], line, err)
                self.assertEqual(len(said), 2, err)
                self.assertIn(said[-1], floor_refused_lines(REPO, 60, 62), err)
                self.assertNotIn("/-/tokens", err)

    def test_a_remember_refused_missing_scope_on_the_default_road_says_nothing_was_saved_once(self):
        """Task 7.1, row 1e, F1 and F3. The lead says nothing was saved, so the line is the first form and the delete's line follows."""

        mount = self.under_default({"remember": SCOPE_TOOL_LINKED}, held=OLD_SECRET)
        self.stamp(mount, time.time() - 7200)
        code, _, err = self.run_cli(["remember", self.FACT])
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(
            self.said(err)[-3:], [self.LEAD, self.P, EXPIRED_DEFAULT_LINE.format(repo=REPO)], err
        )
        self.assertNotIn("/-/tokens", err)
        self.assertEqual(self.mints(mount), [])
        self.assertIsNone(self.held(mount))

    def test_a_remember_whose_refusal_cannot_be_recorded_says_nothing_was_saved_once_and_never_the_tokens_page(
        self,
    ):
        """Task 7.1, row 1h, F1 and F3. The fail-closed end rebuilds its text from the stored refusal, which is the plugin's line."""

        self.refuse_dir()
        mount = self.start({"remember": SCOPE_TOOL_LINKED})
        self.hold(mount, OLD_SECRET)
        self.stamp(mount, time.time() - 60)
        code, _, err = self.run_cli(self.argv("remember"))
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(
            self.said(err), [self.LEAD, self.P, S.REFUSED_UNRECORDED[0].format(repo=REPO)], err
        )
        self.assertNotIn("/-/tokens", err)
        self.assertIsNone(self.held(mount))

    def test_an_ingest_hook_on_the_default_road_prints_the_plugins_line_before_the_defaults(self):
        """Task 7.1, row 3c, F1. The hook's run names its session, whose record holds the default."""

        mount = self.default_mount([{}])
        mount.script["ingest"] = SCOPE_TOOL_LINKED
        self.session_record(mount)
        code, _, err = self.run_cli(self.session_argv("ingest"))
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.said(err)[-2:], [self.P, EXPIRED_DEFAULT_LINE.format(repo=REPO)], err)
        self.assertNotIn("/-/tokens", err)

    def test_a_sweep_under_the_default_prints_the_plugins_line_before_the_defaults(self):
        """Task 7.1, row 4c, F1. The sweep ends on the first refusal, and its line holds no tokens page."""

        mount = self.default_mount([{}])
        mount.script["ingest"] = SCOPE_TOOL_LINKED
        self.session_record(mount, "main-session")
        sweep = self.home / "sweep"
        sweep.mkdir()
        (sweep / "sa.jsonl").write_text(
            json.dumps(row("sa-1", "user", "one")) + "\n", encoding="utf-8"
        )
        code, _, err = self.run_cli(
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
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertEqual(self.said(err)[-2:], [self.P, EXPIRED_DEFAULT_LINE.format(repo=REPO)], err)
        self.assertNotIn("/-/tokens", err)

    def test_under_semanticly_token_the_servers_sentence_and_link_stay_and_the_variables_line_follows(
        self,
    ):
        """Task 7.1, row 1j. The variable's token is not the plugin's, so the page the server names is the person's to use."""

        for call in ("remember", "file"):
            with self.subTest(call=call):
                mount = self.start({"remember": SCOPE_TOOL_LINKED, "ingest": SCOPE_TOOL_LINKED})
                self.hold(mount, OLD_SECRET)
                os.environ["SEMANTICLY_TOKEN"] = "slt_env_99887766554433221100ffeeddccbb"
                self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)
                code, _, err = self.run_cli(self.argv(call))
                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(
                    self.said(err)[-1],
                    f"semanticly: missing_scope \N{EM DASH} {SCOPE_SENTENCE} {ENV_TOKEN_REFUSED}",
                    err,
                )
                self.assertNotIn(self.P, err)

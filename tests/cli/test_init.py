"""Tests for `semanticly init` and the branch list it prints.

Every run drives the real file in process against `fakes.FakeMount`, which
answers `list_repos` over `/mcp`, the exchange at `/mcp/cli-token` and the
three `/v1` routes `init` reads and writes. The keychain is
`fakes.keychain_shim` on `PATH`. A TTY run swaps stdin and stdout for streams
that report a terminal, which is the only thing the CLI asks of them.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import contract
import fakes
from test_ingest import (
    LOGIN_REMEDY,
    MINT_LIMITED,
    MINT_SIGNED_OUT,
    floor_lines,
    floor_refused_lines,
)
from test_resolve import ORG_DEFAULT, USERNAME, DefaultTestCase
from test_semanticly import REPO_ROOT, CliTestCase, cli

UNSCOPED_SECRET = "slt_unscoped_00112233445566778899aabbccdd"
REPO_SECRET = "slt_repo_fedcba9876543210fedcba98765432"
CI_SECRET = "slt_ci_0123456789"
OLD_SECRET = "slt_repo_old_00112233445566778899aabbcc"
# A repository token the server no longer takes, held beside a mint stop.
STALE_SECRET = "slt_repo_stale_00112233445566778899aabbcc"

GUIDANCE = (
    "a team of agents on one project should share one branch; give an untrusted "
    "or external writer its own."
)
CLAUDE_CODE_CLIENT_ID = "https://claude.ai/oauth/claude-code-client-metadata"
TERMINAL_SENTENCE = "The branch list needs `semanticly init` or `semanticly login` in a terminal."
CONSOLE = "http://console.test"

# §5.5's blocks `ac-cli-init-heading`, `ac-cli-init-reader`, `ac-cli-init-unreadable` and
# `ac-cli-init-none`, and `BRANCH_READER` as `login` prints it. `{repo}` is `org/slug`.
INIT_HEADING = "Repositories you can read or write to"
INIT_READER = (
    "You read `{repo}` and do not write there. This project now recalls from it, and "
    "nothing is uploaded from it. You have no branch there."
)
INIT_UNREADABLE = "You cannot read `{repo}`, so `init` cannot bind it."
INIT_NONE = "You can read no repository, so `init` has nothing to bind."
BRANCH_READER = (
    "You read {repo} and do not write there, so you have no branch and nothing is uploaded."
)
# The fix round's Q3: the console line after BRANCH_READER, true for a reader. The text is the owner's.
READER_LINK = "See your connections at {console}/settings/connections."

EXPIRED_REFUSAL = "semanticly: 401 token_expired \N{EM DASH} The token has expired."
BRANCHES_PATH = "/v1/repos/acme/support/branches"
BINDING_PATH = "/v1/repos/acme/support/binding"
CLIENT_BINDING_PATH = "/v1/repos/acme/support/client-binding"
# The plan writes the route as `…/provision`, beside `binding` and `client-binding`.
PROVISION_PATH = "/v1/repos/acme/support/provision"

REPOS = {
    "repos": [
        {
            "repo": "acme/support",
            "org": "acme",
            "slug": "support",
            "level": "write",
            "description": "",
        },
        {"repo": "acme/docs", "org": "acme", "slug": "docs", "level": "read", "description": ""},
        {"repo": "beta/ops", "org": "beta", "slug": "ops", "level": "admin", "description": ""},
    ]
}


def stamp(when: datetime) -> str:
    """`when` as the route writes it, RFC 3339 in UTC."""

    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def branch_rows(now: datetime) -> list[dict]:
    """The route's answer, in the order it sorts, never `main` or `agents/system/`."""

    return [
        {
            "name": "agents/team/shared",
            "bound_connections": 3,
            "last_write_at": stamp(now - timedelta(hours=3, minutes=1)),
            "bound": False,
        },
        {
            "name": "agents/tester/claude-code",
            "bound_connections": 1,
            "last_write_at": stamp(now - timedelta(days=2, minutes=1)),
            "bound": True,
        },
        {
            "name": "agents/kim/codex",
            "bound_connections": 0,
            "last_write_at": stamp(now - timedelta(minutes=5, seconds=10)),
            "bound": False,
        },
        {"name": "agents/x/idle", "bound_connections": 0, "last_write_at": None, "bound": False},
    ]


EXPECTED_ROWS = [
    "  1. agents/team/shared",
    "     shared by 3 connections · last write 3h ago",
    "  2. agents/tester/claude-code",
    "     shared by 1 connection · last write 2d ago · bound",
    "  3. agents/kim/codex",
    "     no connections · last write 5m ago",
    "  4. agents/x/idle",
    "     no connections · no writes yet",
]


# The rows of a new server's list, which put `init`'s first row ahead of these.
EXPECTED_ROWS_AFTER_FIRST = [
    "  2. agents/team/shared",
    "     shared by 3 connections · last write 3h ago",
    "  3. agents/tester/claude-code",
    "     shared by 1 connection · last write 2d ago · bound",
    "  4. agents/kim/codex",
    "     no connections · last write 5m ago",
    "  5. agents/x/idle",
    "     no connections · no writes yet",
]


def provision_bound(branch: str = "agents/tester") -> dict:
    """The `200` of `POST …/provision`, which the CLI reads for `branch` alone."""

    return fakes.http_answer(200, {"repo": "acme/support", "branch": branch})


def provision_pending(seconds: float = 0.05) -> dict:
    """The `202`, with the interval at the top level beside any other key."""

    return fakes.http_answer(202, {"retry_after_seconds": seconds})


def provision_route(plain: list[dict], connector: list[dict] | None = None):
    """A script value answering `POST …/provision` from two queues.

    A body that holds `client_id` takes the connector's queue and any other
    body the plain one. Each queue answers in order and its last entry answers
    every call after it.
    """

    plain, connector = list(plain), list(connector or [provision_bound()])

    def answer(body):
        queue = connector if isinstance(body, dict) and "client_id" in body else plain
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return answer


def bound_answer(branch: str) -> dict:
    return fakes.http_answer(
        200,
        {
            "repo": "acme/support",
            "branch": branch,
            "bound_by": "tester",
            "bound_at": "2026-11-07T12:00:00Z",
        },
    )


class Terminal(io.StringIO):
    """A stream that reports a terminal."""

    def isatty(self) -> bool:
        return True


class InterruptedTerminal(Terminal):
    """A terminal whose every read raises KeyboardInterrupt, as Ctrl-C at a prompt does."""

    def readline(self, *args) -> str:
        raise KeyboardInterrupt


class InitTestCase(CliTestCase):
    def setUp(self):
        super().setUp()
        self.shim = self.install_keychain()

    def mount(self, **overrides) -> fakes.FakeMount:
        """A mount answering every route `init` takes, SEMANTICLY_TOKEN unset."""

        script = {
            "list_repos": fakes.tool_result("", REPOS),
            "POST /mcp/cli-token": fakes.http_answer(
                201,
                {
                    "token": REPO_SECRET,
                    "token_id": "tok-1",
                    "repo": "acme/support",
                    "scopes": ["read", "write"],
                    "level": "write",
                    "expires_at": "2027-02-05T12:00:00Z",
                    "console_url": CONSOLE,
                    "username": "tester",
                },
            ),
            f"GET {BRANCHES_PATH}": fakes.http_answer(
                200, {"branches": branch_rows(datetime.now(timezone.utc))}
            ),
            f"PUT {BINDING_PATH}": bound_answer("agents/tester/claude-code"),
            f"PUT {CLIENT_BINDING_PATH}": bound_answer("agents/tester/claude-code"),
            **overrides,
        }
        mount = fakes.FakeMount(script)
        self.addCleanup(mount.close)
        os.environ["SEMANTICLY_API_URL"] = mount.url
        os.environ.pop("SEMANTICLY_TOKEN", None)
        return mount

    def sign_in(self, *, repo_token: bool) -> None:
        """What `login` leaves behind, the unscoped token and the console keys."""

        cli.keychain_set("*", UNSCOPED_SECRET)
        if repo_token:
            cli.keychain_set("acme/support", REPO_SECRET)
        cli.write_config({"console_url": CONSOLE, "username": "tester"})

    def keychain_writes(self) -> list[dict]:
        return [c for c in self.shim.calls() if c["argv"][:1] in (["-i"], ["store"])]

    def run_tty(
        self, argv, typed: str = "", *, stdin: io.StringIO | None = None
    ) -> tuple[int, str, str]:
        """`main` with a terminal on stdin and stdout, `typed` as the person's input."""

        out, err = Terminal(), io.StringIO()
        self.tty_out = out
        real = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = stdin or Terminal(typed), out
        try:
            with contextlib.redirect_stderr(err):
                code = cli.main(argv)
        finally:
            sys.stdin, sys.stdout = real
        return code, out.getvalue(), err.getvalue()

    def marker(self):
        return self.project / ".semanticly"

    def expired_answer(self) -> dict:
        return fakes.http_answer(
            401, {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}
        )

    @staticmethod
    def said(err: str) -> list[str]:
        """The `semanticly` lines of stderr, without a 3.15 `ResourceWarning`."""

        return [line for line in err.splitlines() if line.startswith("semanticly")]

    def requests_to(self, mount: fakes.FakeMount, method: str, path: str) -> list[dict]:
        return [r for r in mount.requests if r["method"] == method and r["path"] == path]

    @staticmethod
    def sent(mount: fakes.FakeMount) -> list[str]:
        """What the run asked for, in order. A tool call is its name, and any other request its route."""

        labels = []
        for request in mount.requests:
            body = request["body"] or {}
            if request["path"] == "/mcp":
                if body.get("method") == "tools/call":
                    labels.append(body["params"]["name"])
            else:
                labels.append(f"{request['method']} {request['path']}")
        return labels

    def puts(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["method"] == "PUT"]

    def provisions(self, mount: fakes.FakeMount) -> list[dict]:
        return [r for r in mount.requests if r["path"].endswith("/provision")]

    def new_server(self, *, provision=None, **overrides) -> fakes.FakeMount:
        """A mount whose `list_repos` carries `resolved`, as a server with this round does."""

        return self.mount(
            **{
                "list_repos": fakes.repos_answer(REPOS["repos"], None),
                f"POST {PROVISION_PATH}": provision or provision_route([provision_bound()]),
                **overrides,
            }
        )


# --- the branch list --------------------------------------------------


class BranchListTests(InitTestCase):
    def render(self, rows, now) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.print_branch_list(rows, now=now)
        return out.getvalue()

    def test_the_rows_print_in_the_routes_order_with_their_mono_lines(self):
        """Drives `print_branch_list` over every mono form and `bound`."""

        now = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
        lines = self.render(branch_rows(now), now).splitlines()
        self.assertEqual(lines[1:], EXPECTED_ROWS)

    def test_the_guidance_sentence_comes_first_byte_for_byte(self):
        now = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(cli.GUIDANCE, GUIDANCE)
        self.assertEqual(self.render(branch_rows(now), now).splitlines()[0], GUIDANCE)
        self.assertEqual(
            self.render([], now),
            GUIDANCE + "\n",
            "a repository with no bindable branch shows the sentence alone",
        )

    def test_a_non_numeric_sharing_count_prints_no_sharing_clause(self):
        """Drives `mono_line` → `sharing_phrase` over a count the route never sends."""

        now = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {
                "name": "agents/x/odd",
                "bound_connections": "many",
                "last_write_at": stamp(now - timedelta(hours=3, minutes=1)),
            }
        ]
        self.assertEqual(
            self.render(rows, now).splitlines()[1:], ["  1. agents/x/odd", "     last write 3h ago"]
        )


# --- `init` with a TTY -------------------------------------------


class InteractiveInitTests(InitTestCase):
    def test_a_tty_run_writes_semanticly_and_both_bindings(self):
        """Drives `cmd_init` → `init_interactive` → `bind_both` over both PUT routes."""

        mount = self.mount()
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init"], typed="1\n2\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), "acme/support\n")
        self.assertIn("  1. acme/support", out)
        self.assertIn("  2. acme/docs · read", out, "a repository held at read is listed")
        self.assertIn("  3. beta/ops", out)
        for row in EXPECTED_ROWS:
            self.assertIn(row, out)
        self.assertIn(f"{CONSOLE}/acme/support/branches", out)
        self.assertIn("agents/tester/claude-code", out)

        binding = self.requests_to(mount, "PUT", BINDING_PATH)
        client = self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)
        self.assertEqual([r["body"] for r in binding], [{"branch": "agents/tester/claude-code"}])
        self.assertEqual(
            [r["body"] for r in client],
            [
                {
                    "client_id": CLAUDE_CODE_CLIENT_ID,
                    "branch": "agents/tester/claude-code",
                    "replace": True,
                }
            ],
        )
        self.assertEqual(cli.CLAUDE_CODE_CLIENT_ID, CLAUDE_CODE_CLIENT_ID)
        for request in [*binding, *client, *self.requests_to(mount, "GET", BRANCHES_PATH)]:
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        listing = [r for r in mount.requests if (r["body"] or {}).get("method") == "tools/call"]
        self.assertEqual(listing[0]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(
            self.requests_to(mount, "POST", "/mcp/cli-token"),
            [],
            "a held repository token is not minted again",
        )

    def test_a_tty_run_mints_the_repositorys_token_when_none_is_held(self):
        """Drives `init_interactive`'s mint over `POST /mcp/cli-token` into the keychain."""

        mount = self.mount()
        self.sign_in(repo_token=False)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        mints = self.requests_to(mount, "POST", "/mcp/cli-token")
        self.assertEqual([r["body"] for r in mints], [{"repo": "acme/support"}])
        self.assertEqual(mints[0]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        self.assertEqual(self.shim.entries()[("semanticly", f"{host}:acme/support")], REPO_SECRET)
        for request in self.puts(mount):
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        self.assertEqual(
            [r["body"]["branch"] for r in self.puts(mount)],
            ["agents/team/shared", "agents/team/shared"],
        )

    def test_init_in_a_terminal_clears_the_stop_a_refused_capture_mint_left(self):
        """F3. A capture mint the server refused with a 403 writes a stop, and `init` clears it."""

        mount = self.mount()
        refused = fakes.http_answer(
            403,
            {"error": {"code": "insufficient_level", "message": "You hold read on acme/support."}},
        )
        mount.script["POST /mcp/cli-token"] = [refused, mount.script["POST /mcp/cli-token"]]
        self.sign_in(repo_token=False)
        self.marker().write_text("acme/support\n", encoding="utf-8")
        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        stop = self.home / "mint-stop.json"
        account = f"{os.environ['SEMANTICLY_API_URL'].removeprefix('http://')}:acme/support"

        code, _, err = self.run_cli(
            ["ingest", "--repo", "acme/support", "--kind", "document", "--file", str(document)]
        )
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertTrue(
            stop.exists() and account in stop.read_text(encoding="utf-8"),
            "the refused capture mint left no stop",
        )

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertTrue(
            not stop.exists() or account not in stop.read_text(encoding="utf-8"),
            "`init` in a terminal left the stop standing",
        )

    def test_init_in_a_terminal_over_a_stop_beside_a_stored_token_mints_clears_the_stop_and_capture_uploads(
        self,
    ):
        """H2. Drives `init_interactive`'s token lookup with a mint stop standing beside a held token.

        A `401` on session start's provision call leaves such a stop, so the
        held token is one the server no longer takes.
        """

        accepted = {
            "id": "ib_1",
            "repo": "acme/support",
            "branch": "agents/team/shared",
            "accepted_through": "doc",
            "status": "queued",
            "note": "queued",
        }
        mount = self.mount(ingest=fakes.tool_result("Accepted.", accepted))
        self.sign_in(repo_token=False)
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        account = f"{host}:acme/support"
        self.shim.put("semanticly", account, STALE_SECRET)
        stop = self.home / "mint-stop.json"
        stop.write_text(json.dumps({"stops": {account: {"written_at": 1.0}}}), encoding="utf-8")

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        mints = self.requests_to(mount, "POST", "/mcp/cli-token")
        self.assertEqual(
            [r["body"] for r in mints],
            [{"repo": "acme/support"}],
            "`init` used the token the stop stood beside",
        )
        self.assertEqual(self.shim.entries()[("semanticly", account)], REPO_SECRET)
        self.assertTrue(
            not stop.exists() or account not in stop.read_text(encoding="utf-8"),
            "`init` in a terminal left the stop standing",
        )
        for request in self.puts(mount):
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")

        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        mount.requests.clear()
        code, _, err = self.run_cli(
            ["ingest", "--repo", "acme/support", "--kind", "document", "--file", str(document)]
        )
        self.assertEqual(code, 0, err)
        uploads = [
            r
            for r in mount.requests
            if (r["body"] or {}).get("method") == "tools/call"
            and r["body"]["params"]["name"] == "ingest"
        ]
        self.assertEqual(
            [r["headers"]["authorization"] for r in uploads], [f"Bearer {REPO_SECRET}"]
        )
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])

    def test_init_in_a_terminal_re_mints_when_the_held_token_expired(self):
        """C-257. Drives `init_interactive`'s `list_branches` over a `401 token_expired`.

        The held token is replaced by one mint under the sign-in token, the
        listing goes once more under the new token, and `init` reaches the
        branch prompt and binds under it.
        """

        expired = fakes.http_answer(
            401, {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}
        )
        branches = fakes.http_answer(200, {"branches": branch_rows(datetime.now(timezone.utc))})
        mount = self.mount(**{f"GET {BRANCHES_PATH}": [expired, branches]})
        self.sign_in(repo_token=False)
        cli.keychain_set("acme/support", OLD_SECRET)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        mints = self.requests_to(mount, "POST", "/mcp/cli-token")
        self.assertEqual(
            [r["body"] for r in mints],
            [{"repo": "acme/support"}],
            "the expired token was not replaced by exactly one mint",
        )
        self.assertEqual(mints[0]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        listings = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(
            [r["headers"]["authorization"] for r in listings],
            [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"],
        )
        for row in EXPECTED_ROWS:
            self.assertIn(row, out)
        self.assertEqual(self.marker().read_text(encoding="utf-8"), "acme/support\n")
        for request in self.puts(mount):
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        self.assertEqual(self.shim.entries()[("semanticly", f"{host}:acme/support")], REPO_SECRET)

    def test_init_in_a_terminal_keeps_a_token_minted_within_the_floor_and_relays_the_expiry(self):
        """Section 5.2, the floor. Drives `list_branches` refused `token_expired` for a token recorded a minute old."""

        expired = fakes.http_answer(
            401, {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}
        )
        mount = self.mount(**{f"GET {BRANCHES_PATH}": expired})
        self.sign_in(repo_token=False)
        cli.keychain_set("acme/support", OLD_SECRET)
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        account = f"{host}:acme/support"
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 60}}), encoding="utf-8"
        )

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_API, err)
        said = self.said(err)
        self.assertEqual(len(said), 2, err)
        self.assertEqual(said[0], EXPIRED_REFUSAL)
        self.assertIn(
            said[1], floor_lines("acme/support", 60, 62), "the floor's line is not the last"
        )
        self.assertFalse((self.home / "mint-stop.json").exists(), "the floor wrote a stop")
        self.assertEqual(
            self.requests_to(mount, "POST", "/mcp/cli-token"),
            [],
            "a mint was sent inside the floor",
        )
        self.assertEqual(self.shim.deletes(), [], "the token was deleted inside the floor")
        self.assertEqual(self.shim.entries()[("semanticly", account)], OLD_SECRET)
        self.assertEqual(len(self.requests_to(mount, "GET", BRANCHES_PATH)), 1)
        self.assertFalse(self.marker().exists())

    def test_init_in_a_terminal_requests_one_new_token_for_a_listing_refused_missing_scope_inside_the_floor(
        self,
    ):
        """A52. Drives `list_branches` refused `missing_scope` for a token recorded a minute old.

        The run requests one new token whatever the floor says, sends the listing again under
        it and goes on to the binding. No line of the run is `FLOOR_REFUSED_LINE`.
        """

        refused = fakes.http_answer(
            403,
            {"error": {"code": "missing_scope", "message": "This token lacks the `write` scope."}},
        )
        branches = fakes.http_answer(200, {"branches": branch_rows(datetime.now(timezone.utc))})
        mount = self.mount(**{f"GET {BRANCHES_PATH}": [refused, branches]})
        self.sign_in(repo_token=False)
        cli.keychain_set("acme/support", OLD_SECRET)
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        account = f"{host}:acme/support"
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: time.time() - 60}}), encoding="utf-8"
        )

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
        self.assertEqual(
            [r["headers"]["authorization"] for r in self.requests_to(mount, "GET", BRANCHES_PATH)],
            [f"Bearer {OLD_SECRET}", f"Bearer {REPO_SECRET}"],
        )
        self.assertEqual(self.shim.entries()[("semanticly", account)], REPO_SECRET)
        self.assertEqual(
            [line for line in self.said(err) if line in floor_refused_lines("acme/support", 0, 70)],
            [],
            err,
        )
        self.assertTrue(self.marker().exists())

    def test_a_listing_refused_twice_ends_on_the_floors_line_after_one_mint(self):
        """G-l. Drives `init_interactive`'s second listing under the token `init` stored seconds before.

        Both listings are refused `token_expired`, so one mint goes and no
        third token is requested. The refusal holds no remedy and the floor's
        line comes last. A first listing under a token `init` itself requested,
        with none held before, is the same case.
        """

        cases = {"a token held before": True, "no token held before": False}
        for name, held in cases.items():
            with self.subTest(case=name):
                self.marker().unlink(missing_ok=True)
                mount = self.mount(**{f"GET {BRANCHES_PATH}": self.expired_answer()})
                self.sign_in(repo_token=False)
                if held:
                    cli.keychain_set("acme/support", OLD_SECRET)

                code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

                self.assertEqual(code, cli.EXIT_API, err)
                said = self.said(err)
                self.assertEqual(len(said), 2, err)
                self.assertEqual(said[0], EXPIRED_REFUSAL)
                self.assertIn(said[1], floor_lines("acme/support", 0, 2))
                self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
                self.assertEqual(
                    len(self.requests_to(mount, "GET", BRANCHES_PATH)), 2 if held else 1
                )
                self.assertFalse(self.marker().exists())
                self.assertFalse((self.home / "mint-stop.json").exists())

    def test_init_with_no_repo_flag_re_mints_an_expired_token_and_goes_on_to_the_branch_prompt(
        self,
    ):
        """G-m. Drives C-257's run with the repository picked at the prompt, and again under a file."""

        for name in ("the repository picked at the prompt", "a file naming the repository"):
            with self.subTest(case=name):
                self.marker().unlink(missing_ok=True)
                if name.startswith("a file"):
                    self.marker().write_text("acme/support\n", encoding="utf-8")
                branches = fakes.http_answer(
                    200, {"branches": branch_rows(datetime.now(timezone.utc))}
                )
                mount = self.mount(**{f"GET {BRANCHES_PATH}": [self.expired_answer(), branches]})
                self.sign_in(repo_token=False)
                cli.keychain_set("acme/support", OLD_SECRET)

                code, out, err = self.run_tty(["init"], typed="1\n1\n")

                self.assertEqual(code, 0, err)
                mints = self.requests_to(mount, "POST", "/mcp/cli-token")
                self.assertEqual([r["body"] for r in mints], [{"repo": "acme/support"}])
                self.assertEqual(len(self.requests_to(mount, "GET", BRANCHES_PATH)), 2)
                self.assertIn("Branch", out)
                self.assertEqual(self.marker().read_text(encoding="utf-8"), "acme/support\n")

    def test_a_later_call_of_init_follows_the_four_cases_for_a_token_held_before_and_none_for_a_stored_one(
        self,
    ):
        """G-q. Drives `init_interactive`'s binding call, refused `token_expired`.

        A token the run stored needs no remedy. A token held before the run
        needs none in a project whose file names the repository, because a
        hook's run replaces it. With `--repo` for a repository on no road, the
        remedy stays.
        """

        cases = {
            "a token the run stored": (False, False, f"{EXPIRED_REFUSAL}"),
            "a token held before, a file names it": (True, True, f"{EXPIRED_REFUSAL}"),
            "a token held before, no road": (True, False, f"{EXPIRED_REFUSAL} {LOGIN_REMEDY}"),
        }
        for name, (held, filed, expected) in cases.items():
            with self.subTest(case=name):
                self.marker().unlink(missing_ok=True)
                if filed:
                    self.marker().write_text("acme/support\n", encoding="utf-8")
                self.mount(**{f"PUT {BINDING_PATH}": self.expired_answer()})
                self.sign_in(repo_token=held)

                code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err), [expected], err)

    def test_a_repo_flag_naming_no_readable_row_is_refused(self):
        """C-270. Drives `init_interactive`'s preselect against the rows `list_repos` returned.

        A repository absent from the list is refused with `ac-cli-init-unreadable` and sends
        no mint. A list with no row at all gives `ac-cli-init-none`. A `read` row is no
        longer refused (C-268).
        """

        cases = {
            "a repository absent from the list": (
                REPOS,
                ["init", "--repo", "acme/hidden"],
                INIT_UNREADABLE.format(repo="acme/hidden"),
            ),
            "an empty list": ({"repos": []}, ["init"], INIT_NONE),
            "an empty list and --repo": (
                {"repos": []},
                ["init", "--repo", "acme/hidden"],
                INIT_NONE,
            ),
        }
        for name, (listing, argv, line) in cases.items():
            with self.subTest(case=name):
                mount = self.mount(list_repos=fakes.tool_result("", listing))
                self.sign_in(repo_token=False)

                code, out, err = self.run_tty(argv, typed="1\n")

                self.assertEqual(code, cli.EXIT_USAGE, err)
                self.assertEqual(self.said(err), [f"semanticly: {line}"], err)
                self.assertFalse(self.marker().exists())
                self.assertEqual(
                    self.sent(mount), ["list_repos"], "a request other than the list went out"
                )

    def test_a_reserved_branch_relays_branch_reserved(self):
        """Drives `bind_both`'s first PUT into a refusal that stops the second."""

        sentence = "Branch names under `agents/system/` are reserved."
        mount = self.mount(
            **{
                f"PUT {BINDING_PATH}": fakes.http_answer(
                    422, {"error": {"code": "branch_reserved", "message": sentence}}
                )
            }
        )
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_API)
        self.assertIn("422 branch_reserved", err)
        self.assertIn(sentence, err)
        self.assertEqual(self.requests_to(mount, "PUT", CLIENT_BINDING_PATH), [])
        self.assertFalse(self.marker().exists(), "a refused binding writes no .semanticly")

    def test_a_refusal_from_the_branches_route_binds_nothing(self):
        """Drives the branch list's refusal through `init_interactive`."""

        sentence = "This needs write on acme/support."
        mount = self.mount(
            **{
                f"GET {BRANCHES_PATH}": fakes.http_answer(
                    403, {"error": {"code": "insufficient_level", "message": sentence}}
                )
            }
        )
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_API)
        self.assertIn(sentence, err)
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists(), "a refused branch list writes no .semanticly")

    def test_a_non_ascii_digit_is_refused_and_binds_nothing(self):
        """Drives `read_choice` → `choice_index` over a superscript two."""

        mount = self.mount()
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="\u00b2\n")

        self.assertEqual(code, cli.EXIT_USAGE, err)
        self.assertIn("is not a number from 1 to 4, so nothing was bound.", err)
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists(), "a refused answer writes no .semanticly")

    def test_end_of_input_at_the_branch_prompt_binds_nothing_and_writes_no_semanticly(self):
        """Drives `prompt_choice`'s EOFError arm at the branch prompt."""

        mount = self.mount()
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="")

        self.assertEqual(code, cli.EXIT_USAGE, err)
        self.assertIn("No choice was read, so nothing was bound.", err)
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists())

    def test_an_interrupt_at_the_branch_prompt_writes_no_semanticly(self):
        """Drives `input` raising KeyboardInterrupt at the branch prompt out of `main`."""

        mount = self.mount()
        self.sign_in(repo_token=True)

        with self.assertRaises(KeyboardInterrupt):
            self.run_tty(["init", "--repo", "acme/support"], stdin=InterruptedTerminal())

        self.assertEqual(
            len(self.requests_to(mount, "GET", BRANCHES_PATH)),
            1,
            "the interrupt comes at the branch prompt, after the list",
        )
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists())

    def test_a_bad_branch_answer_leaves_an_existing_semanticly_byte_for_byte(self):
        """Drives a refused answer over a `.semanticly` that names another repository."""

        before = b"beta/ops\r\n"
        self.marker().write_bytes(before)
        mount = self.mount()
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="x\n")

        self.assertEqual(code, cli.EXIT_USAGE, err)
        self.assertIn("is not a number from 1 to 4, so nothing was bound.", err)
        self.assertEqual(self.puts(mount), [])
        self.assertEqual(self.marker().read_bytes(), before)

    def test_a_refused_mint_writes_no_semanticly(self):
        """Drives `mint_repo_token` into a refusal of `POST /mcp/cli-token`."""

        sentence = "This needs write on acme/support."
        mount = self.mount(
            **{
                "POST /mcp/cli-token": fakes.http_answer(
                    403, {"error": {"code": "insufficient_level", "message": sentence}}
                )
            }
        )
        self.sign_in(repo_token=False)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_API, err)
        self.assertIn(sentence, err)
        self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
        self.assertEqual(self.requests_to(mount, "GET", BRANCHES_PATH), [])
        self.assertFalse(self.marker().exists())

    def test_an_old_server_with_no_branches_prints_the_create_hint_and_writes_no_semanticly(self):
        """Drives `init_interactive`'s return when there is no row to pick."""

        mount = self.mount(**{f"GET {BRANCHES_PATH}": fakes.http_answer(200, {"branches": []})})
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"])

        self.assertEqual(code, 0, err)
        self.assertIn(
            "No branch fits? Create `agents/tester/claude-code` at "
            f"{CONSOLE}/acme/support/branches, then run `semanticly init` again.",
            out,
        )
        self.assertNotIn("Branch [", out)
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists(), "nothing was bound, so no .semanticly")

    def test_a_successful_bind_writes_semanticly_only_after_both_puts(self):
        """Drives `bind_both` with each PUT noting whether `.semanticly` exists yet."""

        seen = {}

        def noting(key):
            def answer(body):
                seen[key] = self.marker().exists()
                return bound_answer(body["branch"])

            return answer

        self.mount(
            **{
                f"PUT {BINDING_PATH}": noting("binding"),
                f"PUT {CLIENT_BINDING_PATH}": noting("client-binding"),
            }
        )
        self.sign_in(repo_token=True)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            seen,
            {"binding": False, "client-binding": False},
            "no .semanticly exists while either PUT is in flight",
        )
        self.assertEqual(self.marker().read_bytes(), b"acme/support\n")

    def test_a_repository_name_outside_the_file_rule_is_refused_before_any_mint(self):
        """Drives `init_interactive`'s name check ahead of `POST /mcp/cli-token`."""

        rows = [
            {
                "repo": "Acme/Support",
                "org": "Acme",
                "slug": "Support",
                "level": "write",
                "description": "",
            }
        ]
        mount = self.mount(list_repos=fakes.tool_result("", {"repos": rows}))
        self.sign_in(repo_token=False)

        code, _, err = self.run_tty(["init", "--repo", "Acme/Support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_USAGE, err)
        self.assertIn("`Acme/Support` is not org/slug", err)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assertEqual([r for r in mount.requests if r["path"].startswith("/v1/")], [])
        self.assertFalse(self.marker().exists())

    def test_init_never_names_main_or_agents_system(self):
        """Drives the choice over the route's rows, and nothing past them binds."""

        mount = self.mount()
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="5\n")

        self.assertEqual(code, cli.EXIT_USAGE, "a number past the route's rows is refused")
        numbered = [
            line.split(". ", 1)[1]
            for line in out.splitlines()
            if line.startswith("  ") and line.strip()[:1].isdigit()
        ]
        self.assertEqual(numbered, [row["name"] for row in branch_rows(datetime.now(timezone.utc))])
        self.assertNotIn("main", numbered)
        self.assertNotIn("agents/system/", out)
        self.assertEqual(self.puts(mount), [])


# --- `init` read-only ---------------------------------------------


class ReadOnlyInitTests(InitTestCase):
    def test_a_read_only_run_writes_and_binds_nothing(self):
        """Drives `cmd_init` → `init_read_only` with the repository's token held."""

        mount = self.mount()
        self.sign_in(repo_token=True)
        writes_before = len(self.keychain_writes())

        code, out, err = self.run_cli(["init", "--repo", "acme/support"])

        self.assertEqual(code, 0, err)
        self.assertFalse(self.marker().exists())
        self.assertEqual(len(self.keychain_writes()), writes_before)
        self.assertEqual(self.puts(mount), [])
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assertEqual(out.splitlines()[0], INIT_HEADING)
        self.assertIn("  1. acme/support · write", out.splitlines())
        self.assertIn("  2. acme/docs · read", out.splitlines())
        self.assertIn("  3. beta/ops · admin", out.splitlines())
        self.assertIn(GUIDANCE, out)
        for row in EXPECTED_ROWS:
            self.assertIn(row, out)
        self.assertIn(f"{CONSOLE}/acme/support/connections", out)
        self.assertLess(out.index(GUIDANCE), out.index(f"{CONSOLE}/acme/support/connections"))

    def test_a_read_only_run_without_the_repos_token_prints_the_terminal_sentence(self):
        """Drives `init_read_only`'s arm for a repository the keychain holds no token for."""

        mount = self.mount()
        self.sign_in(repo_token=False)
        self.marker().write_text("acme/support\n", encoding="utf-8")

        code, out, err = self.run_cli(["init"])

        self.assertEqual(code, 0, err)
        self.assertIn(TERMINAL_SENTENCE, out)
        self.assertNotIn(GUIDANCE, out)
        self.assertIn(f"{CONSOLE}/acme/support/connections", out)
        self.assertEqual(self.requests_to(mount, "GET", BRANCHES_PATH), [])
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])

    def test_a_listing_refused_with_no_terminal_keeps_the_remedy_on_no_road_and_drops_it_under_a_file(
        self,
    ):
        """G-u. Drives `init_read_only`'s listing, refused `token_expired`, with and without a file.

        With `--repo` for a repository on no road no run replaces the token,
        so the remedy stays. In a project whose file names the repository the
        next hook run does, so it holds none.
        """

        cases = {
            "no road": (False, f"{EXPIRED_REFUSAL} {LOGIN_REMEDY}"),
            "a file names the repository": (True, EXPIRED_REFUSAL),
        }
        for name, (filed, expected) in cases.items():
            with self.subTest(case=name):
                self.marker().unlink(missing_ok=True)
                if filed:
                    self.marker().write_text("acme/support\n", encoding="utf-8")
                self.mount(**{f"GET {BRANCHES_PATH}": self.expired_answer()})
                self.sign_in(repo_token=True)

                code, _, err = self.run_cli(["init", "--repo", "acme/support"])

                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(self.said(err), [expected], err)

    def test_semanticly_token_forces_the_read_only_run(self):
        """Drives `cmd_init`'s choice with a terminal on both streams."""

        mount = self.mount()
        self.sign_in(repo_token=False)
        os.environ["SEMANTICLY_TOKEN"] = CI_SECRET

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n1\n")

        self.assertEqual(code, 0, err)
        self.assertFalse(self.marker().exists())
        self.assertEqual(self.puts(mount), [])
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        listing = [r for r in mount.requests if (r["body"] or {}).get("method") == "tools/call"]
        self.assertEqual(listing[0]["headers"]["authorization"], f"Bearer {CI_SECRET}")
        [branches] = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(branches["headers"]["authorization"], f"Bearer {CI_SECRET}")
        self.assertIn(GUIDANCE, out)
        self.assertIn(f"{CONSOLE}/acme/support/connections", out)


class ReaderInitTests(InitTestCase):
    """Task 7, §5.5. A person who reads a repository and does not write there binds it with `init`."""

    DOCS = "acme/docs"

    def reader_mount(self, **overrides) -> fakes.FakeMount:
        """A mount whose mint answers a `read` token for `acme/docs`."""

        mint = fakes.http_answer(
            201,
            {
                "token": REPO_SECRET,
                "token_id": "tok-2",
                "repo": self.DOCS,
                "scopes": ["read"],
                "level": "read",
                "expires_at": "2027-02-05T12:00:00Z",
                "console_url": CONSOLE,
                "username": "tester",
            },
        )
        # The route is served so that a branch request shows in `sent`, not as a missing route.
        branches = fakes.http_answer(200, {"branches": branch_rows(datetime.now(timezone.utc))})
        return self.mount(
            **{
                "POST /mcp/cli-token": mint,
                "GET /v1/repos/acme/docs/branches": branches,
                **overrides,
            }
        )

    def account(self) -> tuple[str, str]:
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        return ("semanticly", f"{host}:{self.DOCS}")

    def test_init_lists_every_readable_repository_with_its_level(self):
        """C-269. Drives `print_repo_rows` for a terminal run and a run with no terminal.

        The heading is `ac-cli-init-heading`, and each row ends with its level.
        """

        rows = ["  1. acme/support · write", "  2. acme/docs · read", "  3. beta/ops · admin"]
        for name in ("a terminal", "no terminal"):
            with self.subTest(run=name):
                mount = self.reader_mount()
                self.sign_in(repo_token=False)
                self.marker().unlink(missing_ok=True)
                if name == "a terminal":
                    code, out, err = self.run_tty(["init"], typed="2\n")
                else:
                    code, out, err = self.run_cli(["init"])
                lines = out.splitlines()
                self.assertEqual(lines[0], INIT_HEADING)
                self.assertEqual(lines[1:4], rows)
                self.assertNotIn("Repositories you can write to", out)
                self.assertEqual(code, 0, err)

    def test_init_in_a_terminal_binds_a_reader_and_creates_no_branch(self):
        """C-268. Drives `init_interactive` for a `read` row, picked and named by `--repo`.

        One mint goes under the sign-in token, its token is stored, `.semanticly` names the
        repository, and `ac-cli-init-reader` is printed. The requests are the list and the
        mint alone, so no branch list, provision or binding request is sent.
        """

        for name, argv, typed in (
            ("picked", ["init"], "2\n"),
            ("named", ["init", "--repo", self.DOCS], ""),
        ):
            with self.subTest(how=name):
                mount = self.reader_mount()
                self.sign_in(repo_token=False)
                self.marker().unlink(missing_ok=True)
                self.shim.forget(*self.account())

                code, out, err = self.run_tty(argv, typed=typed)

                self.assertEqual(code, 0, err)
                # The terminal echoes no Enter, so the line follows the prompt on its own line.
                self.assertEqual(
                    out.splitlines()[-1].split("Repository [1-3]: ")[-1],
                    INIT_READER.format(repo=self.DOCS),
                )
                self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{self.DOCS}\n")
                self.assertEqual(self.sent(mount), ["list_repos", "POST /mcp/cli-token"])
                [mint] = self.requests_to(mount, "POST", "/mcp/cli-token")
                self.assertEqual(mint["body"], {"repo": self.DOCS})
                self.assertEqual(mint["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
                self.assertEqual(self.shim.entries()[self.account()], REPO_SECRET)
                self.assertEqual(self.said(err), [])

    def test_a_reader_bound_by_init_sends_no_remember_before_any_recall(self):
        """Release step 1, privacy-auditor's M1. Drives `init_interactive`'s `record_level`.

        `ac-cli-init-reader` says nothing is uploaded, so the level `init` read
        from the list is stored before the file, and a `remember` under the
        file is held with no request before any recall has run.
        """

        mount = self.reader_mount()
        self.sign_in(repo_token=False)
        self.marker().unlink(missing_ok=True)
        self.shim.forget(*self.account())
        code, _, err = self.run_tty(["init", "--repo", self.DOCS], typed="")
        self.assertEqual(code, 0, err)
        before = len(mount.requests)

        code, out, err = self.run_cli(["remember", "A fact."])

        self.assertEqual((code, out), (cli.EXIT_USAGE, ""), err)
        self.assertEqual(
            err,
            f"semanticly: You read `{self.DOCS}` and do not write there, so nothing was sent.\n",
        )
        self.assertEqual(mount.requests[before:], [])

    def test_a_reader_whose_mint_is_refused_gets_no_file_and_no_reader_line(self):
        """Task 7's done-check. Drives `init_interactive` for a `read` row whose mint is answered `503`.

        `.semanticly` is written only after the mint is stored.
        """

        mount = self.reader_mount(
            **{
                "POST /mcp/cli-token": fakes.http_answer(
                    503, {"error": {"code": "unavailable", "message": "Try again."}}
                )
            }
        )
        self.sign_in(repo_token=False)

        code, out, err = self.run_tty(["init", "--repo", self.DOCS])

        self.assertNotEqual(code, 0)
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "POST", "/mcp/cli-token")],
            [{"repo": self.DOCS}],
            "no mint was sent for the row",
        )
        self.assertFalse(self.marker().exists())
        self.assertNotIn("recalls from it", out)
        self.assertEqual(self.sent(mount), ["list_repos", "POST /mcp/cli-token"])

    def test_the_reader_file_is_written_only_after_the_minted_token_is_stored(self):
        """Task 7's done-check. Drives `init_interactive` with `write_semanticly` intercepted.

        When the write is reached the keychain already holds the minted token. When the store
        fails the write is never reached, no file exists and no reader line prints.
        """

        reached: list[dict] = []
        real = cli.write_semanticly

        def intercept(repo: str) -> None:
            reached.append(dict(self.shim.entries()))
            real(repo)

        for name in ("the store works", "the store fails"):
            with self.subTest(case=name), mock.patch.object(cli, "write_semanticly", intercept):
                reached.clear()
                self.reader_mount()
                self.sign_in(repo_token=False)
                self.marker().unlink(missing_ok=True)
                self.shim.forget(*self.account())
                self.shim.refuse_store(name == "the store fails")
                self.addCleanup(self.shim.refuse_store, False)

                code, out, err = self.run_tty(["init", "--repo", self.DOCS])

                if name == "the store works":
                    self.assertEqual(code, 0, err)
                    self.assertEqual(len(reached), 1, "the file was not written, or twice")
                    self.assertEqual(
                        reached[0].get(self.account()),
                        REPO_SECRET,
                        "the file was written before the token was stored",
                    )
                    self.assertTrue(self.marker().exists())
                else:
                    self.assertNotEqual(code, 0)
                    self.assertEqual(reached, [], "the file's write was reached")
                    self.assertFalse(self.marker().exists())
                    self.assertNotIn("recalls from it", out)

    def plant_refusal(self, age: float) -> None:
        """The reader's token is held, minted `age` seconds ago, and a record of its refusal stands."""

        cli.keychain_set(self.DOCS, OLD_SECRET)
        host = os.environ["SEMANTICLY_API_URL"].removeprefix("http://")
        account = f"{host}:{self.DOCS}"
        minted = time.time() - age
        (self.home / "mint-times.json").write_text(
            json.dumps({"minted": {account: minted}}), encoding="utf-8"
        )
        name = hashlib.sha256(account.encode()).hexdigest()[:32]
        (self.home / "refused").mkdir(exist_ok=True)
        self.refusal_file = self.home / "refused" / f"{name}.json"
        self.refusal_file.write_text(
            json.dumps(
                {
                    "account": account,
                    "minted": minted,
                    "code": "missing_scope",
                    "carried": True,
                    "at": time.time(),
                }
            ),
            encoding="utf-8",
        )

    def test_a_reader_whose_token_is_held_sends_the_list_alone_and_binds(self):
        """Task 7's done-check, a reader with the token already held.

        `init` mints only where the keychain holds none, so the run sends `list_repos` and
        nothing else, prints `ac-cli-init-reader` and writes `.semanticly`. No request goes
        under the held token.
        """

        mount = self.reader_mount()
        self.sign_in(repo_token=False)
        cli.keychain_set(self.DOCS, REPO_SECRET)

        code, out, err = self.run_tty(["init", "--repo", self.DOCS])

        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent(mount), ["list_repos"])
        self.assertEqual(
            out.splitlines()[-1].split("Repository [1-3]: ")[-1], INIT_READER.format(repo=self.DOCS)
        )
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{self.DOCS}\n")
        self.assertEqual(self.said(err), [])
        for request in mount.requests:
            self.assertNotEqual(request["headers"].get("authorization"), f"Bearer {REPO_SECRET}")

    def test_a_reader_whose_held_token_has_a_standing_refusal_record_gets_one_new_token_and_binds(
        self,
    ):
        """Task 7's done-check, a reader whose held token a record names, minted over an hour ago.

        The token counts as not held, so the run sends `list_repos` and one mint and nothing
        else. It prints `ac-cli-init-reader`, writes `.semanticly` after the new token is
        stored, and sends nothing under the old token. The store deletes the record.
        """

        mount = self.reader_mount()
        self.sign_in(repo_token=False)
        self.plant_refusal(7200)

        code, out, err = self.run_tty(["init", "--repo", self.DOCS])

        self.assertEqual(code, 0, err)
        self.assertEqual(self.sent(mount), ["list_repos", "POST /mcp/cli-token"])
        [mint] = self.requests_to(mount, "POST", "/mcp/cli-token")
        self.assertEqual(mint["body"], {"repo": self.DOCS})
        self.assertEqual(
            out.splitlines()[-1].split("Repository [1-3]: ")[-1], INIT_READER.format(repo=self.DOCS)
        )
        self.assertEqual(self.marker().read_text(encoding="utf-8"), f"{self.DOCS}\n")
        self.assertEqual(self.shim.entries()[self.account()], REPO_SECRET)
        self.assertFalse(self.refusal_file.exists(), "the store left the record")
        for request in mount.requests:
            self.assertNotEqual(request["headers"].get("authorization"), f"Bearer {OLD_SECRET}")

    def test_a_reader_whose_held_token_is_refused_inside_the_floor_gets_the_held_line_and_no_file(
        self,
    ):
        """Task 7's done-check, a reader whose record names a token minted a minute ago.

        The run sends `list_repos` alone, prints `ac-cli-refused-held`, writes no
        `.semanticly` and prints no reader line.
        """

        mount = self.reader_mount()
        self.sign_in(repo_token=False)
        self.plant_refusal(60)

        code, out, err = self.run_tty(["init", "--repo", self.DOCS])

        self.assertEqual(code, 1, err)
        self.assertEqual(self.sent(mount), ["list_repos"])
        self.assertIn(
            "semanticly: Semantic.ly refused the token this computer holds for "
            f"`{self.DOCS}`, so nothing was sent.",
            err,
        )
        self.assertFalse(self.marker().exists())
        self.assertNotIn("recalls from it", out)

    def test_a_read_only_run_for_a_reader_prints_the_reader_line(self):
        """C-271. Drives `init_read_only` in a project bound to a `read` repository.

        The level comes from the `list_repos` row. `BRANCH_READER` stands in place of the
        branch list, whether or not the keychain holds the repository's token, and no
        branch request is sent. The settings connections link follows it, as the last line.
        """

        for name, held in (("the token is held", True), ("no token is held", False)):
            with self.subTest(case=name):
                mount = self.reader_mount()
                self.sign_in(repo_token=False)
                self.marker().write_text(f"{self.DOCS}\n", encoding="utf-8")
                if held:
                    cli.keychain_set(self.DOCS, REPO_SECRET)
                else:
                    self.shim.forget(*self.account())

                code, out, err = self.run_cli(["init"])

                self.assertEqual(code, 0, err)
                lines = out.splitlines()
                self.assertIn(BRANCH_READER.format(repo=self.DOCS), lines)
                at = lines.index(BRANCH_READER.format(repo=self.DOCS))
                self.assertEqual(
                    lines[at + 1 :],
                    [READER_LINK.format(console=CONSOLE)],
                    "the reader's console line does not follow BRANCH_READER",
                )
                self.assertNotIn("Bind a connection", out)
                self.assertNotIn(TERMINAL_SENTENCE, out)
                self.assertEqual(
                    self.sent(mount), ["list_repos"], "a branch or mint request went out"
                )


class InitMintWaitAndSignedOutTests(InitTestCase):
    """Task 4, §5.3 steps 5 and 12. `init` mints through a wait and never through an open `signed_out`."""

    def host(self) -> str:
        return os.environ["SEMANTICLY_API_URL"].removeprefix("http://")

    def plant_open(self) -> None:
        now = time.time()
        (self.home / "conditions.json").write_text(
            json.dumps(
                {
                    "open": {
                        self.host(): {
                            "signed_out": {"opened_at": now, "told_at": None, "read_at": now}
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    def entry_stands(self) -> bool:
        try:
            state = json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        scope = (state.get("open") or {}).get(self.host())
        return isinstance(scope, dict) and isinstance(scope.get("signed_out"), dict)

    def test_login_closes_signed_out_and_init_does_not_mint_through_it(self):
        """C-343, the `init` half. With the entry open and no token held, `init` sends its read and no mint.

        It prints `ac-cli-mint-signed-out` with the chosen repository, exits 1,
        writes no `.semanticly`, sends no branch request and leaves the entry
        open. Where the listing was refused `token_expired` and the re-mint is
        next, the listing's refusal prints first with no remedy and the line
        is last. With a usable token, `init` sends no mint and goes on.
        """

        line = MINT_SIGNED_OUT.format(repo="acme/support")
        with self.subTest(case="no token held"):
            mount = self.mount()
            self.sign_in(repo_token=False)
            self.plant_open()
            code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
            self.assertEqual(code, 1, err)
            self.assertEqual(self.said(err)[-1], line)
            self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
            self.assertEqual(self.requests_to(mount, "GET", BRANCHES_PATH), [])
            self.assertEqual(self.puts(mount), [])
            self.assertFalse(self.marker().exists())
            self.assertTrue(self.entry_stands(), "`init` closed the entry")
        with self.subTest(case="a listing refused token_expired"):
            mount = self.mount(**{f"GET {BRANCHES_PATH}": self.expired_answer()})
            self.sign_in(repo_token=False)
            cli.keychain_set("acme/support", OLD_SECRET)
            self.plant_open()
            code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
            self.assertEqual(code, 1, err)
            said = self.said(err)
            self.assertEqual(said[0], EXPIRED_REFUSAL)
            self.assertEqual(said[-1], line)
            self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
            self.assertFalse(self.marker().exists())
        with self.subTest(case="a usable token"):
            mount = self.mount()
            self.sign_in(repo_token=True)
            self.plant_open()
            code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
            self.assertEqual(code, 0, err)
            self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
            self.assertEqual(self.marker().read_text(encoding="utf-8"), "acme/support\n")

    def test_a_list_read_refused_401_in_init_opens_no_signed_out_entry(self):
        """C-342, by the owner's "D151: no". Drives `init`'s `list_repos` read refused `401`.

        It prints the refusal with the remedy and sends no mint. Only a mint
        refused `401` opens the entry.
        """

        mount = self.mount(
            initialize=fakes.http_answer(
                401, {"error": {"code": "invalid_token", "message": "The sign-in is refused."}}
            )
        )
        self.sign_in(repo_token=False)
        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
        self.assertNotEqual(code, 0, err)
        self.assertIn(LOGIN_REMEDY, err)
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])
        self.assertFalse(self.entry_stands(), "a list read opened `signed_out`")

    def test_login_and_init_in_a_terminal_mint_through_a_wait(self):
        """C-265, the `init` half. `init` sends its mint while a wait stands, and a `429` ends on `ac-cli-mint-limited`."""

        with self.subTest(case="a wait stands"):
            mount = self.mount()
            self.sign_in(repo_token=False)
            (self.home / "mint-times.json").write_text(
                json.dumps({"wait": {f"{self.host()}:*": time.time() + 600}}), encoding="utf-8"
            )
            code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
            self.assertEqual(code, 0, err)
            self.assertEqual(len(self.requests_to(mount, "POST", "/mcp/cli-token")), 1)
            left = json.loads((self.home / "mint-times.json").read_text(encoding="utf-8"))
            self.assertEqual(left.get("wait", {}), {}, "the wait stands after a success")
        with self.subTest(case="a 429"):
            self.marker().unlink(missing_ok=True)
            limited = fakes.http_answer(
                429,
                {
                    "error": {"code": "rate_limited", "message": "Too many tokens."},
                    "retry_after_seconds": 120,
                },
                {"Retry-After": "120"},
            )
            self.mount(**{"POST /mcp/cli-token": limited})
            self.sign_in(repo_token=False)
            code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")
            self.assertNotEqual(code, 0, err)
            self.assertIn("429 rate_limited", err)
            self.assertIn(MINT_LIMITED.format(minutes=2), err)


# --- `init` against a server with this round -----------------------------


class NewServerInitTests(InitTestCase):
    def test_a_new_server_lists_a_branch_of_your_own_first(self):
        """Drives `init_interactive`'s list on a `list_repos` body that holds `resolved`."""

        self.new_server()
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        start = lines.index(GUIDANCE)
        self.assertEqual(
            lines[start + 1 : start + 10],
            [f"  1. {contract.OWN_BRANCH_ROW}", *EXPECTED_ROWS_AFTER_FIRST],
            "the first row has no mono line, and the route's rows follow it",
        )
        self.assertIn("Branch [1-5]: ", out, "the prompt counts the first row")

    def test_picking_the_first_row_provisions_both_connections_and_prints_the_branch_line(self):
        """Drives `init_interactive` → `provision_both` over both calls and one `202`."""

        mount = self.new_server(
            provision=provision_route([provision_pending(), provision_bound("agents/tester")])
        )
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        calls = self.provisions(mount)
        plain = [r for r in calls if r["body"] == {}]
        connector = [r for r in calls if (r["body"] or {}).get("client_id")]
        self.assertEqual(len(plain), 2, "the `{}` call goes again after its `202`")
        self.assertGreaterEqual(len(connector), 1)
        self.assertEqual({r["body"]["client_id"] for r in connector}, {CLAUDE_CODE_CLIENT_ID})
        for request in calls:
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        self.assertTrue(
            out.splitlines()[-1].endswith("Your branch on acme/support is agents/tester."),
            out.splitlines()[-1],
        )
        self.assertEqual(self.puts(mount), [], "no binding call goes with row 1")

    def test_the_prompt_shows_when_the_repository_has_no_branch(self):
        """Drives `init_interactive` past the early return an empty list used to take."""

        self.new_server(**{f"GET {BRANCHES_PATH}": fakes.http_answer(200, {"branches": []})})
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertIn(f"  1. {contract.OWN_BRANCH_ROW}", out)
        self.assertIn("Branch [1-1]: ", out)

    def test_picking_an_existing_branch_on_a_new_server_binds_both_through_put(self):
        """Drives `init_interactive` → `bind_both` with the first row ahead of the list."""

        mount = self.new_server()
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
            [{"branch": "agents/team/shared"}],
        )
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)],
            [{"client_id": CLAUDE_CODE_CLIENT_ID, "branch": "agents/team/shared", "replace": True}],
        )
        self.assertEqual(self.provisions(mount), [])
        self.assertEqual(
            out.splitlines()[-1].split("Branch [1-5]: ")[-1],
            "Bound the CLI and Claude Code to agents/team/shared on acme/support.",
        )

    def test_a_connector_bound_to_another_branch_is_moved_by_replace(self):
        """Drives `bind_connector` over a `409 already_bound` server, as at the pin.

        The server answers `already_bound` to a body without `"replace": true`
        (`client_bind.go` at one-shot `9e9f4d34`), so `init` would bind the CLI
        and exit 1 with the connector left on its old branch and no `.semanticly`.
        """

        def client_binding(body):
            if body.get("replace") is True:
                return bound_answer(body["branch"])
            return fakes.client_binding_already_bound("agents/tester/old")

        mount = self.new_server(**{f"PUT {CLIENT_BINDING_PATH}": client_binding})
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertNotIn("already_bound", out + err)
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)],
            [{"client_id": CLAUDE_CODE_CLIENT_ID, "branch": "agents/team/shared", "replace": True}],
        )
        self.assertEqual(self.marker().read_text(encoding="utf-8"), "acme/support\n")

    def test_a_read_only_run_prints_no_first_row_and_provisions_nothing(self):
        """Drives `init_read_only` against a server with this round."""

        mount = self.new_server()
        self.sign_in(repo_token=True)

        code, out, err = self.run_cli(["init", "--repo", "acme/support"])

        self.assertEqual(code, 0, err)
        self.assertNotIn(contract.OWN_BRANCH_ROW, out)
        lines = out.splitlines()
        start = lines.index(GUIDANCE)
        self.assertEqual(
            lines[start + 1 : start + 9],
            EXPECTED_ROWS,
            "the numbering starts at the route's first row",
        )
        self.assertEqual(self.provisions(mount), [])
        self.assertEqual(self.puts(mount), [])
        self.assertEqual(self.requests_to(mount, "POST", "/mcp/cli-token"), [])

    def test_provisioning_unavailable_prompts_again_over_the_existing_branches(self):
        """Drives `init_interactive`'s fallback on a `404` with no envelope for row 1."""

        mount = self.new_server(
            provision=provision_route([fakes.http_answer(404, text="404 page not found")])
        )
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n1\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            [l for l in err.splitlines() if l.startswith("semanticly")],
            [],
            "the fallback adds no string",
        )
        self.assertIn("Branch [1-5]: ", out, "the first prompt counts row 1")
        after_first_prompt = out.split("Branch [1-5]: ", 1)[1]
        self.assertIn(
            "Branch [1-4]: ",
            after_first_prompt,
            "the prompt comes again over the existing branches alone",
        )
        self.assertNotIn(contract.OWN_BRANCH_ROW, after_first_prompt)
        self.assertNotIn("Your branch on", out)
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
            [{"branch": "agents/team/shared"}],
        )
        self.assertEqual(len(self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)), 1)

    def test_provisioning_unavailable_with_no_branches_binds_nothing_and_writes_no_semanticly(self):
        """Drives `init_interactive`'s `print_nothing_bound` arm after a bare `404`."""

        mount = self.new_server(
            provision=provision_route([fakes.http_answer(404, text="404 page not found")]),
            **{f"GET {BRANCHES_PATH}": fakes.http_answer(200, {"branches": []})},
        )
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(
            out.splitlines()[-1].split("Branch [1-1]: ")[-1],
            f"Nothing was bound. Create or choose a branch at {CONSOLE}/acme/support/branches.",
        )
        self.assertEqual(self.puts(mount), [])
        self.assertFalse(self.marker().exists())

    def test_each_settled_provision_outcome_writes_semanticly_after_its_line(self):
        """Drives `provision_both` to Bound, Pending and Failed, each ending in `.semanticly`."""

        url = "https://app.semantic.ly/acme/support/connections"
        sentence = contract.REFUSALS["no_branch"]["texts"]["cli"].format(
            org="acme", slug="support", url=url
        )
        cases = (
            (
                "bound",
                [provision_bound("agents/tester")],
                cli.BRANCH_BOUND.format(repo="acme/support", branch="agents/tester"),
            ),
            ("pending", [provision_pending(0.05)], cli.BRANCH_PENDING.format(repo="acme/support")),
            (
                "failed",
                [
                    fakes.http_answer(
                        422,
                        {"error": {"code": "no_branch", "message": sentence, "console_url": url}},
                    )
                ],
                cli.BRANCH_FAILED.format(repo="acme/support", url=url),
            ),
        )
        for name, plain, line in cases:
            with self.subTest(outcome=name):
                self.marker().unlink(missing_ok=True)
                route, seen = provision_route(plain), []

                def noting(body, route=route, seen=seen):
                    seen.append(self.marker().exists())
                    return route(body)

                self.new_server(provision=noting)
                self.sign_in(repo_token=True)

                with mock.patch.object(cli, "PROVISION_WAIT", 0.3):
                    code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

                self.assertEqual(code, 0, err)
                self.assertTrue(out.splitlines()[-1].endswith(line), out.splitlines()[-1])
                self.assertTrue(seen)
                self.assertNotIn(True, seen, "no .semanticly exists while a provision call is out")
                self.assertEqual(self.marker().read_bytes(), b"acme/support\n")

    def test_an_old_server_is_never_sent_a_provision_request(self):
        """Drives `init_interactive` against a `list_repos` body with no `resolved` key."""

        mount = self.mount(**{f"POST {PROVISION_PATH}": provision_route([provision_bound()])})
        self.sign_in(repo_token=True)

        code, out, err = self.run_tty(["init", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertNotIn(contract.OWN_BRANCH_ROW, out)
        self.assertIn("Branch [1-4]: ", out)
        for row in EXPECTED_ROWS:
            self.assertIn(row, out)
        self.assertEqual(self.provisions(mount), [])
        self.assertEqual(
            [r["body"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
            [{"branch": "agents/tester/claude-code"}],
        )


# --- the connections link with no named repository -------------------------


class ConnectionsLinkTests(DefaultTestCase):
    def test_read_only_init_with_no_named_repository_prints_the_connections_link(self):
        """C-161: drives `init_read_only` with no `--repo` and no `.semanticly` file."""

        console = "https://app.example"
        link = f"Bind a connection to a branch at {console}/settings/connections."
        cases = (
            ("neither", None, False, [link]),
            ("an announced default", ORG_DEFAULT, True, [link]),
            ("an unannounced default", ORG_DEFAULT, False, [TERMINAL_SENTENCE, link]),
        )
        for name, resolved, announced, tail in cases:
            with self.subTest(case=name):
                mount = self.start_mount(resolved=resolved)
                self.write_console(console)
                if announced:
                    self.announce(mount)

                code, out, err = self.run_cli(["init"])

                self.assertEqual(code, 0, err)
                lines = out.splitlines()
                self.assertEqual(lines[-len(tail) :], tail)
                self.assertLess(
                    lines.index("  1. acme/support · write"),
                    lines.index(link),
                    "the link follows the writable repositories",
                )
                self.assertEqual(self.tool_names(mount), ["list_repos"])
                self.assertEqual(
                    [r for r in mount.requests if r["path"] != "/mcp"],
                    [],
                    "the link adds no request",
                )

        with self.subTest(case="no console_url"):
            self.start_mount(resolved=None)
            self.write_console("")
            code, out, err = self.run_cli(["init"])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                out.splitlines()[-1], "Bind a connection to a branch at /settings/connections."
            )

        with self.subTest(case="a .semanticly file"):
            self.start_mount(resolved=None, repo_token=False)
            self.write_console(console)
            marker = self.project / ".semanticly"
            marker.write_text("acme/support\n", encoding="utf-8")
            self.addCleanup(marker.unlink, missing_ok=True)
            code, out, err = self.run_cli(["init"])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                out.splitlines()[-1],
                f"Bind a connection to a branch at {console}/acme/support/connections.",
            )
            self.assertNotIn("/settings/connections", out)

    def write_console(self, console: str) -> None:
        """The `config.json` `login` leaves, with `console` as its `console_url`."""

        (self.home / "config.json").write_text(
            json.dumps({"username": USERNAME, "console_url": console}), encoding="utf-8"
        )

"""Tests for `semanticly login`.

Every run drives the real file in process. `fakes.FakeMount` answers the
protected resource document, the exchange at `/mcp/cli-token` and the `/v1`
routes. `fakes.FakeAuthKit` answers discovery, registration, the authorize
redirect and a token endpoint that checks PKCE. BROWSER names
`fakes.browser_script`, which follows the authorize redirect to the CLI's
loopback, so no real browser opens. The keychain is `fakes.keychain_shim`.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import pty
import re
import signal
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import contract
import fakes
from test_init import (
    BINDING_PATH,
    BRANCHES_PATH,
    CI_SECRET,
    CLAUDE_CODE_CLIENT_ID,
    CLIENT_BINDING_PATH,
    CONSOLE,
    EXPECTED_ROWS,
    GUIDANCE,
    PROVISION_PATH,
    REPO_SECRET,
    REPOS,
    UNSCOPED_SECRET,
    InitTestCase,
    branch_rows,
    provision_bound,
    provision_pending,
    provision_route,
)
from test_ingest import LOGIN_REMEDY, MINT_LIMITED, MINT_SIGNED_OUT
from test_resolve import MEMBER_DEFAULT, NOT_ANNOUNCED, ORG_DEFAULT, SCOPE_REFUSED
from test_semanticly import CLI_PATH, cli

JWT = "eyJhbGciOiJSUzI1NiIsImtpZCI6ImsxIn0.eyJzdWIiOiJ1c2VyXzAxIn0.c2lnbmF0dXJlLWJ5dGVz"
CLI_TOKEN_PATH = "/mcp/cli-token"
RESOURCE_DOC_PATH = "/.well-known/oauth-protected-resource/mcp"

# Seconds a stalled keychain store sleeps, past every wait in the lock tests.
STALLED_STORE = 30

_browser_dir: TemporaryDirectory | None = None
_previous_browser: str | None = None


def setUpModule():
    """BROWSER names the fake for the whole module.

    `webbrowser` reads BROWSER once per process, so the path stays fixed and
    each test points the script's log somewhere of its own.
    """

    global _browser_dir, _previous_browser
    _browser_dir = TemporaryDirectory()
    _previous_browser = os.environ.get("BROWSER")
    browser = str(fakes.browser_script(Path(_browser_dir.name)))
    os.environ["BROWSER"] = browser
    webbrowser._tryorder = None
    resolved = getattr(webbrowser.get(), "name", None)
    if resolved != browser:
        raise RuntimeError(f"webbrowser resolves to {resolved!r}, not the fake browser")


def tearDownModule():
    if _previous_browser is None:
        os.environ.pop("BROWSER", None)
    else:
        os.environ["BROWSER"] = _previous_browser
    if _browser_dir is not None:
        _browser_dir.cleanup()


def unscoped_answer() -> dict:
    return fakes.http_answer(
        201,
        {
            "token": UNSCOPED_SECRET,
            "token_id": "tok-0",
            "repo": None,
            "scopes": ["read"],
            "level": None,
            "expires_at": "2027-02-05T12:00:00Z",
            "console_url": CONSOLE,
            "username": "tester",
        },
    )


def repo_answer(level: str = "write") -> dict:
    scopes = ["read"] if level == "read" else ["read", "write"]
    return fakes.http_answer(
        201,
        {
            "token": REPO_SECRET,
            "token_id": "tok-1",
            "repo": "acme/support",
            "scopes": scopes,
            "level": level,
            "expires_at": "2027-02-05T12:00:00Z",
            "console_url": CONSOLE,
            "username": "tester",
        },
    )


# The strings below are the plan's own (§5.48, §5.49 and §5.91 row 27), so
# `contract.py` does not hold them.
MEMORY_LINE = (
    "- The project and feedback entries in Claude Code's own memory directory are "
    "uploaded to {org}/{slug} too, from every project in which a session runs."
)
CAPTURE_LINE = (
    '- Set "capture": false in ~/.semanticly/config.json to stop these uploads. '
    "Recall keeps running."
)
TOKEN_SET_LINE = (
    "semanticly: SEMANTICLY_TOKEN is set, so `login` recorded nothing for this "
    "default. The person can run `semanticly login` in a terminal with "
    "SEMANTICLY_TOKEN unset."
)
OPENING = "Opening your browser to sign in. If it does not open, visit:"
NO_TERMINAL_LINE = (
    "semanticly: this run has no terminal, so `login` recorded nothing for this "
    "default, and the default stays off. The person can run `semanticly login` "
    "in their own terminal, outside Claude Code."
)
NO_BIND_LINE = (
    "semanticly: this run has no terminal, so `login` bound nothing for {repo}. The "
    "person can run `semanticly login --repo {repo}` in their own terminal, outside "
    "Claude Code."
)
ANNOUNCED_AT = "%Y-%m-%dT%H:%M:%SZ"


def default_rows(level: str = "write") -> list[dict]:
    """The rows `list_repos` answers, the default's first and one more repository."""

    return [
        {
            "repo": "acme/support",
            "org": "acme",
            "slug": "support",
            "level": level,
            "description": "",
        },
        {"repo": "beta/ops", "org": "beta", "slug": "ops", "level": "write", "description": ""},
    ]


def statements(level: str = "write", basis: str = "org_default") -> list[str]:
    """The lines `login` prints before a branch line, as the contract and the plan pin them."""

    phrase = contract.CLIENT_PHRASES[basis].format(org="acme")
    lines = contract.STATEMENTS_READ if level == "read" else contract.STATEMENTS_WRITE
    fields = {"username": "tester", "org": "acme", "slug": "support", "basis phrase": phrase}
    shown = [line.format(**fields) for line in lines]
    if level != "read":
        shown += [MEMORY_LINE.format(**fields), CAPTURE_LINE]
    return shown


def branch_line(kind: str, **fields: str) -> str:
    return contract.BRANCH_LINES[kind].format(org="acme", slug="support", **fields)


def tool_calls(mount: fakes.FakeMount) -> list[dict]:
    return [
        {**r["body"]["params"], "bearer": r["headers"]["authorization"]}
        for r in mount.requests
        if (r["body"] or {}).get("method") == "tools/call"
    ]


def sequence(mount: fakes.FakeMount) -> list[str]:
    """What `login` asked the mount for, in order, without the MCP plumbing."""

    labels = []
    for request in mount.requests:
        body, path = request["body"], request["path"]
        if path == "/mcp":
            if (body or {}).get("method") == "tools/call":
                labels.append(f"tool {body['params']['name']}")
        elif path == "/mcp/cli-token":
            labels.append("mint unscoped" if body is None else f"mint {body['repo']}")
        elif path.endswith("/provision"):
            labels.append(f"provision {json.dumps(body)}")
        elif not path.startswith("/.well-known/"):
            labels.append(f"{request['method']} {path}")
    return labels


def s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class LoginTestCase(InitTestCase):
    def setUp(self):
        super().setUp()
        self.browser_log = self.home.parent / f"{self.home.name}-browser.jsonl"
        self.addCleanup(self.browser_log.unlink, missing_ok=True)
        os.environ["FAKE_BROWSER_LOG"] = str(self.browser_log)
        self.addCleanup(os.environ.pop, "FAKE_BROWSER_LOG", None)

    def authkit(self, **kwargs) -> fakes.FakeAuthKit:
        authkit = fakes.FakeAuthKit(JWT, **kwargs)
        self.addCleanup(authkit.close)
        return authkit

    def login_mount(
        self, authkit: fakes.FakeAuthKit, *, mints=None, **overrides
    ) -> fakes.FakeMount:
        """A mount serving the resource document and the exchange, then `init`'s routes."""

        mount = self.mount(
            **{
                f"POST {CLI_TOKEN_PATH}": mints or [unscoped_answer(), repo_answer()],
                **overrides,
            }
        )
        mount.script[f"GET {RESOURCE_DOC_PATH}"] = fakes.http_answer(
            200,
            {
                "resource": mount.url + "/mcp",
                "authorization_servers": [authkit.url],
                "bearer_methods_supported": ["header"],
            },
        )
        return mount

    def host(self) -> str:
        return os.environ["SEMANTICLY_API_URL"].removeprefix("http://")

    def signin_banner(self) -> str:
        """The two lines the sign-in prints before `login`'s own output."""

        return f"{OPENING}\n  {self.browsed()[-1]}\n"

    def announced(self) -> dict | None:
        """`announced.json` parsed, or None while the file is absent."""

        try:
            return json.loads((self.home / "announced.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def browsed(self) -> list[str]:
        try:
            lines = self.browser_log.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line)["url"] for line in lines]

    def config(self) -> dict:
        return json.loads((self.home / "config.json").read_text(encoding="utf-8"))


class LoginTests(LoginTestCase):
    def test_login_stores_the_unscoped_token_and_writes_its_config_keys(self):
        """Drives `cmd_login` → `authkit_sign_in` → `exchange` → `store_login`, then the lookup."""

        authkit = self.authkit()
        mount = self.login_mount(authkit)
        cli.write_config({"prompt_recall": False})

        started = time.time()
        code, out, err = self.run_cli(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(
            out,
            self.signin_banner() + "Signed in as tester.\n",
            "the line names no host, and nothing follows it",
        )
        mints = self.requests_to(mount, "POST", CLI_TOKEN_PATH)
        self.assertEqual(len(mints), 1, "no repository was named, so one mint")
        self.assertEqual(mints[0]["headers"]["authorization"], f"Bearer {JWT}")
        self.assertIsNone(mints[0]["body"], "the unscoped mint carries an empty body")
        self.assertEqual(self.shim.entries(), {("semanticly", f"{self.host()}:*"): UNSCOPED_SECRET})
        config = self.config()

        # C-353: `login` also writes `signed_in`, a map from this host to the time it succeeded.

        signed_in = config.pop("signed_in", None)
        self.assertEqual(list(signed_in or {}), [self.host()])
        self.assertGreaterEqual(signed_in[self.host()], started)
        self.assertEqual(
            config,
            {
                "api_url": mount.url,
                "console_url": CONSOLE,
                "username": "tester",
                "prompt_recall": False,
            },
        )
        [lookup] = tool_calls(mount)
        self.assertEqual((lookup["name"], lookup["arguments"]), ("list_repos", {}))
        self.assertEqual(lookup["bearer"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(self.puts(mount), [])
        self.assertEqual([r for r in mount.requests if r["path"].endswith("/provision")], [])

    def test_the_authorize_request_carries_pkce_s256_state_and_resource(self):
        """Drives `register_client`, `pkce_pair`, the authorize URL and `redeem_code`."""

        authkit = self.authkit()
        mount = self.login_mount(authkit)

        code, out, err = self.run_cli(["login"])

        self.assertEqual(code, 0, err)
        resource = mount.url + "/mcp"
        [registration] = authkit.requests_to("/oauth2/register")
        self.assertEqual(registration["json"]["token_endpoint_auth_method"], "none")
        [redirect_uri] = registration["json"]["redirect_uris"]
        self.assertNotIn("authorization", registration["headers"])

        [authorize] = authkit.requests_to("/oauth2/authorize")
        query = authorize["query"]
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["client_id"], fakes.FAKE_CLIENT_ID)
        self.assertEqual(query["redirect_uri"], redirect_uri)
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(query["resource"], resource)
        self.assertGreaterEqual(len(query["state"]), 32)

        [token] = authkit.requests_to("/oauth2/token")
        form = token["form"]
        self.assertEqual(form["grant_type"], "authorization_code")
        self.assertEqual(form["code"], fakes.FAKE_CODE)
        self.assertEqual(form["resource"], resource)
        self.assertEqual(form["redirect_uri"], redirect_uri)
        self.assertEqual(s256(form["code_verifier"]), query["code_challenge"])
        self.assertNotIn("authorization", token["headers"])

        [opened] = self.browsed()
        self.assertTrue(opened.startswith(authkit.url + "/oauth2/authorize?"))
        self.assertIn(opened, out, "the URL is printed as well as opened")

    def test_a_mismatched_state_is_refused_and_stores_nothing(self):
        """Drives `LoopbackReceiver`'s state check through `cmd_login`."""

        authkit = self.authkit(state_override="forged-state")
        mount = self.login_mount(authkit)

        code, _, err = self.run_cli(["login"])

        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("state", err)
        self.assertEqual(authkit.requests_to("/oauth2/token"), [], "no code is redeemed")
        self.assertEqual(self.requests_to(mount, "POST", CLI_TOKEN_PATH), [])
        self.assertEqual(self.shim.entries(), {})
        self.assertFalse((self.home / "config.json").exists())

    def test_the_loopback_binds_127_0_0_1(self):
        """Drives `LoopbackReceiver` directly, then the redirect `login` registers."""

        receiver = cli.LoopbackReceiver()
        try:
            host, port = receiver.server.server_address[:2]
            self.assertEqual(host, "127.0.0.1")
            self.assertGreater(port, 0)
            self.assertEqual(receiver.redirect_uri, f"http://127.0.0.1:{port}/callback")
        finally:
            receiver.close()

        authkit = self.authkit()
        self.login_mount(authkit)
        code, _, err = self.run_cli(["login"])
        self.assertEqual(code, 0, err)
        [registration] = authkit.requests_to("/oauth2/register")
        [redirect_uri] = registration["json"]["redirect_uris"]
        self.assertEqual(urllib.parse.urlsplit(redirect_uri).hostname, "127.0.0.1")

    def test_the_loopback_binds_with_no_reverse_lookup(self):
        """Drives `LoopbackReceiver` with `socket.getfqdn` refused.

        A reverse lookup of 127.0.0.1 can stall for many seconds, as it does
        on some macOS hosts, before the browser opens.
        """

        with mock.patch("socket.getfqdn", side_effect=AssertionError("getfqdn was called")):
            receiver = cli.LoopbackReceiver()
        try:
            self.assertEqual(receiver.server.server_address[0], "127.0.0.1")
        finally:
            receiver.close()

    def test_the_fake_browser_is_the_one_webbrowser_opens(self):
        """Pins the module setup, so a stdlib change cannot reach a real browser."""

        self.assertEqual(webbrowser.get().name, os.environ["BROWSER"])

    def test_the_loopback_gives_up_after_its_timeout(self):
        """Drives `LoopbackReceiver.wait` past its deadline with no callback."""

        receiver = cli.LoopbackReceiver(timeout=0.2)
        try:
            with self.assertRaises(cli.CliError) as caught:
                receiver.wait("s")
        finally:
            receiver.close()
        self.assertIn("did not finish", str(caught.exception))

    def test_no_keychain_refuses_before_opening_the_browser(self):
        """Drives `cmd_login`'s first check with no keychain tool on PATH."""

        for tool in fakes.KEYCHAIN_TOOLS:
            (self.tools / tool).unlink()
        authkit = self.authkit()
        mount = self.login_mount(authkit)

        code, _, err = self.run_cli(["login"])

        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn(cli.NO_KEYCHAIN, err)
        self.assertEqual(self.browsed(), [])
        self.assertEqual(authkit.requests, [])
        self.assertEqual(mount.requests, [])

    def test_the_jwt_is_never_written_anywhere(self):
        """Drives a whole login with a repository, then reads every file it could touch."""

        authkit = self.authkit()
        self.login_mount(authkit)

        code, out, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertNotIn(JWT, out + err)
        for root in (self.home, self.tools):
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(
                        JWT,
                        path.read_text(encoding="utf-8", errors="replace"),
                        f"{path} holds the JWT",
                    )
        self.assertNotIn(JWT, json.dumps(self.shim.calls()))
        self.assertNotIn(JWT, self.shim.entries().values())


class LoginWithRepoTests(LoginTestCase):
    def test_login_with_a_repo_mints_lists_and_binds_the_choice(self):
        """Drives `login_repo` → `mint_repo_token` → `choose_branch` → `bind_cli`."""

        authkit = self.authkit()
        mount = self.login_mount(authkit)

        code, out, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        mints = self.requests_to(mount, "POST", CLI_TOKEN_PATH)
        self.assertEqual([m["body"] for m in mints], [None, {"repo": "acme/support"}])
        self.assertEqual(mints[1]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(
            self.shim.entries()[("semanticly", f"{self.host()}:acme/support")], REPO_SECRET
        )
        [listing] = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(listing["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        self.assertIn(GUIDANCE, out)
        self.assertIn(f"{CONSOLE}/acme/support/branches", out)
        [binding] = self.requests_to(mount, "PUT", BINDING_PATH)
        self.assertEqual(binding["body"], {"branch": "agents/tester/claude-code"})
        self.assertEqual(binding["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        self.assertEqual(
            self.requests_to(mount, "PUT", CLIENT_BINDING_PATH),
            [],
            "login binds the CLI's connection alone",
        )

    def test_a_token_expired_on_the_listing_or_the_binding_after_the_mint_holds_no_remedy(self):
        """G-q. Drives `login_choose`'s listing and `bind_cli` under the token `login` has just stored.

        The person has just run `login`, so a line that sends them to it again
        repairs nothing.
        """

        expired = fakes.http_answer(
            401, {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}
        )
        refusal = "semanticly: 401 token_expired \N{EM DASH} The token has expired."
        for name, route in (
            ("the listing", f"GET {BRANCHES_PATH}"),
            ("the binding", f"PUT {BINDING_PATH}"),
        ):
            with self.subTest(refused=name):
                self.login_mount(self.authkit(), **{route: expired})

                code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

                self.assertEqual(code, cli.EXIT_API, err)
                self.assertEqual(
                    [line for line in err.splitlines() if line.startswith("semanticly")],
                    [refusal],
                    err,
                )

    def test_a_semanticly_file_names_the_repository(self):
        """Drives `named_repo` inside `cmd_login` from the project's marker."""

        authkit = self.authkit()
        mount = self.login_mount(authkit)
        self.marker().write_text("acme/support\n", encoding="utf-8")

        code, _, err = self.run_tty(["login"], typed="1\n")

        self.assertEqual(code, 0, err)
        [binding] = self.requests_to(mount, "PUT", BINDING_PATH)
        self.assertEqual(
            binding["body"], {"branch": branch_rows(datetime.now(timezone.utc))[0]["name"]}
        )

    def test_a_reader_is_told_and_nothing_is_bound(self):
        """Drives `login_repo`'s arm for `403 insufficient_level` on the listing."""

        authkit = self.authkit()
        mount = self.login_mount(
            authkit,
            mints=[unscoped_answer(), repo_answer("read")],
            **{
                f"GET {BRANCHES_PATH}": fakes.http_answer(
                    403,
                    {
                        "error": {
                            "code": "insufficient_level",
                            "message": "This needs write on acme/support.",
                        }
                    },
                )
            },
        )

        code, out, err = self.run_tty(["login", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        self.assertIn("`acme/support` is read only for you here", out)
        self.assertEqual(self.puts(mount), [])
        self.assertNotIn(GUIDANCE, out)

    def test_an_empty_choice_binds_nothing_and_prints_the_branches_url(self):
        """Drives `choose_branch`'s skip through `prompt_choice`."""

        authkit = self.authkit()
        mount = self.login_mount(authkit)

        code, out, err = self.run_tty(["login", "--repo", "acme/support"], typed="\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.puts(mount), [])
        last = out.strip().splitlines()[-1]
        self.assertIn("Nothing was bound", last)
        self.assertIn(f"{CONSOLE}/acme/support/branches", last)

    def test_a_refused_bind_relays_the_servers_sentence(self):
        """Drives `bind_cli`'s PUT into a refusal."""

        sentence = "Branch names under `agents/system/` are reserved."
        authkit = self.authkit()
        self.login_mount(
            authkit,
            **{
                f"PUT {BINDING_PATH}": fakes.http_answer(
                    422, {"error": {"code": "branch_reserved", "message": sentence}}
                )
            },
        )

        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, cli.EXIT_API)
        self.assertIn(sentence, err)

    def test_login_with_a_repo_in_a_terminal_clears_the_stop_a_capture_mint_left(self):
        """C-183. A capture mint the keychain refused writes a stop, and `mint_repo_token` clears it."""

        authkit = self.authkit()
        self.login_mount(authkit, mints=[repo_answer(), unscoped_answer(), repo_answer()])
        self.sign_in(repo_token=False)
        self.marker().write_text("acme/support\n", encoding="utf-8")
        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        stop = self.home / "mint-stop.json"
        account = f"{self.host()}:acme/support"

        self.shim.refuse_store()
        code, _, err = self.run_cli(
            ["ingest", "--repo", "acme/support", "--kind", "document", "--file", str(document)]
        )
        self.assertEqual(code, cli.EXIT_USAGE, err)
        self.assertTrue(
            stop.exists() and account in stop.read_text(encoding="utf-8"),
            "the refused capture mint left no stop",
        )
        self.shim.refuse_store(False)

        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertTrue(
            not stop.exists() or account not in stop.read_text(encoding="utf-8"),
            "`login --repo` in a terminal left the stop standing",
        )

    def test_login_with_a_repo_in_a_terminal_clears_the_stop_a_refused_capture_mint_left(self):
        """F3. A capture mint the server refused with a 403 writes a stop, and `login --repo` clears it."""

        refused = fakes.http_answer(
            403,
            {"error": {"code": "insufficient_level", "message": "You hold read on acme/support."}},
        )
        authkit = self.authkit()
        self.login_mount(authkit, mints=[refused, unscoped_answer(), repo_answer()])
        self.sign_in(repo_token=False)
        self.marker().write_text("acme/support\n", encoding="utf-8")
        document = self.home / "runbook.md"
        document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
        stop = self.home / "mint-stop.json"
        account = f"{self.host()}:acme/support"

        code, _, err = self.run_cli(
            ["ingest", "--repo", "acme/support", "--kind", "document", "--file", str(document)]
        )
        self.assertEqual(code, cli.EXIT_API, err)
        self.assertTrue(
            stop.exists() and account in stop.read_text(encoding="utf-8"),
            "the refused capture mint left no stop",
        )

        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertTrue(
            not stop.exists() or account not in stop.read_text(encoding="utf-8"),
            "`login --repo` in a terminal left the stop standing",
        )


class LoginMintWaitAndSignedOutTests(LoginTestCase):
    """Task 4, §5.3 steps 5, 11 and 14. `login` mints through a wait and closes `signed_out`."""

    def plant_open(self, read_at: float | None = None, **other) -> None:
        now = time.time()
        (self.home / "conditions.json").write_text(
            json.dumps(
                {
                    "open": {
                        self.host(): {
                            "signed_out": {
                                "opened_at": now,
                                "told_at": None,
                                "read_at": now if read_at is None else read_at,
                            }
                        }
                    },
                    **other,
                }
            ),
            encoding="utf-8",
        )

    def open_entries(self) -> list:
        try:
            state = json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        scope = (state.get("open") or {}).get(self.host())
        entry = scope.get("signed_out") if isinstance(scope, dict) else None
        return [entry] if isinstance(entry, dict) else []

    def refused_mint(self, answer: dict) -> list:
        return [unscoped_answer(), answer]

    def signed_in_time(self) -> float:
        """`signed_in` for this host in `config.json`, or 0 where `login` wrote none."""

        signed_in = self.config().get("signed_in")
        return signed_in.get(self.host(), 0) if isinstance(signed_in, dict) else 0

    def test_login_closes_signed_out_and_init_does_not_mint_through_it(self):
        """C-343, the `login` half. With the entry open, `login --repo` stores the sign-in, deletes it, and mints.

        No other key of `conditions.json` changes. A mint refused `401` prints
        the refusal with the remedy and opens the entry again. After `login` the
        next hook run mints.
        """

        with self.subTest(case="login closes the entry"):
            mount = self.login_mount(self.authkit())
            self.plant_open(watch={"kept": 1})
            started = time.time()
            code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
            self.assertEqual(code, 0, err)
            self.assertEqual(self.open_entries(), [], "the entry stands after login")
            state = json.loads((self.home / "conditions.json").read_text(encoding="utf-8"))
            self.assertEqual(state.get("watch"), {"kept": 1}, "another key of the file changed")
            self.assertEqual(
                len(self.requests_to(mount, "POST", CLI_TOKEN_PATH)),
                2,
                "the repository's mint was not sent",
            )
            self.assertGreaterEqual(self.signed_in_time(), started, "`login` wrote no `signed_in`")

            # The next hook run mints, for a repository this sign-in has no token for.

            self.marker().write_text("acme/other\n", encoding="utf-8")
            document = self.home / "runbook.md"
            document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")
            mount.requests.clear()
            self.run_cli(
                ["ingest", "--repo", "acme/other", "--kind", "document", "--file", str(document)]
            )
            self.assertEqual(
                len(self.requests_to(mount, "POST", CLI_TOKEN_PATH)),
                1,
                "the hook run sent no mint after login",
            )
        (self.home / "conditions.json").unlink(missing_ok=True)
        with self.subTest(case="a mint refused 401 opens the entry again"):
            refused = fakes.http_answer(
                401, {"error": {"code": "invalid_token", "message": "The sign-in is refused."}}
            )
            self.login_mount(self.authkit(), mints=self.refused_mint(refused))
            self.plant_open(read_at=time.time() - 100)
            code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
            self.assertNotEqual(code, 0, err)
            self.assertIn("401 invalid_token", err)
            self.assertIn(LOGIN_REMEDY, err)
            entries = self.open_entries()
            self.assertEqual(len(entries), 1, "no `signed_out` entry stands")
            entry = entries[0]
            self.assertGreater(entry["read_at"], time.time() - 50, "the old entry stands")
            self.assertGreaterEqual(entry["read_at"], self.signed_in_time())

    def test_login_and_init_in_a_terminal_mint_through_a_wait(self):
        """C-265, the `login` half. `login --repo` sends its mint while a wait stands, and a success clears it.

        A `429` prints the refusal and `ac-cli-mint-limited`, with the minutes
        the server named.
        """

        with self.subTest(case="a success clears the wait"):
            mount = self.login_mount(self.authkit())
            state = {"wait": {f"{self.host()}:*": time.time() + 600}}
            (self.home / "mint-times.json").write_text(json.dumps(state), encoding="utf-8")
            code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
            self.assertEqual(code, 0, err)
            self.assertEqual(len(self.requests_to(mount, "POST", CLI_TOKEN_PATH)), 2)
            left = json.loads((self.home / "mint-times.json").read_text(encoding="utf-8"))
            self.assertEqual(left.get("wait", {}), {}, "the wait stands after a success")
        with self.subTest(case="a 429"):
            limited = fakes.http_answer(
                429,
                {
                    "error": {"code": "rate_limited", "message": "Too many tokens."},
                    "retry_after_seconds": 120,
                },
                {"Retry-After": "120"},
            )
            self.login_mount(self.authkit(), mints=self.refused_mint(limited))
            code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
            self.assertNotEqual(code, 0, err)
            self.assertIn("429 rate_limited", err)
            self.assertIn(MINT_LIMITED.format(minutes=2), err)

    def test_login_records_the_time_it_last_succeeded_for_its_host_and_keeps_the_others(self):
        """C-353, `login`'s side. `store_login` writes `signed_in` after the keychain store, as a map.

        A time for another host stays. A value that is no map is replaced by
        a map with this host alone. The file holds no token.
        """

        for name, before, kept in (
            ("a map", {"signed_in": {"other.example": 5.0}}, {"other.example": 5.0}),
            ("no map", {"signed_in": "yesterday"}, {}),
        ):
            with self.subTest(signed_in=name):
                (self.home / "config.json").write_text(json.dumps(before), encoding="utf-8")
                self.login_mount(self.authkit())
                started = time.time()
                code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
                self.assertEqual(code, 0, err)
                signed_in = self.config().get("signed_in")
                self.assertIsInstance(signed_in, dict, "`signed_in` is no map")
                self.assertEqual({k: v for k, v in signed_in.items() if k != self.host()}, kept)
                self.assertGreaterEqual(self.signed_in_time(), started)
                self.assertLessEqual(self.signed_in_time(), time.time())
                text = (self.home / "config.json").read_text(encoding="utf-8")
                for secret in (UNSCOPED_SECRET, REPO_SECRET, JWT):
                    self.assertNotIn(secret, text)

    def test_no_token_is_left_in_any_file_under_the_home_by_login(self):
        """T1. Drives a `login --repo` that succeeds, then reads every file under the home.

        `config.json` holds `signed_in` and no token. No file holds the sign-in
        token, the repository's token or the AuthKit JWT.
        """

        self.login_mount(self.authkit())
        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
        self.assertEqual(code, 0, err)
        self.assertIn("signed_in", self.config())
        for path in self.home.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                for secret in (UNSCOPED_SECRET, REPO_SECRET, JWT):
                    self.assertNotIn(secret.encode(), data, f"a token is in {path.name}")

    def test_login_deletes_nothing_without_the_lock(self):
        """C-349, `login`'s case. A lock another process keeps fresh makes `login` wait a second and leave the file be."""

        self.login_mount(self.authkit())
        self.plant_open(watch={"kept": 1})
        before = (self.home / "conditions.json").read_bytes()
        lock = self.home / "conditions.lock"
        lock.write_text(
            json.dumps({"pid": os.getpid(), "taken_at": time.time(), "nonce": "planted"}),
            encoding="utf-8",
        )
        until = time.monotonic() + 5

        def touch():
            while time.monotonic() < until and lock.exists():
                now = time.time()
                try:
                    os.utime(lock, (now, now))
                except OSError:
                    return
                time.sleep(0.2)

        thread = threading.Thread(target=touch, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 6)
        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            (self.home / "conditions.json").read_bytes(),
            before,
            "`login` wrote the file without the lock",
        )


# --- `login` under an organization default -----------------------------


class LoginDefaultTestCase(LoginTestCase):
    """A mount whose `list_repos` names a default, with what `login` had printed noted at each call."""

    def setUp(self):
        super().setUp()
        self.noted = {"mint": [], "provision": []}

    def note(self) -> dict:
        """The standard output so far, the time and `announced.json`, as they stand now."""

        return {
            "stdout": getattr(self, "tty_out", io.StringIO()).getvalue(),
            "announced": self.announced(),
            "at": time.monotonic(),
        }

    def default_mount(
        self,
        *,
        level: str = "write",
        resolved: object = ORG_DEFAULT,
        plain: list | None = None,
        connector: list | None = None,
        **overrides,
    ) -> fakes.FakeMount:
        route = provision_route(plain or [provision_bound("agents/tester")], connector)

        def provision(body):
            self.noted["provision"].append({**self.note(), "body": body})
            return route(body)

        def mint(body):
            if body is None:
                return unscoped_answer()
            self.noted["mint"].append({**self.note(), "body": body})
            return repo_answer(level)

        return self.login_mount(
            self.authkit(),
            mints=mint,
            **{
                "list_repos": fakes.repos_answer(default_rows(level), resolved),
                f"POST {PROVISION_PATH}": provision,
                **overrides,
            },
        )

    def key(self) -> str:
        return f"tester@{self.host()}:acme/support"

    def shown(self, level: str = "write", basis: str = "org_default") -> str:
        """What a run prints before its branch line, the sign-in lines and the statements."""

        return self.signin_banner() + "".join(f"{line}\n" for line in statements(level, basis))


class LoginUnderDefaultTests(LoginDefaultTestCase):
    def test_login_under_an_org_default_mints_provisions_both_and_prints_the_statements(self):
        """Drives `cmd_login` → `mint_repo_token` → the statements → `provision_both`."""

        mount = self.default_mount()

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.shown() + branch_line("bound", branch="agents/tester") + "\n")
        self.assertEqual(
            sequence(mount),
            [
                "mint unscoped",
                "tool list_repos",
                "mint acme/support",
                "provision {}",
                f'provision {{"client_id": "{CLAUDE_CODE_CLIENT_ID}"}}',
            ],
        )
        sign_in, repo_mint = self.requests_to(mount, "POST", CLI_TOKEN_PATH)
        self.assertEqual(sign_in["headers"]["authorization"], f"Bearer {JWT}")
        self.assertEqual(repo_mint["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")
        self.assertEqual(repo_mint["body"], {"repo": "acme/support"})
        [lookup] = tool_calls(mount)
        self.assertEqual(lookup["bearer"], f"Bearer {UNSCOPED_SECRET}")
        for request in [r for r in mount.requests if r["path"].endswith("/provision")]:
            self.assertEqual(request["headers"]["authorization"], f"Bearer {REPO_SECRET}")
        self.assertEqual(
            self.shim.entries(),
            {
                ("semanticly", f"{self.host()}:*"): UNSCOPED_SECRET,
                ("semanticly", f"{self.host()}:acme/support"): REPO_SECRET,
            },
        )
        self.assertTrue(self.noted["provision"], "no provision call was sent")
        first = self.noted["provision"][0]
        self.assertEqual(
            first["stdout"],
            self.shown(),
            "the statements are on screen before the first provision call",
        )
        self.assertIn(self.key(), first["announced"]["announced"])

    def test_a_member_default_prints_the_admin_of_org_phrase(self):
        """Drives `default_statements` over the `member_default` basis."""

        self.default_mount(resolved=MEMBER_DEFAULT)

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(
            out,
            self.shown(basis="member_default")
            + branch_line("bound", branch="agents/tester")
            + "\n",
        )
        self.assertIn(
            "Semantic.ly will use acme/support, the default an admin of acme set "
            "for you, on this machine.\n",
            out,
        )

    def test_a_reader_gets_the_read_statements_the_reader_line_and_no_provision(self):
        """Drives `cmd_login` under a default the person holds at `read`."""

        mount = self.default_mount(level="read")

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.shown("read") + branch_line("reader") + "\n")
        self.assertNotIn("Every session in every project", out)
        self.assertNotIn("Claude Code's own memory directory", out)
        self.assertNotIn('"capture": false', out)
        self.assertEqual(sequence(mount), ["mint unscoped", "tool list_repos", "mint acme/support"])
        self.assertEqual(self.announced()["announced"][self.key()]["variant"], "read")

    def test_a_branch_still_pending_at_the_end_of_the_window_prints_the_pending_line(self):
        """Drives `provision_both`'s window with `PROVISION_WAIT` lowered and an endless `202`."""

        mount = self.default_mount(plain=[provision_pending(0.1)])

        with mock.patch.object(cli, "PROVISION_WAIT", 0.5):
            started = time.monotonic()
            code, out, err = self.run_tty(["login"])
            elapsed = time.monotonic() - started

        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.shown() + branch_line("pending") + "\n")
        self.assertLess(elapsed, 10, "the lowered window ends the poll")
        self.assertGreaterEqual(len([r for r in mount.requests if r["body"] == {}]), 2)

    def test_the_poll_waits_the_interval_the_server_names(self):
        """Drives `provision_both`'s poll over three `202` answers a tenth of a second apart."""

        self.default_mount(plain=[provision_pending(0.1)] * 3 + [provision_bound("agents/tester")])

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[-1], branch_line("bound", branch="agents/tester"))
        times = [n["at"] for n in self.noted["provision"] if n["body"] == {}]
        self.assertEqual(len(times), 4)
        for earlier, later in zip(times, times[1:]):
            self.assertGreaterEqual(later - earlier, 0.09, "each call waits the named interval")
        self.assertLess(times[-1] - times[0], 2.0)

    def test_the_poll_falls_back_to_two_seconds(self):
        """C-140: drives `provision_call` over a `202` with no usable `retry_after_seconds`."""

        self.assertEqual(cli.PROVISION_RETRY, 2.0, "the contract's figure, read and not waited")
        cases = (
            ("no interval", {"note": "wait"}),
            ("zero", {"retry_after_seconds": 0}),
            ("a string", {"retry_after_seconds": "1"}),
            ("true", {"retry_after_seconds": True}),
        )
        for name, body in cases:
            with self.subTest(interval=name):
                self.noted = {"mint": [], "provision": []}
                self.default_mount(
                    plain=[fakes.http_answer(202, body), provision_bound("agents/tester")]
                )
                with mock.patch.object(cli, "PROVISION_RETRY", 0.4):
                    code, out, err = self.run_tty(["login"])
                self.assertEqual(code, 0, err)
                self.assertEqual(out.splitlines()[-1], branch_line("bound", branch="agents/tester"))
                times = [n["at"] for n in self.noted["provision"] if n["body"] == {}]
                self.assertEqual(len(times), 2)
                self.assertGreaterEqual(
                    times[1] - times[0], 0.38, "the next send waits PROVISION_RETRY"
                )
                self.assertLess(times[1] - times[0], 1.5)

    def test_a_failed_provisioning_relays_the_servers_sentence_with_its_link(self):
        """Drives `branch_line`'s Failed arm for a `422 no_branch`, with and without a URL field."""

        url = "https://app.semantic.ly/acme/support/connections"
        sentence = contract.REFUSALS["no_branch"]["texts"]["cli"].format(
            org="acme", slug="support", url=url
        )
        cases = (
            ("the URL inside the message", {"code": "no_branch", "message": sentence}, sentence),
            (
                "a console_url field",
                {"code": "no_branch", "message": sentence, "console_url": url},
                branch_line("failed", url=url),
            ),
        )
        for name, error, expected in cases:
            with self.subTest(answer=name):
                self.default_mount(plain=[fakes.http_answer(422, {"error": error})])
                code, out, err = self.run_tty(["login"])
                self.assertEqual(code, 0, err)
                self.assertEqual(out.splitlines()[-1], expected)
                self.assertNotIn(CONSOLE, out, "no URL is built from a refusal's parts")

    def test_any_other_refusal_of_the_empty_provision_call_is_relayed_and_the_sign_in_stands(self):
        """Drives `provision_both` into a `403 missing_scope` on the `{}` call."""

        sentence = contract.REFUSALS["missing_scope"]["texts"]["scope"].format(
            origin="https://app.semantic.ly", org="acme"
        )
        mount = self.default_mount(
            plain=[
                fakes.http_answer(403, {"error": {"code": "missing_scope", "message": sentence}})
            ]
        )

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, cli.EXIT_API)
        # Task 7.1, part 2: under the keychain's token the plugin's line stands in the server's.
        self.assertIn(SCOPE_REFUSED.format(repo="acme/support"), err)
        self.assertEqual(out, self.shown(), "the statements print and no branch line follows")
        self.assertEqual(
            self.shim.entries(),
            {
                ("semanticly", f"{self.host()}:*"): UNSCOPED_SECRET,
                ("semanticly", f"{self.host()}:acme/support"): REPO_SECRET,
            },
        )
        self.assertIn(self.key(), self.announced()["announced"])
        self.assertEqual(
            sequence(mount)[:3], ["mint unscoped", "tool list_repos", "mint acme/support"]
        )

    def test_login_with_no_default_prints_the_signed_in_line_and_stops(self):
        """Drives `cmd_login` against a `list_repos` whose `resolved` is null."""

        mount = self.default_mount(resolved=None)

        code, out, err = self.run_cli(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.signin_banner() + "Signed in as tester.\n")
        self.assertEqual(sequence(mount), ["mint unscoped", "tool list_repos"])
        self.assertIsNone(self.requests_to(mount, "POST", CLI_TOKEN_PATH)[0]["body"])
        self.assertEqual(set(self.shim.entries()), {("semanticly", f"{self.host()}:*")})
        self.assertIsNone(self.announced())

    def test_login_with_a_repo_ignores_the_default(self):
        """Drives `login_repo` under `--repo` and under a `.semanticly`, with another default set."""

        other = {"repo": "beta/ops", "repo_basis": "org_default"}
        for name, argv in (
            ("the flag", ["login", "--repo", "acme/support"]),
            ("the file", ["login"]),
        ):
            with self.subTest(source=name):
                mount = self.default_mount(resolved=other)
                self.marker().unlink(missing_ok=True)
                if name == "the file":
                    self.marker().write_text("acme/support\n", encoding="utf-8")

                code, out, err = self.run_tty(argv, typed="2\n")

                self.assertEqual(code, 0, err)
                self.assertEqual(
                    [r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH)],
                    [None, {"repo": "acme/support"}],
                    "beta/ops is never minted",
                )
                self.assertEqual([c["name"] for c in tool_calls(mount)], ["list_repos"])
                self.assertIn(f"  1. {contract.OWN_BRANCH_ROW}", out)
                self.assertNotIn("Semantic.ly will use", out)
                self.assertEqual(
                    [r["body"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
                    [{"branch": "agents/team/shared"}],
                )
                self.assertEqual(
                    [r["body"] for r in self.requests_to(mount, "PUT", CLIENT_BINDING_PATH)],
                    [
                        {
                            "client_id": CLAUDE_CODE_CLIENT_ID,
                            "branch": "agents/team/shared",
                            "replace": True,
                        }
                    ],
                )
                self.assertEqual(
                    [r for r in mount.requests if r["path"].endswith("/provision")], []
                )

    def test_login_records_the_default_as_announced_right_after_the_statements(self):
        """Drives `mark_announced` through `cmd_login` in a terminal."""

        before = datetime.now(timezone.utc).replace(microsecond=0)
        self.default_mount()

        code, _, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.noted["mint"]), 1, "the default's token is minted once")
        self.assertIsNone(
            self.noted["mint"][0]["announced"], "nothing is recorded before the statements"
        )
        self.assertTrue(self.noted["provision"], "no provision call was sent")
        first = self.noted["provision"][0]
        self.assertEqual(first["stdout"], self.shown())
        self.assertEqual(
            first["announced"],
            self.announced(),
            "the entry is written before the first provision call and is not rewritten",
        )
        self.assertEqual(list(self.announced()), ["announced"])
        self.assertEqual(list(self.announced()["announced"]), [self.key()])
        entry = self.announced()["announced"][self.key()]
        self.assertEqual(set(entry), {"at", "statements", "variant"})
        self.assertEqual((entry["statements"], entry["variant"]), (1, "write"))
        at = datetime.strptime(entry["at"], ANNOUNCED_AT).replace(tzinfo=timezone.utc)
        self.assertGreaterEqual(at, before)
        self.assertLessEqual(at, datetime.now(timezone.utc) + timedelta(seconds=1))

    def test_login_without_a_terminal_prints_the_statements_and_records_nothing(self):
        """Drives `cmd_login`'s step 2a with no TTY, then with SEMANTICLY_TOKEN set on a TTY."""

        with self.subTest(case="no terminal"):
            mount = self.default_mount()
            code, out, err = self.run_cli(["login"])
            self.assertEqual(
                (code, err),
                (0, NO_TERMINAL_LINE + "\n"),
                "no terminal and no SEMANTICLY_TOKEN prints the row 28 line",
            )
            self.assertEqual(out, self.shown())
            self.assert_lookup_only(mount)
            self.assertEqual(self.noted["provision"], [])
            self.assertEqual(
                self.requests_to(mount, "POST", CLI_TOKEN_PATH)[0]["headers"]["authorization"],
                f"Bearer {JWT}",
            )
            self.assertEqual(tool_calls(mount)[0]["bearer"], f"Bearer {UNSCOPED_SECRET}")
            code, out, err = self.run_cli(["recall", "refunds"])
            self.assertEqual(
                (code, out, err),
                (cli.EXIT_USAGE, "", f"semanticly: {NOT_ANNOUNCED}\n"),
                "a later call under the default meets the row 20 refusal",
            )

        with self.subTest(case="SEMANTICLY_TOKEN set"):
            mount = self.default_mount()
            os.environ["SEMANTICLY_TOKEN"] = CI_SECRET
            code, out, err = self.run_tty(["login"])
            self.assertEqual(code, 0, err)
            self.assertEqual(out, self.shown())
            self.assertEqual(err, TOKEN_SET_LINE + "\n")
            self.assertNotIn(CI_SECRET, out + err, "the line names the variable, never its value")
            self.assert_lookup_only(mount)

    def test_a_pseudo_terminal_inside_claude_code_is_no_terminal_for_login(self):
        """Drives `in_terminal` through `login` with a TTY and `CLAUDECODE` or the child flag set."""

        for name in ("CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION"):
            with self.subTest(variable=name):
                mount = self.default_mount()
                os.environ[name] = "1"
                self.addCleanup(os.environ.pop, name, None)
                code, out, err = self.run_tty(["login"])
                os.environ.pop(name)
                self.assertEqual(code, 0, err)
                self.assertEqual(out, self.shown())
                self.assertEqual(err, NO_TERMINAL_LINE + "\n")
                self.assert_lookup_only(mount)
                self.assertEqual((self.noted["mint"], self.noted["provision"]), ([], []))

    def test_login_with_a_repo_and_no_terminal_binds_nothing(self):
        """Drives `cmd_login` with `--repo` or a `.semanticly` and piped stdin."""

        for name, argv in (
            ("the flag", ["login", "--repo", "acme/support"]),
            ("the file", ["login"]),
        ):
            with self.subTest(source=name):
                mount = self.default_mount()
                self.marker().unlink(missing_ok=True)
                if name == "the file":
                    self.marker().write_text("acme/support\n", encoding="utf-8")
                code, out, err = self.run_cli(argv, stdin="2\n")
                self.assertEqual(code, 0, err)
                self.assertEqual(out, self.signin_banner() + "Signed in as tester.\n")
                self.assertEqual(err, NO_BIND_LINE.format(repo="acme/support") + "\n")
                self.assertEqual(
                    sequence(mount),
                    ["mint unscoped"],
                    "after the sign-in nothing is looked up, minted, read or bound",
                )
                accounts = {account for _, account in self.shim.entries()}
                self.assertEqual([a for a in accounts if not a.endswith(":*")], [])

    def test_login_with_a_repo_under_claude_code_binds_nothing(self):
        """Drives `in_terminal` through `login --repo` on a pseudo-terminal with CLAUDECODE set."""

        mount = self.default_mount()
        os.environ["CLAUDECODE"] = "1"
        self.addCleanup(os.environ.pop, "CLAUDECODE", None)
        code, out, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, NO_BIND_LINE.format(repo="acme/support") + "\n")
        self.assertEqual(sequence(mount), ["mint unscoped"])
        self.assertEqual(self.puts(mount), [])

    def test_every_200_from_provision_is_final(self):
        """Drives `provision_both`'s read of a `200` with no branch, and its send counts."""

        def sends(mount, connector):
            return len(
                [
                    r
                    for r in mount.requests
                    if r["path"].endswith("/provision")
                    and ("client_id" in (r["body"] or {})) is connector
                ]
            )

        with self.subTest(case="a 200 with no branch on the {} call"):
            mount = self.default_mount(plain=[fakes.http_answer(200, {"repo": "acme/support"})])
            with mock.patch.object(cli, "PROVISION_WAIT", 1.0):
                code, out, err = self.run_tty(["login"])
            self.assertEqual(code, 0, err)
            self.assertEqual(out.splitlines().count(branch_line("pending")), 1)
            self.assertEqual(sends(mount, False), 1)
        for status, answer in (
            (201, fakes.http_answer(201, {"repo": "acme/support"})),
            (204, fakes.http_answer(204)),
        ):
            with self.subTest(case=f"a {status} on the {{}} call"):
                mount = self.default_mount(plain=[answer])
                with mock.patch.object(cli, "PROVISION_WAIT", 1.0):
                    code, out, err = self.run_tty(["login"])
                self.assertEqual(code, 0, err)
                self.assertEqual(out.splitlines().count(branch_line("pending")), 1)
                self.assertEqual(sends(mount, False), 1)
        with self.subTest(case="a 200 with a branch on the connector's call"):
            mount = self.default_mount(connector=[provision_bound("agents/tester")])
            self.run_tty(["login"])
            self.assertEqual(sends(mount, True), 1)
        with self.subTest(case="a 202 and then a 200"):
            mount = self.default_mount(plain=[provision_pending(0.05), provision_bound()])
            self.run_tty(["login"])
            self.assertEqual(sends(mount, False), 2)

    def test_the_branch_line_prints_once_the_empty_call_settles(self):
        """Drives `provision_both`'s poll with the connector's call still on `202`."""

        mount = self.default_mount(
            plain=[provision_pending(0.05), provision_bound("agents/tester")],
            connector=[provision_pending(0.05)],
        )
        with mock.patch.object(cli, "PROVISION_WAIT", 3.0):
            code, out, err = self.run_tty(["login"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.shown() + branch_line("bound", branch="agents/tester") + "\n")
        labels = [l for l in sequence(mount) if l.startswith("provision")]
        last_plain = max(i for i, l in enumerate(labels) if l == "provision {}")
        self.assertEqual(
            [l for l in labels[last_plain + 1 :] if "client_id" in l],
            [],
            "no connector call follows the `{}` call's `200`",
        )

    def assert_lookup_only(self, mount: fakes.FakeMount) -> None:
        """After the sign-in the mount saw `list_repos` alone, and nothing was recorded."""

        self.assertEqual(sequence(mount), ["mint unscoped", "tool list_repos"])
        self.assertIsNone(self.requests_to(mount, "POST", CLI_TOKEN_PATH)[0]["body"])
        accounts = {account for _, account in self.shim.entries()}
        self.assertIn(f"{self.host()}:*", accounts)
        self.assertEqual(
            [a for a in accounts if not a.endswith(":*")],
            [],
            "the keychain holds no repository token",
        )
        self.assertIsNone(self.announced())

    def test_no_login_deletes_an_announced_entry(self):
        """C-150, C-38's login half: drives `login` over another entry, no default and a repeat."""

        old = {"at": "2026-11-20T10:00:00Z", "statements": 1, "variant": "write"}
        path = self.home / "announced.json"
        for name, resolved in (
            ("another default", ORG_DEFAULT),
            ("no default", None),
            ("a repeat", ORG_DEFAULT),
        ):
            with self.subTest(case=name):
                self.default_mount(resolved=resolved)
                other = f"tester@{self.host()}:acme/old"
                entries = {other: old}
                if name == "a repeat":
                    entries[self.key()] = {**old, "at": "2026-11-21T10:00:00Z"}
                path.write_text(json.dumps({"announced": entries}), encoding="utf-8")
                before = path.read_bytes()
                code, _, err = self.run_tty(["login"])
                self.assertEqual(code, 0, err)
                after = json.loads(path.read_text(encoding="utf-8"))["announced"]
                self.assertEqual(after[other], old, "the other entry stays")
                if resolved is None:
                    self.assertEqual(path.read_bytes(), before)
                else:
                    self.assertIn(self.key(), after)
                    self.assertEqual(set(entries) - set(after), set())

    def test_a_login_that_stores_a_token_clears_the_mint_stop(self):
        """C-149: drives a start run the keychain refuses, then `login` in a terminal."""

        mount = self.default_mount()
        stop = self.home / "mint-stop.json"
        cli.keychain_set(cli.UNSCOPED, UNSCOPED_SECRET, origin=mount.url)
        cli.write_config({"console_url": CONSOLE, "username": "tester"})
        host = self.host()
        (self.home / "announced.json").write_text(
            json.dumps(
                {
                    "announced": {
                        f"tester@{host}:acme/support": {
                            "at": "2026-11-26T18:04:11Z",
                            "statements": 1,
                            "variant": "write",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        self.shim.refuse_store()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                cli.main(["resolve-repo", "--session=c66-login"])
            except SystemExit:
                pass
        self.assertTrue(stop.exists(), "the refused store left a mint stop")
        account = f"{host}:acme/support"
        self.assertIn(account, stop.read_text(encoding="utf-8"))
        self.shim.refuse_store(False)

        code, _, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertTrue(
            not stop.exists() or account not in stop.read_text(encoding="utf-8"),
            "a login that stored its token clears the stop",
        )

    def test_the_provision_body_is_an_empty_object_and_never_empty(self):
        """Drives `provision_both`'s first call and reads its raw bytes."""

        mount = self.default_mount()

        code, _, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        calls = [w for w in mount.wire() if w.target.endswith("/provision")]
        self.assertTrue(calls, "no provision call was sent")
        self.assertEqual(calls[0].raw, b"{}")

    def test_provisioning_unavailable_falls_back_to_the_branch_list(self):
        """Drives `provision_both`'s `404` and `405` arms into `choose_branch`."""

        cases = (
            (
                "a bare 404",
                fakes.http_answer(404, text="404 page not found"),
                "1\n",
                "Bound the CLI to agents/team/shared on acme/support.",
            ),
            (
                "an empty 405",
                fakes.http_answer(405),
                "\n",
                f"Nothing was bound. Create or choose a branch at {CONSOLE}/acme/support/branches.",
            ),
        )
        for name, answer, typed, closing in cases:
            with self.subTest(answer=name):
                mount = self.default_mount(plain=[answer], connector=[answer])
                code, out, err = self.run_tty(["login"], typed=typed)
                self.assertEqual(code, 0, err)
                self.assertEqual(out[: len(self.shown())], self.shown())
                self.assertIn(GUIDANCE, out)
                for row in EXPECTED_ROWS:
                    self.assertIn(row, out)
                self.assertNotIn(contract.OWN_BRANCH_ROW, out)
                self.assertTrue(out.splitlines()[-1].endswith(closing), out.splitlines()[-1])
                self.assertNotIn("Your branch on", out)
                self.assertEqual(
                    [r["body"] for r in self.requests_to(mount, "PUT", BINDING_PATH)],
                    [{"branch": "agents/team/shared"}] if typed == "1\n" else [],
                )

    def test_a_refused_client_id_call_does_not_fail_login(self):
        """Drives `provision_both`'s connector call into a `403`, which stays non-fatal."""

        sentence = "This token's holder does not hold the level this operation needs."
        mount = self.default_mount(
            plain=[provision_bound("agents/tester")],
            connector=[
                fakes.http_answer(
                    403, {"error": {"code": "insufficient_level", "message": sentence}}
                )
            ],
        )

        code, out, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        self.assertIn(sentence, err)
        self.assertEqual(out, self.shown() + branch_line("bound", branch="agents/tester") + "\n")
        self.assertIn(f'provision {{"client_id": "{CLAUDE_CODE_CLIENT_ID}"}}', sequence(mount))


# --- `login --repo` beside another run that mints ---------------------------


class LoginMintLockTests(LoginTestCase):
    """`login` and `init` mint under the lock that capture and start runs take (commit cb6e9a3).

    The other run is a document upload under the project's `.semanticly`, a
    start run under an announced default, or another `login` stalled in its
    keychain store, each the real CLI in a child process. It shares the
    config folder, the keychain stand-in and the mount. Only the read-only
    folder's test names the lock file, and none reads it.
    """

    HOLDER_TOKEN = "slt_repo_holder_00112233445566778899aabb"
    OLD_TOKEN = "slt_repo_old_00112233445566778899aabbccdd"
    ACCEPTED = {
        "id": "ib_1",
        "repo": "acme/support",
        "branch": "agents/tester",
        "accepted_through": "doc",
        "status": "queued",
        "note": "queued",
    }

    def setUp(self):
        super().setUp()
        self.document = self.home / "runbook.md"
        self.document.write_text("# Runbook\n\nRefunds take 30 days.\n", encoding="utf-8")

    def lock_mount(self, mint, list_repos) -> fakes.FakeMount:
        """A mount for `login` and a document upload, with the repository's mint and `list_repos` scripted."""

        self.lock_authkit = self.authkit()
        mount = self.login_mount(
            self.lock_authkit,
            mints=mint,
            list_repos=list_repos,
            ingest=fakes.tool_result("Accepted.", self.ACCEPTED),
        )
        self.sign_in(repo_token=False)
        self.marker().write_text("acme/support\n", encoding="utf-8")
        return mount

    def holder(self) -> subprocess.Popen:
        """A document upload in its own process, which mints because no token is held."""

        process = subprocess.Popen(
            [
                sys.executable,
                str(CLI_PATH),
                "ingest",
                "--repo",
                "acme/support",
                "--kind",
                "document",
                "--file",
                str(self.document),
            ],
            env=dict(os.environ),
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

    def await_repo_mint(self, mount: fakes.FakeMount, run: subprocess.Popen) -> None:
        until = time.monotonic() + 20
        while not self.repo_mints(mount):
            if time.monotonic() >= until or run.poll() is not None:
                ended = run.poll() is not None
                if not ended:
                    run.kill()
                _, err = run.communicate(timeout=30)
                browser = (
                    self.browser_log.read_text(encoding="utf-8")
                    if self.browser_log.exists()
                    else None
                )
                self.fail(
                    f"the other run {'ended' if ended else 'sent no mint'} before its mint; "
                    f"mount {[(r['method'], r['path']) for r in mount.requests]}; "
                    f"authkit {[(r['method'], r['path']) for r in self.lock_authkit.requests]}; "
                    f"browser {browser!r}; held {sorted(self.shim.entries())}; "
                    f"stderr {err!r}"
                )
            time.sleep(0.02)

    def repo_mints(self, mount: fakes.FakeMount) -> list[dict]:
        return [r["body"] for r in self.requests_to(mount, "POST", CLI_TOKEN_PATH) if r["body"]]

    def held(self) -> str | None:
        return self.shim.entries().get(("semanticly", f"{self.host()}:acme/support"))

    def lowered_cli(self, seconds: float) -> Path:
        """A copy of the CLI whose MINT_DEADLINE is `seconds`, outside the config folder."""

        probe = "MINT_DEADLINE = 10.0\n"
        source = CLI_PATH.read_text(encoding="utf-8")
        self.assertIn(probe, source, "the CLI holds no `MINT_DEADLINE = 10.0`")
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        copy = Path(folder.name) / "semanticly"
        copy.write_text(source.replace(probe, f"MINT_DEADLINE = {seconds}\n"), encoding="utf-8")
        return copy

    def start_on_a_terminal(self, cli_path: Path, *argv: str, typed: str) -> subprocess.Popen:
        """`cli_path` started in its own process group with a pseudo-terminal on stdin and stdout.

        `typed` waits in the terminal as the person's input. The terminal's
        output is read and dropped, so the run never blocks on it. Cleanup
        kills the group, so a keychain tool the run left asleep goes too.
        """

        leader, follower = pty.openpty()
        process = subprocess.Popen(
            [sys.executable, str(cli_path), *argv],
            env=dict(os.environ),
            stdin=follower,
            stdout=follower,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        os.close(follower)
        self.addCleanup(os.close, leader)
        self.addCleanup(self.end_group, process)
        os.write(leader, typed.encode("utf-8"))

        def drain():
            with contextlib.suppress(OSError):
                while os.read(leader, 4096):
                    pass

        threading.Thread(target=drain, daemon=True).start()
        return process

    @staticmethod
    def end_group(process: subprocess.Popen) -> None:
        # macOS answers EPERM for a group whose leader has already exited.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate(timeout=30)

    def login_on_a_terminal(self, cli_path: Path, *argv: str, typed: str) -> tuple[int, str]:
        """`start_on_a_terminal`, run to its end. Answers the exit code and stderr."""

        process = self.start_on_a_terminal(cli_path, *argv, typed=typed)
        _, err = process.communicate(timeout=60)
        return process.returncode, err

    def login_held_in_its_store(self, cli_path: Path) -> tuple[fakes.FakeMount, subprocess.Popen]:
        """A `login --repo` whose keychain store of the repository's token stalls.

        The run stays alive under the mint's lock, as one waiting on a macOS
        keychain prompt does. Answers once its mint has reached the mount.
        """

        def mint(body):
            return unscoped_answer() if body is None else repo_answer()

        mount = self.lock_mount(mint, fakes.tool_result("", REPOS))
        self.shim.slow_store(STALLED_STORE, account=f"{self.host()}:acme/support")
        self.addCleanup(self.shim.slow_store, None)
        holder = self.start_on_a_terminal(cli_path, "login", "--repo", "acme/support", typed="\n")
        self.await_repo_mint(mount, holder)
        return mount, holder

    def test_login_with_a_repo_uses_a_token_another_run_stored_while_it_waited(self):
        """Drives `mint_repo_token`'s read once the lock is had, with `before` read as none.

        The other run's mint is answered a second after `login`'s lookup, so
        `login` reads the keychain before that token is stored and waits on the
        lock while it is.
        """

        released = threading.Event()
        lookups: list[object] = []

        def mint(body):
            if body is None:
                return unscoped_answer()
            if not released.is_set():
                released.wait(30)
                return fakes.http_answer(201, {**repo_answer()["body"], "token": self.HOLDER_TOKEN})
            return repo_answer()

        def list_repos(arguments):
            lookups.append(arguments)
            if len(lookups) == 1:
                timer = threading.Timer(1.0, released.set)
                timer.daemon = True
                timer.start()
            return fakes.tool_result("", REPOS)

        mount = self.lock_mount(mint, list_repos)
        other = self.holder()
        self.await_repo_mint(mount, other)

        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        _, other_err = other.communicate(timeout=30)
        self.assertEqual(other.returncode, 0, other_err)
        self.assertEqual(
            self.repo_mints(mount),
            [{"repo": "acme/support"}],
            "`login` minted beside the token the other run stored",
        )
        self.assertEqual(self.held(), self.HOLDER_TOKEN)
        [listing] = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(listing["headers"]["authorization"], f"Bearer {self.HOLDER_TOKEN}")

    def held_mint(self, released: threading.Event):
        """A mint that holds the other run's repository mint until `released`, then answers HOLDER_TOKEN."""

        def mint(body):
            if body is None:
                return unscoped_answer()
            if not released.is_set():
                released.wait(30)
                return fakes.http_answer(201, {**repo_answer()["body"], "token": self.HOLDER_TOKEN})
            return repo_answer()

        return mint

    @staticmethod
    def release_after_lookup(released: threading.Event, answer: dict, nth: int = 1):
        """A `list_repos` that answers `answer` and sets `released` a second after its `nth` call.

        A capture mint sends no list read since D147, so the command under
        test sends the first. A start run, the other run in one test, sends a
        lookup first, so that test names the second. The command then reads the
        keychain before the other run's token is stored, so it waits on the
        lock while it is.
        """

        lookups: list[object] = []

        def list_repos(arguments):
            lookups.append(arguments)
            if len(lookups) == nth:
                timer = threading.Timer(1.0, released.set)
                timer.daemon = True
                timer.start()
            return answer

        return list_repos

    def test_init_in_a_terminal_uses_a_token_another_run_stored_while_it_waited(self):
        """C-229. Drives `init_interactive` → `mint_repo_token`'s read once the lock is had."""

        released = threading.Event()
        mount = self.lock_mount(
            self.held_mint(released),
            self.release_after_lookup(released, fakes.tool_result("", REPOS)),
        )
        other = self.holder()
        self.await_repo_mint(mount, other)

        code, _, err = self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

        self.assertEqual(code, 0, err)
        _, other_err = other.communicate(timeout=30)
        self.assertEqual(other.returncode, 0, other_err)
        self.assertEqual(
            self.repo_mints(mount),
            [{"repo": "acme/support"}],
            "`init` minted beside the token the other run stored",
        )
        self.assertEqual(self.held(), self.HOLDER_TOKEN)
        [listing] = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(listing["headers"]["authorization"], f"Bearer {self.HOLDER_TOKEN}")
        self.assertEqual(
            {r["headers"]["authorization"] for r in self.puts(mount)},
            {f"Bearer {self.HOLDER_TOKEN}"},
        )

    def test_login_under_a_default_uses_a_token_another_run_stored_while_it_waited(self):
        """Drives `login_default` → `mint_repo_token` while a session's start run holds the lock.

        The other run is `resolve-repo --session` under the announced
        default, in its own process, as a session that starts during `login`.
        """

        released = threading.Event()
        mount = self.login_mount(
            self.authkit(),
            mints=self.held_mint(released),
            list_repos=self.release_after_lookup(
                released, fakes.repos_answer(default_rows(), ORG_DEFAULT), nth=2
            ),
            **{f"POST {PROVISION_PATH}": provision_route([provision_bound("agents/tester")])},
        )
        self.sign_in(repo_token=False)
        (self.home / "announced.json").write_text(
            json.dumps(
                {
                    "announced": {
                        f"tester@{self.host()}:acme/support": {
                            "at": "2026-11-26T18:04:11Z",
                            "statements": 1,
                            "variant": "write",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        other = subprocess.Popen(
            [sys.executable, str(CLI_PATH), "resolve-repo", "--session=s-holder"],
            env=dict(os.environ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.end, other)
        self.await_repo_mint(mount, other)

        code, _, err = self.run_tty(["login"])

        self.assertEqual(code, 0, err)
        other_out, other_err = other.communicate(timeout=30)
        self.assertEqual(other.returncode, 0, other_err)
        self.assertEqual(json.loads(other_out)["provision"]["status"], "bound")
        self.assertEqual(
            self.repo_mints(mount),
            [{"repo": "acme/support"}],
            "`login` minted beside the token the start run stored",
        )
        self.assertEqual(self.held(), self.HOLDER_TOKEN)
        provisions = [r for r in mount.requests if r["path"].endswith("/provision")]
        self.assertEqual(
            {r["headers"]["authorization"] for r in provisions}, {f"Bearer {self.HOLDER_TOKEN}"}
        )
        self.assertEqual(len(provisions), 4, "each run sent its `{}` and its connector call")

    def test_login_with_a_repo_mints_a_fresh_token_when_the_held_one_did_not_change(self):
        """Drives `mint_repo_token` with the token read before the lock still held after it."""

        mount = self.login_mount(self.authkit())
        self.shim.put("semanticly", f"{self.host()}:acme/support", self.OLD_TOKEN)

        code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

        self.assertEqual(code, 0, err)
        self.assertEqual(self.repo_mints(mount), [{"repo": "acme/support"}])
        self.assertEqual(self.held(), REPO_SECRET)
        [listing] = self.requests_to(mount, "GET", BRANCHES_PATH)
        self.assertEqual(listing["headers"]["authorization"], f"Bearer {REPO_SECRET}")

    def test_login_with_a_repo_that_cannot_take_the_lock_within_its_wait_says_held_and_mints_nothing(
        self,
    ):
        """Drives `mint_repo_token`'s MintLockLate arm in copies whose MINT_DEADLINE is 1 s.

        The holder is another `login` stalled in its keychain store, alive
        under the lock for longer than this run's whole wait, which outlasts
        2 x MINT_DEADLINE.
        """

        lowered = self.lowered_cli(1.0)
        mount, holder = self.login_held_in_its_store(lowered)
        before = sequence(mount)

        started = time.monotonic()
        code, err = self.login_on_a_terminal(lowered, "login", "--repo", "acme/support", typed="\n")

        self.assertEqual(
            sequence(mount),
            [*before, "mint unscoped", "tool list_repos"],
            "`login` took over a live holder's lock and minted",
        )
        self.assertLess(time.monotonic() - started, 20)
        self.assertNotEqual(code, 0, err)
        said = [line for line in err.splitlines() if line.startswith("semanticly")]
        self.assertEqual(len(said), 1, err)
        before_path, after_path = contract.MINT_LOCK_HELD.format(
            path="\0", seconds="3", repo="acme/support"
        ).split("\0")
        shape = re.fullmatch(
            re.escape(f"semanticly: {before_path}") + "(.+)" + re.escape(after_path), said[0]
        )
        self.assertIsNotNone(shape, said[0])
        self.assertTrue(
            shape.group(1).startswith(str(self.home)), "the line names no path in the config folder"
        )
        self.assertIsNone(holder.poll(), "the holder ended inside its stalled store")
        self.assertIsNone(self.held())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root writes a read-only folder")
    def test_login_with_a_repo_whose_lock_create_is_refused_says_could_not_write_at_once(self):
        """H3. Drives `mint_repo_token` → `take_mint_lock` into a create a read-only folder refuses.

        The folder turns read-only at `login`'s `list_repos` read, after the
        sign-in has written `config.json` and before the mint. MINT_DEADLINE
        is 1 s, so a run that waits for the lock waits 3 s.
        """

        def list_repos(arguments):
            self.home.chmod(0o555)
            return fakes.tool_result("", REPOS)

        mount = self.login_mount(self.authkit(), list_repos=list_repos)
        self.addCleanup(self.home.chmod, 0o700)

        started = time.monotonic()
        with mock.patch.object(cli, "MINT_DEADLINE", 1.0):
            code, _, err = self.run_tty(["login", "--repo", "acme/support"], typed="1\n")
        elapsed = time.monotonic() - started

        said = [line for line in err.splitlines() if line.startswith("semanticly")]
        self.assertEqual(len(said), 1, err)
        self.assertTrue(
            said[0].startswith(f"semanticly: Could not write {self.home / cli.MINT_LOCK}: "),
            said[0],
        )
        self.assertNotIn("lock on token requests", err)
        self.assertLess(elapsed, 1.5, "`login` waited for the lock")
        self.assertNotEqual(code, 0, err)
        self.assertEqual(self.repo_mints(mount), [])
        self.assertIsNone(self.held())

    def test_a_capture_run_does_not_take_over_the_lock_from_a_login_still_in_its_keychain_store(
        self,
    ):
        """Drives `capture_mint`'s MintLockLate arm against a live holder older than 2 x MINT_DEADLINE.

        Both runs are copies whose MINT_DEADLINE is 2 s. The upload starts
        once the holder has held the lock past 2 x MINT_DEADLINE, so only the
        holder's being alive keeps the lock its own.
        """

        lowered = self.lowered_cli(2.0)
        mount, holder = self.login_held_in_its_store(lowered)
        seen = time.monotonic()
        while time.monotonic() < seen + 2 * 2.0 + 1.0:
            time.sleep(0.05)

        upload = subprocess.Popen(
            [
                sys.executable,
                str(lowered),
                "ingest",
                "--repo",
                "acme/support",
                "--kind",
                "document",
                "--file",
                str(self.document),
            ],
            env=dict(os.environ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.end, upload)
        out, err = upload.communicate(timeout=60)

        self.assertEqual(
            self.repo_mints(mount),
            [{"repo": "acme/support"}],
            "the upload took over a live holder's lock and minted",
        )
        said = [line for line in err.splitlines() if line.startswith("semanticly")]
        self.assertEqual(said, [f"semanticly: {contract.MINT_LATE.format(repo='acme/support')}"])
        self.assertNotEqual(upload.returncode, 0)
        self.assertEqual(out, "")
        self.assertIsNone(holder.poll(), "the holder ended inside its stalled store")
        self.assertIsNone(self.held())
        self.assertNotIn("tool ingest", sequence(mount))

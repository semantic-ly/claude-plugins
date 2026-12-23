"""Tests for the CLI's keychain and the token each call carries.

The keychain is `fakes.keychain_shim`, real executables named `security` and
`secret-tool` alone on `PATH`. The CLI runs them exactly as it runs the OS
tools, so every test drives `keychain_backend`, `keychain_set`, `keychain_get`
and `token_for` through the subprocess calls a real machine makes.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest.mock
import urllib.parse

import contract
import fakes
from test_init import REPO_SECRET as MINTED_SECRET
from test_init import UNSCOPED_SECRET as SIGNED_IN_SECRET
from test_login import (  # noqa: F401  The browser fixture is the module's.
    JWT,
    LoginDefaultTestCase,
    default_rows,
    setUpModule,
    tearDownModule,
)
from test_resolve import NO_TOKEN_RUN_LOGIN, ORG_DEFAULT, DefaultTestCase
from test_semanticly import CLI_PATH, CliTestCase, FakeAPI, cli

SECRET = "slt_0123456789abcdef0123456789abcdef"
REPO_SECRET = "slt_repo_fedcba9876543210fedcba98765432"
UNSCOPED_SECRET = "slt_unscoped_00112233445566778899aabbccdd"

NOT_SIGNED_IN = "Not signed in. Run `semanticly login`."
NO_REPO_TOKEN = "No token for `acme/support`. Run `semanticly init` in a terminal."
NO_KEYCHAIN = (
    "No OS keychain is available (`security`, `secret-tool` or the Windows "
    "Credential Manager), so `login` stores nothing. A script can set "
    "SEMANTICLY_TOKEN."
)


# What each command these tests run is answered. `recall` goes over `/mcp`, and
# `whoami` and `remember` over `/v1`.
SCRIPT = {
    "recall": fakes.tool_result("", {"lines": [], "text": "", "level": "read"}),
    "GET /v1/whoami": fakes.http_answer(200, {"org": "tester", "scopes": ["read"]}),
    "remember": fakes.tool_result("", {"written": []}),
}


class KeychainTestCase(CliTestCase):
    def host(self) -> str:
        return urllib.parse.urlsplit(os.environ["SEMANTICLY_API_URL"]).netloc

    def serve_without_token(self, route) -> FakeAPI:
        """A `/v1` stand-in the CLI is pointed at, with SEMANTICLY_TOKEN unset."""

        api = self.serve(route)
        os.environ.pop("SEMANTICLY_TOKEN")
        return api

    def mount_without_token(self) -> fakes.FakeMount:
        """A mount the CLI is pointed at, with SEMANTICLY_TOKEN unset."""

        mount = fakes.FakeMount(SCRIPT)
        self.addCleanup(mount.close)
        os.environ["SEMANTICLY_API_URL"] = mount.url
        os.environ.pop("SEMANTICLY_TOKEN", None)
        return mount

    def seed(self, scope: str, secret: str) -> None:
        """Stores through `keychain_set`, the road `login` and `init` take."""

        cli.keychain_set(scope, secret)

    def run_cli_calling(self, func, *args):
        """Calls `func` with stdout and stderr captured, as `run_cli` does."""

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = func(*args)
        return result, out.getvalue(), err.getvalue()

    def run_process(self, argv) -> subprocess.CompletedProcess:
        """The real file in a child, so a tool's output would reach its streams."""

        return subprocess.run(
            [sys.executable, str(CLI_PATH), *argv],
            env=dict(os.environ),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def everything_under_home(self) -> str:
        return "".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in self.home.rglob("*")
            if p.is_file()
        )


# --- the token for each call -----------------------------------------------


class TokenOrderTests(KeychainTestCase):
    def test_semanticly_token_wins_over_the_keychain(self):
        """Drives `token_for`'s first arm through `cmd_recall` and `cmd_remember`."""

        api = self.mount_without_token()
        shim = self.install_keychain()
        self.seed("acme/support", REPO_SECRET)
        self.seed("*", UNSCOPED_SECRET)
        seeded_calls = len(shim.calls())
        os.environ["SEMANTICLY_TOKEN"] = "slt_ci"

        for argv in (
            ["recall", "--repo", "acme/support", "q"],
            ["remember", "--repo", "acme/support", "a fact"],
            ["whoami"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(api.requests[-1]["headers"]["authorization"], "Bearer slt_ci")
        self.assertEqual(
            len(shim.calls()), seeded_calls, "SEMANTICLY_TOKEN set means the keychain is never read"
        )

    def test_a_malformed_semanticly_token_is_refused_without_echoing_it(self):
        """Drives `token_for`'s first arm against TOKEN_RULE, in a child process.

        An interior newline or control character would reach `http.client`,
        which raises with the header value in its message. The refusal comes
        first and never prints the value.
        """

        api = self.mount_without_token()
        for value in ("slt_secret\nInjected: 1", "slt_sec\x01ret"):
            with self.subTest(value=value):
                os.environ["SEMANTICLY_TOKEN"] = value
                done = self.run_process(["whoami"])
                self.assertEqual(done.returncode, cli.EXIT_USAGE, done.stderr)
                self.assertEqual(
                    done.stderr.strip(), "semanticly: SEMANTICLY_TOKEN is not a token."
                )
                self.assertNotIn("slt_sec", done.stderr + done.stdout)
        self.assertEqual(api.requests, [])

    def test_a_repos_token_wins_over_the_unscoped_one(self):
        """Drives `token_for`'s keychain arms through `cmd_recall` and `cmd_whoami`."""

        api = self.mount_without_token()
        shim = self.install_keychain()
        self.seed("acme/support", REPO_SECRET)
        self.seed("*", UNSCOPED_SECRET)
        self.assertEqual(
            shim.entries(),
            {
                ("semanticly", f"{self.host()}:acme/support"): REPO_SECRET,
                ("semanticly", f"{self.host()}:*"): UNSCOPED_SECRET,
            },
        )

        code, _, err = self.run_cli(["recall", "--repo", "acme/support", "q"])
        self.assertEqual(code, 0, err)
        self.assertEqual(api.requests[-1]["headers"]["authorization"], f"Bearer {REPO_SECRET}")

        code, _, err = self.run_cli(["recall", "--repo", "acme/other", "q"])
        self.assertEqual(code, 0, err)
        self.assertEqual(
            api.requests[-1]["headers"]["authorization"],
            f"Bearer {UNSCOPED_SECRET}",
            "a read with no repository token falls back to the unscoped one",
        )

        code, _, err = self.run_cli(["whoami"])
        self.assertEqual(code, 0, err)
        self.assertEqual(api.requests[-1]["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")

    def test_no_token_says_run_login(self):
        """Drives `token_for`'s last arm, with an empty keychain and with none."""

        api = self.mount_without_token()
        for tools in ((), ("security", "secret-tool")):
            with self.subTest(tools=tools):
                self.install_keychain(tools)
                code, _, err = self.run_cli(["recall", "--repo", "acme/support", "q"])
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn(NOT_SIGNED_IN, err)
                code, _, err = self.run_cli(["whoami"])
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn(NOT_SIGNED_IN, err)
        self.assertEqual(api.requests, [])

    def test_a_write_with_no_repos_token_says_run_init(self):
        """Drives `token_for(write=True)` through `cmd_remember` and `cmd_ingest`."""

        api = self.mount_without_token()
        self.install_keychain()
        self.seed("*", UNSCOPED_SECRET)
        self.seed("acme/other", REPO_SECRET)

        prepared = self.home / "slice.json"
        prepared.write_text('[{"uuid": "u1", "role": "user", "content": []}]', encoding="utf-8")
        for argv in (
            ["remember", "--repo", "acme/support", "a fact"],
            ["ingest", "--repo", "acme/support", "--session-id", "s", "--file", str(prepared)],
        ):
            with self.subTest(command=argv[0]):
                code, _, err = self.run_cli(argv)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertIn(NO_REPO_TOKEN, err)
                self.assertNotIn(UNSCOPED_SECRET, err)
        self.assertEqual(api.requests, [], "the refusal comes before any request")


class DefaultWriteTokenTests(DefaultTestCase):
    def test_a_write_under_a_default_with_no_repository_token_says_run_login(self):
        """Drives `token_for(write=True)` under a default, with only the unscoped token stored."""

        prepared = self.home / "slice.json"
        prepared.write_text('[{"uuid": "u1", "role": "user", "content": []}]', encoding="utf-8")
        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        for argv in (
            ["remember", "a fact"],
            ["ingest", "--session-id", "s", "--file", str(prepared)],
        ):
            with self.subTest(command=argv[0]):
                mount.requests.clear()
                code, out, err = self.run_cli(argv)
                self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
                self.assertIn(NO_TOKEN_RUN_LOGIN, err)
                self.assertNotIn("semanticly init", err)
                self.assertNotIn(UNSCOPED_SECRET, err)
                self.assertEqual(self.tool_names(mount), ["list_repos"])


# --- the keychain entries ----------------------------------------------------


class KeychainBackendTests(KeychainTestCase):
    def test_the_security_shim_receives_the_secret_on_stdin_and_never_argv(self):
        """Drives `keychain_set` and `keychain_get` over `security` on darwin."""

        api = self.mount_without_token()
        shim = self.install_keychain()
        with unittest.mock.patch.object(cli.sys, "platform", "darwin"):
            self.assertEqual(cli.keychain_backend(), str(self.tools / "security"))
            _, out, err = self.run_cli_calling(cli.keychain_set, "acme/support", SECRET)
            self.assertEqual(cli.keychain_get("acme/support"), SECRET)
            self.assertIsNone(cli.keychain_get("acme/missing"))
            rc, rout, rerr = self.run_cli(["recall", "--repo", "acme/support", "q"])

        self.assertEqual(rc, 0, rerr)
        self.assertEqual(api.requests[-1]["headers"]["authorization"], f"Bearer {SECRET}")
        account = f"{self.host()}:acme/support"
        self.assertEqual(shim.entries(), {("semanticly", account): SECRET})

        calls = shim.calls()
        self.assertTrue(calls)
        self.assertEqual({c["tool"] for c in calls}, {"security"})
        store = calls[0]
        self.assertEqual(store["argv"], ["-i"])
        self.assertIn("add-generic-password -U -s semanticly", store["stdin"])
        self.assertIn(SECRET, store["stdin"])
        for call in calls:
            self.assertNotIn(SECRET, " ".join(call["argv"]), "the secret reached argv")
        self.assertIn(
            ["find-generic-password", "-s", "semanticly", "-a", account, "-w"],
            [c["argv"] for c in calls],
        )

        for stream in (out, err, rout, rerr):
            self.assertNotIn(SECRET, stream)
        self.assertNotIn(SECRET, self.everything_under_home())

    def test_a_looked_up_secret_never_reaches_the_cli_s_own_streams(self):
        """Drives `keychain_get` in a child on this machine's own backend.

        Both shims print the secret on a lookup, as the real tools do, so a
        child that let the tool inherit its stdout would show it here.
        """

        api = self.mount_without_token()
        self.install_keychain()
        self.seed("acme/support", SECRET)
        run = self.run_process(["recall", "--repo", "acme/support", "q"])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(api.requests[-1]["headers"]["authorization"], f"Bearer {SECRET}")
        self.assertNotIn(SECRET, run.stdout)
        self.assertNotIn(SECRET, run.stderr)

    def test_a_secret_that_could_break_the_command_line_is_refused(self):
        """Drives `keychain_set`'s check before it writes on `security -i`'s stdin."""

        self.mount_without_token()
        shim = self.install_keychain()
        with unittest.mock.patch.object(cli.sys, "platform", "darwin"):
            for secret in (
                "slt_a\nadd-generic-password -s x -a y -w z",
                'slt_"quoted"',
                "slt_ space",
                "",
            ):
                with self.subTest(secret=secret):
                    with self.assertRaises(cli.CliError) as caught:
                        cli.keychain_set("acme/support", secret)
                    self.assertNotIn("slt_", str(caught.exception))
        self.assertEqual(shim.calls(), [], "nothing reached the tool")

    def test_windows_stores_and_reads_through_the_credential_manager(self):
        """Drives `keychain_set` and `keychain_get` on win32 over a stand-in store.

        The stand-in replaces the two advapi32 calls alone, so the target
        name, the read-back and the token rule are the CLI's own.
        """

        self.mount_without_token()
        shim = self.install_keychain()
        store: dict[str, str] = {}

        def write(target, account, secret):
            store[target] = secret
            return True

        with (
            unittest.mock.patch.object(cli.sys, "platform", "win32"),
            unittest.mock.patch.object(cli, "wincred_write", write),
            unittest.mock.patch.object(cli, "wincred_read", store.get),
        ):
            self.assertEqual(cli.keychain_backend(), cli.WINDOWS_CREDENTIALS)
            cli.keychain_set("acme/support", SECRET)
            self.assertEqual(cli.keychain_get("acme/support"), SECRET)
            self.assertIsNone(cli.keychain_get("acme/missing"))
            store["semanticly:" + f"{self.host()}:acme/bad"] = "not a token!"
            with self.assertRaises(cli.CliError) as caught:
                cli.keychain_get("acme/bad")
            self.assertNotIn("not a token!", str(caught.exception))

        self.assertEqual(store["semanticly:" + f"{self.host()}:acme/support"], SECRET)
        self.assertEqual(shim.calls(), [], "no keychain tool runs on Windows")

    def test_a_refused_windows_write_is_said_and_stores_nothing(self):
        self.mount_without_token()
        with (
            unittest.mock.patch.object(cli.sys, "platform", "win32"),
            unittest.mock.patch.object(cli, "wincred_write", lambda *a: False),
            unittest.mock.patch.object(cli, "wincred_read", lambda target: None),
        ):
            with self.assertRaises(cli.CliError) as caught:
                cli.keychain_set("acme/support", SECRET)
        self.assertIn("Windows Credential Manager", str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))

    def test_the_credential_manager_calls_answer_nothing_off_windows(self):
        if sys.platform == "win32":
            self.skipTest("this machine has the Credential Manager")
        self.assertIsNone(cli.wincred_read("semanticly:anything"))
        self.assertFalse(cli.wincred_write("semanticly:anything", "anything", SECRET))

    def test_secret_tool_stores_and_looks_up_by_service_and_account(self):
        """Drives `keychain_set` and `keychain_get` over `secret-tool` off darwin."""

        self.mount_without_token()
        shim = self.install_keychain()
        with unittest.mock.patch.object(cli.sys, "platform", "linux"):
            self.assertEqual(
                cli.keychain_backend(),
                str(self.tools / "secret-tool"),
                "`security` is not used off macOS",
            )
            _, out, err = self.run_cli_calling(cli.keychain_set, "*", SECRET)
            self.assertEqual(cli.keychain_get("*"), SECRET)
            self.assertIsNone(cli.keychain_get("acme/support"))

        account = f"{self.host()}:*"
        store, lookup = shim.calls()[0], shim.calls()[1]
        self.assertEqual(store["argv"][0], "store")
        self.assertTrue(store["argv"][1].startswith("--label="))
        self.assertEqual(store["argv"][2:], ["service", "semanticly", "account", account])
        self.assertEqual(store["stdin"], SECRET)
        self.assertEqual(lookup["argv"], ["lookup", "service", "semanticly", "account", account])
        for call in shim.calls():
            self.assertNotIn(SECRET, " ".join(call["argv"]))
        for stream in (out, err):
            self.assertNotIn(SECRET, stream)
        self.assertNotIn(SECRET, self.everything_under_home())

    def test_no_keychain_tool_refuses_to_store(self):
        """Drives `keychain_backend`'s None arm through `keychain_set` and `keychain_get`."""

        self.mount_without_token()
        self.assertIsNone(cli.keychain_backend())
        with self.assertRaises(cli.CliError) as caught:
            cli.keychain_set("*", SECRET)
        self.assertEqual(str(caught.exception), NO_KEYCHAIN)
        self.assertIsNone(cli.keychain_get("*"))
        self.assertNotIn(SECRET, self.everything_under_home())

    def test_the_account_never_carries_userinfo(self):
        """Drives `keychain_account` over a base URL holding a password."""

        api = self.mount_without_token()
        shim = self.install_keychain()
        parsed = urllib.parse.urlsplit(api.url)
        os.environ["SEMANTICLY_API_URL"] = f"http://bob:hunter2@{parsed.netloc}/v1"
        cli.keychain_get("*")
        self.assertNotIn("hunter2", repr(shim.calls()))
        self.assertNotIn("bob", repr(shim.calls()))


# --- deleting an entry (Task 15.184) -----------------------------------------


class FakeCall:
    """One advapi32 function. It records its arguments and keeps what `wincred_api` declares."""

    def __init__(self, answer=None) -> None:
        self.answer = answer
        self.calls: list[tuple] = []
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.answer


class FakeAdvapi32:
    """advapi32 as `ctypes.WinDLL` would load it, with CredDeleteW answering `deleted`."""

    def __init__(self, deleted: bool) -> None:
        self.CredWriteW = FakeCall(True)
        self.CredReadW = FakeCall(False)
        self.CredFree = FakeCall(None)
        self.CredDeleteW = FakeCall(deleted)


class KeychainDeleteTests(KeychainTestCase):
    """C-196. `keychain_delete` runs each backend's call and trusts only the read-back.

    A delete counts as done when the call returns without raising and
    answers anything but False, and as failed when it raises `CliError` or
    answers False. The plan does not say which of the two the build uses.
    """

    def deleted(self, scope: str) -> bool:
        delete = getattr(cli, "keychain_delete", None)
        self.assertIsNotNone(delete, "`keychain_delete` is not built (Task 15.184)")
        try:
            answered = delete(scope)
        except cli.CliError:
            return False
        return answered is not False

    def account(self, scope: str = "acme/support") -> str:
        return f"{self.host()}:{scope}"

    def assert_no_secret_on_argv(self, shim: fakes.KeychainShim) -> None:
        for call in shim.calls():
            self.assertNotIn(SECRET, " ".join(call["argv"]), "the secret reached argv")

    def test_security_deletes_by_service_and_account_and_reads_back_to_confirm(self):
        """Drives `keychain_delete` over `security` on darwin. Exits 0 and 44 each go to the read-back."""

        self.mount_without_token()
        shim = self.install_keychain()
        with unittest.mock.patch.object(cli.sys, "platform", "darwin"):
            self.seed("acme/support", SECRET)
            before = len(shim.calls())
            with self.subTest(exit="0, deleted"):
                self.assertTrue(self.deleted("acme/support"))
                self.assertNotIn(("semanticly", self.account()), shim.entries())
                calls = shim.calls()[before:]
                self.assertEqual(
                    calls[0]["argv"],
                    ["delete-generic-password", "-s", "semanticly", "-a", self.account()],
                )
                self.assertIn(
                    ["find-generic-password", "-s", "semanticly", "-a", self.account(), "-w"],
                    [c["argv"] for c in calls[1:]],
                    "no read-back followed the delete",
                )
            with self.subTest(exit="44, nothing found"):
                self.assertTrue(self.deleted("acme/missing"))
            with self.subTest(exit="51, any other"):
                self.seed("acme/support", SECRET)
                shim.answer_delete(51, keep=True)
                self.assertFalse(self.deleted("acme/support"))
                shim.answer_delete(51, keep=False)
                self.assertFalse(self.deleted("acme/support"))
        self.assert_no_secret_on_argv(shim)

    def test_secret_tool_clears_by_service_and_account_and_the_read_back_decides(self):
        """Drives `keychain_delete` over `secret-tool` off darwin. Exit 1 goes to the read-back."""

        self.mount_without_token()
        shim = self.install_keychain()
        with unittest.mock.patch.object(cli.sys, "platform", "linux"):
            self.seed("acme/support", SECRET)
            before = len(shim.calls())
            with self.subTest(exit="0, deleted"):
                self.assertTrue(self.deleted("acme/support"))
                self.assertNotIn(("semanticly", self.account()), shim.entries())
                calls = shim.calls()[before:]
                self.assertEqual(
                    calls[0]["argv"], ["clear", "service", "semanticly", "account", self.account()]
                )
                self.assertIn(
                    ["lookup", "service", "semanticly", "account", self.account()],
                    [c["argv"] for c in calls[1:]],
                    "no read-back followed the delete",
                )
            with self.subTest(exit="1, nothing matched"):
                self.assertTrue(self.deleted("acme/missing"))
            with self.subTest(exit="1, a locked collection kept the item"):
                self.seed("acme/support", SECRET)
                shim.answer_delete(1, keep=True)
                self.assertFalse(self.deleted("acme/support"))
        self.assert_no_secret_on_argv(shim)

    def test_windows_deletes_through_cred_delete_w_and_reads_back_to_confirm(self):
        """Drives `keychain_delete` on win32 over a stand-in advapi32 and Credential Manager store.

        The stand-in replaces `ctypes.WinDLL`, `ctypes.get_last_error` and the
        read alone, so `wincred_api`'s declarations and the target are the CLI's own.
        """

        from ctypes import wintypes

        self.mount_without_token()
        shim = self.install_keychain()
        target = f"semanticly:{self.account()}"
        cases = (
            ("TRUE, deleted", True, 0, None, True),
            ("FALSE with 1168, not found", False, 1168, None, True),
            ("FALSE with 5, access denied", False, 5, None, False),
        )
        for name, answer, error, left, expected in cases:
            with self.subTest(call=name):
                advapi32 = FakeAdvapi32(answer)
                with (
                    unittest.mock.patch.object(cli.sys, "platform", "win32"),
                    unittest.mock.patch("ctypes.WinDLL", lambda *a, **k: advapi32, create=True),
                    unittest.mock.patch("ctypes.get_last_error", lambda: error, create=True),
                    unittest.mock.patch.object(cli, "wincred_read", lambda t: left),
                ):
                    self.assertEqual(self.deleted("acme/support"), expected)
                self.assertEqual(advapi32.CredDeleteW.calls, [(target, 1, 0)])
                self.assertEqual(
                    advapi32.CredDeleteW.argtypes,
                    [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD],
                )
                self.assertEqual(advapi32.CredDeleteW.restype, wintypes.BOOL)
        self.assertEqual(shim.calls(), [], "no keychain tool runs on Windows")

    def test_a_read_back_that_still_finds_the_token_is_a_failure(self):
        """Drives each backend's success answer with the entry left in place."""

        self.mount_without_token()
        shim = self.install_keychain()
        for platform in ("darwin", "linux"):
            with (
                self.subTest(platform=platform),
                unittest.mock.patch.object(cli.sys, "platform", platform),
            ):
                self.seed("acme/support", SECRET)
                shim.answer_delete(0, keep=True)
                self.assertFalse(self.deleted("acme/support"))
                shim.answer_delete(None)
        with self.subTest(platform="win32"):
            advapi32 = FakeAdvapi32(True)
            with (
                unittest.mock.patch.object(cli.sys, "platform", "win32"),
                unittest.mock.patch("ctypes.WinDLL", lambda *a, **k: advapi32, create=True),
                unittest.mock.patch("ctypes.get_last_error", lambda: 0, create=True),
                unittest.mock.patch.object(cli, "wincred_read", lambda t: SECRET),
            ):
                self.assertFalse(self.deleted("acme/support"))


# --- the time each stored mint records -------------------------------------------

MINT_TIMES = "mint-times.json"
OLD_SECRET = "slt_repo_old_00112233445566778899aabbcc"
SESSION = "s-mint-times"
ACCEPTED = {
    "id": "ib_1",
    "repo": "acme/support",
    "branch": "agents/tester",
    "accepted_through": "u1",
    "status": "queued",
    "note": "queued",
}
EXPIRED = {"error": {"code": contract.TOKEN_EXPIRED, "message": "The token has expired."}}


class MintTimeTests(LoginDefaultTestCase):
    """Each road that stores a repository's token, run against its own mount.

    A mount's port is part of the keychain account, so one test's roads never
    share an account.
    """

    def times(self) -> dict:
        path = self.home / MINT_TIMES
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def account(self, mount: fakes.FakeMount) -> str:
        return f"{urllib.parse.urlsplit(mount.url).netloc}:acme/support"

    def reset(self) -> None:
        """No marker, config or announcement is left from the road before."""

        for path in (self.marker(), self.home / "config.json", self.home / "announced.json"):
            path.unlink(missing_ok=True)

    def prepared_slice(self):
        path = self.home / "slice.json"
        path.write_text(
            json.dumps(
                [{"uuid": "u1", "role": "user", "content": [{"type": "text", "text": "one"}]}]
            ),
            encoding="utf-8",
        )
        return path

    def upload(self) -> tuple[int, str, str]:
        return self.run_cli(
            [
                "ingest",
                "--repo",
                "acme/support",
                "--session-id",
                SESSION,
                "--file",
                str(self.prepared_slice()),
            ]
        )

    def login_under_a_default(self):
        mount = self.default_mount()
        return mount, self.run_tty(["login"])

    def login_with_a_repo(self):
        mount = self.login_mount(self.authkit())
        return mount, self.run_tty(["login", "--repo", "acme/support"], typed="2\n")

    def init(self):
        mount = self.mount()
        self.sign_in(repo_token=False)
        return mount, self.run_tty(["init", "--repo", "acme/support"], typed="1\n")

    def capture_mint(self, *, store: bool = True):
        mount = self.new_server(ingest=fakes.tool_result("Accepted.", ACCEPTED))
        self.sign_in(repo_token=False)
        self.shim.refuse_store(not store)
        self.marker().write_text("acme/support\n", encoding="utf-8")
        return mount, self.upload()

    def expiry_arm(self):
        mount = self.new_server(
            ingest=[
                fakes.http_answer(contract.TOKEN_EXPIRED_STATUS, EXPIRED),
                fakes.tool_result("Accepted.", ACCEPTED),
            ]
        )
        self.sign_in(repo_token=False)
        cli.keychain_set("acme/support", OLD_SECRET)
        (self.home / MINT_TIMES).write_text(
            json.dumps({"minted": {self.account(mount): time.time() - 7200}}), encoding="utf-8"
        )
        self.marker().write_text("acme/support\n", encoding="utf-8")
        with unittest.mock.patch.object(cli, "EXPIRED_TOKEN_CODES", (contract.TOKEN_EXPIRED,)):
            return mount, self.upload()

    def start_run(self):
        mount = self.new_server(list_repos=fakes.repos_answer(default_rows(), ORG_DEFAULT))
        self.sign_in(repo_token=False)
        key = f"tester@{urllib.parse.urlsplit(mount.url).netloc}:acme/support"
        (self.home / "announced.json").write_text(
            json.dumps(
                {
                    "announced": {
                        key: {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": "write"}
                    }
                }
            ),
            encoding="utf-8",
        )
        return mount, self.run_cli(["resolve-repo", f"--session={SESSION}"])

    def test_every_stored_mint_records_its_time(self):
        """C-260. Drives each road's store into `mint-times.json`, under `minted`.

        The key is the API host and the repository. A mint the keychain did
        not store writes none, and the file holds no token.
        """

        roads = {
            "login under a default": self.login_under_a_default,
            "login --repo": self.login_with_a_repo,
            "init": self.init,
            "the capture mint": self.capture_mint,
            "the expiry arm": self.expiry_arm,
            "the start run": self.start_run,
        }
        for road, run in roads.items():
            with self.subTest(road=road):
                self.reset()
                before = time.time()
                mount, (code, _, err) = run()
                self.assertEqual(code, 0, err)
                minted = self.times().get("minted", {})
                self.assertIn(self.account(mount), minted, "the store recorded no time")
                self.assertGreaterEqual(minted[self.account(mount)], before - 1)
                self.assertLessEqual(minted[self.account(mount)], time.time() + 1)
                self.assertEqual(
                    self.shim.entries()[("semanticly", self.account(mount))], MINTED_SECRET
                )
                text = (self.home / MINT_TIMES).read_text(encoding="utf-8")
                for secret in (MINTED_SECRET, SIGNED_IN_SECRET, OLD_SECRET, JWT):
                    self.assertNotIn(secret, text, "the file holds a token")

        with self.subTest(road="a mint the keychain did not store"):
            self.reset()
            self.addCleanup(self.shim.refuse_store, False)
            mount, (code, _, err) = self.capture_mint(store=False)
            self.assertNotEqual(code, 0, err)
            self.assertNotIn(self.account(mount), self.times().get("minted", {}))
            path = self.home / MINT_TIMES
            self.assertNotIn(
                MINTED_SECRET, path.read_text(encoding="utf-8") if path.exists() else ""
            )

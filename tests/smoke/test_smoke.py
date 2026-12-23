"""Smoke tests that run on Windows as well as macOS and Linux.

Stdlib `unittest`, run from the repo root:

    python3 -m unittest discover -s tests/smoke -t tests/smoke

The CLI and plugin suites stand in for the OS keychain with executables on
`PATH`, which Windows cannot run. These tests need no stand-in. They start the
real CLI and the real hooks in an empty project, where nothing is bound and
nothing reaches the network, and on Windows they store one token in the real
Credential Manager.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN = REPO_ROOT / "plugins" / "semanticly"
CLI_PATH = PLUGIN / "scripts" / "semanticly"
HOOKS = ("session-start.sh", "sweep.sh", "prompt-recall.sh", "ingest.sh", "memory.sh")
WINDOWS = sys.platform == "win32"
SECRET = "slt_0123456789abcdef0123456789abcdef"

# Contract §11.1's reminder, then question D100's sentence (Task 15.13), as in `strings.py`.
UNBOUND = (
    "Semantic.ly isn't bound to this project; run `/semanticly:init`. A repository you chose in "
    "Cowork or on Claude.ai does not apply to the plugin's hooks and commands here, and "
    "`semanticly init` in your own terminal writes the .semanticly file that does."
)


def find_bash() -> str | None:
    """Git Bash on Windows, where a bare `bash` can be WSL's, else `bash` on PATH."""

    if WINDOWS:
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
            candidate = Path(root or "") / "Git" / "bin" / "bash.exe"
            if root and candidate.is_file():
                return str(candidate)
    return shutil.which("bash")


BASH = find_bash()


def load_cli():
    loader = SourceFileLoader("semanticly_smoke_cli", str(CLI_PATH))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Listener:
    """A loopback server that records each request, counts connections and answers 503.

    It stands where the API's origin would, so the CLI and the hooks never
    reach a real server, whatever the machine's keychain holds.
    """

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.records: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append(f"{self.command} {self.path}")
                outer.records.append(
                    {
                        "method": self.command,
                        "target": self.path,
                        "headers": dict(self.headers.items()),
                        "body": body,
                    }
                )
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

        class Server(ThreadingHTTPServer):
            def get_request(self):
                accepted = super().get_request()
                outer.connections += 1
                return accepted

        self.connections = 0
        self.server = Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class SmokeTestCase(unittest.TestCase):
    """An empty project and config home, so no hook finds a repository or a token.

    `SEMANTICLY_API_URL` points at a loopback listener, so no run can reach
    the real server.
    """

    def setUp(self):
        self.listener = Listener()
        self.addCleanup(self.listener.close)
        self._scratch = TemporaryDirectory()
        self.addCleanup(self._scratch.cleanup)
        self.scratch = Path(self._scratch.name)
        self.project = self.scratch / "project"
        self.project.mkdir()
        self.env = {
            **os.environ,
            "SEMANTICLY_HOME": (self.scratch / "home").as_posix(),
            "CLAUDE_PROJECT_DIR": self.project.as_posix(),
            "CLAUDE_PLUGIN_ROOT": PLUGIN.as_posix(),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in [n for n in self.env if n.lower().endswith("_proxy")]:
            del self.env[name]
        # A run inside Claude Code would otherwise read no terminal and change what a
        # command does, so neither marker reaches a child.
        for name in (
            "SEMANTICLY_TOKEN",
            "CLAUDE_PLUGIN_OPTION_API_URL",
            "CLAUDECODE",
            "CLAUDE_CODE_CHILD_SESSION",
        ):
            self.env.pop(name, None)
        self.env["SEMANTICLY_API_URL"] = self.listener.url
        # `*` also stops the macOS system-proxy lookup.
        self.env["no_proxy"] = self.env["NO_PROXY"] = "*"

    def check_isolation(self) -> None:
        """Fails the test before a subprocess starts when a request could leave the machine."""

        env = self.env
        origin = urlsplit(env.get("SEMANTICLY_API_URL", ""))
        problems = []
        if origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "localhost", "::1"):
            problems.append(
                f"SEMANTICLY_API_URL is {env.get('SEMANTICLY_API_URL')!r}, not a loopback origin"
            )
        problems += [
            f"{name} is set"
            for name in env
            if name.lower().endswith("_proxy") and name.lower() != "no_proxy"
        ]
        problems += [
            f"{name} is {env.get(name)!r}, not '*'"
            for name in ("no_proxy", "NO_PROXY")
            if env.get(name) != "*"
        ]
        if env.get("CLAUDE_PLUGIN_OPTION_API_URL"):
            problems.append("CLAUDE_PLUGIN_OPTION_API_URL is set")
        if problems:
            self.fail("the smoke suite could reach beyond loopback: " + "; ".join(problems))

    def run_command(
        self, argv: list[str], stdin: str = "", *, binary: bool = False
    ) -> subprocess.CompletedProcess:
        """Every smoke subprocess starts here, after `check_isolation`."""

        self.check_isolation()
        if binary:
            return subprocess.run(
                argv,
                input=stdin.encode("utf-8"),
                capture_output=True,
                timeout=120,
                env=self.env,
                cwd=str(self.project),
            )
        return subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            env=self.env,
            cwd=str(self.project),
        )


class Origin(SmokeTestCase):
    """The suite never reaches the real server, so a signed-in machine sends it nothing."""

    def test_the_suite_points_at_a_loopback_origin(self):
        """Reads the environment a subprocess receives, and the config the CLI would read.

        The origin names are the two that `resolve_host` reads. A runner's own
        `*_API_URL`, such as `GITHUB_API_URL`, never picks the CLI's origin.

        Windows upper-cases environment names, so its child sees one `NO_PROXY`.
        """

        probe = (
            "import json, os; print(json.dumps({k: v for k, v in os.environ.items() "
            "if k in ('SEMANTICLY_API_URL', 'CLAUDE_PLUGIN_OPTION_API_URL', "
            "'SEMANTICLY_TOKEN') or k.lower().endswith('_proxy')}))"
        )
        done = self.run_command([sys.executable, "-c", probe])
        received = json.loads(done.stdout)
        no_proxy = {"NO_PROXY": "*"} if WINDOWS else {"no_proxy": "*", "NO_PROXY": "*"}
        self.assertEqual(received, {"SEMANTICLY_API_URL": self.listener.url, **no_proxy})
        host = urlsplit(received["SEMANTICLY_API_URL"])
        self.assertIn(host.hostname, ("127.0.0.1", "localhost", "::1"))
        with socket.create_connection((host.hostname, host.port), timeout=5):
            pass

    def test_the_cli_sends_its_requests_to_the_pinned_listener(self):
        self.env["SEMANTICLY_TOKEN"] = SECRET
        self.run_command([sys.executable, str(CLI_PATH), "whoami"])
        self.assertTrue(self.listener.requests, "the CLI never reached the pinned origin")


class Cli(SmokeTestCase):
    def test_the_cli_prints_its_help_under_this_python(self):
        done = self.run_command([sys.executable, str(CLI_PATH), "--help"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: semanticly", done.stdout)

    @unittest.skipIf(BASH is None, "no bash to run the file through")
    def test_the_cli_runs_as_a_command_and_finds_a_python_itself(self):
        done = self.run_command([BASH, "-c", '"$0" --help', CLI_PATH.as_posix()])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: semanticly", done.stdout)

    @unittest.skipUnless(WINDOWS and shutil.which("py"), "the `py` launcher is Windows only")
    def test_the_py_launcher_runs_the_cli_when_told_its_version(self):
        """A bare `py <file>` acts on the file's `#!/bin/sh` line. `py -3` does not."""

        done = self.run_command(["py", "-3", str(CLI_PATH), "--help"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: semanticly", done.stdout)

    def test_a_signed_out_call_with_no_repo_says_run_login(self):
        done = self.run_command([sys.executable, str(CLI_PATH), "recall", "refunds"])
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(done.stderr, "semanticly: Not signed in. Run `semanticly login`.\n")
        self.assertEqual(self.listener.connections, 0, "a signed-out call reached the origin")

    def test_resolve_repo_prints_one_json_line_with_no_carriage_return(self):
        """Drives the real file's `resolve-repo` on a signed-out machine, reading raw bytes."""

        done = self.run_command([sys.executable, str(CLI_PATH), "resolve-repo"], binary=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(b"\r", done.stdout + done.stderr)
        self.assertEqual(done.stdout.count(b"\n"), 1)
        self.assertEqual(json.loads(done.stdout)["reason"], "not_signed_in")
        self.assertEqual(self.listener.connections, 0)

    def test_a_non_ascii_fact_survives_the_cli_s_streams(self):
        """Drives `use_utf8_streams` through `remember`'s stdin and its refusal on stderr."""

        done = self.run_command(
            [sys.executable, str(CLI_PATH), "remember", "--repo", "acme/suppørt—x"],
            stdin="Die Frist beträgt 30 Tage — 見本\n",
        )
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("acme/suppørt—x", done.stderr)


@unittest.skipIf(BASH is None, "the hooks are bash scripts")
class Hooks(SmokeTestCase):
    PAYLOAD = json.dumps(
        {
            "session_id": "smoke-1",
            "prompt": "what do we know? — 見本",
            "transcript_path": "/nonexistent/smoke-1.jsonl",
        }
    )

    def run_hook(self, name: str) -> subprocess.CompletedProcess:
        return self.run_command([BASH, (PLUGIN / "hooks" / name).as_posix()], self.PAYLOAD)

    def test_the_finder_names_a_python_that_runs(self):
        script = '. "$0"; [ -n "$py" ] && "$py" -c "print(1)"'
        done = self.run_command(
            [BASH, "-c", script, (PLUGIN / "hooks" / "find-python.sh").as_posix()]
        )
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "1"), done.stderr)

    def test_no_hook_opens_a_connection_on_a_signed_out_machine(self):
        """Five hooks, the real OS keychain and a listener that must see no connection."""

        for name in HOOKS:
            with self.subTest(hook=name):
                done = self.run_hook(name)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertLessEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertEqual(self.listener.connections, 0, "a hook opened a connection")
        self.assertEqual((self.listener.requests, self.listener.records), ([], []))

    def test_every_hook_exits_zero_in_an_unbound_project(self):
        for name in HOOKS:
            with self.subTest(hook=name):
                done = self.run_hook(name)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertLessEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertNotIn("no Python", done.stderr)
                self.assertNotIn("no runnable CLI", done.stderr)

    def test_no_hook_reader_prints_a_carriage_return(self):
        """Windows text streams add one per line, and the hook's shell would keep it."""

        for script, argv in (("hook_inputs.py", ["session-start"]), ("prompt_inputs.py", [""])):
            with self.subTest(script=script):
                done = self.run_command(
                    [sys.executable, str(PLUGIN / "hooks" / script), *argv],
                    self.PAYLOAD,
                    binary=True,
                )
                self.assertNotIn(b"\r", done.stdout + done.stderr)

        done = self.run_command([sys.executable, str(CLI_PATH), "recall", "refunds"], binary=True)
        self.assertNotIn(b"\r", done.stdout + done.stderr)

    def test_session_start_reminds_an_unbound_project_to_bind(self):
        done = self.run_hook("session-start.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            json.loads(done.stdout),
            {
                "systemMessage": UNBOUND,
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": (
                        "This project has no Semantic.ly repository the plugin can use. No "
                        ".semanticly file names one, and the plugin could not learn whether an "
                        "organization default applies. A repository the person chose in Cowork or "
                        "on Claude.ai does not apply to the plugin's hooks and commands here. Once "
                        "`semanticly login` works in their own terminal, outside Claude Code, the "
                        "person can write a .semanticly file there by running `semanticly init`."
                    ),
                },
            },
        )

    def test_a_bound_project_reaches_the_cli_and_stops_at_the_missing_token(self):
        """The hook reads `.semanticly`, runs the CLI, and logs its refusal in one line."""

        (self.project / ".semanticly").write_text("acme/support\n", encoding="utf-8")
        self.env["SEMANTICLY_API_URL"] = "http://127.0.0.1:9"
        done = self.run_hook("prompt-recall.sh")
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)
        self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)
        self.assertIn("semanticly[prompt-recall]:", done.stderr)


@unittest.skipUnless(WINDOWS, "the Credential Manager is Windows only")
class WindowsCredentials(unittest.TestCase):
    def test_the_real_credential_manager_round_trips_a_token(self):
        cli = load_cli()
        account = "semanticly-smoke.invalid:acme/support"
        target = cli.wincred_target(account)
        self.assertTrue(cli.wincred_write(target, account, SECRET))
        self.assertEqual(cli.wincred_read(target), SECRET)
        self.assertIsNone(cli.wincred_read(target + "-missing"))

    def test_the_keychain_calls_use_it(self):
        cli = load_cli()
        origin = "https://semanticly-smoke.invalid"
        self.assertEqual(cli.keychain_backend(), cli.WINDOWS_CREDENTIALS)
        cli.keychain_set("acme/smoke", SECRET, origin=origin)
        self.assertEqual(cli.keychain_get("acme/smoke", origin=origin), SECRET)
        self.assertIsNone(cli.keychain_get("acme/none", origin=origin))


if __name__ == "__main__":
    unittest.main()

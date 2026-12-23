"""Tests for the CLI at `plugins/semanticly/scripts/semanticly`.

Stdlib `unittest`, run from the repo root:

    python3 -m unittest discover -s tests/cli -t tests/cli

They live here rather than under a console app's `tests/` because the CLI is not
part of the Django app: it needs no settings module, no database and no
`pytest`, and putting it in the Django suite would make the plugin's runtime
depend on a service it never talks to.

Every test drives the real request-and-render path. The API is a stdlib HTTP
server that answers what `/v1` answers, so a test's setup supplies the wire
bytes and never the parsed result the code under test is supposed to produce.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from tempfile import TemporaryDirectory

import fakes

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_PATH = REPO_ROOT / "plugins" / "semanticly" / "scripts" / "semanticly"


def load_cli():
    """Import the extensionless executable as a module."""

    loader = SourceFileLoader("semanticly_cli", str(CLI_PATH))
    spec = spec_from_loader(loader.name, loader)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = load_cli()


def is_stdlib(name):
    """Whether a top-level module is the standard library's.

    `sys.stdlib_module_names` is 3.10+. On 3.9 a root counts as standard when it
    is built in or sits in the interpreter's own library directories, not in
    site-packages.
    """

    if hasattr(sys, "stdlib_module_names"):
        return name in sys.stdlib_module_names
    import sysconfig
    from importlib.machinery import PathFinder

    paths = [sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["platstdlib"]]
    paths += [str(Path(path) / "lib-dynload") for path in paths]
    return name in sys.builtin_module_names or PathFinder.find_spec(name, paths) is not None


# --- a stand-in for `/v1` -----------------------------------------------------


class FakeAPI:
    """A real HTTP server that answers whatever `route` returns.

    `route(method, path, query, body) -> (status, dict)`. Requests are recorded
    so a test can assert on the bytes the CLI actually sent.
    """

    def __init__(self, route):
        self.route = route
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _serve(self, method):
                parsed = urllib.parse.urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw.decode("utf-8")) if raw else None
                query = dict(urllib.parse.parse_qsl(parsed.query))
                outer.requests.append(
                    {
                        "method": method,
                        "path": parsed.path,
                        "query": query,
                        "body": body,
                        "auth": self.headers.get("Authorization"),
                    }
                )
                result = outer.route(method, parsed.path, query, body)
                status, payload = result[0], result[1]
                extra = result[2] if len(result) > 2 else {}
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                for name, value in extra.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class CliTestCase(unittest.TestCase):
    """Runs `main` with a scratch config home and no inherited environment."""

    def setUp(self):
        self._home = TemporaryDirectory()
        self.home = Path(self._home.name)
        self.addCleanup(self._home.cleanup)
        for name in (
            "SEMANTICLY_HOME",
            "SEMANTICLY_API_URL",
            "SEMANTICLY_TOKEN",
            "SEMANTICLY_REPO",
            "SEMANTICLY_ALLOW_HTTP",
            "CLAUDE_PLUGIN_OPTION_API_URL",
            "CLAUDECODE",
            "CLAUDE_CODE_CHILD_SESSION",
            "CLAUDE_PROJECT_DIR",
        ):
            self._unset(name)
        os.environ["SEMANTICLY_HOME"] = str(self.home)

        # An empty project, so no `.semanticly` above the checkout names a repo.
        self.project = self.home / "project"
        self.project.mkdir()
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)

        # `PATH` names an empty directory, so no real keychain tool is reached.
        self._tools = TemporaryDirectory()
        self.addCleanup(self._tools.cleanup)
        self.tools = Path(self._tools.name)
        self._unset("PATH")
        os.environ["PATH"] = str(self.tools)

    def install_keychain(self, tools=fakes.KEYCHAIN_TOOLS) -> fakes.KeychainShim:
        """Fake keychain tools on `PATH`, outside `SEMANTICLY_HOME`."""

        return fakes.keychain_shim(self.tools, tools)

    def _unset(self, name):
        previous = os.environ.pop(name, None)

        def restore():
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous

        self.addCleanup(restore)

    def listener(self, route) -> FakeAPI:
        """A server the CLI is NOT pointed at, for redirect targets."""

        api = FakeAPI(route)
        self.addCleanup(api.close)
        return api

    def serve(self, route) -> FakeAPI:
        api = self.listener(route)
        os.environ["SEMANTICLY_API_URL"] = api.url
        os.environ.setdefault("SEMANTICLY_TOKEN", "slt_test")
        return api

    def run_cli(self, argv, stdin: str = "") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        real_stdin = sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
        finally:
            sys.stdin = real_stdin
        return code, out.getvalue(), err.getvalue()


class SourceTests(unittest.TestCase):
    def test_the_cli_is_executable(self):
        self.assertTrue(os.access(CLI_PATH, os.X_OK), f"{CLI_PATH} is not executable")

    def test_the_cli_imports_nothing_outside_the_standard_library(self):
        """Pins "stdlib only" against the source, not against an install log."""

        tree = ast.parse(CLI_PATH.read_text(encoding="utf-8"))
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.add(node.module.split(".")[0])
        outside = sorted(name for name in roots - {"__future__"} if not is_stdlib(name))
        self.assertEqual(outside, [], f"third-party imports: {outside}")

    def test_the_help_text_makes_no_promise_the_route_does_not_earn(self):
        """Pins the carried ruling against every help string argparse renders."""

        text = CLI_PATH.read_text(encoding="utf-8")
        docs = " ".join(
            re.findall(r'help=\s*\(?\s*["\'](.*?)["\']\s*\)?[,)]', text, re.S)
            + re.findall(r"description=\s*\(?\s*(.*?)\s*\)?,\n", text, re.S)
        ).lower()
        for overclaim in ("immutable", "frozen", "reproducible forever", "never change"):
            self.assertNotIn(overclaim, docs)


NO_REPO_EXPORT = (
    "No repo. Neither --repo nor a .semanticly file names one, and `export` "
    "does not read an organization default. A repository chosen in Cowork or on "
    "Claude.ai does not apply to this CLI, which the plugin's hooks and commands "
    "run in Claude Code. Run `semanticly init` in a terminal to write a "
    ".semanticly file at the project root."
)
REPO_HELP = (
    "org/slug. Defaults to the nearest .semanticly file, then to the default an "
    "organization admin set for you, and is never guessed."
)
DESCRIPTION_SENTENCE = (
    "The repo comes from --repo, the nearest .semanticly file or the "
    "default an organization admin set for you, and is never guessed."
)


LOGIN_DESCRIPTION = (
    "Runs AuthKit's PKCE flow with a loopback redirect and stores the unscoped token in the OS "
    "keychain. In a terminal, with a repository named by --repo or .semanticly, also mints its token and "
    "binds the CLI to a branch. In a terminal with neither, under an organization default, it mints that "
    "repository's token, creates your branch and prints what the plugin will send."
)
LOGIN_REPO_HELP = REPO_HELP + " With no repository named, `login` reads that default."


class HelpTests(CliTestCase):
    def help_text(self, *argv: str) -> str:
        """What `semanticly {argv} --help` prints, with argparse's line wrapping undone."""

        os.environ["COLUMNS"] = "200"
        self.addCleanup(os.environ.pop, "COLUMNS", None)
        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as stopped,
        ):
            cli.main([*argv, "--help"])
        self.assertEqual(stopped.exception.code, 0)
        return " ".join(out.getvalue().split())

    def test_the_help_names_the_default_as_the_third_source(self):
        """Drives `add_repo_flag` and the parser description, rows 15 and 16 of §5.91."""

        with self.subTest(help="recall --help"):
            self.assertIn(REPO_HELP, self.help_text("recall"))
        with self.subTest(help="--help"):
            self.assertIn(DESCRIPTION_SENTENCE, self.help_text())
        with self.subTest(help="login --help"):
            self.assertIn(LOGIN_DESCRIPTION, self.help_text("login"))
        with self.subTest(help="resolve-repo --help"):
            self.assertIn(
                "Print the repository a call would use, its basis and your level, "
                "as one JSON line.",
                self.help_text("resolve-repo"),
            )
        for argv in ((), ("resolve-repo",), ("ingest",)):
            with self.subTest(help=" ".join(argv) or "--help", hidden="--under-default"):
                self.assertNotIn("--under-default", self.help_text(*argv))
        with self.subTest(help="login --help, --repo"):
            self.assertIn(LOGIN_REPO_HELP, self.help_text("login"))

    def test_the_ingest_help_says_file_posts_its_list_unfiltered(self):
        """Drives `semanticly ingest --help`, whose --file arm skips the transcript filter."""

        self.assertIn(
            "A prepared wire slice as a JSON list of messages, posted as written "
            "and unfiltered, or with --kind document the whole document.",
            self.help_text("ingest"),
        )


class ExportReadsNoDefaultTests(CliTestCase):
    """`export` takes the repository from the flag or a file, and reads no default."""

    def setUp(self):
        super().setUp()
        rows = [
            {
                "repo": "acme/support",
                "org": "acme",
                "slug": "support",
                "level": "write",
                "description": "",
            }
        ]
        self.mount = fakes.FakeMount(
            {
                "list_repos": fakes.repos_answer(
                    rows, {"repo": "acme/support", "repo_basis": "org_default"}
                ),
                "GET /v1/repos/acme%2Fsupport/facts": fakes.http_answer(
                    200,
                    {
                        "repo": "support",
                        "ref": "",
                        "branch": "main",
                        "facts": [],
                        "has_more": False,
                    },
                ),
            }
        )
        self.addCleanup(self.mount.close)
        os.environ["SEMANTICLY_API_URL"] = self.mount.url
        os.environ["SEMANTICLY_TOKEN"] = "slt_test"
        host = urllib.parse.urlsplit(self.mount.url).netloc
        (self.home / "config.json").write_text(json.dumps({"username": "dana"}), encoding="utf-8")
        entry = {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": "write"}
        (self.home / "announced.json").write_text(
            json.dumps({"announced": {f"dana@{host}:acme/support": entry}}), encoding="utf-8"
        )

    def test_export_with_no_flag_and_no_file_reads_no_default(self):
        """Drives `cmd_export` through `local_repo`, which makes no request."""

        code, out, err = self.run_cli(["export"])
        self.assertEqual((code, out, err), (cli.EXIT_USAGE, "", f"semanticly: {NO_REPO_EXPORT}\n"))
        self.assertEqual(self.mount.connections, 0)

        facts = [r for r in self.mount.requests if r["path"].endswith("/facts")]
        self.assertEqual(facts, [])

        with self.subTest(source="the flag"):
            code, _, err = self.run_cli(["export", "--repo", "acme/support"])
            self.assertEqual(code, 0, err)
        with self.subTest(source="the file"):
            (self.project / ".semanticly").write_text("acme/support\n", encoding="utf-8")
            code, _, err = self.run_cli(["export"])
            self.assertEqual(code, 0, err)
        facts = [r for r in self.mount.requests if r["path"].endswith("/facts")]
        self.assertEqual(len(facts), 2)
        self.assertEqual(
            [r["path"] for r in self.mount.requests if r["path"] == "/mcp"],
            [],
            "export opened an MCP session",
        )


if __name__ == "__main__":
    unittest.main()

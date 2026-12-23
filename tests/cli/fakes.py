"""Stand-ins for what the CLI reaches outside its own process.

Each fake is a real program or server the CLI talks to over its real channel,
so a test drives the CLI's own code path and never a patched function.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import stat
import struct
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import contract

KEYCHAIN_TOOLS = ("security", "secret-tool")

# One script serves both tools. It dispatches on the name it was run as,
# records its argv and stdin, and keeps entries in a JSON file beside itself.
_KEYCHAIN_SCRIPT = r'''
import fcntl
import json
import os
import shlex
import sys
import time
from pathlib import Path

STORE = Path(__file__).resolve().parent / "keychain.json"
LOCK = Path(__file__).resolve().parent / "keychain.lock"
READ_ANSWER = Path(__file__).resolve().parent / "read_answer.json"
REFUSE_STORE = Path(__file__).resolve().parent / "refuse_store"
SLOW_STORE = Path(__file__).resolve().parent / "slow_store"
DELETE_ANSWER = Path(__file__).resolve().parent / "delete_answer.json"
SLOW_READ = Path(__file__).resolve().parent / "slow_read.json"


def load():
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": {}, "calls": []}


def save(state):
    partial = STORE.with_name(f"keychain.{os.getpid()}.tmp")
    partial.write_text(json.dumps(state), encoding="utf-8")
    os.replace(partial, STORE)


def flag(args, name):
    return args[args.index(name) + 1] if name in args else None


def attribute(args, name):
    for i in range(len(args) - 1):
        if args[i] == name:
            return args[i + 1]
    return None


def slow(account):
    """Sleep before a store, of every account or of the one a test named."""

    try:
        text = SLOW_STORE.read_text(encoding="utf-8")
    except OSError:
        return
    try:
        seconds = float(text)
    except ValueError:
        try:
            answer = json.loads(text)
        except ValueError:
            return
        if answer["account"] != account:
            return
        seconds = answer["seconds"]
    time.sleep(seconds)


def stored_account(stdin):
    """The account a `security -i` script adds, or None."""

    for line in stdin.splitlines():
        words = shlex.split(line)
        if words[:1] == ["add-generic-password"]:
            return flag(words, "-a")
    return None


def slow_read(account):
    """Sleep before a read of `account` when a test asked for it."""

    try:
        answer = json.loads(SLOW_READ.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if answer["account"] == account:
        time.sleep(answer["seconds"])


def forced_read(account):
    """The scripted exit code and stderr of a read of `account`, or None.

    The first `after` reads of `account` answer as the tool does.
    """

    try:
        answer = json.loads(READ_ANSWER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if answer["account"] != account:
        return None
    if answer.get("after", 0) > 0:
        answer["after"] -= 1
        READ_ANSWER.write_text(json.dumps(answer), encoding="utf-8")
        return None
    sys.stderr.write(answer["stderr"])
    return answer["code"]


def forced_delete(state, key):
    """The scripted exit code of a delete, or None to answer as the tool does."""

    try:
        answer = json.loads(DELETE_ANSWER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not answer["keep"]:
        state["entries"].pop(key, None)
    return answer["code"]


def security(state, args, stdin):
    if args[:1] == ["-i"]:
        if REFUSE_STORE.exists():
            return 1
        for line in stdin.splitlines():
            words = shlex.split(line)
            if words[:1] == ["add-generic-password"]:
                key = flag(words, "-s") + "\n" + flag(words, "-a")
                state["entries"][key] = flag(words, "-w")
        return 0
    if args[:1] == ["find-generic-password"]:
        forced = forced_read(flag(args, "-a"))
        if forced is not None:
            return forced
        key = flag(args, "-s") + "\n" + flag(args, "-a")
        if key not in state["entries"]:
            return 44
        print(state["entries"][key])
        return 0
    if args[:1] == ["delete-generic-password"]:
        key = flag(args, "-s") + "\n" + flag(args, "-a")
        forced = forced_delete(state, key)
        if forced is not None:
            return forced
        if key not in state["entries"]:
            return 44
        del state["entries"][key]
        return 0
    return 2


def secret_tool(state, args, stdin):
    key = (attribute(args, "service") or "") + "\n" + (attribute(args, "account") or "")
    if args[:1] == ["store"]:
        if REFUSE_STORE.exists():
            return 1
        state["entries"][key] = stdin
        return 0
    if args[:1] == ["lookup"]:
        forced = forced_read(attribute(args, "account"))
        if forced is not None:
            return forced
        if key not in state["entries"]:
            return 1
        sys.stdout.write(state["entries"][key])
        return 0
    if args[:1] == ["clear"]:
        forced = forced_delete(state, key)
        if forced is not None:
            return forced
        if key not in state["entries"]:
            return 1
        del state["entries"][key]
        return 0
    return 2


def main():
    tool = Path(sys.argv[0]).name
    args = sys.argv[1:]
    stdin = sys.stdin.read()

    # The waits come first and outside the lock, so a slow run holds up no other.
    if args[:1] == ["-i"]:
        slow(stored_account(stdin))
    elif args[:1] == ["store"]:
        slow(attribute(args, "account"))
    elif args[:1] == ["find-generic-password"]:
        slow_read(flag(args, "-a"))
    elif args[:1] == ["lookup"]:
        slow_read(attribute(args, "account"))

    # One run at a time reads and writes the store, as concurrent CLI runs need.
    with open(LOCK, "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load()
        state["calls"].append({"tool": tool, "argv": args, "stdin": stdin})
        code = (security if tool == "security" else secret_tool)(state, args, stdin)
        save(state)
    sys.exit(code)


main()
'''


def enter_context(test, manager):
    """`TestCase.enterContext` for Python 3.9, which lacks it (added in 3.11)."""

    result = manager.__enter__()
    test.addCleanup(manager.__exit__, None, None, None)
    return result


class KeychainShim:
    """A directory holding fake keychain tools, and what they recorded."""

    def __init__(self, bin_dir: Path) -> None:
        self.bin = bin_dir
        self.store = bin_dir / "keychain.json"
        self.refusal = bin_dir / "refuse_store"
        self.slowness = bin_dir / "slow_store"
        self.delete_script = bin_dir / "delete_answer.json"
        self.read_slowness = bin_dir / "slow_read.json"
        self.read_script = bin_dir / "read_answer.json"

    def _state(self) -> dict:
        try:
            return json.loads(self.store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"entries": {}, "calls": []}

    def calls(self) -> list[dict]:
        """Every run, in order, as `{tool, argv, stdin}`."""

        return self._state()["calls"]

    def entries(self) -> dict[tuple[str, str], str]:
        """Stored secrets keyed by `(service, account)`."""

        return {tuple(key.split("\n", 1)): value for key, value in self._state()["entries"].items()}

    def put(self, service: str, account: str, secret: str) -> None:
        """Add one secret and keep every entry and call already recorded."""

        state = self._state()
        state["entries"][f"{service}\n{account}"] = secret
        self.store.write_text(json.dumps(state), encoding="utf-8")

    def refuse_store(self, refuse: bool = True) -> None:
        """Make every store answer a non-zero exit, or stop doing so."""

        if refuse:
            self.refusal.write_text("", encoding="utf-8")
        else:
            self.refusal.unlink(missing_ok=True)

    def forget(self, service: str, account: str) -> None:
        """Drop one secret and keep every other entry and every call recorded."""

        state = self._state()
        state["entries"].pop(f"{service}\n{account}", None)
        self.store.write_text(json.dumps(state), encoding="utf-8")

    def slow_store(self, seconds: float | None, account: str | None = None) -> None:
        """Make every store sleep `seconds` before it runs, or stop doing so with None.

        With `account`, only a store of that account sleeps, as a macOS
        keychain prompt holds one write while others go through.
        """

        if seconds is None:
            self.slowness.unlink(missing_ok=True)
        elif account is None:
            self.slowness.write_text(str(seconds), encoding="utf-8")
        else:
            self.slowness.write_text(
                json.dumps({"account": account, "seconds": seconds}), encoding="utf-8"
            )

    def slow_read(self, account: str | None, seconds: float = 0) -> None:
        """Make every read of `account` sleep `seconds` before it answers, or stop with None.

        A read of any other account answers at once, as a macOS keychain item
        whose access prompt waits does beside one that needs none.
        """

        if account is None:
            self.read_slowness.unlink(missing_ok=True)
        else:
            self.read_slowness.write_text(
                json.dumps({"account": account, "seconds": seconds}), encoding="utf-8"
            )

    def answer_read(
        self, account: str | None, code: int = 0, stderr: str = "", *, after: int = 0
    ) -> None:
        """Make every read of `account` exit `code` with `stderr` and print nothing, or stop with None.

        A locked or denied keychain answers this way while the entry stays.
        With `after`, the first `after` reads of `account` answer as the tool does.
        """

        if account is None:
            self.read_script.unlink(missing_ok=True)
        else:
            self.read_script.write_text(
                json.dumps({"account": account, "code": code, "stderr": stderr, "after": after}),
                encoding="utf-8",
            )

    def answer_delete(self, code: int | None, *, keep: bool = True) -> None:
        """Make every delete exit `code`, keeping the entry when `keep`, or answer as the tool does.

        `security delete-generic-password` exits 0 when it deleted and 44 when
        nothing matched. `secret-tool clear` exits 0 when it deleted and 1
        when nothing matched, with empty stderr. A scripted answer plays the
        other cases, such as a locked collection that keeps the item.
        """

        if code is None:
            self.delete_script.unlink(missing_ok=True)
        else:
            self.delete_script.write_text(
                json.dumps({"code": code, "keep": keep}), encoding="utf-8"
            )

    def deletes(self) -> list[dict]:
        """Every delete run, `security delete-generic-password` or `secret-tool clear`."""

        return [
            c for c in self.calls() if c["argv"][:1] in (["delete-generic-password"], ["clear"])
        ]


def keychain_shim(
    directory: Path, tools: tuple[str, ...] = KEYCHAIN_TOOLS, refuse_store: bool = False
) -> KeychainShim:
    """Write fake `security` and `secret-tool` into `directory`.

    With `refuse_store`, every store exits non-zero and keeps nothing. A
    lookup still answers. `KeychainShim.refuse_store` flips it mid-test.

    Put `directory` alone on `PATH`, so the real tools stay out of reach. Each
    script runs under this interpreter by absolute path, so it needs nothing
    else on `PATH`.
    """

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    source = f"#!{sys.executable}\n{_KEYCHAIN_SCRIPT}"
    for tool in tools:
        path = directory / tool
        path.write_text(source, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    shim = KeychainShim(directory)
    shim.refuse_store(refuse_store)
    return shim


# --- a stand-in for the MCP mount ---------------------------------------------

SESSION_ID = "fake-session-1"
PROTOCOL_VERSION = "2025-06-18"


def tool_result(
    text: str,
    structured: dict | None = None,
    *,
    is_error: bool = False,
    sse: bool = False,
    before: list | None = None,
) -> dict:
    """A script entry answering one `tools/call` with a `CallToolResult`.

    With `sse`, the answer is a `text/event-stream`, and each message in
    `before` goes out as its own event ahead of the response.
    """

    result: dict = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    return {"result": result, "sse": sse, "before": before or []}


def http_answer(
    status: int,
    body: object = None,
    headers: dict | None = None,
    *,
    text: str | None = None,
    content_type: str | None = None,
) -> dict:
    """A script entry answering at the HTTP level, ahead of any JSON-RPC.

    `body` goes out as JSON. `text` goes out as it is, as `text/plain` unless
    `content_type` says otherwise, so a route can answer `404 page not found`.
    With neither, the body is empty, as an empty `405` is.
    """

    if text is not None and body is not None:
        raise ValueError("an answer holds a body or a text, never both")
    entry: dict = {"status": status, "body": body, "headers": headers or {}}
    if text is not None:
        entry["text"] = text
    if content_type is not None:
        entry["content_type"] = content_type
    return entry


def mint_rate_limited(
    seconds: int,
    message: str = "Too many tokens were requested.",
    *,
    header: bool = True,
    body: bool = True,
) -> dict:
    """A script entry answering `POST /mcp/cli-token` with the mint cap's `429`.

    The wait goes out as the `Retry-After` header, in whole seconds, and as
    `retry_after_seconds` at the top level of the body beside `error`. Either
    form can be left out with `header=False` or `body=False`. The default
    message is a stand-in, not the server's bytes, so no test pins it.
    """

    payload: dict = {"error": {"code": contract.RATE_LIMITED, "message": message}}
    if body:
        payload[contract.RETRY_AFTER_KEY] = seconds
    return http_answer(
        contract.RATE_LIMITED_STATUS,
        payload,
        {contract.RETRY_AFTER_HEADER: str(seconds)} if header else None,
    )


def stalled(entry: dict) -> dict:
    """`entry`, held back until the mount closes, then dropped unanswered."""

    return {**entry, "stalled": True}


def reset() -> dict:
    """An entry that resets the connection once the request is read, with no answer."""

    return {"reset": True}


# `repos_answer(rows, resolved=ABSENT)` leaves the key out, as an old server does.
ABSENT = object()


def repos_content(rows: list[dict], resolved: object = None) -> tuple[str, dict]:
    """The text and structured content of `list_repos`, as contract §6 gives them.

    `resolved` is `None` or `{"repo", "repo_basis"}`. A row with no `held` key
    gets `True`. `ABSENT` plays a server without this round, which sends no
    `resolved`, no `held` and neither the `current` field nor the trailing line.
    """

    old = resolved is ABSENT
    current = resolved["repo"] if isinstance(resolved, dict) else None
    shown = []
    for row in rows:
        row = dict(row)
        if old:
            row.pop("held", None)
        else:
            row.setdefault("held", True)
        shown.append(row)
    lines = [contract.LIST_REPOS_HEADER]
    for row in shown:
        parts = [row["repo"], row["level"]]
        if row["repo"] == current:
            parts.append("current")
        if row.get("description"):
            parts.append(row["description"])
        lines.append("- " + " · ".join(parts))
    lines.append(contract.LIST_REPOS_END)
    structured: dict = {"repos": shown}
    if not old:
        structured["resolved"] = resolved
    if isinstance(resolved, dict):
        basis = resolved["repo_basis"]
        phrase = contract.PHRASES[basis][-1 if basis == "named" else 0]
        lines.append(
            contract.FIRST_CALL_SHAPE.format(
                org=resolved["repo"].split("/")[0],
                slug=resolved["repo"].split("/")[1],
                basis=basis,
                phrase=phrase,
            )
        )
    return "\n".join(lines), structured


def repos_answer(rows: list[dict], resolved: object = None) -> dict:
    """A script entry answering `list_repos`. See `repos_content`."""

    text, structured = repos_content(rows, resolved)
    return tool_result(text, structured)


def refusal(
    code: str,
    message: str,
    inside: dict | None = None,
    beside: dict | None = None,
    *,
    fenced: str | None = None,
) -> dict:
    """A script entry answering a tool call with a refusal, as contract §7.1 gives it.

    The structured content is `{"error": {"code", "message", **inside}, **beside}`.
    The text is `{code}: {message}`, with `fenced` after a newline when given.
    `inside` holds the fields of `repo_unresolved` and `repo_unconfirmed`, and
    `beside` holds `retry_after_seconds`.
    """

    text = f"{code}: {message}" + (f"\n{fenced}" if fenced else "")
    structured = {"error": {"code": code, "message": message, **(inside or {})}, **(beside or {})}
    return tool_result(text, structured, is_error=True)


# --- script entries for the capture round, capture contract §1, §2, §4 and §10 ---


def connection_object(
    scopes: tuple[str, ...] = ("read", "write"),
    state: str = "bound",
    name: str | None = "agents/tester",
    reason: str | None = None,
) -> dict:
    """The `connection` object of a `/context` answer, as capture contract §1 gives it."""

    return {"scopes": list(scopes), "branch": {"state": state, "name": name, "reason": reason}}


def capture_object(
    as_of: str = "2026-12-10T14:00:00Z",
    failed: list[dict] | None = None,
    more: int = 0,
    last_done_at: str | None = None,
) -> dict:
    """The `capture` object of a `/context` answer, as capture contract §4 gives it.

    A `failed` row is `{"id", "session_ref", "reason", "decided_at"}`.
    """

    return {"as_of": as_of, "failed": failed or [], "more": more, "last_done_at": last_done_at}


def context_answer(
    level: str = "write",
    *,
    connection: object = ABSENT,
    capture: object = ABSENT,
    text: str = "",
    lines: list[dict] | None = None,
) -> dict:
    """A script entry answering `POST /v1/repos/{org}/{repo}/context` with a `200`.

    The body holds the route's keys of capture contract §10 and none of the
    MCP layer's `repo` or `repo_basis`. `connection` and `capture` are left
    out unless given, as a server without this round leaves them out.
    """

    body: dict = {
        "lines": lines or [],
        "text": text,
        "budget": {"limit": 800, "used": 0, "term_limit": 200},
        "recall": {"complete": True, "in_scope": 0, "reached": 0},
        "closure": {"scope_repos": 1, "closure_incomplete": False, "closure_omitted": 0},
        "level": level,
        "overflow": 0,
        "term_overflow": 0,
    }
    if connection is not ABSENT:
        body["connection"] = connection
    if capture is not ABSENT:
        body["capture"] = capture
    return http_answer(200, body)


def rest_refusal(
    status: int, code: str, message: str, inside: dict | None = None, beside: dict | None = None
) -> dict:
    """A script entry answering a REST route with `{"error": {"code", "message"}}`.

    `inside` adds fields within `error`, and `beside` adds them at the top level.
    """

    return http_answer(
        status, {"error": {"code": code, "message": message, **(inside or {})}, **(beside or {})}
    )


def context_no_branch(
    org: str = "acme", slug: str = "support", url: str = "https://console.test", *, cli: bool = True
) -> dict:
    """The `422 no_branch` the REST `/context` route answers before the read.

    The body carries no `connection` and no `capture` (capture contract §1).
    The message is contract §7.4's, the `cli` variant unless `cli` is false.
    """

    text = contract.REFUSALS["no_branch"]["texts"]["cli" if cli else "plain"]
    return rest_refusal(
        contract.NO_BRANCH_STATUS, contract.NO_BRANCH, text.format(org=org, slug=slug, url=url)
    )


def context_bad_surface() -> dict:
    """The `422 bad_surface` the REST `/context` route answers to a `source_surface` it refuses.

    The message is a stand-in, not the server's bytes, so no test pins it.
    """

    return rest_refusal(
        contract.BAD_SURFACE_STATUS,
        contract.BAD_SURFACE,
        "source_surface must be 1 to 32 lowercase letters, digits or hyphens.",
    )


def context_bad_capture_since() -> dict:
    """The `422 bad_capture_since` the REST `/context` route answers to a malformed time.

    The message is a stand-in, not the server's bytes, so no test pins it.
    """

    return rest_refusal(
        contract.BAD_CAPTURE_SINCE_STATUS,
        contract.BAD_CAPTURE_SINCE,
        "capture_since must be an RFC 3339 time.",
    )


def mcp_no_such_repo(ref: str = "acme/support") -> dict:
    """A script entry answering an MCP tool call `no_such_repo`, with contract §7.4's mount text.

    A token pinned to another repository gets this same answer (plan §7.1 row E38).
    """

    message = contract.REFUSALS["no_such_repo"]["texts"]["mount"].format(ref=ref)
    return refusal("no_such_repo", message)


def provision_accepted(
    seconds: int = 2,
    repo: str = "acme/support",
    notice: str | None = None,
) -> dict:
    """The `202` of `POST …/provision`, as capture contract §2 gives it.

    `notice` goes in only when given, as the server sends it only to the
    request that made the provisioning row.
    """

    body: dict = {
        "status": contract.PROVISION_PENDING_BODY_STATUS,
        "repo": repo,
        contract.RETRY_AFTER_KEY: seconds,
    }
    if notice is not None:
        body["notice"] = notice
    return http_answer(contract.PROVISION_PENDING_STATUS, body)


def client_binding_bound(
    branch: str = "agents/tester/claude-code", repo: str = "acme/support"
) -> dict:
    """The `200` of `PUT …/client-binding`, the body `init`'s tests already serve."""

    return http_answer(
        200,
        {"repo": repo, "branch": branch, "bound_by": "tester", "bound_at": "2026-11-07T12:00:00Z"},
    )


def client_binding_bad_json() -> dict:
    """The `400 bad_json` a server before the Task 1.4 deploy answers to a body with `replace`.

    The message is a stand-in, not the server's bytes, so no test pins it.
    """

    return rest_refusal(
        contract.CLIENT_BINDING_BAD_JSON_STATUS,
        contract.CLIENT_BINDING_BAD_JSON,
        "The request body is not the JSON this route reads.",
    )


def client_binding_already_bound(
    current: str = "agents/tester/other", org: str = "acme", repo: str = "support"
) -> dict:
    """The `409 already_bound` of `PUT …/client-binding` over another binding, with no `replace`.

    The current branch goes in `branch`, beside `error`. The message is the
    sentence of server plan Task 1.4.
    """

    return rest_refusal(
        contract.CLIENT_BINDING_ALREADY_BOUND_STATUS,
        contract.CLIENT_BINDING_ALREADY_BOUND,
        contract.CLIENT_BINDING_ALREADY_BOUND_TEXT.format(branch=current, org=org, repo=repo),
        beside={contract.CLIENT_BINDING_ALREADY_BOUND_KEY: current},
    )


class Wire(NamedTuple):
    """What one request put on the wire, for a byte search."""

    target: str
    headers: tuple[str, ...]
    raw: bytes

    def blob(self) -> bytes:
        """The target, every header value and the raw body, as one byte string."""

        return b"\n".join(
            [
                self.target.encode("utf-8"),
                *(value.encode("utf-8") for value in self.headers),
                self.raw,
            ]
        )


class FakeMount:
    """A stdlib Streamable HTTP server that answers `/mcp` from a script.

    `initialize` answers with an `Mcp-Session-Id`, a notification with 202 and
    `DELETE /mcp` with 204. A `tools/call` answers from `script[tool]`. Any
    script key that names a JSON-RPC method, `"DELETE /mcp"`, or
    `"{METHOD} {path}"` for any other path overrides the default with an
    `http_answer`. A list of entries answers in order, and its last
    entry answers every call after it. A script value may be a function of the
    call's arguments, which returns the entry. For a `tools/call` the argument
    is its `arguments` object, and for any other request it is the parsed
    body. `stalled(entry)` holds an answer until the mount closes, and
    `reset()` resets the connection without one.

    Every request is recorded with its `target` (the raw request target), its
    `raw` body bytes (a chunked body decoded), its headers with their names
    lowercased, and its parsed body, which is `None` when the bytes are no JSON.
    Every method is recorded, `HEAD`, `PATCH` and `OPTIONS` included. A body that is no JSON is
    answered like any other. `connections` counts accepted TCP connections.
    `initialize` answers `protocol_version` whatever the client asked for.
    `reset_first` makes the mount reset that many of its first connections
    before reading a request, so only a lookup's first tries fail on its own host.
    """

    def __init__(
        self, script: dict | None = None, protocol_version: str = PROTOCOL_VERSION
    ) -> None:
        self.script = dict(script or {})
        self.protocol_version = protocol_version
        self.requests: list[dict] = []
        self.connections = 0
        self.reset_first = 0
        self._nth: dict = {}
        self._count = threading.Lock()
        self._closed = threading.Event()
        self._resets: set[int] = set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer._serve(self, "GET")

            def do_POST(self):
                outer._serve(self, "POST")

            def do_DELETE(self):
                outer._serve(self, "DELETE")

            def do_PUT(self):
                outer._serve(self, "PUT")

            def do_PATCH(self):
                outer._serve(self, "PATCH")

            def do_HEAD(self):
                outer._serve(self, "HEAD")

            def do_OPTIONS(self):
                outer._serve(self, "OPTIONS")

        class Server(ThreadingHTTPServer):
            def get_request(self):
                accepted = super().get_request()
                with outer._count:
                    outer.connections += 1
                    outer._nth[accepted[1]] = outer.connections
                return accepted

            def verify_request(self, request, client_address):
                """Reset the first `reset_first` connections before any request is read."""

                if outer._nth.pop(client_address, 0) <= outer.reset_first:
                    request.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    return False
                return True

            def shutdown_request(self, request):
                """Close a `reset()` connection with no FIN first, so the client reads a reset."""

                if request.fileno() in outer._resets:
                    outer._resets.discard(request.fileno())
                    self.close_request(request)
                    return
                super().shutdown_request(request)

        self.server = Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        """The origin, the value `api_url` holds."""

        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self._closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def wire(self) -> list[Wire]:
        """Per request, in arrival order, its target, header values and raw body."""

        return [Wire(r["target"], tuple(r["header_values"]), r["raw"]) for r in self.requests]

    def rpc_methods(self) -> list[str]:
        """Each recorded request as its JSON-RPC method, or `DELETE` for the close."""

        return [
            r["method"] if r["method"] != "POST" else (r["body"] or {}).get("method", "")
            for r in self.requests
        ]

    def _serve(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        path = urllib.parse.urlsplit(handler.path).path
        raw = self._read_body(handler)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            body = None
        self.requests.append(
            {
                "method": method,
                "target": handler.path,
                "path": path,
                "query": dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(handler.path).query)),
                "headers": {k.lower(): v for k, v in handler.headers.items()},
                "header_values": [v for _, v in handler.headers.items()],
                "raw": raw,
                "body": body,
            }
        )
        if path == "/mcp" and method == "POST":
            self._answer_rpc(handler, body if isinstance(body, dict) else {})
        elif path == "/mcp" and method == "DELETE":
            self._send_entry(handler, self.script.get("DELETE /mcp", http_answer(204)))
        else:
            entry = self._next_entry(f"{method} {path}", body) or http_answer(
                404, {"error": {"code": "not_found", "message": "No such route."}}
            )
            self._send_entry(handler, entry)

    @staticmethod
    def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
        """The request body, from a `Content-Length` or from `Transfer-Encoding: chunked`."""

        if "chunked" in (handler.headers.get("Transfer-Encoding") or "").lower():
            chunks = []
            while True:
                size = int((handler.rfile.readline().split(b";")[0].strip() or b"0"), 16)
                if size == 0:
                    while handler.rfile.readline().strip():
                        pass
                    return b"".join(chunks)
                chunks.append(handler.rfile.read(size))
                handler.rfile.readline()
        length = int(handler.headers.get("Content-Length") or 0)
        return handler.rfile.read(length) if length else b""

    def _answer_rpc(self, handler: BaseHTTPRequestHandler, body: dict) -> None:
        rpc = body.get("method", "")
        key = (body.get("params") or {}).get("name", "") if rpc == "tools/call" else rpc
        params = body.get("params") or {}
        arguments = params.get("arguments") if rpc == "tools/call" else params
        entry = self._next_entry(key, arguments) if "id" in body else self.script.get(key)
        if entry is not None and self._hold(entry, handler):
            return
        if entry is not None and "status" in entry:
            self._send_entry(handler, entry)
        elif rpc == "initialize":
            result = {
                "protocolVersion": self.protocol_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-mount", "version": "0"},
            }
            self._send(
                handler,
                200,
                "application/json",
                json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": result}),
                {"Mcp-Session-Id": SESSION_ID},
            )
        elif "id" not in body:
            self._send(handler, 202, "application/json", "")
        elif entry is None:
            error = {"code": -32601, "message": f"No script entry for {key!r}."}
            self._send(
                handler,
                200,
                "application/json",
                json.dumps({"jsonrpc": "2.0", "id": body["id"], "error": error}),
            )
        else:
            reply = {"jsonrpc": "2.0", "id": body["id"], "result": entry["result"]}
            if entry.get("sse"):
                events = [*entry.get("before", []), reply]
                stream = "".join(f"event: message\ndata: {json.dumps(e)}\n\n" for e in events)
                self._send(handler, 200, "text/event-stream", stream, close=True)
            else:
                self._send(handler, 200, "application/json", json.dumps(reply))

    def _next_entry(self, key: str, arguments: object = None) -> dict | None:
        """The entry answering `key` now.

        It comes from the front of a list, and a function is called with the
        request's arguments.
        """

        entry = self.script.get(key)
        if isinstance(entry, list):
            entry = entry.pop(0) if len(entry) > 1 else entry[0]
        if callable(entry):
            entry = entry(arguments)
        return entry

    def _hold(self, entry: dict, handler: BaseHTTPRequestHandler) -> bool:
        """Wait out a stalled entry, or reset for `reset()`. True means nothing is sent."""

        if entry.get("reset"):
            handler.connection.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
            self._resets.add(handler.connection.fileno())
            handler.close_connection = True
            return True
        if not entry.get("stalled"):
            return False
        self._closed.wait()
        handler.close_connection = True
        return True

    def _send_entry(self, handler: BaseHTTPRequestHandler, entry: dict) -> None:
        if self._hold(entry, handler):
            return
        body = entry.get("body")
        if entry.get("text") is not None:
            text, default_type = entry["text"], "text/plain; charset=utf-8"
        else:
            text, default_type = ("" if body is None else json.dumps(body)), "application/json"
        self._send(
            handler,
            entry["status"],
            entry.get("content_type") or default_type,
            text,
            entry.get("headers"),
        )

    @staticmethod
    def _send(
        handler: BaseHTTPRequestHandler,
        status: int,
        content_type: str,
        text: str,
        headers: dict | None = None,
        *,
        close: bool = False,
    ) -> None:
        """One answer. `close` ends the body at the connection's close, as a stream does."""

        encoded = text.encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        if close:
            handler.send_header("Connection", "close")
            handler.close_connection = True
        else:
            handler.send_header("Content-Length", str(len(encoded)))
        for name, value in (headers or {}).items():
            handler.send_header(name, value)
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(encoded)


# --- a stand-in for AuthKit and the person's browser ---------------------------

# The browser script. It records the URL it was handed, then forks so its
# caller returns at once, as a real browser does, and the child follows the
# authorize redirect to the loopback. The parent always exits 0, so
# `webbrowser` never falls through to a real browser.
_BROWSER_SCRIPT = r"""
import json
import os
import sys
import urllib.request

url = sys.argv[1]
log = os.environ.get("FAKE_BROWSER_LOG", "")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"url": url}) + "\n")
if os.fork():
    sys.exit(0)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    opener.open(url, timeout=30).read()
except Exception:
    pass
os._exit(0)
"""


def browser_script(directory: Path) -> Path:
    """Write the fake browser into `directory` and return its path for BROWSER."""

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "fake-browser"
    path.write_text(f"#!{sys.executable}\n{_BROWSER_SCRIPT}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


FAKE_CLIENT_ID = "client_fake_cli"
FAKE_CODE = "code_fake_0123"


class FakeAuthKit:
    """A stdlib authorization server with RFC 8414 metadata, RFC 7591
    registration, an authorize endpoint and a PKCE-checking token endpoint.

    `authorize` answers 302 to the request's `redirect_uri` with a code and
    the request's `state`, or `state_override` when set. `token` answers the
    access token only when the code matches and the verifier hashes to the
    challenge the authorize request carried. Every request is recorded as
    `{method, path, query, form, json}`.
    """

    def __init__(self, access_token: str, *, state_override: str | None = None) -> None:
        self.access_token = access_token
        self.state_override = state_override
        self.requests: list[dict] = []
        self.challenge = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer._serve(self, "GET")

            def do_POST(self):
                outer._serve(self, "POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def metadata(self) -> dict:
        return {
            "issuer": self.url,
            "authorization_endpoint": self.url + "/oauth2/authorize",
            "token_endpoint": self.url + "/oauth2/token",
            "registration_endpoint": self.url + "/oauth2/register",
            "code_challenge_methods_supported": ["S256"],
        }

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def requests_to(self, path: str) -> list[dict]:
        return [r for r in self.requests if r["path"] == path]

    def _serve(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        split = urllib.parse.urlsplit(handler.path)
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length).decode("utf-8") if length else ""
        is_json = "json" in (handler.headers.get("Content-Type") or "")
        record = {
            "method": method,
            "path": split.path,
            "query": dict(urllib.parse.parse_qsl(split.query)),
            "headers": {k.lower(): v for k, v in handler.headers.items()},
            "form": {} if is_json else dict(urllib.parse.parse_qsl(raw)),
            "json": json.loads(raw) if is_json and raw else None,
        }
        self.requests.append(record)
        route = f"{method} {split.path}"
        if route == "GET /.well-known/oauth-authorization-server":
            self._send(handler, 200, self.metadata())
        elif route == "POST /oauth2/register":
            self._send(handler, 201, {"client_id": FAKE_CLIENT_ID, **(record["json"] or {})})
        elif route == "GET /oauth2/authorize":
            self._authorize(handler, record["query"])
        elif route == "POST /oauth2/token":
            self._token(handler, record["form"])
        else:
            self._send(handler, 404, {"error": "not_found"})

    def _authorize(self, handler: BaseHTTPRequestHandler, query: dict) -> None:
        self.challenge = query.get("code_challenge", "")
        state = self.state_override if self.state_override is not None else query.get("state", "")
        target = (
            query.get("redirect_uri", "")
            + "?"
            + urllib.parse.urlencode({"code": FAKE_CODE, "state": state})
        )
        self._send(handler, 302, None, {"Location": target})

    def _token(self, handler: BaseHTTPRequestHandler, form: dict) -> None:
        digest = hashlib.sha256(form.get("code_verifier", "").encode("ascii")).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        if form.get("code") != FAKE_CODE or not self.challenge or expected != self.challenge:
            self._send(handler, 400, {"error": "invalid_grant"})
            return
        self._send(
            handler,
            200,
            {"access_token": self.access_token, "token_type": "Bearer", "expires_in": 300},
        )

    @staticmethod
    def _send(
        handler: BaseHTTPRequestHandler, status: int, body: object, headers: dict | None = None
    ) -> None:
        encoded = b"" if body is None else json.dumps(body).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(encoded)))
        for name, value in (headers or {}).items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(encoded)

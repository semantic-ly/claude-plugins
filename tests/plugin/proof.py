"""The harness of the two privacy proofs (§9.5).

The name does not start with `test`, so discovery never runs this module.
`ProofTestCase` builds one machine with the five marks of §9.52 planted in it,
runs each real hook as a subprocess with a clean environment, and searches
everything the fake mount recorded. A test calls `reset()` to start a fresh
machine inside one subtest.

Every mark is ASCII `[A-Za-z0-9_]`, so JSON, percent and form encoding leave it
unchanged and one byte search covers all three.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.parse
from pathlib import Path
from tempfile import TemporaryDirectory

from strings import REMINDER, SENTENCE_12B, SENTENCE_12C
from test_session_start import (
    PLUGIN,
    REPO,
    SessionStartTestCase,
    cli,
    context,
    fakes,
)

PROMPT_MARK = "zq7prompt_4f1c9a"
TRANSCRIPT_MARK = "zq7transcript_8d02be"
MEMORY_MARK = "zq7memory_51e7c3"
SESSION_MARK = "zq7session_a93f10"
PROJECT_MARK = "zq7project_6b2e44"
MARKS = (PROMPT_MARK, TRANSCRIPT_MARK, MEMORY_MARK, SESSION_MARK, PROJECT_MARK)
CONTENT_MARKS = (PROMPT_MARK, TRANSCRIPT_MARK, MEMORY_MARK)

HOOKS = {
    "session-start": PLUGIN / "hooks" / "session-start.sh",
    "sweep": PLUGIN / "hooks" / "sweep.sh",
    "prompt": PLUGIN / "hooks" / "prompt-recall.sh",
    "ingest": PLUGIN / "hooks" / "ingest.sh",
    "memory": PLUGIN / "hooks" / "memory.sh",
}
USERNAME = "dana"
ROWS = [
    {"repo": "acme/support", "org": "acme", "slug": "support", "level": "write", "description": ""},
    {"repo": "acme/docs", "org": "acme", "slug": "docs", "level": "read", "description": ""},
]
ORG_DEFAULT = {"repo": REPO, "repo_basis": "org_default"}
ACCEPTED = {
    "id": "ib_1",
    "repo": REPO,
    "branch": "agents/dana",
    "accepted_through": "u2",
    "status": "queued",
    "note": "queued",
}
# The keys a request to the mount may carry. The mount sets none of its own.
ALLOWED_HEADERS = {
    "authorization",
    "accept",
    "content-type",
    "content-length",
    "host",
    "user-agent",
    "accept-encoding",
    "connection",
    "mcp-session-id",
    "mcp-protocol-version",
}
CONTENT_KEYS = {"query", "slice", "facts", "text", "terms"}
UNBOUND = REMINDER

# The capture mint of plan Task 15.183, and the token the fake mints for it.
MINT = "POST /mcp/cli-token"
CAPTURE_TOKEN = "slt_repo_captured_0123456789abcdef"
BRANCH_PATHS = ("/provision", "/binding", "/client-binding")


def capture_minted() -> dict:
    """`POST /mcp/cli-token`'s answer to a capture mint for `acme/support`."""

    return fakes.http_answer(
        201,
        {
            "token": CAPTURE_TOKEN,
            "token_id": "tok-c1",
            "repo": REPO,
            "scopes": ["read", "write"],
            "level": "write",
            "expires_at": "2027-02-05T12:00:00Z",
            "console_url": "http://console.test",
            "username": USERNAME,
        },
    )


def bearers(mount: fakes.FakeMount, tool: str) -> list[str]:
    """The bearer of each `tools/call` of `tool` the mount received."""

    return [
        r["headers"]["authorization"]
        for r in mount.requests
        if (r["body"] or {}).get("method") == "tools/call" and r["body"]["params"]["name"] == tool
    ]


def mints(mount: fakes.FakeMount) -> list[dict]:
    return [r for r in mount.requests if r["path"] == "/mcp/cli-token"]


ROW_12B = SENTENCE_12B
ROW_12C = SENTENCE_12C


def walk_keys(value: object):
    """Every dict key at any depth."""

    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk_keys(inner)


class ProofTestCase(SessionStartTestCase):
    """A machine with the marks planted, five hooks to run and a mount that records every byte."""

    def setUp(self):
        super().setUp()
        self.reset()

    def reset(self) -> None:
        """A fresh machine. Earlier ones stay open until the test ends."""

        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.project = self.home / "work" / f"proj_{PROJECT_MARK}"
        self.project.mkdir(parents=True)
        self.keychain = fakes.keychain_shim(self.home / "keychain-bin")
        self.plugin_root = PLUGIN
        self.mount = fakes.FakeMount(
            {
                "recall": fakes.tool_result("", context([])),
                "ingest": lambda arguments: (
                    fakes.tool_result("cursor", {"cursor": None})
                    if "slice" not in arguments
                    else fakes.tool_result("Accepted.", ACCEPTED)
                ),
            }
        )
        self.addCleanup(self.mount.close)
        self.origin = self.mount.url
        self.sem = self.home / "semanticly"
        self.sem.mkdir()
        (self.sem / "config.json").write_text(json.dumps({"username": USERNAME}), encoding="utf-8")
        self.store = self.home / ".claude" / "projects" / f"-Users-someone-{PROJECT_MARK}"
        (self.store / "memory").mkdir(parents=True)
        self.transcript = self.store / f"{SESSION_MARK}.jsonl"
        self.write_transcript(self.transcript, "u1")
        self.write_transcript(self.store / "earlier.jsonl", "e1")
        (self.store / "memory" / "note.md").write_text(
            f"---\nname: note\ntype: project\n---\n\nThe plan is {MEMORY_MARK}.\n", encoding="utf-8"
        )
        self._payload = ""
        self.__dict__.pop("payload_for", None)

    @staticmethod
    def write_transcript(path: Path, first: str) -> None:
        rows = [
            {
                "uuid": first,
                "type": "user",
                "sessionId": "x",
                "cwd": "/Users/someone",
                "message": {"role": "user", "content": f"Question {TRANSCRIPT_MARK}"},
            },
            {
                "uuid": first + "a",
                "type": "assistant",
                "sessionId": "x",
                "cwd": "/Users/someone",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": f"Answer {TRANSCRIPT_MARK}"}],
                },
            },
        ]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    # --- the server and the person ----------------------------------------------

    def serve(self, resolved: object = ORG_DEFAULT, rows: list[dict] | None = None) -> None:
        """What `list_repos` answers. `fakes.ABSENT` plays a server without this round."""

        self.mount.script["list_repos"] = fakes.repos_answer(rows or ROWS, resolved)
        # A start run under an announced default provisions, so the fake binds the branch.
        self.mount.script["POST /v1/repos/acme/support/provision"] = fakes.http_answer(
            200, {"repo": REPO, "branch": "agents/dana"}
        )

    def host(self) -> str:
        return urllib.parse.urlsplit(self.origin).netloc

    def announce(self, repo: str = REPO, variant: str = "write") -> None:
        """The entry `login` writes, under the account the CLI composes."""

        entry = {"at": "2026-11-26T18:04:11Z", "statements": 1, "variant": variant}
        (self.sem / "announced.json").write_text(
            json.dumps({"announced": {f"{USERNAME}@{self.host()}:{repo}": entry}}), encoding="utf-8"
        )

    def record_path(self, kind: str = "repo.json") -> Path:
        name = urllib.parse.quote(SESSION_MARK, safe="")
        return self.sem / "checkpoints" / f"{name}.{kind}"

    def plant_record(self, **fields) -> dict:
        """A session record, as a start run leaves it."""

        record = {
            "account": f"{USERNAME}@{self.host()}",
            "basis": "org_default",
            "level": "write",
            "origin": REPO,
            "provision": "bound",
            "reason": None,
            "repo": REPO,
            "written_at": time.time(),
            **fields,
        }
        path = self.record_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    def sign_in_repo_only(self) -> None:
        """A repository token and no unscoped token, which is no sign-in."""

        self.keychain.put(
            cli.KEYCHAIN_SERVICE, cli.keychain_account(REPO, self.origin), "slt_repo_only"
        )

    # --- running the hooks --------------------------------------------------------

    def payload(self) -> str:
        return self._payload

    def payload_for(self, name: str, source: str = "startup", event: str = "SessionEnd") -> str:
        body = {
            "session_id": SESSION_MARK,
            "transcript_path": str(self.transcript),
            "cwd": str(self.project),
        }
        if name in ("session-start", "sweep"):
            body.update(hook_event_name="SessionStart", source=source)
        elif name == "prompt":
            body.update(
                hook_event_name="UserPromptSubmit",
                prompt=getattr(self, "prompt_override", None)
                or f"What is the refund rule? {PROMPT_MARK}",
            )
        else:
            body.update(hook_event_name=event, reason="exit")
        return json.dumps(body)

    def hook_env(self, **overrides) -> dict:
        base = {"SEMANTICLY_SWEEP_WAIT": "2", "CLAUDE_PROJECT_DIR": str(self.project)}
        return self.env(**{**base, **overrides})

    def fire(
        self, name: str, source: str = "startup", event: str = "SessionEnd", **env
    ) -> subprocess.CompletedProcess:
        """One hook with its own payload, exit 0 and at most one stderr line asserted."""

        self._payload = self.payload_for(name, source, event)
        return self.run_hook(
            self.plugin_root / "hooks" / HOOKS[name].name, **{"SEMANTICLY_SWEEP_WAIT": "2", **env}
        )

    def run_together(self, *names: str, source: str = "startup") -> dict[str, tuple]:
        """Hooks that start at the same moment, as session start and the sweep do."""

        children = {}
        for name in names:
            children[name] = subprocess.Popen(
                [str(self.plugin_root / "hooks" / HOOKS[name].name)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.hook_env(),
                cwd=str(self.home),
            )
        out = {}
        for name, child in children.items():
            stdout, stderr = child.communicate(self.payload_for(name, source), timeout=90)
            self.assertEqual(child.returncode, 0, f"{name}: {stderr}")
            self.assertLessEqual(len(stderr.splitlines()), 1, f"{name}: {stderr}")
            out[name] = (stdout, stderr)
        return out

    def session(self, source: str = "startup") -> dict[str, list[subprocess.CompletedProcess]]:
        """One whole session in the order of §9.58, with session start and the sweep together."""

        runs: dict[str, list] = {}
        started = self.run_together("session-start", "sweep", source=source)
        runs["session-start"] = [started["session-start"]]
        runs["sweep"] = [started["sweep"]]
        for step in (
            ("prompt", "UserPromptSubmit"),
            ("prompt", "UserPromptSubmit"),
            ("ingest", "PreCompact"),
            ("memory", "PreCompact"),
            ("ingest", "SessionEnd"),
            ("memory", "SessionEnd"),
        ):
            result = self.fire(step[0], event=step[1])
            runs.setdefault(step[0], []).append((result.stdout, result.stderr))
        return runs

    def child_plugin(self, kind: str) -> Path:
        """A plugin copy whose `resolve-repo` child misbehaves and whose CLI still imports.

        The copy is the real CLI source with one function replaced just ahead of
        its entry point, so the helper's in-process `load_cli()` loads it as it
        loads the real one, and only the child's run changes. Each call is
        logged to `wrapper.log` beside the home. `killed` runs the real command
        and then sleeps past any cap. `no_json` prints one line that is no JSON.
        """

        log = self.home / "wrapper.log"
        bodies = {
            "killed": "    code = _real(args)\n    sys.stdout.flush()\n    time.sleep(30)\n"
            "    return code\n",
            "no_json": "    print('not json')\n    return 0\n",
            "exit2": "    _real(args)\n    sys.stdout.flush()\n    return 2\n",
        }
        tail = '\n\nif __name__ == "__main__":\n    sys.exit(main())'
        override = (
            "\n\n_real = cmd_resolve_repo\n\n\ndef cmd_resolve_repo(args):\n"
            f"    open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            + bodies[kind]
            + tail
        )
        self.plugin_root = self.plugin_with({tail: override})
        return self.plugin_root

    # --- what the mount recorded --------------------------------------------------

    def connections(self) -> int:
        return self.mount.connections

    def tool_names(self) -> list[str]:
        return [call["name"] for call in self.tool_calls()]

    def methods(self) -> list[str]:
        return self.mount.rpc_methods()

    @staticmethod
    def forms(mark: str) -> list[bytes]:
        """The mark and its base64 text at all three alignments inside a longer value.

        An alignment keeps only the characters the mark's own bytes decide, so
        the form is found wherever the mark was encoded.
        """

        raw, found = mark.encode("ascii"), [mark.encode("ascii")]
        for prefix in range(3):
            encoded = base64.b64encode(b"\0" * prefix + raw + b"\0\0\0")
            start = -(-8 * prefix // 6)
            end = (8 * (prefix + len(raw))) // 6
            found.append(encoded[start:end])
        return found

    def assert_absent(self, *marks: str, outputs: list[str] | None = None) -> None:
        """Fails when a mark, or its base64 form, is in a request's target, header value or body.

        A body that is compressed fails too. For the three content marks the
        search also covers `outputs` (each hook's stdout), and every file under
        `~/.semanticly`, which holds the session record and `injected.json`.
        """

        marks = marks or MARKS
        for sent in self.mount.wire():
            for mark in marks:
                for form in self.forms(mark):
                    self.assertNotIn(form, sent.blob(), f"{mark} left the machine")
        for request in self.mount.requests:
            self.assertNotIn(
                "content-encoding", request["headers"], "a compressed body would hide a mark"
            )
        where = {
            f"stdout {n}": text.encode("utf-8", "replace") for n, text in enumerate(outputs or [])
        }
        where.update(
            {path: text.encode("utf-8", "replace") for path, text in self.files_under_sem().items()}
        )
        for mark in marks:
            if mark not in CONTENT_MARKS:
                continue
            for name, blob in where.items():
                for form in self.forms(mark):
                    self.assertNotIn(form, blob, f"{mark} reached {name}")

    def assert_lookup_only(self) -> None:
        """Every request recorded belongs to a `list_repos` read and carries no content."""

        for call in self.tool_calls():
            self.assertEqual((call["name"], call["arguments"]), ("list_repos", {}))
        for request in self.mount.requests:
            self.assertEqual(request["path"], "/mcp", "a request left the MCP mount")
            self.assertFalse(CONTENT_KEYS & set(walk_keys(request["body"])), request["body"])

    def assert_one_mcp_session(self) -> None:
        self.assertEqual(
            self.methods(),
            ["initialize", "notifications/initialized", "tools/call", "DELETE"],
            "waits for session start's lookup (Task 7)",
        )

    def files_under_sem(self) -> dict[str, str]:
        return {
            str(p): p.read_text(encoding="utf-8", errors="replace")
            for p in self.sem.rglob("*")
            if p.is_file()
        }

    def stores(self) -> list[dict]:
        return [c for c in self.keychain.calls() if c["argv"][:1] in (["-i"], ["store"])]

    def argv_recorder(self) -> tuple[Path, Path]:
        """A plugin copy whose CLI appends its argv, and its stdin for `resolve-repo`, to a log.

        The copy changes nothing else. It becomes the plugin root of every hook run.
        """

        log = self.home / "argv.jsonl"
        probe = "def main(argv: list[str] | None = None) -> int:\n    use_utf8_streams()\n"
        recorder = (
            "def main(argv: list[str] | None = None) -> int:\n"
            "    import json as _j, sys as _s\n"
            "    _argv = list(sys.argv[1:] if argv is None else argv)\n"
            "    _in = _s.stdin.read() if _argv[:1] == ['resolve-repo'] else None\n"
            f"    open({str(log)!r}, 'a').write(_j.dumps({{'argv': _argv, 'stdin': _in}}) + '\\n')\n"
            "    use_utf8_streams()\n"
        )
        self.plugin_root = self.plugin_with({probe: recorder})
        return log, self.plugin_root

    @staticmethod
    def logged(log: Path) -> list[dict]:
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

"""The two privacy proofs (§9.5), run against the real hooks and the real bundled CLI.

Proof 1: no prompt, transcript or memory text leaves the machine before the
repository's basis is a `.semanticly` file or an announced default. Proof 2:
with neither source, nothing is sent from a signed-out machine, and a
signed-in one sends one argument-less `list_repos` read per session start.

Every assertion reads what `fakes.FakeMount` recorded: each request's raw
target, header values and body bytes, and every accepted connection. A test
that waits for a hook that is not built yet says so in its message, so a red
run names the missing behaviour.
"""

from __future__ import annotations

import json
import secrets
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path

from proof import (
    ACCEPTED,
    ALLOWED_HEADERS,
    BRANCH_PATHS,
    MINT,
    CONTENT_MARKS,
    HOOKS,
    MARKS,
    MEMORY_MARK,
    ORG_DEFAULT,
    PROJECT_MARK,
    PROMPT_MARK,
    REPO,
    ROW_12B,
    ROW_12C,
    ROWS,
    SESSION_MARK,
    TRANSCRIPT_MARK,
    UNBOUND,
    ProofTestCase,
    capture_minted,
    fakes,
    mints,
)
from strings import LOOKUP_SENTENCE
from test_ingest_hook import answered
from test_session_start import COWORK_PROJECT_DIR, UNSCOPED_TOKEN, cli, closed_port_origin

LOOKUP_WAIT = "waits for session start's lookup (Task 7)"
LOCATE_WAIT = "waits for the hooks' locate step (Task 8)"
MESSAGE_WAIT = "waits for session start's message module (Task 9)"


def not_json_rpc() -> dict:
    return fakes.http_answer(200, text="this is not json-rpc")


def only(basis: str) -> dict:
    return {"repo": REPO, "repo_basis": basis}


class Proof1Tests(ProofTestCase):
    """No content leaves before the basis is the file or an announced default."""

    def set_up_case(self, name: str):
        """Configures a fresh machine for `name`. Returns `(start_session, expectation, env)`."""

        env: dict = {}
        if name != "signed out":
            self.sign_in()
        self.announce()
        start, expect = True, "one"
        if name == "signed out":
            self.serve(ORG_DEFAULT)
            expect = "none"
        elif name == "old server":
            self.serve(fakes.ABSENT)
        elif name == "no default":
            self.serve(None)
        elif name in ("only_repo", "chosen"):
            self.serve(only(name))
        elif name == "named":
            self.serve(only("named"))
            env["SEMANTICLY_TOKEN"] = "slt_pinned_0123456789"
        elif name == "unknown basis":
            text, structured = fakes.repos_content(ROWS, ORG_DEFAULT)
            structured["resolved"] = {"repo": REPO, "repo_basis": "team_default"}
            self.mount.script["list_repos"] = fakes.tool_result(text, structured)
        elif name == "malformed answer":
            self.serve({"repo": "acme/support!", "repo_basis": "org_default"})
        elif name == "no row":
            self.serve({"repo": "acme/ghost", "repo_basis": "org_default"})
        elif name.startswith("refused "):
            self.serve(ORG_DEFAULT)
            kind = name.split(" ", 1)[1]
            expect = "attempt"
            if kind == "isError":
                self.mount.script["list_repos"] = fakes.refusal("missing_scope", "No.")
            elif kind == "not json-rpc":
                self.mount.script["initialize"] = not_json_rpc()
            else:
                self.mount.script["initialize"] = fakes.http_answer(
                    int(kind), {"error": {"code": "refused", "message": "No."}}
                )
        elif name == "unreachable":
            self.serve(ORG_DEFAULT)
            self.mount.reset_first = 2
            expect = "reset"
        elif name == "no session start":
            self.serve(ORG_DEFAULT)
            start, expect = False, "skip"
        elif name == "never announced":
            (self.sem / "announced.json").unlink()
            self.serve(ORG_DEFAULT)
            self.plant_record()
            start, expect = False, "skip"
        elif name == "failed branch":
            self.serve(ORG_DEFAULT)
            self.plant_record(provision="failed")
            start, expect = False, "skip"
        elif name == "older record, failed start":
            self.plant_record()
            self.serve(ORG_DEFAULT)
            self.mount.script["list_repos"] = fakes.refusal("missing_scope", "No.")
            expect = "attempt"
        else:
            raise AssertionError(name)
        return start, expect, env

    CASES = (
        "signed out",
        "old server",
        "no default",
        "only_repo",
        "chosen",
        "named",
        "unknown basis",
        "malformed answer",
        "no row",
        "refused isError",
        "refused 401",
        "refused 429",
        "refused 500",
        "refused not json-rpc",
        "unreachable",
        "no session start",
        "never announced",
        "failed branch",
        "older record, failed start",
    )

    def prove(self, hooks: tuple[str, ...]) -> None:
        for name in self.CASES:
            for hook in hooks:
                with self.subTest(case=name, hook=hook):
                    self.reset()
                    start, expect, env = self.set_up_case(name)
                    outputs = []
                    if start:
                        started = self.fire("session-start", **env)
                        outputs.append(started.stdout)
                        if expect == "reset":
                            self.assertGreaterEqual(
                                self.connections(),
                                1,
                                f"session start made no lookup: {LOOKUP_WAIT}",
                            )
                            self.mount.reset_first = 0
                        elif expect == "one":
                            self.assert_one_mcp_session()
                        elif expect == "attempt":
                            self.assertTrue(
                                self.mount.requests, f"session start made no lookup: {LOOKUP_WAIT}"
                            )
                        else:
                            self.assertEqual(self.connections(), 0, "signed out or closed")
                    before = self.connections()
                    for _ in range(2):
                        result = self.fire(hook, **env)
                        outputs.append(result.stdout)
                        self.assertEqual(result.stdout, "", f"{hook} printed")
                    self.assertEqual(
                        self.connections(), before, f"{hook} opened a connection of its own"
                    )
                    self.assert_absent(*CONTENT_MARKS, outputs=outputs)
                    self.assert_lookup_only()

    def test_no_prompt_text_leaves_the_machine_before_the_basis_is_the_file_or_a_default(self):
        """Drives `session-start.sh`, then `prompt-recall.sh`, over every row of §9.54."""

        self.prove(("prompt",))

    def test_no_transcript_or_memory_text_leaves_the_machine_without_the_file_or_a_default(self):
        """Drives the capture hooks and the sweep over the same rows."""

        self.prove(("ingest", "memory", "sweep"))

    def test_a_default_sends_the_prompt_only_after_the_list_repos_read(self):
        """The positive control. An announced `org_default` finds the prompt in one `recall`."""

        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT)
        self.fire("session-start")
        self.fire("prompt")
        carrying = [
            (i, r)
            for i, r in enumerate(self.mount.requests)
            if PROMPT_MARK.encode() in r["raw"] + r["target"].encode()
        ]
        self.assertEqual(len(carrying), 1, f"the prompt reached no request: {LOCATE_WAIT}")
        position, request = carrying[0]
        params = request["body"]["params"]
        self.assertEqual(params["name"], "recall")
        self.assertIn(PROMPT_MARK, params["arguments"]["query"])
        lookups = [
            i
            for i, call in enumerate(self.mount.requests)
            if (call["body"] or {}).get("params", {}).get("name") == "list_repos"
        ]
        self.assertTrue(
            lookups and lookups[0] < position,
            f"`list_repos` is recorded before the first `recall`: {LOOKUP_WAIT}",
        )

    def test_a_record_that_names_another_basis_sends_nothing(self):
        """Drives `locate` over a tampered record, and over a good one as the control."""

        for basis in ("only_repo", "chosen", "named", "file"):
            with self.subTest(basis=basis):
                self.reset()
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                self.plant_record(
                    basis=basis, provision=None, level=None if basis == "file" else "write"
                )
                for hook in ("prompt", "ingest", "memory", "sweep"):
                    self.fire(hook)
                self.assertEqual(self.connections(), 0)
        with self.subTest(basis="org_default, the control"):
            self.reset()
            self.sign_in(repo_token=True)
            self.announce()
            self.serve(ORG_DEFAULT)
            self.plant_record()
            self.fire("prompt")
            self.assertIn(
                "recall",
                self.tool_names(),
                f"a good default record sends the prompt: {LOCATE_WAIT}",
            )


class LookupChildTests(ProofTestCase):
    def entries(self, log: Path) -> list[dict]:
        return self.logged(log)

    def run_all(self) -> None:
        self.run_together("session-start", "sweep")
        self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")

    def test_only_session_start_has_a_lookup_child_and_it_is_given_no_prompt(self):
        """Drives the five hooks through a plugin copy whose CLI logs its argv and its stdin."""

        wanted = {"argv": ["resolve-repo", f"--session={SESSION_MARK}"], "stdin": ""}
        for announced in (False, True):
            with self.subTest(default="announced" if announced else "unannounced"):
                self.reset()
                log, _ = self.argv_recorder()
                self.sign_in(repo_token=True)
                self.serve(ORG_DEFAULT)
                if announced:
                    self.announce()
                self.run_all()
                found = self.entries(log)
                children = [e for e in found if e["argv"][:1] == ["resolve-repo"]]
                self.assertEqual(
                    children, [wanted], f"session start's one lookup child: {LOOKUP_WAIT}"
                )
                for entry in found:
                    argv = entry["argv"]
                    if argv[:1] == ["recall"] and "--" in argv:
                        continue  # the prompt hook's own recall carries the prompt after `--` (§6.3)
                    text = json.dumps(entry)
                    for mark in CONTENT_MARKS:
                        self.assertNotIn(mark, text)
                if not announced:
                    self.assertEqual(
                        [e for e in found if e["argv"][:1] in (["recall"], ["ingest"])],
                        [],
                        "an unannounced default recalls and captures nothing",
                    )
        with self.subTest(source="a .semanticly file"):
            self.reset()
            log, _ = self.argv_recorder()
            self.sign_in(repo_token=True)
            self.bind()
            self.run_all()
            self.assertEqual(
                [e for e in self.entries(log) if e["argv"][:1] == ["resolve-repo"]], []
            )


class SlowLookupTests(ProofTestCase):
    """A start run that meets its deadline or its cap silences the session."""

    SOURCES = ("startup", "compact")

    def later_hooks_are_silent(self) -> None:
        before = self.connections()
        self.fire("sweep")
        for _ in range(2):
            self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")
        self.assertEqual(self.connections(), before, "a later hook opened a connection")
        self.assert_absent(*CONTENT_MARKS)

    def test_a_timed_out_session_start_lookup_silences_the_session(self):
        """Drives `session-start.sh` over a stalled lookup, and over a start run killed at its cap."""

        for source in self.SOURCES:
            with self.subTest(case="a stalled lookup", source=source):
                self.reset()
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                self.mount.script["list_repos"] = fakes.stalled(
                    fakes.repos_answer(ROWS, ORG_DEFAULT)
                )
                self.plant_record()
                result = self.fire("session-start", source=source, SEMANTICLY_START_CAP="3")
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                shown = json.loads(result.stdout or "{}")
                self.assertEqual(
                    shown.get("hookSpecificOutput", {}).get("additionalContext"),
                    ROW_12C,
                    MESSAGE_WAIT,
                )
                self.assertEqual(shown.get("systemMessage"), LOOKUP_SENTENCE, MESSAGE_WAIT)
                self.assertEqual(
                    self.methods(), ["initialize", "notifications/initialized", "tools/call"]
                )
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual(
                    (record["basis"], record["reason"]), ("none", "unavailable"), LOOKUP_WAIT
                )
                self.later_hooks_are_silent()

            with self.subTest(case="a start run killed at its cap", source=source):
                self.reset()
                self.child_plugin("killed")
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                self.mount.script["POST /v1/repos/acme/support/provision"] = fakes.http_answer(
                    200, {"repo": REPO, "branch": "agents/dana"}
                )
                result = self.fire("session-start", source=source, SEMANTICLY_START_CAP="3")
                shown = json.loads(result.stdout or "{}")
                self.assertEqual(
                    shown.get("hookSpecificOutput", {}).get("additionalContext"),
                    ROW_12C,
                    MESSAGE_WAIT,
                )
                self.assertEqual(shown.get("systemMessage"), LOOKUP_SENTENCE, MESSAGE_WAIT)
                self.assertFalse(
                    self.record_path().exists(), f"a killed run leaves no record: {LOOKUP_WAIT}"
                )
                self.later_hooks_are_silent()

    def test_a_failed_session_start_lookup_is_not_overturned_by_an_older_record(self):
        """Drives `session-start.sh` over a refused lookup with an earlier record on disk."""

        for source in self.SOURCES:
            with self.subTest(source=source):
                self.reset()
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                self.mount.script["list_repos"] = fakes.refusal("missing_scope", "No.")
                self.plant_record()
                self.fire("session-start", source=source)
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual(record["basis"], "none", LOOKUP_WAIT)
                self.later_hooks_are_silent()


class NeitherSourceTests(ProofTestCase):
    """Proof 2: with neither source nothing leaves a signed-out machine."""

    def stdout_of(self, runs, who: str) -> list[str]:
        return [item[0] for item in runs[who]]

    def check_quiet_hooks(self, runs) -> None:
        for who in ("sweep", "prompt", "ingest", "memory"):
            self.assertEqual(set(self.stdout_of(runs, who)), {""}, who)

    def test_a_signed_out_machine_sends_nothing_at_all(self):
        """Drives a whole session with no sign-in, with an empty keychain and with a repo token."""

        for state in ("an empty keychain", "a repository token and no unscoped token"):
            with self.subTest(keychain=state):
                self.reset()
                self.serve(None)
                if state != "an empty keychain":
                    self.sign_in_repo_only()
                runs = self.session()
                self.assertEqual(self.connections(), 0)
                self.assertEqual(self.mount.requests, [])
                self.assertEqual(self.stores(), [], "the keychain holds reads and no store")
                shown = json.loads(runs["session-start"][0][0])
                self.assertEqual(shown["systemMessage"], UNBOUND)
                self.assertEqual(
                    shown.get("hookSpecificOutput", {}).get("additionalContext"),
                    ROW_12C,
                    MESSAGE_WAIT,
                )
                self.check_quiet_hooks(runs)
                files = self.files_under_sem()
                self.assertNotIn("announced.json", [Path(p).name for p in files])
                for content in files.values():
                    self.assertNotIn("slt_", content, "a token reached ~/.semanticly")

    def state_b(self, resolved: object, row: str) -> None:
        self.reset()
        self.sign_in()
        self.serve(resolved)
        runs = self.session()
        self.assertEqual(
            [r["body"]["method"] if r["body"] else r["method"] for r in self.mount.requests],
            ["initialize", "notifications/initialized", "tools/call", "DELETE"],
            f"the whole record is one MCP session: {LOOKUP_WAIT}",
        )
        self.assertEqual(self.connections(), 4)
        first, _, call, _ = self.mount.requests
        self.assertEqual(
            first["body"],
            {
                "jsonrpc": "2.0",
                "method": "initialize",
                "id": 1,
                "params": {
                    "protocolVersion": cli.MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "claude-code", "version": cli.VERSION},
                },
            },
        )
        self.assertEqual(call["body"]["params"], {"name": "list_repos", "arguments": {}})
        for request in self.mount.requests:
            self.assertEqual(request["headers"]["authorization"], f"Bearer {UNSCOPED_TOKEN}")
            self.assertLessEqual(set(request["headers"]), ALLOWED_HEADERS)
        self.assert_absent(*MARKS)
        self.assertEqual(self.stores(), [])
        shown = json.loads(runs["session-start"][0][0])
        self.assertEqual(shown["systemMessage"], UNBOUND)
        self.assertEqual(
            shown.get("hookSpecificOutput", {}).get("additionalContext"), row, MESSAGE_WAIT
        )
        self.check_quiet_hooks(runs)

    def test_a_signed_in_machine_with_neither_source_sends_only_the_argument_less_list_repos_read(
        self,
    ):
        """Drives a whole session with `resolved` null, then with `resolved` absent."""

        with self.subTest(resolved="null"):
            self.state_b(None, ROW_12B)
        with self.subTest(resolved="absent"):
            self.state_b(fakes.ABSENT, ROW_12C)

    def test_a_session_with_neither_source_sends_nothing_after_its_one_read(self):
        """The sweep, two prompts, a slice and a memory run add no connection."""

        self.sign_in()
        self.serve(None)
        self.fire("session-start")
        after_read = self.connections()
        self.fire("sweep")
        self.fire("prompt")
        self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")
        self.assertEqual(self.connections(), after_read)
        self.assert_absent(*CONTENT_MARKS)


class InjectedContextProofTests(ProofTestCase):
    def test_no_query_holds_the_text_of_a_leading_block(self):
        """P-34 (Task 21, §6.9). A mark in a leading block never leaves; the person's mark does."""

        planted = "zq7injected_8d2e51"
        for road in ("file", "default"):
            with self.subTest(road=road):
                self.reset()
                self.sign_in(repo_token=True)
                if road == "file":
                    self.bind(REPO)
                else:
                    self.announce()
                    self.serve(ORG_DEFAULT)
                    self.fire("session-start")
                self.prompt_override = (
                    f"<system-reminder>{planted}</system-reminder>\n"
                    f"What is the refund rule? {PROMPT_MARK}"
                )
                self.fire("prompt")
                blobs = [r["raw"] + r["target"].encode() for r in self.mount.requests]
                self.assertTrue(
                    any(PROMPT_MARK.encode() in b for b in blobs),
                    "the person's text reached the recall",
                )
                self.assertFalse(any(planted.encode() in b for b in blobs))
        for name, prompt in (
            ("blocks alone", f"<system-reminder>{planted}</system-reminder>"),
            ("unclosed", f"<system-reminder>{planted} {PROMPT_MARK}"),
        ):
            with self.subTest(prompt=name):
                self.reset()
                self.sign_in(repo_token=True)
                self.bind(REPO)
                self.prompt_override = prompt
                self.fire("prompt")
                self.assertEqual(self.mount.requests, [])


class FileAndCoworkTests(ProofTestCase):
    def test_a_file_bound_project_sends_nothing_to_the_default(self):
        """Drives five hooks under a file that names another repository than the default."""

        self.sign_in()
        self.keychain.put(
            "semanticly", cli.keychain_account("acme/checkout", self.origin), "slt_checkout"
        )
        self.announce()
        self.serve(ORG_DEFAULT)
        self.bind("acme/checkout")
        self.fire("session-start")
        self.fire("sweep")
        self.fire("prompt")
        self.fire("ingest", event="PreCompact")
        self.fire("memory", event="PreCompact")
        for sent in self.mount.wire():
            self.assertNotIn(b"acme/support", sent.blob())
            self.assertNotIn(b"acme%2Fsupport", sent.blob())
        self.assertNotIn("list_repos", self.tool_names())

        (self.project / ".semanticly").unlink()
        self.fire("session-start", source="compact")
        self.fire("ingest", event="SessionEnd")
        self.fire("memory", event="SessionEnd")
        self.fire("sweep")
        to_default = [
            c
            for c in self.tool_calls()
            if c["name"] in ("ingest",) and c["arguments"].get("repo") == REPO
        ]
        self.assertEqual(to_default, [], "this session's text reached the default")

    def test_cowork_sends_nothing_before_a_recall(self):
        """Drives five hooks signed in under Cowork's project directory."""

        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT)
        env = {"CLAUDE_PROJECT_DIR": COWORK_PROJECT_DIR}
        self.fire("session-start", **env)
        self.fire("sweep", **env)
        self.fire("prompt", **env)
        self.fire("ingest", event="PreCompact", **env)
        self.fire("memory", event="PreCompact", **env)
        self.assertEqual(self.connections(), 0)


class UnannouncedTests(ProofTestCase):
    def test_an_unannounced_default_sends_only_the_list_repos_read_for_a_whole_session(self):
        """Drives a whole session under a default with no `announced.json` entry."""

        self.sign_in(repo_token=True)
        self.serve(ORG_DEFAULT)
        self.session()
        lookups = [n for n in self.tool_names() if n == "list_repos"]
        self.assertEqual(len(lookups), 1, f"exactly one read: {LOOKUP_WAIT}")
        self.assertEqual(self.tool_names(), lookups, "nothing else was sent")
        self.assert_lookup_only()
        self.assert_absent(*CONTENT_MARKS)
        for sent in self.mount.wire():
            self.assertNotIn(b"acme/support", sent.blob(), "the default's name left")


class EnvironmentTests(ProofTestCase):
    """No variable outside the allow-list reaches any output (§6.81)."""

    NAMES = (
        "CLAUDECODE CLAUDE_AGENT_SDK_MCP_NO_PREFIX CLAUDE_AGENT_SDK_VERSION "
        "CLAUDE_CODE_ACCOUNT_UUID CLAUDE_CODE_CHILD_NOTES_DIR CLAUDE_CODE_CHILD_SESSION "
        "CLAUDE_CODE_DESKTOP_APP_VERSION CLAUDE_CODE_DISABLE_CRON "
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE CLAUDE_CODE_EAGER_FLUSH "
        "CLAUDE_CODE_EMIT_STARTUP_TIMING CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES "
        "CLAUDE_CODE_ENABLE_ASK_USER_QUESTION_TOOL CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING "
        "CLAUDE_CODE_ENABLE_TASKS CLAUDE_CODE_ENTRYPOINT CLAUDE_CODE_HOST_SESSION_ID "
        "CLAUDE_CODE_HOST_SHORT_TEMP_DIRS CLAUDE_CODE_MESSAGING_SOCKET "
        "CLAUDE_CODE_MESSAGING_TOKEN CLAUDE_CODE_ORGANIZATION_UUID "
        "CLAUDE_CODE_QUESTION_PREVIEW_FORMAT CLAUDE_CODE_REPORT_FINDINGS "
        "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH CLAUDE_CODE_SESSION_ATTENDED "
        "CLAUDE_CODE_SESSION_ID CLAUDE_CODE_SIMPLE CLAUDE_CODE_STARTUP_FAILURE_RESULTS "
        "CLAUDE_CODE_TERMINAL_MCP_TOOLS CLAUDE_CODE_USER_EMAIL CLAUDE_ENV_FILE CLAUDE_PID "
        "CLAUDE_PREVIEW_CLASSIFIER_FLOOR"
    ).split()
    USERINFO = "zq7userinfo_p4ss"

    def sentinels(self) -> dict[str, str]:
        planted = {
            name: f"zq7env_{n:02d}_{secrets.token_hex(3)}" for n, name in enumerate(self.NAMES)
        }
        planted[f"CLAUDE_{secrets.token_hex(4).upper()}"] = "zq7env_random_" + secrets.token_hex(3)
        return planted

    def gather(self, runs, log: Path) -> str:
        """Everything a sentinel must stay out of, as one text."""

        parts = []
        for outputs in runs.values():
            for item in outputs:
                parts.extend(item)
        parts += list(self.files_under_sem().values())
        parts += [sent.blob().decode("utf-8", "replace") for sent in self.mount.wire()]
        parts.append(log.read_text(encoding="utf-8") if log.exists() else "")
        return "\n".join(str(p) for p in parts)

    def configure(self, state: str) -> None:
        self.sign_in(repo_token=True)
        self.serve(ORG_DEFAULT if state != "neither" else None)
        if state == "a file":
            self.bind()
        if state == "an announced default":
            self.announce()

    def test_no_variable_outside_the_allow_list_reaches_any_output(self):
        """Drives a whole session in four states with sentinels in every probed name."""

        for state in ("a file", "an announced default", "an unannounced default", "neither"):
            with self.subTest(state=state):
                self.reset()
                log, _ = self.argv_recorder()
                self.configure(state)
                planted = self.sentinels()
                runs = self.session_with(planted)
                text = self.gather(runs, log)
                for name, value in planted.items():
                    self.assertNotIn(value, text, f"{name} reached an output")
                stdout = "\n".join(item[0] for outs in runs.values() for item in outs)
                self.assertNotIn(PROJECT_MARK, stdout)
                for blob in self.files_under_sem().values():
                    self.assertNotIn(PROJECT_MARK, blob, "the project path reached a record")
                for sent in self.mount.wire():
                    self.assertNotIn(PROJECT_MARK.encode(), sent.blob())
        with self.subTest(origin="userinfo"):
            self.reset()
            log, _ = self.argv_recorder()
            self.configure("an announced default")
            host = self.origin.split("//", 1)[1]
            runs = self.session_with({"SEMANTICLY_API_URL": f"http://user:{self.USERINFO}@{host}"})
            self.assertNotIn(self.USERINFO, self.gather(runs, log))

    def session_with(self, env: dict[str, str]):
        """`session()` with `env` in every hook's environment."""

        original = self.hook_env
        self.hook_env = lambda **o: original(**{**env, **o})
        original_run = self.fire

        def run(name, source="startup", event="SessionEnd", **extra):
            return original_run(name, source, event, **{**env, **extra})

        self.fire = run
        try:
            return self.session()
        finally:
            self.fire = original_run
            self.hook_env = original


class SearchTests(ProofTestCase):
    """The proofs are only as good as the search, so the search is proved first."""

    def post(self, body: bytes) -> None:
        import urllib.error
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            opener.open(
                urllib.request.Request(self.mount.url + "/probe", data=body, method="POST"),
                timeout=5,
            ).read()
        except urllib.error.HTTPError:
            pass

    def test_the_search_finds_a_mark_in_base64_at_every_alignment(self):
        """Drives `assert_absent` over a mark encoded after 0, 1 and 2 bytes of prefix."""

        import base64

        for prefix in (b"", b"x", b"xy"):
            with self.subTest(prefix=prefix):
                self.reset()
                self.post(base64.b64encode(prefix + PROMPT_MARK.encode() + b"tail"))
                with self.assertRaises(AssertionError):
                    self.assert_absent(PROMPT_MARK)
        self.reset()
        self.post(b"nothing to see here")
        self.assert_absent(*MARKS)

    def test_the_search_finds_a_content_mark_in_stdout_and_in_any_file_under_the_home(self):
        """Drives `assert_absent` over a hook's stdout, a record, `injected.json` and a stray file."""

        import base64

        with self.subTest(place="stdout"):
            with self.assertRaises(AssertionError):
                self.assert_absent(TRANSCRIPT_MARK, outputs=[f"context {TRANSCRIPT_MARK}"])
        for name in ("checkpoints/s.repo.json", "checkpoints/s.injected.json", "stray.txt"):
            with self.subTest(place=name):
                self.reset()
                path = self.sem / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    base64.b64encode(f"x{MEMORY_MARK}".encode()).decode(), encoding="utf-8"
                )
                with self.assertRaises(AssertionError):
                    self.assert_absent(MEMORY_MARK)
        with self.subTest(place="a mark that is not a content mark"):
            self.reset()
            (self.sem / "stray.txt").write_text(SESSION_MARK, encoding="utf-8")
            self.assert_absent(SESSION_MARK)


class CaptureThroughTheHooksTests(ProofTestCase):
    """What the capture hooks upload, once a default is announced."""

    TOOL_USE = "zq7tooluse_17ab"
    TOOL_RESULT = "zq7toolresult_29cd"
    THINKING = "zq7thinking_3bef"

    def announced_default(self, level: str = "write") -> None:
        self.sign_in(repo_token=True)
        self.announce(variant="read" if level == "read" else "write")
        rows = [{**ROWS[0], "level": level}, ROWS[1]]
        self.serve(ORG_DEFAULT, rows)
        self.plant_record(level=level)
        # What the session-start recall leaves for the CLI's capture gate.
        path = self.record_path("injected.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"repo": REPO, "level": level, "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def posts(self) -> list[dict]:
        return [
            c["arguments"]
            for c in self.tool_calls()
            if c["name"] == "ingest" and "slice" in c["arguments"]
        ]

    def test_a_reader_captures_nothing_through_any_hook(self):
        """Drives `ingest.sh`, `memory.sh` and `sweep.sh` under an announced default at `read`."""

        waits = {"ingest": "Task 8", "memory": "Task 8", "sweep": "Task 9"}
        for hook, task in waits.items():
            with self.subTest(hook=hook, level="write, the control"):
                self.reset()
                self.announced_default("write")
                self.fire(hook, event="SessionEnd")
                self.assertTrue(
                    self.posts(), f"a writer's {hook} uploaded nothing: waits for {task}"
                )
            with self.subTest(hook=hook, level="read"):
                self.reset()
                self.announced_default("read")
                self.fire(hook, event="SessionEnd")
                self.assertEqual(self.connections(), 0, f"{hook} sent for a reader")
                self.assert_absent(TRANSCRIPT_MARK, MEMORY_MARK)

    def test_a_slice_through_the_hook_holds_message_text_alone(self):
        """Drives `ingest.sh` over a transcript with `tool_use`, `tool_result` and `thinking` blocks."""

        self.announced_default()
        rows = [
            {
                "uuid": "u1",
                "type": "user",
                "sessionId": "x",
                "cwd": "/Users/someone",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"Question {TRANSCRIPT_MARK}"},
                        {"type": "tool_result", "tool_use_id": "t1", "content": self.TOOL_RESULT},
                    ],
                },
            },
            {
                "uuid": "u2",
                "type": "assistant",
                "sessionId": "x",
                "cwd": "/Users/someone",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": f"Answer {TRANSCRIPT_MARK}"},
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "Bash",
                            "input": {"command": self.TOOL_USE},
                        },
                        {"type": "thinking", "thinking": self.THINKING},
                    ],
                },
            },
        ]
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.fire("ingest", event="SessionEnd")
        posted = self.posts()
        self.assertTrue(
            posted, "the hook posted no slice: waits for the hooks' locate step (Task 8)"
        )
        body = json.dumps(posted)
        self.assertIn(TRANSCRIPT_MARK, body)
        for other in (self.TOOL_USE, self.TOOL_RESULT, self.THINKING):
            self.assertNotIn(other, body, "a block that is no message text was uploaded")

    # Rows Claude Code writes as `type: user` that the person did not type. The
    # shapes mirror real transcripts; the text is invented.

    NOT_TYPED = {
        "a compaction summary": {
            "isCompactSummary": True,
            "isVisibleInTranscriptOnly": True,
            "content": "This session is being continued. Summary: {mark}",
        },
        "an isMeta skill body": {
            "isMeta": True,
            "content": "Base directory for this skill. Steps: {mark}",
        },
        "an isMeta text block": {
            "isMeta": True,
            "content": [{"type": "text", "text": "Expanded command {mark}"}],
        },
        "an isMeta system reminder": {
            "isMeta": True,
            "content": "<system-reminder>Reminder {mark}</system-reminder>",
        },
        "a local command caveat": {
            "isMeta": True,
            "content": "<local-command-caveat>Caveat {mark}</local-command-caveat>",
        },
        "built-in command output": {
            "content": "<local-command-stdout>Output {mark}</local-command-stdout>"
        },
        "built-in command errors": {
            "content": "<local-command-stderr>Error {mark}</local-command-stderr>"
        },
        "a shell input": {"content": "<bash-input>echo {mark}</bash-input>"},
        "a shell output": {
            "content": "<bash-stdout>{mark}</bash-stdout><bash-stderr></bash-stderr>"
        },
        "a shell error": {
            "content": "<bash-stdout></bash-stdout><bash-stderr>{mark}</bash-stderr>"
        },
        "a task notification": {
            "origin": {"kind": "task-notification"},
            "promptSource": "system",
            "content": "<task-notification>\n<task-id>b1</task-id>\n"
            "<result>Subagent result {mark}</result>\n</task-notification>",
        },
    }

    # The slash command the person typed. Claude Code marks the skill form
    # `origin.kind: human` and writes the skill body as a separate isMeta row.

    TYPED_COMMANDS = {
        "a typed skill command": {
            "origin": {"kind": "human"},
            "content": "<command-message>review is running…</command-message>\n"
            "<command-name>/review</command-name>\n"
            "<command-args>{mark}</command-args>",
        },
        "a typed built-in command": {
            "content": "<command-name>/add-dir</command-name>\n"
            "<command-message>add-dir</command-message>\n"
            "<command-args>{mark}</command-args>"
        },
    }

    # Blocks inside a person's row. Claude Code attaches the IDE blocks, which
    # carry file paths and contents; the person pasted the pasted block.

    ATTACHED_BLOCKS = {
        "an IDE opened-file block": "<ide_opened_file>Opened /Users/someone/{mark}.py</ide_opened_file>",
        "an IDE selection block": "<ide_selection>Selected lines: {mark}</ide_selection>",
    }
    PERSON_BLOCKS = {
        "a pasted block": "<pasted_content>Pasted {mark}</pasted_content>",
        "the typed text beside attached blocks": "Fix this {mark}",
    }

    @staticmethod
    def user_row(uuid: str, shape: dict, mark: str) -> dict:
        content = shape["content"]
        if isinstance(content, str):
            content = content.format(mark=mark)
        else:
            content = [{**block, "text": block["text"].format(mark=mark)} for block in content]
        flags = {k: v for k, v in shape.items() if k != "content"}
        return {
            "parentUuid": None,
            "isSidechain": False,
            "userType": "external",
            "cwd": "/Users/someone",
            "sessionId": "x",
            "version": "2.0.0",
            "type": "user",
            "uuid": uuid,
            "timestamp": "2026-11-30T00:00:00.000Z",
            **flags,
            "message": {"role": "user", "content": content},
        }

    def test_a_slice_through_the_hook_holds_only_typed_messages_and_replies(self):
        """Drives `ingest.sh` over every `type: user` row and block the person did not type."""

        self.announced_default()
        typed, reply = "zq7typed_5a1c", "zq7reply_6b2d"
        planted = {
            kind: f"zq7untyped_{n:02d}_{secrets.token_hex(3)}"
            for n, kind in enumerate(self.NOT_TYPED)
        }
        commands = {
            kind: f"zq7command_{n:02d}_{secrets.token_hex(3)}"
            for n, kind in enumerate(self.TYPED_COMMANDS)
        }
        rows = [
            self.user_row(
                "t1",
                {
                    "origin": {"kind": "human"},
                    "promptSource": "typed",
                    "content": "Question {mark}",
                },
                typed,
            )
        ]
        for n, (kind, shape) in enumerate(self.NOT_TYPED.items()):
            rows.append(self.user_row(f"n{n}", shape, planted[kind]))
        for n, (kind, shape) in enumerate(self.TYPED_COMMANDS.items()):
            rows.append(self.user_row(f"c{n}", shape, commands[kind]))
        attached = {
            kind: f"zq7attached_{n:02d}_{secrets.token_hex(3)}"
            for n, kind in enumerate(self.ATTACHED_BLOCKS)
        }
        person = {
            kind: f"zq7person_{n:02d}_{secrets.token_hex(3)}"
            for n, kind in enumerate(self.PERSON_BLOCKS)
        }
        blocks = [
            {"type": "text", "text": text.format(mark=marks[kind])}
            for texts, marks in ((self.ATTACHED_BLOCKS, attached), (self.PERSON_BLOCKS, person))
            for kind, text in texts.items()
        ]
        rows.append(
            self.user_row(
                "b1", {"origin": {"kind": "human"}, "promptSource": "sdk", "content": blocks}, ""
            )
        )
        rows.append(
            {
                "parentUuid": "t1",
                "isSidechain": False,
                "type": "assistant",
                "uuid": "a1",
                "sessionId": "x",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": f"Answer {reply}"}],
                },
            }
        )
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.fire("ingest", event="SessionEnd")
        posted = self.posts()
        self.assertTrue(posted, "the hook posted no slice")
        body = json.dumps(posted)
        kept = {"a typed message": typed, "a reply": reply, **commands, **person}
        for kind, mark in kept.items():
            with self.subTest(kept=kind):
                self.assertIn(mark, body, f"{kind} did not reach the slice")
        for kind, mark in {**planted, **attached}.items():
            with self.subTest(dropped=kind):
                self.assertFalse(mark in body, f"{kind} was uploaded as a message")
                self.assert_absent(mark)

    # Rows the filter drops by flag, notice, model or origin. Each test plants a
    # typed message and a reply beside them, and both must still go.

    INTERRUPTS = ("[Request interrupted by user]", "[Request interrupted by user for tool use]")

    @staticmethod
    def planted(kind: str) -> str:
        return f"zq7{kind}_{secrets.token_hex(4)}"

    def typed_row(self, uuid: str, mark: str, **flags) -> dict:
        return self.user_row(
            uuid,
            {
                "origin": {"kind": "human"},
                "promptSource": "typed",
                "content": "Question {mark}",
                **flags,
            },
            mark,
        )

    @staticmethod
    def reply_row(uuid: str, mark: str, **message) -> dict:
        return {
            "parentUuid": None,
            "isSidechain": False,
            "type": "assistant",
            "uuid": uuid,
            "sessionId": "x",
            "message": {
                "role": "assistant",
                **message,
                "content": [{"type": "text", "text": f"Answer {mark}"}],
            },
        }

    def slice_through(self, hook: str, rows: list[dict]) -> list[dict]:
        """The messages `hook` posted for this session, over a transcript of `rows`."""

        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.fire(hook, event="SessionEnd")
        messages = [
            message
            for posted in self.posts()
            if posted.get("session_ref") == SESSION_MARK
            for message in posted["slice"]
        ]
        self.assertTrue(messages, f"{hook} posted no slice for this session")
        return messages

    def assert_split(self, messages: list[dict], kept: dict, dropped: dict) -> None:
        body = json.dumps(messages)
        for kind, mark in kept.items():
            with self.subTest(kept=kind):
                self.assertIn(mark, body, f"{kind} did not reach the slice")
        for kind, mark in dropped.items():
            with self.subTest(dropped=kind):
                self.assertFalse(mark in body, f"{kind} was uploaded as a message")
                self.assert_absent(mark)

    def test_a_sidechain_row_is_not_uploaded(self):
        """Drives `ingest.sh` over user and assistant rows whose `isSidechain` is truthy."""

        self.announced_default()
        kept = {"a typed message": self.planted("typed"), "a reply": self.planted("reply")}
        dropped = {
            f"isSidechain {flag!r}": self.planted(f"sidechain{n}")
            for n, flag in enumerate((True, 1, "true"))
        }
        rows = [self.typed_row("t1", kept["a typed message"])]
        rows += [
            self.typed_row(f"s{n}", dropped[f"isSidechain {flag!r}"], isSidechain=flag)
            for n, flag in enumerate((True, 1, "true"))
        ]
        dropped["a sidechain assistant reply"] = self.planted("sidechainreply")
        rows.append(
            {**self.reply_row("s9", dropped["a sidechain assistant reply"]), "isSidechain": True}
        )
        rows.append(self.reply_row("a1", kept["a reply"]))
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_meta_or_compaction_flag_drops_a_row_by_truthiness(self):
        """Drives `ingest.sh` over `isMeta` and `isCompactSummary` set to values other than true."""

        self.announced_default()
        kept = {"a typed message": self.planted("typed"), "a reply": self.planted("reply")}
        flags = [(flag, value) for flag in ("isMeta", "isCompactSummary") for value in (1, "true")]
        dropped = {
            f"{flag} {value!r}": self.planted(f"flag{n}") for n, (flag, value) in enumerate(flags)
        }
        rows = [self.typed_row("t1", kept["a typed message"])]
        rows += [
            self.user_row(
                f"f{n}", {flag: value, "content": "Expanded {mark}"}, dropped[f"{flag} {value!r}"]
            )
            for n, (flag, value) in enumerate(flags)
        ]
        rows.append(self.reply_row("a1", kept["a reply"]))
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_row_holding_only_an_interrupt_notice_is_not_uploaded(self):
        """Drives `ingest.sh` over the notices Claude Code writes when the person interrupts.

        The notice's text is fixed, so each notice row's uuid is its mark. The
        longer notice padded with 65 spaces is one past INTERRUPT_SPAN, so it is
        not compared and goes.
        """

        self.announced_default()
        kept = {
            "a typed message": self.planted("typed"),
            "a reply": self.planted("reply"),
            "a typed message that opens with a notice": self.planted("afternotice"),
            "the tool-use notice padded past the span": self.planted("pastspan"),
        }
        shapes = {
            "the notice as a string": self.INTERRUPTS[0],
            "the tool-use notice as a string": self.INTERRUPTS[1],
            "the notice padded with whitespace": f"\n  {self.INTERRUPTS[0]}  \n",
            "the tool-use notice as a text block": [{"type": "text", "text": self.INTERRUPTS[1]}],
        }
        dropped = {kind: self.planted(f"interrupt{n}") for n, kind in enumerate(shapes)}
        dropped["the notice beside a tool result"] = self.planted("interrupttool")
        rows = [self.typed_row("t1", kept["a typed message"])]
        rows += [
            self.user_row(dropped[kind], {"content": content}, "")
            for kind, content in shapes.items()
        ]
        beside = self.user_row(
            dropped["the notice beside a tool result"],
            {"content": [{"type": "text", "text": self.INTERRUPTS[1]}]},
            "",
        )
        beside["message"]["content"].insert(
            0, {"type": "tool_result", "tool_use_id": "t9", "content": "stopped"}
        )
        rows.append(beside)
        rows.append(
            self.user_row(
                "t2",
                {"content": self.INTERRUPTS[0] + " Then {mark}"},
                kept["a typed message that opens with a notice"],
            )
        )
        rows.append(
            self.user_row(
                kept["the tool-use notice padded past the span"],
                {"content": self.INTERRUPTS[1] + " " * 65},
                "",
            )
        )
        rows.append(self.reply_row("a1", kept["a reply"]))
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_synthetic_assistant_reply_is_not_uploaded(self):
        """Drives `ingest.sh` over an assistant row whose `message.model` is `<synthetic>`."""

        self.announced_default()
        kept = {
            "a typed message": self.planted("typed"),
            "a model's reply": self.planted("reply"),
            "a reply that names no model": self.planted("nomodel"),
        }
        dropped = {"a synthetic reply": self.planted("synthetic")}
        rows = [
            self.typed_row("t1", kept["a typed message"]),
            self.reply_row("y1", dropped["a synthetic reply"], model="<synthetic>"),
            self.reply_row("a1", kept["a model's reply"], model="claude-opus-4-1"),
            self.reply_row("a2", kept["a reply that names no model"]),
        ]
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_user_row_from_an_origin_other_than_a_human_is_not_uploaded(self):
        """Drives `ingest.sh` over plain `type: user` rows whose `origin.kind` is not `human`."""

        self.announced_default()
        kept = {
            "a typed message": self.planted("typed"),
            "a reply": self.planted("reply"),
            "a row with no origin": self.planted("noorigin"),
            "a typed built-in command, which has no origin": self.planted("command"),
            "a row whose origin is a string": self.planted("stringorigin"),
            "a row whose origin is a list": self.planted("listorigin"),
        }
        kinds = ("coordinator", "channel", "agent")
        dropped = {
            f"origin.kind {kind}": self.planted(f"origin{n}") for n, kind in enumerate(kinds)
        }
        dropped["an empty origin"] = self.planted("emptyorigin")
        rows = [self.typed_row("t1", kept["a typed message"])]
        rows += [
            self.user_row(
                f"o{n}",
                {"origin": {"kind": kind}, "content": "Message {mark}"},
                dropped[f"origin.kind {kind}"],
            )
            for n, kind in enumerate(kinds)
        ]
        rows.append(
            self.user_row(
                "e1", {"origin": {}, "content": "Message {mark}"}, dropped["an empty origin"]
            )
        )

        # An origin that is not an object is judged by the other rules, as no origin is.

        rows.append(
            self.user_row(
                "s1",
                {"origin": "agent", "content": "Message {mark}"},
                kept["a row whose origin is a string"],
            )
        )
        rows.append(
            self.user_row(
                "l1",
                {"origin": [{"kind": "agent"}], "content": "Message {mark}"},
                kept["a row whose origin is a list"],
            )
        )
        rows.append(self.user_row("p1", {"content": "Plain {mark}"}, kept["a row with no origin"]))
        rows.append(
            self.user_row(
                "c1",
                self.TYPED_COMMANDS["a typed built-in command"],
                kept["a typed built-in command, which has no origin"],
            )
        )
        rows.append(self.reply_row("a1", kept["a reply"]))
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    # A command Claude runs itself (Task 15.5, finding 8). The fixture is five
    # rows of the owner's interactive Claude Code 2.1.311 transcript, scrubbed.
    # The person's term became TYPED_ARG in the prompt and CLAUDE_ARG wherever
    # Claude carried it, so each mark shows which row it travelled in.

    COMMAND_FIXTURE = Path(__file__).resolve().parent / "testdata" / "claude_run_command.jsonl"
    TYPED_ARG = "zq7typedarg_7e42b1"
    CLAUDE_ARG = "zq7claudearg_3c91d0"

    def test_a_command_claude_runs_itself_uploads_as_the_readme_says(self):
        """P-21. Of Claude's Skill call, its result and the isMeta body, only Claude's reply goes.

        The README takes `15-readme-command-after-dropped`. The tool call, the
        tool result and the expanded command are left out. Claude's reply goes
        as every reply does, and in the fixture it repeats the argument.
        """

        self.announced_default()
        rows = [
            json.loads(line)
            for line in self.COMMAND_FIXTURE.read_text(encoding="utf-8").splitlines()
        ]
        prompt, call, result, body, reply = rows
        self.assertEqual(call["message"]["content"][0]["name"], "Skill")
        self.assertEqual(body["sourceToolUseID"], call["message"]["content"][0]["id"])
        self.assertEqual(list(call["wireToolInputs"]), [call["message"]["content"][0]["id"]])
        self.assertIs(body["isMeta"], True)

        messages = self.slice_through("ingest", rows)
        self.assertEqual(
            messages,
            [
                {
                    "uuid": prompt["uuid"],
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"look up what Semantic.ly knows about "
                            f"{self.TYPED_ARG}, using /semanticly:recall",
                        }
                    ],
                },
                {
                    "uuid": reply["uuid"],
                    "role": "assistant",
                    "content": [
                        {
                            "type": "text",
                            "text": f"I'll run the bundled CLI's recall with "
                            f'"{self.CLAUDE_ARG}" as the query.',
                        }
                    ],
                },
            ],
        )
        for row in (call, result, body):
            with self.subTest(dropped=row["uuid"]):
                self.assert_absent(row["uuid"])
        for text in (
            "Launching skill",
            "Recall this from the Semantic.ly repository",
            '"skill"',
            "toolu_fixture02",
        ):
            with self.subTest(absent=text):
                for sent in self.mount.wire():
                    self.assertNotIn(text.encode(), sent.blob())

    def test_a_command_claude_runs_through_the_skill_tool_is_not_uploaded(self):
        """P-22. Question B19 (f)'s three rows, with an isMeta body shaped like a typed command.

        Without its `isMeta` flag the body would be kept, because it opens with
        `<command-name>`. So the flag is the one rule that drops it.
        """

        self.announced_default()
        kept = {"a typed message": self.planted("typed"), "a reply": self.planted("reply")}
        dropped = {
            "the Skill call's input": self.planted("skillinput"),
            "the tool result": self.planted("toolresult"),
            "the isMeta body": self.planted("metabody"),
        }
        rows = [
            self.typed_row("t1", kept["a typed message"]),
            {
                "parentUuid": "t1",
                "isSidechain": False,
                "type": "assistant",
                "uuid": "k1",
                "sessionId": "x",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_p22",
                            "name": "Skill",
                            "input": {
                                "skill": "semanticly:recall",
                                "args": dropped["the Skill call's input"],
                            },
                        }
                    ],
                },
            },
            {
                **self.user_row("k2", {"content": ""}, ""),
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_p22",
                            "content": dropped["the tool result"],
                        }
                    ],
                },
            },
            self.user_row(
                "k3",
                {
                    "isMeta": True,
                    "sourceToolUseID": "toolu_p22",
                    "content": [
                        {
                            "type": "text",
                            "text": "<command-name>/semanticly:recall</command-name>\n"
                            "Recall this. {mark}",
                        }
                    ],
                },
                dropped["the isMeta body"],
            ),
            self.reply_row("a1", kept["a reply"]),
        ]
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_cursor_on_a_dropped_row_resends_no_row_before_it(self):
        """Drives `ingest.sh` and `sweep.sh` with the server's cursor on a command-output row."""

        for hook in ("ingest", "sweep"):
            with self.subTest(hook=hook):
                self.reset()
                self.announced_default()

                def ingest(arguments: dict) -> dict:
                    if "slice" in arguments:
                        return fakes.tool_result("Accepted.", ACCEPTED)
                    mine = arguments.get("session_ref") == SESSION_MARK
                    return fakes.tool_result("cursor", {"cursor": "n1" if mine else None})

                self.mount.script["ingest"] = ingest
                marks = {
                    name: self.planted(name)
                    for name in ("before", "beforereply", "output", "after", "afterreply")
                }
                rows = [
                    self.typed_row("t1", marks["before"]),
                    self.reply_row("a1", marks["beforereply"]),
                    self.user_row("n1", self.NOT_TYPED["built-in command output"], marks["output"]),
                    self.typed_row("t2", marks["after"]),
                    self.reply_row("a2", marks["afterreply"]),
                ]
                messages = self.slice_through(hook, rows)
                self.assertEqual(
                    [m["uuid"] for m in messages],
                    ["t2", "a2"],
                    "the slice did not start after the cursor's row",
                )
                for name in ("before", "beforereply", "output"):
                    self.assert_absent(marks[name])

    SLICE_LIMIT = 524288

    def test_a_cursor_on_the_exit_output_does_not_resend_a_session_too_large_to_post(self):
        """Drives `ingest.sh` on a resumed session whose cursor is the `/exit` output row.

        The fake refuses a slice over SLICE_LIMIT bytes, as the server does, and
        the first message alone is over it, so a resend from the top is refused.
        """

        self.announced_default()
        sizes = []

        def ingest(arguments: dict) -> dict:
            if "slice" not in arguments:
                return fakes.tool_result("cursor", {"cursor": "o1"})
            sizes.append(len(json.dumps(arguments["slice"]).encode("utf-8")))
            if sizes[-1] > self.SLICE_LIMIT:
                return fakes.refusal(
                    "slice_too_large", f"The slice is over {self.SLICE_LIMIT} bytes."
                )
            return fakes.tool_result("Accepted.", ACCEPTED)

        self.mount.script["ingest"] = ingest
        early, later = self.planted("early"), self.planted("later")
        rows = [
            self.typed_row("u1", early),
            self.reply_row("a1", "x" * (self.SLICE_LIMIT + 1)),
            self.user_row(
                "c1",
                {
                    "content": "<command-name>/exit</command-name>\n"
                    "<command-message>exit</command-message>\n"
                    "<command-args></command-args>"
                },
                "",
            ),
            self.user_row(
                "o1", {"content": "<local-command-stdout>Bye!</local-command-stdout>"}, ""
            ),
            self.typed_row("u2", later),
            self.reply_row("a2", later),
        ]
        messages = self.slice_through("ingest", rows)
        self.assertEqual(
            [m["uuid"] for m in messages],
            ["u2", "a2"],
            "the resumed session resent rows from before its cursor",
        )
        self.assertTrue(
            all(size <= self.SLICE_LIMIT for size in sizes),
            "a slice over the server's limit was posted",
        )
        self.assert_absent(early)

    # IDE elements an IDE row's string content opens with. `{leak}` stands in
    # for selected code that holds a literal closing tag.

    IDE_LEADS = {
        "an opened-file element": (
            "<ide_opened_file>The user opened /Users/someone/{ide}.py</ide_opened_file>",
        ),
        "a selection element": ("<ide_selection>Selected lines: {ide}</ide_selection>",),
        "several leading elements": (
            "<ide_opened_file>The user opened /Users/someone/{ide}.py</ide_opened_file>",
            "\n<ide_selection>Selected lines: {ide}</ide_selection>\n",
        ),
        "a selection holding a literal closing tag": (
            "<ide_selection>Selected lines: {ide}</ide_selection>{leak}</ide_selection>",
        ),
    }

    def test_a_string_row_holding_ide_elements_is_not_uploaded_typed_text_and_all(self):
        """Drives `ingest.sh` over string content that holds IDE elements before or after
        what was typed."""

        self.announced_default()
        kept = {"a typed message": self.planted("typed"), "a reply": self.planted("reply")}
        dropped = {}
        rows = [self.typed_row("t1", kept["a typed message"])]
        for n, (kind, leads) in enumerate(self.IDE_LEADS.items()):
            ide, leak = self.planted(f"ide{n}"), self.planted(f"leak{n}")
            typed = self.planted(f"typedafter{n}")
            dropped[f"{kind}'s IDE text"] = ide
            dropped[f"the text typed after {kind}"] = typed
            if any("{leak}" in lead for lead in leads):
                dropped[f"the text past {kind}'s first closing tag"] = leak
            content = "".join(lead.format(ide=ide, leak=leak) for lead in leads)
            content += f"Fix this {typed}"
            rows.append(
                self.user_row(
                    f"i{n}",
                    {
                        "origin": {"kind": "human"},
                        "promptSource": "typed",
                        "content": content.replace("{", "{{").replace("}", "}}"),
                    },
                    "",
                )
            )
        typed, ide = self.planted("typedbefore"), self.planted("idetrailing")
        dropped["the text typed before a selection element"] = typed
        dropped["a selection element after typed text"] = ide
        rows.append(
            self.user_row(
                "j1",
                {
                    "origin": {"kind": "human"},
                    "promptSource": "typed",
                    "content": f"Fix this {typed} <ide_selection>Selected "
                    f"lines: {ide}</ide_selection>",
                },
                "",
            )
        )
        rows.append(self.reply_row("a1", kept["a reply"]))
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_a_list_row_is_judged_after_its_ide_and_blank_blocks_are_removed(self):
        """Drives `ingest.sh` over list content whose IDE or blank block precedes the row's
        other text, and over a typed block that holds an IDE element.

        The interrupt notice's text is fixed, so that row's uuid is its mark.
        """

        self.announced_default()
        kept = {
            "a reply": self.planted("reply"),
            "the text typed after an IDE block": self.planted("typedafter"),
            "a typed block beside one holding an IDE element": self.planted("typedbeside"),
        }
        dropped = {
            "an interrupt notice after an IDE block": self.planted("interrupt"),
            "the IDE block before an interrupt notice": self.planted("ideinterrupt"),
            "a shell output after an IDE block": self.planted("shell"),
            "the IDE block before a shell output": self.planted("ideshell"),
            "the IDE block before typed text": self.planted("idetyped"),
            "a shell output after a blank block": self.planted("blankshell"),
            "the typed text in a block holding an IDE element": self.planted("typedide"),
            "an IDE element after typed text in a block": self.planted("idetrailing"),
        }
        ide = self.ATTACHED_BLOCKS["an IDE selection block"]
        opened = self.ATTACHED_BLOCKS["an IDE opened-file block"]
        shell = self.NOT_TYPED["a shell output"]["content"]

        def row(uuid: str, *texts: str) -> dict:
            return {
                **self.user_row(
                    uuid, {"origin": {"kind": "human"}, "promptSource": "typed", "content": ""}, ""
                ),
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": text} for text in texts],
                },
            }

        rows = [
            row(
                dropped["an interrupt notice after an IDE block"],
                opened.format(mark=dropped["the IDE block before an interrupt notice"]),
                self.INTERRUPTS[0],
            ),
            row(
                "b1",
                ide.format(mark=dropped["the IDE block before a shell output"]),
                shell.format(mark=dropped["a shell output after an IDE block"]),
            ),
            row(
                "k1",
                ide.format(mark=dropped["the IDE block before typed text"]),
                f"Fix this {kept['the text typed after an IDE block']}",
            ),
            row("w1", " \n\t ", shell.format(mark=dropped["a shell output after a blank block"])),
            row(
                "k2",
                f"Fix this {dropped['the typed text in a block holding an IDE element']} "
                + ide.format(mark=dropped["an IDE element after typed text in a block"]),
                f"Also {kept['a typed block beside one holding an IDE element']}",
            ),
            self.reply_row("a1", kept["a reply"]),
        ]
        self.assert_split(self.slice_through("ingest", rows), kept, dropped)

    def test_the_memory_upload_is_labelled_with_a_hash(self):
        """Drives `memory.sh` under an announced default, then reads the label and every byte."""

        self.announced_default()
        self.fire("memory", event="SessionEnd")
        posted = [
            c["arguments"]
            for c in self.tool_calls()
            if c["name"] == "ingest" and "slice" in c["arguments"]
        ]
        self.assertEqual(
            len(posted), 1, "no memory slice: waits for the hooks' locate step (Task 8)"
        )
        self.assertRegex(posted[0]["session_ref"], r"^claude-code-memory:[0-9a-f]{32}$")
        for sent in self.mount.wire():
            for part in (PROJECT_MARK, str(self.project), str(self.store), "-Users-someone"):
                self.assertNotIn(part.encode(), sent.blob(), f"{part} left the machine")


class CaptureMintTests(ProofTestCase):
    """The capture mint of plan Task 15.183, under a file with the unscoped token alone held."""

    def file_bound(self) -> None:
        self.sign_in()
        self.serve(None)
        self.mount.script[MINT] = capture_minted()
        self.bind()

    def test_the_mint_request_carries_the_repository_name_and_nothing_else(self):
        """P-23, narrowed to P-26. Drives a whole session, then reads the bytes of each mint. No read ahead of it."""

        self.file_bound()
        self.session()
        minted = mints(self.mount)
        self.assertTrue(minted, "no capture mint was sent: waits for Task 15.183")
        for request in minted:
            self.assertEqual(request["body"], {"repo": REPO})
            self.assertEqual(json.loads(request["raw"]), {"repo": REPO})
        first = self.mount.requests.index(minted[0])
        lookups = [
            r
            for r in self.mount.requests[:first]
            if (r["body"] or {}).get("method") == "tools/call"
            and r["body"]["params"]["name"] == "list_repos"
        ]
        self.assertEqual(lookups, [], "a `list_repos` read came before the capture mint (D147)")
        for request in minted:
            blob = b"\n".join(
                [
                    request["target"].encode(),
                    *(value.encode() for value in request["header_values"]),
                    request["raw"],
                ]
            )
            for mark in MARKS:
                for form in self.forms(mark):
                    self.assertNotIn(form, blob, f"{mark} rode on {request['path']}")
            self.assertNotIn(str(self.project).encode(), blob)

    def test_no_hook_or_cli_path_provisions_or_binds_after_a_capture_mint(self):
        """P-24, a guard. Drives a whole session and two hand runs, then reads every path sent."""

        self.file_bound()
        self.session()
        self.fire("ingest", event="SessionEnd")
        self.fire("sweep")
        branch = [r["path"] for r in self.mount.requests if r["path"].endswith(BRANCH_PATHS)]
        self.assertEqual(branch, [])

    def test_a_whole_cowork_task_sends_no_mint_request(self):
        """P-25, a guard. Drives five hooks under Cowork, with a copy whose lookup finds the file."""

        self.file_bound()
        self.plugin_root = self.plugin_that_finds_the_binding_anywhere()
        self.transcript.write_text(
            "".join(json.dumps(row) + "\n" for row in answered(REPO)), encoding="utf-8"
        )
        injected = self.record_path("injected.json")
        injected.parent.mkdir(parents=True, exist_ok=True)
        injected.write_text(
            json.dumps({"repo": REPO, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )
        env = {"CLAUDE_PROJECT_DIR": COWORK_PROJECT_DIR}
        said = []
        for hook, event in (
            ("session-start", "SessionStart"),
            ("sweep", "SessionStart"),
            ("prompt", "UserPromptSubmit"),
            ("ingest", "PreCompact"),
            ("memory", "PreCompact"),
            ("ingest", "SessionEnd"),
            ("memory", "SessionEnd"),
        ):
            said.append(self.fire(hook, event=event, **env).stderr)
        self.assertIn(
            f"No token for `{REPO}`",
            "".join(said),
            "the Cowork capture never reached the token step",
        )
        self.assertEqual(mints(self.mount), [])


class UnansweredStartTests(ProofTestCase):
    """A session whose start left no token for its default sends no request from any capture path."""

    def plant_level(self) -> None:
        """The level a session-start recall records, so the capture gate is open."""

        injected = self.record_path("injected.json")
        injected.parent.mkdir(parents=True, exist_ok=True)
        injected.write_text(
            json.dumps({"repo": REPO, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def test_a_session_whose_start_was_unanswered_with_no_token_held_sends_no_request_at_all(self):
        """G-s. Drives the capture hooks and a `remember`, each with `--repo` for the default.

        The record says `unanswered`, and the keychain holds the sign-in token
        alone. Not one request reaches the mount, whichever path runs.
        """

        self.sign_in()
        self.announce()
        self.serve(ORG_DEFAULT)
        self.plant_record(provision="unanswered")
        self.plant_level()
        before = len(self.mount.requests)
        for name, event in (
            ("ingest", "PreCompact"),
            ("ingest", "SessionEnd"),
            ("memory", "PreCompact"),
            ("memory", "SessionEnd"),
            ("sweep", "SessionStart"),
        ):
            with self.subTest(hook=name, event=event):
                self.fire(name, event=event)
                self.assertEqual(
                    len(self.mount.requests),
                    before,
                    f"the {name} hook sent a request: {self.mount.requests[before:]}",
                )
        with self.subTest(command="remember"):
            done = subprocess.run(
                [
                    sys.executable,
                    str(self.plugin_root / "scripts" / "semanticly"),
                    "remember",
                    "--repo",
                    REPO,
                    f"A fact about {PROMPT_MARK}.",
                ],
                env=self.hook_env(),
                cwd=str(self.project),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(done.returncode, 0, done.stderr)
            self.assertEqual(
                len(self.mount.requests),
                before,
                f"remember sent a request: {self.mount.requests[before:]}",
            )


class NoUsableTokenTests(ProofTestCase):
    """G-y. A session whose start run held no usable token uploads nothing, whatever the keychain holds later."""

    plant_level = UnansweredStartTests.plant_level

    def test_a_token_stored_later_uploads_nothing_of_a_session_whose_start_held_none(self):
        """Drives the capture hooks, the memory hook and the sweep with `token_held` false.

        The keychain holds the repository's token now, as it does after a
        `login` in the middle of the session. Not one request reaches the mount.
        """

        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT)
        self.plant_record(provision="unanswered", token_held=False)
        self.plant_level()
        for name, event in (
            ("sweep", "SessionStart"),
            ("ingest", "PreCompact"),
            ("ingest", "SessionEnd"),
            ("memory", "PreCompact"),
            ("memory", "SessionEnd"),
        ):
            with self.subTest(hook=name, event=event):
                self.fire(name, event=event)
                self.assertEqual(
                    self.mount.requests, [], f"the {name} hook sent: {self.mount.requests}"
                )


if __name__ == "__main__":
    unittest.main()

"""Tests for `hooks/prompt-recall.sh`, the plugin's `UserPromptSubmit` hook.

Every test runs the real hook as a subprocess against the real bundled CLI,
which speaks Streamable HTTP to `fakes.FakeMount`. The session-start harness
supplies the environment, with the fake keychain's directory first on `PATH`,
so the CLI reads its token through its own keychain road and never reaches the
real one. The wire bytes the mount serves are the setup, and the hook's stdout,
stderr and the mount's recorded calls are what is asserted.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest

from test_ingest_hook import (
    OTHER_REPO,
    announce_under,
    answered,
    recall_call,
    recall_result,
    record,
)
from test_session_start import (
    SESSION_START,
    COWORK_PROJECT_DIR,
    PLUGIN,
    REPO,
    SESSION,
    SessionStartTestCase,
    closed_port_origin,
    fakes,
)

from strings import INJECTED_ONLY, INJECTED_UNCLOSED, ROW_15, ROW_17, ROW_20, logged  # noqa: E402

PROMPT_RECALL = PLUGIN / "hooks" / "prompt-recall.sh"

sys.path.insert(0, str(PLUGIN / "hooks"))
import prompt_inputs  # noqa: E402

PROMPT = "How do refunds work?"
MAX_QUERY_CHARS = 2000


def turn_line(sha: str, body: str, layer: str = "semantic") -> dict:
    """One `/context` line from a per-turn layer."""

    return {
        "n": 1,
        "layer": layer,
        "label": layer,
        "display_id": "F-1",
        "sha": sha,
        "body": body,
        "repo": REPO,
    }


def turn(lines: list[dict]) -> dict:
    """A per-turn `/context` body, which `recall` relays as its structured content."""

    return {
        "lines": lines,
        "level": "write",
        "text": "\n".join(f"[{row['label']}] {row['body']}" for row in lines),
    }


def refusal(code: str) -> dict:
    """A tool's `isError` result carrying a `/v1` envelope."""

    envelope = {"error": {"code": code, "message": f"The server refused with {code}."}}
    return fakes.tool_result(f"{code}: refused", envelope, is_error=True)


class PromptRecallTestCase(SessionStartTestCase):
    """The session-start harness, aimed at the per-prompt hook and its payload."""

    def setUp(self):
        super().setUp()
        self.prompt = PROMPT
        self.transcript = self.home / "t.jsonl"
        self.transcript.write_text("", encoding="utf-8")

    def ready(self) -> None:
        """A bound project, a stored token and an answer holding one new line."""

        self.bind()
        self.store_token()
        self.answer(turn([turn_line("a1", "Refunds run 30 days.")]))

    def payload(self) -> str:
        return json.dumps(
            {
                "session_id": SESSION,
                "transcript_path": str(self.transcript),
                "cwd": str(self.project),
                "hook_event_name": "UserPromptSubmit",
                "prompt": self.prompt,
            }
        )

    def write_config(self, body: object) -> None:
        home = self.home / "semanticly"
        home.mkdir(exist_ok=True)
        (home / "config.json").write_text(json.dumps(body), encoding="utf-8")

    def recall(self, script=PROMPT_RECALL, **env) -> subprocess.CompletedProcess:
        return self.run_hook(script, **env)

    def context_text(self, result: subprocess.CompletedProcess) -> str:
        inner = self.output(result)["hookSpecificOutput"]
        self.assertEqual(inner["hookEventName"], "UserPromptSubmit")
        return inner["additionalContext"]

    def recall_arguments(self) -> list[dict]:
        return [call["arguments"] for call in self.tool_calls() if call["name"] == "recall"]

    def checkpoints(self):
        return self.home / "semanticly" / "checkpoints"


class OnByDefault(PromptRecallTestCase):
    """Production path: the hook's `prompt_recall` read through the CLI's config rule."""

    def test_recall_runs_with_no_flag_set(self):
        self.ready()
        result = self.recall()
        header, text = self.context_text(result).split("\n\n", 1)
        self.assertIn(f"`{REPO}`", header)
        self.assertEqual(text, "[semantic] Refunds run 30 days.")
        self.assertEqual(len(self.recall_arguments()), 1)
        self.assertEqual(result.stderr, "")

    def test_literal_false_turns_it_off_and_a_typo_leaves_it_on_and_says_so(self):
        """Drives the opt-out guard. The project is bound and the token stored,
        so only the guard can stop the call."""

        self.ready()
        self.write_config({"prompt_recall": False})
        result = self.recall()
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(self.mount.requests, [])
        self.assertFalse(self.checkpoints().exists())

        self.write_config({"prompt_recall": "false"})
        result = self.recall()
        self.assertIn("Refunds run 30 days.", self.context_text(result))
        self.assertIn("semanticly[prompt-recall]: `prompt_recall`", result.stderr)
        self.assertIn("stays on", result.stderr)

    def test_a_malformed_config_file_writes_one_line_and_injects_nothing(self):
        """The CLI's refusal of the file is the one line, and the hook adds none."""

        self.ready()
        home = self.home / "semanticly"
        home.mkdir(exist_ok=True)
        (home / "config.json").write_text("{not json", encoding="utf-8")
        result = self.recall()
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertIn("is not valid JSON", result.stderr)
        self.assertNotIn(
            "stays on", result.stderr, "the CLI refuses the file, so recall does not stay on"
        )


class Request(PromptRecallTestCase):
    """Production path: the hook's argv to the CLI, read off the mount's recording."""

    def test_the_request_sends_standing_false_and_budget_600(self):
        self.ready()
        self.recall()
        self.assertEqual(
            self.recall_arguments(),
            [
                {
                    "repo": REPO,
                    "standing": False,
                    "query": PROMPT,
                    "token_budget": 600,
                    "session_ref": SESSION,
                }
            ],
        )

    def test_the_query_is_cut_at_2000_code_points(self):
        """Review Focus 4. The 2000th code point is astral, and it arrives whole."""

        self.ready()
        head = "a" * (MAX_QUERY_CHARS - 1) + "\U0001f600"
        self.prompt = head + "b" * 50
        result = self.recall()
        self.assertEqual(self.recall_arguments()[0]["query"], head)
        self.assertEqual(result.stderr.count("\n"), 1, result.stderr)
        self.assertIn("semanticly[prompt-recall]:", result.stderr)
        self.assertIn(f"first {MAX_QUERY_CHARS}", result.stderr)

    def test_a_prompt_opening_with_a_dash_is_a_query(self):
        self.ready()
        self.prompt = "--standing --repo acme/other what changed?"
        self.recall()
        arguments = self.recall_arguments()[0]
        self.assertEqual(
            (arguments["query"], arguments["repo"], arguments["standing"]),
            (self.prompt, REPO, False),
        )

    def test_a_second_turn_excludes_what_the_first_turn_injected(self):
        """Drives `recall --session`'s record and read through two hook runs."""

        self.ready()
        self.recall()
        self.recall()
        self.assertEqual(self.recall_arguments()[1]["exclude_facts"], ["a1"])

    def test_a_signed_out_unbound_project_calls_nothing(self):
        """A session start runs first and leaves a `none` record. The line is row 15, and the mount sees nothing."""

        self.store_token()
        self.run_hook(SESSION_START)
        result = self.recall()
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "semanticly[prompt-recall]: " + ROW_15 + "\n")
        self.assertEqual(self.mount.requests, [])


def block(name: str, body: str) -> str:
    return f"<{name}>{body}</{name}>"


def measured_block() -> str:
    """One `<system-reminder>` block of 136 characters, as the owner measured."""

    inner = 136 - len("<system-reminder></system-reminder>")
    return block("system-reminder", "r" * inner)


class InjectedContext(PromptRecallTestCase):
    """Task 21, §6.9: leading blocks the app put in the prompt are stripped before the query."""

    def query(self) -> str:
        [arguments] = self.recall_arguments()
        return arguments["query"]

    def test_the_prompt_hook_strips_leading_blocks_and_their_whitespace_before_the_cut(self):
        """H-163."""

        cases = {
            "four reminders and an open file": (
                "\n".join(
                    [
                        block("system-reminder", "one"),
                        "",
                        block("system-reminder", "two"),
                        block("system-reminder", "three"),
                        "\n",
                        block("system-reminder", "four"),
                        block("ide_opened_file", "The user opened app.py"),
                    ]
                )
                + "\n\n  How do  refunds\n\twork?",
                "How do  refunds\n\twork?",
            ),
            "a nested block of one name": (
                block("x", "a " + block("x", "b") + " c") + " the person's text",
                "the person's text",
            ),
            "no leading block": (PROMPT, PROMPT),
        }
        for name, (prompt, expected) in cases.items():
            with self.subTest(case=name):
                self.mount.requests.clear()
                self.ready()
                self.prompt = prompt
                result = self.recall()
                self.assertEqual(self.query(), expected, result.stderr)
        with self.subTest(case="the measured prompt, cut after the strip"):
            self.mount.requests.clear()
            text = "q" * 100 + " <system-reminder> " + "t" * (4022 - 119)
            self.assertEqual(len(measured_block()) + len(text), 4158)
            self.prompt = measured_block() + text
            result = self.recall()
            self.assertEqual(self.query(), text[:MAX_QUERY_CHARS])
            self.assertIn(f"first {MAX_QUERY_CHARS}", result.stderr)

    def test_a_tag_the_person_quotes_is_never_removed(self):
        """H-164."""

        quoted = (
            'Why does "<system-reminder>" show up? Here is one: '
            + block("system-reminder", "x")
            + " end."
        )
        cases = {
            "the measured case": (measured_block() + "\n" + quoted, quoted),
            "a block after the first word": (
                "fix " + block("system-reminder", "x") + " this",
                "fix " + block("system-reminder", "x") + " this",
            ),
            "a capital tag": ("<Button>Save</Button> is broken", "<Button>Save</Button> is broken"),
            "a tag with an attribute": ('<div class="x">a</div> why', '<div class="x">a</div> why'),
        }
        for name, (prompt, expected) in cases.items():
            with self.subTest(case=name):
                self.mount.requests.clear()
                self.ready()
                self.prompt = prompt
                self.recall()
                self.assertEqual(self.query(), expected)

    def test_a_prompt_of_blocks_alone_or_with_an_unclosed_block_sends_no_query(self):
        """H-165."""

        cases = {
            "blocks alone": (
                block("system-reminder", "a") + "\n\n" + block("ide_selection", "b"),
                INJECTED_ONLY,
            ),
            "an unclosed first block": (
                "<system-reminder>secret words never closed and a question?",
                INJECTED_UNCLOSED,
            ),
            "an unclosed second block": (
                block("system-reminder", "a") + "<ide_selection>secret words and a question?",
                INJECTED_UNCLOSED,
            ),
        }
        for name, (prompt, line) in cases.items():
            with self.subTest(case=name):
                self.mount.requests.clear()
                self.ready()
                self.prompt = prompt
                result = self.recall()
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, f"semanticly[prompt-recall]: {line}\n")
                self.assertEqual(self.recall_arguments(), [])
                self.assertNotIn("secret", result.stderr)


class Cowork(PromptRecallTestCase):
    """The Cowork arm. Each test runs a plugin copy whose `.semanticly` lookup succeeds.

    Under `/private/var/empty` no file can be bound, so the lookup alone would
    call nothing. The copy finds a binding, which leaves the hook's Cowork arm
    as the only thing that picks the repository.
    """

    def setUp(self):
        super().setUp()
        self.plugin_root = self.plugin_that_finds_the_binding_anywhere()

    def recall_cowork(self) -> subprocess.CompletedProcess:
        return self.recall(
            self.plugin_root / "hooks" / "prompt-recall.sh", CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR
        )

    def write_transcript(self, *records: dict) -> None:
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    def test_cowork_recalls_nothing_before_a_successful_recall(self):
        """H-31. A call with no result yet names nothing, and the log line is row 20."""

        self.ready()
        self.write_transcript(record("c1", "user", "hello"), recall_call(REPO))
        result = self.recall_cowork()
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(result.stderr, logged(ROW_20, "prompt"))

    def test_cowork_recalls_from_the_repository_its_first_result_names(self):
        """H-32. The call leaves `repo` out, so only the result's line names the repository."""

        self.bind(OTHER_REPO)
        self.store_token(REPO)
        announce_under(self, "write")
        self.answer(turn([turn_line("a1", "Refunds run 30 days.")]))
        self.write_transcript(
            record("c1", "user", "refunds?"), *answered(None, "org_default", line_repo=REPO)
        )
        result = self.recall_cowork()
        self.assertNotEqual(result.stdout, "", f"nothing was recalled: {result.stderr!r}")
        self.assertIn("Refunds run 30 days.", self.context_text(result))
        self.assertEqual([a["repo"] for a in self.recall_arguments()], [REPO])
        names = {
            r["body"]["params"]["clientInfo"]["name"]
            for r in self.mount.requests
            if r["method"] == "POST" and r["body"].get("method") == "initialize"
        }
        self.assertEqual(names, {"cowork"})

    def test_cowork_sends_the_prompt_under_the_four_bases_and_never_under_only_repo(self):
        """H-38. Each of the four bases recalls, `only_repo` sends nothing, and so does no line."""

        self.bind(OTHER_REPO)
        self.store_token(REPO)
        announce_under(self, "write")
        for basis in ("named", "chosen", "member_default", "org_default"):
            with self.subTest(basis=basis):
                self.mount.requests.clear()
                self.answer(turn([turn_line("a1", "Refunds run 30 days.")]))
                self.write_transcript(
                    record("c1", "user", "refunds?"), *answered(None, basis, line_repo=REPO)
                )
                result = self.recall_cowork()
                self.assertNotEqual(result.stdout, "", f"nothing was recalled: {result.stderr!r}")
                self.assertIn("Refunds run 30 days.", self.context_text(result))
                self.assertEqual([a["repo"] for a in self.recall_arguments()], [REPO])
        with self.subTest(basis="named, by the call's argument on a server with no line"):
            self.mount.requests.clear()
            self.write_transcript(
                record("c1", "user", "refunds?"), recall_call(REPO), recall_result("No facts yet.")
            )
            result = self.recall_cowork()
            self.assertNotEqual(result.stdout, "", f"nothing was recalled: {result.stderr!r}")
            self.assertIn("Refunds run 30 days.", self.context_text(result))
            self.assertEqual([a["repo"] for a in self.recall_arguments()], [REPO])
        with self.subTest(basis="only_repo"):
            self.mount.requests.clear()
            self.write_transcript(record("c1", "user", "refunds?"), *answered(REPO, "only_repo"))
            result = self.recall_cowork()
            self.assertEqual(result.stdout, "")
            self.assertEqual(self.mount.requests, [])
            self.assertEqual(len(result.stderr.splitlines()), 1)
            self.assertIn("the server's inference and nobody set it", result.stderr)

    def test_cowork_under_a_default_waits_for_an_announced_entry(self):
        """H-38's default subtest. No entry sends nothing and logs row 17. A read entry lets the prompt go."""

        self.bind(OTHER_REPO)
        self.store_token(REPO)
        for basis in ("member_default", "org_default"):
            for entry, sends in ((None, False), ("read", True), ("write", True)):
                with self.subTest(basis=basis, entry=entry):
                    self.mount.requests.clear()
                    self.answer(turn([turn_line("a1", "Refunds run 30 days.")]))
                    announce_under(self, entry)
                    self.write_transcript(
                        record("c1", "user", "refunds?"), *answered(None, basis, line_repo=REPO)
                    )
                    result = self.recall_cowork()
                    if sends:
                        self.assertNotEqual(
                            result.stdout, "", f"nothing was recalled: {result.stderr!r}"
                        )
                        self.assertIn("Refunds run 30 days.", self.context_text(result))
                    else:
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(self.mount.requests, [])
                        self.assertEqual(result.stderr, logged(ROW_17, "prompt"))


class Failures(PromptRecallTestCase):
    """Each failure injects nothing, writes one stderr line naming its code, and exits 0.

    `run_hook` asserts the exit status and the one-line ceiling on every case.
    """

    def assert_one_line(self, result: subprocess.CompletedProcess, needle: str) -> None:
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertIn("semanticly[prompt-recall]:", result.stderr)
        self.assertIn(needle, result.stderr)

    def test_each_failure_injects_nothing_and_names_its_code(self):
        self.bind()
        self.store_token()
        answers = {
            "invalid_token": {
                "initialize": fakes.http_answer(
                    401, {"error": {"code": "invalid_token", "message": "The token was revoked."}}
                )
            },
            "rate_limited": {
                "initialize": fakes.http_answer(
                    429, {"error": {"code": "rate_limited", "message": "Slow down."}}
                )
            },
            "no_branch": {"recall": refusal("no_branch")},
            "utterance_too_long": {"recall": refusal("utterance_too_long")},
            "embedding_failed": {"recall": refusal("embedding_failed")},
            "embedding_busy": {"recall": refusal("embedding_busy")},
            "branch_pending": {"recall": refusal("branch_pending")},
            "repo_unresolved": {"recall": refusal("repo_unresolved")},
            "repo_unconfirmed": {"recall": refusal("repo_unconfirmed")},
            "no_such_repo": {"recall": refusal("no_such_repo")},
            "insufficient_level": {"recall": refusal("insufficient_level")},
            "picker_only": {"recall": refusal("picker_only")},
        }
        for code, script in answers.items():
            with self.subTest(code=code):
                self.mount.script = {"recall": fakes.tool_result("", turn([])), **script}
                self.assert_one_line(self.recall(), code)
        self.assertFalse(self.checkpoints().exists())

    def test_a_recall_refused_missing_scope_is_replaced_and_logs_the_arms_one_line(self):
        """The hook's log line after `missing_scope`, which is in EXPIRED_TOKEN_CODES (Task 7).

        The file road's arm replaces the token. The hook exits 0 (`run_hook` asserts it) and
        logs the one line of `ac-cli-token-replaced`.
        """

        self.bind()
        self.store_token()
        self.sign_in()
        self.mount.script["POST /mcp/cli-token"] = fakes.http_answer(
            201,
            {
                "token": "slt_repo_minted_0123",
                "token_id": "t1",
                "repo": REPO,
                "scopes": ["read", "write"],
                "level": "write",
                "expires_at": "2027-02-05T12:00:00Z",
                "console_url": "http://console.test",
                "username": "dana",
            },
        )
        self.mount.script["recall"] = [
            refusal("missing_scope"),
            fakes.tool_result("", turn([turn_line("a1", "Refunds run 30 days.")])),
        ]
        result = self.recall()
        self.assertEqual(
            result.stderr.splitlines(),
            [
                "semanticly[prompt-recall]: Semantic.ly refused the token for `acme/support`, "
                "so one new token was requested and stored in its place."
            ],
        )

    def test_a_recall_refused_missing_scope_injects_nothing_and_sends_the_query_once(self):
        """The new token is for the next prompt. This prompt's recall is not resent."""

        self.bind()
        self.store_token()
        self.sign_in()
        self.mount.script["POST /mcp/cli-token"] = fakes.http_answer(
            201,
            {
                "token": "slt_repo_minted_0123",
                "token_id": "t1",
                "repo": REPO,
                "scopes": ["read", "write"],
                "level": "write",
                "expires_at": "2027-02-05T12:00:00Z",
                "console_url": "http://console.test",
                "username": "dana",
            },
        )
        self.mount.script["recall"] = [
            refusal("missing_scope"),
            fakes.tool_result("", turn([turn_line("a1", "Refunds run 30 days.")])),
        ]
        result = self.recall()
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(self.recall_arguments()), 1)

    def test_a_revoked_token_says_to_run_login(self):
        """Review Focus 2."""

        self.bind()
        self.store_token()
        self.mount.script["initialize"] = fakes.http_answer(
            401, {"error": {"code": "invalid_token", "message": "The token was revoked."}}
        )
        self.assert_one_line(self.recall(), "semanticly login")

    def test_an_unreachable_api_injects_nothing_and_says_so(self):
        self.bind()
        self.origin = closed_port_origin()
        self.store_token()
        self.assert_one_line(self.recall(), "Could not reach")

    def test_a_payload_with_no_prompt_calls_nothing(self):
        self.ready()
        self.prompt = "   "
        self.assert_one_line(self.recall(), "prompt")
        self.assertEqual(self.mount.requests, [])

    def test_a_block_with_no_term_or_semantic_line_injects_nothing(self):
        self.ready()
        self.answer(
            turn(
                [
                    turn_line("e1", "An expansion.", layer="expansion"),
                    turn_line("c1", "A contradiction.", layer="contradiction"),
                ]
            )
        )
        result = self.recall()
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(len(self.recall_arguments()), 1)

    def test_a_cut_prompt_whose_recall_fails_writes_one_line(self):
        """The cut note waits for the outcome and shares its line."""

        self.bind()
        self.store_token()
        self.mount.script["initialize"] = fakes.http_answer(
            401, {"error": {"code": "invalid_token", "message": "The token was revoked."}}
        )
        self.prompt = "a" * (MAX_QUERY_CHARS + 10)
        result = self.recall()
        self.assert_one_line(result, f"first {MAX_QUERY_CHARS}")
        self.assertIn("invalid_token", result.stderr)

    def test_a_broken_input_reader_writes_one_line(self):
        """A crash inside `prompt_inputs.py` reaches the log as one named line."""

        copied = self.home / "plugin"
        shutil.copytree(PLUGIN, copied, ignore=shutil.ignore_patterns("__pycache__"))
        (copied / "hooks" / "session_repo.py").write_text(
            'raise RuntimeError("broken reader")\n', encoding="utf-8"
        )
        self.plugin_root = copied
        self.ready()
        result = self.recall(copied / "hooks" / "prompt-recall.sh")
        self.assert_one_line(result, "input reader failed: RuntimeError: broken reader")
        self.assertEqual(self.mount.requests, [])


class PromptInputs(unittest.TestCase):
    """`prompt_inputs.py`'s pure parts, called directly."""

    def test_strip_injected_is_one_pass_over_many_open_brackets(self):
        """§6.9's checklist: a long prompt with many `<` does not slow the scan."""

        import time

        nested = 100_000
        cases = {
            "many open brackets": ("<a>" + "<" * 200_000 + "</a> text", "text"),
            "deep nesting of one name": ("<x>" * nested + "</x>" * nested + " text", "text"),
        }
        start = time.monotonic()
        for name, (prompt, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(prompt_inputs.strip_injected(prompt), expected)
        self.assertLess(time.monotonic() - start, 1.0)

    def test_the_cut_keeps_an_astral_code_point_at_index_1999_whole(self):
        head = "a" * (MAX_QUERY_CHARS - 1) + "\U0001f600"
        query, note = prompt_inputs.cut_query(head + "b")
        self.assertEqual(query, head)
        self.assertIn(f"first {MAX_QUERY_CHARS}", note)

    def test_a_prompt_at_the_ceiling_is_not_cut(self):
        prompt = "a" * MAX_QUERY_CHARS
        self.assertEqual(prompt_inputs.cut_query(prompt), (prompt, ""))

    def test_a_payload_with_no_session_or_prompt_stops(self):
        for raw in (
            "not json",
            "[]",
            json.dumps({"session_id": "s", "prompt": "  "}),
            json.dumps({"prompt": "p"}),
        ):
            with self.subTest(raw=raw), self.assertRaises(prompt_inputs.Stop):
                prompt_inputs.read_prompt(raw)
        self.assertEqual(
            prompt_inputs.read_prompt(
                json.dumps({"session_id": " s ", "prompt": " p ", "transcript_path": "/t"})
            ),
            ("s", "p", "/t"),
        )

    def test_the_shell_exit_codes_match_the_input_readers(self):
        """The hook's two numbers are copies of `prompt_inputs`' constants."""

        script = PROMPT_RECALL.read_text(encoding="utf-8")
        for name, value in (
            ("INPUTS_STOP", prompt_inputs.EXIT_STOP),
            ("INPUTS_OFF", prompt_inputs.EXIT_OFF),
        ):
            self.assertRegex(script, rf"(?m)^{name}={value}$")


if __name__ == "__main__":
    unittest.main()

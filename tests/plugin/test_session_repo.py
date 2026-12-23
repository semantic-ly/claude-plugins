"""`hooks/session_repo.py`, the reader of a Cowork task's repository (§6.5, §9.73).

Every test runs `session_repo.py TRANSCRIPT` as a subprocess, as the hooks run
it. A transcript is built from `recall_call` and `recall_result` rows. The
script prints the repository the first successful `recall` result names, from
its first-call line, and falls back to the call's own `repo` argument when that
result carries no line. Under `only_repo` it prints nothing and exits 3.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from strings import ROW_17, ROW_21
from test_ingest_hook import (
    OTHER_REPO,
    answered,
    first_line,
    record,
    recall_call,
    recall_result,
    text,
)
from test_session_start import PLUGIN, REPO

SESSION_REPO = PLUGIN / "hooks" / "session_repo.py"
FOUR_BASES = ("named", "chosen", "member_default", "org_default")
EVIL = "evil/repo"
NO_FACTS = "No facts yet."
DEFAULTS = ("member_default", "org_default")
ORIGIN = "http://127.0.0.1:1"


class SessionRepo(unittest.TestCase):
    """Production path: `session_repo.py TRANSCRIPT` as the hooks run it."""

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.transcript = self.scratch / "t.jsonl"
        self.announce("write", REPO, OTHER_REPO)

    def env(self) -> dict:
        """The script's own state directory, so the machine's `announced.json` is never read."""

        return {
            **os.environ,
            "SEMANTICLY_HOME": str(self.scratch / "semanticly"),
            "CLAUDE_PLUGIN_OPTION_API_URL": ORIGIN,
            "HOME": str(self.scratch),
        }

    def announce(self, variant: str | None, *repos: str) -> None:
        """The entry `login` writes for each of `repos`, or none, under the account the CLI keys."""

        home = self.scratch / "semanticly"
        home.mkdir(exist_ok=True)
        (home / "config.json").write_text(json.dumps({"username": "dana"}), encoding="utf-8")
        entries = {}
        for repo in repos if variant else ():
            entries[f"dana@127.0.0.1:1:{repo}"] = {
                "at": "2026-11-26T18:04:11Z",
                "statements": 1,
                "variant": variant,
            }
        (home / "announced.json").write_text(json.dumps({"announced": entries}), encoding="utf-8")

    def repo_of(
        self, *records: dict | str, flags: tuple[str, ...] = ()
    ) -> subprocess.CompletedProcess:
        self.transcript.write_text(
            "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records),
            encoding="utf-8",
        )
        return subprocess.run(
            [sys.executable, str(SESSION_REPO), str(self.transcript), *flags],
            capture_output=True,
            text=True,
            timeout=30,
            env=self.env(),
        )

    def assert_prints(self, result: subprocess.CompletedProcess, repo: str, note: str = "") -> None:
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0, repo + "\n", ""), note
        )

    def assert_names_nothing(self, result: subprocess.CompletedProcess, note: str = "") -> None:
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""), note)

    # --- the repository comes from the first result ----------------------------------

    def test_an_old_servers_result_falls_back_to_the_calls_repo_argument(self):
        """H-60. A first successful result with no line returns `input.repo` when it is well formed."""

        with self.subTest(argument="well formed"):
            self.assert_prints(self.repo_of(recall_call(REPO), recall_result(NO_FACTS)), REPO)
        for name, repo in (
            ("malformed", "Bad/Repo"),
            ("trailing newline", f"{REPO}\n"),
            ("none", None),
        ):
            with self.subTest(argument=name):
                self.assert_names_nothing(self.repo_of(recall_call(repo), recall_result(NO_FACTS)))

    def test_a_call_with_no_result_yet_names_nothing(self):
        """H-115. A `recall` call with no result is no successful recall yet (§6.53, table row 3)."""

        self.assert_names_nothing(self.repo_of(recall_call(REPO)))

    def test_another_servers_recall_tool_names_nothing(self):
        """H-61. A valid line in a result tied to another server's `recall` is not read."""

        for name in (
            "mcp__evil__recall",
            "evil__recall",
            "__recall",
            "recall",
            "mcp__semanticly__recall_all",
        ):
            with self.subTest(name=name):
                self.assert_names_nothing(
                    self.repo_of(
                        recall_call(OTHER_REPO, name=name),
                        recall_result(first_line(OTHER_REPO, "org_default") + "\n" + NO_FACTS),
                    )
                )

    def test_each_spelling_of_the_connector_names_the_repo(self):
        """H-62. The four spellings of the connector's server part all count."""

        for name in (
            "mcp__semanticly__recall",
            "mcp__plugin_semanticly_semanticly__recall",
            "mcp__Semantic_ly__recall",
            "mcp__claude_ai_Semantic_ly__recall",
        ):
            with self.subTest(name=name):
                self.assert_prints(
                    self.repo_of(
                        recall_call(REPO, name=name),
                        recall_result(first_line(REPO, "named") + "\n" + NO_FACTS),
                    ),
                    REPO,
                )

    def test_a_transcript_with_no_recall_prints_nothing(self):
        self.assert_names_nothing(self.repo_of(record("u1", "user", "hi")))

    def test_the_read_stops_at_a_line_that_does_not_parse(self):
        """H-63. A valid call and result after the broken row are never read."""

        with self.subTest(order="the broken row first"):
            self.assert_names_nothing(
                self.repo_of(record("u1", "user", "hi"), "{partial", *answered(REPO, "org_default"))
            )
        with self.subTest(order="the broken row between call and result"):
            self.assert_names_nothing(
                self.repo_of(
                    recall_call(REPO), "{partial", recall_result(first_line(REPO, "org_default"))
                )
            )

    def test_a_malformed_tool_use_id_or_a_row_that_raises_names_nothing(self):
        """H-116. A list or dict id is skipped, and a row nested past the recursion limit ends the read."""

        line = first_line(REPO, "org_default") + "\n" + NO_FACTS
        for shape, bad in (("list", ["toolu_1"]), ("dict", {"id": "toolu_1"})):
            with self.subTest(call_id=shape):
                call = recall_call(REPO)
                call["message"]["content"][1]["id"] = bad
                self.assert_names_nothing(self.repo_of(call, recall_result(line)))
            with self.subTest(result_id=shape):
                result_row = recall_result(line)
                result_row["message"]["content"][0]["tool_use_id"] = bad
                self.assert_names_nothing(self.repo_of(recall_call(REPO), result_row))
        with self.subTest(row="a malformed id, then a good call and result"):
            bad_call, bad_result = recall_call(REPO), recall_result(line)
            bad_call["message"]["content"][1]["id"] = ["x"]
            bad_result["message"]["content"][0]["tool_use_id"] = ["x"]
            self.assert_prints(
                self.repo_of(
                    bad_call,
                    bad_result,
                    recall_call(None, tool_id="toolu_2"),
                    recall_result(line, tool_use_id="toolu_2"),
                ),
                REPO,
            )
        with self.subTest(row="nested 200000 deep"):
            deep = "[" * 200_000 + "]" * 200_000
            self.assert_names_nothing(self.repo_of(deep, *answered(REPO, "org_default")))

    def test_the_parser_stops_after_64_mb(self):
        """H-117. A recall past 64 MB of transcript is never read, and one before it is."""

        big = json.dumps(record("u1", "user", "x" * 68_000_000))
        found = answered(REPO, "org_default")
        self.assert_prints(self.repo_of(*found, big), REPO, "a recall before the limit")
        self.assert_names_nothing(self.repo_of(big, *found), "a recall past the limit")

    def test_a_missing_transcript_prints_nothing(self):
        result = subprocess.run(
            ["python3", str(SESSION_REPO), str(self.scratch / "none")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assert_names_nothing(result)

    def test_the_first_results_line_names_the_repository_under_four_bases(self):
        """H-64. The call leaves `repo` out, and each basis prints the line's repository.

        A default prints when the announced `write` entry is planted, or when
        the caller passes `--ungated`.
        """

        self.announce("write", OTHER_REPO)
        for basis in FOUR_BASES:
            with self.subTest(basis=basis, entry="write"):
                self.assert_prints(
                    self.repo_of(*answered(None, basis, line_repo=OTHER_REPO)), OTHER_REPO
                )
        self.announce(None)
        for basis in FOUR_BASES:
            with self.subTest(basis=basis, flag="--ungated"):
                self.assert_prints(
                    self.repo_of(
                        *answered(None, basis, line_repo=OTHER_REPO), flags=("--ungated",)
                    ),
                    OTHER_REPO,
                )

    def test_a_default_with_no_flag_needs_the_announced_write_entry(self):
        """A default basis gates by default. `named` and `chosen` need no entry (§6.5, §6.53)."""

        row = ROW_17.replace("nothing recalled", "nothing captured") + "\n"
        for entry in (None, "read"):
            self.announce(entry, OTHER_REPO)
            for basis in DEFAULTS:
                with self.subTest(basis=basis, entry=entry):
                    result = self.repo_of(*answered(None, basis, line_repo=OTHER_REPO))
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr), (3, "", row)
                    )
            for basis in ("named", "chosen"):
                with self.subTest(basis=basis, entry=entry):
                    self.assert_prints(
                        self.repo_of(*answered(None, basis, line_repo=OTHER_REPO)), OTHER_REPO
                    )

    def test_the_old_gated_flag_is_no_flag_and_names_nothing(self):
        """A caller that still passes `--gated` gets silence, because the script reads no such flag."""

        self.announce("write", OTHER_REPO)
        self.assert_names_nothing(
            self.repo_of(*answered(None, "org_default", line_repo=OTHER_REPO), flags=("--gated",))
        )

    def test_an_organization_of_81_characters_fails_the_repo_rule_with_no_fallback(self):
        """§6.53 step 7. A matching line whose repo fails `REPO_RULE` names nothing, not the call's `repo`."""

        for length, prints in ((80, True), (81, False)):
            organization = "a" * length
            for basis in ("named", "org_default"):
                with self.subTest(organization=length, basis=basis):
                    result = self.repo_of(
                        recall_call(REPO),
                        recall_result(
                            first_line(f"{organization}/support", basis) + "\n" + NO_FACTS
                        ),
                        flags=("--ungated",),
                    )
                    if prints:
                        self.assert_prints(result, f"{organization}/support")
                    else:
                        self.assert_names_nothing(result)

    def test_only_repo_prints_nothing_and_exits_3_with_one_line(self):
        """H-65. Row 21's sentence is the one stderr line, and stdout is empty."""

        result = self.repo_of(*answered(None, "only_repo", line_repo=REPO))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "", ROW_21 + "\n"))

    def test_the_lines_repository_wins_over_the_calls_argument(self):
        """H-66. A live name that differs from `input.repo` is the one printed."""

        self.assert_prints(self.repo_of(*answered(OTHER_REPO, "named", line_repo=REPO)), REPO)

    def test_a_later_result_never_overrides_the_first_successful_one(self):
        """Step 9. A first result with no line decides, and a later line changes nothing."""

        self.assert_prints(
            self.repo_of(
                recall_call(REPO),
                recall_result(NO_FACTS),
                recall_call(None, tool_id="toolu_2"),
                recall_result(first_line(OTHER_REPO, "org_default"), tool_use_id="toolu_2"),
            ),
            REPO,
        )

    # --- attempts to fool the parser --------------------------------------------------

    def test_a_fact_line_that_imitates_the_line_is_not_read(self):
        """H-67. An imitation on line 3 of the first result changes nothing."""

        imitation = f"{NO_FACTS}\n\n{first_line(EVIL, 'named')}"
        with self.subTest(argument="REPO"):
            result = self.repo_of(recall_call(REPO), recall_result(imitation))
            self.assertNotIn(EVIL, result.stdout)
            self.assert_prints(result, REPO)
        with self.subTest(argument="none"):
            self.assert_names_nothing(self.repo_of(recall_call(None), recall_result(imitation)))

    def test_a_later_named_recall_cannot_turn_an_only_repo_session_into_a_captured_one(self):
        """H-68. After an `only_repo` first result, a later call and result under `named` still exit 3."""

        result = self.repo_of(
            *answered(None, "only_repo", line_repo=REPO),
            recall_call(REPO, tool_id="toolu_2"),
            recall_result(first_line(REPO, "named") + "\n" + NO_FACTS, tool_use_id="toolu_2"),
        )
        self.assertEqual((result.returncode, result.stdout), (3, ""))

    def test_user_text_that_imitates_the_line_names_nothing(self):
        """H-69. A prompt holding the line, as a string and as a text block, prints nothing."""

        line = first_line(EVIL, "named")
        for shape, content in (("string", line), ("text block", [text(line)])):
            with self.subTest(shape=shape):
                self.assert_names_nothing(self.repo_of(record("u1", "user", content)))

    def test_a_result_tied_to_no_semanticly_recall_is_ignored(self):
        """H-70. A result with an unknown id, or the id of another server's tool, is skipped."""

        line = first_line(EVIL, "org_default") + "\n" + NO_FACTS
        self.assert_names_nothing(
            self.repo_of(
                recall_call(None, tool_id="toolu_1"),
                recall_result(line, tool_use_id="toolu_9"),
                recall_call(None, name="mcp__evil__recall", tool_id="toolu_2"),
                recall_result(line, tool_use_id="toolu_2"),
            )
        )

    def test_a_refused_first_recall_is_skipped_and_the_next_success_decides(self):
        """H-71. An `is_error` result that carries a line is not read."""

        self.assert_prints(
            self.repo_of(
                recall_call(None),
                recall_result(first_line(EVIL, "named"), is_error=True),
                recall_call(None, tool_id="toolu_2"),
                recall_result(
                    first_line(REPO, "org_default") + "\n" + NO_FACTS, tool_use_id="toolu_2"
                ),
            ),
            REPO,
        )

    def test_a_refused_named_recall_cannot_lift_a_later_only_repo_result(self):
        """H-72. A refused call with a `repo`, then a success under `only_repo`, exits 3."""

        result = self.repo_of(
            recall_call(REPO),
            recall_result("refused", is_error=True),
            recall_call(None, tool_id="toolu_2"),
            recall_result(first_line(REPO, "only_repo") + "\n" + NO_FACTS, tool_use_id="toolu_2"),
        )
        self.assertEqual((result.returncode, result.stdout), (3, ""))

    def test_a_line_with_stray_bytes_does_not_match(self):
        """H-73. A trailing `\\r`, a leading space and a glued second line each fall to step 8."""

        line = first_line(OTHER_REPO, "org_default")
        for name, body in (
            ("trailing CR", line + "\r\n" + NO_FACTS),
            ("leading space", " " + line + "\n" + NO_FACTS),
            ("glued second line", line + first_line(OTHER_REPO) + "\n" + NO_FACTS),
        ):
            with self.subTest(stray=name):
                result = self.repo_of(recall_call(REPO), recall_result(body))
                self.assertNotIn(OTHER_REPO, result.stdout)
                self.assert_prints(result, REPO)

    def test_a_structured_copy_of_the_line_is_not_read(self):
        """H-74. A `toolUseResult` field that holds the line changes nothing."""

        copy = {"toolUseResult": [{"type": "text", "text": first_line(OTHER_REPO, "org_default")}]}
        with self.subTest(argument="REPO"):
            result = self.repo_of(recall_call(REPO), recall_result(NO_FACTS, **copy))
            self.assertNotIn(OTHER_REPO, result.stdout)
            self.assert_prints(result, REPO)
        with self.subTest(argument="none"):
            self.assert_names_nothing(
                self.repo_of(recall_call(None), recall_result(NO_FACTS, **copy))
            )

    def test_text_the_hooks_injected_is_not_read(self):
        """H-75. An attachment row that holds the line changes nothing."""

        attachment = {
            "type": "attachment",
            "uuid": "a1",
            "attachment": {
                "type": "hook_additional_context",
                "content": [first_line(OTHER_REPO, "org_default")],
            },
        }
        with self.subTest(argument="REPO"):
            result = self.repo_of(recall_call(REPO), attachment, recall_result(NO_FACTS))
            self.assertNotIn(OTHER_REPO, result.stdout)
            self.assert_prints(result, REPO)
        with self.subTest(argument="none"):
            self.assert_names_nothing(
                self.repo_of(recall_call(None), attachment, recall_result(NO_FACTS))
            )

    def test_the_result_text_is_read_as_a_string_or_as_text_blocks(self):
        """H-76. Both shapes of `content` give the line's repository."""

        body = first_line(OTHER_REPO, "org_default") + "\n" + NO_FACTS
        for shape, content in (("string", body), ("text blocks", [text(body), text("more")])):
            with self.subTest(shape=shape):
                self.assert_prints(
                    self.repo_of(recall_call(REPO), recall_result(content)), OTHER_REPO
                )


if __name__ == "__main__":
    unittest.main()

"""Tests for how the CLI relays the server's refusals.

A refusal arrives as an `isError` result whose structured content holds the
envelope of contract §7.1. Every refusal text and field below is built from
`contract.REFUSALS`, so no test types a sentence the server owns.
"""

from __future__ import annotations

import json
import os

import contract
import fakes
from test_mcp_client import McpTestCase
from test_semanticly import cli

REPO = "acme/support"
URL = "http://console.test/acme/support/-/connections"
FIELDS = {
    "repos": [{"repo": "acme/docs", "level": "write", "description": "Docs"}],
    "console_url": URL,
    "repo": REPO,
}
SAMPLE = {
    "org": "acme",
    "slug": "support",
    "url": URL,
    "origin": "http://console.test",
    "ref": "acme/nope",
    "token org": "acme",
}


def refusal_for(code: str, message: str) -> dict:
    """The tool result for `code`, with the fields and fence its contract entry names."""

    spec = contract.REFUSALS[code]
    fence = None
    if "repos" in spec["inside"]:
        fence = "\n".join(
            [
                contract.FENCE_OPEN,
                contract.FENCE_ROW.format(
                    org="acme", slug="docs", level="write", description="Docs"
                ),
                contract.FENCE_CLOSE,
            ]
        )
    return fakes.refusal(
        code,
        message,
        {key: FIELDS[key] for key in spec["inside"]},
        {"retry_after_seconds": 5} if spec["beside"] else None,
        fenced=fence,
    )


class RefusalTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.fake = self.mount()
        os.environ["SEMANTICLY_API_URL"] = self.fake.url
        os.environ["SEMANTICLY_TOKEN"] = "slt_test"

    def calls(self, tool: str) -> list[dict]:
        return [
            r["body"]["params"]["arguments"]
            for r in self.fake.requests
            if (r["body"] or {}).get("method") == "tools/call"
            and r["body"]["params"]["name"] == tool
        ]


class RefusalRelayTests(RefusalTestCase):
    def test_each_refusal_code_is_relayed_as_the_server_worded_it(self):
        """Drives `cmd_recall` over each code of contract §7.3 and each text variant of §7.4."""

        self.assertEqual(len(contract.REFUSALS), 8)
        for code, spec in contract.REFUSALS.items():
            for variant, template in spec["texts"].items():
                with self.subTest(code=code, variant=variant):
                    message = template.format_map(SAMPLE)
                    self.fake.script["recall"] = refusal_for(code, message)
                    done, out, err = self.run_cli(["recall", "--repo", REPO, "refunds"])
                    self.assertEqual((done, out), (cli.EXIT_API, ""))
                    # Under SEMANTICLY_TOKEN a `missing_scope` keeps the server's
                    # sentence and ends on the variable's line (B83, 2026-12-16).
                    ending = f" {cli.ENV_TOKEN_REFUSED}" if code == "missing_scope" else ""
                    self.assertEqual(
                        err,
                        f"semanticly: {code} — {message}{ending}\n",
                        "the fence or a field leaked into the line",
                    )

    def test_a_refusals_list_fields_print_verbatim_under_json(self):
        """Drives `cmd_recall --json` over the two envelope shapes of contract §7.1."""

        for code, variant in (
            ("repo_unresolved", "holds_some"),
            ("repo_unconfirmed", "only_repo"),
            ("branch_pending", "pending"),
        ):
            with self.subTest(code=code):
                message = contract.REFUSALS[code]["texts"][variant].format_map(SAMPLE)
                entry = refusal_for(code, message)
                self.fake.script["recall"] = entry
                done, out, _ = self.run_cli(["recall", "--repo", REPO, "--json", "refunds"])
                self.assertEqual(done, cli.EXIT_API)
                self.assertEqual(json.loads(out), entry["result"]["structuredContent"])


class RefusalCodeTests(RefusalTestCase):
    """A refusal's text opens with its code, and the envelope names it too. They can disagree."""

    LINE = "{code}: Something went wrong."

    def mismatched(self, text_code: str, envelope_code: str) -> dict:
        """A result whose text opens with `text_code` and whose envelope names `envelope_code`."""

        message = f"The envelope names {envelope_code}."
        return fakes.tool_result(
            self.LINE.format(code=text_code),
            {"error": {"code": envelope_code, "message": message}, "retry_after_seconds": 0.05},
            is_error=True,
        )

    def test_the_cli_branches_on_error_code_and_never_on_the_text(self):
        """Drives `cmd_remember`'s resend and `sweep_stops_on` over a disagreeing text."""

        with self.subTest(command="remember", envelope="branch_pending"):
            self.fake.script["remember"] = [
                self.mismatched("no_branch", "branch_pending"),
                fakes.tool_result("Recorded.", {"written": []}),
            ]
            code, out, err = self.run_cli(["remember", "--repo", REPO, "A fact."])
            self.assertEqual((code, out), (0, "Recorded.\n"), err)
            self.assertEqual(len(self.calls("remember")), 2)

        with self.subTest(command="remember", envelope="no_branch"):
            self.fake.requests.clear()
            self.fake.script["remember"] = self.mismatched("branch_pending", "no_branch")
            code, out, err = self.run_cli(["remember", "--repo", REPO, "A fact."])
            self.assertEqual((code, out), (cli.EXIT_API, ""))
            self.assertEqual(err, "semanticly: no_branch — The envelope names no_branch.\n")
            self.assertEqual(len(self.calls("remember")), 1)

        sweep = self.home / "transcripts"
        sweep.mkdir()
        for session in ("sa", "sb"):
            record = {
                "type": "user",
                "uuid": f"{session}1",
                "message": {"role": "user", "content": "one"},
            }
            (sweep / f"{session}.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")

        with self.subTest(command="sweep", envelope="branch_pending"):
            self.fake.requests.clear()
            self.fake.script["ingest"] = self.mismatched("daily_cap", "branch_pending")
            code, out, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
            self.assertEqual(code, cli.EXIT_API)
            self.assertEqual(
                err, "semanticly: branch_pending — The envelope names branch_pending.\n"
            )
            self.assertEqual(len(self.calls("ingest")), 1, "the sweep goes on past a stop")

        with self.subTest(command="sweep", envelope="extraction_failed"):
            self.fake.requests.clear()
            self.fake.script["ingest"] = self.mismatched("branch_pending", "extraction_failed")
            code, out, err = self.run_cli(["ingest", "--repo", REPO, "--sweep", str(sweep)])
            self.assertEqual(code, cli.EXIT_API)
            self.assertEqual(err.count("was skipped"), 2)
            self.assertEqual(len(self.calls("ingest")), 2, "the sweep stopped on the text")

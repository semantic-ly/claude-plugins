"""Tests that the README carries what `login` prints under a default, and the capture key.

Production path: `README.md`, which the public tester docs copy word for word,
and the CLI that reads `~/.semanticly/config.json`.

The statements come from `tests/cli/contract.py`, contract §10.3. The memory
and capture lines are the plan's client-owned bytes (§5.48, §5.49), copied
here as literals. No expected value is read from the README or the CLI.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
import contract  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
README = REPO_ROOT / "README.md"
CLI_PATH = REPO_ROOT / "plugins" / "semanticly" / "scripts" / "semanticly"
MCP_CONFIG = REPO_ROOT / "plugins" / "semanticly" / ".mcp.json"

# §5.48 and §5.49, the two client-owned lines `login` prints after the statements at `write`.
MEMORY_LINE = (
    "- The project and feedback entries in Claude Code's own memory directory are "
    "uploaded to {org}/{slug} too, from every project in which a session runs."
)
CAPTURE_LINE = (
    '- Set "capture": false in ~/.semanticly/config.json to stop these uploads. '
    "Recall keeps running."
)

# The README renders the block once, for `dana` on `acme/support` under `org_default`.
FIELDS = {
    "username": "dana",
    "org": "acme",
    "slug": "support",
    "basis phrase": contract.CLIENT_PHRASES["org_default"],
    "branch": "agents/dana",
}

CAPTURE_JSON = '{\n  "capture": false\n}'

# Task 15.13's 15-readme-reminder-before and 15-readme-reminder-after, README.md:451.
README_REMINDER_SENTENCE = (
    " A repository you chose in Cowork or on Claude.ai does not apply to the plugin's hooks and "
    "commands here, and `semanticly init` in your own terminal writes the .semanticly file that "
    "does."
)
README_REMINDER_BEFORE = (
    "   | Neither | ``Semantic.ly isn't bound to this project; run `/semanticly:init`.`` |"
)
README_REMINDER_AFTER = (
    "   | Neither | ``Semantic.ly isn't bound to this project; run `/semanticly:init`. A "
    "repository you chose in Cowork or on Claude.ai does not apply to the plugin's hooks and "
    "commands here, and `semanticly init` in your own terminal writes the .semanticly file that "
    "does.`` |"
)


# Task 22.4's 22-readme-change-row-after with the fix round's P3, and no menu path (R-05).
README_PICKER_ROW = (
    "| Another repository for every conversation, from a task or a chat | Run `/semanticly:init`. "
    "Where Claude shows a picker, pick the repository there. It is stored for the connection, as "
    "a choice made in the console is, and Claude uses it once it checks the list again. If no "
    'picker shows, select "Refresh tools list" in the Semantic.ly connector\'s menu, then run '
    "`/semanticly:init` again. If none shows after that, use the row above. |"
)


def load_cli():
    loader = SourceFileLoader("semanticly_readme_cli", str(CLI_PATH))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def fenced_blocks(text: str) -> list[list[str]]:
    """Each fenced code block's lines, with the list indent removed."""

    blocks, current = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if current is None:
                current = []
            else:
                blocks.append(current)
                current = None
        elif current is not None:
            current.append(stripped)
    return blocks


def section(text: str, heading: str) -> str:
    """The body under `heading`, up to the next heading of the same or a higher level."""

    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading + "\n") + len(heading) + 1
    stop = re.compile(r"^#{1,%d} " % level, re.MULTILINE).search(text, start)
    return text[start : stop.start() if stop else len(text)]


def numbered_steps(body: str) -> list[tuple[str, str]]:
    """Each top-level numbered step of `body` as (number, text), its indented lines included."""

    steps, current = [], None
    for line in body.splitlines():
        match = re.match(r"^(\d+)\. ", line)
        if match:
            current = [match.group(1), [line[match.end() :]]]
            steps.append(current)
        elif current is not None and (not line or line.startswith(" ")):
            current[1].append(line)
        else:
            current = None
    return [(number, "\n".join(lines)) for number, lines in steps]


def flat(text: str) -> str:
    """`text` with every run of whitespace as one space, so a test ignores line wrapping."""

    return " ".join(text.split())


class ReadmeStatementsTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_login_block_holds_the_statements_in_order(self):
        expected = [line.format(**FIELDS) for line in contract.STATEMENTS_WRITE]
        expected += [
            MEMORY_LINE.format(**FIELDS),
            CAPTURE_LINE,
            contract.BRANCH_LINES["bound"].format(**FIELDS),
        ]
        self.assertIn(expected, fenced_blocks(self.text))

    def test_privacy_section_comes_first(self):
        headings = re.findall(r"^## (.+)$", self.text, re.MULTILINE)
        self.assertEqual(headings[0], "What the plugin sends to Semantic.ly")

    def test_privacy_section_states_each_statement(self):
        body = " ".join(section(self.text, "## What the plugin sends to Semantic.ly").split())
        for sentence in (
            "Every prompt in every project on this machine is sent as a search query to the "
            "default repository, including projects that have nothing to do with the "
            "organization.",
            "Every session in every project is uploaded to the default repository for "
            "extraction. The first session in a project uploads that project's earlier "
            "transcripts, including ones from before you installed the plugin.",
            "A project with a `.semanticly` file sends its recall and capture to the "
            "repository that file names, and nowhere else.",
        ):
            with self.subTest(sentence=sentence[:40]):
                self.assertIn(sentence, body)

    def test_reader_omission_is_stated(self):
        body = " ".join(self.text.split())
        self.assertIn(
            'the line that starts "Every session", the line about memory entries '
            'and the line about `"capture"` are left out',
            body,
        )


class ReadmeCaptureKeyTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.cli = load_cli()

    def test_capture_switch_block_is_in_the_readme(self):
        body = section(self.text, "## Turning off per-prompt recall and capture")
        self.assertIn("```json\n" + CAPTURE_JSON + "\n```", body)
        self.assertIn("`~/.semanticly/config.json`", body)

    def test_cli_reads_the_key_the_readme_names(self):
        self.assertEqual(self.cli.capture_from({"capture": False})[0], False)
        self.assertEqual(self.cli.capture_from({})[0], True)
        self.assertEqual(self.cli.prompt_recall_from({"prompt_recall": False})[0], False)


class ReadmeCoworkTest(unittest.TestCase):
    """The Cowork road of rulings D75 to D77, and the retired skill zip of D84 (Task 20.5).

    The expected sentences are literals of the plan. `.mcp.json` is read only
    for R-03's cross-check.
    """

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_cowork_section_is_three_steps_for_a_personal_add(self):
        """R-01."""

        body = section(self.text, "## Cowork")
        steps = numbered_steps(body)
        self.assertEqual([number for number, _ in steps], ["1", "2", "3"])
        add, install, connect = (flat(step) for _, step in steps)
        self.assertIn("Add marketplace", add)
        self.assertIn("`semantic-ly/claude-plugins`", add)
        self.assertIn("Install the `semanticly` plugin", install)
        for phrase in (
            "Customize > Plugins > Semanticly > Connectors",
            "sign in",
            "start a new task",
        ):
            self.assertIn(phrase, connect)
        said = flat(body)
        self.assertIn("name it as `org/name` in that project's instructions", said)
        self.assertIn("A repository you name in a task applies to that task", said)
        self.assertIn(
            "On Windows the plugin's hooks may still find one, tell Claude to use it "
            'for its calls, and send to it, as "What the plugin sends to Semantic.ly" '
            "says.",
            said,
        )
        self.assertIn("In Cowork they call the Semantic.ly tools instead", said)
        self.assertNotIn("the one Semantic.ly picks", said)

    def test_no_line_offers_an_organization_marketplace(self):
        """R-02. The repository is public, so an organization-wide add is refused (D75, D78)."""

        said = flat(section(self.text, "## Cowork"))
        self.assertIn("Adding it for a whole organization is refused", said)
        self.assertIn("Only private and internal repositories can be used for marketplaces", said)
        readme = flat(self.text)
        for banned in (
            'Use the "Claude.ai and Claude Desktop" steps above',
            "Organization settings > Plugins",
            "Installed by default",
        ):
            self.assertNotIn(banned, readme)

    def test_the_readme_says_where_the_connector_sends(self):
        """R-03. The connector's URL is literal, so another API host does not move it (D76)."""

        sentence = "The plugin's connector always sends to `https://api.semantic.ly/mcp`"
        said = flat(section(self.text, "## What the plugin sends to Semantic.ly"))
        self.assertIn(sentence, said)
        servers = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(re.search(r"`([^`]+)`", sentence).group(1), servers["semanticly"]["url"])
        number, step = numbered_steps(section(self.text, "## Claude Code"))[0]
        self.assertEqual(number, "1")
        self.assertIn("The plugin's connector stays on `https://api.semantic.ly/mcp`", flat(step))
        self.assertIn("so Claude's own calls still go there", flat(step))

    def test_the_readme_scopes_the_commands_sign_in_to_claude_code(self):
        """R-04. The CLI's sign-in and default rules bind the commands in Claude Code alone (F1, F4, F7)."""

        readme = flat(self.text)
        for sentence in (
            "The plugin's hooks, and its commands in Claude Code, send to "
            "`https://api.semantic.ly`",
            "In Claude Code, the plugin's hooks and its three commands send nothing before "
            "you sign in",
            "In Cowork or a Claude.ai chat, the three commands go through the plugin's "
            "connector too",
            "They send no search text and no fact until a repository applies",
            "In Claude Code and in your own terminal, the plugin's hooks and its `semanticly` "
            "commands send nothing under a default",
            "In Claude Code, the plugin's hooks and commands then send nothing under it",
            "Every request to Semantic.ly carries your sign-in, except the requests that start "
            "a sign-in",
            "Claude Code may contact `https://api.semantic.ly/mcp` at the start of a session",
            "In Claude Code, the `/semanticly:` commands run the CLI, as this table says",
            "Under a default, a command in Claude Code or a hand-run CLI call",
            "and any call the skill's refusal rules add",
            "first make a `list_repos` call",
            "the plugin's hooks, and its commands in Claude Code, send nothing under the default",
            "the plugin's hooks, and its commands in Claude Code, send nothing under an "
            "organization default.",
        ):
            with self.subTest(scoped=sentence[:40]):
                self.assertIn(sentence, readme)

        # Case for case, so the scoped sentences' lower-case "the plugin's" does not match.
        for sentence in (
            "The plugin sends to `https://api.semantic.ly`",
            "The plugin's hooks and its three commands send nothing",
            "The plugin's hooks and its `semanticly` commands send nothing under a default",
            "The plugin's hooks and commands then send nothing",
            "Under a default, a command or a hand-run CLI call",
            "with one likely exception",
            "the plugin's hooks and commands send nothing under the default",
            "the plugin's hooks and commands send nothing under an organization default",
        ):
            with self.subTest(unscoped=sentence[:40]):
                self.assertNotIn(sentence, readme)

    def test_no_line_sends_a_reader_to_the_skill_zip_or_a_custom_connector(self):
        """R-05. The skill zip and the custom connector are retired (D80 as overridden, D84)."""

        readme = flat(self.text)
        for banned in (
            "semanticly-skill.zip",
            "Add custom connector",
            "Customize > Connectors",
            "Customize > Skills",
            "Upload a skill",
            "scripts/package.sh",
            "tests/package",
        ):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, readme)
        self.assertIn(
            'as steps 1 to 3 of "Cowork" below say',
            flat(section(self.text, "## Claude.ai and Claude Desktop")),
        )
        self.assertIn(
            "publishes `semanticly` and `SHA256SUMS`", flat(section(self.text, "## Development"))
        )

    def test_the_readme_says_windows_cowork_hooks_may_follow_the_claude_code_order(self):
        """R-07. The hooks' Cowork test is a macOS path, so Windows may not match it (D87)."""

        sends = section(self.text, "## What the plugin sends to Semantic.ly")
        said = flat(section(sends, "### In Claude.ai, Claude Desktop and Cowork"))
        for sentence in (
            "The hooks recognise a Cowork task by a folder path that only a Mac uses.",
            "On Windows, when this computer is signed in, with `semanticly login` or a token in "
            "`SEMANTICLY_TOKEN`, a Cowork task's hooks may act as they do in Claude Code instead.",
            'They then use the "In Claude Code" order of "Which repository Claude uses", send '
            'what "What is sent, and when" lists from the task\'s start, and pass over the '
            "repository the task names and the limits above.",
            '`"prompt_recall": false` and `"capture": false` still stop what they stop in '
            "Claude Code.",
            "A Cowork task has no project folder, so no `.semanticly` file applies. On Windows "
            "the hooks may still use one, as the last paragraph of this section says.",
            "A plugin's hooks do not run in a Claude.ai chat, on the web or in the desktop app, "
            "so a chat sends nothing in the background. They do run in a Cowork task, as the "
            "rest of this section says.",
            "There the session-start message may say the plugin's commands send nothing under "
            "a default. That does not hold in Cowork, because the `/semanticly:` commands there "
            "go through the plugin's connector.",
        ):
            with self.subTest(sentence=sentence[:40]):
                self.assertIn(sentence, said)
        self.assertNotIn("so nothing is sent in the background there", said)


class ReadmeModelInvokedCommandsTest(unittest.TestCase):
    """R-08. Claude may run a `/semanticly:` command itself, so the README says what that sends.

    Ruling D89 dropped `disable-model-invocation`, and question D91 adds the sentence under
    "Commands". Each new phrase is Task 21's P1a to P7 wording, compared folded.
    """

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.readme = flat(self.text)

    def test_the_readme_says_claude_may_run_a_command_itself(self):
        """R-08."""

        readme = self.readme
        recall = "Claude can also run `/semanticly:recall` or `/semanticly:remember` itself"

        # P1a. Two phrases of the top section, since Task 15.7 put a sentence between them.
        with self.subTest("P1a"):
            sends = section(self.text, "## What the plugin sends to Semantic.ly")
            top = flat(sends.split("\n### ")[0])
            self.assertIn(
                "Claude's own tool calls go through a Semantic.ly connector, which has "
                "its own sign-in.",
                top,
            )
            self.assertIn(
                f"{recall}, which sends through the CLI and needs `semanticly login`.", top
            )

        # P1b. Appended to the "What is sent" cell of the row for Claude's own calls.
        with self.subTest("P1b"):
            when = "| Whenever Claude decides to, in a Claude Code conversation |"
            row = next(line for line in self.text.splitlines() if line.startswith(when))
            cell = row.split(" | ")[1]
            self.assertIn(
                f"{recall}, which sends its search text or fact through the CLI, as "
                '"Commands" below says, and needs `semanticly login`.',
                cell,
            )
            # ac-readme-own-run extends the cell with the one condition under which Claude runs it.
            self.assertTrue(
                cell.endswith(
                    "It runs `/semanticly:remember` by itself only where the session "
                    "shows it the Semantic.ly `remember` tool."
                ),
                row,
            )

        # P2. The heading, its lead and the `/semanticly:recall` row.
        with self.subTest("P2"):
            self.assertIn("\n#### Commands\n", self.text)
            self.assertNotIn("#### Commands you run", self.text)
            lead = flat(section(self.text, "#### Commands").split("\n| ")[0])
            said = "later in this section, says."
            self.assertIn(said, lead)
            self.assertIn(
                "Claude can also run one of these commands itself, without your asking, "
                "and it then sends what the command sends when you run it.",
                lead[lead.index(said) :],
            )
            self.assertIn(
                "| `/semanticly:recall` | The text given to the command, by you or by "
                "Claude when it runs the command itself, as a search query.",
                readme,
            )
            self.assertNotIn("The text you gave the command, as a search query.", readme)

        # P3, P4. Each "itself through the connector" names the command too.
        for old, new, count in (
            (
                "does not stop a search Claude makes itself through the connector",
                " or with `/semanticly:recall`",
                3,
            ),
            (
                "a `remember` or an `ingest` call that Claude makes itself through the connector",
                " or with `/semanticly:remember`",
                1,
            ),
            (
                "a write Claude makes itself through the connector",
                " or with `/semanticly:remember`",
                1,
            ),
        ):
            with self.subTest(phrase=old[:40]):
                self.assertEqual(readme.count(old + new), count)
                self.assertIsNone(re.search(re.escape(old) + "(?!" + re.escape(new) + ")", readme))

        # P6. "In Claude Code" of "Which repository Claude uses".
        with self.subTest("P6"):
            which = flat(
                section(section(self.text, "## Which repository Claude uses"), "### In Claude Code")
            )
            self.assertIn("Claude's own tool calls go through the connector.", which)
            self.assertNotIn("The calls Claude makes itself go through the connector.", readme)

        # P7.
        with self.subTest("P7"):
            self.assertIn(
                "A `/semanticly:` command, run by you or by Claude, in Cowork or a Claude.ai chat",
                readme,
            )
            self.assertNotIn(
                "A `/semanticly:` command you run in Cowork or a Claude.ai chat", readme
            )


def bullet(text: str, start: str) -> str:
    """The one top-level `- ` bullet of `text` that opens with `start`, its indented lines included."""

    found, current = [], None
    for line in text.splitlines():
        if line.startswith("- "):
            current = [line] if line.startswith(start) else None
            if current is not None:
                found.append(current)
        elif current is not None and line.startswith(" "):
            current.append(line)
        else:
            current = None
    assert len(found) == 1, f"{len(found)} bullets open with {start!r}"
    return "\n".join(found[0])


class ReadmeTask15Test(unittest.TestCase):
    """Tasks 15.2, 15.4 and 15.7. Each phrase is a literal of the plan, compared folded."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.readme = flat(self.text)

    def test_the_chat_steps_say_to_start_a_new_conversation_in_place_of_a_task(self):
        """R-09. Task 15.2, the wording nit of Task 20's fix round."""

        said = flat(section(self.text, "## Claude.ai and Claude Desktop"))
        self.assertIn(
            "Where step 3 says to start a new task, start a new conversation instead.", said
        )
        self.assertNotIn("In a chat, start a new conversation where step 3 says", said)

    def test_the_readme_says_which_connector_claude_code_keeps(self):
        """R-10. Task 15.7, the owner's Claude Code facts and question D93's README note.

        The fix round's D2, D3 and D4 rename the heading and reword two phrases.
        """

        sends = section(self.text, "## What the plugin sends to Semantic.ly")
        top = flat(sends.split("\n### ")[0])
        for phrase in (
            "Claude's own tool calls go through a Semantic.ly connector, which has its "
            "own sign-in.",
            "In the terminal that is the plugin's connector.",
            "When you also connected Semantic.ly in Claude.ai, Claude Code uses that "
            "connector instead in VS Code, in `claude -p` and in the Agent SDK",
        ):
            with self.subTest(top=phrase[:40]):
                self.assertIn(phrase, top)
        for banned in (
            "go through the plugin's connector, which has its own sign-in",
            "VS Code, `claude -p` and the Agent SDK use that connector instead",
        ):
            with self.subTest(banned=banned[:40]):
                self.assertNotIn(banned, self.readme)

        heading = "### When you also use Semantic.ly in Claude.ai"
        self.assertIn("\n" + heading + "\n", self.text)
        self.assertNotIn("When you also added Semantic.ly in Claude.ai", self.text)
        with self.subTest("top link"):
            self.assertIn('as "When you also use Semantic.ly in Claude.ai" says', top)
        synced = flat(section(self.text, heading))
        for phrase in (
            "`semanticly@synced`",
            "restart Claude Code",
            "Keep one copy of the plugin on",
            "In the terminal, Claude Code keeps the plugin's connector.",
            "In VS Code, in `claude -p` and in the Claude Agent SDK, it keeps "
            "`claude.ai semanticly`.",
        ):
            with self.subTest(synced=phrase[:40]):
                self.assertIn(phrase, synced)

        which = flat(
            section(section(self.text, "## Which repository Claude uses"), "### In Claude Code")
        )
        for phrase in (
            "take their repository from two separate settings",
            "give it a `.semanticly` file that names the repository",
            "From your next prompt the hooks and the commands use that repository, "
            "and from the next session start Claude passes it as `repo` on its own "
            "calls",
            "`semanticly login` and `semanticly init` set up your branch for the "
            "plugin's connector",
            "Claude's calls through that connector are refused until it has a branch there",
        ):
            with self.subTest(which=phrase[:40]):
                self.assertIn(phrase, which)
        for banned in (
            "set the connection's repository to the one `whoami` shows",
            "all use that repository",
            "Claude names it on its own calls",
        ):
            with self.subTest(banned=banned[:40]):
                self.assertNotIn(banned, self.readme)

        with self.subTest("step 6"):
            steps = dict(numbered_steps(section(self.text, "## Claude Code")))
            self.assertIn(
                'read "When you also use Semantic.ly in Claude.ai" below', flat(steps["6"])
            )

        with self.subTest("row"):
            when = "| Whenever Claude decides to, in a Claude Code conversation |"
            row = next(line for line in self.text.splitlines() if line.startswith(when))
            self.assertTrue(
                row.split(" | ")[1].startswith(
                    "Claude's own tool calls through a Semantic.ly connector, the plugin's or the "
                    "one you connected in Claude.ai."
                ),
                row,
            )

        for opening, phrase in (
            (
                "A `.semanticly` file sends a project's uploads to another repository",
                "appears in Claude Code as `semanticly@synced`. If that copy is on, turn it off "
                "too, with `claude plugin disable semanticly@synced`.",
            ),
            (
                "Turning the plugin off",
                "turns off its synced copy too, with `claude plugin disable semanticly@synced`.",
            ),
        ):
            with self.subTest(stop=opening[:40]):
                found = [p for p in self.text.split("\n\n") if p.startswith(opening)]
                self.assertEqual(len(found), 1, opening)
                self.assertIn(phrase, flat(found[0]))
        self.assertNotIn("claude plugin uninstall semanticly@synced", self.readme)

    def test_the_readme_scopes_the_lookup_and_failed_branch_cases_to_the_hooks(self):
        """R-11. Task 15.4, privacy L1. The hooks send nothing, and Claude's own calls still can.

        The Task 15 re-audit fix round's D6 scopes both step 5 sentences, because a
        `.semanticly` file added mid-session applies at the next prompt. Fix round
        3's L1 bounds the lookup case at the next session start, because a
        compaction or a resume runs the lookup again.
        """

        steps = dict(numbered_steps(section(self.text, "## Claude Code")))
        step5 = flat(steps["5"])
        for phrase in (
            "the message says instead that the hooks send nothing to that repository",
            "the hooks send nothing until the next session start, unless a "
            "`.semanticly` file is added to the project. A compaction or a resume "
            "counts as a session start.",
        ):
            with self.subTest(step5=phrase[:40]):
                self.assertIn(phrase, step5)
        for before in (
            "says instead that the hooks send nothing from the session",
            "the hooks send nothing from the session.",
        ):
            with self.subTest(before=before[:40]):
                self.assertNotIn(before, step5)
        self.assertNotIn("send nothing from the session unless", self.readme)
        refused = flat(bullet(self.text, "- The server refused your branch."))
        self.assertIn("No prompt is sent, and the hooks recall and upload nothing.", refused)
        for banned in ("nothing is sent from the session", "nothing is recalled or uploaded"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, self.readme)

    def test_the_readme_says_what_a_command_claude_runs_sends_in_the_upload(self):
        """R-12. Task 15.5, finding 8. P-21's fixture shows the command's rows are left out.

        The fix round's D1 names both rows the upload leaves out.
        """

        found = [
            p
            for p in self.text.split("\n\n")
            if p.startswith("A slash command you type goes as your message")
        ]
        self.assertEqual(len(found), 1)
        self.assertNotIn("is a tool call, so it is left out", flat(found[0]))
        for phrase in (
            "A `/semanticly:` command that Claude runs itself is left out of the "
            "upload, both Claude's call and the command text Claude Code adds.",
            "When a reply of Claude's repeats the text Claude gave the command, that "
            "text goes with the reply.",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, flat(found[0]))

    def test_the_readme_shows_the_reminder_with_its_new_sentence(self):
        """R-14. Task 15.13, question D100. The "Neither" row quotes the reminder's after bytes."""

        rows = [line for line in self.text.splitlines() if line.startswith("   | Neither |")]
        self.assertEqual(rows, [README_REMINDER_AFTER])
        self.assertIn(contract.REMINDER + README_REMINDER_SENTENCE, rows[0])
        self.assertNotIn(README_REMINDER_BEFORE, self.text.splitlines())


# Fix round 3's D11. It names the memory upload, the recalls that count, and the
# repository the session already uploaded to. The README wraps it at 76.
README_MIDSESSION_AFTER = (
    "A `.semanticly` file added to the project during a session applies at your next prompt, "
    "and prompts then go to the repository it names. The session, and the project and "
    "feedback entries of Claude Code's memory for the project, are uploaded there once the "
    "hooks' recall shows you can write to it. That recall is the one at session start or with "
    "each prompt, and `/semanticly:recall` and Claude's own calls do not count. The first "
    "upload holds the whole session, including what you wrote before the file was added, "
    "unless the session already uploaded there."
)


class ReadmeReauditTest(unittest.TestCase):
    """The Task 15 re-audit fix rounds, D5, D7 to D11. Each phrase is compared folded."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.readme = flat(self.text)

    def test_the_readme_says_a_file_added_mid_session_applies_at_the_next_prompt(self):
        """R-15. D5, D9 and fix round 3's D11. The paragraph follows the cases the hooks send nothing in.

        D9 names the hooks' recall, because `/semanticly:recall` runs the CLI
        without `--session` and a connector `recall` writes nothing on this
        machine, so neither records the level the capture gate reads.
        """

        blocks = self.text.split("\n\n")
        lead = "The plugin's hooks send nothing from a session in these cases."
        self.assertEqual(blocks.count(lead), 1)
        at = blocks.index(lead)
        self.assertTrue(blocks[at + 1].startswith("- "), blocks[at + 1][:60])
        self.assertEqual(flat(blocks[at + 2]), README_MIDSESSION_AFTER)

    def test_the_readme_says_a_new_file_moves_the_hooks_at_the_next_prompt(self):
        """R-16. D7, privacy 1.4. The hooks move at the next prompt, and Claude's `repo` at the next start."""

        self.assertIn(
            "From your next prompt the hooks and the commands use that repository, and "
            "from the next session start Claude passes it as `repo` on its own calls.",
            self.readme,
        )
        self.assertNotIn(
            "From the next session start, the hooks and the commands use that repository",
            self.readme,
        )

    def test_the_readme_says_a_choose_repository_call_carries_nothing(self):
        """R-17. D8, scope gap 7. The sentence follows the `list_repos` one in the sends section."""

        sends = flat(
            section(
                section(self.text, "## What the plugin sends to Semantic.ly"),
                "### In Claude.ai, Claude Desktop and Cowork",
            )
        )
        self.assertIn(
            "A `list_repos` call carries nothing. A `choose_repository` call carries nothing too.",
            sends,
        )

    def test_the_readme_says_each_upload_runs_from_the_last_one_to_the_same_repository(self):
        """R-18. Fix round 2's D10. A file added mid-session uploads the whole session to its repository."""

        rows = [
            line
            for line in self.text.splitlines()
            if line.startswith("| Before compaction and at session end |")
        ]
        self.assertEqual(len(rows), 1)
        self.assertIn(
            "| The session transcript since its last upload to the same repository, ", rows[0]
        )
        self.assertNotIn("since the last upload,", rows[0])


class ReadmeTask22Test(unittest.TestCase):
    """Task 22.4. The README names `choose_repository` and the picker for a tester (kickoff 2f)."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_readme_names_choose_repository_and_the_picker_row(self):
        """R-13. The sends paragraph names the call, and the change table gains the picker row."""

        sends = section(
            section(self.text, "## What the plugin sends to Semantic.ly"),
            "### In Claude.ai, Claude Desktop and Cowork",
        )
        said = flat(sends)
        for phrase in (
            "`/semanticly:init` calls `choose_repository` in place of `list_repos`",
            "That call carries nothing and shows you the picker",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, said)

        which = section(
            section(self.text, "## Which repository Claude uses"),
            "### In Claude.ai, Claude Desktop and Cowork",
        )
        opening = "| Another repository for every conversation, from a task or a chat |"
        rows = [line for line in which.splitlines() if line.startswith(opening)]
        self.assertEqual(rows, [README_PICKER_ROW])
        said = flat(rows[0])
        retry = (
            'select "Refresh tools list" in the Semantic.ly connector\'s menu, then run '
            "`/semanticly:init` again. If none shows after that, use the row above."
        )
        self.assertIn(retry, said)
        self.assertNotIn("Customize >", said)


PRIVACY_URL = "https://resultstheory.com/privacy"


class ReadmePrivacyLinkTest(unittest.TestCase):
    """The README holds the privacy link, and `claude plugin validate` reads it there."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_privacy_section_links_the_privacy_policy(self):
        """R-19. The manifest drops `privacyPolicyUrl`, so the README's section carries the URL."""

        self.assertIn("Privacy", re.findall(r"^## (.+)$", self.text, re.MULTILINE))
        targets = re.findall(r"\[[^\]]+\]\(([^)\s]+)\)", section(self.text, "## Privacy"))
        self.assertIn(PRIVACY_URL, targets)


class ReadmeSignInRulingsTest(unittest.TestCase):
    """The owner's rulings of 2026-12-05. Bare `init` picks a repository, and Cowork hooks need a sign-in."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_claude_code_init_step_shows_a_bare_init(self):
        """R-20. Ruling A. `cmd_init` in a terminal lists the writable repositories to pick from."""

        steps = [
            step
            for number, step in numbered_steps(section(self.text, "## Claude Code"))
            if number == "4"
        ]
        self.assertTrue(steps, "the Claude Code section has no step 4")
        lines = [line for block in fenced_blocks(steps[0]) for line in block]
        self.assertIn("semanticly init", lines)

    def test_the_cowork_section_names_the_sign_in_and_the_claude_code_steps(self):
        """R-21. Ruling B. The computer signs in with `semanticly login` or `SEMANTICLY_TOKEN`."""

        said = flat(section(self.text, "## Cowork"))
        for phrase in ("semanticly login", "SEMANTICLY_TOKEN", '"Claude Code"'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, said)

    def test_the_cowork_section_says_the_hooks_upload_nothing_before_the_sign_in(self):
        """R-22. Ruling B. A Cowork task's hooks need this computer's sign-in to upload."""

        self.assertIn("upload nothing", flat(section(self.text, "## Cowork")))


class ReadmeInitWritesOnceSettledTest(unittest.TestCase):
    """The owner's rulings of 2026-12-05. `init` writes `.semanticly` only once the branch is settled (d206942)."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        steps = [
            step
            for number, step in numbered_steps(section(self.text, "## Claude Code"))
            if number == "4"
        ]
        self.assertTrue(steps, "the Claude Code section has no step 4")
        self.step = flat(steps[0])

    def test_the_init_step_no_longer_says_init_writes_the_file_before_the_branch(self):
        """`init_interactive` asks for the branch before it writes `.semanticly`."""

        self.assertNotIn(
            "Either way, `init` writes a `.semanticly` file naming the repository "
            "and asks you to pick a branch.",
            self.step,
        )

    def test_the_init_step_says_no_file_is_written_when_no_valid_choice_is_typed(self):
        """`init_interactive` returns before writing when the branch choice is invalid."""

        self.assertIn("When you type no valid choice, it writes no file", self.step)

    def test_the_init_step_says_an_existing_file_is_left_as_it_was(self):
        """`init_interactive` leaves a `.semanticly` already in the project untouched."""

        self.assertIn("leaves an existing one as it was", self.step)

    def test_the_windows_steps_show_a_bare_init(self):
        """Ruling A on Windows. A bare `init` picks a repository there too."""

        windows = section(section(self.text, "## Claude Code"), "### Windows")
        lines = [line.strip() for line in windows.splitlines()]
        spans = re.findall(r"`([^`]+)`", flat(windows))
        self.assertIn("python semanticly init", lines + spans)


# Task 15.188's 15-readme-mint-row. Question S8's expiry sentence is not in it
# until S8 names a code, and the S7 sentence comes out once S7's ask holds.
README_MINT_ROW_CLAIMS = (
    "| Before an upload from a project whose `.semanticly` file names the repository, by the "
    "plugin's hooks or by `semanticly ingest`, and when `semanticly remember` or "
    "`/semanticly:remember` writes there. Also after Semantic.ly refuses the token this "
    "computer holds for that repository, on an upload, a fact or a recall | A request for a "
    "token for the repository the file names, when this computer holds none, or when the plugin "
    "has deleted the one it held, as this row says below. It carries the repository's name. No "
    "branch request goes with it.",
    "Nothing is requested in a Cowork task on a Mac, or under `SEMANTICLY_TOKEN`.",
    "After Semantic.ly refuses the request, except when it asks you to sign in again or to "
    "wait, or after your keychain would not store a token, nothing is requested until you run "
    "`semanticly login --repo` or `semanticly init` in your own terminal.",
)
# The old row's sentence about the list request that went before the token request. Task 2.1
# removed that request from the code, so the README no longer says it.
README_MINT_ROW_REMOVED = (
    "Before it goes, the list request, to check that the repository is not the default that "
    "applies to you."
)
README_MINT_ROW_OPENING = (
    "| Before an upload from a project whose `.semanticly` file names the repository,"
)
README_NO_BRANCH_SENTENCE = (
    "A token requested this way may have no branch at first, and Semantic.ly then refuses its "
    "uploads and facts for want of a branch until you run `semanticly init` in that project or "
    "bind a branch in the console."
)
README_DEFAULT_ROW_OPENING = (
    "| The same moments, under a default that `semanticly login` showed you |"
)


class ReadmeCaptureMintTest(unittest.TestCase):
    """Task 15.188. The README names the capture mint among the requests that carry no content."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.lines = section(
            self.text, "#### Requests with no prompt and no transcript"
        ).splitlines()

    def mint_rows(self) -> list[str]:
        return [line for line in self.lines if line.startswith(README_MINT_ROW_OPENING)]

    def test_the_no_content_requests_hold_the_mint_row_after_the_default_row(self):
        """R-27. The row is `15-readme-mint-row` byte for byte, right after the default's row."""

        rows = self.mint_rows()
        self.assertEqual(len(rows), 1)
        with self.subTest("old_text_absent"):
            self.assertNotIn(README_MINT_ROW_REMOVED, rows[0])
        for claim in README_MINT_ROW_CLAIMS:
            with self.subTest(claim=claim[:50]):
                self.assertIn(claim, rows[0])
        defaults = [
            n for n, line in enumerate(self.lines) if line.startswith(README_DEFAULT_ROW_OPENING)
        ]
        self.assertEqual(len(defaults), 1)
        self.assertEqual(self.lines[defaults[0] + 1], rows[0])

    def test_the_mint_row_says_a_minted_token_has_no_branch_at_first(self):
        """R-28. Holds until question S7's ask holds. Then the sentence goes and this test inverts."""

        rows = self.mint_rows()
        self.assertEqual(len(rows), 1, "the README has no mint row")
        self.assertIn(README_NO_BRANCH_SENTENCE, rows[0])


# The cloned-project passages as README.md reads them at 1fecce3, wrapping and indent included.
README_CLONE_SENDS_PARAGRAPH = (
    "A `.semanticly` file can come with a project you clone. When it names a\n"
    "repository and this computer holds no token for it, the first upload or\n"
    "`remember` in that project requests a token with your sign-in alone,\n"
    "without `semanticly init`. That first upload can be the background upload\n"
    "of earlier transcripts at a session start, so the token request can go out\n"
    "as the session opens, before you type anything. Once you can write to that\n"
    "repository, the project's sessions, its earlier transcripts and the project\n"
    "and feedback entries of Claude Code's memory for it are uploaded there. This\n"
    "holds when the file names your organization's default too, before\n"
    "`semanticly login` has shown you that default's statements."
)
README_REMEMBER_ROW_CLAIMS = (
    "| `/semanticly:remember` | The fact, as Claude rewrote it, and its topic. In a project with "
    "no `.semanticly` file, the list request goes first, once. When the project's `.semanticly` "
    "file names a repository this computer holds no token for, a request for a token goes "
    'first, once, as "Requests with no prompt and no transcript" says. While your branch is '
    "still being created, the same write is sent again for up to about 20 seconds.",
)
README_HAND_RUN_ROW_CLAIMS = (
    "With no `--repo` and no `.semanticly` file, the list request goes first for `recall`, "
    "`remember` and `ingest`. When the nearest `.semanticly` file names the repository and this "
    "computer holds no token for it, `remember` and `ingest` first send a request for a token, "
    'as "Requests with no prompt and no transcript" says.',
    "`whoami` first asks for your sign-in's own details, and then sends the list request when "
    "no `.semanticly` file applies.",
)
README_READER_BULLET = (
    "- Under a `.semanticly` file, a session start can send one request that asks\n"
    "  how far one earlier session was uploaded. It names that session's id and\n"
    "  carries no transcript text. When this computer holds no token for the\n"
    '  repository, a request for a token goes first, once, as "Requests with no\n'
    '  prompt and no transcript" says. The same request also follows when\n'
    "  Semantic.ly refuses the token this computer holds for the repository, on\n"
    "  that request or on a recall, as that section's row for a `.semanticly` file\n"
    "  says. The server refuses the request about the earlier session, and\n"
    "  nothing follows. Once a recall has answered that you only read the\n"
    '  repository, this computer sends no such request there, as "If you only read\n'
    '  a repository" says.'
)
# What the README said while the code still sent the list request ahead of a token request.
OLD_LIST_AND_TOKEN = "the list request and a request for a token"
README_NO_DEFAULT_SENTENCE = (
    "With no default, a\n"
    "   project with no `.semanticly` file needs this step before anything is\n"
    "   recalled or uploaded."
)
README_CLONE_STEP_PARAGRAPH = (
    "   A project you clone can come with its own `.semanticly` file. Run this\n"
    "   step in that project too, so that its uploads and facts land. The token\n"
    "   that the plugin requests for the file's repository may have no branch,\n"
    "   and Semantic.ly then refuses its uploads and facts until you run `init`\n"
    "   in the project or bind a branch in the console. Pick the repository the\n"
    "   file names, or name it with `--repo`."
)


def paragraphs(text: str) -> list[str]:
    """The blank-line-separated paragraphs of `text`, raw, with no line stripped."""

    return [part.strip("\n") for part in re.split(r"\n[ \t]*\n", text) if part.strip()]


class ReadmeClonedProjectTest(unittest.TestCase):
    """A cloned project's `.semanticly` file. Each passage is pinned byte for byte, wrapping included."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.sends = section(self.text, "## What the plugin sends to Semantic.ly")
        steps = [
            step
            for number, step in numbered_steps(section(self.text, "## Claude Code"))
            if number == "4"
        ]
        self.assertTrue(steps, "the Claude Code section has no step 4")
        self.step = steps[0]

    def command_rows(self, opening: str) -> list[str]:
        commands = section(self.text, "#### Commands")
        return [line for line in commands.splitlines() if line.startswith(opening)]

    def test_the_sends_section_says_a_cloned_file_requests_a_token_at_session_start(self):
        """R-29. The paragraph names the session-start request and the memory upload."""

        self.assertEqual(paragraphs(self.sends).count(README_CLONE_SENDS_PARAGRAPH), 1)
        with self.subTest("old_text_absent"):
            self.assertNotIn(OLD_LIST_AND_TOKEN, flat(self.sends))

    def test_the_remember_row_says_a_token_request_goes_first_under_a_cloned_file(self):
        """R-30. The `/semanticly:remember` row of the commands table, byte for byte."""

        rows = self.command_rows("| `/semanticly:remember` |")
        self.assertEqual(len(rows), 1)
        with self.subTest("old_text_absent"):
            self.assertNotIn(OLD_LIST_AND_TOKEN, rows[0])
        for claim in README_REMEMBER_ROW_CLAIMS:
            with self.subTest(claim=claim[:50]):
                self.assertIn(claim, rows[0])

    def test_the_hand_run_row_says_remember_and_ingest_request_a_token_first(self):
        """R-31. The row for commands run by hand, byte for byte."""

        rows = self.command_rows("| `semanticly recall`, `remember`,")
        self.assertEqual(len(rows), 1)
        with self.subTest("old_text_absent"):
            self.assertNotIn(OLD_LIST_AND_TOKEN, rows[0])
        for claim in README_HAND_RUN_ROW_CLAIMS:
            with self.subTest(claim=claim[:50]):
                self.assertIn(claim, rows[0])

    def test_the_reader_section_says_a_token_request_goes_before_the_refused_one(self):
        """R-32. The `.semanticly` bullet for a reader, byte for byte."""

        reader = section(self.text, "### When you can read the repository and cannot write to it")
        found = bullet(reader, "- Under a `.semanticly` file,")
        with self.subTest("old_text_absent"):
            self.assertNotIn(OLD_LIST_AND_TOKEN, flat(found))
        self.assertEqual(found, README_READER_BULLET)

    def test_the_init_step_says_a_project_with_no_file_needs_it_under_no_default(self):
        """R-33. Step 4's sentence for a project with no `.semanticly` file, byte for byte."""

        self.assertEqual(self.step.count(README_NO_DEFAULT_SENTENCE), 1)

    def test_the_init_step_tells_a_cloned_project_to_run_init(self):
        """R-34. Step 4's cloned-project paragraph, byte for byte."""

        self.assertEqual(paragraphs(self.step).count(README_CLONE_STEP_PARAGRAPH), 1)


# ac-readme-prompt-row-after, as the prompt row of "Requests that carry your text" says it.
README_PROMPT_ROW_CLAIMS = (
    "The plugin first removes every block of the form `<name>\u2026</name>` that the prompt "
    "begins with, and the blank space around it",
    "so a block of that form that you typed at the very start is removed too.",
    "It sends nothing for a prompt that holds nothing else, or whose first such block never "
    "closes.",
    "What is left is cut to its first 2,000 characters when it is longer.",
)


class ReadmePromptRowTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_readme_says_what_is_removed_from_a_prompt(self):
        """R-56. Leading blocks go, a typed one too, a prompt of blocks sends nothing, the cut is last."""

        rows = [
            line
            for line in self.text.splitlines()
            if line.startswith("| Every prompt you submit |")
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        for claim in README_PROMPT_ROW_CLAIMS:
            with self.subTest(claim=claim[:50]):
                self.assertIn(claim, row)
        with self.subTest("the cut comes after the removal"):
            self.assertLess(row.index("removes every block"), row.index("cut to its first 2,000"))
            self.assertLess(row.index("never closes"), row.index("cut to its first 2,000"))
        with self.subTest("old_text_absent"):
            self.assertNotIn("The text of the prompt, as a search query, cut to", row)


class ReadmeUploadFailureTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.body = flat(section(self.text, "### When an upload fails"))

    def test_the_readme_says_a_failed_upload_is_not_reported_and_is_sent_again_later(self):
        """Nothing tells the person in the session, a later upload or the sweep sends again, and no promise to tell."""

        with self.subTest("nothing tells you in the session"):
            self.assertIn(
                "nothing tells you in the session that a background upload failed. "
                "Claude does not mention it.",
                self.body,
            )
        with self.subTest("a later upload or the sweep sends again"):
            self.assertIn(
                "The next upload of that session sends again what Semantic.ly does not "
                "yet hold. That is the upload at the next compaction, the upload at "
                "session end, or the background upload at a later session start in "
                "the same project",
                self.body,
            )
        with self.subTest("the one in-run resend is stated, with missing scope"):
            self.assertIn(
                "Apart from one resend, a hook does not try again in the run that "
                "failed. That resend goes only under a `.semanticly` file, after "
                "Semantic.ly refuses the token as expired or for a missing scope",
                self.body,
            )
            self.assertNotIn("Apart from one resend after an expired token", self.body)
        with self.subTest("the sweep stops only once that resend is refused too"):
            self.assertIn(
                "that happens only once the one resend under a new token is refused "
                "too, or when no new token is requested",
                self.body,
            )
        for phrase in (
            "you are told",
            "you are notified",
            "tells you when capture",
            "Claude says the upload failed",
            "Claude tells you",
        ):
            with self.subTest(never_says=phrase):
                self.assertNotIn(phrase, self.body)


if __name__ == "__main__":
    unittest.main()

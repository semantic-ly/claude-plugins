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
MEMORY_LINE = ("- The project and feedback entries in Claude Code's own memory directory are "
               "uploaded to {org}/{slug} too, from every project in which a session runs.")
CAPTURE_LINE = ('- Set "capture": false in ~/.semanticly/config.json to stop these uploads. '
                "Recall keeps running.")

# The README renders the block once, for `dana` on `acme/support` under `org_default`.
FIELDS = {"username": "dana", "org": "acme", "slug": "support",
          "basis phrase": contract.CLIENT_PHRASES["org_default"], "branch": "agents/dana"}

CAPTURE_JSON = '{\n  "capture": false\n}'


def load_cli():
    loader = SourceFileLoader("semanticly_readme_cli", str(CLI_PATH))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader(loader.name, loader))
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
    return text[start:stop.start() if stop else len(text)]


def numbered_steps(body: str) -> list[tuple[str, str]]:
    """Each top-level numbered step of `body` as (number, text), its indented lines included."""

    steps, current = [], None
    for line in body.splitlines():
        match = re.match(r"^(\d+)\. ", line)
        if match:
            current = [match.group(1), [line[match.end():]]]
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
        expected += [MEMORY_LINE.format(**FIELDS), CAPTURE_LINE,
                     contract.BRANCH_LINES["bound"].format(**FIELDS)]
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
        self.assertIn('the line that starts "Every session", the line about memory entries '
                      'and the line about `"capture"` are left out', body)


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
    """The Cowork road of rulings D75 to D77 (Task 20.5).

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
        for phrase in ("Customize > Plugins > Semanticly > Connectors", "sign in",
                       "start a new task"):
            self.assertIn(phrase, connect)
        said = flat(body)
        self.assertIn("name it as `org/name` in that project's instructions", said)
        self.assertIn("In Cowork they call the Semantic.ly tools instead", said)

    def test_no_line_offers_an_organization_marketplace(self):
        """R-02. The repository is public, so an organization-wide add is refused (D75, D78)."""

        said = flat(section(self.text, "## Cowork"))
        self.assertIn("Adding it for a whole organization is refused", said)
        self.assertIn("Only private and internal repositories can be used for marketplaces", said)
        readme = flat(self.text)
        for banned in ('Use the "Claude.ai and Claude Desktop" steps above',
                       "Organization settings > Plugins", "Installed by default"):
            self.assertNotIn(banned, readme)

    def test_the_readme_says_where_the_connector_sends(self):
        """R-03. The connector's URL is literal, so another API host does not move it (D76)."""

        sentence = "The plugin's connector always sends to `https://api.semantic.ly/mcp`"
        said = flat(section(self.text, "## What the plugin sends to Semantic.ly"))
        self.assertIn(sentence, said)
        servers = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(re.search(r"`([^`]+)`", sentence).group(1),
                         servers["semanticly"]["url"])
        number, step = numbered_steps(section(self.text, "## Claude Code"))[0]
        self.assertEqual(number, "1")
        self.assertIn("The plugin's connector stays on `https://api.semantic.ly/mcp`", flat(step))


if __name__ == "__main__":
    unittest.main()

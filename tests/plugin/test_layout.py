"""Tests for the plugin's manifest, hook registration and prose.

Production path: the files Claude Code itself reads on install.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

from skill_blocks import BLOCKS

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN = REPO_ROOT / "plugins" / "semanticly"
SESSION_START = PLUGIN / "hooks" / "session-start.sh"
INGEST = PLUGIN / "hooks" / "ingest.sh"
PROMPT_RECALL = PLUGIN / "hooks" / "prompt-recall.sh"
SWEEP = PLUGIN / "hooks" / "sweep.sh"
MANIFEST = PLUGIN / ".claude-plugin" / "plugin.json"
MARKETPLACE = REPO_ROOT / ".claude-plugin" / "marketplace.json"
MCP_CONFIG = PLUGIN / ".mcp.json"
CLI_PATH = PLUGIN / "scripts" / "semanticly"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

# `claude plugin validate` can exit 0 on a manifest it printed as invalid, so
# the printed failure marker decides the result.
VALIDATOR_FAIL_MARKER = "\u2718"
VALIDATOR_TIMEOUT_SECONDS = 120

CLAUDE_MISSING = shutil.which("claude") is None
SKIP_REASON = (
    "`claude` is not on PATH — install @anthropic-ai/claude-code to run this "
    "suite; the CI step installs it before running this gate"
)


def load_cli():
    loader = SourceFileLoader("semanticly_layout_cli", str(CLI_PATH))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class PluginLayout(unittest.TestCase):
    def test_the_manifest_carries_the_named_fields(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for field in (
            "name",
            "version",
            "description",
            "author",
            "repository",
            "license",
            "keywords",
        ):
            self.assertIn(field, manifest)

    def hooks_config(self) -> dict:
        return json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))

    def registrations(self, event: str) -> dict:
        """The event's hooks keyed by script name."""

        return {
            hook["command"].rsplit("/", 1)[1].rstrip('"'): hook
            for entry in self.hooks_config()["hooks"][event]
            for hook in entry["hooks"]
        }

    def test_every_hook_command_is_reached_through_the_plugin_root(self):
        config = self.hooks_config()
        seen = {}
        for event, entries in config["hooks"].items():
            for entry in entries:
                for hook in entry["hooks"]:
                    command = hook["command"]
                    self.assertTrue(command.startswith('"${CLAUDE_PLUGIN_ROOT}/'), command)
                    self.assertTrue(command.endswith('"'), command)
                    script = PLUGIN / command.split("}/", 1)[1].rstrip('"')
                    self.assertTrue(os.access(script, os.X_OK), script)
                    seen.setdefault(event, []).append(script.name)
        self.assertEqual(seen["SessionStart"], ["session-start.sh", "sweep.sh"])
        self.assertEqual(seen["UserPromptSubmit"], ["prompt-recall.sh"])
        self.assertEqual(seen["PreCompact"], ["ingest.sh", "memory.sh"])
        self.assertEqual(seen["SessionEnd"], ["ingest.sh", "memory.sh"])

    def test_the_matcher_carries_compact(self):
        self.assertEqual(
            self.hooks_config()["hooks"]["SessionStart"][0]["matcher"],
            "startup|resume|clear|compact",
        )

    def test_the_sweep_and_capture_registrations_are_async(self):
        self.assertIs(self.registrations("SessionStart")["sweep.sh"].get("async"), True)
        self.assertNotIn("async", self.registrations("SessionStart")["session-start.sh"])
        for event in ("PreCompact", "SessionEnd"):
            for name, hook in self.registrations(event).items():
                self.assertIs(hook.get("async"), True, f"{event} {name}")

    def test_prompt_recall_has_a_ten_second_timeout(self):
        hook = self.registrations("UserPromptSubmit")["prompt-recall.sh"]
        self.assertEqual(hook.get("timeout"), 10)

    def test_the_prompt_recall_registration_is_unconditional(self):
        """The hook runs on install, and `prompt_recall: false` is its only switch.

        A conditional registration would be a second switch, and one that
        needs a reinstall to flip.
        """

        config = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        entries = config["hooks"]["UserPromptSubmit"]
        self.assertEqual(len(entries), 1)
        self.assertNotIn("matcher", entries[0])

    def test_the_skill_names_itself_after_its_directory(self):
        text = (PLUGIN / "skills" / "semanticly" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        front = text.split("---\n", 2)[1]
        self.assertIn("name: semanticly", front)
        self.assertIn("description:", front)

    def test_no_hook_script_speaks_http_or_sql_of_its_own(self):
        """The one dependency is the bundled CLI. A curl here is the defect.

        The scan covers every `hooks/*.sh`, found by glob, so `memory.sh` and
        any later script are in it.
        """

        scripts = sorted((PLUGIN / "hooks").glob("*.sh"))
        self.assertGreaterEqual(len(scripts), 6, scripts)
        for script in scripts:
            body = "\n".join(
                line
                for line in script.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            )
            for banned in ("curl", "wget", "psql", "urllib.request", "http.client", "nc "):
                self.assertNotIn(banned, body, f"{script.name} uses {banned}")

    def test_no_hook_python_opens_a_connection_of_its_own(self):
        """Only the bundled CLI speaks HTTP, so no `hooks/*.py` names a way to do it."""

        modules = sorted((PLUGIN / "hooks").glob("*.py"))
        self.assertGreaterEqual(len(modules), 3, modules)
        for module in modules:
            body = "\n".join(
                line
                for line in module.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            )
            for banned in (
                "urllib.request",
                "http.client",
                "socket",
                "urlopen",
                "mcp_call",
                "McpClient",
            ):
                self.assertNotIn(banned, body, f"{module.name} names {banned}")

    def test_every_hook_names_the_bundled_cli_and_no_other(self):
        """L-07. Each wrapper runs `"$root/scripts/semanticly"`, and nothing looks for one on PATH."""

        wrappers = [
            PLUGIN / "hooks" / name
            for name in (
                "session-start.sh",
                "prompt-recall.sh",
                "ingest.sh",
                "memory.sh",
                "sweep.sh",
            )
        ]
        for script in wrappers:
            text = script.read_text(encoding="utf-8")
            self.assertIn('cli="$root/scripts/semanticly"', text, script.name)
        self.assertIn(
            'CLI_PATH = Path(__file__).resolve().parents[1] / "scripts" / "semanticly"\n',
            (PLUGIN / "hooks" / "hook_inputs.py").read_text(encoding="utf-8"),
        )
        for script in [
            *sorted((PLUGIN / "hooks").glob("*.sh")),
            *sorted((PLUGIN / "hooks").glob("*.py")),
        ]:
            text = script.read_text(encoding="utf-8")
            self.assertNotIn("bin/semanticly", text, script.name)
            self.assertNotIn('"bin"', text, script.name)
        # A command word opens a shell command. A backtick opens a quoted name inside a
        # sentence, so it is no boundary.
        bare = re.compile(
            r"(^|[\s|;&(])semanticly\s+(recall|remember|ingest|resolve-repo|"
            r"export|init|login|whoami)\b"
        )
        scripts = [
            *wrappers,
            *sorted((PLUGIN / "hooks").glob("*.sh")),
            *sorted((PLUGIN / "hooks").glob("*.py")),
        ]
        for script in scripts:
            code = "\n".join(
                line
                for line in script.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            )
            self.assertNotIn("command -v semanticly", code, script.name)
            self.assertNotIn('shutil.which("semanticly")', code, script.name)
            self.assertNotIn("shutil.which('semanticly')", code, script.name)
            self.assertIsNone(bare.search(code), f"{script.name} runs a bare `semanticly`")

    def test_the_plugin_has_no_top_level_bin_directory(self):
        """L-09. Claude.ai and Cowork refuse a plugin with a top-level `bin/`.

        An empty folder or an ignored `__pycache__` may stay on disk, because no
        checkout carries either (D73).
        """

        top = PLUGIN / "bin"
        if top.exists():
            self.assertLessEqual({p.name for p in top.iterdir()}, {"__pycache__"})

    def test_the_cli_is_at_scripts_semanticly_and_executable(self):
        """L-10. The hooks and commands run this file by its path, so it must run as it is."""

        self.assertTrue(CLI_PATH.is_file(), CLI_PATH)
        self.assertFalse(CLI_PATH.is_symlink(), CLI_PATH)
        self.assertTrue(CLI_PATH.stat().st_mode & stat.S_IXUSR, oct(CLI_PATH.stat().st_mode))
        self.assertTrue(os.access(CLI_PATH, os.X_OK), CLI_PATH)
        with CLI_PATH.open(encoding="utf-8") as handle:
            self.assertEqual(handle.readline(), "#!/bin/sh\n")

    def test_every_wrapper_passes_the_repository_in_one_word(self):
        """Each wrapper holds `--repo="$repo"`, and the session as one word too (L-05)."""

        wrappers = {
            "session-start.sh": None,
            "prompt-recall.sh": '--session="$session"',
            "ingest.sh": '--session-id="$session"',
            "memory.sh": '--session-id="$session"',
            "sweep.sh": None,
        }
        for name, session in wrappers.items():
            with self.subTest(wrapper=name):
                code = "\n".join(
                    l
                    for l in (PLUGIN / "hooks" / name).read_text(encoding="utf-8").splitlines()
                    if not l.lstrip().startswith("#")
                )
                self.assertIn('--repo="$repo"', code)
                self.assertNotIn('--repo "$repo"', code)
                if session:
                    self.assertIn(session, code)
                    self.assertNotIn(session.replace("=", " "), code)

    def test_the_helper_and_the_wrapper_hold_the_same_hook_deadline(self):
        """The helper bounds its scan by the deadline the wrapper keeps, so the two numbers agree."""

        wrapper = re.search(
            r"^HOOK_DEADLINE=(\d+)$", SESSION_START.read_text(encoding="utf-8"), re.MULTILINE
        )
        helper = re.search(
            r"^HOOK_DEADLINE = ([\d.]+)$",
            (PLUGIN / "hooks" / "hook_inputs.py").read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        self.assertIsNotNone(wrapper)
        self.assertIsNotNone(helper)
        self.assertEqual(float(wrapper.group(1)), float(helper.group(1)))

    def test_the_session_start_wrapper_holds_no_sentence(self):
        """`session-start.sh` has no encoder heredoc and no sentence. `session_message.py` holds each once."""

        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import strings

        wrapper = SESSION_START.read_text(encoding="utf-8")
        code = "\n".join(l for l in wrapper.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("<<'PY'", code, "the wrapper holds an encoder heredoc")
        for banned in strings.WRAPPER_BANNED:
            self.assertNotIn(banned, code, f"session-start.sh holds a sentence: {banned!r}")
        encoder = PLUGIN / "hooks" / "session_message.py"
        self.assertTrue(encoder.exists(), "there is no message module (Task 7)")
        module = encoder.read_text(encoding="utf-8")
        sentences = (
            strings.REMINDER,
            strings.LOOKUP_SENTENCE,
            strings.UNANNOUNCED_LINE,
            strings.SENTENCE_12D,
            strings.VARIANT_2,
            strings.VARIANT_3,
            strings.VARIANT_4,
            strings.VARIANT_5,
            strings.MEMORY_SENTENCE,
            strings.CAPTURE_OFF,
            strings.FOREIGN,
            strings.NO_TOKEN,
            strings.SENTENCE_A,
            strings.SENTENCE_B,
            strings.SENTENCE_12A,
            strings.SENTENCE_12B,
            strings.SENTENCE_12C,
            strings.PENDING_LINE,
        )
        for sentence in sentences:
            literal = max(re.split(r"\{[^}]*\}", sentence), key=len)
            self.assertEqual(module.count(literal), 1, f"{literal[:60]!r} is not held once")

    def test_no_hook_script_reads_the_unconfirmed_input_fields(self):
        """The glob covers `memory.sh` and any later script. `reason` stays banned in every wrapper."""

        scripts = sorted((PLUGIN / "hooks").glob("*.sh"))
        self.assertGreaterEqual(len(scripts), 6, scripts)
        for script in scripts:
            body = "\n".join(
                line
                for line in script.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
            )
            for banned in ("trigger", "reason", "custom_instructions"):
                self.assertNotIn(banned, body, f"{script.name} reads {banned}")


class PluginManifest(unittest.TestCase):
    """Production path: the manifest and connector files Claude Code reads on install."""

    def manifest(self) -> dict:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))

    @staticmethod
    def marketplace_description() -> str:
        return json.loads(MARKETPLACE.read_text(encoding="utf-8"))["plugins"][0]["description"]

    @unittest.skipIf(CLAUDE_MISSING, SKIP_REASON)
    def test_the_real_validator_accepts_the_plugin(self):
        claude_bin = shutil.which("claude")
        assert claude_bin is not None
        for target in (PLUGIN, REPO_ROOT):
            done = subprocess.run(
                [claude_bin, "plugin", "validate", str(target), "--strict"],
                capture_output=True,
                text=True,
                timeout=VALIDATOR_TIMEOUT_SECONDS,
            )
            output = done.stdout + done.stderr
            self.assertNotIn(VALIDATOR_FAIL_MARKER, output, output)
            self.assertEqual(done.returncode, 0, output)

    def test_the_marketplace_lists_one_plugin(self):
        marketplace = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
        plugins = marketplace["plugins"]
        self.assertEqual([p["name"] for p in plugins], [self.manifest()["name"]])
        self.assertEqual(plugins[0]["source"], "./plugins/semanticly")
        self.assertEqual(plugins[0]["description"], self.manifest()["description"])
        self.assertFalse((REPO_ROOT / "plugins" / "cowork").exists())

    def test_the_manifest_version_is_the_clis(self):
        """A release is tagged from the manifest, and the CLI reports its own."""

        self.assertEqual(self.manifest()["version"], load_cli().VERSION)

    def test_the_manifest_carries_no_displayName(self):
        self.assertNotIn("displayName", self.manifest())

    def test_the_manifest_carries_no_privacy_policy_url(self):
        """Claude Desktop strips the key and warns, so the README carries the link."""

        self.assertNotIn("privacyPolicyUrl", self.manifest())

    def test_the_marketplace_entry_carries_no_privacy_policy_url(self):
        entry = json.loads(MARKETPLACE.read_text(encoding="utf-8"))["plugins"][0]
        self.assertNotIn("privacyPolicyUrl", entry)

    def test_the_manifest_name_is_kebab_case(self):
        self.assertRegex(self.manifest()["name"], KEBAB)

    def test_the_manifest_says_unlicensed(self):
        self.assertEqual(self.manifest()["license"], "UNLICENSED")

    def test_the_description_names_the_hooks_the_skill_and_the_connector(self):
        description = self.manifest()["description"].lower()
        for word in ("hook", "skill", "connector", "claude code", "cowork"):
            self.assertIn(word, description)

    def test_the_description_names_both_sources_of_the_repository(self):
        """L-06. Both manifests name the `.semanticly` file and the default an admin set."""

        for where, description in (
            ("plugin.json", self.manifest()["description"]),
            ("marketplace.json", self.marketplace_description()),
        ):
            with self.subTest(manifest=where):
                self.assertIn(".semanticly", description)
                self.assertIn("default an organization admin set", description)

    def test_both_descriptions_are_the_planned_value(self):
        """The planned text is in both manifests, and the old text is in neither."""

        for where, description in (
            ("plugin.json", self.manifest()["description"]),
            ("marketplace.json", self.marketplace_description()),
        ):
            with self.subTest(manifest=where):
                self.assertEqual(description, BLOCKS["M-after"])

    def test_user_config_holds_api_url_alone(self):
        user_config = self.manifest()["userConfig"]
        self.assertEqual(list(user_config), ["api_url"])
        field = user_config["api_url"]
        self.assertEqual(field["type"], "string")
        self.assertEqual(field["title"], "Semantic.ly API host")
        self.assertTrue(field["description"].strip())

    def test_the_api_url_default_is_the_clis_public_origin(self):
        default = self.manifest()["userConfig"]["api_url"]["default"]
        self.assertEqual(default, load_cli().PUBLIC_API_ORIGIN)

    def test_the_connector_names_the_public_mount_literally(self):
        """L-11. Claude.ai and Cowork substitute no `${user_config.*}`, so the URL is literal."""

        servers = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(list(servers), ["semanticly"])
        self.assertEqual(
            servers["semanticly"], {"type": "http", "url": "https://api.semantic.ly/mcp"}
        )
        url = servers["semanticly"]["url"]
        self.assertNotIn("${", url)
        self.assertEqual(url, load_cli().PUBLIC_API_ORIGIN + "/mcp")
        self.assertEqual(url, self.manifest()["userConfig"]["api_url"]["default"] + "/mcp")


def release_command(text: str) -> str:
    """The `gh release create` command of `text`, its continuation lines joined."""

    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if "gh release create" in line)
    parts = []
    for line in lines[start:]:
        parts.append(line.strip().rstrip("\\").strip())
        if not line.rstrip().endswith("\\"):
            break
    return " ".join(parts)


class Release(unittest.TestCase):
    """What a release publishes, read from the workflows as text (ruling D84)."""

    def test_the_release_publishes_the_cli_and_its_checksum_alone(self):
        """L-12. The skill zip, its build script and its suite are gone."""

        self.assertFalse((REPO_ROOT / "scripts" / "package.sh").exists())

        # An ignored `__pycache__` may stay on a machine that ran the old suite.
        self.assertEqual(list((REPO_ROOT / "tests" / "package").rglob("*.py")), [])

        create = release_command((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
        self.assertIn("dist/semanticly dist/SHA256SUMS", create)
        self.assertNotIn("skill.zip", create)

        ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        for banned in ("package.sh", "tests/package", "skill.zip"):
            self.assertNotIn(banned, ci)
        self.assertIn(
            "sha256sum semanticly > SHA256SUMS", [line.strip() for line in ci.splitlines()]
        )


if __name__ == "__main__":
    unittest.main()

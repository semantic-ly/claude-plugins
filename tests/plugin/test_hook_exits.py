"""H-80: every failure path of §9.74 ends at exit 0, at most one stderr line and no traceback.

Each subtest builds a fresh machine, breaks one thing and runs the hooks the
row names. `ProofTestCase.fire` already asserts exit 0 and at most one stderr
line, so each subtest adds the no-traceback check and, where a row depends on a
hook that is not built yet, a check that names what it waits for.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

from proof import (
    HOOKS,
    ORG_DEFAULT,
    ROWS,
    SESSION_MARK,
    ProofTestCase,
    fakes,
)
from test_ingest_hook import answered
from test_session_start import COWORK_PROJECT_DIR, PLUGIN, REPO, closed_port_origin

CAPTURE = ("ingest", "memory", "sweep")
ALL = ("session-start", "sweep", "prompt", "ingest", "memory")
CHILD_WAIT = "waits for session start's lookup child (Task 7)"
HELPER_WAIT = "waits for the hooks' locate step (Task 8)"
MESSAGE_WAIT = "waits for session start's message module (Task 9)"
DEADLINE_WAIT = "waits for the hook deadline (Task 9)"
BIG = " " * 300_000


class HookExitTests(ProofTestCase):
    def check(self, name: str, hooks: tuple[str, ...], **env) -> list[subprocess.CompletedProcess]:
        results = []
        for hook in hooks:
            result = self.fire(hook, **env)
            self.assertNotIn("Traceback", result.stderr, f"{name}: {hook}")
            results.append(result)
        return results

    def default(self, *, announced: bool = True, repo_token: bool = True) -> None:
        self.sign_in(repo_token=repo_token)
        if announced:
            self.announce()
        self.serve(ORG_DEFAULT)

    def child_ran(self, log: Path) -> None:
        children = [e for e in self.logged(log) if e["argv"][:1] == ["resolve-repo"]]
        self.assertTrue(children, f"session start ran no lookup child: {CHILD_WAIT}")

    def wrapper_ran(self) -> None:
        log = self.home / "wrapper.log"
        self.assertTrue(log.exists(), f"session start ran no lookup child: {CHILD_WAIT}")

    def test_every_new_path_exits_0_with_at_most_one_line(self):
        """Drives every failure path of §9.74 through the hook the row names."""

        rows = {name[4:]: getattr(self, name) for name in dir(self) if name.startswith("row_")}
        for name, row in rows.items():
            with self.subTest(path=name):
                self.reset()
                row(name)

    def test_a_block_marker_silences_the_session_whatever_the_record_says(self):
        """H-100, a guard. An announced `bound` record beside a `.repo.block` marker sends nothing."""

        self.default()
        self.plant_record()
        marker = self.record_path(kind="repo.block")
        marker.write_text("", encoding="utf-8")
        for hook, event in (
            ("prompt", "UserPromptSubmit"),
            ("prompt", "UserPromptSubmit"),
            ("ingest", "PreCompact"),
            ("memory", "PreCompact"),
            ("sweep", "SessionStart"),
        ):
            self.fire(hook, event=event)
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(self.connections(), 0)

    def test_a_cli_without_its_execute_bit_costs_each_hook_one_line(self):
        """H-118. A mode-0644 `scripts/semanticly` stops each wrapper before anything is sent."""

        copied = self.home / "plugin"
        shutil.copytree(PLUGIN, copied, ignore=shutil.ignore_patterns("__pycache__"))
        (copied / "scripts" / "semanticly").chmod(0o644)
        self.plugin_root = copied
        self.default()
        self.bind()
        for hook in ALL:
            with self.subTest(hook=hook):
                result = self.check("H-118", (hook,))[0]
                self.assertEqual(result.stdout, "")
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                self.assertIn("no runnable CLI at <plugin root>/scripts/semanticly", result.stderr)
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(self.connections(), 0)

    # --- the child ----------------------------------------------------------------

    def row_child_exits_2(self, name):
        log, _ = self.argv_recorder()
        self.default()
        (self.sem / "config.json").write_text("{not json", encoding="utf-8")
        self.check(name, ("session-start",))
        self.child_ran(log)

    def row_helper_reads_a_malformed_config(self, name):
        self.default()
        (self.sem / "config.json").write_text("{not json", encoding="utf-8")
        self.check(name, ("prompt", "ingest", "memory", "sweep"))

    def row_child_reaches_its_deadline(self, name):
        log, _ = self.argv_recorder()
        self.default()
        self.mount.script["list_repos"] = fakes.stalled(fakes.repos_answer(ROWS, ORG_DEFAULT))
        self.check(name, ("session-start",), SEMANTICLY_START_CAP="3")
        self.child_ran(log)

    def row_child_is_killed_at_its_cap(self, name):
        self.default()
        self.child_plugin("killed")
        self.check(name, ("session-start",), SEMANTICLY_START_CAP="3")
        self.wrapper_ran()
        self.assertFalse(self.record_path().exists(), "a killed run leaves no record")

    def row_child_prints_no_json(self, name):
        self.default()
        self.child_plugin("no_json")
        self.check(name, ("session-start",))
        self.wrapper_ran()

    # --- the Cowork reader ---------------------------------------------------------

    def row_session_repo_exits_3(self, name):
        self.default()
        self.transcript.write_text(
            "".join(json.dumps(r) + "\n" for r in answered(None, "only_repo", line_repo=REPO)),
            encoding="utf-8",
        )
        for hook in ("ingest", "prompt"):
            result = self.check(name, (hook,), CLAUDE_PROJECT_DIR=COWORK_PROJECT_DIR)[0]
            self.assertIn(
                "the server's inference and nobody set it",
                result.stderr,
                f"{hook}: waits for the Cowork parser (Task 10)",
            )
            self.assertEqual(result.stdout, "", hook)
        self.assertEqual(self.mount.requests, [])

    # --- the record and announced.json ----------------------------------------------

    def row_record_is_garbage_oversized_or_malformed(self, name):
        self.default()
        self.record_path().parent.mkdir(parents=True, exist_ok=True)
        for text in (
            "{not json",
            json.dumps({"written_at": 1}) + BIG,
            json.dumps(
                {"repo": "acme/support!", "basis": "org_default", "written_at": time.time()}
            ),
        ):
            self.record_path().write_text(text, encoding="utf-8")
            self.check(name, ("prompt", "ingest", "memory", "sweep"))

    def row_no_fresh_record_inside_the_wait(self, name):
        self.default()
        self.plant_record(written_at=time.time() - 60)
        self.check(name, ("sweep",), SEMANTICLY_SWEEP_WAIT="1")

    def row_announced_json_is_garbage_or_oversized(self, name):
        self.default(announced=False)
        for text in ("{not json", json.dumps({"announced": {}}) + BIG):
            (self.sem / "announced.json").write_text(text, encoding="utf-8")
            self.check(name, ALL)

    def row_checkpoints_directory_cannot_be_written(self, name):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes a mode-500 directory")
        self.default()
        directory = self.sem / "checkpoints"
        directory.mkdir()
        directory.chmod(0o500)
        self.addCleanup(directory.chmod, 0o700)
        self.check(name, ("session-start", "prompt"))

    def row_record_cannot_be_deleted_or_replaced(self, name):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes a mode-500 directory")
        self.default()
        self.plant_record()
        directory = self.sem / "checkpoints"
        directory.chmod(0o500)
        self.addCleanup(directory.chmod, 0o700)
        self.check(name, ("session-start",))

    # --- the server -------------------------------------------------------------------

    def row_the_mint_is_refused(self, name):
        self.default(repo_token=False)
        self.mount.script["POST /mcp/cli-token"] = fakes.http_answer(
            403, {"error": {"code": "missing_scope", "message": "No."}}
        )
        self.check(name, ("session-start",))

    def row_the_provision_call_fails(self, name):
        for answer in (
            fakes.http_answer(500, {"error": {"code": "internal", "message": "No."}}),
            fakes.http_answer(422, {"error": {"code": "no_branch", "message": "No."}}),
            fakes.http_answer(404, text="404 page not found"),
        ):
            self.reset()
            self.default()
            self.mount.script["POST /v1/repos/acme/support/provision"] = answer
            self.check(name, ("session-start",))

    def row_list_repos_fails(self, name):
        answers = (
            fakes.http_answer(401, {"error": {"code": "invalid_token", "message": "No."}}),
            fakes.http_answer(429, {"error": {"code": "rate_limited", "message": "No."}}),
            fakes.http_answer(500, {"error": {"code": "internal", "message": "No."}}),
        )
        for answer in answers:
            self.reset()
            self.default()
            self.mount.script["initialize"] = answer
            self.check(name, ("session-start",))
        for script in (
            {"list_repos": fakes.refusal("missing_scope", "No.")},
            {"initialize": fakes.http_answer(200, text="not json-rpc")},
        ):
            self.reset()
            self.default()
            self.mount.script.update(script)
            self.check(name, ("session-start",))
        self.reset()
        self.default()
        self.check(name, ("session-start",), CLAUDE_PLUGIN_OPTION_API_URL=closed_port_origin())

    def row_no_keychain_tool(self, name):
        path = os.pathsep.join(
            p for p in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep) if p
        )
        if (
            sys.platform == "win32"
            or shutil.which("security", path=path)
            or shutil.which("secret-tool", path=path)
        ):
            self.skipTest(
                "this machine has a keychain tool (`security`, `secret-tool` or the "
                "Windows credential store), so the no-keychain row cannot run here"
            )
        self.default()
        self.check(name, ALL, PATH=path)

    def row_no_session_id(self, name):
        self.default()
        original = self.payload_for

        def without_id(hook, source="startup", event="SessionEnd"):
            body = json.loads(original(hook, source, event))
            body.pop("session_id")
            return json.dumps(body)

        self.payload_for = without_id
        try:
            for hook in ALL:
                result = self.fire(hook)
                self.assertNotIn("Traceback", result.stderr)
        finally:
            del self.payload_for

    # --- capture ------------------------------------------------------------------------

    def row_capture_at_read_foreign_failed_or_no_token(self, name):
        for fields in (
            {"level": "read"},
            {"origin": "acme/other"},
            {"provision": "failed"},
            {"provision": "no_token"},
        ):
            self.reset()
            self.default()
            self.plant_record(**fields)
            self.check(name, CAPTURE)
            self.assertNotIn("ingest", self.tool_names(), str(fields))

    def row_capture_off(self, name):
        self.default()
        self.plant_record()
        for value in (False, "false"):
            (self.sem / "config.json").write_text(
                json.dumps({"username": "dana", "capture": value}), encoding="utf-8"
            )
            self.check(name, CAPTURE)
            self.assertNotIn("ingest", self.tool_names(), repr(value))

    def row_a_record_older_than_7_days(self, name):
        self.default()
        self.plant_record(written_at=time.time() - 8 * 86400)
        self.check(name, ("prompt", "ingest", "memory"))

    def row_sweep_under_an_unannounced_default(self, name):
        self.default(announced=False)
        self.plant_record(provision="unannounced")
        self.check(name, ("sweep",))

    def row_branch_pending(self, name):
        self.default()
        self.plant_record()
        pending = fakes.refusal(
            "branch_pending",
            "This connection's branch is still being created.",
            beside={"retry_after_seconds": 5},
        )
        self.mount.script["ingest"] = pending
        self.check(name, CAPTURE)

    # --- the hooks' own pieces ----------------------------------------------------------

    def row_the_recall_passes_the_hook_deadline(self, name):
        self.sign_in(repo_token=True)
        self.bind()
        self.mount.script["recall"] = fakes.stalled(
            fakes.tool_result("", {"lines": [], "text": ""})
        )
        self._payload = self.payload_for("session-start")
        child = subprocess.Popen(
            [str(HOOKS["session-start"])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.home),
            env=self.env(SEMANTICLY_HOOK_DEADLINE="3"),
        )
        try:
            stdout, stderr = child.communicate(self._payload, timeout=12)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            self.fail(f"the hook outlived its lowered deadline: {DEADLINE_WAIT}")
        self.assertEqual(child.returncode, 0, stderr)
        self.assertLessEqual(len(stderr.splitlines()), 1, stderr)
        self.assertNotIn("Traceback", stderr)

    def row_the_encoder_exits_1(self, name):
        encoder = PLUGIN / "hooks" / "session_message.py"
        self.assertTrue(encoder.exists(), f"there is no message module to break: {MESSAGE_WAIT}")
        self.plugin_root = self.plugin_with({})
        (self.plugin_root / "hooks" / "session_message.py").write_text(
            "raise SystemExit(1)\n", encoding="utf-8"
        )
        self.default()
        self.check(name, ("session-start",))

    def row_two_children_both_fail(self, name):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes a mode-500 directory")
        log, _ = self.argv_recorder()
        self.default()
        directory = self.sem / "checkpoints"
        directory.mkdir()
        directory.chmod(0o500)
        self.addCleanup(directory.chmod, 0o700)
        self.mount.script["recall"] = fakes.refusal("insufficient_level", "No.")
        self.check(name, ("session-start",))
        self.child_ran(log)


if __name__ == "__main__":
    unittest.main()

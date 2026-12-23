"""Tests for the settings a hook reads from the CLI's module, here the capture switch.

The hooks load the CLI as a module and call `capture_setting()` before they
read a payload, so the function is called here as they call it. Each case
writes the person's `config.json` under a scratch `SEMANTICLY_HOME`.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
from unittest import mock

import fakes
from test_resolve import (
    PROVISION_PATH,
    REPO,
    ROWS,
    ROW_23,
    ResolveRepoTestCase,
    bound_answer,
)
from test_semanticly import CliTestCase, cli

DAY = 86400.0


class CaptureSettingTests(CliTestCase):
    def write_config_file(self, content: dict) -> None:
        (self.home / "config.json").write_text(json.dumps(content), encoding="utf-8")

    def test_capture_is_off_for_false_and_for_any_value_that_is_not_true(self):
        """Drives `capture_setting` over a missing key, `true`, `false` and three odd values."""

        self.assertEqual(cli.capture_setting(), (True, ""), "no file leaves capture on")
        self.write_config_file({})
        self.assertEqual(cli.capture_setting(), (True, ""), "a missing key leaves capture on")
        for value, expected in ((True, (True, "")), (False, (False, ""))):
            with self.subTest(value=value):
                self.write_config_file({"capture": value})
                self.assertEqual(cli.capture_setting(), expected)
        for value in ("false", 0, None):
            with self.subTest(value=value):
                self.write_config_file({"capture": value})
                on, note = cli.capture_setting()
                self.assertIs(on, False, "a value that is no `true` turns capture off")
                self.assertIn("capture", note, "and the note says why, for the hook log")
        (self.home / "config.json").write_text("{not json", encoding="utf-8")
        on, _ = cli.capture_setting()
        self.assertIs(on, False, "a config.json that does not parse turns capture off")


class RecordReadTests(ResolveRepoTestCase):
    def read(self, session: str | None = None):
        with contextlib.redirect_stderr(io.StringIO()):
            return cli.read_session_repo(session or self.SESSION)

    def test_a_record_that_does_not_parse_or_names_a_malformed_repo_counts_as_absent(self):
        """Drives `read_session_repo` over five bad records and one good one."""

        self.start_mount()
        self.plant()
        self.assertEqual(self.read()["repo"], REPO, "the control record reads")
        path = self.record_path()
        bad = {
            "no JSON": "{not json",
            "oversized": json.dumps({"repo": REPO}) + " " * 300000,
            "a malformed repository": json.dumps({**self.plant(), "repo": "acme/support!"}),
            "no written_at": json.dumps(
                {k: v for k, v in self.plant().items() if k != "written_at"}
            ),
            "a text written_at": json.dumps({**self.plant(), "written_at": "soon"}),
        }
        for name, text in bad.items():
            with self.subTest(record=name):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(self.read())

    def test_a_record_with_a_written_at_that_is_not_finite_counts_as_absent(self):
        """Drives `read_session_repo` and `stored_session_repo` over `NaN` and both infinities."""

        self.start_mount()
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(written_at=value):
                self.plant(written_at=value)
                self.assertIsNone(self.read())
                self.assertIsNone(cli.stored_session_repo(self.SESSION))

    def test_a_record_from_another_account_or_a_broken_config_reads_as_absent(self):
        """Drives `read_session_repo` in process over a record for `dana` and a config naming `lee`."""

        self.start_mount()
        self.plant()
        self.assertIsNotNone(self.read(), "the control record reads")
        (self.home / "config.json").write_text(json.dumps({"username": "lee"}), encoding="utf-8")
        self.assertIsNone(self.read(), "a record written for another account")
        (self.home / "config.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.read(), "a config.json that does not parse")
        self.plant(
            basis="file", level=None, provision=None, origin="acme/checkout", repo="acme/checkout"
        )
        self.assertIsNone(self.read(), "a file record counts as absent under it too")

    def test_a_record_older_than_7_days_counts_as_absent(self):
        """Drives `read_session_repo` and `stored_session_repo` over three ages and a lowered limit."""

        self.start_mount()
        for days, counts in ((6, True), (8, False)):
            with self.subTest(days=days):
                self.plant(age=days * DAY)
                self.assertEqual(self.read() is not None, counts)
                self.assertIsNotNone(cli.stored_session_repo(self.SESSION))
        with self.subTest(limit="lowered"):
            self.plant(age=200)
            self.assertIsNotNone(self.read())
            with mock.patch.object(cli, "SESSION_RECORD_MAX_AGE", 100):
                self.assertIsNone(self.read())
                self.assertIsNotNone(cli.stored_session_repo(self.SESSION))

    def test_a_record_written_in_the_future_counts_as_absent(self):
        """Drives `read_session_repo` over a `written_at` 61 and 59 seconds ahead."""

        self.start_mount()
        self.plant(age=-61)
        self.assertIsNone(self.read())
        self.plant(age=-59)
        self.assertIsNotNone(self.read())

    def test_the_cleanup_keeps_file_records_and_foreign_records(self):
        """Drives the start run's 30-day cleanup over four records and a block marker."""

        mount = self.start_mount()
        self.announce(mount)
        old = 31 * DAY
        kept = {
            "c125-file": {
                "basis": "file",
                "level": None,
                "provision": None,
                "repo": "acme/x",
                "origin": "acme/x",
            },
            "c125-foreign": {"origin": "acme/other"},
        }
        gone = {
            "c125-same": {},
            "c125-null": {
                "basis": "none",
                "level": None,
                "provision": None,
                "repo": None,
                "origin": None,
                "reason": "no_default",
            },
        }
        for session, fields in {**kept, **gone}.items():
            self.plant(session, age=old, **fields)
            os.utime(self.record_path(session), (time.time() - old, time.time() - old))
        marker = self.record_path("c125-same", "repo.block")
        marker.write_text("", encoding="utf-8")
        os.utime(marker, (time.time() - old, time.time() - old))
        self.start("c125-run")
        for session in kept:
            self.assertTrue(self.record_path(session).exists(), session)
        for session in gone:
            self.assertFalse(self.record_path(session).exists(), session)
        self.assertFalse(marker.exists(), "a block marker older than 30 days goes too")


class RecordWriteTests(ResolveRepoTestCase):
    def test_the_record_is_written_once_after_the_provision_answer(self):
        """Drives the start run with a probe on the `{}` call and a spy on `os.replace`."""

        seen = []

        def provision(body):
            seen.append(self.record_path().exists())
            return bound_answer()

        mount = self.start_mount({f"POST {PROVISION_PATH}": provision})
        self.announce(mount)
        calls, real = [], os.replace

        def spy(source, target, *args, **kwargs):
            calls.append(str(target))
            return real(source, target, *args, **kwargs)

        started = time.time()
        with mock.patch.object(os, "replace", spy):
            line, _ = self.start()
        self.assertEqual(seen, [False], "no record stood while the `{}` call was out")
        record = self.record()
        self.assertEqual(record["provision"], "bound")
        self.assertGreater(record["written_at"], started)
        self.assertEqual(
            [c for c in calls if c.endswith(".repo.json")],
            [str(self.record_path())],
            "the file was written once",
        )

    def test_the_origin_follows_its_four_rules(self):
        """Drives the start run over a file, an earlier record, an injected file and neither."""

        mount = self.start_mount()
        self.announce(mount)
        marker = self.project / ".semanticly"
        with self.subTest(rule="a file answer"):
            marker.write_text("acme/checkout\n", encoding="utf-8")
            self.plant("c124-1", origin="acme/old")
            line, _ = self.start("c124-1")
            self.assertEqual(self.record("c124-1")["origin"], "acme/checkout")
            marker.unlink()
        with self.subTest(rule="the earlier record"):
            self.plant("c124-2", origin="acme/old")
            self.start("c124-2")
            self.assertEqual(self.record("c124-2")["origin"], "acme/old")
        with self.subTest(rule="the injected file"):
            self.record_path("c124-3", "injected.json").parent.mkdir(parents=True, exist_ok=True)
            self.record_path("c124-3", "injected.json").write_text(
                json.dumps({"repo": "acme/docs"}), encoding="utf-8"
            )
            self.start("c124-3")
            self.assertEqual(self.record("c124-3")["origin"], "acme/docs")
        with self.subTest(rule="the default"):
            self.start("c124-4")
            self.assertEqual(self.record("c124-4")["origin"], REPO)
        with self.subTest(rule="a none answer"):
            mount.script["list_repos"] = fakes.repos_answer(ROWS, None)
            self.start("c124-5")
            self.assertIsNone(self.record("c124-5")["origin"])

    def test_a_record_that_cannot_be_deleted_ends_in_failed(self):
        """Drives the start run with `os.unlink` and `os.replace` refusing the record."""

        mount = self.start_mount(repo_token=False)
        self.announce(mount)
        self.plant()
        attempts = []
        real_unlink, real_remove, real_replace = os.unlink, os.remove, os.replace

        def refuse(real):
            def wrapper(path, *args, **kwargs):
                if str(path).endswith(".repo.json"):
                    attempts.append(str(path))
                    raise PermissionError(13, "in use")
                return real(path, *args, **kwargs)

            return wrapper

        def refuse_replace(source, target, *args, **kwargs):
            if str(target).endswith(".repo.json"):
                raise PermissionError(13, "in use")
            return real_replace(source, target, *args, **kwargs)

        with (
            mock.patch.object(os, "unlink", refuse(real_unlink)),
            mock.patch.object(os, "remove", refuse(real_remove)),
        ):
            line, err = self.start()
        self.assertEqual(len(attempts), 3, "the delete is tried three times")
        self.assertEqual(len(self.said(err)), 1, err)
        self.assertEqual(line["provision"], {"branch": None, "message": ROW_23, "status": "failed"})
        self.assertEqual((self.mints(mount), self.provisions(mount)), ([], []))
        self.assertEqual(self.tool_names(mount), ["list_repos"])
        marker = self.record_path(kind="repo.block")
        self.assertTrue(marker.exists())
        self.assertEqual(self.record()["provision"], "failed")

        stayed = self.record_path().read_bytes()
        with (
            mock.patch.object(os, "unlink", refuse(real_unlink)),
            mock.patch.object(os, "remove", refuse(real_remove)),
            mock.patch.object(os, "replace", refuse_replace),
        ):
            self.start()
        self.assertEqual(self.record_path().read_bytes(), stayed, "the earlier record stays")
        self.assertIsNone(cli.read_session_repo(self.SESSION), "the marker silences it")
        self.assertIsNotNone(cli.stored_session_repo(self.SESSION))

        self.start()
        self.assertFalse(marker.exists(), "the next start run deletes the marker")

    def test_a_record_write_that_fails_after_a_good_delete_leaves_no_record(self):
        """C-152: drives the start run over an earlier record, a good delete and a failed write."""

        mount = self.start_mount()
        self.announce(mount)
        self.plant()
        real = os.replace

        def refuse(source, target, *args, **kwargs):
            if str(target).endswith(".repo.json"):
                raise PermissionError(13, "in use")
            return real(source, target, *args, **kwargs)

        with mock.patch.object(os, "replace", refuse):
            line, err = self.start()

        self.assertFalse(self.record_path().exists(), "neither the old record nor a new one")
        self.assertFalse(self.record_path(kind="repo.block").exists(), "the delete worked")
        self.assertEqual(
            self.said(err),
            [
                "semanticly: could not write this session's record (in use), so the session "
                "sends nothing until its next session start."
            ],
        )
        self.assertEqual(line["provision"]["status"], "bound")
        self.assertNotIn(ROW_23, json.dumps(line))
        self.assertIsNone(cli.read_session_repo(self.SESSION))

    def test_clear_session_repo_deletes_the_record_and_marks_one_it_cannot_delete(self):
        """C-147: drives `clear_session_repo` as the helper calls it after a killed start run."""

        self.start_mount()
        self.plant()
        self.assertTrue(cli.clear_session_repo(self.SESSION))
        self.assertFalse(self.record_path().exists())
        self.plant()
        real_unlink = os.unlink

        def refuse(path, *args, **kwargs):
            if str(path).endswith(".repo.json"):
                raise PermissionError(13, "in use")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(os, "unlink", refuse), mock.patch.object(os, "remove", refuse):
            cli.clear_session_repo(self.SESSION)
        self.assertTrue(self.record_path(kind="repo.block").exists())
        self.assertIsNone(cli.read_session_repo(self.SESSION))

    def test_the_file_record_function_writes_what_the_start_run_writes(self):
        """Drives `record_file_session` and the start run under a file, from one earlier record."""

        self.start_mount()
        (self.project / ".semanticly").write_text("acme/checkout\n", encoding="utf-8")
        for session in ("c128-fn", "c128-run"):
            self.plant(session, origin="acme/old")
        written = cli.record_file_session("c128-fn", "acme/checkout")
        self.start("c128-run")
        by_function, by_run = self.record("c128-fn"), self.record("c128-run")
        for record in (by_function, by_run):
            record.pop("written_at")
        self.assertEqual(by_function, by_run)
        self.assertEqual(by_run["origin"], "acme/checkout")
        self.assertEqual(written["repo"], "acme/checkout")


class CapRuleTests(CliTestCase):
    """C-148: `env_cap_seconds` keeps a value from 0.1 up to the built-in and ignores the rest."""

    def test_a_cap_variable_can_only_lower_its_built_in_value(self):
        """Drives `env_cap_seconds`, the rule the start run's deadline reads."""

        for value, expected in (
            ("3", 3.0),
            ("0.1", 0.1),
            ("15", 15.0),
            ("20", 15),
            ("0.05", 15),
            ("nan", 15),
            ("inf", 15),
            ("-inf", 15),
            ("soon", 15),
            ("", 15),
        ):
            with self.subTest(value=value):
                os.environ["SEMANTICLY_TEST_CAP"] = value
                self.addCleanup(os.environ.pop, "SEMANTICLY_TEST_CAP", None)
                self.assertEqual(cli.env_cap_seconds("SEMANTICLY_TEST_CAP", 15), expected)
        os.environ.pop("SEMANTICLY_TEST_CAP")
        self.assertEqual(cli.env_cap_seconds("SEMANTICLY_TEST_CAP", 15), 15)

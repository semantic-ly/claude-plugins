"""Tests for the settings a hook reads from the CLI's module, here the capture switch.

The hooks load the CLI as a module and call `capture_setting()` before they
read a payload, so the function is called here as they call it. Each case
writes the person's `config.json` under a scratch `SEMANTICLY_HOME`.
"""

from __future__ import annotations

import json

from test_semanticly import CliTestCase, cli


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

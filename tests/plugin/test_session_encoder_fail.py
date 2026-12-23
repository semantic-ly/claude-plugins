"""A session start whose message module failed leaves no default record (§6.22, Task 7 review).

The module is replaced by a copy that exits 1 after the helper succeeded. The
session printed nothing, so the later hooks must send nothing for it.
"""

from __future__ import annotations

import json
import unittest

from proof import ORG_DEFAULT, ROWS, SESSION_MARK, TRANSCRIPT_MARK, ProofTestCase, fakes
from test_session_start import REPO


class EncoderFailureTests(ProofTestCase):
    """H-110. A message module that exits 1 leaves no default record, and a file record stays."""

    def broken_encoder(self) -> None:
        self.plugin_root = self.plugin_with({})
        (self.plugin_root / "hooks" / "session_message.py").write_text(
            "raise SystemExit(1)\n", encoding="utf-8"
        )

    def test_a_default_record_is_cleared_and_the_later_hooks_send_nothing(self):
        self.broken_encoder()
        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT, ROWS)
        self.mount.script["POST /v1/repos/acme/support/provision"] = fakes.http_answer(
            200, {"repo": REPO, "branch": "agents/dana"}
        )
        result = self.fire("session-start")
        self.assertEqual(result.stdout, "")
        self.assertTrue(self.tool_names(), "the start run never ran")
        self.assertFalse(self.record_path().exists(), "a record stands after the encoder failed")
        before = self.connections()
        for hook, event in (
            ("prompt", "UserPromptSubmit"),
            ("ingest", "PreCompact"),
            ("memory", "PreCompact"),
        ):
            self.fire(hook, event=event)
        self.assertEqual(self.connections(), before, "a later hook sent")
        self.assert_absent(TRANSCRIPT_MARK)

    def test_a_file_record_stays(self):
        """The record of a `.semanticly` session is wanted by the sweep, so a failed encoder keeps it."""

        self.broken_encoder()
        self.sign_in(repo_token=True)
        self.bind()
        self.fire("session-start")
        record = json.loads(self.record_path().read_text(encoding="utf-8"))
        self.assertEqual((record["basis"], record["origin"]), ("file", REPO))


if __name__ == "__main__":
    unittest.main()

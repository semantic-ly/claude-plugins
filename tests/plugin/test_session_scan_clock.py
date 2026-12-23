"""The scan of earlier transcripts shares the wrapper's clock (§6.22).

`session-start.sh` passes the seconds it has used to the helper, which takes
them off the scan's budget, so the whole hook ends inside its deadline.
"""

from __future__ import annotations

import json
import subprocess
import unittest

from proof import HOOKS
from test_session_default import DefaultTestCase

HELPER = HOOKS["session-start"].parent / "hook_inputs.py"
LATE = "the scan of earlier sessions ran past the hook's deadline; their sentence is left out"


class ScanClockTests(DefaultTestCase):
    def run_helper(self, used: str) -> tuple[subprocess.CompletedProcess, dict]:
        self.default()
        self.add_transcripts(2)
        result = subprocess.run(
            ["python3", str(HELPER), "session-start", "", used],
            input=self.payload_for("session-start"),
            capture_output=True,
            text=True,
            env=self.hook_env(),
            cwd=str(self.home),
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result, json.loads(result.stdout.splitlines()[2])

    def test_seconds_the_wrapper_has_used_come_off_the_scans_budget(self):
        """With 24 of 25 seconds used the scan has no time left, and says so in one line."""

        result, context = self.run_helper("24")
        self.assertEqual((context["earlier"], context["first_session"]), (0, False))
        self.assertEqual(result.stderr.splitlines()[-1], LATE)

    def test_a_wrapper_with_time_in_hand_leaves_the_scan_whole(self):
        result, context = self.run_helper("1")
        self.assertEqual(context["earlier"], 3)
        self.assertNotIn(LATE, result.stderr)


if __name__ == "__main__":
    unittest.main()

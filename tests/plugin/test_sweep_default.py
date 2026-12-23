"""The sweep under a default (§6.42, §6.43, §5.24).

Each test runs the real `sweep.sh` as a subprocess against the real bundled
CLI and `fakes.FakeMount`. The sweep reads the record session start leaves, so
a test plants one as a start run writes it, or runs `session-start.sh` for
real. The assertions that the sweep sends nothing read the mount's own list of
requests and connections.

The earlier transcripts of the project are the files beside the payload's
`transcript_path`: the session's own transcript, and `earlier.jsonl`. A test
that needs more adds files to `self.store`.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import unittest

from proof import (
    HOOKS,
    ORG_DEFAULT,
    ROWS,
    SESSION_MARK,
    ProofTestCase,
    fakes,
)
from strings import (
    ROW_17,
    ROW_18,
    ROW_23,
    ROW_24,
    ROW_27,
    logged,
)
from test_session_start import COWORK_PROJECT_DIR, REPO, cli

OTHER = "acme/other"
WAIT = "waits for the sweep reader (Task 9)"


def rows_at(level: str) -> list[dict]:
    return [{**ROWS[0], "level": level}, ROWS[1]]


class SweepCase(ProofTestCase):
    def serve(self, resolved=ORG_DEFAULT, rows=None) -> None:
        super().serve(resolved, rows)
        self.mount.script["POST /v1/repos/acme/support/provision"] = fakes.http_answer(
            200, {"repo": REPO, "branch": "agents/dana"}
        )

    def ready(self, *, level: str = "write", announced: bool = True, **record) -> None:
        self.sign_in(repo_token=True)
        if announced:
            self.announce(variant="read" if level == "read" else "write")
        self.serve(ORG_DEFAULT, rows_at(level))
        self.plant_record(level=level, **record)

    def other_record(self, stem: str, **fields) -> None:
        record = {
            "account": f"dana@{self.host()}",
            "basis": "org_default",
            "level": "write",
            "origin": REPO,
            "provision": "bound",
            "reason": None,
            "repo": REPO,
            "written_at": time.time(),
            **fields,
        }
        path = self.sem / "checkpoints" / f"{stem}.repo.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")

    def injected_for(self, stem: str, repo: str) -> None:
        path = self.sem / "checkpoints" / f"{stem}.injected.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"repo": repo, "level": "write", "standing": [], "fact_ids": []}),
            encoding="utf-8",
        )

    def refs(self, kind: str = "post") -> list[str]:
        """The session refs the mount received, for a cursor read or for a post."""

        found = []
        for call in self.tool_calls():
            arguments = call["arguments"]
            if call["name"] == "ingest" and (("slice" in arguments) == (kind == "post")):
                found.append(arguments["session_ref"])
        return found

    def swept_nothing(self, line: str | None, message: str = "") -> None:
        before = self.connections()
        result = self.fire("sweep")
        self.assertEqual(result.stdout, "", message)
        self.assertEqual(self.connections(), before, f"the sweep sent: {message or WAIT}")
        self.assertEqual(result.stderr, line or "", message or WAIT)


class SweepUploadTests(SweepCase):
    def test_the_sweep_uploads_this_projects_earlier_transcripts_to_the_default(self):
        """Each earlier transcript's tail goes to the default, and the sweep reads no `list_repos`."""

        self.ready()
        self.fire("sweep")
        self.assertIn("earlier", self.refs(), WAIT)
        self.assertNotIn("list_repos", self.tool_names())

    def test_the_sweep_acts_on_session_starts_record_alone(self):
        """A `none` record, a `file` record with no file and no record end the sweep with no request."""

        log, _ = self.argv_recorder()
        none = dict(
            basis="none", level=None, provision=None, repo=None, origin=None, reason="no_default"
        )
        for name, fields in (
            ("a none record", none),
            (
                "a file record with no file",
                dict(
                    basis="file",
                    level=None,
                    provision=None,
                    repo="acme/checkout",
                    origin="acme/checkout",
                ),
            ),
            ("no record", None),
        ):
            with self.subTest(record=name):
                self.reset()
                log, _ = self.argv_recorder()
                self.sign_in(repo_token=True)
                self.announce()
                self.serve(ORG_DEFAULT)
                if fields:
                    self.plant_record(**fields)
                self.fire("sweep")
                self.nothing_sent()
                self.assertEqual(
                    [e for e in self.logged(log) if e["argv"][:1] == ["resolve-repo"]],
                    [],
                    "the sweep started a lookup child",
                )

    def nothing_sent(self) -> None:
        self.assertEqual(self.mount.requests, [], WAIT)

    def test_the_sweep_uploads_when_session_start_finished_first(self):
        """Session start runs to its end, then the sweep starts, finds the record and posts."""

        self.sign_in(repo_token=True)
        self.announce()
        self.serve(ORG_DEFAULT)
        self.fire("session-start")
        before = len(self.tool_calls())
        self.fire("sweep")
        later = self.tool_calls()[before:]
        self.assertNotIn("list_repos", [c["name"] for c in later])
        self.assertIn(
            "earlier",
            [
                c["arguments"]["session_ref"]
                for c in later
                if c["name"] == "ingest" and "slice" in c["arguments"]
            ],
            WAIT,
        )

    def test_the_sweep_accepts_a_record_no_older_than_its_start_minus_30_seconds(self):
        """A 60-second-old record is not acted on, and a record written during the wait is."""

        self.ready(written_at=time.time() - 60)
        self.swept_nothing(logged(ROW_23, "sweep"))
        self.assertEqual(self.mount.requests, [])

        self.reset()
        self.ready(written_at=time.time() - 60)
        self._payload = self.payload_for("sweep")
        child = subprocess.Popen(
            [str(HOOKS["sweep"])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.home),
            env=self.hook_env(SEMANTICLY_SWEEP_WAIT="6"),
        )
        threading.Timer(1.0, self.plant_record).start()
        stdout, stderr = child.communicate(self._payload, timeout=30)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertIn("earlier", self.refs(), "a record written during the wait was not acted on")

    def test_the_sweep_ignores_a_record_10_seconds_old_and_accepts_one_1_second_old(self):
        """H-114: the record window is short, and row 23 names the wait the sweep used."""

        self.ready(written_at=time.time() - 10)
        self.swept_nothing(logged(ROW_23, "sweep", seconds=2))
        self.assertEqual(self.mount.requests, [])

        self.reset()
        self.ready(written_at=time.time() - 1)
        self.fire("sweep")
        self.assertIn("earlier", self.refs(), "a record 1 second old was not acted on")

    def test_the_sweep_waits_while_the_branch_is_pending(self):
        self.ready(provision="pending")
        self.swept_nothing(None)
        self.assertEqual(self.mount.requests, [])


class SweepGateTests(SweepCase):
    def test_the_sweep_sends_nothing_under_a_record_that_reads_unannounced(self):
        """Row 17 and no post, even with an entry planted after. A later session start turns it on."""

        self.ready(announced=False, provision="unannounced")
        self.announce()
        self.swept_nothing(logged(ROW_17, "sweep"))
        self.assertEqual(self.mount.requests, [])
        self.fire("session-start", source="compact")
        record = json.loads(self.record_path().read_text(encoding="utf-8"))
        self.assertEqual(record["provision"], "bound")
        self.fire("sweep")
        self.assertIn("earlier", self.refs(), WAIT)

    def test_the_sweep_waits_for_a_default_that_was_never_shown(self):
        """The hook checks the announced entry before it starts the CLI's sweep."""

        log, _ = self.argv_recorder()
        self.ready(announced=False)
        self.swept_nothing(logged(ROW_17, "sweep"))
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(
            [e for e in self.logged(log) if e["argv"][:1] == ["ingest"]],
            [],
            "the CLI's sweep started with no announced entry",
        )

    def test_the_sweep_never_mints_and_never_provisions(self):
        """With a `no_token` record the sweep, `ingest.sh` and `memory.sh` start no CLI process."""

        log, _ = self.argv_recorder()
        self.ready(provision="no_token")
        for hook in ("sweep", "ingest", "memory"):
            result = self.fire(hook)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr, logged(ROW_27, hook), hook)
        self.assertEqual(self.mount.requests, [])
        self.assertEqual(self.logged(log), [], "a CLI process started")

    def test_a_sweep_and_a_session_start_at_once_never_upload_under_an_unannounced_default(self):
        """Five concurrent pairs each end with no post, one `list_repos` and an `unannounced` record."""

        for n in range(5):
            with self.subTest(pair=n):
                self.reset()
                self.sign_in(repo_token=True)
                self.serve(ORG_DEFAULT)
                self.run_together("session-start", "sweep")
                self.assertEqual(self.refs(), [], "a post left under an unannounced default")
                self.assertEqual(self.tool_names(), ["list_repos"], WAIT)
                record = json.loads(self.record_path().read_text(encoding="utf-8"))
                self.assertEqual(record["provision"], "unannounced")

    def test_the_capture_hooks_send_nothing_while_the_branch_failed(self):
        """H-87 for `sweep.sh`: no connection and row 24."""

        self.ready(provision="failed")
        self.swept_nothing(logged(ROW_24, "sweep"))
        self.assertEqual(self.mount.requests, [])

    def test_capture_off_stops_the_sweep(self):
        """H-91 for `sweep.sh`: no request and no output, under a file, a default and Cowork."""

        for source in ("a file", "a default", "Cowork"):
            with self.subTest(source=source):
                self.reset()
                self.ready()
                (self.sem / "config.json").write_text(
                    json.dumps({"username": "dana", "capture": False}), encoding="utf-8"
                )
                env = {}
                if source == "a file":
                    self.bind()
                elif source == "Cowork":
                    env["CLAUDE_PROJECT_DIR"] = COWORK_PROJECT_DIR
                result = self.fire("sweep", **env)
                self.assertEqual((result.stdout, result.stderr), ("", ""), source)
                self.assertEqual(
                    self.mount.requests, [], f"{source}: the sweep sent with capture off"
                )
                self.assertEqual(self.connections(), 0)

    def test_a_reader_is_not_swept(self):
        """H-113: a record at `read` logs row 18 and sends nothing."""

        self.ready(level="read")
        self.swept_nothing(logged(ROW_18, "sweep"))
        self.assertEqual(self.mount.requests, [])


class ForeignTests(SweepCase):
    def test_a_session_that_ran_under_another_repository_is_never_swept_to_the_default(self):
        """No cursor read and no post for a foreign transcript, whatever its trace."""

        for stem in ("f1", "d1", "i1", "bare"):
            self.write_transcript(self.store / f"{stem}.jsonl", f"{stem}u")
        self.ready()
        self.other_record(
            "f1",
            basis="file",
            level=None,
            provision=None,
            repo="acme/checkout",
            origin="acme/checkout",
        )
        self.other_record("d1", repo=OTHER, origin=OTHER)
        self.injected_for("i1", OTHER)
        self.fire("sweep")
        seen = set(self.refs("post") + self.refs("read"))
        self.assertFalse(
            seen & {"f1", "d1", "i1"}, f"a foreign transcript reached the mount: {seen}"
        )
        self.assertNotIn("bare", seen, "a bare transcript beside foreign ones was uploaded")
        self.assertNotEqual(self.mount.requests, [], f"the sweep never ran: {WAIT}")

        with self.subTest(directory="nothing foreign"):
            self.reset()
            self.write_transcript(self.store / "bare.jsonl", "bareu")
            self.ready()
            self.fire("sweep")
            self.assertIn("bare", self.refs("post"), WAIT)


if __name__ == "__main__":
    unittest.main()

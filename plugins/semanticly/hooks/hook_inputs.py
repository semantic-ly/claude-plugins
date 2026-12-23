#!/usr/bin/env python3
"""Print what a session-start or capture hook reads before it calls the CLI.

Usage: hook_inputs.py HOOK [COWORK] < PAYLOAD
       hook_inputs.py session-start COWORK SECONDS_USED < PAYLOAD
       hook_inputs.py cap NAME BUILT_IN
       hook_inputs.py run SECONDS CLI_ARG...
       hook_inputs.py clear SESSION

HOOK names the hook. COWORK is `1` under Cowork's project dir and empty
elsewhere, and only `ingest` reads it. On success the script exits 0 and
prints the hook's fields, one per line.

- session-start: the repository, the session id, then one JSON context line
- sweep: the repository, then the transcript's directory
- ingest: the session id, the transcript path, then the repository
- memory: the session id, the memory directory, then the repository

The repository is empty when no `.semanticly` binds the project. Under Cowork
`ingest` leaves it empty, because a Cowork task names its repository in a
recall and `session_repo.py` reads it from the transcript.

Session start also leaves the repository empty when the answer is `none`, a
default that `login` has not announced, or a failed branch. Its context line
then carries the answer for `session_message.py`, and the hook's one log line
goes to stderr.

`cap` prints the seconds that environment variable NAME sets, never above
BUILT_IN. `run` starts the bundled CLI with CLI_ARG... and ends it after
SECONDS, passing its stdout and stderr on. `clear` deletes the record of a
session whose start printed nothing, and keeps a `file` record.

`ingest` and `memory` exit EXIT_OFF when `"capture"` is false in
`config.json`, before they read the payload. Under a default they read the
session record through `locate` and leave the repository empty when the
record says to send nothing.

It exits EXIT_STOP with one reason on stderr when the hook should call
nothing. Every hook's Python loads the bundled CLI through `load_cli`, so a
CLI that does not load costs one log line and never a traceback.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

sys.dont_write_bytecode = True

# Windows ends each printed line with a carriage return, which the hook's
# shell would keep as part of the field. Every hook script imports this
# module, so the rule is set once here.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(newline="\n")

CLI_PATH = Path(__file__).resolve().parents[1] / "scripts" / "semanticly"

# The hooks read these codes. Any other failure is a crash. EXIT_OFF is the
# capture switch, which ends the hook in silence.
EXIT_STOP = 3
EXIT_OFF = 4

# The sweep polls for session start's record every SWEEP_POLL_SECONDS, for
# SWEEP_WAIT seconds at most, and accepts one written no earlier than its own
# start less SWEEP_FRESH_SECONDS.
SWEEP_WAIT = 20.0
SWEEP_POLL_SECONDS = 0.25
SWEEP_FRESH_SECONDS = 5.0

# The cap on the recall when the wrapper's seconds are no usable number.
RUN_FALLBACK_SECONDS = 1.0

# The session-start hook's deadline, the value `session-start.sh` holds in its
# own HOOK_DEADLINE. The scan of earlier transcripts ends SCAN_MARGIN seconds
# before it, which leaves the recall its floor and covers the helper's start.
HOOK_DEADLINE = 25.0
SCAN_MARGIN = 2.0
SCAN_LATE = "the scan of earlier sessions ran past the hook's deadline; their sentence is left out"

# What the run's `reason` becomes. The wrapper never sees the run's word.
WHY = {
    "no_default": "no_default",
    "basis_not_default": "not_default",
    "not_signed_in": "signed_out",
    "old_server": "old_server",
    "default_unusable": "unusable",
    "unavailable": "lookup_failed",
}

# The §6.82 log row for each answer that sends nothing, by the answer's `row`.
# The placeholders are `{detail}`, `{repo}` and `{seconds}`.
NEITHER = "no .semanticly at or above the project and no organization default; nothing recalled"
LOOKUP = "the organization default could not be looked up ({detail}); nothing recalled"
LOG_ROWS = {
    "no_default": NEITHER,
    "not_default": NEITHER,
    "old_server": NEITHER,
    "signed_out": (
        "no .semanticly at or above the project, and no sign-in to look up a default; "
        "nothing recalled"
    ),
    "unusable": LOOKUP,
    "lookup_failed": LOOKUP,
    "lookup_killed": LOOKUP,
    "unannounced": (
        "the organization default waits for `semanticly login` in a terminal on this "
        "machine; nothing recalled"
    ),
    "failed": "no branch could be confirmed for this connection on `{repo}`; nothing recalled",
    "no_session": "the hook payload named no session; nothing recalled",
    "read": "this session holds `read` on `{repo}`; nothing captured",
    "foreign": "this session started under another repository than `{repo}`; nothing captured",
    "no_token": "this machine holds no token for `{repo}`; nothing captured",
    "no_token_held": (
        "session start found no usable token for `{repo}` on this machine; nothing captured"
    ),
    "no_fresh_record": (
        "session start left no fresh record for this session within {seconds} "
        "seconds; nothing swept"
    ),
    "aged": (
        "this session's record is more than 7 days old, so nothing is sent until its next "
        "session start; nothing recalled"
    ),
}

# Rows that end `nothing recalled` in the prompt hook and `nothing captured`
# in a capture hook (§6.82).
BY_HOOK_ROWS = (
    "no_default",
    "not_default",
    "old_server",
    "signed_out",
    "unusable",
    "lookup_failed",
    "lookup_killed",
    "failed",
    "unannounced",
    "aged",
)
LOOKUP_DETAIL = {
    "unusable": "the default it named cannot be used",
    "lookup_failed": "the lookup got no answer",
    "lookup_killed": "the lookup did not finish",
}
RECALL_LATE = "the recall did not finish inside the hook's deadline; the session starts without it"


class Stop(Exception):
    """A reason the hook calls nothing, worded for the hook log."""


class Off(Exception):
    """Capture is off, so the hook ends in silence, or with the setting's one note."""


def load_cli():
    """The bundled CLI as a module. A CLI that does not load raises Stop."""

    try:
        loader = SourceFileLoader("semanticly_cli", str(CLI_PATH))
        module = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(module)
    except Exception as exc:
        detail = (str(exc).splitlines() or [""])[0]
        raise Stop(
            f"the bundled CLI did not load ({type(exc).__name__}: {detail}); the hook did nothing"
        ) from exc
    return module


def read_payload(raw: str, keys: tuple[str, ...]) -> dict[str, str]:
    """Each of `keys` from the hook payload, stripped, or "" when absent."""

    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        payload = {}
    return {key: str(payload.get(key) or "").strip() for key in keys}


def bound_repo(cli) -> str:
    """The repository the project's `.semanticly` names, or "" when none does.

    The lookup and the file's rule are the CLI's own, so a malformed file is
    refused as the CLI refuses it and its content never reaches an argv.
    """

    try:
        marker = cli.find_semanticly(cli.project_root())
        return cli.read_semanticly(marker) if marker else ""
    except cli.CliError as exc:
        raise Stop(str(exc)) from exc


def require_session_and_transcript(payload: dict[str, str]) -> None:
    if not payload["session_id"] or not payload["transcript_path"]:
        raise Stop("the hook payload named no session and transcript; nothing captured")


def cap_seconds(name: str, built_in: float, cli=None) -> float:
    """The cap in seconds that environment variable `name` sets, by the CLI's own rule."""

    return (cli or load_cli()).env_cap_seconds(name, built_in)


def last_line(text: str) -> str:
    """The last non-blank line of `text`, without the CLI's `semanticly: ` lead."""

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    line = lines[-1] if lines else ""
    return line[len("semanticly: ") :] if line.startswith("semanticly: ") else line


def run_cli(args: list[str], seconds: float):
    """The bundled CLI's `(exit code, stdout, stderr)`, with the code None once it is killed.

    The child runs as `sys.executable` and the CLI path, never through the
    CLI's `#!/bin/sh` line. A killed child's output is dropped. A child that
    cannot start counts as killed.
    """

    try:
        child = subprocess.Popen(
            [sys.executable, str(CLI_PATH), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return None, b"", b""
    try:
        out, err = child.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        return None, b"", b""
    return child.returncode, out, err


def json_line(data: bytes):
    """The JSON object on the last non-blank line of `data`, or None."""

    lines = [line for line in data.decode("utf-8", "replace").splitlines() if line.strip()]
    try:
        found = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def answer_for(row: str = "", **fields) -> dict:
    """An answer that sends nothing. `row` names its log row, and the fields override the rest."""

    return {
        "repo": "",
        "send": False,
        "basis": "none",
        "level": "",
        "foreign": False,
        "why": row,
        "provision": None,
        "row": row,
        "note": "",
        "token_held": None,
        **fields,
    }


def start_answer(cli, found: dict) -> dict | None:
    """What the start run's JSON line allows, or None when the line is no usable answer.

    Only a `file` or default basis with a repository that fits the CLI's
    rule names one. A default sends only when `announced` is true and the
    branch did not fail.
    """

    basis, repo = found.get("basis"), found.get("repo")
    if basis == "none":
        return answer_for(WHY.get(found.get("reason"), "lookup_failed"))
    if (
        basis not in ("file", *cli.DEFAULT_BASES)
        or not isinstance(repo, str)
        or not cli.REPO_RULE.fullmatch(repo)
    ):
        return None
    provision = found.get("provision") if isinstance(found.get("provision"), dict) else None
    origin = found.get("origin")
    answer = answer_for(
        repo=repo,
        send=True,
        basis=basis,
        provision=provision,
        level=found.get("level") if found.get("level") in cli.LEVELS else "",
        foreign=basis != "file" and isinstance(origin, str) and origin != repo,
        token_held=found.get("token_held") if isinstance(found.get("token_held"), bool) else None,
    )
    if basis == "file":
        return answer
    if found.get("announced") is not True or (provision or {}).get("status") == "unannounced":
        answer.update(
            send=False,
            row="unannounced",
            provision={"branch": None, "message": None, "status": "unannounced"},
        )
    elif (provision or {}).get("status") == "failed":
        answer.update(send=False, row="failed")
    return answer


def locate(cli, session: str, mode: str, began: float = 0.0) -> dict:
    """Which repository applies, on what basis and at what level, as a dict.

    `start` mode reads `.semanticly` in process, and a file ends the lookup
    with the `file` record written in process. With no file it runs the start
    run of §5.52 as a child and takes its answer from the JSON line. A child
    that passes its cap, exits with any code but 0 and 2, or prints no usable
    line is a kill. The helper then deletes the session's record and hands on
    basis `none` with `why` `lookup_killed`. An exit of 2 deletes the record
    and raises Stop. A failure of the helper after the run deletes it too, so
    a session whose start printed nothing sends nothing.

    `prompt` and `capture` modes start no child and send nothing. A live
    `.semanticly` answers first. Otherwise only the session's record answers
    (`locate_record`). `sweep` mode answers the same way, after it polls for
    a record that session start wrote no earlier than `began` less 5
    seconds (`locate_sweep`).

    The dict holds `repo`, `send`, `basis`, `level`, `foreign`, `why`,
    `provision`, `row`, which names the log row, and `note`, the last line
    the child or an in-process call wrote. `send` is false for `none`, for a
    default that `login` has not announced and for a failed branch. The
    answer's `repo` is then still the default's name, and nothing is sent to it.
    """

    if mode in ("prompt", "capture"):
        with contextlib.redirect_stderr(io.StringIO()):
            return locate_record(cli, session, mode)
    if mode == "sweep":
        with contextlib.redirect_stderr(io.StringIO()):
            return locate_sweep(cli, session, began)
    if mode != "start":
        raise ValueError(f"locate has no {mode!r} mode")
    caught = io.StringIO()
    with contextlib.redirect_stderr(caught):
        # `bound_repo` and `record_file_session` run here with no time bound.
        # `bound_repo` walks up the project path and reads one file of at most
        # SEMANTICLY_FILE_MAX_BYTES. `record_file_session` reads, deletes and
        # writes the session's one small record. Neither grows with the
        # machine's history, and a worker thread to cut them short could write
        # a record after the hook moved on. `context_line` bounds the scan,
        # the one step that grows.

        repo = bound_repo(cli)
        if repo:
            if session:
                cli.record_file_session(session, repo)
            answer = answer_for(
                "" if session else "no_session", repo=repo, send=True, basis="file", why=""
            )
        elif session:
            answer = start_lookup(cli, session)
        else:
            answer = answer_for("no_session", why="signed_out")
    return {**answer, "note": answer["note"] or last_line(caught.getvalue())}


def neither(mode: str, record: dict | None) -> dict:
    """The answer for no source. Only the prompt hook logs, and only for a `none` record.

    The row follows the record's `reason`: `not_signed_in` is row 15, a lookup
    that did not answer is row 16, and any other reason is row 14. With no
    record, a `file` record or a capture hook the hook says nothing, and no
    keychain is read.
    """

    if mode != "prompt" or record is None or record.get("basis") != "none":
        return answer_for()
    reason = record.get("reason")
    if reason in WHY:
        return answer_for(WHY[reason])
    return answer_for("lookup_killed" if reason == "lookup_killed" else "no_default")


def locate_record(cli, session: str, mode: str) -> dict:
    """The answer of the `.semanticly` file, else of session start's record.

    A default answers only when the record passes the allow-list of §6.12.
    The record is the one `cli.read_session_repo` returns, so another
    account, a block marker, a malformed file and an age over 7 days leave
    none. A capture hook adds the rows of §6.41. Rows are checked in the order
    unannounced, failed, then the capture rows.
    """

    repo = bound_repo(cli)
    if repo:
        return answer_for(repo=repo, send=True, basis="file")
    record = cli.read_session_repo(session) if session else None
    if record is None:
        stored = cli.stored_session_repo(session) if session else None
        if (
            stored
            and stored.get("basis") in cli.DEFAULT_BASES
            and time.time() - stored["written_at"] > cli.SESSION_RECORD_MAX_AGE
        ):
            return answer_for("aged")
        return neither(mode, None)
    return decide(cli, record, mode)


def decide(cli, record: dict, mode: str) -> dict:
    """The answer a session record gives a hook, by the rules of §6.12, §6.41 and §6.43.

    Rows are checked in the order unannounced, failed, then the rows of a
    capture hook or the sweep. Those are read, foreign, `no_token_held`,
    `no_token` and pending. A sweep passes a foreign session on, because the
    CLI passes over its transcript. Only a `token_held` of false holds a
    capture back. True, null and no key send as before.
    """

    repo = record.get("repo")
    if (
        record.get("basis") not in cli.DEFAULT_BASES
        or not isinstance(repo, str)
        or not cli.REPO_RULE.fullmatch(repo)
    ):
        return neither(mode, record)
    level, provision = record.get("level"), record.get("provision")
    answer = answer_for(
        repo=repo,
        send=False,
        basis=record["basis"],
        level=level if level in cli.LEVELS else "",
        foreign=record.get("origin") != repo,
        token_held=record.get("token_held"),
        provision={"branch": None, "message": None, "status": provision},
    )
    if provision == "unannounced" or cli.announced_entry(repo, level) is None:
        answer["row"] = "unannounced"
    elif provision == "failed":
        answer["row"] = "failed"
    elif mode in ("capture", "sweep"):
        if answer["level"] not in ("write", "admin"):
            answer["row"] = "read"
        elif answer["foreign"] and mode == "capture":
            answer["row"] = "foreign"
        elif record.get("token_held") is False:
            answer["row"] = "no_token_held"
        elif provision == "no_token":
            answer["row"] = "no_token"
        elif provision != "pending":
            answer["send"] = True
    else:
        answer["send"] = True
    return answer


def locate_sweep(cli, session: str, began: float) -> dict:
    """The sweep's answer. A file answers at once, else the first fresh record does.

    The sweep polls the record every 0.25 seconds for up to
    `SEMANTICLY_SWEEP_WAIT` seconds, 20 by default. A record is fresh when its
    `written_at` is no older than `began` less SWEEP_FRESH_SECONDS, so the
    sweep and session start may begin in either order. When the wait runs out
    the answer is row 23 and nothing is swept.
    """

    repo = bound_repo(cli)
    if repo:
        return answer_for(repo=repo, send=True, basis="file")
    if not session:
        return answer_for()
    wait = cap_seconds("SEMANTICLY_SWEEP_WAIT", SWEEP_WAIT, cli)
    deadline = time.monotonic() + wait
    while True:
        record = cli.read_session_repo(session)
        if record is not None and record["written_at"] >= began - SWEEP_FRESH_SECONDS:
            return decide(cli, record, "sweep")
        if time.monotonic() >= deadline:
            return answer_for("no_fresh_record", wait=wait)
        time.sleep(SWEEP_POLL_SECONDS)


def clear_record(cli, session: str) -> None:
    """Delete the session's record, so a start that failed leaves a session that sends nothing."""

    with contextlib.redirect_stderr(io.StringIO()):
        cli.clear_session_repo(session)


def start_lookup(cli, session: str) -> dict:
    cap = cap_seconds("SEMANTICLY_START_CAP", cli.START_CAP, cli)
    code, out, err = run_cli(["resolve-repo", f"--session={session}"], cap)
    said = last_line(err.decode("utf-8", "replace"))
    if code == 2:
        clear_record(cli, session)
        raise Stop(said or "the lookup was refused")
    try:
        found = json_line(out) if code == 0 else None
        answer = start_answer(cli, found) if found is not None else None
    except Exception as exc:
        clear_record(cli, session)
        raise Stop(helper_failed(exc)) from exc
    if answer is None:
        clear_record(cli, session)
        answer = answer_for("lookup_killed")
    return {**answer, "note": said}


def helper_failed(exc: Exception) -> str:
    return f"the hook's helper failed ({type(exc).__name__}); nothing recalled"


def log_line(answer: dict, mode: str = "start") -> str:
    """The one stderr line of a mode, the helper's row joined with the child's line."""

    row = answer["row"]
    text = LOG_ROWS.get(row, "").format(
        detail=LOOKUP_DETAIL.get(row, ""),
        repo=answer["repo"],
        seconds=format(answer.get("wait", 0), "g"),
    )
    if mode == "capture" and row in BY_HOOK_ROWS:
        text = text.replace("nothing recalled", "nothing captured")
    if mode == "sweep":
        text = text.replace("nothing recalled", "nothing swept").replace(
            "nothing captured", "nothing swept"
        )
    return "; ".join(part for part in (text, answer["note"]) if part)


def transcripts_beside(transcript: str, until: float = float("inf")) -> list[Path] | None:
    """The other `*.jsonl` files in the directory of the payload's `transcript_path`.

    None means `time.monotonic()` passed `until` before the listing ended.
    """

    if not transcript:
        return []
    own = Path(transcript)
    found = []
    try:
        for path in own.parent.glob("*.jsonl"):
            if time.monotonic() > until:
                return None
            if path.name != own.name:
                found.append(path)
    except OSError:
        return []
    return found


def first_session(cli, others: list[Path], repo: str, until: float = float("inf")) -> bool | None:
    """Whether no other transcript's record names a default session that uploaded to `repo`.

    An `unannounced` record uploaded nothing, so it does not count. None means
    `time.monotonic()` passed `until` before the scan ended.
    """

    for path in others:
        if time.monotonic() > until:
            return None
        record = cli.stored_session_repo(path.stem)
        if (
            record
            and record.get("basis") in cli.DEFAULT_BASES
            and record.get("repo") == repo
            and record.get("provision") != "unannounced"
        ):
            return False
    return True


def context_line(cli, answer: dict, transcript: str, until: float = float("inf")) -> str:
    """The one JSON line `session_message.py` reads, with the fields of §6.13 and no other."""

    # The scan of earlier transcripts ends at `until`, on the `time.monotonic()`
    # clock. A scan that ends early leaves `earlier` at 0, so the sentence that
    # counts them is left out, and it writes one line to stderr.

    basis, repo = answer["basis"], answer["repo"]
    status = (answer["provision"] or {}).get("status")
    uploads_possible = basis in cli.DEFAULT_BASES and status not in ("failed", "unannounced")
    others = transcripts_beside(transcript, until) if uploads_possible else []
    first = first_session(cli, others, repo, until) if others else False
    if others is None or first is None:
        print(SCAN_LATE, file=sys.stderr)
        others, first = [], False
    return json.dumps(
        {
            "basis": basis,
            "capture": cli.capture_setting()[0],
            "earlier": len(others),
            "first_session": first,
            "foreign": answer["foreign"],
            "level": answer["level"],
            "phrase": cli.default_phrase(basis, repo),
            "prompt_recall": cli.prompt_recall_setting()[0],
            "provision": answer["provision"],
            "repo": repo,
            "token_held": answer.get("token_held"),
            "why": answer["why"],
        },
        sort_keys=True,
    )


def session_start(raw: str, cowork: bool, used: float = 0.0) -> list[str]:
    """The reader of session start. `used` is the seconds the wrapper had spent when it called.

    The scan of earlier transcripts ends SCAN_MARGIN seconds before the
    hook's deadline on the wrapper's clock, so `used` comes off its budget.
    """

    began = time.monotonic()
    payload = read_payload(raw, ("session_id", "transcript_path"))
    cli = load_cli()
    until = began + cap_seconds("SEMANTICLY_HOOK_DEADLINE", HOOK_DEADLINE, cli) - SCAN_MARGIN - used
    answer = locate(cli, payload["session_id"], "start")
    caught = io.StringIO()
    try:
        with contextlib.redirect_stderr(caught):
            context = context_line(cli, answer, payload["transcript_path"], until)
    except Exception as exc:
        if payload["session_id"] and answer["basis"] != "file":
            clear_record(cli, payload["session_id"])
        raise Stop(helper_failed(exc)) from exc
    line = log_line(answer) or last_line(caught.getvalue())
    if line:
        print(line, file=sys.stderr)
    return [answer["repo"] if answer["send"] else "", payload["session_id"], context]


def sweep(raw: str, cowork: bool) -> list[str]:
    """The repository, the transcript's directory, `under-default` or empty, then the session id.

    `"capture": false` ends the hook first. A repository from a `.semanticly`
    file sweeps as it always did. One from a record sweeps under the default.
    """

    began = time.time()
    cli = capture_cli()
    payload = read_payload(raw, ("session_id", "transcript_path"))
    transcript = payload["transcript_path"]
    answer = locate(cli, payload["session_id"], "sweep", began)
    if not answer["send"]:
        line = log_line(answer, "sweep")
        if line:
            raise Stop(line)
    under = "under-default" if answer["send"] and answer["basis"] != "file" else ""
    return [
        answer["repo"] if answer["send"] else "",
        os.path.dirname(transcript) if transcript else "",
        under,
        payload["session_id"],
    ]


def capture_cli():
    """The loaded CLI, once `"capture"` is on. Off raises Off, with the setting's note if it has one."""

    cli = load_cli()
    on, typo = cli.capture_setting()
    if not on:
        raise Off(typo)
    return cli


def captured_repo(cli, session: str) -> str:
    """The repository a capture hook uploads to, or "" for silence. A row ends the hook with Stop."""

    answer = locate(cli, session, "capture")
    if answer["send"]:
        return answer["repo"]
    line = log_line(answer, "capture")
    if line:
        raise Stop(line)
    return ""


def ingest(raw: str, cowork: bool) -> list[str]:
    cli = capture_cli()
    payload = read_payload(raw, ("session_id", "transcript_path"))
    require_session_and_transcript(payload)
    repo = "" if cowork else captured_repo(cli, payload["session_id"])
    return [payload["session_id"], payload["transcript_path"], repo]


def memory(raw: str, cowork: bool) -> list[str]:
    cli = capture_cli()
    payload = read_payload(raw, ("session_id", "transcript_path"))
    require_session_and_transcript(payload)
    repo = captured_repo(cli, payload["session_id"])
    directory = os.path.join(os.path.dirname(payload["transcript_path"]), "memory")
    return [payload["session_id"], directory, repo]


HOOKS = {"session-start": session_start, "sweep": sweep, "ingest": ingest, "memory": memory}


def cap(argv: list[str]) -> int:
    """Print the seconds environment variable NAME sets, never above BUILT_IN."""

    try:
        built_in = float(argv[3])
        print(format(cap_seconds(argv[2], built_in), "g"))
    except (IndexError, ValueError):
        print("usage: hook_inputs.py cap NAME BUILT_IN", file=sys.stderr)
        return 2
    return 0


def run(argv: list[str]) -> int:
    """Run the bundled CLI for at most SECONDS and pass its output on.

    A CLI that passes the cap is killed. It leaves the answer `{}`, which is
    an answer with no standing line, and one log line.
    """

    try:
        seconds = float(argv[2])
    except (IndexError, ValueError):
        seconds = RUN_FALLBACK_SECONDS
    if not 0 < seconds < float("inf"):
        seconds = RUN_FALLBACK_SECONDS
    code, out, err = run_cli(argv[3:], seconds)
    if code is None:
        print(RECALL_LATE, file=sys.stderr)
        print("{}")
        return 0
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(err)
    sys.stderr.buffer.flush()
    return 0


def clear(argv: list[str]) -> int:
    """Delete the record of a session whose start printed nothing, unless it is a `file` record.

    A `file` record stays, because the sweep reads it to know the session ran
    under a file.
    """

    cli = load_cli()
    session = argv[2] if len(argv) > 2 else ""
    record = cli.stored_session_repo(session) if session else None
    if session and (record is None or record.get("basis") != "file"):
        clear_record(cli, session)
    return 0


def seconds_used(args: list[str]) -> float:
    """The seconds the wrapper reports it has used, or 0 when it reports none."""

    try:
        used = float(args[0])
    except (IndexError, ValueError):
        return 0.0
    return used if 0 <= used < float("inf") else 0.0


def main(argv: list[str]) -> int:
    name = argv[1] if len(argv) > 1 else ""
    try:
        if name == "cap":
            return cap(argv)
        if name == "run":
            return run(argv)
        if name == "clear":
            return clear(argv)
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    reader = HOOKS.get(name)
    if reader is None:
        print(f"usage: hook_inputs.py {{{','.join(HOOKS)}}} [COWORK]", file=sys.stderr)
        return 2
    try:
        if name == "session-start":
            fields = reader(sys.stdin.read(), argv[2:3] == ["1"], seconds_used(argv[3:4]))
        else:
            fields = reader(sys.stdin.read(), argv[2:3] == ["1"])
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    except Off as off:
        if str(off):
            print(off, file=sys.stderr)
        return EXIT_OFF
    sys.stdout.write("".join(field + "\n" for field in fields))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

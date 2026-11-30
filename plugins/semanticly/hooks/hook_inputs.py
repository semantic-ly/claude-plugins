#!/usr/bin/env python3
"""Print what a session-start or capture hook reads before it calls the CLI.

Usage: hook_inputs.py HOOK [COWORK] < PAYLOAD
       hook_inputs.py cap NAME BUILT_IN
       hook_inputs.py run SECONDS CLI_ARG...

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
SECONDS, passing its stdout and stderr on.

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

CLI_PATH = Path(__file__).resolve().parents[1] / "bin" / "semanticly"

# The hooks read this code. Any other failure is a crash.
EXIT_STOP = 3

# The cap on the recall when the wrapper's seconds are no usable number.
RUN_FALLBACK_SECONDS = 1.0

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
# The placeholders are `{detail}` and `{repo}`.
NEITHER = "no .semanticly at or above the project and no organization default; nothing recalled"
LOOKUP = "the organization default could not be looked up ({detail}); nothing recalled"
LOG_ROWS = {
    "no_default": NEITHER,
    "not_default": NEITHER,
    "old_server": NEITHER,
    "signed_out": ("no .semanticly at or above the project, and no sign-in to look up a default; "
                   "nothing recalled"),
    "unusable": LOOKUP,
    "lookup_failed": LOOKUP,
    "lookup_killed": LOOKUP,
    "unannounced": ("the organization default waits for `semanticly login` in a terminal on this "
                    "machine; nothing recalled"),
    "failed": "no branch could be confirmed for this connection on `{repo}`; nothing recalled",
    "no_session": "the hook payload named no session; nothing recalled",
}
LOOKUP_DETAIL = {
    "unusable": "the default it named cannot be used",
    "lookup_failed": "the lookup got no answer",
    "lookup_killed": "the lookup did not finish",
}
RECALL_LATE = "the recall did not finish inside the hook's deadline; the session starts without it"


class Stop(Exception):
    """A reason the hook calls nothing, worded for the hook log."""


def load_cli():
    """The bundled CLI as a module. A CLI that does not load raises Stop."""

    try:
        loader = SourceFileLoader("semanticly_cli", str(CLI_PATH))
        module = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(module)
    except Exception as exc:
        detail = (str(exc).splitlines() or [""])[0]
        raise Stop(f"the bundled CLI did not load ({type(exc).__name__}: {detail}); "
                   "the hook did nothing") from exc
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
    return line[len("semanticly: "):] if line.startswith("semanticly: ") else line


def run_cli(args: list[str], seconds: float):
    """The bundled CLI's `(exit code, stdout, stderr)`, with the code None once it is killed.

    The child runs as `sys.executable` and the CLI path, never through the
    CLI's `#!/bin/sh` line. A killed child's output is dropped. A child that
    cannot start counts as killed.
    """

    try:
        child = subprocess.Popen([sys.executable, str(CLI_PATH), *args],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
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

    return {"repo": "", "send": False, "basis": "none", "level": "", "foreign": False,
            "why": row, "provision": None, "row": row, "note": "", **fields}


def start_answer(cli, found: dict) -> dict | None:
    """What the start run's JSON line allows, or None when the line is no usable answer.

    Only a `file` or default basis with a repository that fits the CLI's
    rule names one. A default sends only when `announced` is true and the
    branch did not fail.
    """

    basis, repo = found.get("basis"), found.get("repo")
    if basis == "none":
        return answer_for(WHY.get(found.get("reason"), "lookup_failed"))
    if (basis not in ("file", *cli.DEFAULT_BASES) or not isinstance(repo, str)
            or not cli.REPO_RULE.fullmatch(repo)):
        return None
    provision = found.get("provision") if isinstance(found.get("provision"), dict) else None
    origin = found.get("origin")
    answer = answer_for(
        repo=repo, send=True, basis=basis, provision=provision,
        level=found.get("level") if found.get("level") in cli.LEVELS else "",
        foreign=basis != "file" and isinstance(origin, str) and origin != repo)
    if basis == "file":
        return answer
    if found.get("announced") is not True or (provision or {}).get("status") == "unannounced":
        answer.update(send=False, row="unannounced",
                      provision={"branch": None, "message": None, "status": "unannounced"})
    elif (provision or {}).get("status") == "failed":
        answer.update(send=False, row="failed")
    return answer


def locate(cli, session: str, mode: str) -> dict:
    """Which repository applies, on what basis and at what level, as a dict.

    Only `start` mode exists. It reads `.semanticly` in process, and a file
    ends the lookup with the `file` record written in process. With no file
    it runs the start run of §5.52 as a child and takes its answer from the
    JSON line. A child that passes its cap, exits with any code but 0 and 2,
    or prints no usable line is a kill. The helper then deletes the session's
    record and hands on basis `none` with `why` `lookup_killed`. An exit of 2
    deletes the record and raises Stop. A failure of the helper after the run
    deletes it too, so a session whose start printed nothing sends nothing.

    The dict holds `repo`, `send`, `basis`, `level`, `foreign`, `why`,
    `provision`, `row`, which names the log row, and `note`, the last line
    the child or an in-process call wrote. `send` is false for `none`, for a
    default that `login` has not announced and for a failed branch. The
    answer's `repo` is then still the default's name, and nothing is sent to it.
    """

    if mode != "start":
        raise ValueError(f"locate has no {mode!r} mode")
    caught = io.StringIO()
    with contextlib.redirect_stderr(caught):
        repo = bound_repo(cli)
        if repo:
            if session:
                cli.record_file_session(session, repo)
            answer = answer_for("" if session else "no_session", repo=repo, send=True,
                                basis="file", why="")
        elif session:
            answer = start_lookup(cli, session)
        else:
            answer = answer_for("no_session", why="signed_out")
    return {**answer, "note": answer["note"] or last_line(caught.getvalue())}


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


def log_line(answer: dict) -> str:
    """The one stderr line of `start` mode, the helper's row joined with the child's line."""

    row = answer["row"]
    text = LOG_ROWS.get(row, "").format(detail=LOOKUP_DETAIL.get(row, ""), repo=answer["repo"])
    return "; ".join(part for part in (text, answer["note"]) if part)


def transcripts_beside(transcript: str) -> list[Path]:
    """The other `*.jsonl` files in the directory of the payload's `transcript_path`."""

    if not transcript:
        return []
    own = Path(transcript)
    try:
        return [path for path in own.parent.glob("*.jsonl") if path.name != own.name]
    except OSError:
        return []


def first_session(cli, others: list[Path], repo: str) -> bool:
    """Whether no other transcript's record names a default session that uploaded to `repo`.

    An `unannounced` record uploaded nothing, so it does not count.
    """

    for path in others:
        record = cli.stored_session_repo(path.stem)
        if (record and record.get("basis") in cli.DEFAULT_BASES and record.get("repo") == repo
                and record.get("provision") != "unannounced"):
            return False
    return True


def context_line(cli, answer: dict, transcript: str) -> str:
    """The one JSON line `session_message.py` reads, with the fields of §6.13 and no other."""

    basis, repo = answer["basis"], answer["repo"]
    status = (answer["provision"] or {}).get("status")
    uploads_possible = basis in cli.DEFAULT_BASES and status not in ("failed", "unannounced")
    others = transcripts_beside(transcript) if uploads_possible else []
    return json.dumps({
        "basis": basis,
        "capture": cli.capture_setting()[0],
        "earlier": len(others),
        "first_session": first_session(cli, others, repo) if others else False,
        "foreign": answer["foreign"],
        "level": answer["level"],
        "phrase": cli.default_phrase(basis, repo),
        "prompt_recall": cli.prompt_recall_setting()[0],
        "provision": answer["provision"],
        "repo": repo,
        "why": answer["why"],
    }, sort_keys=True)


def session_start(raw: str, cowork: bool) -> list[str]:
    payload = read_payload(raw, ("session_id", "transcript_path"))
    cli = load_cli()
    answer = locate(cli, payload["session_id"], "start")
    caught = io.StringIO()
    try:
        with contextlib.redirect_stderr(caught):
            context = context_line(cli, answer, payload["transcript_path"])
    except Exception as exc:
        if payload["session_id"] and answer["basis"] != "file":
            clear_record(cli, payload["session_id"])
        raise Stop(helper_failed(exc)) from exc
    line = log_line(answer) or last_line(caught.getvalue())
    if line:
        print(line, file=sys.stderr)
    return [answer["repo"] if answer["send"] else "", payload["session_id"], context]


def sweep(raw: str, cowork: bool) -> list[str]:
    repo = bound_repo(load_cli())
    transcript = read_payload(raw, ("transcript_path",))["transcript_path"]
    return [repo, os.path.dirname(transcript) if transcript else ""]


def ingest(raw: str, cowork: bool) -> list[str]:
    payload = read_payload(raw, ("session_id", "transcript_path"))
    require_session_and_transcript(payload)
    repo = "" if cowork else bound_repo(load_cli())
    return [payload["session_id"], payload["transcript_path"], repo]


def memory(raw: str, cowork: bool) -> list[str]:
    payload = read_payload(raw, ("session_id", "transcript_path"))
    require_session_and_transcript(payload)
    repo = bound_repo(load_cli())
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


def main(argv: list[str]) -> int:
    name = argv[1] if len(argv) > 1 else ""
    try:
        if name == "cap":
            return cap(argv)
        if name == "run":
            return run(argv)
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    reader = HOOKS.get(name)
    if reader is None:
        print(f"usage: hook_inputs.py {{{','.join(HOOKS)}}} [COWORK]", file=sys.stderr)
        return 2
    try:
        fields = reader(sys.stdin.read(), argv[2:3] == ["1"])
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    sys.stdout.write("".join(field + "\n" for field in fields))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

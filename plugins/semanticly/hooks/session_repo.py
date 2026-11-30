"""Print the repository a Cowork task's own `recall` named, or nothing.

Usage: session_repo.py TRANSCRIPT

A Cowork task has no `.semanticly`, so the prompt and capture hooks take its
repository from the transcript. The source is the first successful result of
a Semantic.ly connector `recall` call. The call's `name` must read
`mcp__<server>__recall`, and the server part must spell `semanticly` once
punctuation and case are dropped, so another server's `recall` tool names
nothing. A result counts only when its `tool_use_id` is the id of such a call
and it is not flagged `is_error`.

The first line of that result's first text is the server's first-call line.
It names the repository and the basis. A line that matches in full, with a
repository that passes the CLI's `REPO_RULE`, decides. With no matching line,
the call's own `repo` argument decides, as basis `named`, when it fits the
CLI's `.semanticly` rule and holds no newline. The read stops at the first
successful result, so no later result changes the answer, and it stops at the
first row that does not parse, as the CLI's slicer does.

The script prints the repository and exits 0 under basis `named`, `chosen`,
`member_default` or `org_default`. Under `only_repo`, the server's inference,
it prints nothing, writes one line to stderr and exits hook_inputs.EXIT_STOP.
With no successful `recall` yet, or an unreadable transcript, it prints
nothing and exits 0. A CLI that does not load exits EXIT_STOP with one reason
on stderr.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from hook_inputs import EXIT_STOP, Stop, load_cli  # noqa: E402

RECALL_TOOL = re.compile(r"mcp__(?P<server>.+)__recall")
CONNECTOR = "semanticly"
FIRST_CALL_LINE = re.compile(
    r"\[semanticly \u00b7 repository ([A-Za-z0-9_-]+/[A-Za-z0-9_-]+) \u00b7 basis "
    r"(named|chosen|member_default|org_default|only_repo) \u00b7 [^\]]+\]")

# §6.82 row 21. `verb` is `captured` in the capture hooks and `recalled` in the prompt hook.
ONLY_REPO_ROW = ("this Cowork task's repository was the server's inference and nobody set it; "
                 "nothing {verb}")
ONLY_REPO = "only_repo"


def is_recall_tool(name: object) -> bool:
    """Whether `name` is the Semantic.ly connector's `recall` tool."""

    found = RECALL_TOOL.fullmatch(name) if isinstance(name, str) else None
    if found is None:
        return False
    server = "".join(ch for ch in found.group("server").lower() if ch.isalnum())
    return CONNECTOR in server


def well_formed(repo: object, rule) -> bool:
    return isinstance(repo, str) and "\n" not in repo and bool(rule.fullmatch(repo))


def content_blocks(record: object) -> tuple[str, list]:
    """The role of a transcript row and its `message.content` blocks, or no blocks."""

    message = record.get("message") if isinstance(record, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return "", []
    return str(message.get("role") or ""), [b for b in content if isinstance(b, dict)]


def result_text(block: dict) -> str:
    """The first text of a `tool_result` block, whether its content is a string or text blocks."""

    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(
                    part.get("text"), str):
                return part["text"]
    return ""


def decide(call_repo: object, text: str, cli) -> tuple[str, str]:
    """The `(repo, basis)` one successful result gives, by steps 5 to 8 of §6.53."""

    found = FIRST_CALL_LINE.fullmatch(text.partition("\n")[0])
    if found is not None:
        repo = found.group(1)
        return (repo, found.group(2)) if cli.REPO_RULE.fullmatch(repo) else ("", "")
    if well_formed(call_repo, cli.SEMANTICLY_FILE_RULE):
        return call_repo, "named"
    return "", ""


def session_repo(transcript: Path, cli) -> tuple[str, str]:
    """The `(repo, basis)` the first successful Semantic.ly `recall` result names, or `("", "")`."""

    calls: dict[str, object] = {}
    try:
        with open(transcript, "rb") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return "", ""
                role, blocks = content_blocks(record)
                for block in blocks:
                    if (role == "assistant" and block.get("type") == "tool_use"
                            and is_recall_tool(block.get("name"))
                            and isinstance(block.get("id"), str)):
                        arguments = block.get("input")
                        calls[block["id"]] = (arguments.get("repo")
                                              if isinstance(arguments, dict) else None)
                    elif (role == "user" and block.get("type") == "tool_result"
                          and block.get("tool_use_id") in calls and not block.get("is_error")):
                        return decide(calls[block["tool_use_id"]], result_text(block), cli)
    except OSError:
        return "", ""
    return "", ""


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return 0
    try:
        cli = load_cli()
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    repo, basis = session_repo(Path(argv[1]), cli)
    if basis == ONLY_REPO:
        print(ONLY_REPO_ROW.format(verb="captured"), file=sys.stderr)
        return EXIT_STOP
    if repo:
        print(repo)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Print what one per-prompt recall needs, or say why the hook calls nothing.

Usage: prompt_inputs.py COWORK < PAYLOAD

COWORK is `1` under Cowork's project dir and empty elsewhere. On success the
script exits 0 and prints the repository, the session id, the notes line and
the query, one per line. The query comes last, so its own newlines arrive
whole. The notes line holds what the hook log should say even when the recall
succeeds, such as a cut prompt, and is empty when there is nothing to say.

It exits EXIT_STOP with one reason on stderr when the hook should call
nothing, a CLI that does not load included, and EXIT_OFF in silence when the
person turned per-prompt recall off. Outside Cowork the repository is the
`.semanticly` file's, else the one session start's record allows. The config rule and the `.semanticly`
rule are the bundled CLI's, loaded and read through `hook_inputs.py`, and the
Cowork reader is `session_repo.py`'s.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from hook_inputs import (  # noqa: E402 -- after sys.dont_write_bytecode, so importing a sibling writes no __pycache__
    EXIT_OFF,
    EXIT_STOP,
    LOG_ROWS,
    Off,
    Stop,
    load_cli,
    locate,
    log_line,
    read_payload,
)
from session_repo import DEFAULT_BASES, ONLY_REPO, ONLY_REPO_ROW, session_repo  # noqa: E402 -- after sys.dont_write_bytecode, so importing a sibling writes no __pycache__

# `utterance_too_long`'s ceiling, in code points. A longer prompt is queried
# as its head, so a long paste is never refused.
MAX_QUERY_CHARS = 2000

# §6.9. A leading block opens with a bare lowercase tag at the text's start.
LEADING_TAG = re.compile(r"<([a-z][a-z0-9_-]{0,63})>")
# `ac-hook-log-injected-only` and `ac-hook-log-injected-unclosed`. Neither
# holds any of the prompt's text.
INJECTED_ONLY = "the prompt held only text the app put there; nothing recalled"
INJECTED_UNCLOSED = (
    "the prompt began with a block that never closes, so its text could not be "
    "told from yours; nothing recalled"
)


def read_prompt(raw: str) -> tuple[str, str, str]:
    """The payload's session id, prompt and transcript path."""

    payload = read_payload(raw, ("session_id", "prompt", "transcript_path"))
    if not payload["session_id"] or not payload["prompt"]:
        raise Stop("the hook payload named no session and prompt; nothing recalled")
    return payload["session_id"], payload["prompt"], payload["transcript_path"]


def strip_injected(prompt: str) -> str:
    """The prompt without the blocks the app put at its start, and the whitespace around them.

    Only leading blocks go, repeated until the text no longer begins with one.
    A block ends at the close that balances the opens of its own name, so a
    block of one name inside another leaves no tail. Nothing after the first
    character that is not a block is read. The scan moves forward only, so a
    long prompt with many `<` costs one pass. A leading block that never
    closes, and a prompt of blocks alone, raise Stop and send no query.
    """

    at, end = 0, len(prompt)
    while True:
        while at < end and prompt[at].isspace():
            at += 1
        tag = LEADING_TAG.match(prompt, at)
        if tag is None:
            break
        opening, closing = f"<{tag.group(1)}>", f"</{tag.group(1)}>"
        depth, at, close = 1, tag.end(), -1
        while depth:
            if close < at:
                close = prompt.find(closing, at)
                if close < 0:
                    raise Stop(INJECTED_UNCLOSED)
            inner = prompt.find(opening, at, close)
            if inner >= 0:
                depth, at = depth + 1, inner + len(opening)
            else:
                depth, at = depth - 1, close + len(closing)
    rest = prompt[at:]
    if not rest:
        raise Stop(INJECTED_ONLY)
    return rest


def pick_repo(cli, cowork: bool, transcript: str, session: str) -> str:
    """The Cowork task's recalled repo, else the repo `locate` allows for the prompt.

    `locate` reads `.semanticly`, then session start's record. It starts no
    child and makes no request, and a refusal raises Stop with its log row.
    """

    if cowork:
        repo, basis = session_repo(Path(transcript), cli) if transcript else ("", "")
        if basis == ONLY_REPO:
            raise Stop(ONLY_REPO_ROW.format(verb="recalled"))
        if not repo:
            raise Stop("this Cowork task has no successful recall yet; nothing recalled")
        if basis in DEFAULT_BASES and cli.announced_entry(repo, "read") is None:
            raise Stop(LOG_ROWS["unannounced"])
        return repo
    answer = locate(cli, session, "prompt")
    if not answer["send"]:
        line = log_line(answer, "prompt")
        raise Stop(line) if line else Off
    return answer["repo"]


def cut_query(prompt: str) -> tuple[str, str]:
    """The prompt's first MAX_QUERY_CHARS code points, and a note when it was cut."""

    if len(prompt) <= MAX_QUERY_CHARS:
        return prompt, ""
    return (
        prompt[:MAX_QUERY_CHARS],
        f"the prompt was queried as its first {MAX_QUERY_CHARS} characters",
    )


def main(argv: list[str]) -> int:
    try:
        cli = load_cli()
    except Stop as stop:
        print(stop, file=sys.stderr)
        return EXIT_STOP
    on, typo = cli.prompt_recall_setting()
    if not on:
        return EXIT_OFF
    notes = [typo] if typo else []
    try:
        session, prompt, transcript = read_prompt(sys.stdin.read())
        prompt = strip_injected(prompt)
        repo = pick_repo(cli, argv[1:2] == ["1"], transcript, session)
    except Stop as stop:
        print("; ".join([*notes, str(stop)]), file=sys.stderr)
        return EXIT_STOP
    except Off:
        if notes:
            print("; ".join(notes), file=sys.stderr)
        return EXIT_OFF
    query, cut = cut_query(prompt)
    if cut:
        notes.append(cut)
    sys.stdout.write("\n".join([repo, session, "; ".join(notes), query]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

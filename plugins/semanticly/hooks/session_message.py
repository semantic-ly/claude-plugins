#!/usr/bin/env python3
"""Print the session-start hook's output, one JSON object, or nothing.

Usage: session_message.py < CONTEXT_LINE NEWLINE RECALL_ANSWER

The context line is the JSON object `hook_inputs.py session-start` prints as
its third line. The recall answer is `recall --json`'s document as the CLI
printed it, or nothing when no recall ran. Nothing a model or a server wrote
passes through an argv.

`SENTENCES` holds every sentence the hook prints, each once and whole. The
wrapper holds none. A placeholder is `{org}`, `{slug}`, `{phrase}`, `{repo}`,
`{n}` or `{count}`, and a sentence is filled from the context line alone.

The script exits 0, or 1 with nothing on stdout when the context line does
not parse, or when a `.semanticly` project's recall answer does not parse.
"""

from __future__ import annotations

import json
import sys
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True

# One line per sentence, so a sentence is searched and read as it prints.
SENTENCES = {
    "reminder": "Semantic.ly isn't bound to this project; run `/semanticly:init`. A repository you chose in Cowork or on Claude.ai does not apply to the plugin's hooks and commands here, and `semanticly init` in your own terminal writes the .semanticly file that does.",
    "lookup": "Semantic.ly could not check which repository this project uses, so no prompt is sent and the hooks recall and upload nothing until the next session start, unless a .semanticly file is added to the project. A compaction or a resume counts as a session start.",
    "variant 1": "Semantic.ly is recalling from {org}/{slug}, {phrase}. Prompts in this project are sent to it as search queries, and this session is uploaded for extraction. A .semanticly file in this project would send them elsewhere.",
    "variant 2": "Semantic.ly is recalling from {org}/{slug}, {phrase}. Prompts in this project are sent to it as search queries. A .semanticly file in this project would send them elsewhere.",
    "variant 3": 'Semantic.ly is recalling from {org}/{slug}, {phrase}. This session is uploaded to it for extraction. Prompts are not sent as search queries, because "prompt_recall" is false in ~/.semanticly/config.json. Claude can still search Semantic.ly itself through the connector or `/semanticly:recall`. A .semanticly file in this project would send the session elsewhere.',
    "variant 4": 'Semantic.ly is recalling from {org}/{slug}, {phrase}. Prompts are not sent as search queries, because "prompt_recall" is false in ~/.semanticly/config.json. Claude can still search Semantic.ly itself through the connector or `/semanticly:recall`. A .semanticly file in this project would recall from the repository it names.',
    "variant 5": "The Semantic.ly hooks send nothing to {org}/{slug}, {phrase}, because they could not confirm a branch for you there. No prompt is sent, and they recall and upload nothing until this connection has a branch, unless a .semanticly file is added to the project. Each session start checks again.",
    "unannounced": "The Semantic.ly plugin's hooks and commands recall nothing from {org}/{slug}, {phrase}, and send nothing to it unless you name the repository. You can turn the default on by running `semanticly login` in a terminal.",
    "memory": "The project and feedback entries in Claude Code's memory directory for this project are uploaded to {org}/{slug} too.",
    "capture off": 'Nothing is uploaded from this session, because "capture" is false in ~/.semanticly/config.json.',
    "foreign": "This session is not uploaded to {org}/{slug}, because it started under another repository.",
    "no token": "Nothing is uploaded from this session, because this machine holds no token for {org}/{slug}. Run `semanticly login` in a terminal.",
    "signed out": "Semantic.ly could not renew this machine's access, so capture has stopped. Run `semanticly login` to resume it.",
    "pending": "Your branch on {org}/{slug} is still being created. Recall reads main until it exists, and capture waits.",
    "sentence a": "Earlier sessions of this project on this machine ({n}), including any from before this install, are uploaded to {org}/{slug} in the background, starting at this session start or a later one. Left out are what it already holds and any session that ran, or may have run, under another repository.",
    "sentence b": "Earlier sessions of this project on this machine ({n}), including any from before this install, will be uploaded to {org}/{slug} when a later session starts in this project. Left out are any that ran, or may have run, under another repository.",
    "read": "You hold read on `{repo}`, so this session's conversation is not captured.",
    "awaiting one": "{count} fact{on} awaits review",
    "awaiting many": "{count} facts{on} await review",
    "quota one": "{count} slice waiting on quota",
    "quota many": "{count} slices waiting on quota",
    "proposal one": "{count} open proposal",
    "proposal many": "{count} open proposals",
    "12a": "This project's .semanticly file names `{repo}` as its Semantic.ly repository.",
    "12b": "This project has no Semantic.ly repository. No .semanticly file names one, and no organization default applies. A repository the person chose in Cowork or on Claude.ai does not apply to the plugin's hooks and commands here. The person can write a .semanticly file by running `semanticly init` in their own terminal, outside Claude Code.",
    "12c": "This project has no Semantic.ly repository the plugin can use. No .semanticly file names one, and the plugin could not learn whether an organization default applies. A repository the person chose in Cowork or on Claude.ai does not apply to the plugin's hooks and commands here. Once `semanticly login` works in their own terminal, outside Claude Code, the person can write a .semanticly file there by running `semanticly init`.",
    "12d": "The person's organization set a default Semantic.ly repository that is not confirmed on this machine at the person's current access level. The plugin's hooks and its `semanticly` commands recall nothing from it and send nothing to it unless the person names the repository, and the person can turn the default on by running `semanticly login` in a terminal.",
    "context": "Semantic.ly memory from {org}/{slug}, {phrase}.",
    "header": "The standing facts of `{repo}`, recalled by the Semantic.ly plugin. UNREVIEWED marks a fact on this connection's bound branch that nobody has reviewed.",
}

# The `why` words whose answer the lookup made, and so a reminder fits.
REMINDER_WHY = ("no_default", "not_default", "signed_out", "old_server")
ASKED_WHY = ("no_default", "not_default")
DEFAULT_BASES = ("member_default", "org_default")
RECEIPT_ORDER = (
    ("awaiting_review", "awaiting"),
    ("waiting_on_quota", "quota"),
    ("open_proposals", "proposal"),
)


class Unreadable(Exception):
    """The input the output depends on does not parse."""


def say(key: str, ctx: dict, **more) -> str:
    """The sentence `key`, filled from the context line and `more`."""

    repo = str(ctx.get("repo") or "")
    org, _, slug = repo.partition("/")
    return SENTENCES[key].format(
        org=org, slug=slug, repo=repo, phrase=str(ctx.get("phrase") or ""), **more
    )


def receipt(writes: object) -> str:
    """One clause per non-zero count, then the console URL."""

    if not isinstance(writes, dict):
        return ""
    url = writes.get("url") if isinstance(writes.get("url"), str) else ""
    branch = parse_qs(urlsplit(url).query).get("branch", [""])[0]
    clauses = []
    for field, stem in RECEIPT_ORDER:
        count = writes.get(field) if isinstance(writes.get(field), int) else 0
        if count:
            key = f"{stem} one" if count == 1 else f"{stem} many"
            on = f" on `{branch}`" if branch and stem == "awaiting" else ""
            clauses.append(SENTENCES[key].format(count=count, on=on))
    if not clauses:
        return ""
    return " · ".join(clauses) + (f" — {url}" if url else "")


def tail(ctx: dict, body: object) -> str:
    """Today's last part, the `no_branch` sentence, the read sentence or the receipt."""

    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or "") if error.get("code") == "no_branch" else ""
    if body.get("level") == "read":
        return say("read", ctx)
    return receipt(body.get("recent_writes"))


def standing(body: object) -> str:
    """The recalled block, or "" when the answer holds no standing line."""

    if not isinstance(body, dict) or isinstance(body.get("error"), dict):
        return ""
    text = body.get("text") if isinstance(body.get("text"), str) else ""
    return text.strip() if body.get("lines") else ""


def context_output(opening: str, ctx: dict, body: object) -> dict:
    """`additionalContext` holding `opening`, then the header and block when a line came."""

    block = standing(body)
    text = f"{opening} {say('header', ctx)}\n\n{block}" if block else opening
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def with_message(output: dict, parts: list[str]) -> dict:
    message = "\n".join(part for part in parts if part)
    return {**output, "systemMessage": message} if message else output


def file_output(ctx: dict, body: object) -> dict:
    """A `.semanticly` project, today's message with the file sentence ahead of the context.

    The sentence prints whatever the recall answered, a refusal included, and
    alone when the recall left no standing line, as `{}` does. A recall that
    printed nothing or an answer that does not parse prints nothing.
    """

    if not isinstance(body, dict):
        raise Unreadable
    return with_message(context_output(say("12a", ctx), ctx, body), [tail(ctx, body)])


def none_output(ctx: dict) -> dict:
    why = ctx.get("why")
    message = say("reminder", ctx) if why in REMINDER_WHY else say("lookup", ctx)
    context = say("12b", ctx) if why in ASKED_WHY else say("12c", ctx)
    return {
        "systemMessage": message,
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context},
    }


def default_output(ctx: dict, body: object) -> dict:
    provision = ctx.get("provision") if isinstance(ctx.get("provision"), dict) else {}
    status = provision.get("status")
    if status == "unannounced":
        return {
            "systemMessage": say("unannounced", ctx),
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": say("12d", ctx),
            },
        }
    if status == "failed":
        refusal = provision.get("message")
        return with_message(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": say("context", ctx),
                }
            },
            [say("variant 5", ctx), refusal if isinstance(refusal, str) else ""],
        )

    recall_on = ctx.get("prompt_recall") is not False
    capture_on = ctx.get("capture") is not False
    level = ctx.get("level")
    asked_read = isinstance(body, dict) and body.get("level") == "read"
    uploads = (
        level in ("write", "admin")
        and not asked_read
        and capture_on
        and not ctx.get("foreign")
        and status not in ("no_token", "signed_out")
        and ctx.get("token_held") is True
    )
    if uploads:
        variant, upload_parts = ("variant 1" if recall_on else "variant 3"), [say("memory", ctx)]
    else:
        variant, upload_parts = ("variant 2" if recall_on else "variant 4"), []
    cause = ""
    if level in ("write", "admin") and not uploads:
        if not capture_on:
            cause = say("capture off", ctx)
        elif ctx.get("foreign"):
            cause = say("foreign", ctx)
        elif status == "no_token":
            cause = say("no token", ctx)
        elif status == "signed_out":
            cause = say("signed out", ctx)
    earlier = ctx.get("earlier")
    earlier_part = ""
    if uploads and isinstance(earlier, int) and earlier >= 1 and ctx.get("first_session"):
        earlier_part = say("sentence b" if status == "pending" else "sentence a", ctx, n=earlier)
    parts = [
        say(variant, ctx),
        *upload_parts,
        cause,
        say("pending", ctx) if status == "pending" else "",
        earlier_part,
        tail(ctx, body),
    ]
    return with_message(context_output(say("context", ctx), ctx, body), parts)


def compose(ctx: dict, recall: str) -> dict:
    """The hook's output object for a context line and a recall answer."""

    try:
        body = json.loads(recall) if recall.strip() else None
    except ValueError:
        body = None
    basis = ctx.get("basis")
    if basis == "file":
        return file_output(ctx, body)
    if basis in DEFAULT_BASES:
        return default_output(ctx, body)
    return none_output(ctx)


def main() -> int:
    first, _, recall = sys.stdin.read().partition("\n")
    try:
        ctx = json.loads(first)
        if not isinstance(ctx, dict):
            raise ValueError
        output = compose(ctx, recall)
    except (ValueError, Unreadable, KeyError, IndexError, TypeError, AttributeError):
        return 1
    if output:
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())

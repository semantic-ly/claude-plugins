"""Every string the session-start hook prints, as the plan pins it (§6.82, §6.24 to §6.255).

The name does not start with `test`, so discovery never runs this module. The
contract's own sentences come from `tests/cli/contract.py`. The rest are the
plan's client-owned bytes, copied from the sections named beside each one. A
test compares what a hook printed against these, and never against the code
under test.

Placeholders are `{org}`, `{slug}`, `{repo}`, `{phrase}` and `{n}`. `fill`
gives the phrase for a basis, so no test repeats the phrase table.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
import contract  # noqa: E402

# Contract §11.1's reminder, then question D100's sentence (Task 15.13, `15-reminder-after`).
# `tests/smoke/test_smoke.py` holds its own copy.
REMINDER_AFTER = (
    "Semantic.ly isn't bound to this project; run `/semanticly:init`. A repository you chose in "
    "Cowork or on Claude.ai does not apply to the plugin's hooks and commands here, and "
    "`semanticly init` in your own terminal writes the .semanticly file that does.")
REMINDER = REMINDER_AFTER

# §6.24 after the Task 15 re-audit fix rounds' H2 and L1. A .semanticly file added
# mid-session applies, and a compaction or a resume re-runs the lookup.
LOOKUP_SENTENCE = (
    "Semantic.ly could not check which repository this project uses, so no prompt is sent and "
    "the hooks recall and upload nothing until the next session start, unless a .semanticly "
    "file is added to the project. A compaction or a resume counts as a session start.")

# §6.251, variants 1 to 5. Variant 1 is the contract's §11.4 sentence. Variant 5 is the
# Task 15 re-audit fix round 2's V1, because a file naming the same repository sends too.
VARIANT_1 = contract.DEFAULT_SENTENCE
VARIANT_2 = (
    "Semantic.ly is recalling from {org}/{slug}, {phrase}. Prompts in this project are sent to "
    "it as search queries. A .semanticly file in this project would send them elsewhere.")
VARIANT_3 = (
    "Semantic.ly is recalling from {org}/{slug}, {phrase}. This session is uploaded to it for "
    'extraction. Prompts are not sent as search queries, because "prompt_recall" is false in '
    "~/.semanticly/config.json. Claude can still search Semantic.ly itself through the "
    "connector or `/semanticly:recall`. A .semanticly file in this project would send the "
    "session elsewhere.")
VARIANT_4 = (
    "Semantic.ly is recalling from {org}/{slug}, {phrase}. Prompts are not sent as search "
    'queries, because "prompt_recall" is false in ~/.semanticly/config.json. Claude can still '
    "search Semantic.ly itself through the connector or `/semanticly:recall`. A .semanticly "
    "file in this project would recall from the repository it names.")
VARIANT_5 = (
    "The Semantic.ly hooks send nothing to {org}/{slug}, {phrase}, because they could not "
    "confirm a branch for you there. No prompt is sent, and they recall and upload nothing "
    "until this connection has a branch, unless a .semanticly file is added to the project. "
    "Each session start checks again.")

# §6.252
UNANNOUNCED_LINE = (
    "The Semantic.ly plugin's hooks and commands recall nothing from {org}/{slug}, {phrase}, "
    "and send nothing to it unless you name the repository. You can turn the default on by "
    "running `semanticly login` in a terminal.")
SENTENCE_12D = (
    "The person's organization set a default Semantic.ly repository that is not confirmed on "
    "this machine at the person's current access level. The plugin's hooks and its "
    "`semanticly` commands recall nothing from it and send nothing to it unless the person "
    "names the repository, and the person can turn the default on by running `semanticly "
    "login` in a terminal.")

# §6.253, contract §10.4
PENDING_LINE = contract.BRANCH_LINES["pending"]

# §6.254
SENTENCE_A = (
    "Earlier sessions of this project on this machine ({n}), including any from before this "
    "install, are uploaded to {org}/{slug} in the background, starting at this session start "
    "or a later one. Left out are what it already holds and any session that ran, or may have "
    "run, under another repository.")
SENTENCE_B = (
    "Earlier sessions of this project on this machine ({n}), including any from before this "
    "install, will be uploaded to {org}/{slug} when a later session starts in this project. "
    "Left out are any that ran, or may have run, under another repository.")

# §6.255
MEMORY_SENTENCE = (
    "The project and feedback entries in Claude Code's memory directory for this project are "
    "uploaded to {org}/{slug} too.")
CAPTURE_OFF = ('Nothing is uploaded from this session, because "capture" is false in '
               "~/.semanticly/config.json.")
FOREIGN = "This session is not uploaded to {org}/{slug}, because it started under another repository."
NO_TOKEN = ("Nothing is uploaded from this session, because this machine holds no token for "
            "{org}/{slug}. Run `semanticly login` in a terminal.")

# §5.2's `ac-cli-expiry-floor-after`, which the start run's last stderr line holds after a
# second expiry or inside the floor. `{age}` is whole seconds.
EXPIRY_FLOOR_AFTER = (
    "semanticly: Semantic.ly said the token for `{repo}` had expired {age} seconds after "
    "its request, which is abnormal, so the token was kept and no new one was requested."
)

# §5.2's `ac-hook-log-expired-default-hand`, the three rows `ingest.sh` writes for the short
# line, in the order alone, repo, plain.
HOOK_LOG_EXPIRED_DEFAULT_HAND = (
    "semanticly[ingest]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain.",
    "semanticly[ingest]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login --repo=acme/support`.",
    "semanticly[ingest]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login`.",
)

# §5.2's `ac-hook-log-expired-default-hand-memory`, in the order alone, repo, plain.
HOOK_LOG_EXPIRED_DEFAULT_HAND_MEMORY = (
    "semanticly[memory]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain.",
    "semanticly[memory]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login --repo=acme/support`.",
    "semanticly[memory]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login`.",
)

# §5.2's `ac-hook-log-expired-default-hand-prompt`, in the order alone, repo, plain.
HOOK_LOG_EXPIRED_DEFAULT_HAND_PROMPT = (
    "semanticly[prompt-recall]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain.",
    "semanticly[prompt-recall]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login --repo=acme/support`.",
    "semanticly[prompt-recall]: Semantic.ly refused the token for `acme/support`, "
    "so it was deleted from the keychain. Run `semanticly login`.",
)

# The contract's `signed_out` sentence, `sv-4`, from the byte-identical copy of its fixture.
SIGNED_OUT_SENTENCE = json.loads((Path(__file__).resolve().parents[1] / "testdata" /
                                  "capture_verdicts.json").read_text(encoding="utf-8")
                                 )["conditions"]["signed_out"]["sentence"]

# §6.262 to §6.265. Sentence 12b is Task 15.13's 15-12b-after, and 12c is the fix round's H1.
HEADER = ("The standing facts of `{repo}`, recalled by the Semantic.ly plugin. UNREVIEWED marks a "
          "fact on this connection's bound branch that nobody has reviewed.")
SENTENCE_12A = "This project's .semanticly file names `{repo}` as its Semantic.ly repository."
SENTENCE_12B = ("This project has no Semantic.ly repository. No .semanticly file names one, and "
                "no organization default applies. A repository the person chose in Cowork or on "
                "Claude.ai does not apply to the plugin's hooks and commands here. The person can "
                "write a .semanticly file by running `semanticly init` in their own terminal, "
                "outside Claude Code.")
SENTENCE_12C = ("This project has no Semantic.ly repository the plugin can use. No .semanticly "
                "file names one, and the plugin could not learn whether an organization default "
                "applies. A repository the person chose in Cowork or on Claude.ai does not apply "
                "to the plugin's hooks and commands here. Once `semanticly login` works in their "
                "own terminal, outside Claude Code, the person can write a .semanticly file there "
                "by running `semanticly init`.")
CONTEXT_SENTENCE = contract.CONTEXT_SENTENCE

# §6.82 log rows
ROW_14 = "no .semanticly at or above the project and no organization default; nothing recalled"
ROW_15 = ("no .semanticly at or above the project, and no sign-in to look up a default; "
          "nothing recalled")
ROW_16 = "the organization default could not be looked up ({detail}); nothing recalled"
ROW_17 = ("the organization default waits for `semanticly login` in a terminal on this machine; "
          "nothing recalled")
ROW_24 = "no branch could be confirmed for this connection on `{repo}`; nothing recalled"

# Every sentence the wrapper must no longer hold (L-08). Each is a distinctive part of its row.
WRAPPER_BANNED = (
    "recalling from", "could not check which repository", "recall nothing from",
    "not confirmed on this machine", "could not confirm a branch",
    "still being created", "Earlier sessions of this project", "memory directory for this project",
    "is false in ~/.semanticly/config.json", "started under another repository",
    "holds no token for", "has no Semantic.ly repository", "Semantic.ly memory from",
    "isn't bound to this project",
)


def parts(repo: str = "acme/support", basis: str = "org_default") -> dict:
    org, slug = repo.split("/")
    return {"org": org, "slug": slug, "repo": repo,
            "phrase": contract.CLIENT_PHRASES[basis].format(org=org)}


def fill(template: str, repo: str = "acme/support", basis: str = "org_default", **more) -> str:
    """`template` with its placeholders filled for `repo` under `basis`.

    The contract's variant 1 and context sentence spell the phrase `{basis phrase}`.
    """

    values = {**parts(repo, basis), **more}
    values["basis phrase"] = values["phrase"]
    return template.format(**values)


def default_header(repo: str = "acme/support", basis: str = "org_default") -> str:
    """Contract §11.4's sentence, then today's header after one space."""

    return fill(CONTEXT_SENTENCE, repo, basis) + " " + fill(HEADER, repo, basis)


# More §6.82 log rows, for the prompt and capture hooks. A row that ends `nothing recalled`
# ends `nothing captured` in a capture hook (§6.82 notes). Rows 18, 25 and 27 are capture rows.
ROW_18 = "this session holds `read` on `{repo}`; nothing captured"
ROW_25 = "this session started under another repository than `{repo}`; nothing captured"
ROW_26 = ("this session's record is more than 7 days old, so nothing is sent until its next "
          "session start; nothing recalled")
ROW_27 = "this machine holds no token for `{repo}`; nothing captured"
# §5.2's `ac-hook-log-no-token-held-after`, the owner's bytes of 2026-12-13 on D155.
ROW_NO_TOKEN_HELD = (
    "session start found no usable token for `{repo}` "
    "on this machine; nothing captured")
ROW_31 = "the hook's helper failed ({type}); nothing recalled"


def logged(row: str, hook: str, repo: str = "acme/support", seconds: float = 2) -> str:
    """The hook's one stderr line for `row`, with the tag and the verb its hook ends in.

    A prompt hook ends `nothing recalled`, a sweep `nothing swept`, and the
    slice and memory hooks `nothing captured`. Rows 25 and 27 are capture rows
    and keep `nothing captured` outside the sweep (§6.82 notes). Row 23 names
    `seconds`, the wait the test gave the sweep (the harness gives 2).
    """

    tag = {"prompt": "prompt-recall"}.get(hook, hook)
    verb = {"prompt": "recalled", "sweep": "swept"}.get(hook, "captured")
    if hook == "sweep":
        row = row.replace("nothing recalled", "nothing swept").replace("nothing captured",
                                                                        "nothing swept")
    elif row not in (ROW_18, ROW_25, ROW_27):
        row = row.replace("nothing recalled", f"nothing {verb}")
    return f"semanticly[{tag}]: " + row.format(repo=repo, detail="", seconds=format(seconds, "g")) + "\n"


ROW_23 = ("session start left no fresh record for this session within {seconds} seconds; "
          "nothing swept")


ROW_20 = "this Cowork task has no successful recall yet; nothing recalled"

# §6.9, `ac-hook-log-injected-only` and `ac-hook-log-injected-unclosed` (Task 21)
INJECTED_ONLY = "the prompt held only text the app put there; nothing recalled"
INJECTED_UNCLOSED = ("the prompt began with a block that never closes, so its text could not be "
                     "told from yours; nothing recalled")
ROW_21 = ("this Cowork task's repository was the server's inference and nobody set it; "
          "nothing captured")

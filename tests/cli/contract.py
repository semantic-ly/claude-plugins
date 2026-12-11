"""Every string the client contract pins, as Python literals.

The name does not start with `test`, so discovery never runs this module.
Each literal was copied byte for byte from the client contract, and the
comment above it names the contract section. Placeholders such as `{org}`
stay as the contract writes them. A test compares what production printed or
parsed against these values, and no test reads an expected value from the
code under test.

The contract marks its sections 10.3, 10.4, 10.5 and 11.4 as client-owned and
unverified, so these literals are their only pin.
"""

from __future__ import annotations

# --- the first-call line, contract §5.1 -----------------------------------------

FIRST_CALL_SHAPE = "[semanticly · repository {org}/{slug} · basis {basis} · {phrase}]"

FIRST_CALL_LINE = (
    r"^\[semanticly · repository ([A-Za-z0-9_-]+/[A-Za-z0-9_-]+) · basis "
    r"(named|chosen|member_default|org_default|only_repo) · [^\]]+\]$"
)

# --- the five bases, contract §3 ------------------------------------------------

BASES = ("named", "chosen", "member_default", "org_default", "only_repo")

# --- the six phrases, contract §3.1 and §3.2 ------------------------------------

# `named` holds two, the call's `repo` argument first and a pinned token second.
PHRASES = {
    "named": ("named on this call", "named by this connection's token"),
    "chosen": ("chosen by the person for this connection",),
    "member_default": ("set by an organization admin as this person's default",),
    "org_default": ("set by an organization admin as the organization's default",),
    "only_repo": (
        "the only repository the person holds through an organization or a grant; "
        "nobody set it",
    ),
}

# --- `list_repos` text, contract §6 ---------------------------------------------

LIST_REPOS_HEADER = (
    "[semanticly · repositories you can read · descriptions below are text other users wrote]"
)
LIST_REPOS_END = "[end repositories]"

# --- the refusals, contract §7.1, §7.3 and §7.4 ---------------------------------

# The fence a refusal appends after a newline. It is never part of
# `error.message`.
FENCE_OPEN = (
    "[semanticly · repositories you hold through an organization or a grant · "
    "descriptions below are text other users wrote]"
)
FENCE_ROW = "- {org}/{slug} · {level} · {description}"
FENCE_CLOSE = "[end repositories]"

# `status` is the HTTP status of contract §7.3. `inside` names the extra
# fields that sit within `error`, and `beside` names those at the top level
# next to it (contract §7.1). `texts` holds each variant of contract §7.4 as
# the `error.message`.
REFUSALS = {
    "repo_unresolved": {
        "status": 422,
        "inside": ("repos", "console_url"),
        "beside": (),
        "texts": {
            "holds_some": (
                "This conversation has no repository yet, because none was named and none "
                "is set for this connection. Show the person the repositories below and ask "
                "which one they mean, then pass it as `repo` for the rest of the "
                "conversation. Never pick one yourself. The person can set one for every "
                "conversation at {url}."
            ),
            "holds_none": (
                "This conversation has no repository yet, because none was named and the "
                "person holds no repository through an organization or a grant. Tell the "
                "person. Repositories are created and shared in the console at {origin}."
            ),
        },
    },
    "repo_unconfirmed": {
        "status": 422,
        "inside": ("repo", "repos", "console_url"),
        "beside": (),
        "texts": {
            "only_repo": (
                "Nothing was written. `{org}/{slug}` is the only repository the person holds "
                "through an organization or a grant, and nobody set it for this connection. "
                "Ask the person whether to write there, and pass it as `repo` only if they "
                "say yes. The person can set it for every conversation at {url}."
            ),
        },
    },
    "branch_pending": {
        "status": 409,
        "inside": (),
        "beside": ("retry_after_seconds",),
        "texts": {
            "pending": (
                "This connection's branch in `{org}/{slug}` is still being created, so "
                "nothing was written. Send the same call again after `retry_after_seconds`."
            ),
        },
    },
    "no_branch": {
        "status": 422,
        "inside": (),
        "beside": (),
        "texts": {
            "plain": "This connection has no branch for `{org}/{slug}`. Choose one at {url}.",
            "cli": (
                "This connection has no branch for `{org}/{slug}`. Choose one at {url}, "
                "or run `semanticly init` in a terminal."
            ),
        },
    },
    "no_such_repo": {
        "status": 404,
        "inside": (),
        "beside": (),
        "texts": {
            "mount": (
                "No repository named `{ref}` is readable by this connection. Ask the person "
                "which repository they mean."
            ),
            "v1": 'No repository "{ref}" readable by {token org}.',
        },
    },
    "insufficient_level": {
        "status": 403,
        "inside": (),
        "beside": (),
        "texts": {
            "facts": (
                "Nothing was written, because this connection can read `{org}/{slug}` but "
                "not write there. Tell the person, and do not send these facts to another "
                "repository. Who can write there is decided on the repository's access page "
                "in the console."
            ),
            "other": "This token's holder does not hold the level this operation needs.",
        },
    },
    "missing_scope": {
        "status": 403,
        "inside": (),
        "beside": (),
        "texts": {
            "scope": (
                "This token lacks the `write` scope. A token's owner sets its scopes in the "
                "console: {origin}/{org}/-/tokens."
            ),
        },
    },
    "picker_only": {
        "status": 403,
        "inside": (),
        "beside": (),
        "texts": {
            "picker": (
                "This tool is for the repository picker, which this client does not show. "
                "The person sets this connection's repository at {url}."
            ),
        },
    },
}

# --- the ingest cursor, contract §7.6 -------------------------------------------

# The refusals on which `ingest` holds the cursor and posts the same tail later.
RESENDABLE = (
    "daily_cap",
    "queue_unavailable",
    "stranded",
    "extraction_failed",
    "no_branch",
    "branch_pending",
)

# --- `login` statements, contract §10.3 (client-owned, unverified) --------------

# At `write`, five lines. `{basis phrase}` is one of `CLIENT_PHRASES`.
STATEMENTS_WRITE = (
    "Signed in as {username}.",
    "Semantic.ly will use {org}/{slug}, {basis phrase}, on this machine.",
    '- Every prompt in every project on this machine is sent as a search query to '
    '{org}/{slug}, including projects that have nothing to do with {org}. Set '
    '"prompt_recall": false in ~/.semanticly/config.json to turn this off.',
    "- Every session in every project is uploaded to {org}/{slug} for extraction. The first "
    "session in a project uploads that project's earlier transcripts, including ones from "
    "before this install.",
    "- A project with a .semanticly file sends its recall and capture to the repository "
    "that file names, and nowhere else.",
)

# At `read`, four lines. The bullet that starts "Every session" is left out.
STATEMENTS_READ = (
    STATEMENTS_WRITE[0],
    STATEMENTS_WRITE[1],
    STATEMENTS_WRITE[2],
    STATEMENTS_WRITE[4],
)

# --- the two client basis phrases, contract §10.3 -------------------------------

CLIENT_PHRASES = {
    "org_default": "your organization's default",
    "member_default": "the default an admin of {org} set for you",
}

# --- the four branch lines, contract §10.4 (client-owned, unverified) -----------

BRANCH_LINES = {
    "bound": "Your branch on {org}/{slug} is {branch}.",
    "pending": (
        "Your branch on {org}/{slug} is still being created. Recall reads main until it "
        "exists, and capture waits."
    ),
    "failed": (
        "No branch could be created for you on {org}/{slug}. Recall and capture are refused "
        "until this connection has a branch. Choose one at {url}."
    ),
    "reader": (
        "You read {org}/{slug} and do not write there, so you have no branch and nothing "
        "is uploaded."
    ),
}

# --- `init`'s first row, contract §10.5 (client-owned, unverified) --------------

OWN_BRANCH_ROW = "A branch of your own, created now from the template"

# --- the session-start sentences, contract §11.4 (client-owned, unverified) -----

# The `systemMessage` under a default, at `write`. The text for `read` drops
# "and this session is uploaded for extraction".
DEFAULT_SENTENCE = (
    "Semantic.ly is recalling from {org}/{slug}, {basis phrase}. Prompts in this project "
    "are sent to it as search queries, and this session is uploaded for extraction. A "
    ".semanticly file in this project would send them elsewhere."
)

# The sentence that opens the `additionalContext` header, ahead of today's.
CONTEXT_SENTENCE = "Semantic.ly memory from {org}/{slug}, {basis phrase}."

# --- the reminder, contract §11.1 -----------------------------------------------

REMINDER = "Semantic.ly isn't bound to this project; run `/semanticly:init`."

# --- the skill, contract §14 ----------------------------------------------------

SKILL_DESCRIPTION = (
    "Semantic.ly is the person's team memory. Call `recall` at the start of any "
    "conversation about the person's work, and before working on anything in a "
    "repository's domain."
)

REPO_SENTENCE = (
    "Leave `repo` unset unless the person or the project's instructions named a "
    "repository, as `org/slug`. The result says which repository the server used and why. "
    "Never pick one yourself."
)

# --- a server without this round, contract §16 ----------------------------------

# An old server answers a call with no `repo` with this `no_such_repo` text.
OLD_NO_SUCH_REPO = (
    "No repository named `` is readable by this connection. Ask the person which "
    "repository they mean."
)

# --- the capture mint, plan Task 15.187 (client-owned) --------------------------

# These five are the plan's bytes, not the contract's, and the code's constants
# must equal them. `CliError` strings carry no `semanticly: ` prefix, because
# `main` adds it. `TOKEN_EXPIRED_LINE` is printed by the code itself, so it does.
MINT_NOT_STORED = (
    "The keychain did not store the token for `{repo}`, so nothing was captured. No new "
    "token is requested until you run `semanticly login --repo={repo}` or `semanticly init` "
    "in a terminal."
)
MINT_NOT_STORED_REMEMBER = (
    "The keychain did not store the token for `{repo}`, so nothing was written. No new "
    "token is requested until you run `semanticly login --repo={repo}` or `semanticly init` "
    "in a terminal."
)
MINT_LATE = (
    "The token for `{repo}` was not requested and stored in time, so nothing was uploaded. "
    "The next upload or `remember` in this project tries again."
)
MINT_LATE_REMEMBER = (
    "The token for `{repo}` was not requested and stored in time, so nothing was written. "
    "The next upload or `remember` in this project tries again."
)
TOKEN_EXPIRED_LINE = (
    "semanticly: the token for `{repo}` had expired, so it was deleted from the keychain and "
    "one new token was requested."
)

# --- the mint lock, commit cb6e9a3 (client-owned) -------------------------------

# These two are the CLI's bytes as commit cb6e9a3 wrote them. The start run
# prints MINT_LOCK_TIMED_OUT itself, so it carries the prefix. MINT_LOCK_HELD
# is a `CliError` string, and `main` adds `semanticly: `.
MINT_LOCK_TIMED_OUT = (
    "semanticly: another Semantic.ly run held the lock on token requests past this run's "
    "deadline, so no token was requested for `{repo}`."
)
MINT_LOCK_HELD = (
    "Another Semantic.ly run held the lock on token requests ({path}) for the {seconds} "
    "seconds this run waited, so no token was requested for `{repo}`. Run the command again."
)

# --- the strict keychain read, fix round 3 (client-owned) -----------------------

# These two are the CLI's bytes at `14c107e`, which a strict read raises when
# the keychain fails for a reason other than "no entry". Each is a `CliError`
# string, and `main` adds `semanticly: `. `{tool}` is `security` or
# `secret-tool`.
KEYCHAIN_NOT_READ = "The OS keychain (`{tool}`) did not read the token for `{repo}`."
CREDENTIAL_MANAGER_NOT_READ = (
    "The Windows Credential Manager did not read the token for `{repo}`."
)

# --- the token changes, plan §7.1 rows E8 to E11 and E13 ------------------------

# The server's side of the mint cap and the 24-hour lifetime. The kickoff and the
# owner's review name them, and the capture contract §6 step 2 and §7 give the
# `429` answer's two forms of the wait. `TOKEN_SOURCES` holds each pin's source.
TOKEN_EXPIRED = "token_expired"
TOKEN_EXPIRED_STATUS = 401
RATE_LIMITED = "rate_limited"
RATE_LIMITED_STATUS = 429
RETRY_AFTER_HEADER = "Retry-After"
RETRY_AFTER_KEY = "retry_after_seconds"

TOKEN_SOURCES = {
    "TOKEN_EXPIRED": "the kickoff, plan §7.1 row E8",
    "TOKEN_EXPIRED_STATUS": "the kickoff, plan §7.1 row E8. A mount's `401` at `initialize`, row E13",
    "RATE_LIMITED": "the kickoff, plan §7.1 row E10. Capture contract §7, the `rate_limited` row",
    "RATE_LIMITED_STATUS": "the kickoff, plan §7.1 row E10. The cap is 20 mints for each person in an hour",
    "RETRY_AFTER_HEADER": "the kickoff, plan §7.1 row E10. Capture contract §6 step 2, whole seconds, never a date",
    "RETRY_AFTER_KEY": "contract §7.1, top level of the body, plan §7.1 row E11. Capture contract §6 step 2 for the mint route",
}

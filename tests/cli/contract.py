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
        "the only repository the person holds through an organization or a grant; nobody set it",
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
    "writer_branch_unavailable",
)

# --- `login` statements, contract §10.3 (client-owned, unverified) --------------

# At `write`, five lines. `{basis phrase}` is one of `CLIENT_PHRASES`.
STATEMENTS_WRITE = (
    "Signed in as {username}.",
    "Semantic.ly will use {org}/{slug}, {basis phrase}, on this machine.",
    "- Every prompt in every project on this machine is sent as a search query to "
    "{org}/{slug}, including projects that have nothing to do with {org}. Set "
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
CREDENTIAL_MANAGER_NOT_READ = "The Windows Credential Manager did not read the token for `{repo}`."

# --- the token changes, plan §7.1 rows E8 to E11 and E13 ------------------------

# The server's side of the mint cap and the 24-hour lifetime. The kickoff and the
# owner's review name them. Capture contract §6 step 2 gives the `429` answer's
# two forms of the wait, and §7 its `rate_limited` row. `TOKEN_SOURCES` holds
# each pin's source.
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

# --- the capture verdicts fixture, plan §5.7 and Task 0.2 -------------------------

# The copy under `tests/testdata/` is the server's file byte for byte. The hash
# is that of the file at `commit`, which `git show` on the server's repository
# gives. The file wins where it and the capture contract's tables differ
# (capture contract §7). The commit is on the server's `main`.
CAPTURE_VERDICTS = {
    "path": "tests/testdata/capture_verdicts.json",
    "source": "ops/testdata/capture_verdicts.json",
    "repository": "one-shot",
    "commit": "9e9f4d344dc2399734b2657c83818d5cf01c23d8",
    "branch": "main",
    "copied": "2026-12-13",
    "sha256": "4d754a9b10057f7fc80a1054a98010107dcf05f53a239114b16932fe9c980e70",
}

# --- `connection`, capture contract §1 ------------------------------------------

# On every `/context` answer. It is absent from the answer of a server without
# this round, and from a `422 no_branch` refusal.
CONNECTION_KEYS = ("scopes", "branch")
BRANCH_KEYS = ("state", "name", "reason")
BRANCH_STATES = ("bound", "assigned", "pending", "failed", "none")

# `branch.reason` is set only for `failed`, as the provisioning row's
# `refused_reason`. These two re-arm through `…/provision` (§2, §6 step 3).
REARMING_REASONS = ("level_lost", "stranded")

# --- `capture`, capture contract §4 ---------------------------------------------

# Present only in the answer to a request that sent `capture_since`.
CAPTURE_KEYS = ("as_of", "failed", "more", "last_done_at")
CAPTURE_FAILED_KEYS = ("id", "session_ref", "reason", "decided_at")
CAPTURE_FAILED_LIMIT = 5
CAPTURE_SINCE_KEY = "capture_since"

BAD_CAPTURE_SINCE = "bad_capture_since"
BAD_CAPTURE_SINCE_STATUS = 422

# --- the provision `202`, capture contract §2 -----------------------------------

# `notice` is present only when this request created the provisioning row.
PROVISION_PENDING_KEYS = ("status", "repo", "retry_after_seconds", "notice")
PROVISION_PENDING_STATUS = 202
PROVISION_PENDING_BODY_STATUS = "pending"

# --- the REST `/context` route, capture contract §10 ----------------------------

CONTEXT_PATH = "/v1/repos/{org}/{repo}/context"
CONTEXT_REQUEST_KEYS = (
    "query",
    "ref",
    "asker",
    "session_ref",
    "source_surface",
    "branch",
    "token_budget",
    "exclude_facts",
    "standing",
    "preview",
    "capture_since",
)
CONTEXT_ANSWER_KEYS = (
    "lines",
    "text",
    "budget",
    "floor",
    "best_score",
    "recall",
    "closure",
    "level",
    "overflow",
    "term_overflow",
    "pull_id",
    "recent_writes",
    "connection",
    "capture",
)

# The route carries none of these. The MCP layer adds them.
CONTEXT_NOT_ANSWERED = ("repo", "repo_basis")

SOURCE_SURFACE_PATTERN = r"^[a-z0-9][a-z0-9-]{0,31}$"
SURFACE_CLAUDE_CODE = "claude-code"
SURFACE_COWORK = "cowork"

BAD_SURFACE = "bad_surface"
BAD_SURFACE_STATUS = 422

# The REST `no_branch` refusal reuses `REFUSALS["no_branch"]`, status 422.
NO_BRANCH = "no_branch"
NO_BRANCH_STATUS = 422

# --- `PUT …/client-binding`, capture contract §2 --------------------------------

CLIENT_BINDING_PATH = "/v1/repos/{org}/{repo}/client-binding"
CLIENT_BINDING_REPLACE_KEY = "replace"
CLIENT_BINDING_BAD_JSON = "bad_json"
CLIENT_BINDING_BAD_JSON_STATUS = 400
CLIENT_BINDING_ALREADY_BOUND = "already_bound"
CLIENT_BINDING_ALREADY_BOUND_STATUS = 409
# `409 already_bound` names the current branch in this key, at the top level of
# the body beside `error` (server plan Task 1.4).
CLIENT_BINDING_ALREADY_BOUND_KEY = "branch"

# The message of server plan Task 1.4. `{branch}` is the current branch.
CLIENT_BINDING_ALREADY_BOUND_TEXT = (
    "This connection already writes on {branch} in {org}/{repo}, so nothing changed. "
    'Send `"replace": true` to move it.'
)

# --- the MCP cover for a pinned token, plan §7.1 row E38 ------------------------

# On the MCP route a token pinned to another repository is answered with the
# same code as a missing repository. Only REST answers `wrong_repo`.
WRONG_REPO = "wrong_repo"
WRONG_REPO_STATUS = 403
MCP_PINNED_ELSEWHERE_CODE = "no_such_repo"

# Each pin's source. A name here holds the sections that fix it. The plan's
# row, E14 to E38, is named where the contract does not state the pin.
CAPTURE_SOURCES = {
    "CAPTURE_VERDICTS": "plan §5.7, the record of the copy. The owner set the pin on 2026-12-11. Capture contract §9",
    "CONNECTION_KEYS": "capture contract §1, plan §7.1 row E14",
    "BRANCH_KEYS": "capture contract §1, plan §7.1 row E14",
    "BRANCH_STATES": "capture contract §1 `branch.state`",
    "REARMING_REASONS": "capture contract §1 `branch.reason`, §2 the re-arm, §6 step 3, plan §7.1 row E24",
    "CAPTURE_KEYS": "capture contract §4, plan §7.1 row E17",
    "CAPTURE_FAILED_KEYS": "capture contract §4 `failed` rows",
    "CAPTURE_FAILED_LIMIT": 'capture contract §4, "at most 5"',
    "CAPTURE_SINCE_KEY": "capture contract §4, §10 request table. The REST route only",
    "BAD_CAPTURE_SINCE": 'capture contract §4, "A malformed `capture_since` answers `422 bad_capture_since`"',
    "BAD_CAPTURE_SINCE_STATUS": "capture contract §4",
    "PROVISION_PENDING_KEYS": "capture contract §2 the `202` example. `notice` only when the request made the row, plan §7.1 row E15",
    "PROVISION_PENDING_STATUS": "capture contract §2",
    "PROVISION_PENDING_BODY_STATUS": "capture contract §2 the `202` example",
    "CONTEXT_PATH": "capture contract §10, plan §7.1 row E31",
    "CONTEXT_REQUEST_KEYS": "capture contract §10 request table, plan §7.1 row E31",
    "CONTEXT_ANSWER_KEYS": "capture contract §10 answer example. `connection` and `capture` arrive with this round",
    "CONTEXT_NOT_ANSWERED": 'capture contract §10, "The structured fields `repo` and `repo_basis` are MCP only"',
    "SOURCE_SURFACE_PATTERN": "capture contract §10, `agentapi/internal/api/ingest.go:38`, plan §7.1 row E36",
    "SURFACE_CLAUDE_CODE": 'capture contract §10, "Send `claude-code` from Claude Code"',
    "SURFACE_COWORK": 'capture contract §10, "`cowork` is accepted", handoff answer to S25',
    "BAD_SURFACE": "capture contract §10 refusals table, `context.go:284`",
    "BAD_SURFACE_STATUS": "capture contract §10 refusals table",
    "NO_BRANCH": "capture contract §1 and §6 step 1, `binding.go` `unboundRefusal`, plan §7.1 row E23",
    "NO_BRANCH_STATUS": 'capture contract §1, §6 step 1. The message is `REFUSALS["no_branch"]`',
    "CLIENT_BINDING_PATH": "capture contract §2, and contract §8 for the full path, plan §7.1 row E25",
    "CLIENT_BINDING_REPLACE_KEY": "capture contract §2, plan §7.1 rows E25 and E34. Ruling 24",
    "CLIENT_BINDING_BAD_JSON": "capture contract §2, `client_bind.go:54`, plan §7.1 row E34. Until the server's Task 1.4 deploys",
    "CLIENT_BINDING_BAD_JSON_STATUS": "capture contract §2, `400 bad_json`",
    "CLIENT_BINDING_ALREADY_BOUND": "capture contract §2, plan §7.1 row E34",
    "CLIENT_BINDING_ALREADY_BOUND_STATUS": "capture contract §2, `409 already_bound`",
    "CLIENT_BINDING_ALREADY_BOUND_TEXT": "server plan Task 1.4, the handler's sentence",
    "CLIENT_BINDING_ALREADY_BOUND_KEY": 'capture contract §2, "naming the current branch in `branch`". Server plan Task 1.4, top level beside `error`',
    "WRONG_REPO": "capture contract §7, the `wrong_repo` row, plan §7.1 row E28",
    "WRONG_REPO_STATUS": 'plan §5.15 and §7.1 row E38, "Only REST answers `403 wrong_repo`"',
    "MCP_PINNED_ELSEWHERE_CODE": "plan §7.1 row E38, the coordinator's reading of `auth_bridge.go:458-461`. No contract states it",
}

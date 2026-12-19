# Capture Rulings — Client Contract

**For:** the plugin's agent in `semantic-ly/claude-plugins`.
**Server plan:** [2026-12-10-capture-rulings-server.md](2026-12-10-capture-rulings-server.md), Phase B, accepted by the owner on 2026-12-10.
**Rulings:** `DECISIONS.md` §30 once the server's Task 0.1 lands. Until then they are cited as "draft 30.N".

## Before deployment

Until the server ships this round, none of the fields below exist. A client that finds `connection` absent from a `/context` answer behaves as it does today.

## 1. `/context` → `connection`

This object appears on every `/context` answer. That covers `POST /v1/repos/{org}/{repo}/context` and the MCP `recall` tool's structured content.

```json
"connection": {
  "scopes": ["read", "write"],
  "branch": {"state": "bound", "name": "agents/jordan", "reason": null}
}
```

| Field | Values |
|---|---|
| `scopes` | The presenting credential's scopes. A repository token's scopes are fixed when it is minted |
| `branch.state` | `bound` (this connection's own binding), `assigned` (an admin's reader assignment), `pending` (being created), `failed`, `none` |
| `branch.name` | Set only for `bound` and `assigned`. Otherwise `null` |
| `branch.reason` | Set only for `failed`, as the provisioning row's `refused_reason`, for example `level_lost` or `stranded`. Otherwise `null` |

The answer's existing `level` field is unchanged. It is the holder's live level, which can reach `write` while `scopes` still lacks it.

`/context` does not always answer. A credential that carries the `write` scope, held by someone at `write`, on a connection with no binding and no pending provisioning row, is refused `422 no_branch` before the read (`agentapi/internal/api/binding.go`, `unboundRefusal`). That refusal carries no `connection` and no `capture`. Section 6 step 1 says what to do with it. A credential without the `write` scope reads `main` and gets a full answer, `connection` included.

## 2. `POST /v1/repos/{org}/{repo}/provision` → `202`

```json
{"status": "pending", "repo": "acme/support", "retry_after_seconds": 2,
 "notice": "You hold write on acme/support, so Semantic.ly is creating your branch there."}
```

- `notice` is present only when this request created the provisioning row. A `202` for a row that already existed has no `notice`.
- Print `notice` as the hook's `systemMessage`.
- `200` (bound), `403` and `422 no_branch` are unchanged.
- The route re-arms a failed row whose reason is `level_lost` or `stranded`, and answers `202`. A `422 no_branch` from this route therefore means the row failed for a reason that does not re-arm. That answer opens `branch_failed`.
- The Claude Code connector's MCP calls arrive as an OAuth session keyed `(holder, <connector's client id>)`, a separate connection from `(holder, cli)`. Under a `.semanticly` file every connector call names its repository, and a named call never provisions, so the connector gets a branch only through the calls below.
- When the person picks the template's row at `login`'s or `init`'s prompt, the plugin sends `POST …/provision` with `{"client_id": "<connector's client id>"}` in that run, beside the `{}` call for the `cli` connection (rows 16 and 26). The server renders the template for the connector's own connection, so a template without `<client>` gives the `cli` connection's branch, which provisioning adopts, and a template with `<client>` gives each surface its own branch, as §26.8 intends. The plugin sends `{"client_id"}` in no other case.
- When the person picks a branch at the prompt that the template does not render, the plugin sends `PUT …/client-binding` naming that branch, with `"replace": true`, once, in that run (row 25). It sends `client-binding` in no other case.
- Once the server's Task 1.4 lands, `PUT …/client-binding` binds only a connection with no binding, or one already on the named branch. Over any other binding it answers `409 already_bound`, naming the current branch in `branch`, and writes nothing. `"replace": true` allows replacement (row 24). The decoder refuses `"replace"` with `400 bad_json` until Task 1.4 deploys (`agentapi/internal/api/client_bind.go:54`), so Task 1.4 deploys before the plugin's release.

## 3. MCP notice while an OAuth connection's branch is pending

This item is informational. The plugin does nothing with it.

The `remember` call that makes a provisioning row is refused `409 branch_pending`, because the branch does not exist yet. So the notice must ride a refusal, and a dropped reply must not lose it. While the connection's provisioning row for a repository is pending, every MCP tool result for that connection and repository carries a notice line, error results included. Once the branch is bound or the provisioning has failed, no result carries it (row 27). The line reads as follows.

```
[semanticly · notice] <N1> <N2>
```

The same results' structured content carries `"branch_notice": "<N1> <N2>"`. The model relays it.

- **N1.** "You hold write on {org}/{repo}, so Semantic.ly is creating your branch there."
- **N2.** "Through this connection, Claude decides what to save to {org}/{repo}. It saves only when it calls one of Semantic.ly's two saving tools. remember sends facts that Claude writes. Semantic.ly saves them to your branch. ingest sends a session transcript or a document for Semantic.ly to extract facts from. A transcript's facts reach your branch after extraction. A document saves nothing until a person confirms it in Semantic.ly's console. If you set either tool to Always allow, Claude calls it without asking you each time."

Where the line sits depends on the result.

- **A success result.** The notice line leads `content[0]`'s text, ahead of the first-call line when that line is present. `structuredContent` gains `"branch_notice"`.
- **An error result.** `content[0]` is unchanged, exactly `"<code>: <message>"`, so the code stays first. The notice line is a second text block, `content[1]`. `structuredContent` keeps `"error"` and the refusal's own fields, such as `"retry_after_seconds"`, unchanged, and adds a top-level `"branch_notice"` beside them.

A genuine notice takes only these two positions. On a success result it is the first line of `content[0]`. On an error result it is `content[1]`, after the unchanged `"<code>: <message>"` block.

Only the server sets `structuredContent.branch_notice`. It is a top-level key, the server fixes every top-level key of a result's structured content, and no caller or stored value can create one. A program that reads the result trusts only `branch_notice`. A model that relays the text line accepts it only in the two positions above and only when it says what N1 and N2 say.

After the server plan's Task 2.0, no value the server inserts into an error result's text can hold a line break or the notice marker. Each passes through `SingleLine` and then `NeutraliseMarkers`, which turns `[` and `]` into `(` and `)`. Look-alike brackets, for example `⟦` and `【`, are not neutralised.

A client matches a refusal on `structuredContent.error.code`. `content[0].text` still begins with `"<code>: "`, so a text match also keeps working. The first-call line appears only on an answered `recall`, never on an error result.

A first `remember` on `acme/support` while its branch is being created answers this `CallToolResult`.

```json
{
  "isError": true,
  "content": [
    {
      "type": "text",
      "text": "branch_pending: This connection's branch in `acme/support` is still being created, so nothing was written. Send the same call again after `retry_after_seconds`."
    },
    {
      "type": "text",
      "text": "[semanticly · notice] You hold write on acme/support, so Semantic.ly is creating your branch there. Through this connection, Claude decides what to save to acme/support. It saves only when it calls one of Semantic.ly's two saving tools. remember sends facts that Claude writes. Semantic.ly saves them to your branch. ingest sends a session transcript or a document for Semantic.ly to extract facts from. A transcript's facts reach your branch after extraction. A document saves nothing until a person confirms it in Semantic.ly's console. If you set either tool to Always allow, Claude calls it without asking you each time."
    }
  ],
  "structuredContent": {
    "error": {
      "code": "branch_pending",
      "message": "This connection's branch in `acme/support` is still being created, so nothing was written. Send the same call again after `retry_after_seconds`."
    },
    "retry_after_seconds": 5,
    "branch_notice": "You hold write on acme/support, so Semantic.ly is creating your branch there. Through this connection, Claude decides what to save to acme/support. It saves only when it calls one of Semantic.ly's two saving tools. remember sends facts that Claude writes. Semantic.ly saves them to your branch. ingest sends a session transcript or a document for Semantic.ly to extract facts from. A transcript's facts reach your branch after extraction. A document saves nothing until a person confirms it in Semantic.ly's console. If you set either tool to Always allow, Claude calls it without asking you each time."
  }
}
```

The console's connections page shows N2 without "to {org}/{repo}".

## 4. `/context` request `capture_since` → `capture`

Send `capture_since` (RFC3339) on the session-start `/context` call. Use the `capture.as_of` stored from the previous session start. On the first session, send the time the plugin was installed or signed in.

`capture_since` is a field of the REST route, `POST /v1/repos/{org}/{repo}/context`, only. The MCP `recall` tool does not declare it, and its closed argument decode refuses an undeclared argument with `unknown_argument`, so the hook never sends it there.

The REST route's body decode is open, because `decodeContextRequest` ignores fields it does not know. A server from before this round answers `200` without `capture`, so sending the field is always safe. The client knows a server has this round when `capture` is present in an answer to a request that sent `capture_since`. When it is absent, keep the stored `as_of` unchanged and tell nothing about asynchronous failures.

```json
"capture": {
  "as_of": "2026-12-10T14:00:00Z",
  "failed": [
    {"id": "9b1…", "session_ref": "…", "reason": "extraction_failed", "decided_at": "2026-12-10T13:02:11Z"}
  ],
  "more": 0,
  "last_done_at": "2026-12-10T11:40:03Z"
}
```

| Field | Meaning |
|---|---|
| `as_of` | The server's time at the answer. Store it and send it next session |
| `failed` | The signed-in person's own transcript batches on this repository that ended refused after `capture_since`, newest first, at most 5 |
| `more` | How many more such batches exist beyond the 5 |
| `last_done_at` | The newest time one of the person's transcript batches on this repository ended `done`, at any time. `null` if none has |
| `reason` | Look it up in `capture_verdicts.json` → `reasons` |

- `capture` is absent when `capture_since` is absent.
- A malformed `capture_since` answers `422 bad_capture_since`.
- A `capture_since` in the future returns an empty `failed`.
- Rows carry no text. The person-facing sentence comes from the fixture (section 8).

## 5. Tell once

A **condition** is a kind of failure with one sentence and one end. Every code and reason maps to at most one condition (section 7).

- A failure that clears on resend is never told (owner's ruling, 2026-12-11). A row whose `tell` and `resend` are both yes carries `tell_when: resend_fails`. Its first failure only arms the condition. The condition opens when the resend of the same content also fails, and a `2xx` in between disarms it silently. The `SessionStart` sweep runs asynchronously, so a condition armed at `SessionEnd` is not told at the next session start before the sweep has resent the content.
- A condition is told when it opens, and never again while it stays open. That holds whether it shows up in a synchronous answer, in `capture.failed` rows, or both.
- Several codes or rows that map to one open condition are told once.
- A condition is shown only at a moment the client can show text, which in practice is the next session start. A condition that has ended by then is never shown. Evaluate every end in section 6's pass before telling anything.
- A condition ends silently. Ruling 10 bars any receipt, and that includes "it works again".
- Keep the open conditions in local state, keyed by scope and condition. The scope is the repository, except where the table says server.

| Condition | Scope | Ends when |
|---|---|---|
| `outage` | server | An ingest post to any repository is answered `2xx` |
| `signed_out` | server | A mint through `POST /mcp/cli-token` succeeds, which in practice follows `semanticly login` |
| `revoked` | repository | The person runs `semanticly login` or `semanticly init` for that repository |
| `unknown` | repository | An ingest post to that repository is answered `2xx`, or, for a reason, `capture.last_done_at` is later than the newest `decided_at` among this condition's rows |
| `extraction` | repository | `capture.last_done_at` is later than the newest `decided_at` among this condition's rows |
| `daily_cap` | repository | `capture.last_done_at` is later than the newest `decided_at` among `daily_cap` rows. The cap is per day, so a refusal on a later day opens the condition again |
| `not_extracted` | repository | `capture.last_done_at` is later than the newest `decided_at` among this condition's rows |
| `branch_failed` | repository | `connection.branch.state` becomes `bound` |
| `no_write` | repository | A session-start `/context` reports `level` at `write` or above |
| `no_repo` | repository | Any call to that repository is answered `2xx` |
| `ingest_disabled` | repository | An ingest post to that repository is answered `2xx` |
| `client_fault` | repository | An ingest post to that repository is answered `2xx`, including the retry below |
| `not_captured` | repository | An ingest post to that repository is answered `2xx` |
| `slice_refused` | repository | An ingest post to that repository is answered `2xx` |

While `client_fault` is open for a repository, the plugin makes one attempt to send that repository's waiting content at each session start, silently, under the usual re-mint rules (`wrong_repo`'s row in section 7). The attempt never tells anything, whatever it is answered. The condition is told once, when it opens, and ends on the first `2xx`.

## 6. The session-start hook, in order

1. Call `/context` with `capture_since`. If it answers `401 invalid_token`, open `revoked` and stop. Never mint a replacement for a revoked token. If it answers `422 no_branch`, go to step 3 and call `POST …/provision`. That refusal reaches only a `write`-scoped credential held at `write`, so step 2 has nothing to do. The stored `as_of` stays unchanged, so the next answered session start reports the failures this one could not.
2. If `level` is `write` or above and `connection.scopes` lacks `write`, re-mint the repository token once through `POST /mcp/cli-token`. A `401` from the mint opens `signed_out`. A `429` means try at the next session start, and nothing is told. The `429` carries a `Retry-After` header as whole seconds, never a date, and the same figure as `retry_after_seconds` in the body beside `error`. The figure is the seconds until the UTC hour rolls, at least 1.
3. If `level` is `write` or above and `connection.branch.state` is `none`, or `failed` with reason `level_lost` or `stranded`, call `POST …/provision`, and print any `notice`. A `422 no_branch` from that call opens `branch_failed` (section 2).
4. If `connection.branch.state` is `failed` with any other reason, open `branch_failed`.
5. Map each `capture.failed` row through `reasons`. A `tell: true` row without `tell_when` opens its condition. A row with `tell_when: resend_fails` arms its condition, and opens it only when the same content has already been resent once and failed again (section 5). Close any condition section 5 says has ended.
6. Below `write`, send nothing for capture. This rule is standing.

The `recent_writes` sentence the hook prints today stays.

## 7. `tell` and `resend`

`resend: yes` means the content stays past the server's cursor and is posted again later. `resend: no` means it is not posted again. A synchronous `4xx` records no batch, so the cursor does not move past it. The next post from the cursor sends the same content again, and its condition stays open and is not told again.

### Synchronous codes (`/ingest`, MCP `ingest`, `POST /mcp/cli-token`)

| Code | `tell` | `resend` | Condition |
|---|---|---|---|
| `branch_pending` | no | yes | — |
| `rate_limited` | no | yes, after `retry_after_seconds` | — |
| `no_branch` | no | yes, once step 3 has asked for the branch | — |
| `token_expired` | no | yes, after a re-mint. The client decides when to re-mint. Until it does, the cursor stays put and the content waits. Tell only if a re-mint is refused | `signed_out` if refused |
| `invalid_token` | yes | no. Never re-mint. The token was revoked, or no longer exists | `revoked` |
| `missing_token`, `cli_token_required` | yes | no | `signed_out` |
| `wrong_repo` | no | yes, after a re-mint for the path's repository. The token is pinned to another repository, and the content waits behind the cursor. Tell if the re-mint is refused, or if the resend after a successful re-mint is answered `wrong_repo` again | `signed_out` if the re-mint is refused, `client_fault` if the resend is refused again |
| `no_home_org` | no | no | —. Only the unscoped mint at `semanticly login` answers it, and the CLI prints the server's sentence to the person running it |
| `missing_scope` | no | yes, after a re-mint. The client decides when to re-mint. Until it does, the cursor stays put and the content waits. Tell only if a re-mint is refused | `signed_out` if refused |
| `unavailable` | yes | yes | `outage` |
| `authkit_unavailable` | yes | yes | `outage` |
| `queue_unavailable` | yes | yes | `outage` |
| `ingest_failed` | yes | yes | `outage` |
| `internal` | yes | yes | `outage` |
| `writer_branch_unavailable` | yes | yes | `outage` |
| `insufficient_level` | yes | no | `no_write` |
| `no_such_repo` | yes | no | `no_repo` |
| `ingest_disabled` | yes | no | `ingest_disabled` |
| `empty_slice` | no | no | — |
| `import_open` | no | no | —. Document imports only, so a session post never meets it |
| `repo_unresolved`, `repo_unconfirmed` | yes | no | `slice_refused`. A capture upload always names its repository, so capture meets them only through a client fault |
| every other `400` or `422` body code, `refused_content`, `branch_mismatch`, `main_is_protected` | yes | no | `slice_refused` |

### Asynchronous reasons (`capture.failed[].reason`)

| Reason | `tell` | `resend` | Condition |
|---|---|---|---|
| `daily_cap` | yes | yes. The cursor does not advance | `daily_cap` |
| `extraction_failed` | yes | yes | `extraction` |
| `stranded` | yes | yes | `extraction` |
| `queue_unavailable` | yes | yes | `outage` |
| `ingest_disabled` | yes | no | `ingest_disabled` |
| `not_json`, `missing_facts`, `missing_field`, `empty_field`, `bad_topics`, `bad_assertions`, `no_text_part`, `provider_rejected`, `unknown_branch`, `not_utf8`, `not_an_object`, `facts_not_a_list`, `candidate_not_an_object`, `field_not_a_string`, `topic_too_long`, `bad_source_role`, `confidence_not_a_number`, `confidence_out_of_range`, `truncated`, `model_refusal` | yes | no | `not_extracted` |
| `bad_aliases`, `bad_candidate_kind`, `duplicate_ref`, `term_on_claim`, `term_too_long` | yes | no | `not_extracted`. Document imports only, so a session capture never meets them |
| `no_principal` | no | no | — |

### Client-only outcomes

| Outcome | `tell` | `resend` | Condition |
|---|---|---|---|
| No answer from the server (connection refused, DNS failure, timeout) | yes | yes | `outage` |

`refused_content` on this road flags a secret-shaped `session_ref`, `last_uuid` or `after`, values the plugin generates. The server never scans the slice text at this point.

### A session no later run resends

A Cowork task has no later run that sends its content again, so content it leaves unsent is lost, not waiting. The rule below applies to any session of that kind.

- Inside the task, a failed post is carried by the task's later posts, because the cursor stays put.
- When the task's last post ends without a `2xx`, after any resend the client makes before the task ends, a row with `resend: true` opens `not_captured` at once. `tell_when`, `resend_after` and `on_repeat` do not apply.
- A `capture.failed` row for such a session whose reason's row has `resend: true` opens `not_captured` the same way.
- A row with `resend: false` keeps its own condition.
- A re-mint refused with `401` still opens `signed_out`, because that is the condition the person can act on.

### Anything else

A code or reason missing from the client's copy of `capture_verdicts.json` takes the fixture's `default` row.

| Outcome | `tell` | `resend` | Condition |
|---|---|---|---|
| A code or reason the copy does not hold | yes | no | `unknown` |

`capture_verdicts.json` is the authority on exact membership. The server's guard tests fail when a code or reason it can produce is missing from the file.

## 8. Sentences

These come from `capture_verdicts.json` → `conditions`. `{repo}` is `org/slug`.

| Condition | Sentence |
|---|---|
| `revoked` | "This machine's access to {repo} was revoked, or is no longer valid, so capture there has stopped. Run `semanticly login` to sign in again." |
| `unknown` | "Semantic.ly could not capture part of a session in {repo}. The reason, {code}, is one this version of the plugin does not know." |
| `outage` | "Semantic.ly could not accept the capture, so it is waiting." |
| `signed_out` | "Semantic.ly could not renew this machine's access, so capture has stopped. Run `semanticly login` to resume it." |
| `extraction` | "Semantic.ly could not extract facts from a recent session in {repo}. That session will be sent again." |
| `daily_cap` | "{repo} has reached its daily extraction limit, so capture there is waiting until the limit resets." |
| `not_extracted` | "Semantic.ly could not extract facts from part of a session in {repo}, so that part was not captured." |
| `branch_failed` | "Your branch in {repo} could not be created, so capture there has stopped. You can retry it on Semantic.ly's connections page." |
| `no_write` | "You do not hold write on {repo}, so capture there has stopped." |
| `no_repo` | "Semantic.ly cannot find {repo} for you, so capture there has stopped." |
| `ingest_disabled` | "{repo} has transcript extraction turned off, so this session was not captured." |
| `client_fault` | "The Semantic.ly plugin is sending {repo}'s capture with the wrong access, so capture there has stopped. The unsent part of the session is kept." |
| `not_captured` | "Semantic.ly could not capture part of a task in {repo}, and that part cannot be sent again." |
| `slice_refused` | "Semantic.ly refused a capture for {repo} because the request was malformed, so that part of the session was not captured." |

## 9. The fixture

- The file lives at [ops/testdata/capture_verdicts.json](../../ops/testdata/capture_verdicts.json). The server's Task 3.1 moved it there unchanged and added the guard tests. Copy it into the plugin's repository today. A change is made in `ops/testdata/capture_verdicts.json` and in the plugin's copy together.
- It joins `ingest_slice.json` and `relative_time.json` as fixtures with a copy there. Nothing compares the copies, so a change on either side needs the same change on the other.
- `codes`, `reasons`, `conditions` and `client` are objects keyed by name. `default` is one row.
- Each row in `codes`, `reasons`, `client` and `default` carries `tell` and `resend` as booleans, and `condition` as a name or `null`.
- A row may also carry `resend_after`, which names what the resend waits on (`retry_after_seconds`, `remint` or `provision`), `on_remint_refused`, which names the condition a refused re-mint opens, `on_repeat`, which names the condition the same code opens when it answers the resend after a successful re-mint, `tell_when`, and `note`. Only `wrong_repo` carries `on_repeat`, and it opens `client_fault` at once, because that refusal is already the resend failing. `tell_when: resend_fails` sits on every row whose `tell` and `resend` are both yes (section 5).
- `conditions` holds each condition's `scope`, `ends` and `sentence`, the `unknown` sentence included. No row names `branch_failed` or `not_captured`. Section 6 opens `branch_failed`, and section 7 opens `not_captured`. `{repo}` is `org/slug`, and `{code}` is the unknown code or reason.

## 10. The session-start read, `POST /v1/repos/{org}/{repo}/context`

The plugin's session-start read uses this route in place of MCP `recall`, because only the route takes `capture_since`. Authenticate with the repository's `cli` token. Refusals follow A7 §1.16 (`docs/prd/appendix/A7-errors-and-status-codes.md`). The handler is `agentapi/internal/api/context.go`.

### Request

Every key is optional, and an empty body is an empty request.

| Field | Type | Notes |
|---|---|---|
| `query` | string | What the session is about. Empty reads with no query |
| `ref` | string | A published tag. Omit to read the current state |
| `asker` | string | An opaque id for who asked |
| `session_ref` | string | The session's id. A bound writer that sends it gets `recent_writes` |
| `source_surface` | string | 1 to 32 characters of lowercase letters, digits and hyphens, starting with a letter or digit (`^[a-z0-9][a-z0-9-]{0,31}$`, `agentapi/internal/api/ingest.go:38`). The server holds no list of surfaces, so `cowork` is accepted. Send `claude-code` from Claude Code, because this route does not measure the surface on its own |
| `branch` | string | Leave unset. Anything but the connection's branch answers `422 branch_mismatch` |
| `token_budget` | int | `0` or absent means 800 |
| `exclude_facts` | string[] | Display ids or shas already in context |
| `standing` | bool | Send `true` at session start. MCP `recall` sets it on a session's first call by itself, and this route does not |
| `preview` | bool | Leave unset. It applies only to a `context:preview` token |
| `capture_since` | RFC3339 string | This round (section 4) |

### Refusals of the request body

| Code | Cause | What the client does |
|---|---|---|
| `422 bad_surface` | `source_surface` does not match the pattern above (`agentapi/internal/api/context.go:284`). `/ingest` answers the same fault as `bad_source_surface` | The read did not run, and nothing was recorded. Send the request again without `source_surface`, which the route accepts. Keep the stored `as_of` unchanged unless the second answer carries `capture`. Tell the person nothing, because the slug is the plugin's own |

### Answer

```json
{
  "lines": [{"n": 1, "layer": "standing", "label": "…", "anchor": "…", "display_id": "F-12",
             "sha": "sha256:…", "body": "…", "repo": "acme/support", "ref": "main",
             "branch": "main", "unreviewed": false, "merged_at": "…", "score": 0.82}],
  "text": "…the rendered block…",
  "budget": {"limit": 800, "used": 412, "term_limit": 200},
  "floor": 0.3,
  "best_score": 0.82,
  "recall": {"complete": true, "in_scope": 14, "reached": 9},
  "closure": {"scope_repos": 2, "closure_incomplete": false, "closure_omitted": 0},
  "level": "write",
  "overflow": 0,
  "term_overflow": 0,
  "pull_id": "…",
  "recent_writes": {"awaiting_review": 2, "waiting_on_quota": 0, "open_proposals": 1, "url": "…"},
  "connection": {"…": "section 1"},
  "capture": {"…": "section 4"}
}
```

- `anchor`, `merged_at`, `score`, `floor`, `best_score`, `recall`, `pull_id` and `recent_writes` are omitted when empty.
- `connection` (section 1) and `capture` (section 4) arrive with this round.
- `text` is the block to show the model. It is byte-identical to MCP `recall`'s text, less the first-call line.

### What differs from MCP `recall`

- **The facts and their order are the same.** `recall` dispatches in-process to this route and relays its body, and `TestRecallRelaysTheContextTextAndBodyOnTheFirstCall` pins that. This holds only when both calls read the same branch. The `cli` token reads the `(holder, cli)` connection's binding and the connector reads its own, so the two agree only when both connections write on one branch. Provisioning's adoption gives that under a template without `<client>`, and section 2's `client-binding` gives it for a branch the person chose.
- **This route carries no first-call line and no notice line.** Both are added by the MCP layer. The provisioning notice reaches the plugin as the `202`'s `notice` (section 2).
- **This route never provisions.** `provisionIfDue` runs only in the MCP auth bridge. The plugin asks for a branch itself (section 6 step 3).
- **The structured fields `repo` and `repo_basis` are MCP only.** The route's path names the repository, so the plugin already holds both.

## Not in this contract

- Everything the browser extension needs from the server. That is Part 2.
- AB26's other client items. Those are the hook treating permanent refusals as transient, which section 7 now settles, and `cmd_ingest --json` returning before the truncation notice. They remain the plugin's to fix.

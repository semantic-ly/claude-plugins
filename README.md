> **Superseded in part:** the account of the default repository as a destination, and the `member_default` and `org_default` bases, predate platform `DECISIONS.md` §32 (§32.3, §32.31). The PRD in `semantic-ly/platform` `docs/prd/` and DECISIONS §32 decide; a later release rewrites it. Kept for history until then.

# Semantic.ly for Claude

> **Version 0.2.0 is not for testers.** It is for the owner's own use. Before
> any tester installs it, this work returns:
>
> - Telling you in the session when a capture upload fails (Tasks 14 and 15).
> - The server's notice about a branch still being created, and, when your
>   access to a repository rises to write, the wait until `semanticly login`
>   has shown you the change (Task 8).
> - Tests that guard each README sentence (R-35 to R-69, not yet written).
> - The owner's rule of 2026-12-12 that no version ships the skill's changes
>   (Task 6) without Task 8.
> - The skill's line for a branch still being created when the result shows
>   no number, or when the model cannot wait (Task 6.3).
> - The first-session line under a `.semanticly` file (Task 22).
> - A new sentence from `login` on a project's `.semanticly` file, and a
>   session start that shows it once (Task 23).
> - The notice for a refused token that cannot be deleted (Task 25).
>
> Nothing in the list is described below as something the plugin does.

Semantic.ly is a memory store for AI agents. This plugin connects Claude to a
Semantic.ly repository, so facts your team has recorded are recalled into each
session and new facts are extracted from your sessions.

The service is invitation-only during testing. Nothing here works until we
have invited you.

## What the plugin sends to Semantic.ly

A repository is one shared memory on Semantic.ly. Its name is written
`org/name`, such as `acme/support`. The plugin's hooks, and its commands in
Claude Code, send to `https://api.semantic.ly`, or to the host you set for
it. The plugin's connector always sends to `https://api.semantic.ly/mcp`,
whatever host you set. When the `HTTPS_PROXY` environment variable names a
proxy, the CLI's requests go through it. On macOS and Windows, a proxy in the
system's network settings counts too. `semanticly login` also talks to the
sign-in service named by the host you set. Each recall and each upload is for
one repository.

In Claude Code, the plugin's hooks and its three commands send nothing
before you sign in with `semanticly login`. A token in the
`SEMANTICLY_TOKEN` environment variable counts as signed in. Claude's own
tool calls go through a Semantic.ly connector, which has its own sign-in.
In the terminal that is the plugin's connector. When you also connected
Semantic.ly in Claude.ai, Claude Code uses that connector instead in VS
Code, in `claude -p` and in the Agent SDK, as "When you also use
Semantic.ly in Claude.ai" says.
Claude can also run `/semanticly:recall` or `/semanticly:remember` itself,
which sends through the CLI and needs `semanticly login`. It runs
`/semanticly:remember` by itself only where the session shows it the
Semantic.ly `remember` tool. In Cowork or a Claude.ai chat, the three
commands go through the plugin's connector too.
There they need only the connector's sign-in, and they send under a
repository you or the project's instructions named, or else the one
Semantic.ly finds for the connection in the order "Which repository Claude
uses" gives. They send no search text and no fact until a repository
applies.

In Claude Code, the repository for a project comes from the first of two
places.

1. A `.semanticly` file in the project folder or in a folder above it. The
   file names one repository.
2. A default that an admin of your organization set for the organization or
   for you.

With neither, the hooks recall nothing and upload nothing from that project.
While you are signed in, each session start still asks which repositories
you can read, as the second table below shows.

A session start is the start of a session. A resume, a clear and a
compaction of a session each count as one too.

### When your organization has a default

After you sign in, when an organization default applies to you, all of this
is true.

- Every prompt in every project on this machine is sent as a search query to
  the default repository, including projects that have nothing to do with
  the organization. Setting `"prompt_recall": false` in
  `~/.semanticly/config.json` stops these queries. Write `false` without
  quotes. Any other value leaves per-prompt recall on. The setting does not
  stop a search Claude makes itself through the connector or with
  `/semanticly:recall`.
- Every session in every project is uploaded to the default repository for
  extraction. The first session in a project uploads that project's earlier
  transcripts, including ones from before you installed the plugin.
- When you can write to the default repository, the project and feedback
  entries in Claude Code's own memory directory are uploaded to it too, from
  every project in which a session runs.
- A project with a `.semanticly` file sends its recall and capture to the
  repository that file names, and nowhere else.

Setting `"capture": false` in `~/.semanticly/config.json` stops the uploads
in the second and third statements, in every project on this machine. Recall
keeps running. The hooks read the setting at each upload. If you set it back
to true during a session, that session's uploads start again.

`semanticly login`, run in a terminal, prints these statements and names the
repository before it finishes. In Claude Code and in your own terminal, the
plugin's hooks and its `semanticly` commands send nothing under a default
until `login` has shown you its statements in a terminal on this machine.
Run without a terminal, `login` prints the statements and stops there. It
records nothing, requests no token for the default and creates no branch. A
shell that Claude Code starts counts as no terminal, so run `login` in your
own terminal, outside Claude Code.

An admin can set a default after you signed in. In Claude Code, the plugin's
hooks and commands then send nothing under it. Each session start asks only
which repositories you can read, and Claude is told that the default waits
for you. Claude's own calls through the plugin's connector can still reach
the default. Until you run `login`, the plugin tells Claude to call one only
when you ask, and to tell you first. Run `semanticly login` in a terminal to
read the statements and turn the default on. The hooks start sending at the
next session start after that, in every project. A compaction or a resume of
a running session is such a start.

Expect everything above. The cases below send less or send later, and you
should not rely on any of them.

The plugin sends later in these cases.

- While your branch is still being created, uploads and earlier transcripts
  wait. The first session start after the branch exists uploads them.
- The background upload of earlier transcripts reads what the session start
  recorded. When it finds no fresh record within 20 seconds, the earlier
  transcripts wait for the next session start. A session run with
  `claude -p` can end before the background upload finishes.
- Under a default, the repository's token can expire while a session is
  open. Tokens last 24 hours. That session's uploads then wait. The next
  session start requests a new token and uploads them.

The plugin's hooks send nothing from a session in these cases.

- A default applies, and `semanticly login` has not shown you its statements
  in a terminal on this machine. The same holds when your access to the
  repository rose from read to write since `login` last showed them. A
  session that was already open when you ran `login` stays silent until its
  next session start, and a compaction or a resume counts as one.
- The server refused your branch. No prompt is sent, and the hooks recall
  and upload nothing. Each session start checks again.
- The plugin could not check which repository the project uses. The message
  at session start says so, where Claude Code shows it. The hooks send
  nothing until the next session start, unless a `.semanticly` file is added
  to the project. A compaction or a resume counts as a session start.
- The session has been open for more than 7 days with no resume, clear or
  compaction. The hooks stop sending from it until its next session start.
- The session is a fork, and no `.semanticly` file applies. The plugin's
  session-start hook does not run for a forked session, so under a default
  the hooks send nothing from it. Under a `.semanticly` file, a fork's
  prompts and its transcript still go to the file's repository.

A `.semanticly` file added to the project during a session applies at your
next prompt, and prompts then go to the repository it names. The session,
and the project and feedback entries of Claude Code's memory for the
project, are uploaded there once the hooks' recall shows you can write to
it. That recall is the one at session start or with each prompt, and
`/semanticly:recall` and Claude's own calls do not count. The first upload
holds the whole session, including what you wrote before the file was
added, unless the session already uploaded there.

The plugin leaves a transcript out of the default in these cases.

- This machine recorded the session under another repository, a
  `.semanticly` file's or an earlier default's. The record is a file under
  `~/.semanticly`. This includes the session in which you deleted the
  `.semanticly` file.
- The session left no record on this machine, and the same project folder
  holds a session that was recorded under another repository. The plugin
  cannot tell where the unrecorded session went.

Three kinds of session have no such record, and the default can receive
them.

- A session in a project folder where no session was ever recorded under
  another repository. Sessions from before you installed the plugin are of
  this kind.
- A session during which a `.semanticly` file was added and removed again
  between two session starts.
- A session whose record was lost, because `~/.semanticly` was deleted or a
  session start was cut off.

The reverse holds too. A `.semanticly` file added to a project uploads that
project's earlier transcripts to the file's repository, including sessions
that ran under a default.

A `.semanticly` file can come with a project you clone. When it names a
repository and this computer holds no token for it, the first upload or
`remember` in that project requests a token with your sign-in alone,
without `semanticly init`. That first upload can be the background upload
of earlier transcripts at a session start, so the token request can go out
as the session opens, before you type anything. Once you can write to that
repository, the project's sessions, its earlier transcripts and the project
and feedback entries of Claude Code's memory for it are uploaded there. This
holds when the file names your organization's default too, before
`semanticly login` has shown you that default's statements.

A `.semanticly` file sends a project's uploads to another repository, and it
does not stop them. `"capture": false` stops them. To stop all sending, turn
the plugin off with `claude plugin disable semanticly@semanticly`, or
uninstall it. A copy of the plugin you added in Claude.ai or Cowork appears
in Claude Code as `semanticly@synced`. If that copy is on, turn it off too,
with `claude plugin disable semanticly@synced`.

### What is sent, and when

Every request to Semantic.ly carries your sign-in, except the requests that
start a sign-in. Claude Code may contact `https://api.semantic.ly/mcp` at the
start of a session to reach the plugin's connector before you have signed
the connector in, whatever host you set. That request carries no sign-in and
none of your text. Each tool call also sends the client's name and the CLI's
version. "Either" in a last column means a `.semanticly` file or a default.

#### Requests that carry your text

The first row carries none of your text. It is here because it brings facts
into every session.

| When | What is sent | Needs |
|---|---|---|
| Each session start | A recall request for the repository, with the session's id and no search text. The facts that come back are added to the session's context. When Semantic.ly says the token this computer holds for the repository has expired, or that it cannot write, the plugin deletes the token. Under a `.semanticly` file it then sends a request for a new token, as "Requests with no prompt and no transcript" says. Under a default it requests none. It sends the recall request once more, under the new token or under your sign-in, only when it was refused before it carried anything. Neither request holds a search text. | Either |
| Every prompt you submit | The text of the prompt, as a search query, with the session's id and the ids of the facts the session already holds. Claude's apps can put blocks of their own text ahead of your words, such as a `<system-reminder>` block. The plugin first removes every block of the form `<name>…</name>` that the prompt begins with, and the blank space around it, so a block of that form that you typed at the very start is removed too. It sends nothing for a prompt that holds nothing else, or whose first such block never closes. What is left is cut to its first 2,000 characters when it is longer. When Semantic.ly says the token this computer holds for the repository has expired, or that it cannot write, the plugin deletes the token. Under a `.semanticly` file it then sends a request for a new token, and under a default it requests none, as "Requests with no prompt and no transcript" says. It sends the recall request once more, under the new token or under your sign-in, only when it was refused before it carried anything, so an expired token never sends a prompt's text twice. You can turn this off. | Either |
| Before compaction and at session end | The session transcript since its last upload to the same repository, and the project and feedback entries from Claude Code's own memory directory for the project. The server extracts facts from both. The memory upload is labelled with a hash of Claude Code's folder name for the project, so the local path itself is not sent. You can turn this off. | Either, and write access |
| Each session start, in the background | The transcript of every earlier session in the project that has not been uploaded yet. This includes sessions from before you installed the plugin. Under a default, the project is whichever project the session is in, and the transcripts listed above are left out. You can turn this off. | Either, and write access |
| Whenever Claude decides to, in a Claude Code conversation | Claude's own tool calls through a Semantic.ly connector, the plugin's or the one you connected in Claude.ai. A `recall` carries the search text Claude wrote, and a `remember` carries the facts Claude wrote. A `resolve_terms` carries the text or terms Claude chose, and an `ingest` carries text Claude chose to send. A `list_repos` carries nothing. The skill has Claude recall at the start of a conversation about your work. Neither `"prompt_recall": false` nor `"capture": false` covers these calls. Claude can also run `/semanticly:recall` or `/semanticly:remember` itself, which sends its search text or fact through the CLI, as "Commands" below says, and needs `semanticly login`. It runs `/semanticly:remember` by itself only where the session shows it the Semantic.ly `remember` tool. | The connector connected and signed in. No `semanticly login` is needed |

#### Requests with no prompt and no transcript

None of these carries a prompt, a transcript, a file path or a project's
name.

| When | What is sent | Needs |
|---|---|---|
| `semanticly login` | Your sign-in. Then a request for the list of repositories you can read. When a default applies and you run `login` in your own terminal, a request for a token for the default repository. When you can also write there, two requests to create your branch, each sent again while the server says the branch is still being created, for up to 60 seconds. In a project with a `.semanticly` file, `login` does what the next row says. | Nothing |
| `semanticly login --repo`, `semanticly login` in a project with a `.semanticly` file, and `semanticly init`, each in your own terminal | A request for the list of repositories you can read, and a request for a token for the repository you name or pick. Then, for a repository you can write to, a request for its branches, and two requests that either bind the CLI and Claude Code to the branch you pick or create a branch of your own. They carry the repository's name, the branch's name and the id of Claude Code's connector. The request that binds Claude Code's connector replaces any branch the connector was bound to for that repository. For a repository you only read, `init` sends no branch request and binds nothing. When Semantic.ly says the token this computer holds has expired, `init` requests a new one and asks for the branches again. After a refusal for a missing scope, it does the same for the request that was refused, once, and it does so even for a token this computer requested less than an hour before. For an expired token it does neither when this computer requested that token less than an hour before. In one run it never replaces a token it requested itself, and it requests none after Semantic.ly refused your sign-in at a token request. Semantic.ly's limit of 20 token requests an hour still applies. Run without a terminal, `login` sends nothing after your sign-in and binds nothing. | Your sign-in |
| Each session start in a project with no `.semanticly` file, while you are signed in | A request for the list of repositories you can read, which also says whether a default applies. It has no arguments, so no session id is in it either. It is sent once at each session start, and a second time only when the first got no answer. The plugin sends it before anything else, so it knows the repository before a prompt or a transcript leaves the machine. | No `.semanticly` file |
| The same moments, under a default that `semanticly login` showed you | A request for a token for the default repository, at any session start where this machine holds none, whether you read the repository or write to it. When you can write to it, a request to create your branch or to report it, at every session start. When the run requested the repository's first token, a second branch request for Claude Code's connector. A token that replaces an expired one sends none. Under a default that `login` has not shown you, a session start sends the list request alone. A token lasts 24 hours. When Semantic.ly says it has expired or that it cannot write, the session start deletes it and requests a new one, and then sends the branch request a second time. When one of the plugin's hooks, a command or a hand-run CLI call meets the same answer, it deletes the token and requests none, and that session start or the next requests a new one. None of this happens for a token requested less than an hour before, or after Semantic.ly refused your sign-in at a token request. While Semantic.ly has asked the plugin to wait, no new token is requested. You do not need to run `semanticly login` for any of it, except after Semantic.ly refused your sign-in. A recall that met an expired token is sent once more under your sign-in only when it was refused before it carried anything. When the server refuses the token for another reason, or your keychain would not store one, no new token is requested until you run `semanticly login`. | A default |
| Before an upload from a project whose `.semanticly` file names the repository, by the plugin's hooks or by `semanticly ingest`, and when `semanticly remember` or `/semanticly:remember` writes there. Also after Semantic.ly refuses the token this computer holds for that repository, on an upload, a fact or a recall | A request for a token for the repository the file names, when this computer holds none, or when the plugin has deleted the one it held, as this row says below. It carries the repository's name. No branch request goes with it. A token requested this way may have no branch at first, and Semantic.ly then refuses its uploads and facts for want of a branch until you run `semanticly init` in that project or bind a branch in the console. Nothing is requested in a Cowork task on a Mac, or under `SEMANTICLY_TOKEN`. After Semantic.ly refuses the request, except when it asks you to sign in again or to wait, or after your keychain would not store a token, nothing is requested until you run `semanticly login --repo` or `semanticly init` in your own terminal. A token lasts 24 hours. When Semantic.ly says the token has expired or that it cannot write, the plugin deletes it and requests one new token in the same run. An upload or a fact is then sent again. A recall that met an expired token is sent again only when the refused request had not carried its search text, so an expired token sends no search text twice. It does not do so for a token it requested less than an hour before, and that hour holds in every run a hook starts, for every refusal but a missing scope, and for `/semanticly:init`. Only `semanticly init` in your own terminal, after a refusal for a missing scope, requests a new token inside the hour, as the row above says. Semantic.ly allows each person 20 token requests an hour. After it refuses one for that reason, the plugin's hooks, `semanticly remember` and `semanticly ingest` request none until the time Semantic.ly names has passed, or for five minutes when it names none. They wait the same way after a token request that Semantic.ly answers with an error of its own, or does not answer. `semanticly login` and `semanticly init`, run in your own terminal, send their request through such a wait. After Semantic.ly refuses your sign-in at a token request, the plugin requests no token for any repository until you run `semanticly login`. While the keychain still holds a token that Semantic.ly refused as expired or as unable to write, the plugin records the refusal and sends nothing under it. A recall, the session-start recall among them, and `semanticly export` go under your sign-in. `semanticly whoami` does not read your branch then, and `semanticly init` requests a new token before it reads the branch list. Every other request waits until the plugin has replaced the token. A token you set in `SEMANTICLY_TOKEN` is sent as you set it, whatever Semantic.ly has answered to it. The plugin keeps the time of each token request, and any wait, in `~/.semanticly/mint-times.json`. If that file, or its time for the repository, cannot be read, the hooks neither wait nor hold back a token request, and only Semantic.ly's limit applies. The plugin keeps the refused sign-in in `~/.semanticly/conditions.json`, and the time of your last `semanticly login` in `~/.semanticly/config.json`. For each refused token it keeps a file under `~/.semanticly/refused/`, with Semantic.ly's host and the repository, the reason, the time, the time that token was requested, and whether the refused request had carried anything of yours. None of these holds a token or anything made from one. If a file under `~/.semanticly/refused/` cannot be read, the plugin counts it as a refusal and holds back what it would hold back, and it does the same while `mint-times.json` cannot be read. If the plugin cannot write such a file, it deletes the refused token in place of keeping it. If it can neither record the refusal nor delete the token, later runs may send under that token until Semantic.ly refuses each call, and the plugin has no other guard for that case. If one of the other files cannot be read, the plugin sends as it would with nothing recorded there. | A `.semanticly` file |

#### Commands

In Claude Code, the `/semanticly:` commands run the CLI, as this table says.
In Cowork or a Claude.ai chat they go through the plugin's connector instead,
as "In Claude.ai, Claude Desktop and Cowork", later in this section, says.

Claude can also run one of these commands itself, without your asking, and
it then sends what the command sends when you run it. It runs
`/semanticly:remember` by itself only where the session shows it the
Semantic.ly `remember` tool.

| When | What is sent | Needs |
|---|---|---|
| `/semanticly:recall` | The text given to the command, by you or by Claude when it runs the command itself, as a search query. In a project with no `.semanticly` file, the list request goes first, once. When Semantic.ly says the token this computer holds for the repository has expired, or that it cannot write, the command does what "Requests with no prompt and no transcript" says for that case. Under a `.semanticly` file that names that repository it deletes the token and sends a request for a new token. Under a default that `semanticly login` showed you, in a folder that no `.semanticly` file covers, it deletes the token and requests none. In both cases it sends the query again only when it was refused before it carried anything, so the query goes to Semantic.ly once. In every other case nothing is deleted and nothing more is sent. | Either |
| `/semanticly:remember` | The fact, as Claude rewrote it, and its topic. In a project with no `.semanticly` file, the list request goes first, once. When the project's `.semanticly` file names a repository this computer holds no token for, a request for a token goes first, once, as "Requests with no prompt and no transcript" says. While your branch is still being created, the same write is sent again for up to about 20 seconds. When Semantic.ly says the token this computer holds for the repository has expired, or that it cannot write, what "Requests with no prompt and no transcript" says for that case applies. Under a `.semanticly` file a request for a new token follows, and the fact is sent a second time. A fact refused for either reason was not written. Under a default the token is deleted, no token is requested, and the fact is not sent again. Under a `.semanticly` file, once a recall has answered that you only read the repository, the command sends nothing, as "If you only read a repository" says. | Either, and write access |
| `/semanticly:init` | A request for your sign-in's own details, and the list request. The command sends two list requests in a project with no `.semanticly` file and one in a project with one. When your keychain holds the repository's token and you can write to the repository, it also asks for the repository's branches, with one request under a default and two under a `.semanticly` file. For a repository you only read, it asks for no branches. None of these carries a prompt, a transcript or a project's name. | Your sign-in |
| `semanticly recall`, `remember`, `ingest`, `export` or `whoami`, run by hand | What you pass on the command line. That is the query for `recall`, the fact and topic for `remember`, and the file, transcript or folder you name for `ingest`. `export` and `whoami` send no content of yours. With no `--repo` and no `.semanticly` file, the list request goes first for `recall`, `remember` and `ingest`. When the nearest `.semanticly` file names the repository and this computer holds no token for it, `remember` and `ingest` first send a request for a token, as "Requests with no prompt and no transcript" says. When Semantic.ly says the token this computer holds for the repository has expired, or that it cannot write, `recall`, `remember` and `ingest` do what "Requests with no prompt and no transcript" says for that case. Under a `.semanticly` file that names that repository they send a request for a new token. Then `remember` and `ingest` send what you passed a second time, and `recall` sends its query again only when it was refused before it carried anything. Under a default that `semanticly login` showed you, in a folder that no `.semanticly` file covers, the token is deleted, no token is requested, and only `recall` sends again, under your sign-in and on the same condition. In every other case nothing is deleted and nothing more is sent. `whoami` first asks for your sign-in's own details, and then sends the list request when no `.semanticly` file applies. | A repository from `--repo`, a `.semanticly` file or a default. `export` takes `--repo` or a `.semanticly` file alone. `whoami` needs your sign-in alone |
| `semanticly resolve-repo` | Without `--session`, the list request, when neither `--repo` nor a `.semanticly` file names the repository. With `--session=ID`, the requests of a session start, as the last two rows of "Requests with no prompt and no transcript" list them. Under a default that `login` showed you, those include the token request and the branch requests. It also writes a record for that session under `~/.semanticly`. None of these carries a prompt, a transcript or a project's name. The plugin's session-start hook runs this command with `--session`. | Your sign-in |

Under a default, a command in Claude Code or a hand-run CLI call sends its
query or fact only after `semanticly login`, run in a terminal, has shown you
the statements above. Before that it prints one line that says to run
`semanticly login` in a terminal. "If a command says to run
`semanticly login`" explains that step.

A transcript upload holds the text of your messages and of Claude's replies,
verbatim, with each message's id and role. These are left out.

- Tool calls, tool results and thinking blocks
- Compaction summaries
- The text of slash commands and skills that Claude Code adds to the
  conversation
- The output of Claude Code's built-in commands
- The shell commands you run with `!`, and their output
- The results of background tasks and subagents that Claude Code reports
  back to Claude
- The file path and the selected code that an IDE attaches to a message,
  and any text in the same part of that message
- Other text that Claude Code adds to the conversation, such as reminders
  and messages between agents

A slash command you type goes as your message, with its arguments. Text you
paste into a message goes too. A prompt that a program writes through the
Claude Agent SDK is uploaded like one you type. A `/semanticly:` command
that Claude runs itself is left out of the upload, both Claude's call and
the command text Claude Code adds. When a reply of Claude's repeats the
text Claude gave the command, that text goes with the reply.

Some of what you type is left out with them. A message that opens with the
output of a built-in command, a shell command run with `!` or its output, or
the report of a background task or subagent is left out whole. So is a
message that holds only Claude Code's interrupt notice, such as
"[Request interrupted by user]". Claude Code stores a message as one part or
as several. A part that holds an IDE's file path or selected code is left out
whole, including what you typed in it. When the message is one part, all of
it is left out.

If a secret appears in the text of the conversation, it is part of the upload.

### When you can read the repository and cannot write to it

- The session-start recall and the per-prompt search queries are still sent.
- No transcript, no earlier transcript and no memory entry is uploaded.
- Under a `.semanticly` file, a session start can send one request that asks
  how far one earlier session was uploaded. It names that session's id and
  carries no transcript text. When this computer holds no token for the
  repository, a request for a token goes first, once, as "Requests with no
  prompt and no transcript" says. The same request also follows when
  Semantic.ly refuses the token this computer holds for the repository, on
  that request or on a recall, as that section's row for a `.semanticly` file
  says. The server refuses the request about the earlier session, and
  nothing follows. Once a recall has answered that you only read the
  repository, this computer sends no such request there, as "If you only read
  a repository" says.

### In Claude.ai, Claude Desktop and Cowork

A plugin's hooks do not run in a Claude.ai chat, on the web or in the
desktop app, so a chat sends nothing in the background. They do run in a
Cowork task, as the rest of this section says. Semantic.ly receives what
Claude puts in a tool call. That is the search text for `recall`, the facts
for `remember`, the text or terms for `resolve_terms` and the text Claude
chose to send for `ingest`. A `list_repos` call carries nothing. A
`choose_repository` call carries nothing too. Claude can make the same calls
in Claude Code, beside what the hooks send.

A `/semanticly:` command, run by you or by Claude, in Cowork or a Claude.ai
chat has Claude make the matching call, `recall` for `/semanticly:recall`,
`remember` for `/semanticly:remember` and `list_repos` for
`/semanticly:init`, and any call the skill's refusal rules add. When nobody
named a repository, `/semanticly:recall` and `/semanticly:remember` first
make a `list_repos` call, and they send your search text or your fact only
once a repository applies. The command needs only the connector's sign-in.
Where Semantic.ly offers a repository picker, `/semanticly:init` calls
`choose_repository` in place of `list_repos`. `/semanticly:recall` and
`/semanticly:remember` call it after `list_repos` when no repository
applies. That call carries nothing and shows you the picker. A repository
you pick there is stored for the connection, as a choice made in the
console is.

A Cowork task has no project folder, so no `.semanticly` file applies. On
Windows the hooks may still use one, as the last paragraph of this section
says. Where the plugin's hooks run in a Cowork task, they use the
repository that the task's first successful recall used, and only when one
of these set it.

- You, the task's project instructions, or Claude in that recall named it.
- You chose it for the connection.
- An admin set it as a default.

Each prompt in the task is then sent to that repository as a search query,
and the task's conversation is uploaded there when you can write to it. The
upload needs two more things. A per-prompt recall in the task must have
recorded that you can write there, so with `"prompt_recall": false` the
conversation is not uploaded. And this computer's keychain must hold a token
for that repository, or `SEMANTICLY_TOKEN` must hold one. When
the server picked the repository only because it is the one repository you
hold, the hooks send no prompt and upload nothing. When the repository is an
admin's default, the hooks send nothing until `semanticly login` has shown
you its statements in a terminal on that computer. A task in which no recall
ran sends nothing through the hooks. `"capture": false` stops the upload
there too.

The hooks recognise a Cowork task by a folder path that only a Mac uses. On
Windows, when this computer is signed in, with `semanticly login` or a token
in `SEMANTICLY_TOKEN`, a Cowork task's hooks may act as they do in Claude
Code instead. They then use the "In Claude Code" order of "Which repository
Claude uses", send what "What is sent, and when" lists from the task's
start, and pass over the repository the task names and the limits above.
`"prompt_recall": false` and `"capture": false` still stop what they stop in
Claude Code. There the session-start message may say the plugin's commands
send nothing under a default. That does not hold in Cowork, because the
`/semanticly:` commands there go through the plugin's connector.

## Privacy

The plugin's privacy policy is at
[resultstheory.com/privacy](https://resultstheory.com/privacy).

## Prerequisites

- An invitation from Semantic.ly
- `python3` on your `PATH`, version 3.9 or later
- An OS keychain for the CLI's sign-in, which is `security` on macOS,
  `secret-tool` on Linux and the Credential Manager on Windows
- On Windows, [Git for Windows](https://git-scm.com/download/win), because
  the plugin's hooks are bash scripts and Claude Code runs them through Git
  Bash

## Claude Code

1. Add the marketplace and install the plugin.

   ```
   /plugin marketplace add semantic-ly/claude-plugins
   /plugin install semanticly@semanticly
   ```

   The second command opens the plugin's details and asks for a scope.
   Choose "Install for you (user scope)". The plugin then runs in every
   project on this machine. If the install asks for "Semantic.ly API host",
   keep the default, `https://api.semantic.ly`. Another host moves the hooks
   and the commands there. The plugin's connector stays on
   `https://api.semantic.ly/mcp`, so Claude's own calls still go there.
   Those calls name the repository your project's `.semanticly` file names,
   when there is one.

2. Download the `semanticly` file from the
   [latest release](https://github.com/semantic-ly/claude-plugins/releases/latest),
   make it executable and move it to a folder on your `PATH`.

   ```bash
   chmod +x semanticly
   mkdir -p ~/.local/bin
   mv semanticly ~/.local/bin/
   semanticly --help
   ```

   If the last command is not found, add the folder to your `PATH` and open
   a new terminal.

   This is the copy that a bare `semanticly` runs, in your terminal and inside
   Claude Code. The plugin does not put its own copy on your `PATH`.

   ```bash
   echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
   ```

   Use `~/.bashrc` in place of `~/.zshrc` when your shell is bash.

3. Sign in. Run this in your own terminal, outside Claude Code. A browser
   window opens, and the token is stored in your OS keychain. Run inside
   Claude Code, even as `! semanticly login`, `login` signs you in and sets
   up nothing else.

   When your organization has a default, running this command in your own
   terminal starts uploads from every project on this machine at your next
   session start. Two things stop uploads. `"capture": false` in
   `~/.semanticly/config.json` stops them everywhere and leaves recall on,
   and "Turning off per-prompt recall and capture" shows the file. Turning
   the plugin off stops everything.

   If you set `SEMANTICLY_TOKEN`, unset it for this run. Under it, `login`
   prints the statements and stops there. It records nothing, requests no
   token for the default and creates no branch.

   ```bash
   semanticly login
   ```

   `login` first prints
   `Opening your browser to sign in. If it does not open, visit:` and the
   sign-in address on the next line. After the browser sign-in, with no
   organization default, `login` prints one line.

   ```
   Signed in as dana.
   ```

   When an organization default applies to you, `login` prints what the
   plugin will send from this machine, and then one line about your branch.
   Read it before you start a session.

   ```
   Signed in as dana.
   Semantic.ly will use acme/support, your organization's default, on this machine.
   - Every prompt in every project on this machine is sent as a search query to acme/support, including projects that have nothing to do with acme. Set "prompt_recall": false in ~/.semanticly/config.json to turn this off.
   - Every session in every project is uploaded to acme/support for extraction. The first session in a project uploads that project's earlier transcripts, including ones from before this install.
   - A project with a .semanticly file sends its recall and capture to the repository that file names, and nowhere else.
   - The project and feedback entries in Claude Code's own memory directory are uploaded to acme/support too, from every project in which a session runs.
   - Set "capture": false in ~/.semanticly/config.json to stop these uploads. Recall keeps running.
   Your branch on acme/support is agents/dana.
   ```

   When an admin set the default for you alone, the second line says
   `the default an admin of acme set for you` in place of
   `your organization's default`. When you can read the repository and cannot
   write to it, the line that starts "Every session", the line about memory
   entries and the line about `"capture"` are left out.

   `login` prints every line but the last at once. It can then wait up to 60
   seconds for your branch before it prints the last line. These are the
   last lines you can expect.

   | Last line | What it means |
   |---|---|
   | `Your branch on acme/support is agents/dana.` | Your facts and uploads land on that branch. |
   | `Your branch on acme/support is still being created. Recall reads main until it exists, and capture waits.` | You have nothing to do. Nothing is uploaded until the branch exists. The first session start after that uploads what waited. |
   | `No branch could be created for you on acme/support. Recall and capture are refused until this connection has a branch. Choose one at <link>.` | No branch could be created for you. Open the link and choose a branch. |
   | A sentence from Semantic.ly that says no branch could be created, such as ``This connection has no branch for `acme/support`. Choose one at <link>, or run `semanticly init` in a terminal.`` | The same. `login` prints this form when Semantic.ly words the line itself. |
   | `You read acme/support and do not write there, so you have no branch and nothing is uploaded.` | Recall works. Nothing is uploaded. |

   When Semantic.ly refuses your branch for another reason, `login` prints
   the server's own sentence and exits with an error. When Semantic.ly cannot
   create branches at all, `login` lists the repository's branches and asks
   you to pick one.

   A branch is your own line of a repository, where the facts you and Claude
   write land. Nobody else reads them until they are reviewed, and everyone
   reads `main`.

4. Bind a project to a repository of its own. With a default, skip this step
   unless the project belongs in another repository. With no default, a
   project with no `.semanticly` file needs this step before anything is
   recalled or uploaded. Run it in your own terminal, outside Claude Code,
   inside the project. You need read access to the repository, and write
   access for anything to be uploaded. If you set `SEMANTICLY_TOKEN`, unset
   it for this run, because under it `init` only lists the repositories and
   binds nothing.

   A project you clone can come with its own `.semanticly` file. Run this
   step in that project too, so that its uploads and facts land. The token
   that the plugin requests for the file's repository may have no branch,
   and Semantic.ly then refuses its uploads and facts until you run `init`
   in the project or bind a branch in the console. Pick the repository the
   file names, or name it with `--repo`.

   ```bash
   semanticly init
   ```

   `init` prints `Repositories you can read or write to` and a numbered list
   that shows your access to each. It then asks for a number, as
   `Repository [1-3]:` when it lists three. Type the number of the
   repository. When you can read no repository, `init` stops with an error
   and writes nothing. When you know the repository's name, you can name it
   instead of picking it. For a repository you only read, `init` asks for no
   branch. It writes the `.semanticly` file and says that the project recalls
   from the repository and uploads nothing.

   ```bash
   semanticly init --repo <org>/<repo>
   ```

   Either way, when you can write to the repository, `init` asks you to pick
   a branch. The first choice is
   `A branch of your own, created now from the template`, and the
   repository's existing branches follow. `init` writes a `.semanticly` file
   naming the repository once the branch is bound, being created or refused
   by Semantic.ly. When you type no valid choice, it writes no file and
   leaves an existing one as it was.

5. Start a Claude Code session in the project. At each session start the
   plugin writes a message for you. Claude Code may not show it when a
   session starts or resumes, and VS Code and the Claude desktop app show it
   after a compaction. The message is one of four.

   | Project | Session-start message |
   |---|---|
   | A default applies | `Semantic.ly is recalling from acme/support, your organization's default. Prompts in this project are sent to it as search queries, and this session is uploaded for extraction. A .semanticly file in this project would send them elsewhere.` A line about your branch follows while the branch is still being created. |
   | A default applies, and `semanticly login` has not shown you its statements | ``The Semantic.ly plugin's hooks and commands recall nothing from acme/support, your organization's default, and send nothing to it unless you name the repository. You can turn the default on by running `semanticly login` in a terminal.`` |
   | A `.semanticly` file | No message about the repository. A line appears when facts await review, when you only read the repository, or when the connection has no branch. |
   | Neither | ``Semantic.ly isn't bound to this project; run `/semanticly:init`. A repository you chose in Cowork or on Claude.ai does not apply to the plugin's hooks and commands here, and `semanticly init` in your own terminal writes the .semanticly file that does.`` |

   The first message leaves out the upload clause unless the plugin found at
   that session start that the session will be uploaded and that this computer
   holds a token for the repository. A second line says why in five cases,
   which are that you only read the repository, that `"capture"` is false,
   that the session started under another repository, that this machine holds
   no token for the repository and needs `semanticly login` to get one, and
   that Semantic.ly refused this computer's sign-in at a token request and
   needs `semanticly login` before capture resumes. No second line follows
   when the plugin could not request, store or read the token at that session
   start, or when Semantic.ly had just refused the token and had not refused
   the sign-in. Nothing is uploaded from such a session while it runs. The
   next session start in the project checks again, and uploads it with the
   project's other earlier sessions when it finds a token. The message says
   prompts are not sent when per-prompt recall is off. When the first message
   has the upload clause, the next line says that Claude Code's memory entries
   for the project are uploaded too. Without the clause, no memory entry is
   uploaded from that session.
   When no branch could be confirmed for you, the message says instead that
   the hooks send nothing to that repository, and gives the link where you
   choose a branch. When the plugin could not check which repository the
   project uses, the message says so, and the hooks send nothing until the
   next session start, unless a `.semanticly` file is added to the project.
   A compaction or a resume counts as a session start.

6. Sign in to the plugin's connector, so that Claude can call Semantic.ly
   itself. Inside the session, run `/mcp`, pick
   `plugin:semanticly:semanticly` and follow the browser prompt.

   ```
   /mcp
   ```

   From a shell, `claude mcp login plugin:semanticly:semanticly` does the
   same. The hooks and the three commands work without this step. A session
   run with `claude -p` cannot do this sign-in, so sign in once from an
   interactive session first. When you also connected Semantic.ly in
   Claude.ai, read "When you also use Semantic.ly in Claude.ai" below.

The CLI reaches `https://api.semantic.ly` with no configuration. When the
`HTTPS_PROXY` environment variable names a proxy, the CLI's requests go
through it. On macOS and Windows, a proxy in the system's network settings
counts too. On Linux, only the variable counts.

### When you also use Semantic.ly in Claude.ai

A plugin you added in Claude.ai or Cowork also appears in Claude Code, as
`semanticly@synced`, and it can arrive turned off. Keep one copy of the
plugin on. If you installed `semanticly@semanticly` by step 1, leave the
synced copy off. Otherwise run `/plugin`, turn `semanticly@synced` on, and
restart Claude Code. To turn the synced copy off, use `/plugin` too.

When you also connected Semantic.ly in Claude.ai, Claude Code loads that
connector as `claude.ai semanticly`, beside the plugin's own. Both stay
loaded until you restart Claude Code. After a restart it keeps one of the
two, because both reach the same address.

- In the terminal, Claude Code keeps the plugin's connector.
- In VS Code, in `claude -p` and in the Claude Agent SDK, it keeps
  `claude.ai semanticly`.

So restart Claude Code after you turn the plugin on or connect the
connector. Where `claude.ai semanticly` is kept, Claude's own tool calls go
through it, under your Claude.ai sign-in, and step 6 is not needed. That
connection is the one you use in Claude.ai, Claude Desktop and Cowork, so a
repository you chose for it there applies to Claude's calls in Claude Code
too.

### If a command says to run `semanticly login`

A command can print a line that starts
`An organization default applies to you`. Claude can also tell you that your
organization set a default repository that is not confirmed on this machine.
Either way, your organization has a default, and `semanticly login` has not
yet shown you what the plugin sends under it. The plugin's hooks and its
`semanticly` commands sent nothing under it.

Claude's own calls through the plugin's connector are separate. A call that
names no repository can still reach the default. Until you run `login`, the
plugin tells Claude to make such a call only when you ask, and to tell you
first that it goes to your organization's default.

Run `semanticly login` in your own terminal, outside Claude Code, and read
what it prints. On Windows, run `python semanticly login` in PowerShell,
Command Prompt or Windows Terminal. Git Bash's own window gives Python no
terminal, so `login` there records nothing. If you set `SEMANTICLY_TOKEN`,
unset it for this run. The plugin starts sending under the default at your
next session start.

Claude does not take this step for you.

A command can also print, after `semanticly: `,

```
Semantic.ly refused the token for `acme/support` for a missing scope.
```

It means the token this computer holds for that repository lacks a scope the
call needs. On `semanticly remember` the line ends
`for a missing scope, so nothing was saved.` The line stands in the place of
Semantic.ly's own sentence and its link to a tokens page. Where the plugin
will not request a new token on its own, the same line goes on, after one
space, with ``Run `semanticly login`.``, or ``Run `semanticly login --repo=acme/support`.``
when this computer holds a record of requesting that token. That is the case
in a Cowork task, in a project that neither a `.semanticly` file nor a
default ties to the repository, and while the plugin holds back token
requests after an earlier refusal. Run that command in your own terminal. A
token the run itself requested gets no such line. If you set
`SEMANTICLY_TOKEN`, the command keeps Semantic.ly's own sentence and its link
and ends with `SEMANTICLY_TOKEN holds the token Semantic.ly refused. The person who set it can replace it or unset it.`

### The hook log

The hooks never block a session. When something fails, a hook writes one
line that starts `semanticly[` and exits. The lines go to Claude Code's own
debug log, which `claude --debug` shows.

### The macOS keychain prompt

On macOS, the system can ask whether to let the CLI use a token stored in
your keychain. "Always Allow" lets the CLI's later keychain calls through
without asking. "Allow" grants one call alone, so the next call asks again.
Choose "Always Allow".

A keychain call waits 30 seconds at most. After Semantic.ly
refuses a token, the CLI records the refusal. When it cannot write that
record, it deletes the token from the keychain in place of keeping it. A
command you run by hand allows 45 seconds in all for the keychain calls of
that step. One prompt that you answer fits inside the 45 seconds. A second
prompt may not, so after "Allow" the token can stay in the keychain. The
command says so.

```
semanticly: Semantic.ly refused the token for `acme/support`, and the plugin could not record that. The OS keychain did not answer in time, so the token may still be in the keychain.
```

A hook cannot wait for you to answer a prompt. Its keychain calls for that
step end one second after the run's own deadline.

### When an upload fails

In this release nothing tells you in the session that a background upload
failed. Claude does not mention it. The session-start message states what the
plugin found when the session started, as step 5 of "Claude Code" lists, and
it does not report an upload that failed later. A command you run yourself,
such as `semanticly ingest`, prints its error in your terminal.

This is what happens to a failed upload.

- The hook writes one line to the hook log, as "The hook log" says. For a
  transcript or memory upload it is Semantic.ly's answer, such as the word
  `refused` and its reason, or else the last line of the CLI's error. For the
  background upload of earlier sessions it is the last line of that run.
- The plugin keeps no list of what failed and no cursor of its own. Each
  upload of a session first asks Semantic.ly how far that session reached, and
  then sends what comes after that point. So an upload that Semantic.ly did
  not take leaves nothing marked as sent.
- The next upload of that session sends again what Semantic.ly does not yet
  hold. That is the upload at the next compaction, the upload at session end,
  or the background upload at a later session start in the same project, which
  looks at every session whose transcript Claude Code still keeps there. Apart
  from one resend, a hook does not try again in the run that failed. That
  resend goes only under a `.semanticly` file, after Semantic.ly refuses the
  token as expired or for a missing scope: the plugin requests one new token
  and sends the upload once more under it, unless it requested the old token
  less than an hour before.
- Memory entries are not part of the background upload of earlier sessions. A
  failed memory upload waits for the next compaction or the end of a session,
  which sends every kept entry again, and Semantic.ly drops the ones it
  already holds.
- A refusal that holds for the whole repository stops the background upload of
  earlier sessions at that session, and it sends nothing more in that run.
  For an expired token or a missing scope under a `.semanticly` file, that
  happens only once the one resend under a new token is refused too, or when
  no new token is requested. These are a refused or expired token, too low an access level, no branch or
  one still being created, ingest turned off, a queue that is not available, a
  missing scope, an unavailable writer branch, and an HTTP status of 401, 403
  or 503. Any other refusal skips that one session and the run goes on to the
  next. Only the last line of the run reaches the hook log.

### Upgrading from 0.1.0

If you installed before this release, do both.

1. Update the plugin, then restart Claude Code.

   ```bash
   claude plugin marketplace update semanticly
   claude plugin update semanticly@semanticly
   ```

2. Download the `semanticly` file again from the
   [latest release](https://github.com/semantic-ly/claude-plugins/releases/latest)
   and put it where the old one was. Then run `semanticly login` once.

The plugin's hooks and its `/semanticly:` commands run the copy of the CLI
inside the plugin, so step 1 updates them together. Step 2 updates the
`semanticly` you run in a terminal. Until step 2, that `login` prints none
of the statements above, and the plugin's hooks, and its commands in Claude
Code, send nothing under an organization default.

A token that the plugin stored for a repository before this update has no
request time on this computer. The plugin goes on using it. The first time
Semantic.ly refuses it, the plugin deletes it and requests a new one, in that
run or at the next session start, as "Requests with no prompt and no
transcript" says for any token. The rule there on a token requested less than
an hour before does not apply to it. In a project with a `.semanticly` file
nothing waits for you. Under an organization default the hooks send nothing
until you have run `semanticly login` once, as this section says above.

### Windows

The steps are the same, with four differences.

- Skip `chmod` and the `~/.local/bin` commands. Keep the downloaded file in a
  folder of your own and run it from there. In PowerShell or Command Prompt,
  run the CLI through Python, as `python semanticly login`,
  `python semanticly whoami`, `python semanticly init` and
  `python semanticly init --repo <org>/<repo>`. With the `py` launcher,
  write `py -3 semanticly login`. A bare `py semanticly` fails.
- Run `init` in PowerShell, Command Prompt or Windows Terminal. In the Git
  Bash window `init` cannot tell that it has a terminal, so it only lists the
  repositories and binds nothing.
- Python can be on `PATH` as `python3`, `python` or `py`.
- `~/.semanticly/config.json` is `%USERPROFILE%\.semanticly\config.json`.
  `login` prints the first form on every system.

### Commands

The plugin adds three commands.

| Command | What it does |
|---|---|
| `/semanticly:recall` | Searches the repository this project uses |
| `/semanticly:remember` | Writes a fact to the repository this project uses |
| `/semanticly:init` | Shows which repository this project uses, the repositories you can read or write to and where to bind this project |

A project with no `.semanticly` file and no default gets one reminder at
session start. Nothing is recalled and nothing is uploaded there. The hooks
never block a session. When something fails, they write one line to the hook
log and exit. "The hook log" says where that is.

## Claude.ai and Claude Desktop

A plugin's hooks do not run in a chat. Claude reaches Semantic.ly through the
plugin's connector, and the plugin's skill teaches it when to recall and
remember.

1. Add the plugin and connect Semantic.ly, as steps 1 to 3 of "Cowork" below
   say. Where step 3 says to start a new task, start a new conversation
   instead.
2. Turn on Code execution and file creation under Settings > Capabilities.
   Skills need it. On a Team or Enterprise plan the setting is in
   Organization settings.
3. Start a conversation and ask Claude what Semantic.ly knows about your
   work. Claude names the repository it read, or shows you a list and asks.
   "Which repository Claude uses" explains both.

## Cowork

Add the plugin for yourself. Adding it for a whole organization is refused,
with "Only private and internal repositories can be used for marketplaces",
because the plugin's repository is public.

1. Open Customize > Plugins, select Add, then Add marketplace, and enter
   `semantic-ly/claude-plugins`. Add it for yourself.
2. Install the `semanticly` plugin.
3. Open Customize > Plugins > Semanticly > Connectors, connect Semantic.ly
   and sign in. Installing the plugin does not connect it. Then start a new
   task, because a task loads its plugins and connectors when it starts.

On a Team or Enterprise plan, an Owner first adds the connector for everyone
with Add for your team, on the same tab. Each member then connects it and
signs in with their own account. Each member still adds the marketplace and
installs the plugin for themselves.

The plugin's hooks run in a Cowork task, and they send no prompt and upload
nothing until this computer is signed in. Sign in as steps 2 and 3 of
"Claude Code" say. Install the `semanticly` file, then run
`semanticly login` in your own terminal. On Windows, "Windows" under
"Claude Code" gives the commands. A token in `SEMANTICLY_TOKEN` counts as
signed in too. The hooks run the copy of the CLI inside the plugin, so in
Cowork the copy you install is only for signing in. Without the sign-in, a
task gets only Claude's own calls through the plugin's connector, which step
3 signed in.

An upload also needs this computer's keychain to hold a token for the
task's repository. `login` stores one for your organization's default. For
any other repository, also run `semanticly login --repo <org>/<name>` in
your own terminal and pick a branch. "In Claude.ai, Claude Desktop and
Cowork" says what else the hooks need before they send.

A Cowork task has no project folder, so no `.semanticly` file applies. On
Windows the plugin's hooks may still find one, tell Claude to use it for its
calls, and send to it, as "What the plugin sends to Semantic.ly" says. A
repository you name in a task applies to that task. To use one repository
for every task in a Cowork project, name it as `org/name` in that project's
instructions. When neither names one, Claude uses a repository you chose for
the connection, or a default your organization's admin set. "Which
repository Claude uses" gives the full order.

If Claude says the Semantic.ly tools are not available in a task, step 3 is
not done, or the task started before it. Connect Semantic.ly on the plugin's
Connectors tab and start a new task. The `/semanticly:` commands run the CLI
only in Claude Code. In Cowork they call the Semantic.ly tools instead.

## Which repository Claude uses

A repository is one shared memory. Your organization can have several, and
you hold read or write access on each one you can see. Each recall reads one
repository, and each fact is written to one. No call reads across
repositories.

### In Claude Code

To see which repository a project uses, ask Claude which Semantic.ly
repository it is using. Or run `/semanticly:init` in the session. It prints
the repository, the reason and your branch.

The same lines come from a terminal, inside the project.

```bash
semanticly whoami
```

On Windows, run `python semanticly whoami`. The last three lines name the
repository, the reason and your branch.

```
repo   acme/support
basis  your organization's default
branch agents/dana
```

| `basis` line | Meaning |
|---|---|
| `.semanticly` | The project's own file names the repository. |
| `your organization's default` | An admin set it for the organization. |
| `the default an admin of acme set for you` | An admin set it for you. |
| ``a default not yet confirmed on this machine; run `semanticly login` in a terminal`` | An admin set a default, and `semanticly login` has not yet shown you its statements in a terminal. The hooks and commands send nothing under it. |
| `—` | The project has no file and no default applies. The hooks recall nothing and upload nothing from it. `whoami` also prints `—` when its request for the list of repositories fails, and when the project's `.semanticly` file cannot be read or does not hold one `org/name` line. In those two cases the project can still have a file or a default. |

`whoami` first asks Semantic.ly for your sign-in's own details. When that
request fails, `whoami` prints an error and none of the lines above.

The plugin uses the first of these for a project.

1. The `.semanticly` file in the project folder or in a folder above it.
   Somebody ran `semanticly init` there, and the file names one repository.
2. The default. An admin of your organization chose one repository for
   everyone in the organization, or one for you.

With neither, the hooks recall nothing and upload nothing in that project.
The plugin never picks a repository by itself. `semanticly recall`,
`remember` and `ingest` follow the same order when you run them by hand.
`semanticly export` uses `--repo` or the `.semanticly` file alone.

Three more words come up.

- The console is the Semantic.ly website, at `https://app.semantic.ly`. You
  see your repositories there and choose a branch.
- A project's instructions are the written instructions Claude reads for a
  project, such as a `CLAUDE.md` file. They can name a repository.
- A branch is your own line of a repository, where the facts you and Claude
  write land. Nobody else reads them until they are reviewed, and everyone
  reads `main`.

On first use, `semanticly login` names the default repository when there is
one. At each session start the plugin then writes a message that names the
repository, or a reminder that the project is not bound. Claude Code may not
show it. Step 5 of the Claude Code section shows the four messages.

This table says how to change the repository.

| You want | Do this |
|---|---|
| One project in another repository | Run `semanticly init --repo <org>/<repo>` in a terminal, inside the project. It writes the `.semanticly` file. The change applies at your next prompt. The project's earlier transcripts are then uploaded to that repository, including sessions that ran under the default. |
| A project back on the default | Delete the project's `.semanticly` file. The session that is running then sends nothing until its next session start. From that point its prompts go to the default as search queries. A session that this machine recorded under the file is not uploaded to the default, unless the file named the default's own repository. That includes the session in which you deleted the file. Sessions that start in the project afterwards are uploaded to the default. |
| Another default for the whole machine | Ask an admin of your organization. Only an admin sets the default. A changed default applies from your next session start, once `semanticly login` has shown you its statements in a terminal. Until your next session start, a session that is running keeps sending its prompts and uploads to the old default. The same holds when an admin removes the default. A session that was already running sends its prompts to the new default from its first session start after that `login`, and it is not uploaded there. |

A `.semanticly` file wins over the default for that project. Its recall and
capture go to the repository the file names, and nowhere else. A repository
you name in conversation, or that the project's instructions name, changes
the calls Claude makes itself. It does not change where the hooks send.

`/semanticly:init` and `semanticly whoami` show what the plugin's hooks use.
Claude's own tool calls go through the connector. The hooks and Claude's
calls take their repository from two separate settings. With no
`.semanticly` file, Claude's calls use the repository chosen for the
connector's connection, when there is one, before any default. You see
and change that choice at `https://app.semantic.ly/settings/connections`.
So the session-start message can say a project has no Semantic.ly
repository, or name the default, while Claude's own calls use another
repository. Claude names the repository it used when you ask.

To make the hooks and Claude's calls agree in a project, give it a
`.semanticly` file that names the repository. Run
`semanticly init --repo <org>/<repo>` in your own terminal, inside the
project. From your next prompt the hooks and the commands use that
repository, and from the next session start Claude passes it as `repo` on
its own calls. Through `claude.ai semanticly` those calls can be refused
until that connection has a branch there, as the next paragraph says.

A Semantic.ly connector you added in Claude.ai can also appear in Claude
Code, and it is a separate connection from the plugin's own. `semanticly
login` and `semanticly init` set up your branch for the plugin's connector
and not for that one. When you can write to the repository a `.semanticly`
file names, Claude's calls through that connector are refused until it has
a branch there. The refusal gives the link where you choose one.

### In Claude.ai, Claude Desktop and Cowork

There is no project file. Semantic.ly picks the repository for each call
from the first of these.

1. A repository you name in the conversation, or that the project's
   instructions name. Claude then uses it for the rest of the conversation.
2. The repository you chose for this connection.
3. The default an admin set for you.
4. The default an admin set for your organization.
5. The only repository you hold, when you hold exactly one through an
   organization or a grant. Claude reads from it. Before the first write
   there, Claude asks you.

When none of these applies, Claude shows you the repositories you hold and
asks which one you mean.

If you belong to two organizations whose defaults name different
repositories, no default applies.

On first use, Claude's first recall in a conversation comes back with the
repository's name and the reason it was used. Claude tells you the
repository when you ask. After it writes a fact you asked it to remember, it
tells you the repository and the branch. When it saves something by itself,
it says nothing, and it tells you only when the save is refused or fails, or
when it could not be confirmed. A save that could not be confirmed got no
answer, and Semantic.ly may still have written the fact. When no repository
applies, you see the list and the question instead.

To tell which repository is in use, ask Claude which Semantic.ly repository
it is using.

This table says how to change the repository.

| You want | Do this |
|---|---|
| Another repository for this conversation | Tell Claude its name, as `org/name`. Nothing is stored, and the next conversation starts from the list above again. |
| Another repository for every conversation | Open `https://app.semantic.ly/settings/connections` and choose the repository for the connection. Claude's message carries a link to the console's page for this when it asks you to choose. |
| Another repository for every conversation, from a task or a chat | Run `/semanticly:init`. Where Claude shows a picker, pick the repository there. It is stored for the connection, as a choice made in the console is, and Claude uses it once it checks the list again. If no picker shows, select "Refresh tools list" in the Semantic.ly connector's menu, then run `/semanticly:init` again. If none shows after that, use the row above. |

A repository you name in the conversation overrides your stored choice and
any default. So does a repository that a project's instructions name, for
conversations in that project.

### If you only read a repository

You will see these things.

- Recall works. You read the repository's `main`, or the branch an admin
  assigned to you.
- In Claude Code, your prompts are still sent to the repository as search
  queries.
- `semanticly login` ends with
  `You read acme/support and do not write there, so you have no branch and nothing is uploaded.`
- A session can open with
  ``You hold read on `acme/support`, so this session's conversation is not captured.``

You will not see these things.

- A branch of your own. A reader gets none.
- Any upload. No transcript and no memory entry leaves your machine.
- A `remember`, or the background upload of earlier sessions, under a
  `.semanticly` file, once a recall has answered that you only read the
  repository. The plugin holds both on this computer and sends no request.
  "What holds a reader's writes" below says more.
- A `remember` tool, when you hold write access on no repository at all.
- A fact written for you somewhere else. When you can write to another
  repository and only read this one, Claude tells you the write was refused
  and stops. It does not send the fact to another repository.
- A default that names a repository you cannot read. It does not apply to
  you, and nothing tells you it exists.

`semanticly init` binds a project to a repository you only read, and it
creates no branch. It prints
``You read `<org>/<repo>` and do not write there. This project now recalls from it, and nothing is uploaded from it. You have no branch there.``
The project's prompts are then sent to that repository as search queries.

A token stored while you only read the repository carries no write scope.
When you gain write access later and a call is refused for a missing scope,
run `semanticly init` in your own terminal. It requests one new token at once,
even when the old one is less than an hour old, and sends the refused call
again. `/semanticly:init` and the plugin's hooks keep the old token for that
hour and print the line from "If a command says to run `semanticly login`".
`semanticly login --repo <org>/<repo>` in a terminal also replaces it at once.

#### What holds a reader's writes

Each recall stores the level it answered for the repository, and so does
`init` for the repository it lists. The plugin keeps these in
`~/.semanticly/levels.json`. The file holds no token. Once it holds `read`
for a repository, two things send nothing there.

- `semanticly remember` and `/semanticly:remember`, in a project whose
  `.semanticly` file names the repository. They print, after `semanticly: `,
  ``You read `acme/support` and do not write there, so nothing was sent.``
- The background upload of earlier sessions, which a session start runs, in
  a project whose `.semanticly` file names the repository. It writes the
  same sentence to the hook log, with no request.

The hold lifts at the next recall that answers `write`, which can be the next
session start. Until then the sentence can be out of date after you gain
write access. `semanticly remember --repo` and `semanticly ingest --file` are
not held, and Semantic.ly refuses them.

## Turning off per-prompt recall and capture

Per-prompt recall is on at install. To turn it off, set `prompt_recall` to
`false` in `~/.semanticly/config.json`. Write `false` without quotes. Any
other value leaves per-prompt recall on.

```json
{
  "prompt_recall": false
}
```

`semanticly login` creates this file, so add the key to what is already
there. The change needs no reinstall and applies at your next prompt. Under
a default it stops the hooks' per-prompt queries in every project on this
machine. It does not stop a search Claude makes itself through the connector
or with `/semanticly:recall`. The session-start recall and the uploads keep
running.

To stop the uploads, set `capture` to `false` in the same file.

```json
{
  "capture": false
}
```

A missing key or `true` leaves capture on. Any other value turns capture off,
as `false` does, and the hook log says the value is not true or false.

This stops all background capture, in every project on this machine. No
session transcript, no earlier transcript and no memory entry is uploaded.
Recall keeps running. The change applies the next time a hook runs. It does
not stop a `remember` or an `ingest` call that Claude makes itself through
the connector or with `/semanticly:remember`, and it does not stop a
`semanticly ingest` you run by hand.

With both keys set to `false`, the hooks send the session-start recall and
the requests under "Requests with no prompt and no transcript", and nothing
else.

## For an organization's admin

An organization admin can set a default repository for the organization, or
for one member. Members who can read that repository then need no
`.semanticly` file and never have to name a repository.

| Setting | What it does | Where you set it |
|---|---|---|
| Organization default | One default repository for the organization, with its branch template. | `https://app.semantic.ly/{org}/-/settings/default-repository` |
| Member default | A default for one member. In that organization it takes the place of the organization default for that member. | The Team page, `https://app.semantic.ly/{org}/-/team`. Open it from the member's row. |

`{org}` is your organization's short name in the console's address. Both
pages open for an owner or an admin of the organization.

A default follows these rules.

- A member default that names a repository the member cannot read gives that
  member no default from that organization.
- A member who belongs to two organizations whose defaults name different
  repositories gets no default.
- In Claude Code, a project's `.semanticly` file comes before a default for
  the plugin's hooks and commands.
- A call through a connector, on any surface, uses a repository named in the
  conversation or in the project's instructions first. Next comes the
  repository the member chose for that connection, and only then a default.
- A member who can write gets a branch of their own. It is created from a
  template when the repository becomes the current one for the member's
  connection. A member who only reads gets no branch.

A default applies at once. From then on, every call that names no repository
from a member's Claude.ai, Claude Desktop, Claude mobile app, Cowork or
Claude Code connector goes to the default, unless the member chose a
repository for that connection. That includes writes, which go there without
asking the member to confirm the repository.

### What members send once a default is set

Setting a default changes what each signed-in member's Claude Code sends,
once that member runs `semanticly login` in a terminal. That `login` prints
the statements below. Until a member runs it, the plugin's hooks, and its
commands in Claude Code, send nothing under the default from the member's
machine, and Claude is told that the default waits for `login`. A call Claude
makes through the plugin's connector can still reach the default. The plugin
tells Claude to make one only when the member asks. Uploads start at the
member's first session start after that `login`.

- Every prompt in every project on the member's machine is sent as a search
  query to the default repository, including projects that have nothing to do
  with your organization.
- Every session in every project is uploaded to the default repository for
  extraction. The first session in a project uploads that project's earlier
  transcripts, including ones from before the member installed the plugin.
- The project and feedback entries in Claude Code's own memory directory are
  uploaded to the default repository too, from every project in which a
  session runs.
- A project with a `.semanticly` file sends its recall and capture to the
  repository that file names, and nowhere else.
- A member who only reads the repository sends the search queries and uploads
  nothing.

A member can switch two things off, each in `~/.semanticly/config.json` on
their own machine.

- `"prompt_recall": false` stops the per-prompt search queries. It does not
  stop a search Claude makes itself through the connector or with
  `/semanticly:recall`.
- `"capture": false` stops the plugin's background uploads, which are the
  sessions, the earlier transcripts and the memory entries. Recall keeps
  running. It does not stop a write Claude makes itself through the
  connector or with `/semanticly:remember`, or a `semanticly ingest` the
  member runs by hand.

Turning the plugin off, with `claude plugin disable semanticly@semanticly`,
or uninstalling it is the full stop. A member who also added the plugin in
Claude.ai or Cowork turns off its synced copy too, with
`claude plugin disable semanticly@synced`. Nothing an admin sets turns
either key off for a member. Tell your members before you set a default.

## Uninstalling

```bash
claude plugin uninstall semanticly@semanticly
claude plugin marketplace remove semanticly
```

Then delete the `semanticly` file you downloaded, the `~/.semanticly`
directory and the `.semanticly` file in each bound project. The CLI's tokens
stay in your OS keychain under the service name `semanticly` until you remove
them there.

## Development

The tests use only the Python standard library. Run them from the repository
root.

```bash
python3 -m unittest discover -s tests/cli -t tests/cli
python3 -m unittest discover -s tests/plugin -t tests/plugin
python3 -m unittest discover -s tests/smoke -t tests/smoke
```

One plugin test runs `claude plugin validate --strict` and is skipped when
`claude` is not on your `PATH`.

The tests need Python 3.11 or later. The CLI and the hooks themselves run on
Python 3.9.

CI runs the tests on every pull request. To release, set the new version in
`plugins/semanticly/.claude-plugin/plugin.json` and in `VERSION` in
`plugins/semanticly/scripts/semanticly`, and merge. When a merge to `main` carries
a version that has no tag yet, the release workflow tags it `v<version>` and
publishes `semanticly` and `SHA256SUMS`. A merge that leaves the version
alone publishes nothing.

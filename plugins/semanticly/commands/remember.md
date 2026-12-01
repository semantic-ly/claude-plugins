---
description: Write one fact to the Semantic.ly repository this project uses.
argument-hint: [what to remember]
---

Write this to the Semantic.ly repository this project uses, as one fact.

$ARGUMENTS

This command runs the bundled CLI on this computer and works only in Claude
Code. In Cowork or a Claude.ai chat, say so without running the CLI, and tell
the person they can ask you to use the Semantic.ly connector's `remember` tool
or run this command in Claude Code.

Do it in four steps.

1. Rewrite it as one standalone sentence. An agent with none of this
   session's context reads it back months later, so resolve every pronoun and
   name the thing rather than pointing at it.
2. Choose a topic. Prefer a topic the repository already uses where one fits.
3. Run the bundled CLI with the Bash tool, as
   `"${CLAUDE_PLUGIN_ROOT}/scripts/semanticly" remember --topic <topic> "<fact>"`.
   Leave out `--repo`. The CLI takes the repository from the project's
   `.semanticly` file, or else from the default an organization admin set for
   the person, and it never guesses one.
4. Report back what the CLI prints. Its `Recorded` line names the branch and
   the repository the fact went to, so tell the person both.

The fact lands on this connection's branch, and recall shows it marked
`UNREVIEWED` until somebody reviews it.

The server refuses secret shapes that announce themselves through a fixed
prefix, such as an AWS access key id or a PEM private key header, and answers
`422 refused_content`. Never reword a refused value to get it past the check.

Nothing refuses a secret that looks like ordinary text. A password, a database
connection string, an AWS secret access key and any provider key without a
fixed prefix pass straight through, and so does third-party personal data. You
are the only control over all of it, so decline to write any of it. A fact is
append-only, and nobody can take one back.

While a new branch is still being created, the CLI waits and sends the same
call again by itself. When it still ends with a `branch_pending` refusal,
nothing was written. Relay the refusal and stop, and run the command again
only when the person asks.

An `insufficient_level` refusal means the person reads this repository and
does not write there. Relay it and stop. Do not send the fact to any other
repository.

When the CLI prints `No repo.`, the project has no `.semanticly` file and no
default applies, and nothing was written. Relay the line word for word. Do
not add `--repo` to make the write land.

When the CLI prints any other refusal, relay it to the person word for word,
with its link. A `no_branch` refusal names where the person chooses a branch,
so do not retry. A line that says to run `semanticly login` or
`semanticly init` names a step the person takes themselves, so relay it and
do not take that step yourself. The step needs the person's own terminal,
outside Claude Code. A `!` command inside Claude Code does not count, because
there `login` and `init` bind nothing and turn no default on.

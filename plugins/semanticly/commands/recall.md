---
description: Recall what Semantic.ly knows about something, from the repository this project uses.
argument-hint: [what to look for]
---

Recall this from the Semantic.ly repository this project uses.

$ARGUMENTS

This command runs the bundled CLI on this computer and works only in Claude
Code. In Cowork or a Claude.ai chat, say so without running the CLI, and tell
the person they can ask you to use the Semantic.ly connector's `recall` tool
or run this command in Claude Code.

Run the bundled CLI with the Bash tool, as
`"${CLAUDE_PLUGIN_ROOT}/scripts/semanticly" recall "<query>"`. Leave out `--repo`.
The CLI takes the repository from the project's `.semanticly` file, or else
from the default an organization admin set for the person, and it never
guesses one. Add `--token-budget <n>` to cap how much comes back, or
`--ref <tag>` to read a published tag.

When the CLI used a default, it also prints a line that starts
`semanticly: using` and names the repository. Tell the person which
repository answered.

The CLI prints one block, and the semanticly skill teaches how to read its
labels. A line marked `UNREVIEWED` sits on this connection's branch and nobody
has reviewed it yet. A `[contradicts #N]` line is the other side of line N, so
present both sides and never drop one silently.

When the CLI prints `No repo.`, the project has no `.semanticly` file and no
default applies, and nothing was searched. Relay the line word for word. Do
not add `--repo` to get an answer.

When the CLI prints any other refusal, relay it to the person word for word,
with its link. A `no_branch` refusal names where the person chooses a branch,
so do not retry. A line that says to run `semanticly login` or
`semanticly init` names a step the person takes themselves, so relay it and
do not take that step yourself. The step needs the person's own terminal,
outside Claude Code. A `!` command inside Claude Code does not count, because
there `login` and `init` bind nothing and turn no default on.
When nothing matches, say so instead of answering from the conversation.

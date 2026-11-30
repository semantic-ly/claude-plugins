---
description: Show which Semantic.ly repository this project uses, the repositories you can write to, and where to bind this project.
---

Show the person which repository this project's Semantic.ly memory uses, and
where it can live.

Run the bundled CLI with the Bash tool, twice. Run
`"${CLAUDE_PLUGIN_ROOT}/scripts/semanticly" whoami` first, then
`"${CLAUDE_PLUGIN_ROOT}/scripts/semanticly" init`. Leave out `--repo`, because the
project's `.semanticly` file names the repository when one exists.

`whoami` prints the repository this project uses on its `repo` line and the
reason on its `basis` line.

- A basis of `.semanticly` means the project's own file names the repository.
- A basis that speaks of a default means the project has no file, and the
  plugin uses the default an organization admin set for the person. It
  recalls from that repository, and it captures into it when the person can
  write there. The person needs no further step. A `.semanticly` file would
  send this project's recall and capture to the repository it names instead.
- A dash on both lines means the project has no file and no default applies.
  Nothing is recalled and nothing is captured here until the person binds the
  project.
- A basis that says the default is not yet confirmed means the plugin's hooks
  and commands send nothing under it. Relay the step the line names, and do
  not take it yourself.

Run from here, `init` binds nothing. The Bash tool gives it no terminal, so it
only prints. It prints the repositories the person can write to and the
console link where a connection is bound to a branch. It prints the branches
of the repository `.semanticly` names only when the keychain holds that
repository's token. Otherwise it prints a sentence saying the branch list
needs `semanticly init` or `semanticly login` in a terminal. It writes no
`.semanticly`, no token and no binding, and it creates no branch.

Relay what both commands print. Then tell the person they choose the
repository and the branch themselves, either at that console link or by
running `semanticly init` in a terminal. Never choose either for them, and
never write or change a `.semanticly` file yourself.

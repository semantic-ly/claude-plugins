# Semantic.ly plugin repository

The Claude Code plugin (hooks, skill, commands) and the standalone CLI, `semanticly`. One plugin, `plugins/semanticly/`. The CLI lives here for now; it moves to `semantic-ly/cli` only after the third plugin release.

## Which document decides

1. The PRD in `semantic-ly/platform`, `docs/prd/`, on behaviour.
2. Platform `DECISIONS.md` §32, for reasons and anything the PRD does not state.
3. The pinned client contracts.
4. Plans.

Where a file in this repository disagrees with those, this repository's file loses. Several files here predate §32. Most carry a "Superseded" note at the top; a few carry none (listed below). Do not build from either kind. `semantic-ly/platform`'s `CLAUDE.md` holds the factory's house rules and what needs the owner. A product choice is never derived: stop and report it.

## The agent definitions here do not bind a factory session

`.claude/agents/` holds twelve definitions written for interactive work on this plugin. A factory session takes its work from a GitHub issue in this repository and follows the factory coordinator's own planner, builder and reviewer; it does not read these files as instructions or as a process. The coordinator runs three of them as single-question reviewers on any diff that touches their paths:

- `hook-reviewer`: anything under `plugins/semanticly/hooks/`.
- `privacy-auditor`: anything that sends data off the machine.
- `scope-keeper`: any change.

Their rules about ranking documents are corrected to put the PRD first.

## Stale files with no note

These still describe the default repository as a destination (and `member_default` and `org_default` as bases), which predates §32.3. They carry no note because they are skill, manifest or public text. AW24b rewrites them. Do not copy their wording.

- `README.md` (public; the tester docs copy it word for word)
- `plugins/semanticly/skills/semanticly/SKILL.md`
- `plugins/semanticly/commands/*.md`
- the `description` in `plugin.json` and in `.claude-plugin/marketplace.json`

## Where things are

- `plugins/semanticly/scripts/semanticly`: the whole CLI, one file. It is also the release asset. `VERSION` is set in it.
- `plugins/semanticly/hooks/`: the hooks (`hooks.json`, shell wrappers, Python helpers). Hooks must exit 0 with at most one line on stderr and never speak HTTP themselves; they call the CLI.
- `plugins/semanticly/skills/`, `commands/`: the skill and slash commands.
- `plugins/semanticly/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`: the manifest and the marketplace entry. The marketplace points at `./plugins/semanticly` on the default branch, so `main` is also what an install reads.
- `tests/cli`, `tests/plugin`, `tests/smoke`: the suites. `tests/testdata/` holds three server fixture copies.

## Pinned files: do not edit

- `tests/testdata/*.json` (three files; `tests/cli/test_contract.py` checks each hash and fails on a fourth file).
- `docs/plans/2026-12-10-capture-rulings-client-contract.md` and the verdict data in `tests/cli/contract.py`.

These change only in the contract wave, TODO row AW19, through `contract-steward`, and are re-pinned here in AW24b. If an issue needs one changed, stop and say so.

## Checks CI runs

CI (`.github/workflows/ci.yml`) runs on every pull request. Run what you can before opening one:

```bash
python3 -m unittest discover -s tests/cli -t tests/cli
python3 -m unittest discover -s tests/plugin -t tests/plugin
python3 -m unittest discover -s tests/smoke -t tests/smoke
```

- The tests need Python 3.11 or later (CI uses 3.13) and only the standard library. CI runs them on ubuntu and macos.
- The CLI suite is slow: 15 to 17 minutes on CI. Run one file while working (`python3 -m unittest discover -s tests/cli -t tests/cli -p test_login.py`) and the whole suite once before the pull request.
- One plugin test runs `claude plugin validate --strict` and skips when `claude` is not installed. CI installs it, so a skip locally is not a pass there.
- Python 3.9 floor: the CLI and hooks must run on 3.9. CI compiles `scripts/semanticly` and `hooks/*.py` and runs `--help` under the `python:3.9` image. Do not use newer syntax or library names in them.
- Windows: CI runs the smoke suite alone (`tests/smoke`), and a few CLI tests in `test_resolve.py` (Credential Manager and the start deadline). The rest of the suites use POSIX stand-ins for the keychain.
- Release assets: CI's build job copies the CLI to `dist/semanticly` and writes `SHA256SUMS`. `dist/` is ignored.
- CodeQL (GitHub default setup) also runs on pull requests as "Analyze (actions)" and "Analyze (python)", and both are required. "Windows CLI tests" runs but is not required.
- No linter or type checker is configured beyond CodeQL.

Branch protection on `main` requires one approval, code-owner review (`.github/CODEOWNERS`) and seven checks (Tests on ubuntu and macos, Windows smoke tests, Python 3.9 floor, Build release assets, and the two CodeQL analyses), with the branch up to date.

## The release flow

Every push to `main` runs CI. If `version` in `plugin.json` has no tag `v<version>` yet, the release workflow tags that commit and publishes a GitHub release with `semanticly` and `SHA256SUMS`, using `docs/releases/v<version>.md` as the lead of the notes when it exists. No approval stands between a merge and a release. So:

- A pull request that changes the version is a release. Change it only when the issue says so.
- The version lives in three places that move together: `plugin.json`, the `VERSION` constant in `scripts/semanticly`, and the version banner at the top of `README.md`. A test fails when the first two differ; none checks the README.
- Testers install from `main`, so a merge there reaches them even when no release is published.

## Branch for the second release

`integration/second-release` collects TODO AW24b's pull requests (DECISIONS §32.41) and reaches `main` in one merge that carries the version. It must be protected, as `main` is, with the same code owners, before it is created. A builder does not create it.

## Changing this file

Keep it to what is true of the code as it stands. Update it in the pull request that makes it untrue.

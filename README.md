# trust-harness

A Claude Code plugin that helps you trust code an agent wrote. It plans features with acceptance criteria you approve, builds them task by task, and verifies the result with scripts and independent reviewers instead of the builder's own word.

It works with any tech stack. The stack-specific parts (linters, test runners, best-practice skills) are entries in one config file per project.

## What it answers

| Question | How it is checked |
|---|---|
| Is the code tidy? | `quality-reviewer` subagent, rubric category `tidy` |
| Is it free of bloat and over-engineering? | rubric category `bloat` (abstractions with one caller, duplication, speculative options) |
| Does it follow best practice? | rubric `practice` plus any best-practice skills or guides you register |
| Does it follow the naming conventions? | `harness.py naming` (files and folders) plus rubric `naming` (identifiers) |
| Does each feature meet its acceptance criteria? | `ac-verifier` subagent: PASS, FAIL, or UNVERIFIED per criterion, with evidence |
| Is the git repository tidy? | `harness.py git`: commit format, WIP commits, oversized commits, branch names, junk files, large files, secrets, dirty tree |
| Do the automated checks pass? | `harness.py checks`: every command step you register |

## Workflow

```
/trust-harness:init                 once per project: detect the stack, choose steps, write config
/trust-harness:plan <feature>       goal → smallest design → tasks → ACs you pick, drop, or add to
/trust-harness:build [spec]         task by task, fast checks after each task
/trust-harness:verify [spec]        gates → independent reviewers → AC verdicts → report
/trust-harness:audit [path]         the same lenses over existing code; graded report
```

1. **Plan.** The agent restates the goal, proposes the smallest design, and drafts acceptance criteria (ACs). Each AC names how it is checked: `test`, `command`, `review`, or `manual`. You tick the ACs you want, drop the rest, and type your own through "Other". The result is a spec in `.harness/specs/`.
2. **Build.** The agent works through the spec's tasks. After each task it runs the steps marked `on = ["build"]` and fixes root causes. It never skips tests or disables lint rules to pass.
3. **Verify.** Scripts run the gates first. Then fresh subagents that didn't write the code review the diff against the rubric and your registered skills, and the AC verifier decides each AC with evidence. The main agent re-reads every serious finding before it reports it. The verdict is PASS, FAIL, or INCOMPLETE; UNVERIFIED never counts as a pass.
4. **Audit.** For code that already exists: the same lenses, split across areas, with ACs optionally derived from your docs. The report grades each question A to D.

## Install

Requires Claude Code, git, and Python 3.11+.

```bash
claude plugin marketplace add alviinaditya/trust-harness    # from GitHub
claude plugin install trust-harness@owsem.id
```

Update later with `claude plugin marketplace update owsem.id` and `claude plugin update trust-harness@owsem.id`.

To develop the plugin, add your local clone instead (`claude plugin marketplace add /path/to/trust-harness`): it is read in place, so edits apply after `/reload-plugins`.

Or try it for a single session without installing: `claude --plugin-dir /path/to/trust-harness/plugin`.

A marketplace added from a local path loads the plugin in place, so edits apply at the next session start or after `/reload-plugins`.

## Per-project files

Everything the harness writes lives in `<project>/.harness/`, which init adds to `.git/info/exclude` so nothing lands in a commit:

```
.harness/
  config.toml      steps, conventions, models, tracker
  specs/           one spec per feature (goal, tasks, ACs)
  reports/         verify and audit reports
  logs/            full output of each command step
```

To share the config with a team, commit `config.toml` yourself. The rest stays local.

Git worktrees reuse the main checkout's `.harness/`, so run init from the main checkout. `harness.py where` prints the folder in use.

## Extending: add a step

Each verification is one `[[step]]` block in `.harness/config.toml`. For example, to add react-doctor and a React best-practice skill:

```toml
[[step]]
id = "react-doctor"
kind = "command"
run = "npx -y react-doctor@latest ."
paths = ["**/*.tsx", "**/*.jsx"]

[[step]]
id = "react-practices"
kind = "review"
skill = "vercel-react-best-practices"
paths = ["**/*.tsx"]
```

Step kinds:
- `command`: any shell command; it passes on exit 0. This is the cheapest kind, so prefer it.
- `review`: a skill or markdown guide that the reviewer subagent applies to the files the step matches.
- `agent`: a specialist subagent with its own prompt.

See [plugin/references/config.md](plugin/references/config.md) for every key, more examples (Go, Python, security), and how to mirror specs to an MCP task tracker such as a kanban board.

## Token economy

- **Scripts decide everything that is mechanical.** Pass/fail, commit format, naming, and junk files cost no model tokens. Agents see a compact summary plus failure tails; full logs stay on disk.
- **Reviewers get paths, not pastes.** Each reads only its diff or area.
- **Fresh context only where it pays.** One reviewer and one AC verifier per verify run, more only for large diffs. The reviewer runs on Sonnet; AC judgment runs on Opus. Both are set in `[models]`.
- **Scoped steps.** `paths` keeps a React skill from loading for a SQL migration. `{files}` lets a linter run on only the changed files.
- **Reruns are partial.** After a fix, only the failed steps and ACs run again. A step that already passed on exactly the same code is reported as `PASS (cached)` instead of running again (`--no-cache` forces it).
- **No always-on hooks** and no context injected into every turn. Skills load only when invoked.
- **Proof that review steps ran.** Reviewers must list the steps they applied (`APPLIED`), and a missing step is reported as NOT RUN, never as a pass.
- **Audit asks before it spends.** It shows the reviewer count and lets you narrow the scope first.

## Layout

```
.claude-plugin/marketplace.json     local marketplace (this repo)
plugin/
  .claude-plugin/plugin.json
  skills/{init,plan,build,verify,audit}/SKILL.md
  agents/quality-reviewer.md         read-only reviewer, compact findings
  agents/ac-verifier.md              skeptical AC judge
  scripts/harness.py                 scope, checks, git, naming, inventory, where
  references/                        rubric, config, spec template, report formats
  templates/config.toml
tests/test_harness.py                behavior tests for harness.py (throwaway git repos)
tests/test_frontmatter.py            skill/agent frontmatter parses with the right types
```

## Development

```bash
python3 -m unittest discover -s tests       # script behavior tests
claude plugin validate . --strict           # manifest and layout
```

All harness files are in English so agents and people read the same text. Conversation with the user follows the user's language, and commit messages follow the project's `conventions.commit_language`.

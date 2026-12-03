---
name: init
description: Set up trust-harness in the current project. Detects the stack, proposes verification steps and conventions for the user to choose from, writes .harness/config.toml, and keeps .harness/ out of git. Run once per project, or again to add steps.
disable-model-invocation: true
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" *)
---

# trust-harness: init

Talk to the user in their language. Write every harness file in English.

Harness CLI: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"`. Run it exactly as written, without `|`, `grep`, `tail`, or redirects: its output is already short, the failure tails are the evidence, and the permission rule only matches the plain command. Config reference: `${CLAUDE_PLUGIN_ROOT}/references/config.md`.

## 1. Existing config

If `.harness/config.toml` exists, show its steps in one line each and ask what to change: add steps, change conventions, or start over. Edit only what the user picks, then go to step 5.

## 2. Detect, cheaply

Read only small manifest and config files; don't explore source code.
- Stack and commands: `package.json` scripts, `Makefile`, `go.mod`, `pyproject.toml`, `composer.json`, `Cargo.toml`, `Gemfile`, and the lockfile (it decides the package manager).
- Existing gates: linter and formatter configs, type checker, test runner, commitlint, git hooks (`.husky/`, `.pre-commit-config.yaml`), CI workflow files.
- Rules for agents: `CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, docs on conventions.
- Installed skills: `ls .claude/skills .agents/skills 2>/dev/null`, plus user and plugin skills you can see.
- Commit style and language: `git log --no-merges --format=%s -30`. Branch names: `git branch -a --format='%(refname:short)' | head -30`.
- File naming: `git ls-files | sed 's#.*/##' | head -200`, and folders that a framework names (routes, migrations).
- Generated or vendored paths for `project.ignore`: build output, generated route trees, migrations, snapshots, reference copies.

## 3. Let the user choose

One AskUserQuestion call, up to 4 questions, recommended options first:
1. **Command steps** (multiSelect): detected lint, typecheck, test, build, and e2e commands. Say which run on `build` (fast, per task) and which only on `verify`/`audit`. Slow suites (e2e) default to `verify` only.
2. **Review steps** (multiSelect): installed skills that match the stack (framework best practices, testing, API design), each as a `review` step scoped with `paths`. Offer at most 4. Skip generic writing or meta skills.
3. **Commit policy for build**: `never` / `per-task` / `ask`.
4. **Conventions**: the inferred commit pattern, commit language, branch pattern, and naming style, as one option to confirm, with an alternative.

## 4. Write the config

- Start from `${CLAUDE_PLUGIN_ROOT}/templates/config.toml` and fill in every detected value. Derive `commit_pattern` from the real commitlint config when there is one (types and scopes), not a generic one.
- Put the project's own rule docs in `project.docs` (at most 3). Summarize the hard rules in `conventions.rules` only when no doc holds them.
- Write `.harness/config.toml`. Add `.harness/` to the file `git rev-parse --git-path info/exclude` prints, unless git already ignores it (`git check-ignore -q .harness/x`). That path also works inside a worktree, where `.git` is a file. Don't edit `.gitignore`. Run init from the main checkout; worktrees reuse its `.harness/`.
- Tracker: leave `kind = "local"`. Mention in one line that an MCP task tracker (kanban, issues) can be connected later through `[tracker]`.

## 5. Smoke test and tune

Run `scope`, then `naming --all`, then `git --history 50`. If naming reports many hits caused by framework-dictated names, add those paths to `naming.ignore` and run it again. Don't run the full test suite here.

## 6. Report

In ≤12 lines: the steps registered, the conventions, what the smoke test found (counts only), and how to add a step (one `[[step]]` block; point to `references/config.md`). Next: `/trust-harness:plan <feature>` for new work, or `/trust-harness:audit` for the existing code.

---
name: build
description: Implement an approved trust-harness spec task by task. Runs the fast checks after each task, keeps the spec and tracker in sync, and ends by handing off to verify. Use after /trust-harness:plan, or when the user asks to build or implement a spec.
argument-hint: "[spec path or slug]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" *)
---

# trust-harness: build

Talk to the user in their language. Write every harness file in English. Commit messages follow `conventions.commit_pattern` and `conventions.commit_language`.

Harness CLI: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"`. Run it exactly as written, without `|`, `grep`, `tail`, or redirects: its output is already short, the failure tails are the evidence, and the permission rule only matches the plain command. In a git worktree, `.harness/` means the folder `harness.py where` prints (the main checkout's).

## 1. Pick up the spec

- Use the spec named in the argument. Otherwise use the newest `.harness/specs/*.md` with status `approved` or `in-progress`. If there is none, offer `/trust-harness:plan`.
- Read the whole spec and `.harness/config.toml`: `conventions`, `naming`, `build.commit`, and the `project.docs` relevant to the tasks.
- Set `status: in-progress`. Fire tracker event `build-start` when `tracker.kind = "mcp"`.
- If HEAD is on `project.base_branch`, create a work branch that matches `conventions.branch_pattern` (for example `feat/<slug>`) and record it in the spec as `branch:`.

## 2. Each unchecked task, in order

1. Make the smallest change that completes the task. Follow the existing patterns in neighboring code before inventing new ones. Respect `conventions.rules` and the naming config.
2. Write or update the tests named by ACs with method `test`. Tests assert observable behavior.
3. Run the fast gate: `harness.py checks --on build`. On failure, fix the root cause. Never pass a check by skipping or deleting tests, adding lint-disable comments, loosening types, or weakening assertions. If a check is truly wrong, stop and tell the user.
4. Tick the task in the spec. Fire tracker event `task-done`.
5. If `build.commit = "per-task"`, commit only this task's files with a message that matches the conventions. If it's `ask`, ask once at the start of the build and remember the answer.

If the plan turns out to be wrong (a task is impossible, or an AC conflicts with the code), stop and tell the user what you found and what you propose. Don't silently change the scope. Log every smaller deviation as one line under `## Notes`.

A large, independent task may go to a `general-purpose` subagent. Brief it with the task text, the spec path, the config path, and the rule "smallest change, follow existing patterns, run the build checks". Review its diff yourself before you tick the task.

## 3. Clean up before verify

Read `git diff <base> --stat`, then your own diff. Remove debug output, commented-out code, unused exports, files, or dependencies you added, and changes outside the spec's scope.

## 4. Hand off

Run `/trust-harness:verify` with the spec path. It reviews your work with fresh subagents. Don't grade your own work.

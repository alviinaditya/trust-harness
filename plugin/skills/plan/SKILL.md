---
name: plan
description: Plan a feature or non-trivial change before any code is written. Restates the goal, proposes the smallest design, splits it into verifiable tasks, and drafts acceptance criteria that the user picks from or extends. Writes .harness/specs/<date>-<slug>.md. Use when the user asks to plan, design, scope, or start a new feature.
argument-hint: "<what to build, or a tracker card id>"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" *)
---

# trust-harness: plan

Talk to the user in their language. Write every harness file in English. Don't write production code in this skill.

Spec format: `${CLAUDE_PLUGIN_ROOT}/references/spec-template.md`. Read it before drafting.

Harness CLI: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"`. Run it exactly as written, without `|`, `grep`, `tail`, or redirects: its output is already short, the failure tails are the evidence, and the permission rule only matches the plain command. In a git worktree, `.harness/` means the folder `harness.py where` prints (the main checkout's).

Workspace mode: start by running `harness.py workspace`. If it prints a `WORKSPACE <path>` line rather than `WORKSPACE none`, the repos are separate git repos under one workspace: also follow `${CLAUDE_PLUGIN_ROOT}/references/workspace.md` (its "Per skill" entry for this skill), which says where specs, reports, and configs live and how to pass `--repo`.

## 1. Load context, cheaply

- Read `.harness/config.toml`. If it's missing, tell the user to run `/trust-harness:init` and stop.
- If the argument is a card id of the tracker (`tracker.kind = "mcp"`), read the card with the tracker's read tool; its title and description are the feature request.
- Read `conventions.rules` and only the `project.docs` that bear on this feature.
- Find the code the feature touches. If that takes more than ~5 file reads, start an `Explore` subagent and ask for paths plus a 10-line summary of how the area works, not file contents.

## 2. Restate

If an ambiguity would change the design, ask now (AskUserQuestion, ≤3 questions), with the goal in 1-2 sentences and the smallest change that meets it in the question text. Otherwise put the goal, the smallest change and any assumption in the first 1-2 lines of step 4's question text, before the AC list, and go on.

## 3. Draft

Follow the spec template:
- **Approach**: the smallest design that works. Reuse existing modules and patterns. Name what gets simpler or deleted, not only what gets added. No speculative abstractions, options, or extension points.
- **Docs**: name the existing doc sections this change makes wrong (`path#heading`), to fix in place by the task that changes the behavior, or write `none`. Never plan a new markdown file unless the user asks for one: summaries, notes, and changelogs become context nobody needs.
- **Tasks**: ordered and small. Each ends in a check that can be run.
- **ACs**: observable behavior, one per AC, written as QA and as the user: positive, negative, and edge cases from the template's list, each AC with its `case`, a method (`test`, `command`, `review`, `proof` when `[proof] enabled`, `manual`) and a `how`. Cover the error and edge cases that matter. A `proof` AC names a scenario of the proof script (`how: scenario <name>: <what it must show>`), taken from the feature map at `proof.features` when set; a scenario the script doesn't have yet gets its own task.
- **Invariants**: of the config's `[[invariant]]` entries whose `paths` cover the code the feature touches, one without a `check` that this change could break gets an AC (method `test` where a test can show it holds, else `review`), `source: default`.
- **Default ACs**: judge each of `plan.default_acs` against what this change touches. Keep the ones that apply, with `source: default`. Skip the rest yourself and name them in one line with the reason, for example `Skipped defaults: tests cover behavior, locale text (KB-only change)`. Never offer the user an AC you would advise dropping. Never reword a default AC to tolerate a failing step. If a blocking step already fails on the base branch, ask the user once: fix it in this spec as its own task (Recommended), or fix it first in a separate spec. Verify fails while any blocking step fails, whatever the ACs say.

## 4. The user chooses the ACs

A tick always means "keep". Ask in two steps, so agreeing with the plan takes one click:

1. One single-select AskUserQuestion: "Use these N acceptance criteria?" When step 2 asked nothing, the question text starts with the goal, smallest change and assumption (1-2 lines). The question text holds the whole AC list, one line per AC (`AC-n [case]: gist — method`, positives first, then negatives and edges), then the skipped-defaults line. Options: `Use all N (Recommended)`, `Choose which to keep`, each with a one-line description. Write the list only in the question text: text written before the dialog is hidden while it is open, and options carry only a label and a one-line description. The user can type their own ACs through "Other": keep all the listed ones and add those.
2. Only after `Choose which to keep`: AskUserQuestion with `multiSelect: true`, up to 4 ACs per question and up to 4 questions per call. Label each option `AC-n <3-word gist>` and put the full AC and its method in the description. The question text says: "Tick the ACs to keep; unticked ones are dropped. Type your own to add it."

- Rewrite every user-added AC into the same format, give it a method, mark it `source: user`, and number it after the others.
- More than 16 candidate ACs means the feature is too big. Propose a split into smaller specs instead of asking.
- If the user drops an AC you consider essential, such as an error path that would lose data, say why in one line, once. The user decides.

When the config has `[[step]]` entries with `optional = true`, ask one more AskUserQuestion with `multiSelect: true` listing them (label the step id, description its `run`, `skill`, or `agent`). Put the steps whose `paths` match the planned change first, with "Recommended" in the description. Unticked steps don't run. With no optional steps, ask nothing.

## 5. Write and hand off

- Write `.harness/specs/<yyyy-mm-dd>-<slug>.md` with `status: approved` and `base:` set to the current branch, plus `steps: [<ticked optional step ids>]` when any were ticked. Run `harness.py spec-check <spec>` and fix what it prints until it passes.
- If `tracker.kind = "mcp"`, follow `tracker.instructions` for the `plan` event and store the returned id as `tracker_ref`. If the plan started from an existing card, set `tracker_ref` to that card's id instead, create no card, and run the `link` event if the instructions define one. When the spec fixes a failing action of a feature verify (the user came from its report or card), also fire `relate` if the instructions define it. If the tracker fails, say so in one line and carry on.
- Reply in ≤15 lines: the goal, the tasks (one line each), the chosen ACs (ids and gists), and the spec path. Ask whether to start `/trust-harness:build`.

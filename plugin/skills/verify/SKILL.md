---
name: verify
description: Verify the current change against its spec and the project's quality gates. Runs the registered command steps and hygiene scripts, then independent review subagents, then an acceptance-criterion-by-criterion verdict with evidence. Writes a report to .harness/reports/. Use when the user asks to verify, check, or review work before it is merged, or at the end of /trust-harness:build.
argument-hint: "[spec path or slug] [--quick] [--force] [--base <ref>]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" *)
---

# trust-harness: verify

Talk to the user in their language. Write every harness file in English.

Two rules shape this skill. The builder never grades its own work: judgment happens in fresh subagents. And whatever a script can decide is decided by a script, so tokens go only to judgment.

Harness CLI: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py"`. Run it exactly as written, without `|`, `grep`, `tail`, or redirects: its output is already short, the failure tails are the evidence, and the permission rule only matches the plain command. In a git worktree, `.harness/` means the folder `harness.py where` prints (the main checkout's).

Workspace mode: start by running `harness.py workspace`. If it prints a `WORKSPACE <path>` line rather than `WORKSPACE none`, the repos are separate git repos under one workspace: also follow `${CLAUDE_PLUGIN_ROOT}/references/workspace.md` (its "Per skill" entry for this skill), which says where specs, reports, and configs live and how to pass `--repo`. Formats: `${CLAUDE_PLUGIN_ROOT}/references/report-format.md`. Rubric: `${CLAUDE_PLUGIN_ROOT}/references/rubric.md`.

## 1. Scope

- Spec: use the argument, else the spec whose `branch:` is the current branch, else the newest spec with status `in-progress` or `verified`. If there is none, verify without ACs and say so in the report.
- Run `harness.py scope --spec <spec path>` (leave out `--spec` without a spec; pass `--base <ref>` when given). If no files changed, say so and stop.
- `STATE` fingerprints what the verdict depends on (code, base, config, criteria). If `scope` prints `VERIFIED <report>`, nothing changed since that report passed: reply with its verdict line, its AC counts as written there, and its path, and stop. Run again only with `--force`.
- `INVARIANTS` lists the invariants the change touches. Pass the lines to the reviewer.
- `NEW MARKDOWN` lists markdown files the change adds that the spec doesn't name. Pass them to the reviewer as rubric D2 candidates.

## 2. Deterministic gates

Run `checks`, `git --spec <spec>`, and `naming` in parallel (one message, three Bash calls). Without `--quick`, start the quality reviewer(s) and `agent` steps from step 3 in that same message: they don't need the gate results, so a slow test suite doesn't hold them up. Keep only their RESULT, FAIL/WARN headings, and failure tails. `checks` skips a step that already passed on exactly this code (`PASS ... (cached ...)`). Pass `--no-cache` only when the user asks for a fresh run or the environment changed (services, env vars).

With `--quick`, stop here: print the RESULT lines and the verdict the gates alone allow.

## 3. Independent review

The reviewers and `agent` steps already started with the gates. Start the ac-verifier once the gates are done, because it reuses their results instead of running the suite again. Pass paths, not file contents.

Waiting for subagents: their results arrive by themselves as notifications. Don't poll, sleep, or call ScheduleWakeup or other timers while you wait. A pending timer keeps the session busy long after the work is done.

- **`trust-harness:quality-reviewer`**, with `model` set to config `models.reviewer`. The brief: the mode (`verify`), the base ref, untracked files from scope, the rubric path, `conventions.rules`, the `project.docs` paths, the spec path, the `INVARIANTS` lines, and each applicable `review` step (its id, the source path printed by `scope`, `focus`, and files). Use one reviewer for up to ~15 changed files and 3 review steps. Above that, split by area, up to `review.max_parallel`.
- **`trust-harness:ac-verifier`**, with `model` set to config `models.verifier` (leave it out for `inherit`). The brief: the spec path, the base ref, the report-format path, the step-2 RESULT lines, `verify.isolation` with `{n}` = 1, and, when an AC uses method `proof`, the command `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/harness.py" proof run <spec> --scenario <name>` written out in full. Skip it when there is no spec.
- **Each applicable `agent` step**: its `agent` type, with its `prompt` plus the base ref, the files, and "Reply with finding lines as in <report-format path>".

## 4. Triage

Open the cited lines for every `blocker` and `major` finding and confirm it. Drop what you can't confirm, and count the drops. Don't add findings of your own unless they're blatant. Your job here is to filter, not to do a second review. Add `Lint:` to a confirmed finding the reviewer left unmarked when a linter rule plainly fits it.

A review step that no reviewer lists in `APPLIED` did not run. Report it as NOT RUN. If it is blocking, re-brief one reviewer for just that step.

## 5. Verdict and report

- Apply the verdict rules in report-format.md, using `verify.fail_on`.
- Merge the reviewers' `READ` lines into the report's `Read this first` (≤5 lines, reading order; drop lines that point at files a finding says to delete).
- Collect `Rules to add` from the confirmed findings marked `Lint:` or `Invariant:`, as report-format.md describes. Grep each rule's pattern across the repository for its "Elsewhere today" count. Run `harness.py stats`: a finding whose rule it lists as recurring has been corrected before, so say so and put its rule first.
- When an AC used `proof`, run `harness.py proof finish <spec> --verdict <verdict>`. It prints the manifest; if it ends with `NEXT`, fire tracker event `proof` with that manifest (attach the files if the tracker's tools can) and rerun it with `--tracker ok|failed`. Put its lines in the report's `Proof` section; don't hash or list the files yourself.
- Write the report to the path `harness.py report-path --kind verify --spec <spec>` prints (`--label <branch>` without a spec), with the `STATE` from scope in its header. Then run `harness.py findings record <report> --model <models.reviewer>`: it tags each finding new, known, or regressed and moves the ones already accepted or marked false-positive out of the findings. If it prints `NEXT resolve`, open both citations and run `findings resolve` for each (`--same-as` when it is the same issue); drop a line merged into an accepted or false-positive finding. Set the verdict line from what remains.
- Update the spec: tick the AC boxes that passed, and set `status: verified` (PASS) or `failed` (FAIL); leave it `in-progress` for INCOMPLETE. Fire tracker event `verify` when `tracker.kind = "mcp"`.

## 6. Reply

In ≤15 lines: the verdict, the AC counts (pass/fail/unverified), the gate results, the top 5 confirmed findings, what a person must check by hand, the `Read this first` lines, and the report path. Then offer to fix, and, when the report has rules to add, to add them as well. Fixes go through the build rules. Adding a rule follows the build rules, and the rule is proven before it counts: plant one violation, run the step, confirm it fails with the rule's message, then remove the plant. If code elsewhere already breaks it, fix those places in the same change; with more than ~5 places, offer one spec "adopt <rule> and remove the N copies" through `/trust-harness:plan` instead, and until it lands add the step with `blocking = false` and say so. A fix for a finding also fixes every copy the finding cites. A fix for a `security`, `invariant`, or blocker finding starts with a test that fails on the bug, and the test stays; a `regressed` finding means an earlier fix had no such test or missed a copy, so say which. Once the fix round passes, run `findings set <ids> --status fixed --ref <commit or test>`. When the user calls a finding an accepted risk or not a bug, record it in their words: `findings set <id> --status accepted|false-positive --reason "..."`; never decide that yourself. After fixing, verify again on only what failed: `checks --only <ids>`, and the ac-verifier on only the failed ACs. A blocker or major fix also gets a quality reviewer on just the fixed files. Append the result to the report and update its `State:`.

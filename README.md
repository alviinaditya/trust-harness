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
| Does each feature meet its acceptance criteria? | `ac-verifier` subagent: PASS, FAIL, or UNVERIFIED per criterion, with evidence; with `[proof]` on, it runs the real app through your proof script and looks at the screenshots or transcripts it saves |
| Is the loop getting better? | `harness.py stats`: how many specs pass on the first verify, fix rounds, the median wall time to a verified change, and findings that keep coming back (corrected twice: make it a lint rule) |
| Do the docs still match the code, without piling up? | rubric `docs`: a doc the change made wrong, and markdown nobody asked for (summaries, notes, recaps), are findings; verify reports open with a 5-line "Read this first" path through the change, and audits show each grade's trend |
| Is the git repository tidy? | `harness.py git`: commit format (subject, scope, footers, the spec's card reference), WIP commits, oversized commits, branch names, junk files, large files, secrets, dirty tree |
| Do the automated checks pass? | `harness.py checks`: every command step you register, once you have trusted its command with `trust.py` (`checks` prints the line to run; it lists the commands and prints a second line with a one-time token, and only running that records). Anything that lets the model run `trust.py` itself, such as a permissive mode or allow rule, removes this guarantee |

## Workflow

```
/trust-harness:init                 once per project: detect the stack, choose steps, write config
/trust-harness:plan <feature>       goal → smallest design → tasks → ACs you pick, drop, or add to
/trust-harness:build [spec]         builder subagents per task (parallel when split), fast checks per batch
/trust-harness:verify [spec]        gates → independent reviewers → AC verdicts → report
/trust-harness:verify --feature X   an existing feature: confirm its ACs with you, then verify them
/trust-harness:audit [path]         the same lenses over existing code; graded report
/trust-harness:audit --context      the text agents read: what to delete, enforce, or keep
```

1. **Plan.** The agent restates the goal, proposes the smallest design, and drafts acceptance criteria (ACs). Each AC names how it is checked: `test`, `command`, `review`, `proof` (the running app, when `[proof]` is on), or `manual`. One click accepts them all; "Choose which to keep" lets you tick the ones you want, and you can type your own. The result is a spec in `.harness/specs/`.
2. **Build.** The session orchestrates and `builder` subagents write the code. There is one builder per task. A large task is split into builders that own disjoint files and run in parallel. After each batch, the session runs the steps marked `on = ["build"]` once, sends failures back to a fresh builder, and commits per the project's policy. Nobody passes a check by skipping tests or disabling lint rules.
3. **Verify.** Scripts run the gates first. Then fresh subagents that didn't write the code review the diff against the rubric and your registered skills, and the AC verifier decides each AC with evidence. The main agent re-reads every serious finding before it reports it. Steps marked `optional = true` run only when a spec lists them in `steps:` or you pass `--with`; `--only <ids>` runs just those steps. The verdict is PASS, FAIL, or INCOMPLETE; UNVERIFIED never counts as a pass. Findings a linter could catch come with a "Rules to add" list, so a mistake is fixed once and then blocked for good.
4. **Feature verify** (`--feature <action | area | all>`). For a product that already exists: a feature map lists the areas users know (catalog) and, under each, the actions they take there (create an item, test deploy), with docs and code paths. An area is verified in one session with one verdict per action, and `harness.py features` shows which are verified, failing, stale (their code changed since the PASS), or not started. Per action, the agent drafts ACs from the docs, asks you about behavior the docs leave open ("the code does X: intended, a bug, or don't know?"), and verifies the confirmed ACs on the feature's files. The verdict is about behavior; tidiness of old code is left to the audit.
5. **Audit.** For code that already exists: the same lenses, split across areas, with ACs optionally derived from your docs. The report grades each question A to D.
6. **Context audit** (`/trust-harness:audit --context`). For the text agents read: CLAUDE.md, rules, `project.docs`, guides. `harness.py context` measures it by when it loads (every session, every agent brief, per review, on demand). A reviewer then sorts each rule: restates the code, already enforced by a check, enforceable (a lint rule to add), stale, or generic. Only judgment calls stay as prose. On the sample monorepo it found ~35% of the per-agent text removable, plus a lint rule that blocked imports the docs allowed. It takes about 12 minutes, so run it monthly or after docs grow, not per change.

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
  findings.json    ledger of confirmed findings across runs (harness.py findings)
  timing.json      local verify start stamps, for the report's Wall time
```

To share the config with a team, commit `config.toml` yourself, and `findings.json` with it: accepted risks are team decisions. The rest stays local.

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

See [plugin/references/config.md](plugin/references/config.md) for every key, more examples (Go, Python, security), and how to mirror specs to a task tracker. Any tracker with an MCP server works (Trello, ClickUp, Linear, Jira, GitHub or GitLab issues, Kaneo): the plugin has no tracker-specific code, only plain-English `instructions` per event, which init can draft from the connected server's tools. `/trust-harness:plan CLO-7` plans from an existing card, `/trust-harness:build CLO-7` finds its spec, and an optional `build-gate` makes build wait until someone moves the card to a ready column.

## Multi-repo workspaces

For a system split across repos (services, frontends, a contracts repo), keep one **environment repo** that holds the agent setup and clones the service repos inside it, ignored:

```
environment/                     run Claude here
  CLAUDE.md  .mcp.json           system map; shared MCP servers (the tracker)
  .harness/workspace.toml        repo globs, tables every repo inherits, cross-repo steps
  .harness/repos/<name>/         each repo's config (committed) and logs (ignored)
  .harness/specs/  reports/      all specs and reports, one place, one board
  projects/<system>/<repo>/      the service repos, each its own git repo
```

- `/trust-harness:init` at the root notices the nested repos and offers workspace mode.
- A feature that crosses repos is **one spec**: `repos: [contracts, gateway, agent]`, tasks tagged `[repo]`, the same branch in every repo, commits per repo, one card on the board labelled with its repos.
- Verify runs each repo's gates and reviewer in parallel, then the workspace's cross-repo steps (contract drift, an integration test), then one AC verdict across all repos. The report records a state per repo; the "already verified" shortcut applies only when every repo is unchanged.
- The CLI takes `--repo <name>` for any repo command and `checks --workspace` for the cross-repo steps. `findings record` and `verdict` run at the workspace root, without `--repo`.
- A step can name the workspace root as `{workspace}` (a repo step reading a shared contract: `run = "node {workspace}/dev/check-contract.mjs"`). Such a step is never cached, since it reads outside its repo.
- A working example: [examples/workspace](examples/workspace) (a Go api and a React web repo, shared conventions, invariants per repo, a contract step), exercised end to end by `tests/workspace_smoke.py`.

Measured on a mock workspace (contracts, a Go gateway, a Go agent): init 129 s; plan of a 3-repo feature 161 s; build of 3 parallel builders, then verify (which caught a real contract violation), then a fix round and verify again, 10 min in total; verify again on unchanged repos 24 s. Details: [plugin/references/workspace.md](plugin/references/workspace.md).

## Stronger evidence: property tests and formal verification

Example tests check the inputs someone thought of, and reviewers read the code. For code where a bug is expensive (money, balances, order or provisioning state, locking, retries), you can ask for more:

| Level | What it shows | Cost | Use it for |
|---|---|---|---|
| Example tests | The cases you wrote work | Low | Everything |
| Property-based tests | A rule holds for thousands of generated inputs; a failure comes with the smallest input that breaks it | Low | Calculations, parsers, invariants |
| Formal verification | A machine-checked proof that the code meets its spec for **every** input | High | A small critical core |
| Model checking (TLA+) | A design holds in every ordering of events: concurrency, crashes, retries | Medium | Distributed or concurrent flows, before the code exists |

All of them plug in as ordinary `command` steps, so the harness needs no change. Pass/fail comes from a tool, not from a model's opinion.

### 1. Start with property-based tests

Write a rule that must always be true, not one example. JavaScript with [fast-check](https://fast-check.dev):

```js
import test from "node:test";
import assert from "node:assert/strict";
import fc from "fast-check";
import { splitAmount } from "../src/billing.js";

test("split parts always add up to the total", () => {
  fc.assert(
    fc.property(fc.integer({ min: 0, max: 1e9 }), fc.integer({ min: 1, max: 100 }), (total, n) => {
      const parts = splitAmount(total, n);
      assert.equal(parts.length, n);
      assert.equal(parts.reduce((a, b) => a + b, 0), total);
      assert.ok(Math.max(...parts) - Math.min(...parts) <= 1);
    }),
  );
});
```

An implementation that rounds (`Math.round(total / n)` for every part) fails at once with `Counterexample: [1,2]`: 1 split two ways becomes 1 + 1. These tests run in your existing `test` step. In Python, use [Hypothesis](https://hypothesis.readthedocs.io) (`@given(st.integers(), ...)`); in Go, `testing/quick` or [rapid](https://github.com/flyingmutant/rapid).

In `/trust-harness:plan`, state the rule as an AC, for example: `AC-4: split parts always sum to the total, for any total and part count — test (property test)`.

### 2. Prove the critical core

Formal verification proves that code matches a written spec. With [Dafny](https://dafny.org), the spec is the `ensures` lines, and `dafny verify` proves them for every input without running the code:

```dafny
method Max(a: int, b: int) returns (m: int)
  ensures m >= a && m >= b
  ensures m == a || m == b
{
  if a > b { m := a; } else { m := b; }
}
```

`dafny verify` exits 0 when every rule is proven. If the body is changed to `m := a;`, it exits non-zero and points at `ensures m >= a && m >= b`.

Dafny compiles proven code to JavaScript, Python, Go, Java, or C#, so the core can live inside an ordinary project (`dafny build --target:js`; the JavaScript output needs the `bignumber.js` package). Add it as a step:

```toml
[[step]]
id = "proofs"
kind = "command"
run = "dafny verify core/billing.dfy"
paths = ["core/**"]
```

Tools by stack: Dafny (compiles to the languages above), [Verus](https://github.com/verus-lang/verus) and [Kani](https://github.com/model-checking/kani) (Rust), [Frama-C](https://frama-c.com) (C), [SPARK](https://www.adacore.com/about-spark) (Ada), [Lean](https://lean-lang.org) (general proofs). For a design rather than code, write a [TLA+](https://lamport.azurewebsites.net/tla/tla.html) spec and run its model checker, TLC, as a step: `java -jar tools/tla2tools.jar -config specs/Wallet.cfg specs/Wallet.tla`. TLC exits non-zero when it finds a violation and prints the steps that lead to it.

<details>
<summary>Example: two payments race on one balance</summary>

```tla
---- MODULE Wallet ----
EXTENDS Integers
VARIABLES balance, pc, seen
Procs == {1, 2}
Init == balance = 10 /\ pc = [p \in Procs |-> "check"] /\ seen = [p \in Procs |-> 0]
\* Each request reads the balance, then pays 7 later if what it read was enough.
Check(p) == /\ pc[p] = "check" /\ seen' = [seen EXCEPT ![p] = balance]
            /\ pc' = [pc EXCEPT ![p] = "pay"] /\ UNCHANGED balance
Pay(p) == /\ pc[p] = "pay" /\ pc' = [pc EXCEPT ![p] = "done"] /\ UNCHANGED seen
          /\ balance' = IF seen[p] >= 7 THEN balance - 7 ELSE balance
Next == \E p \in Procs : Check(p) \/ Pay(p)
NonNegative == balance >= 0
====
```

`Wallet.cfg`:

```
INIT Init
NEXT Next
INVARIANT NonNegative
CHECK_DEADLOCK FALSE
```

TLC reports `Invariant NonNegative is violated` and exits 12: both requests read a balance of 10, both pay, and the balance ends at -4. Checking the current balance when paying (`IF balance >= 7`), as a database row lock would, makes it pass.

</details>

### 3. Guard the proof itself

A passing proof only means the code matches the spec. Two things keep that meaningful:

- **You approve the spec.** Put each `ensures` rule or TLA+ invariant in the plan as an AC, so you read it before anything is built. A wrong spec proves the wrong thing.
- **Block escape hatches.** Agents under pressure can "prove" anything with an assumption. Fail the build when one appears:

  ```toml
  [[step]]
  id = "no-proof-escapes"
  kind = "command"
  run = '''grep -rnE "assume|\{:axiom\}|\{:verify false\}|allow-warnings" core/; test $? -eq 1'''
  paths = ["core/**"]
  ```

  The words to block per tool: Dafny `{:axiom}` (an `assume {:axiom}` lets wrong code verify with exit 0) and `--allow-warnings` (without it, a bare `assume` or `{:verify false}` already fails); Lean `sorry`, `axiom`; Verus `assume(`, `admit(`, `external_body`.

Keep the proven part small. Proofs cost several times the code they cover, so use them where a bug is expensive and let tests and review cover the rest.

## Token and time economy

AI help is only worth it if it is faster than doing the work by hand, so the harness spends wall-clock time as carefully as tokens.

- **Scripts decide everything that is mechanical.** Pass/fail, commit format, naming, and junk files cost no model tokens. Agents see a compact summary plus failure tails; full logs stay on disk.
- **Reviewers get paths, not pastes.** Each reads only its diff or area.
- **Each role gets the model it needs.** All of them are set in `[models]`:

  | Role | Default | Why |
  |---|---|---|
  | Orchestration (plan, triage, commits) | session model | Holds the conversation; its context stays small because it delegates the code. |
  | `builder` | Sonnet | Executes small tasks from a precise spec; verify catches its mistakes. |
  | `quality-reviewer` | Opus | Triage drops false findings, but nothing catches what a reviewer misses. |
  | `ac-verifier` | Opus | Gives the final PASS/FAIL; no stage after it. |
- **Scoped steps.** `paths` keeps a React skill from loading for a SQL migration. `{files}` lets a linter run on only the changed files.
- **Reruns are partial.** After a fix, only the failed steps and ACs run again. A step that already passed on exactly the same code is reported as `PASS (cached)` instead of running again (`--no-cache` forces it).
- **Unchanged code is not verified twice.** `scope` prints a `STATE` fingerprint of the code, the harness config, the spec's criteria, and the plugin's own files (after a plugin upgrade an earlier PASS is no longer reused), and each verify report records it. When the last PASS report has the same state, `scope` prints `VERIFIED <report>` and verify answers from it in seconds (`--force` reruns it).
- **Slow steps don't block judgment.** The quality reviewer starts in the same message as the gates, so a long test suite and the review run side by side. Builders and reviewers of one batch run in parallel.
- **Waiting is event-driven.** Skills wait for subagent notifications and never set timers, so a session ends as soon as its work does.
- **Findings become rules.** When a reviewer's finding is a pattern a linter can match (an import, a call, a literal), the report proposes the rule, with a message that says the fix. Once added and proven with a planted violation, that mistake costs no review tokens again.
- **Scans converge instead of looping.** A review samples the code, so every rerun finds "new" bugs that were there all along. Invariants (`[[invariant]]`) turn a class of hole into a statement a command step decides on every line, and the findings ledger (`harness.py findings`) remembers what runs found: a finding comes back as `known` or `regressed`, accepted risks stop coming back, and `findings show` says CONVERGED once two runs in a row find no new blocker or major.
- **Procedures are code, not prose.** Report names, the already-verified check, spec format (`spec-check`), and new markdown files (`NEW MARKDOWN` in `scope`) are decided by the CLI, so skills stay short and the model doesn't re-derive them each run.
- **No always-on hooks** and no context injected into every turn. Skills load only when invoked.
- **Proof that review steps ran.** Reviewers must list the steps they applied (`APPLIED`), and a missing step is reported as NOT RUN, never as a pass.
- **Audit asks before it spends.** It shows the reviewer count and lets you narrow the scope first.

Measured on a small Node project (one feature with 3 tasks and 15 ACs):

| Run | Wall time |
|---|---|
| `init` | 32 s |
| `plan` → `build` (3 builders in 2 batches) → `verify` → fix round | 6 min |
| `verify` on changed code | 2.5 min |
| `verify` on code that already passed | 15 s |
| `audit src` (one reviewer, no ACs) | 2 min |

## Layout

```
.claude-plugin/marketplace.json     local marketplace (this repo)
LICENSE                             MIT
plugin/
  .claude-plugin/plugin.json
  LICENSE                           the same MIT text, so the installed plugin carries it
  skills/{init,plan,build,verify,audit}/SKILL.md
  agents/builder.md                  writes one unit of work within the files it owns
  agents/quality-reviewer.md         read-only reviewer, compact findings
  agents/ac-verifier.md              skeptical AC judge
  scripts/harness.py                 entry point: arguments and dispatch to the subcommands (scope, checks, git, naming, inventory, where, workspace, spec-check, report-path, verdict, context, proof, stats, features, findings)
  scripts/trust.py                   the user's command to trust a root's configured commands
  scripts/lib/                       the code, one module per area, each at most 400 lines (a test enforces it)
    output.py repo.py                output guard and text helpers; git, workspace discovery, config loading
    scope.py state.py checks.py      changed files and steps; the verify STATE and timing; running command steps
    trust_store.py                   the trust store and its refusal to run untrusted commands
    githygiene.py naming.py          git subcommand; naming subcommand
    inventory.py workspace.py        inventory subcommand; where and workspace subcommands
    specs.py verdict.py              spec lookup and structure, report paths and parsing; a report's verdict
    proof.py stats.py features.py    proof scripts; loop health; the feature map
    findings.py context.py           the findings ledger; context sizes
  references/                        rubric, config, spec template, report formats
  templates/config.toml
tests/test_<area>.py                 behavior tests for the harness scripts (throwaway git repos), one file per area: scope, state, checks, git, proof, trust, output_guard, harness_paths, findings, verdict, features, stats, naming, context, inventory, specs, workspace, structure
tests/harness_support.py             shared fixtures for those tests: script paths, sample configs, the HarnessCase and WorkspaceCase base classes
tests/test_frontmatter.py            skill/agent frontmatter parses with the right types
tests/install_smoke.py               installs the plugin into a temp Claude config dir and runs it on examples/sample-app
examples/sample-app/                 small notes CLI whose harness config, specs, feature map and proof script exercise most harness features in the install smoke
tests/workspace_smoke.py             installs the plugin into a temp Claude config dir and runs it on a workspace built from examples/workspace
examples/workspace/                  environment repo with a Go api and a React web repo, their configs, a contract step and a cross-repo spec for the workspace smoke
```

## Development

```bash
python3 -m unittest discover -s tests       # script behavior tests
claude plugin validate . --strict           # manifest and layout
python3 tests/install_smoke.py              # installed-plugin smoke (needs the claude CLI)
python3 tests/workspace_smoke.py            # workspace-mode smoke (needs claude, git, go, node, npm and network for npm ci)
```

All harness files are in English so agents and people read the same text. Conversation with the user follows the user's language, and commit messages follow the project's `conventions.commit_language`.

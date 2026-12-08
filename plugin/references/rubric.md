# Review rubric

The yardstick for every trust-harness review. It is stack-agnostic. Stack rules come from the project's `review` steps (skills or guides), and they win over this file when the two disagree. Project conventions (config `conventions.rules`, `project.docs`) win over both.

## Severity

| Severity | Meaning | Examples |
|---|---|---|
| `blocker` | Wrong behavior, data loss, security hole, or a broken build/test. | Unhandled error path that corrupts state; secret in code; AC not met. |
| `major` | Correct today, but costly: a reader or the next change will trip on it. | Duplicated logic in 3 places; abstraction with one caller; test that asserts nothing. |
| `minor` | Local quality issue with a clear, cheap fix. | Misleading name; a 120-line function that splits cleanly; magic number. |
| `nit` | Taste. Report only when asked for nits. | Word choice in a comment. |

Never report what a formatter or linter in the project's steps already enforces.

## Categories and checks

Each finding names one category. The rule ids (`T1`, `B2`, ...) go in the finding line so reports can be grouped and counted.

### `tidy`: structure and readability
- **T1** A function or file does one job. A function over ~60 lines, or a file over ~400 lines, gets a closer look, not an automatic finding.
- **T2** Nesting is shallow. Prefer guard clauses and early returns over 3+ levels of nesting.
- **T3** Related code sits together. A feature's code is not scattered across unrelated folders, and a folder doesn't mix unrelated concerns.
- **T4** No dead code: unused exports, files, parameters, branches, feature flags, or commented-out code.
- **T5** No debug leftovers: console/print debugging, `TODO` without an owner or ticket, temporary files.
- **T6** Comments explain *why*, not *what*. Remove comments that restate the code, and flag stale ones.

### `bloat`: over-engineering
- **B1** No abstraction without at least two real callers: interfaces, factories, base classes, generic helpers, wrappers.
- **B2** No speculative configuration, options, or extension points nobody uses yet.
- **B3** No duplicated logic. Search (grep) for the same shape elsewhere before reporting, and cite every copy.
- **B4** No reinvented wheels: hand-written code for what the standard library, the framework, or an existing project module already does.
- **B5** No pass-through layers: a function or module that only forwards to another adds reader load for nothing.
- **B6** The diff is proportional to the problem. Unrelated refactors, renames, or reformatting mixed into a feature are a finding.
- **B7** No new dependency for something small enough to write in a few lines, or that a present dependency already covers.

### `practice`: best practice
- **P1** Validate untrusted input at the boundary (HTTP, CLI, file, queue). Trust internal types after that.
- **P2** Errors are handled or deliberately propagated. Nothing is swallowed silently, and user-facing errors are actionable.
- **P3** Side effects (I/O, time, randomness, network) sit at the edges; core logic stays pure where practical.
- **P4** Resources are released (connections, files, timers, subscriptions); retries and jobs are idempotent.
- **P5** Types and schemas make invalid states hard to represent. No `any`/untyped escape hatches without a reason.
- **P6** Follow the patterns the project already uses for the same problem. A second way of doing the same thing is a finding, even when it is "better".
- **P7** Security: report under category `security` below.
- **P8** Performance traps that are obvious from the code: N+1 queries, unbounded loops or lists, work repeated inside loops or renders.

### `security`: one id per class of hole
Name the class, not only the instance: a fix covers every place the class occurs, and a class that keeps coming back becomes an invariant.
- **V1** Injection: untrusted data reaches SQL, a shell, a template, a path, or a regex without the safe API (parameters, argument lists, escaping, a fixed root).
- **V2** Authorization: data is fetched or changed without checking that the caller may (ownership, tenant, role), or the check is in the UI only.
- **V3** Authentication and sessions: missing or bypassable login, CSRF, session fixation, tokens that never expire or leak to logs or URLs.
- **V4** Secrets and crypto: secrets in code or logs, weak or home-made crypto, non-constant-time comparison of secrets, predictable randomness for tokens.
- **V5** Untrusted input to the outside: server-side requests to user-given hosts (SSRF), unsafe deserialization, file uploads without type and size limits.
- **V6** Limits and races: unbounded input, missing rate limits on costly or guessable endpoints, check-then-act races on money, quotas, or state.

### `invariant`: only with configured invariants
A finding that breaks one of the config's `[[invariant]]` statements uses its id as the rule: `invariant/INV-2`. Its severity is `blocker` unless the brief says otherwise.

### `naming`
- **N1** Names follow the project convention for files, folders, types, functions, variables, and constants (config `[naming]` plus the language's idiom).
- **N2** Names say what a thing is or does, in the domain's language. Avoid `data`, `info`, `handle`, `manager`, `util`, and `helper` without a qualifier.
- **N3** One concept has one name across the codebase: not `user`/`account`/`member` for the same thing.
- **N4** Booleans read as predicates (`isActive`, `hasAccess`); functions are verbs; collections are plural.
- **N5** Abbreviations only when universal in the domain (`id`, `url`, `db`).

### `tests`
- **Q1** Tests assert observable behavior (output, state, response), not implementation details (private calls, internal structure).
- **Q2** Each AC with method `test` has a test that would fail if the behavior broke. A test that cannot fail is a finding.
- **Q3** Error and edge paths that matter have tests, not only the happy path.
- **Q4** Tests are deterministic: no sleeps for timing, no order dependence, no real network unless the project's tests do that on purpose.
- **Q5** No skipped, focused (`.only`), or disabled tests left behind.

### `docs`: documentation that stays true and small
- **D1** A doc the change makes wrong is fixed in the same change: `project.docs`, READMEs, and docs that describe the changed behavior, commands, config, or architecture. In an audit, a doc statement the code contradicts. Cite the doc line and the code. `major` when the doc would lead a reader to do the wrong thing.
- **D2** No markdown nobody asked for: summary, changelog, "implementation notes", plan, or recap files, and doc sections that restate the code or the diff. Docs say how the system works now; history lives in git and the specs. Fix: delete it, or fold its one useful sentence into an existing doc.
- **D3** Doc edits are proportional: change the sentences that became wrong. Rewriting, padding, or restructuring a doc the task didn't ask for is a finding.

### `context`: agent-facing text (context audits only)
Applies to the text agents read: CLAUDE.md and its imports, `.claude/rules`, `project.docs`, review guides. Each finding is one claim (a rule or statement) in that text; end it with `(~<n> tokens)`, the size of the text the fix removes. `major` for text loaded in every session or every agent brief, `minor` for on-demand text.
- **C1** Restates what the code, types, config, or a command already say: a file tree, a list of functions or scripts, a command's flags. Fix: delete it.
- **C2** Already enforced by a check that runs: a lint rule, a type, a test, or a harness step. Cite the check. Fix: delete it, or leave a one-line pointer to the check.
- **C3** Mechanically enforceable but not enforced. Mark it `Lint:` with the rule. Fix: add the rule, then delete the prose.
- **C4** Contradicts the code or config today. Fix: correct it in place, or delete it.
- **C5** Generic advice a capable model follows anyway ("write clean code", "handle errors"), or the same rule in several files. Fix: delete it, or keep one copy.
- A rule that only judgment can apply, and that is stated once and briefly, passes. Don't report it.

### `scope`: only when a spec is given
- **S1** Every changed file serves a task or AC in the spec. Unplanned changes are a finding (scope creep).
- **S2** Every task in the spec is done; nothing was silently dropped.

## How to review

1. Read the diff (or the area) first. Open surrounding code only to judge a specific suspicion.
2. Before reporting duplication (B3) or a convention break (P6, N1), grep to prove it. Cite the evidence.
3. Prefer fewer, confirmed findings over many guesses. When unsure, drop the finding or mark it `(unconfirmed)`.
4. Every finding has a concrete fix, and the fix is the smallest change that solves it. "Consider refactoring" is not a fix.

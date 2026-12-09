# Report formats

Short, fixed formats. Agents produce them, and both people and later agents read them, so the shapes stay stable.

## Finding line (reviewers)

```
- [<severity>] <category>/<rule> <path>:<line> — <problem>. Fix: <smallest fix>.[ Lint: <tool> <rule> — <what it matches>[; allowed in <path>].][ Invariant: <statement>.]
```

The `Lint:` and `Invariant:` parts are optional. A reviewer adds `Lint:` when a linter rule could catch every future case of the problem, and `Invariant:` when a `security` finding (or another blocker) belongs to a class that no configured invariant states (see "Rules to add" below). `<path>:<line>` must point at the offending line itself: the ledger recognizes a finding again by that line's text.

Example:

```
- [major] bloat/B1 src/billing/invoice-factory.ts:12 — InvoiceFactory has one caller and only calls `new Invoice()`. Fix: inline it at src/billing/create-invoice.ts:40 and delete the file.
```

A reviewer's whole reply is:

```
SCOPE <what was reviewed, one line>
APPLIED <review step ids applied, or "none">
READ <verify mode: ≤5 lines, path[:line] — why to read it; the reading order for a teammate>
FINDINGS <n>
<finding lines, most severe first>
NOTES <optional, ≤3 lines: patterns across findings, things not reviewed and why>
```

## AC verdict line (ac-verifier)

```
- AC-<n> <PASS|FAIL|UNVERIFIED> — <evidence>.
```

Evidence is one of:
- a test: `test <file>::<test name> passed; asserts <what>`
- a command: `` `<command>` exit 0; output shows <what> ``
- code: `<path>:<line> <how the code meets or misses it>` (only for ACs with method `review`)
- proof: `proof <scenario>: <file> shows <what>`
- for UNVERIFIED: `needs human: <exact steps to check>` or `blocked: <why>`

## Verify report: `.harness/reports/<yyyy-mm-dd>-<slug>-verify.md`

```markdown
# Verify: <spec title or branch>

Verdict: **PASS | FAIL | INCOMPLETE** · Base: `<ref, or feature>` · Head: `<short sha>` · State: `<STATE from scope>` · Date: <yyyy-mm-dd>
Evidence: <a> executed (test/command/proof), <b> judged (review), <c> manual[, <d> unknown]
Wall time: <n> min
Spec: `.harness/specs/<file>.md` (or "none")

## Read this first
<≤5 lines from the reviewers' READ lines, merged in reading order: `path[:line]` — why. The 5-minute path for a person to understand the change; no prose beyond these lines>

## Acceptance criteria
| AC | Verdict | Evidence |
|---|---|---|

## Gates
<`checks: RESULT <PASS|FAIL> (<steps and times>)` on its own line (`<repo> checks: …` per repo in a workspace), then git / naming RESULT lines and failing step names>
<review steps: applied, or NOT RUN (missing from a reviewer's APPLIED line)>
<the scope `SKIPPED <id> (reason)` lines as printed, or `skipped steps: none`>

## Findings (confirmed)
<finding lines, most severe first; "None." when empty. `findings record` appends `[F-<n> new|known|regressed]` to each and moves ledger-suppressed ones to a `Suppressed by the ledger:` line>

Dropped as unconfirmed: <n>

## Proof
<the `proof finish` lines: MANIFEST files with size and sha256, PUBLISH results, KEPT or DELETED; omit the section when no AC used proof>

## Rules to add
<from confirmed findings marked Lint:, see below; omit the section when there are none>

## Next steps
<numbered, smallest first; what makes the verdict PASS>
```

`harness.py verdict <report>` applies these rules and sets the header's verdict; the rules describe what it computes. It also writes the `Evidence:` line (PASS ACs counted by their spec's method; none when `Spec: none`) and, below it, `Wall time: <n> min`: the minutes since `scope --spec` first ran for that spec (`.harness/timing.json`; a fix-round rerun replaces the line, a PASS closes the start). Without a start there is a WARN and no new line; an existing line is kept only on a PASS report. It reads the AC table (first word of each Verdict cell), the anchored `[<repo> ]checks: RESULT <PASS|FAIL>` lines of `## Gates` and `## Fix round <n>` sections only (each repo prefix, or none, has its own result: Gates sets it, each fix round in turn overrides only the prefixes it has lines for, and any FAIL among a prefix's lines in one section makes that prefix FAIL), `<id> (--only, blocking)` anywhere in `## Gates`, and the confirmed findings. A fix round appends a `## Fix round <n>` section ending in its own `checks: RESULT <PASS|FAIL>` line, which stands on its own line (a gate line inside a sentence, or a Gates section without one, makes the verdict INCOMPLETE), and updates each re-judged AC cell to `<VERDICT> (fix round n; was X)`.

- **FAIL** when a prefix's final `checks: RESULT` is FAIL, an AC is FAIL, or a confirmed finding is at or above config `verify.fail_on`. Findings the ledger marks fixed, accepted or false-positive (same rule and path) don't count.
- **INCOMPLETE** when nothing fails but at least one AC is UNVERIFIED, or a verify the user started with `--only` skipped a blocking step that is not optional (an `<id> (--only, blocking)` skip line; `(--only, advisory)` does not count). A fix round's own `checks --only <ids>` rerun does not trigger it. That cap holds even when everything that ran passed.
- **PASS** otherwise.

## Audit report: `.harness/reports/<yyyy-mm-dd>-audit.md`

```markdown
# Audit: <project> (<scope>)

Date: <yyyy-mm-dd> · Commit: `<short sha>` · Areas: <n> · Reviewers: <n> · Mode: <quality | quality + AC>

## Scorecard
| Question | Grade | Trend | Why (one line, with counts) |
|---|---|---|---|
| Is the code tidy? | | | tidy findings |
| Is it free of bloat and over-engineering? | | | bloat findings |
| Does it follow best practice? | | | practice findings + stack review steps |
| Does it follow naming conventions? | | | naming findings + `harness.py naming` |
| Are the tests trustworthy? | | | tests findings + test step result |
| Do features meet their acceptance criteria? | | | AC verdicts, or "not run" |
| Do the docs match the code? | | | docs findings (D1-D3) |
| Is the git repository tidy? | | | `harness.py git` |
| Do the automated checks pass? | | | `harness.py checks` |

## Top fixes
<≤10 numbered items, ordered by value ÷ effort, each citing finding ids or paths>

## Findings by area
### <area>
<confirmed finding lines>

## Rules to add
<from confirmed findings marked Lint:, see below; omit the section when there are none>

## Loop health
<the `harness.py stats` lines: first-pass rate, fix rounds, median wall time to verified, recurring findings and lint rules; then the `findings show --scope <scope>` lines: open findings, rediscovery, estimate, CONVERGED or NOT CONVERGED>

## Acceptance criteria (if run)
<per feature: AC table as in the verify report>

## Raw gate output
<the RESULT lines and WARN headings from the scripts, not full logs>
```

## Context audit report: `.harness/reports/<yyyy-mm-dd>-audit-context.md`

```markdown
# Context audit: <project>

Date: <yyyy-mm-dd> · Reviewers: <n>

## Budget
| Class | Files | Tokens now | Tokens after fixes |
|---|---|---|---|
| Always (every session) | | | |
| Per agent (project.docs) | | | |
| Per review (guides) | | | |

## Findings
<confirmed context/C1-C5 finding lines, most tokens first>

## Rules to add
<from C3 findings, as below>

## Kept
<one line: how many rules passed as judgment calls, and in which files>
```

## Rules to add

A finding fixed once comes back with the next change; a lint rule stops it for good, at no token cost, at the line where it happens. This section lists the rules that would have caught confirmed findings:

```
- <tool> <rule>: <what it forbids>. Message: "<what to do instead>". Allowed in: <the one layer that may still use it, e.g. internal/platform/clock/**, or "nowhere">. Catches: <finding paths, n>. Elsewhere today: <n places, or "none">.
```

- Only confirmed findings marked `Lint:`. Merge findings that one rule would catch. At most 5, most occurrences first, then most severe.
- The message says the fix, not only the ban: the agent that trips the rule reads it and corrects the code.
- "Allowed in" names the wrapper layer for an API that needs judgment: the raw call stays legal only there, and product code calls the wrapper.
- "Elsewhere today" is a grep for the same pattern outside the findings, so the user knows what turning the rule on would break. Those copies teach the next agent the pattern, so adopting the rule includes removing them.
- A finding marked `Invariant:` adds a line `- invariant: <statement>. Check: <the lint rule or test that would decide it, or "review only">. Catches: <finding paths, n>.` Adopting it adds an `[[invariant]]` to the config, with its check step proven like a lint rule.

## Findings ledger

`.harness/findings.json`, written only by `harness.py findings`. A scan reads a sample of the code, so a finding missing from one run is not fixed, and one found again is not new. The ledger remembers each confirmed finding by its rule, path, and the text of the cited line:
- `findings record <report>` reads `Findings (confirmed)` or, in an audit, `Findings by area`. It marks each finding `new`, `known` (the cited line has the same text as an earlier finding's of the same rule and file), or `regressed` (fixed before, back now). It marks a finding `possibly …` when an earlier one of the same rule and file sits within 3 lines, or cited a line that no longer exists: a script can't tell a citation a line off from a second bug next door, so triage decides with `findings resolve <id> --same-as <old>` or `--distinct`, and nothing converges until it does. A merge keeps the retired id as an alias (`merged` in the ledger, with its own rule and path), so `verdict` counts a report line still tagged with it by the live finding's status. Accepted and false-positive findings are suppressed and stop counting. In a workspace, findings cite `<repo>:<path>:<line>`; a bare path that exists in two repos is warned about, not guessed. A line with a severity tag that is not a finding line (`1. [major] …`, a `-` line without ` — `) is printed as `MALFORMED` and refused: nothing is written until the report is fixed. A report whose earlier run recorded 0 findings is recorded again; one with findings records only its untagged finding lines (a fix round's new ones) and prints `RECORDED already` when every line is tagged.
- `findings set <ids> --status fixed --ref <commit or test>`, `accepted --reason`, `false-positive --reason`. Only the user decides accepted; nothing becomes fixed because a run didn't find it.
- `findings show` prints the open findings and, per scope (the report name without its date), new blocker+major per run, how many of the last run's findings were seen before, an estimate of the issues still unfound (from the overlap of the last two runs, only when both saw the same code), and CONVERGED once two runs in a row found no new blocker or major.

Trend: the grade in the newest earlier audit report of the same scope, then this one (`B→C`, `=` when equal, `new` when there is none). It shows decay between audits without another file.

Grade per question, from confirmed findings only:
- **A**: no blocker and no major. An A means nothing significant was found.
- **B**: no blocker, 1 to 3 major.
- **C**: 1 blocker, or 4 or more major.
- **D**: 2 or more blockers.
- For the AC question, over all verified ACs: **A** = no FAIL and at most 10% UNVERIFIED; **B** = FAIL at most 5% or UNVERIFIED at most 25%; **C** = FAIL at most 15%; **D** = more. Say how many features were sampled out of how many the docs describe.
- For gate questions (git, checks), after triage: **A** = PASS; **B** = warnings of 1-2 kinds; **C** = warnings of 3 or more kinds; **D** = a blocking step failed or a secret was confirmed. A false positive dropped in triage doesn't count.

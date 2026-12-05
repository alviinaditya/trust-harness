# Spec template

Specs live at `.harness/specs/<yyyy-mm-dd>-<slug>.md`. The spec is the source of truth for what "done" means. The tracker, if any, mirrors it.

```markdown
---
title: <short feature name>
status: draft | approved | in-progress | verified | failed | derived
created: <yyyy-mm-dd>
base: <branch or commit the work starts from>
branch: <work branch, filled by build>
tracker_ref: <card or issue id, when tracker.kind = "mcp">
repos: <workspace mode only: [repo, ...]; base becomes { repo: ref, ... } — see workspace.md>
---

# <title>

## Goal
<1-2 sentences: the user-visible outcome and why it matters.>

## Scope
- In: <what changes>
- Out: <what deliberately does not change>

## Approach
<The smallest design that meets the goal, in ≤10 lines. Name the existing modules it reuses and anything it deletes or simplifies. No speculative extension points.>

Docs: <existing doc sections this change makes wrong, to fix in place (path#heading); or "none". A new doc file only when the user asked for one.>

## Tasks
- [ ] T1: <one small change> — check: <how to know it's done (test or command)>
- [ ] T2: ...

## Acceptance criteria
- [ ] AC-1: <Given/When/Then, or one plain sentence a stranger can check>
  - method: test | command | review | proof | manual
  - how: <test file or name to write/run, command to run, what to read, or `scenario <name>: <what the proof must show>`>
  - source: agent | user | default

Skipped defaults: <default ACs that don't apply to this change, with the reason; or "none">

## Notes
<Deviations from the plan found during build, one line each.>
```

## Writing good ACs

- Observable: describe what a user, caller, or operator can see, not how the code is built. Not "uses a cache". Instead: "the second identical request returns within 50 ms".
- Checkable by a stranger: someone with no context can decide PASS or FAIL from the AC alone.
- One behavior per AC. Split "and" into two ACs.
- Include the failure and edge cases that matter (invalid input, empty state, permissions, concurrency, limits).
- Pick the cheapest reliable method: `test` > `command` > `review` > `proof` > `manual`. `proof` (only when `[proof]` is on) runs the real app through the project's proof script and judges the files it saves, such as a screenshot or an HTTP transcript: use it for what a user sees and tests can't show. Use `manual` only for what a machine truly can't check (visual feel, copy tone). Each one becomes an UNVERIFIED item a person has to sign off.
- Keep a spec to at most 16 ACs. More means the feature should be split.

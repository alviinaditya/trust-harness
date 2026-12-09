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
steps: <optional step ids this spec runs: [e2e, ...]; leave out when none>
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
  - case: positive | negative | edge

Skipped defaults: <default ACs that don't apply to this change, with the reason; or "none">

## Notes
<Deviations from the plan found during build, one line each.>
```

## Feature form

A feature spec verifies one action of a feature that already exists (`/trust-harness:verify --feature`). It has no base, approach, or tasks; its `paths` are the scope instead of a diff:

```markdown
---
title: <feature name as users know it>
status: approved | verified | failed
created: <yyyy-mm-dd>
feature: <action slug from the feature map>
area: <its area slug>
paths: [<globs of the feature's code and tests, one inline list>]
source_doc: <the doc that promises the behavior, if any>
tracker_ref: <card id, when there is one>
---

# <title>

## Goal
<What the feature promises users, in 1-2 sentences.>

## Acceptance criteria
- [ ] AC-1: ...
  - method: ...
  - how: ...
  - source: doc | user | default | agent
  - case: positive | negative | edge
```

`source: doc` marks an AC a doc states. The audit's `derived` specs use the same frontmatter, so `harness.py features` lists both.

## Writing good ACs

- Observable: describe what a user, caller, or operator can see, not how the code is built. Not "uses a cache". Instead: "the second identical request returns within 50 ms".
- Checkable by a stranger: someone with no context can decide PASS or FAIL from the AC alone.
- One behavior per AC. Split "and" into two ACs.
- Write them as QA and as the user: what the user sets out to do must work (`positive`), what must not happen must fail safely (`negative`), and the boundaries hold (`edge`). Every spec has at least one positive and one negative AC; `spec-check` enforces it. Default ACs (`source: default`) need no case. A spec with truly no failure path writes `Negative cases: none — <why>` under the ACs.
- Walk this list for each action and keep what applies; name what you skipped in one line:
  - **Invalid input**: empty, wrong format, too long, out of range; the values just inside and just outside each limit (`edge`).
  - **Not permitted**: not logged in, the wrong role, someone else's record.
  - **Wrong state**: the record is suspended, deleted, already done, or busy with another job.
  - **Dependency fails**: the database, a queue, or a remote server is down or times out.
  - **Limits and repeats**: rate limits, quotas, a double submit, two users at once.
- A negative AC names what the user sees (the message or status) and what stays unchanged: no partial record, no charge, no job queued. "Returns an error" alone is not checkable.
- Pick the cheapest reliable method: `test` > `command` > `review` > `proof` > `manual`. `proof` (only when `[proof]` is on) runs the real app through the project's proof script and judges the files it saves, such as a screenshot or an HTTP transcript: use it for what a user sees and tests can't show. Use `manual` only for what a machine truly can't check (visual feel, copy tone). Each one becomes an UNVERIFIED item a person has to sign off.
- Keep a spec to at most 16 ACs. More means the feature should be split.

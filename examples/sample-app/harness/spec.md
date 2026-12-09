---
title: Notes search
status: in-progress
created: 2026-01-01
base: main
tracker_ref: NOTE-1
steps: [e2e]
---

# Notes search

## Goal
Find saved notes by a word.

## Approach
`store.find` filters the loaded notes case-insensitively; `notes find <word>` prints the matches.

## Tasks
- [ ] T1: add `find` to the store and the CLI — check: `python3 -m unittest -q`

Docs: docs/features.md

## Acceptance criteria
- [ ] AC-1: `notes find milk` prints the notes that contain "milk", ignoring case.
  - method: test
  - how: test_cli.py::CliTest.test_find_ignores_case
  - source: agent
  - case: positive
- [ ] AC-2: `notes find zzz` prints nothing when no note matches.
  - method: test
  - how: test_cli.py::CliTest.test_find_prints_nothing_without_match
  - source: agent
  - case: negative

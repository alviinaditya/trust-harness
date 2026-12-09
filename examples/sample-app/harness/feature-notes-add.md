---
title: Add a note
status: in-progress
created: 2026-01-01
feature: notes-add
paths: [notes/store.py, notes/cli.py]
---

# Add a note

## Goal
`notes add` stores a note and says which number it got.

## Acceptance criteria
- [ ] AC-1: `notes add milk` prints `added note 1` on an empty file.
  - method: test
  - how: test_cli.py::CliTest.test_add_then_list_numbers_notes
  - source: agent
  - case: positive
- [ ] AC-2: A second `notes add` prints `added note 2`.
  - method: test
  - how: test_cli.py::CliTest.test_add_then_list_numbers_notes
  - source: agent
  - case: edge

Negative cases: none — `add` accepts any text.

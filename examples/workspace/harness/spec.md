---
title: Notes search
status: in-progress
created: 2026-01-01
repos: [api, web]
base: { api: main, web: main }
branch: feat/notes-search
tracker_ref: NOTE-1
---

# Notes search

## Goal
Find saved notes by a word, from the API through the web app.

## Approach
`GET /notes/find?word=` filters the store case-insensitively; the web client calls it through the contract's route table.

## Tasks
- [ ] T1 [api]: serve `GET /notes/find` from the store — check: `go test ./...`
- [ ] T2 [web]: add `find` to the client and a search box — check: `npm test`

Docs: none

## Acceptance criteria
- [ ] AC-1: `GET /notes/find?word=milk` returns the notes containing "milk", ignoring case.
  - method: test
  - how: handlers_test.go::TestFindIgnoresCase
  - source: agent
  - case: positive
- [ ] AC-2: The contract step passes: api and web serve and call the same routes.
  - method: command
  - how: harness.py checks --workspace --only contract
  - source: agent
  - case: positive
- [ ] AC-3: `POST /notes` with an empty text is rejected with 400.
  - method: test
  - how: handlers_test.go::TestAddEmptyTextIsBadRequest
  - source: agent
  - case: negative

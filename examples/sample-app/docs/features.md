# Notes features

The feature map read by `harness.py features` and proof planning. An area line, then one indented line per action a user takes.

- capture: Capture notes | docs: docs/features.md#capture
  - notes-add: Add a note | docs: docs/features.md#capture | paths: notes/store.py, notes/cli.py | scenario: add-and-list
  - notes-list: List notes | docs: docs/features.md#capture | paths: notes/cli.py | scenario: add-and-list
- search: Search notes | docs: docs/features.md#search
  - notes-find: Find notes by word | docs: docs/features.md#search | paths: notes/store.py, notes/cli.py | scenario: find

## Capture
`notes add "text"` stores a note and prints `added note <n>`. `notes list` prints the notes numbered from 1.

## Search
`notes find <word>` prints the notes that contain the word, ignoring case.

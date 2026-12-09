#!/bin/sh
# Proof scenarios for the harness: sh proof.sh <scenario> <out-dir> runs the notes CLI on seed data and saves the transcript in the out dir.
set -eu
scenario=$1 out=$2
notes() { python3 -m notes.cli --file "$out/notes.json" "$@"; }
case "$scenario" in
  add-and-list)
    { notes add "buy milk"; notes add "call Ada"; notes list; } > "$out/transcript.txt" ;;
  find)
    { notes add "buy milk"; notes add "call Ada"; notes find milk; } > "$out/transcript.txt" ;;
  *)
    echo "unknown scenario: $scenario" >&2
    exit 1 ;;
esac

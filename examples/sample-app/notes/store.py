"""Notes on disk: the only module that touches files (INV-1)."""

import json
from pathlib import Path


def load(path: Path) -> list[str]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def add(path: Path, text: str) -> int:
    notes = load(path)
    notes.append(text)
    path.write_text(json.dumps(notes), encoding="utf-8")
    return len(notes)


def find(path: Path, word: str) -> list[str]:
    return [note for note in load(path) if word.lower() in note.lower()]

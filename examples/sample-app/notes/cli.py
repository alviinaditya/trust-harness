"""Command line: `python3 -m notes.cli [--file notes.json] add|list|find ...`."""

import argparse
import sys
from pathlib import Path

from notes import store


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="notes")
    parser.add_argument("--file", type=Path, default=Path("notes.json"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add").add_argument("text")
    commands.add_parser("list")
    commands.add_parser("find").add_argument("word")
    args = parser.parse_args(argv)
    if args.command == "add":
        print(f"added note {store.add(args.file, args.text)}")
    elif args.command == "list":
        for number, note in enumerate(store.load(args.file), 1):
            print(f"{number}. {note}")
    else:
        for note in store.find(args.file, args.word):
            print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

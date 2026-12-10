#!/usr/bin/env python3
"""Trust the commands in a root's harness config: python3 trust.py <root> [<token>] [--config <file>].

The user runs this (the skills never do): until a command is recorded for its root, harness.py
refuses to run it. Without a token it prints the root's untrusted commands, keeps them under a fresh
random token in $XDG_STATE_HOME/trust-harness/pending.json (default ~/.local/state), prints the line to
run, and records nothing. With that token it records them, but only if they are still exactly the
commands that were listed. The token lives only in the state dir and in this script's output, so
nothing a repo prints or contains can produce it.
"""

import argparse
import hmac
import os
import secrets
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # so an installed plugin gets no __pycache__
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # lib lives beside this script

from lib.output import die, guarded_output, one_line, say_reserved, say_result
from lib.trust_store import load_pending, print_untrusted, record_trusted, root_commands, save_pending, trust_command, trust_file, untrusted_commands


def main() -> int:
    with guarded_output():
        return run()


def run() -> int:
    parser = argparse.ArgumentParser(description="trust the commands of a harness root")
    parser.add_argument("root")
    parser.add_argument("token", nargs="?")
    parser.add_argument("--config")
    args = parser.parse_args()
    if not Path(args.root).is_dir():
        die("usage: python3 trust.py <root> [<token>] [--config <file>]")
    root = Path(args.root).resolve()
    key = str(root)
    config = os.path.abspath(args.config) if args.config else None
    commands = root_commands(root, config)
    untrusted = untrusted_commands(root, commands)
    pending = load_pending(root)
    if args.token is None:
        if not untrusted:
            say_reserved(f"TRUST {root}: nothing untrusted")
            return 0
        token = secrets.token_hex(16)
        pending[key] = {"token": token, "commands": untrusted, "config": config}
        save_pending(root, pending)
        print_untrusted(untrusted)
        say_reserved(f"NEXT run yourself: ! {trust_command(root, token, config)}")
        return 2
    entry = pending.get(key)
    if not isinstance(entry, dict) or not isinstance(entry.get("token"), str) \
            or not hmac.compare_digest(entry["token"].encode(), args.token.encode()):
        die(f"no pending review of {root} has that token; nothing recorded. Run without a token to review again")
    if entry.get("config") != config or entry.get("commands") != [list(pair) for pair in untrusted]:
        die(f"the untrusted commands of {root} changed since they were listed; "
            f"nothing recorded. Run without a token to review them again")
    record_trusted(root, commands)
    del pending[key]
    save_pending(root, pending)
    say_reserved(f"TRUST {root}: {len(commands)} command(s) in {trust_file(root)}")
    for step_id, command in commands:
        say_result(f"TRUSTED {step_id}: {one_line(command)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

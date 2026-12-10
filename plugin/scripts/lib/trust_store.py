"""The trust store: which commands a root has trusted, pending reviews, and the refusal to run others."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
from pathlib import Path

from .output import die, one_line, say_reserved, say_result
from .repo import find_workspace, read_toml, soft_config, validate_steps


TRUST_SCRIPT = Path(__file__).resolve().parents[1] / "trust.py"


def trust_file(root: Path) -> Path:
    """Outside every repo: a repo can never ship its own trust.

    An XDG_STATE_HOME that is relative or inside root is ignored for the default, so the store never
    lands in the repo whose commands it vouches for.
    """
    default = Path.home() / ".local" / "state"
    state = Path(os.environ.get("XDG_STATE_HOME") or default)
    if not state.is_absolute() or state.resolve().is_relative_to(root.resolve()):
        state = default
    return state / "trust-harness" / "trusted.json"


def load_trusted(root: Path, strict: bool = False) -> dict:
    """The store; a missing or corrupt one is empty (trusts nothing), unless strict, which dies on a corrupt one."""
    path = trust_file(root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        if strict:
            die(f"{path} is corrupt: fix or delete it, then trust again")
        return {}
    return data


def command_hash(command: str) -> str:
    return hashlib.sha256(command.encode()).hexdigest()


def root_commands(root: Path, override: str | None = None) -> list[tuple[str, str]]:
    """(id, command) of every command a harness call keyed to root may run: step commands, proof commands."""
    config = soft_config(root, override)
    commands = [(s["id"], s["run"]) for s in config.get("step", []) if s["kind"] == "command"]
    proof = config.get("proof", {})
    commands += [(f"proof.{key}", proof[value]) for key, value in (("run", "run"), ("publish", "publish_command"))
                 if proof.get(value)]
    if find_workspace(root) == root:
        steps = read_toml(root / ".harness" / "workspace.toml").get("step", [])
        validate_steps(steps)
        commands += [(s["id"], s["run"]) for s in steps if s["kind"] == "command"]
    return commands


def untrusted_commands(root: Path, commands: list[tuple[str, str]]) -> list[tuple[str, str]]:
    trusted = set(load_trusted(root).get(str(root.resolve()), []))
    return [(i, c) for i, c in commands if command_hash(c) not in trusted]


def trust_command(root: Path, token: str = "", override: str | None = None) -> str:
    args = [str(TRUST_SCRIPT), str(root.resolve()), *([token] if token else []),
            *(["--config", os.path.abspath(override)] if override else [])]
    return " ".join(["python3", *map(shlex.quote, args)])


def print_untrusted(untrusted: list[tuple[str, str]]) -> None:
    for step_id, command in untrusted:
        say_result(f"UNTRUSTED {step_id}: {one_line(command)}")


def record_trusted(root: Path, commands: list[tuple[str, str]]) -> None:
    store = load_trusted(root, strict=True)
    store[str(root.resolve())] = sorted({command_hash(command) for _, command in commands})
    path = trust_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, indent=2) + "\n")


def pending_file(root: Path) -> Path:
    return trust_file(root).with_name("pending.json")


def load_pending(root: Path) -> dict:
    """The reviews awaiting their token, by root; a missing or corrupt file is empty (nothing can be recorded)."""
    try:
        data = json.loads(pending_file(root).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_pending(root: Path, pending: dict) -> None:
    path = pending_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pending, indent=2) + "\n")


def require_trusted(root: Path, commands: list[tuple[str, str]], override: str | None = None) -> None:
    """Exit 2 before anything runs unless every (id, command) is trusted for root; lists all the root's untrusted ones."""
    trusted = set(load_trusted(root).get(str(root.resolve()), []))
    if all(command_hash(c) in trusted for _, c in commands):
        return
    print_untrusted(untrusted_commands(root, root_commands(root, override)))
    say_reserved(f"NEXT run yourself: ! {trust_command(root, override=override)}")
    sys.exit(2)

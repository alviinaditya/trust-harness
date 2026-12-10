"""Running command steps with the pass cache and trust check (checks subcommand)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .output import die, say_result, tail
from .repo import contained, find_workspace, harness_dir, harness_home, load_config, read_toml, repo_root, validate_steps, workspace_of
from .scope import applicable_steps, chosen_steps, only_steps, scope_for
from .state import code_state
from .trust_store import require_trusted


def substitute(template: str, ready: dict[str, str]) -> str:
    """One pass over the template, so replacement text is never scanned for placeholders again."""
    return re.sub(r"\{(\w+)\}", lambda m: ready.get(m[1], m[0]), template)


def render_step(step: dict, scoped: list[str] | None) -> tuple[str, list[str]]:
    """The shell text of a step and its arguments. Files never enter the text: {files} becomes "$@",
    and the files (or '.' for all) are passed as separate arguments. {workspace} becomes "$HARNESS_WORKSPACE"."""
    command = step["run"]
    text = substitute(command, {"files": '"$@"', "workspace": '"$HARNESS_WORKSPACE"'})
    return text, (["."] if scoped is None else scoped) if "{files}" in command else []


def cmd_checks(args: argparse.Namespace) -> int:
    if args.workspace:
        return workspace_checks(args)
    root = repo_root()
    config = load_config(root, args.config)
    files, label = scope_for(args, root, config)
    if files is not None and not files:
        print(f"SCOPE {label}: no changed files, nothing to check")
        return 0
    state = None if args.no_cache else code_state(root)  # taken before steps write anything
    return run_steps(args, root, config, files, label, harness_dir(root) / "logs", state, args.config,
                     (workspace_of(root) or (None,))[0])


def workspace_checks(args: argparse.Namespace) -> int:
    """The workspace's own steps (cross-repo checks), run from the workspace root, never cached."""
    workspace = find_workspace(Path.cwd()) or (workspace_of(repo_root()) or (None,))[0]
    if not workspace:
        die("--workspace: no .harness/workspace.toml at or above this folder")
    config = read_toml(workspace / ".harness" / "workspace.toml")
    validate_steps(config.get("step", []))
    for step in config.get("step", []):
        if step.get("optional"):
            die(f"workspace step '{step['id']}': optional is only for a repo's own steps")
    return run_steps(args, workspace, config, None, "workspace", workspace / ".harness" / "logs", None, None, workspace)


def run_steps(args: argparse.Namespace, root: Path, config: dict, files: list[str] | None,
              label: str, log_dir: Path, state: str | None, override: str | None = None, workspace: Path | None = None) -> int:
    tail_lines = config.get("checks", {}).get("tail_lines", 25)
    home = harness_home(root)
    log_dir = contained(home, log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    selected, _ = applicable_steps(config, files, args.on, chosen_steps(config, args, root), only_steps(config, args, root))
    steps = [(step, scoped) for step, scoped in selected if step["kind"] == "command"]
    print(f"SCOPE {label} | stage '{args.on}' | {len(steps)} command step(s)")
    if not workspace:
        for step, _ in steps:
            if "{workspace}" in step["run"]:
                die(f"step '{step['id']}' uses {{workspace}}, which needs workspace mode, but {root} is not part of a workspace (no .harness/workspace.toml above it, or its repos globs don't match it)")
    plan = []
    for step, scoped in steps:
        command, argv = render_step(step, scoped)
        pass_file = contained(home, log_dir / f"{step['id']}.pass")
        log_path = contained(home, log_dir / f"{step['id']}.log")
        key = state and "{workspace}" not in step["run"] and hashlib.sha256(json.dumps([state, command, argv]).encode()).hexdigest()
        plan.append((step, command, argv, pass_file, log_path, key,
                     bool(key and pass_file.exists() and pass_file.read_text() == key)))
    require_trusted(root, [(step["id"], step["run"]) for step, *_ in plan], override)
    blocking_failures = []
    for step, command, argv, pass_file, log_path, key, cached in plan:
        if cached:
            say_result(f"PASS {step['id']} (cached: same code and command as the last pass; --no-cache reruns)")
            continue
        pass_file.unlink(missing_ok=True)
        started = time.monotonic()
        try:
            result = subprocess.run(
                ["sh", "-c", command, "harness", *argv], cwd=root, capture_output=True, text=True,
                timeout=step.get("timeout", 900), env={**os.environ, "HARNESS_WORKSPACE": str(workspace)} if workspace else None,
            )
            output, code = result.stdout + result.stderr, result.returncode
        except subprocess.TimeoutExpired as error:
            output, code = f"{error.stdout or ''}{error.stderr or ''}\nTIMEOUT", -1
        elapsed = time.monotonic() - started
        log_path.write_text(f"$ {command}\n# argv: {json.dumps(argv)}\n{output}")
        shown_log = log_path.relative_to(root) if log_path.is_relative_to(root) else log_path

        blocking = step.get("blocking", True)
        if code == 0:
            if key:
                pass_file.write_text(key)
            say_result(f"PASS {step['id']} ({elapsed:.1f}s)")
            continue
        status = "FAIL" if blocking else "WARN"
        guarded = [i["id"] for i in config.get("invariant", []) if i.get("check") == step["id"]]
        broken = f" invariant {', '.join(guarded)} broken;" if guarded else ""
        say_result(f"{status} {step['id']} ({elapsed:.1f}s, exit {code}){broken} log: {shown_log}")
        print("  | " + tail(output, tail_lines).replace("\n", "\n  | "))
        if blocking:
            blocking_failures.append(step["id"])

    if blocking_failures:
        say_result(f"RESULT FAIL: {', '.join(blocking_failures)}")
        return 1
    say_result("RESULT PASS")
    return 0

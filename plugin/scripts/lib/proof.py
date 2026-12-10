"""Proof scripts: run a scenario, then publish and clean up (proof subcommand)."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .checks import substitute
from .output import die, one_line, say_result, tail
from .repo import contained, harness_home, repo_root, soft_config, workspace_of
from .specs import find_spec, spec_slug
from .trust_store import require_trusted


PROOF_KEEP = {"all", "failed", "none"}


PROOF_TARGETS = {"tracker", "command"}


INLINE_SUFFIXES = {".txt", ".log", ".json", ".http", ".md", ".har", ".yaml", ".yml"}


def proof_settings(root: Path, override: str | None) -> dict:
    proof = soft_config(root, override).get("proof", {})
    if not proof.get("enabled"):
        die("proof is off: set [proof] enabled = true and run = \"<script> {scenario} {out}\" in the config")
    if not proof.get("run"):
        die("[proof] run is empty: the project's script that starts the app and writes proof to {out}")
    if proof.get("keep", "failed") not in PROOF_KEEP:
        die(f"[proof] keep must be one of {sorted(PROOF_KEEP)}")
    unknown = set(proof.get("publish", [])) - PROOF_TARGETS
    if unknown:
        die(f"[proof] publish: unknown target(s) {sorted(unknown)}; use {sorted(PROOF_TARGETS)}")
    if "command" in proof.get("publish", []) and not proof.get("publish_command"):
        die("[proof] publish has \"command\" but publish_command is empty")
    return proof


def run_shell(command: str, env: dict[str, str], cwd: Path, timeout: int) -> tuple[str, int]:
    try:
        result = subprocess.run(["sh", "-c", command], env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return result.stdout + result.stderr, result.returncode
    except subprocess.TimeoutExpired as error:
        partial = b"".join(x if isinstance(x, bytes) else (x or "").encode() for x in (error.stdout, error.stderr))
        return partial.decode(errors="replace") + "\nTIMEOUT", -1


def bind(template: str, values: dict[str, str]) -> tuple[str, dict[str, str]]:
    """The shell text and environment of a proof command. Values never enter the text: {name} becomes
    "$HARNESS_NAME" and the value is passed in the environment."""
    command = substitute(template, {key: f'"$HARNESS_{key.upper()}"' for key in values})
    return command, {**os.environ, **{f"HARNESS_{key.upper()}": value for key, value in values.items()}}


def proof_folder(root: Path, spec: Path) -> Path:
    slug = spec_slug(spec)
    if not re.fullmatch(r"[a-z0-9._-]+", slug) or slug in (".", ".."):
        die(f"spec name {one_line(spec.name)!r}: the proof folder needs a name of a-z, 0-9, '.', '_', '-', not '.' or '..'")
    home = harness_home(root)
    return contained(home, home / "proof" / slug)


def manifest(folder: Path) -> list[tuple[str, int, str]]:
    return [(str(f.relative_to(folder)), f.stat().st_size, hashlib.sha256(f.read_bytes()).hexdigest()[:16])
            for f in sorted(folder.rglob("*")) if f.is_file()]


def print_manifest(rows: list[tuple[str, int, str]]) -> None:
    for name, size, digest in rows:
        print(f"  {name} {size} B sha256:{digest}")


def cmd_proof_run(args: argparse.Namespace) -> int:
    root = repo_root()
    proof = proof_settings(root, args.config)
    spec = find_spec(root, args.spec)
    if not re.fullmatch(r"[a-z0-9._-]+", args.scenario) or args.scenario in (".", ".."):
        die("scenario names use a-z, 0-9, '.', '_', '-', and are not '.' or '..'")
    require_trusted(root, [("proof.run", proof["run"])], args.config)
    out = contained(harness_home(root), proof_folder(root, spec) / args.scenario)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    workspace = (workspace_of(root) or (root, None))[0]
    command, env = bind(proof["run"], {"scenario": args.scenario, "out": str(out), "workspace": str(workspace)})
    started = time.monotonic()
    output, code = run_shell(command, env, root, proof.get("timeout", 300))
    (out / "run.log").write_text(f"$ {command}\n{output}")
    rows = manifest(out)
    total_mb = sum(size for _, size, _ in rows) / 1_048_576
    limit = proof.get("max_mb", 20)
    ok = code == 0 and total_mb <= limit
    print(f"PROOF {args.scenario} {'PASS' if ok else 'FAIL'} ({time.monotonic() - started:.1f}s, exit {code}, "
          f"{total_mb:.1f} MB)")
    print(f"DIR {out}")
    print_manifest(rows)
    inline = [name for name, size, _ in rows if Path(name).suffix in INLINE_SUFFIXES and size <= 4096]
    if inline:
        print("INLINE " + ", ".join(inline) + " (small text: quote it in the report)")
    if total_mb > limit:
        say_result(f"FAIL proof is {total_mb:.1f} MB, over proof.max_mb = {limit}")
    if code != 0:
        print("  | " + tail(output, 15).replace("\n", "\n  | "))
    ignored = subprocess.run(["git", "check-ignore", "-q", str(out / "run.log")], cwd=out, capture_output=True)
    if ignored.returncode == 1:
        print("WARN this proof folder is not ignored by git: add `.harness/**/proof/` to .gitignore")
    return 0 if ok else 1


def cmd_proof_finish(args: argparse.Namespace) -> int:
    root = repo_root()
    proof = proof_settings(root, args.config)
    spec = find_spec(root, args.spec)
    folder = proof_folder(root, spec)
    if not folder.exists():
        print("PROOF none")
        return 0
    if "command" in proof.get("publish", []):
        require_trusted(root, [("proof.publish", proof["publish_command"])], args.config)
    print(f"MANIFEST {folder}")
    print_manifest(manifest(folder))
    targets = proof.get("publish", [])
    published = True
    if "tracker" in targets:
        if not args.tracker:
            say_result("NEXT fire tracker event `proof` with the manifest above, then rerun with --tracker ok|failed")
            return 2
        print(f"PUBLISH tracker {args.tracker.upper()}")
        published &= args.tracker == "ok"
    if "command" in targets:
        command, env = bind(proof["publish_command"], {"dir": str(folder), "spec": str(spec)})
        output, code = run_shell(command, env, root, proof.get("timeout", 300))
        print(f"PUBLISH command {'OK' if code == 0 else 'FAILED'} (exit {code})")
        if code != 0:
            print("  | " + tail(output, 10).replace("\n", "\n  | "))
        published &= code == 0
    keep = proof.get("keep", "failed")
    remove = keep == "none" or (keep == "failed" and args.verdict == "PASS")
    if remove and not published:
        print(f"KEPT {folder} (publishing failed; the local copy is the only one)")
    elif remove:
        shutil.rmtree(folder)
        print(f"DELETED {folder} (keep = {keep}, verdict {args.verdict})")
    else:
        print(f"KEPT {folder} (keep = {keep}, verdict {args.verdict})")
    return 0

"""The verify STATE fingerprint (code, config, spec criteria, plugin) and per-spec timing."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .output import die
from .repo import contained, git, harness_dir, harness_home, workspace_of
from .specs import find_spec


def timing_path(root: Path) -> Path:
    home = harness_home(root)
    return contained(home, home / "timing.json")


def load_timing(root: Path) -> dict:
    """Open verify start times, {spec slug: {"started": epoch seconds}}, in .harness/timing.json."""
    path = timing_path(root)
    if not path.exists():
        return {}
    try:
        timing = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        timing = None
    if not (isinstance(timing, dict) and all(isinstance(v, dict) and type(v.get("started")) is int for v in timing.values())):
        die(f"{path} is corrupt: fix or delete it")
    return timing


def save_timing(root: Path, timing: dict) -> None:
    path = timing_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(timing, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def code_state(root: Path) -> str:
    """Fingerprint of the code under test: HEAD, uncommitted diff, untracked files; harness files left out."""
    digest = hashlib.sha256()
    digest.update(git("rev-parse", "HEAD", cwd=root, ok_codes=(0, 128)).encode())
    digest.update(git("diff", "HEAD", "--binary", "--", ".", ":(exclude).harness", cwd=root, ok_codes=(0, 128)).encode())
    for f in sorted(git("ls-files", "--others", "--exclude-standard", cwd=root).split("\n")):
        path = root / f
        if f and path.is_file() and not f.startswith(".harness/"):
            digest.update(f.encode() + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def spec_criteria(spec: Path) -> str:
    """The spec's acceptance-criteria section with checkbox state removed, so ticking boxes keeps it equal."""
    lines, inside = [], False
    for line in spec.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line.strip().lower() == "## acceptance criteria"
            continue
        if inside:
            lines.append(re.sub(r"^(\s*)- \[[ xX]\] ", r"\1- ", line).rstrip())
    return "\n".join(lines).strip()


def plugin_digest() -> bytes:
    """Hash of every file in the plugin this script runs from (path and bytes), so a plugin change makes a verdict stale.
    Skips bytecode and dot-entries other than .claude-plugin (Claude Code writes .orphaned_at and .in_use/ into installed plugins)."""
    plugin = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for path in sorted(plugin.rglob("*")):
        parts = path.relative_to(plugin).parts
        if any(part.startswith(".") and part != ".claude-plugin" for part in parts):
            continue
        if path.is_file() and "__pycache__" not in parts and path.suffix != ".pyc":
            digest.update("/".join(parts).encode() + b"\0" + path.read_bytes())
    return digest.digest()


def verify_state(root: Path, config_override: str | None, spec: str | None, scope_label: str,
                 chosen: set[str], only: set[str] | None) -> str:
    """What a verify verdict depends on: the code, the diff's base, the harness config, the spec's criteria, the chosen steps, the plugin."""
    digest = hashlib.sha256((code_state(root) + scope_label).encode())
    if chosen or only is not None:
        digest.update(f"with={sorted(chosen)} only={sorted(only) if only is not None else None}".encode())
    digest.update(plugin_digest())
    config_path = Path(config_override) if config_override else harness_dir(root) / "config.toml"
    digest.update(config_path.read_bytes())
    membership = workspace_of(root)
    if membership:
        digest.update((membership[0] / ".harness" / "workspace.toml").read_bytes())
    if spec:
        digest.update(spec_criteria(find_spec(root, spec)).encode())
    return digest.hexdigest()[:12]

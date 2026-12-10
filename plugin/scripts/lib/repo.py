"""Git helpers, repository and workspace discovery, and harness config loading and validation."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import tomllib
from pathlib import Path

from .output import die, one_line


STEP_KINDS = {"command", "review", "agent"}


STAGES = {"build", "verify", "audit"}


DEFAULT_STAGES = ["verify", "audit"]


STEP_ID = re.compile(r"[A-Za-z0-9._-]+")


def git(*args: str, cwd: Path, ok_codes: tuple[int, ...] = (0,)) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode not in ok_codes:
        die(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


REPO_ARG: str | None = None  # set from --repo: a workspace repo name or a path


def repo_root() -> Path:
    start = Path.cwd()
    if REPO_ARG:
        workspace = find_workspace(start)
        named = workspace_repos(workspace).get(REPO_ARG) if workspace else None
        start = named or Path(REPO_ARG).resolve()
        if not start.is_dir():
            die(f"--repo {REPO_ARG}: not a workspace repo name or a folder")
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=start, capture_output=True, text=True
    )
    if result.returncode != 0:
        die(f"not inside a git repository: {start}")
    return Path(result.stdout.strip())


def matches(path: str, patterns: list[str]) -> bool:
    """Glob match where '*' crosses '/', and '**/x' also matches 'x' at the root."""
    name = path.rsplit("/", 1)[-1]
    for pattern in patterns:
        if fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(name, pattern):
            return True
        if pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:]):
            return True
    return False


def tracked_files(root: Path) -> list[str]:
    return [f for f in git("ls-files", "-z", cwd=root).split("\0") if f]


def main_checkout(root: Path) -> Path:
    """The main working tree of root's repository (root itself unless root is a git worktree)."""
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root).strip()
    return Path(common).parent


def find_workspace(start: Path) -> Path | None:
    """Nearest folder at or above start that holds .harness/workspace.toml."""
    for folder in (start, *start.parents):
        if (folder / ".harness" / "workspace.toml").is_file():
            return folder
    return None


def read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        die(f"{path}: invalid TOML: {error}")


def workspace_repos(workspace: Path) -> dict[str, Path]:
    """Repo name (folder name) to path, for every git repo matching workspace.repos globs."""
    repos: dict[str, Path] = {}
    for pattern in read_toml(workspace / ".harness" / "workspace.toml").get("workspace", {}).get("repos", []):
        for folder in sorted(workspace.glob(pattern)):
            if (folder / ".git").exists():
                if folder.name in repos and repos[folder.name] != folder:
                    die(f"two workspace repos are named '{folder.name}': {repos[folder.name]} and {folder}")
                repos[folder.name] = folder
    return repos


def workspace_of(root: Path) -> tuple[Path, str | None] | None:
    """(workspace, repo name) when root belongs to a workspace; the name is None for the workspace repo itself.

    A worktree of a service repo usually lives outside the workspace, so its main checkout is tried too.
    """
    for checkout in dict.fromkeys((root, main_checkout(root))):
        workspace = find_workspace(checkout)
        if not workspace:
            continue
        if checkout == workspace:
            return workspace, None
        for name, path in workspace_repos(workspace).items():
            if path.resolve() == checkout.resolve():
                return workspace, name
    return None


def harness_dir(root: Path) -> Path:
    """Where root's config, logs, specs, and reports live.

    In a workspace: <workspace>/.harness/repos/<name>/ for a member repo, <workspace>/.harness for the
    workspace repo. Otherwise <checkout>/.harness, or the main checkout's when a git worktree has none
    (.harness/ is untracked, so a new worktree never gets its own copy).
    """
    membership = workspace_of(root)
    if membership:
        workspace, name = membership
        return workspace / ".harness" / ("repos/" + name if name else "")
    local = root / ".harness"
    if local.exists():
        return local
    main = main_checkout(root) / ".harness"
    return main if main.exists() else local


def harness_home(root: Path) -> Path:
    """Where specs and reports live: the workspace's .harness in workspace mode, else the repo's."""
    membership = workspace_of(root)
    return membership[0] / ".harness" if membership else harness_dir(root)


def merge_tables(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_tables(merged[key], value)
        else:
            merged[key] = value
    return merged


def workspace_base(root: Path) -> dict:
    """The workspace's tables that every repo inherits: everything except [workspace] and its own steps."""
    membership = workspace_of(root)
    if not membership:
        return {}
    shared = read_toml(membership[0] / ".harness" / "workspace.toml")
    return {key: value for key, value in shared.items() if key not in ("workspace", "step")}


def load_config(root: Path, override: str | None) -> dict:
    path = Path(override) if override else harness_dir(root) / "config.toml"
    if not path.exists():
        die(f"no config at {path}. Run /trust-harness:init first.")
    config = merge_tables(workspace_base(root), read_toml(path))
    validate_steps(config.get("step", []))
    validate_invariants(config)
    return config


def validate_steps(steps: list[dict]) -> None:
    required = {"command": "run", "agent": "agent"}
    seen: set[str] = set()
    for step in steps:
        step_id = step.get("id")
        if not step_id:
            die("every [[step]] needs an id")
        if not isinstance(step_id, str) or not STEP_ID.fullmatch(step_id):
            die(f"step id {one_line(str(step_id))!r}: use only a-z, A-Z, 0-9, '.', '_', '-'")
        if step_id in seen:
            die(f"duplicate step id '{step_id}'")
        seen.add(step_id)
        kind = step.get("kind")
        if kind not in STEP_KINDS:
            die(f"step '{step_id}': kind must be one of {sorted(STEP_KINDS)}")
        if kind in required and not step.get(required[kind]):
            die(f"step '{step_id}': kind '{kind}' needs '{required[kind]}'")
        if kind == "review" and not (step.get("skill") or step.get("guide")):
            die(f"step '{step_id}': kind 'review' needs 'skill' or 'guide'")
        unknown = set(step.get("on", DEFAULT_STAGES)) - STAGES
        if unknown:
            die(f"step '{step_id}': unknown stage(s) {sorted(unknown)}")
        if not isinstance(step.get("optional", False), bool):
            die(f"step '{step_id}': optional must be true or false")


def validate_invariants(config: dict) -> None:
    kinds = {step["id"]: step["kind"] for step in config.get("step", [])}
    seen: set[str] = set()
    for invariant in config.get("invariant", []):
        inv_id = invariant.get("id")
        if not inv_id or not invariant.get("statement"):
            die("every [[invariant]] needs an id and a statement")
        if not isinstance(inv_id, str) or not STEP_ID.fullmatch(inv_id):
            die(f"invariant id {one_line(str(inv_id))!r}: use only a-z, A-Z, 0-9, '.', '_', '-'")
        if inv_id in seen:
            die(f"duplicate invariant id '{inv_id}'")
        seen.add(inv_id)
        check = invariant.get("check")
        if check and kinds.get(check) != "command":
            die(f"invariant '{inv_id}': check '{check}' is not the id of a command step")


def invariants_for(config: dict, files: list[str] | None) -> list[dict]:
    """Invariants whose paths touch the scope (all of them for the whole repository)."""
    return [i for i in config.get("invariant", [])
            if files is None or any(matches(f, i.get("paths", ["**"])) for f in files)]


def ignored_paths(config: dict) -> list[str]:
    return [".harness/**", *config.get("project", {}).get("ignore", [])]


def workspace_steps(workspace: Path) -> list[dict]:
    """Every step of every workspace repo's own config."""
    configs = [workspace / ".harness" / "repos" / name / "config.toml" for name in workspace_repos(workspace)]
    return [step for path in configs if path.exists() for step in read_toml(path).get("step", [])]


def contained(home: Path, target: Path) -> Path:
    """target, required to lie inside home, with no symlink on the way and home itself no symlink."""
    if Path(os.path.abspath(home)).is_symlink():
        die(f"{home} is a symlink; refusing to use a harness folder that leaves the repo")
    base = home.resolve()
    lexical = Path(os.path.abspath(target))
    rel = next((lexical.relative_to(b) for b in (Path(os.path.abspath(home)), base) if lexical.is_relative_to(b)), None)
    if rel is None:
        die(f"{target} is outside {home}")
    path = base
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            die(f"{path} is a symlink; refusing to use a path inside {home} that leaves it")
    return path


def soft_config(root: Path, override: str | None = None) -> dict:
    """The config in use: the --config file, the repo's, or only the workspace's shared tables when it has none (the workspace root)."""
    return load_config(root, override) if override or (harness_dir(root) / "config.toml").exists() else workspace_base(root)

#!/usr/bin/env python3
"""trust-harness CLI: the deterministic half of verification.

Anything an exit code or a regex can decide is decided here, so agents spend
tokens only on judgment. Output is compact plain text meant to be read by an
agent and a human alike.

Subcommands:
  scope      changed files and the steps that apply to them
  checks     run command steps, print a pass/fail summary with failure tails
  git        repository hygiene: commit messages, branches, junk, size, secrets
  naming     file and folder names against the project's naming convention
  inventory  size and churn map of the repository, used to split audits
  where      the .harness/ folder in use (the main checkout's, inside a git worktree)
  workspace  the repos of a multi-repo workspace, with branch, changes, and config
  spec-check a spec's structure: frontmatter, sections, task and AC format
  report-path the next free report path, so a report never overwrites another
  verdict    a verify report's PASS, FAIL or INCOMPLETE from its ACs, checks, skips, and findings
  context    agent-facing text (CLAUDE.md, rules, skills, docs) by when it loads, with token estimates
  proof      run the project's proof script for a scenario (run), then publish and clean up (finish)
  stats      loop health from verify reports: first-pass rate, fix rounds, recurring findings
  findings   ledger of confirmed findings across runs: record a report, set a status, show convergence
  features   every feature of the feature map with its spec and newest verdict: PASS, FAIL, STALE, NONE, ...

Workspace mode: a folder whose .harness/workspace.toml lists several git repos
(see references/config.md). --repo picks the repo to act on; each repo's config
lives in <workspace>/.harness/repos/<name>/config.toml and inherits the
workspace's base tables.

Needs Python 3.11+ (tomllib) and git. No third-party packages.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import time
import tomllib
import unicodedata
from collections import Counter
from pathlib import Path

STEP_KINDS = {"command", "review", "agent"}
STAGES = {"build", "verify", "audit"}
DEFAULT_STAGES = ["verify", "audit"]
MAX_LISTED = 40
STEP_ID = re.compile(r"[A-Za-z0-9._-]+")

NAMING_STYLES = {
    "kebab-case": r"[a-z0-9]+(-[a-z0-9]+)*",
    "snake_case": r"[a-z0-9]+(_[a-z0-9]+)*",
    "camelCase": r"[a-z][a-zA-Z0-9]*",
    "PascalCase": r"[A-Z][a-zA-Z0-9]*",
}

# Conventional root files that are upper-case by tradition in every stack.
CONVENTIONAL_NAMES = {
    "README", "LICENSE", "CHANGELOG", "CONTRIBUTING", "SECURITY", "CODEOWNERS",
    "CLAUDE", "AGENTS", "Dockerfile", "Makefile", "Procfile", "Gemfile",
    "Rakefile", "Vagrantfile", "Jenkinsfile", "Brewfile", "NOTICE", "AUTHORS",
}

# Strong, low-false-positive secret shapes. Only file:line is printed, never the match.
SECRET_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"AKIA[0-9A-Z]{16}",
    r"gh[pousr]_[A-Za-z0-9]{36}",
    r"sk-[A-Za-z0-9_-]{32,}",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"AIza[0-9A-Za-z_-]{35}",
]

# Placeholder subjects and autosquash markers; "test(scope): ..." is a real type, not WIP.
WIP_SUBJECT = re.compile(r"(?i)^(fixup|squash|amend)!|\bwip\b|^(tmp|temp|asdf|test|update|changes|misc|stuff)\s*$")
MERGE_SUBJECT = re.compile(r"^Merge (?:remote-tracking )?branch '([^']+)'")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


# ---------------------------------------------------------------- helpers

# Output lines that start like this are the trust protocol or a gate result: only say_reserved (trust protocol, NEXT) and say_result (harness's own result lines) may print one.
# Any line that merely looks like one (indented, "NEXT:", "- RESULT", any case) or tells the reader to run something is neutralized too.
RUN_YOURSELF = re.compile(r"run yourself", re.I)
LOOKALIKE = re.compile(r"^[\W\d_]*(untrusted|next|trusted|trust|result|pass|fail|verified|verdict|state|skipped|reason|evidence"
                       r"|converged|not converged|spec|commit footer)\b|" + RUN_YOURSELF.pattern, re.I)
INVISIBLE = ("Mn", "Me", "Cf")
FINDING_ID = re.compile(r"F-\d+")


def escape_controls(text: str, keep_newline: bool = False) -> str:
    """text with every control, line-breaking or invisible character (categories Mn, Me, Cf) escaped (a newline stays when keep_newline)."""
    return "".join(c if (c.isprintable() and unicodedata.category(c) not in INVISIBLE) or (keep_newline and c == "\n")
                   else c.encode("unicode_escape").decode() for c in text)


class LineGuard:
    """Stands in for stdout or stderr: escapes control characters, and prefixes with '> ' every line that
    starts like a trust line, so no text a repo supplies can forge one. Lines are held until complete."""

    def __init__(self, stream):
        self.stream = stream
        self.held = ""

    def write(self, text: str) -> int:
        *lines, self.held = (self.held + escape_controls(text, keep_newline=True)).split("\n")
        for line in lines:
            self.stream.write(self.safe(line) + "\n")
        return len(text)

    @staticmethod
    def safe(line: str) -> str:
        return "> " + line if LOOKALIKE.search(line) else line

    def say(self, line: str) -> None:
        self.finish()
        self.stream.write(escape_controls(line) + "\n")

    def finish(self) -> None:
        if self.held:
            self.stream.write(self.safe(self.held) + "\n")
            self.held = ""

    def flush(self) -> None:
        self.stream.flush()

    def __getattr__(self, name: str):
        return getattr(self.stream, name)


@contextlib.contextmanager
def guarded_output():
    real = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = LineGuard(real[0]), LineGuard(real[1])
    try:
        yield
    finally:
        sys.stdout.finish()
        sys.stderr.finish()
        sys.stdout, sys.stderr = real


def say_reserved(line: str) -> None:
    """Print a reserved line (trust protocol or a NEXT instruction from the trust code or harness): the one way past the guard."""
    sys.stdout.say(line)


def say_result(line: str) -> None:
    """Print a result line of harness.py itself past the guard, unless it tells the reader to run something: it may carry repo text, so it stays guarded."""
    if RUN_YOURSELF.search(line):
        print(line)
    else:
        sys.stdout.say(line)


def die(message: str) -> None:
    print(f"ERROR: {escape_controls(message)}", file=sys.stderr)
    sys.exit(2)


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


def print_list(items: list[str], indent: str = "  ") -> None:
    for item in items[:MAX_LISTED]:
        print(f"{indent}{one_line(item)}")
    if len(items) > MAX_LISTED:
        print(f"{indent}... +{len(items) - MAX_LISTED} more")


def tracked_files(root: Path) -> list[str]:
    return [f for f in git("ls-files", "-z", cwd=root).split("\0") if f]


# ---------------------------------------------------------------- config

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


# ---------------------------------------------------------------- scope

def resolve_base(root: Path, config: dict, base: str | None) -> str | None:
    """Merge-base of HEAD and the base branch, or None when it can't be found."""
    ref = base or config.get("project", {}).get("base_branch", "main")
    merge_base = subprocess.run(
        ["git", "merge-base", ref, "HEAD"], cwd=root, capture_output=True, text=True
    )
    return merge_base.stdout.strip() if merge_base.returncode == 0 else None


def changed_files(root: Path, config: dict, base_commit: str | None) -> list[str]:
    """Committed-since-base, staged, unstaged and untracked files that still exist."""
    files: set[str] = set()
    if base_commit:
        files.update(git("diff", "--name-only", base_commit, cwd=root).split("\n"))
    else:
        files.update(git("diff", "--name-only", "HEAD", cwd=root, ok_codes=(0, 128)).split("\n"))
    files.update(git("ls-files", "--others", "--exclude-standard", cwd=root).split("\n"))
    skip = ignored_paths(config)
    return sorted(f for f in files if f and (root / f).exists() and not matches(f, skip))


def step_files(step: dict, files: list[str] | None) -> list[str] | None:
    """Files a step applies to; None means 'whole repository'."""
    if files is None:
        return None
    return [f for f in files if matches(f, step.get("paths", ["**"]))]


def workspace_steps(workspace: Path) -> list[dict]:
    """Every step of every workspace repo's own config."""
    configs = [workspace / ".harness" / "repos" / name / "config.toml" for name in workspace_repos(workspace)]
    return [step for path in configs if path.exists() for step in read_toml(path).get("step", [])]


def known_step_ids(config: dict, ids: list[str], source: str, root: Path) -> set[str]:
    """`ids` as a set, dying on any that is not a step id of the config.

    In a workspace repo an id only another repo of the workspace has is ignored here, since each repo runs
    the ids its config has.
    """
    known = {step["id"] for step in config.get("step", [])}
    membership = workspace_of(root) if any(i not in known for i in ids) else None
    if membership and membership[1]:
        known |= {step["id"] for step in workspace_steps(membership[0])}
    unknown = [i for i in ids if i not in known]
    if unknown:
        die(f"{source}: unknown step id(s) {', '.join(unknown)}; the config's steps are {', '.join(sorted(known))}")
    return set(ids)


def split_ids(value: str | None) -> list[str]:
    return [i.strip() for i in (value or "").split(",") if i.strip()]


def chosen_steps(config: dict, args: argparse.Namespace, root: Path) -> set[str]:
    """Step ids the spec's `steps:` and --with choose; optional steps run only when chosen.

    A spec may name steps only another repo has, so its ids this config lacks are ignored (spec-check
    validates them); an unknown --with id dies.
    """
    known = {step["id"] for step in config.get("step", [])}
    spec_ids = spec_list(find_spec(root, args.spec), "steps") if args.spec else None
    return {i for i in spec_ids or [] if i in known} | known_step_ids(config, split_ids(args.with_), "--with", root)


def only_steps(config: dict, args: argparse.Namespace, root: Path) -> set[str] | None:
    """Step ids named by --only, or None when every selected step runs."""
    return known_step_ids(config, split_ids(args.only), "--only", root) if args.only else None


def applicable_steps(config: dict, files: list[str] | None, stage: str, chosen: set[str],
                     only: set[str] | None) -> tuple[list[tuple[dict, list[str] | None]], list[tuple[dict, str]]]:
    """The steps to run for the stage and files, and the matching steps dropped with the reason."""
    selected, skipped = [], []
    for step in config.get("step", []):
        if stage not in step.get("on", DEFAULT_STAGES):
            continue
        scoped = step_files(step, files)
        if scoped is not None and not scoped:
            continue
        if only is not None:
            kind = "optional" if step.get("optional") else "blocking" if step.get("blocking", True) else "advisory"
            reason = None if step["id"] in only else f"--only, {kind}"
        else:
            reason = "optional, not chosen" if step.get("optional") and step["id"] not in chosen else None
        if reason:
            skipped.append((step, reason))
        else:
            selected.append((step, scoped))
    return selected, skipped


def resolve_review_source(root: Path, step: dict) -> str:
    """Absolute path of a review step's guide or skill, so reviewers never have to search."""
    if step.get("guide"):
        guide = root / step["guide"]
        return str(guide) if guide.is_file() else f"MISSING guide {step['guide']}"
    name = step["skill"]
    for folder in (root / ".claude/skills", root / ".agents/skills", Path.home() / ".claude/skills"):
        candidate = folder / name / "SKILL.md"
        if candidate.is_file():
            return str(candidate.resolve())
    return f"skill '{name}' not found on disk; load it with the Skill tool"


def spec_list(spec: Path, key: str) -> list[str] | None:
    """An inline frontmatter list, `key: [a, b]`; None when the key is absent."""
    found = re.search(rf"^{key}:[ \t]*(.*)$", frontmatter(spec.read_text(encoding="utf-8")), re.M)
    if not found:
        return None
    return [v.strip().strip("'\"") for v in found.group(1).strip().strip("[]").split(",") if v.strip().strip("'\"")]


def feature_globs(root: Path, args: argparse.Namespace) -> list[str] | None:
    """The `paths:` of a feature spec (one that verifies existing code), when --spec names one."""
    spec = getattr(args, "spec", None)
    return spec_list(find_spec(root, spec), "paths") if spec else None


def scope_for(args: argparse.Namespace, root: Path, config: dict) -> tuple[list[str] | None, str]:
    if args.all:
        return None, "whole repository"
    globs = feature_globs(root, args)
    if globs:
        skip = ignored_paths(config)
        files = sorted(f for f in tracked_files(root) if matches(f, globs) and not matches(f, skip))
        return files, f"feature files in {', '.join(globs)}"
    base_commit = resolve_base(root, config, args.base)
    label = f"changes since {base_commit[:10]}" if base_commit else "uncommitted changes (base not found)"
    return changed_files(root, config, base_commit), label


def new_markdown(root: Path, config: dict, args: argparse.Namespace, files: list[str]) -> list[str]:
    """Markdown files this change adds that the spec doesn't name: the mechanical half of rubric D2."""
    base_commit = resolve_base(root, config, args.base)
    added = set(git("ls-files", "--others", "--exclude-standard", cwd=root).split("\n"))
    if base_commit:
        added.update(git("diff", "--name-only", "--diff-filter=A", base_commit, cwd=root).split("\n"))
    docs = [f for f in files if f in added and f.lower().endswith((".md", ".mdx"))]
    if args.spec:
        text = find_spec(root, args.spec).read_text(encoding="utf-8")
        docs = [f for f in docs if f not in text and Path(f).name not in text]
    return docs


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


def cmd_scope(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    files, label = scope_for(args, root, config)
    print(f"SCOPE {one_line(label)}")
    chosen, only = chosen_steps(config, args, root), only_steps(config, args, root)
    state = verify_state(root, args.config, args.spec, label, chosen, only)
    say_result(f"STATE {state}")
    if args.spec:
        slug = spec_slug(find_spec(root, args.spec))
        report = verified_report(root, find_spec(root, args.spec), state)
        if report:
            say_result(f"VERIFIED {one_line(str(report))} (its last verdict is PASS at this same state; --force reruns)")
        elif files:
            timing = load_timing(root)
            if slug not in timing:
                save_timing(root, {**timing, slug: {"started": int(time.time())}})
    feature = feature_globs(root, args)
    if files is not None:
        print(f"{'FILES' if feature else 'CHANGED'} {len(files)} files")
        print_list(files)
        if not files:
            if feature:
                print("WARN the spec's paths match no tracked file: fix `paths:`")
            return 0
        new_docs = [] if feature else new_markdown(root, config, args, files)
        if new_docs:
            print(f"NEW MARKDOWN {len(new_docs)} file(s){' not named in the spec' if args.spec else ''} (rubric D2: keep only if asked for)")
            print_list(new_docs)
    print(f"STEPS for stage '{args.on}'")
    selected, skipped = applicable_steps(config, files, args.on, chosen, only)
    for step, scoped in selected:
        if step["kind"] == "review":
            target = resolve_review_source(root, step)
        else:
            target = step.get("run") or step.get("agent")
        blocking = "blocking" if step.get("blocking", True) else "advisory"
        print(f"  [{step['kind']}] {step['id']} ({blocking}): {one_line(target)}")
        if scoped is not None and step["kind"] != "command":
            print_list(scoped, indent="      ")
    for step, reason in skipped:
        say_result(f"  SKIPPED {step['id']} ({one_line(reason)})")
    invariants = invariants_for(config, files)
    if invariants:
        steps = {step["id"]: step for step in config.get("step", [])}
        unchecked = [i for i in invariants if not i.get("check")]
        print(f"INVARIANTS {len(invariants)} ({len(invariants) - len(unchecked)} enforced by a step, {len(unchecked)} review-only)")
        for invariant in invariants:
            check = invariant.get("check")
            how = f"step {check}" + ("" if steps[check].get("blocking", True) else " (advisory)") if check else "review-only"
            print(f"  {one_line(invariant['id'])} {how}: {one_line(invariant['statement'])}")
        if unchecked:
            print(f"WARN {len(unchecked)} invariant(s) without a deterministic check: "
                  "reviewers judge them each time; give each a command step (lint rule, architecture test) when one can decide it")
    return 0


# ---------------------------------------------------------------- checks

def tail(text: str, lines: int) -> str:
    clean = ANSI.sub("", text).rstrip().splitlines()
    return "\n".join(clean[-lines:])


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


def harness_home(root: Path) -> Path:
    """Where specs and reports live: the workspace's .harness in workspace mode, else the repo's."""
    membership = workspace_of(root)
    return membership[0] / ".harness" if membership else harness_dir(root)


def find_spec(root: Path, spec: str) -> Path:
    path = lookup_spec(root, spec)
    if not path:
        die(f"spec not found: {spec}")
    return path


def lookup_spec(root: Path, spec: str) -> Path | None:
    candidates = [Path(spec), Path.cwd() / spec, root / spec,
                  harness_dir(root) / "specs" / Path(spec).name, harness_home(root) / "specs" / Path(spec).name]
    path = next((c for c in candidates if c.is_file()), None)
    if path:
        return path
    # Not a path: a slug (`thing` for 2026-01-01-thing.md) or a tracker card id (`tracker_ref: CLO-7`).
    specs = sorted({p for d in (harness_dir(root), harness_home(root)) for p in (d / "specs").glob("*.md")})
    ref = re.compile(rf"^tracker_ref:\s*['\"]?{re.escape(spec)}['\"]?\s*$", re.M | re.I)
    matches = [p for p in specs if spec_slug(p) == spec] or [
        p for p in specs if ref.search(frontmatter(p.read_text(encoding="utf-8")))]
    if len(matches) > 1:
        die(f"{spec} matches several specs: " + ", ".join(p.name for p in matches))
    return matches[0] if matches else None


def spec_slug(spec: Path) -> str:
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", spec.stem)


REPORT_VERDICT = re.compile(r"^Verdict[^*\n]*\*\*(PASS|FAIL|INCOMPLETE)\*\*", re.M)
WALL_TIME = re.compile(r"^Wall time: (\d+) min", re.M)
REPORT_STATE = re.compile(r"State: `([^`]+)`")


def spec_reports(root: Path, spec: Path) -> list[Path]:
    """The spec's verify reports, oldest first. Anchored on the name, so slug `lifecycle` never picks up
    `server-lifecycle`'s reports."""
    name = re.compile(rf"^\d{{4}}-\d{{2}}-\d{{2}}-{re.escape(spec_slug(spec))}-verify(-\d+)?$")
    return sorted((r for r in (harness_home(root) / "reports").glob("*-verify*.md") if name.match(r.stem)),
                  key=lambda r: r.stat().st_mtime)


def verified_report(root: Path, spec: Path, state: str) -> Path | None:
    """The spec's newest verify report, when its last verdict is PASS at this exact state."""
    reports = spec_reports(root, spec)
    if not reports:
        return None
    text = reports[-1].read_text(encoding="utf-8")
    verdicts, states = REPORT_VERDICT.findall(text), REPORT_STATE.findall(text)
    if not verdicts or verdicts[-1] != "PASS" or not states:
        return None
    recorded = states[-1]
    membership = workspace_of(root)
    if membership and membership[1] and "=" in recorded:  # workspace report: "repo=state, repo=state"
        recorded = dict(pair.strip().split("=", 1) for pair in recorded.split(",")).get(membership[1], "")
    return reports[-1] if recorded == state else None


def plugin_digest() -> bytes:
    """Hash of every file in the plugin this script runs from (path and bytes), so a plugin change makes a verdict stale.
    Skips bytecode and dot-entries other than .claude-plugin (Claude Code writes .orphaned_at and .in_use/ into installed plugins)."""
    plugin = Path(__file__).resolve().parents[1]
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


def substitute(template: str, ready: dict[str, str]) -> str:
    """One pass over the template, so replacement text is never scanned for placeholders again."""
    return re.sub(r"\{(\w+)\}", lambda m: ready.get(m[1], m[0]), template)


def render_step(step: dict, scoped: list[str] | None) -> tuple[str, list[str]]:
    """The shell text of a step and its arguments. Files never enter the text: {files} becomes "$@",
    and the files (or '.' for all) are passed as separate arguments. {workspace} becomes "$HARNESS_WORKSPACE"."""
    command = step["run"]
    text = substitute(command, {"files": '"$@"', "workspace": '"$HARNESS_WORKSPACE"'})
    return text, (["."] if scoped is None else scoped) if "{files}" in command else []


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


# ---------------------------------------------------------------- git hygiene

FOOTER_LINE = re.compile(r"^([A-Za-z][\w-]*(?: [A-Za-z][\w-]*)?)(?:: | #)\S")
SUBJECT_SCOPE = re.compile(r"^\w+\(([^)]*)\)!?:")


def message_footer(message: str) -> list[str]:
    """Footer lines (`Token: value`) of a commit message: its last paragraph, when that starts with one."""
    paragraphs = [p for p in re.split(r"\n\s*\n", message.strip()) if p.strip()]
    if len(paragraphs) < 2 or not FOOTER_LINE.match(paragraphs[-1]):
        return []
    return [line for line in paragraphs[-1].splitlines() if FOOTER_LINE.match(line)]


def commit_log(root: Path, rev_range: list[str]) -> list[dict]:
    raw = git("log", "--format=%x1e%h%x1f%P%x1f%s%x1f%B%x1d", "--name-only", *rev_range, cwd=root)
    commits = []
    for record in raw.split("\x1e")[1:]:
        header, _, files = record.partition("\x1d")
        short_hash, parents, subject, message = header.split("\x1f", 3)
        commits.append({
            "hash": short_hash,
            "merge": len(parents.split()) > 1,
            "subject": subject,
            "joined": "\n" in message.strip().split("\n\n", 1)[0],
            "footer": message_footer(message),
            "files": len([line for line in files.splitlines() if line.strip()]),
        })
    return commits


def soft_config(root: Path, override: str | None = None) -> dict:
    """The config in use: the --config file, the repo's, or only the workspace's shared tables when it has none (the workspace root)."""
    return load_config(root, override) if override or (harness_dir(root) / "config.toml").exists() else workspace_base(root)


# ---------------------------------------------------------------- trust

TRUST_SCRIPT = Path(__file__).resolve().with_name("trust.py")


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


def one_line(text: str) -> str:
    """text with control characters escaped, so a command can never fake an output line."""
    return escape_controls(text)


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


def spec_field(spec: Path, key: str) -> str:
    found = re.search(rf"^{key}:[ \t]*['\"]?([^'\"\n]*?)['\"]?[ \t]*$", frontmatter(spec.read_text(encoding="utf-8")), re.M)
    value = found.group(1).strip() if found else ""
    return "" if value.startswith("<") else value


def commit_ref(conventions: dict, spec: Path) -> str:
    """The footer line every commit of this spec carries (conventions.commit_ref with the card id), or ''."""
    template, ref = conventions.get("commit_ref", ""), spec_field(spec, "tracker_ref")
    return template.replace("{tracker_ref}", ref) if template and ref else ""


def report(title: str, problems: list[str]) -> int:
    print(f"{'OK  ' if not problems else 'WARN'} {one_line(title)}: {len(problems)}")
    print_list(problems, indent="     ")
    return len(problems)


def cmd_git(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    conventions = config.get("conventions", {})
    rules = config.get("git", {})

    # --history audits the whole repository; otherwise judge only the change (verify).
    if args.history:
        rev_range, label = [f"-{args.history}", "HEAD"], f"last {args.history} commits"
        files = tracked_files(root)
    else:
        base_commit = resolve_base(root, config, args.base)
        rev_range = [f"{base_commit}..HEAD"] if base_commit else ["-20", "HEAD"]
        label = f"commits since {base_commit[:10]}" if base_commit else "last 20 commits (base not found)"
        tracked = set(tracked_files(root))
        files = [f for f in changed_files(root, config, base_commit) if f in tracked]
    commits = commit_log(root, rev_range)
    print(f"GIT {one_line(label)}: {len(commits)} commit(s)")
    problems = 0

    pattern = conventions.get("commit_pattern")
    if pattern:
        regex = re.compile(pattern)
        bad = [f"{c['hash']} {c['subject']}" for c in commits
               if not c["merge"] and not c["subject"].startswith("Revert ") and not regex.search(c["subject"])]
        problems += report("commit subjects not matching conventions.commit_pattern", bad)

    authored = [c for c in commits if not c["merge"] and not c["subject"].startswith("Revert ")]
    joined = [f"{c['hash']} {c['subject']}" for c in authored if c["joined"]]
    problems += report("commit subjects not followed by a blank line", joined)

    scopes = conventions.get("commit_scopes", [])
    if scopes:
        found = [(c, SUBJECT_SCOPE.match(c["subject"])) for c in authored]
        bad = [f"{c['hash']} ({m.group(1)}) {c['subject']}" for c, m in found if m and m.group(1) not in scopes]
        problems += report("commit scopes not in conventions.commit_scopes", bad)

    allowed = conventions.get("commit_footers")
    if allowed is not None:
        bad = [f"{c['hash']} {line}" for c in authored for line in c["footer"]
               if FOOTER_LINE.match(line).group(1) not in allowed]
        problems += report("commit footers not in conventions.commit_footers", bad)

    expected = commit_ref(conventions, find_spec(root, args.spec)) if args.spec else ""
    if expected:
        missing = [f"{c['hash']} {c['subject']}" for c in authored if expected not in c["footer"]]
        problems += report(f"commits without the footer '{expected}'", missing)

    wip = [f"{c['hash']} {c['subject']}" for c in commits if WIP_SUBJECT.search(c["subject"])]
    problems += report("WIP/fixup/temporary commits", wip)

    limit = rules.get("max_commit_files", 40)
    big = [f"{c['hash']} {c['files']} files: {c['subject']}" for c in commits
           if not c["merge"] and c["files"] > limit]
    problems += report(f"commits touching more than {limit} files", big)

    branch_pattern = conventions.get("branch_pattern")
    if branch_pattern:
        regex = re.compile(branch_pattern)
        merged = []
        for c in commits:
            found = MERGE_SUBJECT.match(c["subject"]) if c["merge"] else None
            if found and not regex.search(found.group(1)):
                merged.append(f"{c['hash']} merged branch '{found.group(1)}'")
        current = git("branch", "--show-current", cwd=root).strip()
        if current and not regex.search(current):
            merged.insert(0, f"current branch '{current}'")
        problems += report("branch names not matching conventions.branch_pattern", merged)

    allow = rules.get("allow_patterns", [])
    junk_patterns = rules.get("junk_patterns", [])
    junk = [f for f in files if matches(f, junk_patterns) and not matches(f, allow)]
    problems += report("tracked files matching git.junk_patterns", junk)

    max_kb = rules.get("max_file_kb", 500)
    large = []
    for f in files:
        path = root / f
        if path.is_file() and not matches(f, allow):
            size_kb = path.stat().st_size // 1024
            if size_kb > max_kb:
                large.append(f"{f} ({size_kb} KB)")
    problems += report(f"tracked files larger than {max_kb} KB", large)

    grep_args = ["grep", "-nIE", "-e", "|".join(f"({p})" for p in SECRET_PATTERNS)]
    hits = git(*grep_args, "--", *files, cwd=root, ok_codes=(0, 1)).splitlines() if files else []
    secret_ignore = rules.get("secret_ignore", [])
    secrets = [":".join(line.split(":", 2)[:2]) for line in hits
               if not matches(line.split(":", 1)[0], secret_ignore)]
    problems += report("possible secrets in tracked files (file:line, value hidden)", secrets)

    if args.history:  # in verify the uncommitted changes are the work under review
        dirty = [line for line in git("status", "--porcelain", cwd=root).splitlines()
                 if not matches(line[3:], [".harness/**"])]
        problems += report("uncommitted or untracked changes in the working tree", dirty)

    say_result(f"RESULT {'WARN' if problems else 'PASS'}: {problems} hygiene issue(s)")
    return 0


# ---------------------------------------------------------------- naming

def name_style(path: str, naming: dict) -> str | None:
    for rule in naming.get("rules", []):
        if matches(path, [rule["glob"]]):
            return rule["style"]
    return naming.get("files")


def stem(name: str) -> str:
    return name.split(".", 1)[0]


def cmd_naming(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    naming = config.get("naming", {})
    default_style = naming.get("files")
    if not default_style and not naming.get("rules"):
        print("NAMING not configured ([naming] in config.toml); skipped")
        return 0
    unknown = {default_style, *(r["style"] for r in naming.get("rules", []))} - {None, *NAMING_STYLES}
    if unknown:
        die(f"unknown naming style(s) {sorted(unknown)}; use one of {sorted(NAMING_STYLES)}")

    files, label = scope_for(args, root, config)
    candidates = tracked_files(root) if files is None else files
    skip = [*ignored_paths(config), *naming.get("ignore", [])]
    candidates = [f for f in candidates if not matches(f, skip)]

    bad_files: list[str] = []
    bad_dirs: set[str] = set()
    for path in candidates:
        name = path.rsplit("/", 1)[-1]
        base = stem(name)
        style = name_style(path, naming)
        if style and base and not name.startswith(".") and base not in CONVENTIONAL_NAMES:
            if not re.fullmatch(NAMING_STYLES[style], base):
                bad_files.append(f"{path} (expected {style})")
        if naming.get("check_dirs") and default_style:
            parts = path.split("/")[:-1]
            for depth, part in enumerate(parts):
                if not part.startswith(".") and not re.fullmatch(NAMING_STYLES[default_style], part):
                    bad_dirs.add("/".join(parts[: depth + 1]) + "/")

    print(f"NAMING {one_line(label)}: {len(candidates)} file(s) checked")
    problems = report("file names breaking the convention", bad_files)
    problems += report("folder names breaking the convention", sorted(bad_dirs))
    say_result(f"RESULT {'WARN' if problems else 'PASS'}: {problems} naming issue(s)")
    return 0


# ---------------------------------------------------------------- inventory

def count_lines(path: Path) -> int:
    try:
        with path.open("rb") as handle:
            head = handle.read(8192)
            if b"\0" in head:
                return -1  # binary
            return head.count(b"\n") + sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 16), b""))
    except OSError:
        return -1


def cmd_inventory(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    skip = ignored_paths(config)
    files = [f for f in tracked_files(root) if not matches(f, skip)]
    if args.path:
        prefix = args.path.rstrip("/") + "/"
        files = [f for f in files if f.startswith(prefix)]

    lines = {f: count_lines(root / f) for f in files}
    text_files = {f: n for f, n in lines.items() if n >= 0}
    group_depth = args.depth

    def group(path: str) -> str:
        parts = path.split("/")
        return "/".join(parts[:group_depth]) if len(parts) > group_depth else "(root files)"

    by_group: dict[str, list[int]] = {}
    for f, n in text_files.items():
        totals = by_group.setdefault(group(f), [0, 0])
        totals[0] += 1
        totals[1] += n

    print(f"INVENTORY {len(files)} tracked files ({len(text_files)} text, "
          f"{sum(text_files.values())} lines), ignored: {one_line(', '.join(skip))}")
    print(f"BY FOLDER (depth {group_depth}): files / lines")
    for name, (count, total) in sorted(by_group.items(), key=lambda item: -item[1][1])[:30]:
        print(f"  {one_line(name)}: {count} / {total}")

    extensions = Counter(Path(f).suffix or "(none)" for f in text_files)
    print("BY EXTENSION: " + ", ".join(f"{one_line(ext)} {n}" for ext, n in extensions.most_common(12)))

    print("LONGEST FILES (lines)")
    for f, n in sorted(text_files.items(), key=lambda item: -item[1])[:15]:
        print(f"  {n} {one_line(f)}")

    churn = Counter(
        f for f in git("log", f"--since={args.since}", "--format=", "--name-only", cwd=root).splitlines()
        if f and f in lines
    )
    print(f"HOTSPOTS (commits touching file since {args.since})")
    for f, n in churn.most_common(15):
        print(f"  {n} {one_line(f)}")
    return 0


def cmd_where(args: argparse.Namespace) -> int:
    print(harness_dir(repo_root()))
    return 0


SPEC_STATUSES = {"draft", "approved", "in-progress", "verified", "failed", "derived"}
AC_METHOD = re.compile(r"^\s+- method: *(\S+)", re.M)
AC_METHODS = {"test", "command", "review", "manual", "proof"}
AC_SOURCES = {"agent", "user", "default", "doc"}
AC_CASES = {"positive", "negative", "edge"}


def spec_problems(path: Path, workspace: Path | None) -> list[str]:
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    fields = dict(re.findall(r"^([a-z_]+):[ \t]*(.*)$", front.group(1), re.M)) if front else {}
    if not front:
        problems.append("no frontmatter (--- block at the top)")
    # A feature spec verifies code that already exists: no base, approach, or tasks, but the paths it covers.
    feature = bool(fields.get("feature", "").strip())
    for key in ("title", "status", "created", "feature" if feature else "base"):
        if front and not fields.get(key, "").strip():
            problems.append(f"frontmatter: '{key}' is missing or empty")
    if feature and not re.match(r"\[.*\S.*\]$", fields.get("paths", "").strip()):
        problems.append("frontmatter: a feature spec needs 'paths' as one inline list: paths: [src/a/**, src/b/**]")
    if fields.get("status") and fields["status"].strip() not in SPEC_STATUSES:
        problems.append(f"frontmatter: status '{fields['status'].strip()}' is not one of {sorted(SPEC_STATUSES)}")

    sections = {h.strip().lower() for h in re.findall(r"^## (.+)$", text, re.M)}
    for name in ("goal", "acceptance criteria") if feature else ("goal", "approach", "tasks", "acceptance criteria"):
        if name not in sections:
            problems.append(f"section '## {name.capitalize()}' is missing")
    if not feature and not re.search(r"^Docs: \S", text, re.M):
        problems.append("no 'Docs:' line (doc sections to fix in place, or 'none')")

    tasks = re.findall(r"^- \[[ xX]\] T(\d+)(?: \[([^\]]+)\])?:", text, re.M)
    if not tasks and not feature:
        problems.append("no tasks ('- [ ] T1: ...')")
    repos = re.findall(r"[\w.-]+", fields.get("repos", ""))
    if repos:
        known = set(workspace_repos(workspace)) if workspace else set()
        problems += [f"repos: '{r}' is not a workspace repo" for r in repos if workspace and r not in known]
        problems += [f"task T{n} has no [repo] tag" for n, tag in tasks if not tag]
        problems += [f"task T{n}: [{tag}] is not in repos" for n, tag in tasks if tag and tag not in (*repos, "workspace")]

    blocks = ac_blocks(text)
    if not blocks:
        problems.append("no acceptance criteria ('- [ ] AC-1: ...')")
    seen: set[str] = set()
    cases: set[str] = set()
    for block in blocks:
        ac = block.split(":", 1)[0]
        if ac in seen:
            problems.append(f"{ac} appears twice")
        seen.add(ac)
        method = AC_METHOD.search(block)
        if not method or method.group(1) not in AC_METHODS:
            problems.append(f"{ac}: method must be one of {sorted(AC_METHODS)}")
        if not re.search(r"^\s+- how: *\S", block, re.M):
            problems.append(f"{ac}: 'how' is missing")
        elif method and method.group(1) == "proof" and not re.search(r"^\s+- how: *scenario [a-z0-9._-]+:", block, re.M):
            problems.append(f"{ac}: a proof AC's how starts with 'scenario <name>:'")
        source = re.search(r"^\s+- source: *(\S+)", block, re.M)
        if not source or source.group(1) not in AC_SOURCES:
            problems.append(f"{ac}: source must be one of {sorted(AC_SOURCES)}")
        case = re.search(r"^\s+- case: *(\S+)", block, re.M)
        if case:
            cases.add(case.group(1))
        if (not case or case.group(1) not in AC_CASES) and not (source and source.group(1) == "default"):
            problems.append(f"{ac}: case must be one of {sorted(AC_CASES)}")
    if blocks and "positive" not in cases:
        problems.append("no AC with case: positive (what the user sets out to do, working)")
    if blocks and "negative" not in cases and not re.search(r"^Negative cases: none — \S", text, re.M):
        problems.append("no AC with case: negative: add what must fail safely (invalid input, not permitted, "
                        "wrong state, a dependency down), or write 'Negative cases: none — <why>'")
    return problems


def ac_blocks(text: str) -> list[str]:
    """The spec's AC entries, each starting at its id (`AC-1: ...`) and running to the next AC."""
    return re.split(r"^- \[[ xX]\] (?=AC-\d+:)", text.split("## Acceptance criteria", 1)[-1], flags=re.M)[1:]


def optional_step_ids(root: Path, config: dict) -> set[str] | None:
    """Ids of the optional steps a spec's `steps:` may name; None when there is no config to check against.

    In a workspace that is the union over the repos' configs.
    """
    membership = workspace_of(root)
    if membership:
        steps = workspace_steps(membership[0])
    elif (harness_dir(root) / "config.toml").exists():
        steps = config.get("step", [])
    else:
        return None
    return {step["id"] for step in steps if step.get("optional")}


def cmd_spec_check(args: argparse.Namespace) -> int:
    root = repo_root()
    path = find_spec(root, args.spec)
    membership = workspace_of(root)
    problems = spec_problems(path, membership[0] if membership else find_workspace(Path.cwd()))
    say_result(f"SPEC {one_line(str(path))}")
    config = soft_config(root)
    if "- method: proof" in path.read_text(encoding="utf-8") and not config.get("proof", {}).get("enabled"):
        problems.append("an AC uses method proof, but [proof] is off in the config")
    footer = commit_ref(config.get("conventions", {}), path)
    if footer:
        say_result(f"COMMIT FOOTER {one_line(footer)}")
    optional = optional_step_ids(root, config)
    if optional is not None:
        problems += [f"steps: '{i}' is not the id of an optional step in the config"
                     for i in spec_list(path, "steps") or [] if i not in optional]
    report("problems", problems)
    say_result(f"RESULT {'FAIL' if problems else 'PASS'}")
    return 1 if problems else 0


def cmd_report_path(args: argparse.Namespace) -> int:
    root = repo_root()
    if args.kind == "verify":
        slug = spec_slug(find_spec(root, args.spec)) if args.spec else (
            args.label or git("branch", "--show-current", cwd=root).strip() or "head")
        stem = f"{time.strftime('%Y-%m-%d')}-{slug}-verify"
    else:
        stem = f"{time.strftime('%Y-%m-%d')}-audit" + (f"-{args.label}" if args.label else "")
    stem = re.sub(r"[^a-z0-9._-]+", "-", stem.lower()).strip("-")
    folder = harness_home(root) / "reports"
    path, n = folder / f"{stem}.md", 2
    while path.exists():
        path, n = folder / f"{stem}-{n}.md", n + 1
    print(contained(harness_home(root), path))
    return 0


CHECKS_RESULT = re.compile(r"^(?:([\w.-]+) )?checks: RESULT (PASS|FAIL)", re.M)
CHECKS_INLINE = re.compile(r"checks: RESULT (?:PASS|FAIL)")
ONLY_BLOCKING = re.compile(r"(\S+) \(--only, blocking\)")
RESOLVED_STATUSES = {"fixed", "accepted", "false-positive"}


def evidence_line(acs: list[tuple[str, str]], spec_text: str) -> str:
    """Counts of the report's PASS ACs by the kind of evidence their spec method gives."""
    methods = {b.split(":", 1)[0]: m.group(1) for b in ac_blocks(spec_text)
               if (m := AC_METHOD.search(b))}
    kinds = [methods.get(ac, "unknown") for ac, verdict in acs if verdict == "PASS"]
    executed = sum(k in ("test", "command", "proof") for k in kinds)
    line = f"{executed} executed (test/command/proof), {kinds.count('review')} judged (review), {kinds.count('manual')} manual"
    return line + (f", {kinds.count('unknown')} unknown" if "unknown" in kinds else "")


def live_finding(findings: dict, merged: dict, tag: str) -> dict:
    """The live finding a merged id points to, following chains; a loop or a missing target dies."""
    seen = [tag]
    while True:
        target = merged[seen[-1]]["into"]
        if target in findings:
            return findings[target]
        if target in seen or target not in merged:
            die(f"merged finding {tag} points to {target}, which is "
                + ("part of an alias loop" if target in seen else "not in the ledger") + f" (chain: {' -> '.join([*seen, target])})")
        seen.append(target)


def cmd_verdict(args: argparse.Namespace) -> int:
    root = repo_root()
    report = contained(harness_home(root), Path(args.report))
    if not report.is_file():
        die(f"report not found: {args.report}")
    text = report.read_bytes().decode("utf-8")
    header = REPORT_VERDICT.search(text)
    if not header:
        die(f"{report.name}: no 'Verdict: **PASS|FAIL|INCOMPLETE**' line")
    config = soft_config(root, args.config) if workspace_of(root) else load_config(root, args.config)
    fail_on = config.get("verify", {}).get("fail_on", "major")
    if fail_on not in SEVERITIES:
        die(f"verify.fail_on must be one of {SEVERITIES}, got '{fail_on}'")
    ledger = load_ledger(root)
    findings, merged = ledger["findings"], ledger.get("merged", {})
    failing, incomplete = [], []
    sections = report_sections(text)
    # Gate results are per key (the repo prefix, "" without one): Gates sets them, then each fix round, oldest
    # to newest, overrides only the keys it has lines for. A gate line must stand on its own line: one
    # written mid-sentence fails closed instead of being skipped.
    gates = sections.get("gates", "")
    if not CHECKS_RESULT.search(gates):
        incomplete.append("## Gates has no 'checks: RESULT <PASS|FAIL>' line on its own line")
    fix_rounds = [body for title, body in sections.items() if title.startswith("fix round")]
    results = {}
    for body in [gates, *fix_rounds]:
        lines = CHECKS_RESULT.findall(body)
        if len(CHECKS_INLINE.findall(body)) > len(lines):
            incomplete.append(f"{'## Gates' if body is gates else 'a fix round'} has 'checks: RESULT' inside a sentence: "
                              "the line must stand on its own")
        section = {}
        for key, result in lines:
            section[key] = "FAIL" if "FAIL" in (result, section.get(key)) else "PASS"
        results.update(section)
    failing += [f"{key} checks: RESULT FAIL".strip() for key, result in results.items() if result == "FAIL"]
    acs = AC_ROW.findall(text)
    failing += [f"{ac} is FAIL" for ac, verdict in acs if verdict == "FAIL"]
    for line in sections.get("findings (confirmed)", "").splitlines():
        found = FINDING_LINE.match(line.strip())
        if not found:
            continue
        severity = found.group(1)
        if severity not in SEVERITIES:
            die(f"{report.name}: unknown severity '{severity}' in: {line.strip()}")
        ref = FINDING_TAG.search(line.strip())
        entry = findings.get(ref.group(1), {}) if ref else {}
        own = entry
        if ref and ref.group(1) in merged:
            # A merged finding's line is matched on its own rule and path; its status is the live finding's.
            own = merged[ref.group(1)]
            entry = live_finding(findings, merged, ref.group(1))
        if (entry.get("status") in RESOLVED_STATUSES and own["rule"] == found.group(2)
                and own["path"] == cited_file(root, found.group(3))[0]):
            continue
        if SEVERITIES.index(severity) <= SEVERITIES.index(fail_on):
            failing.append(f"[{severity}] {found.group(2)} {found.group(3)}:{found.group(4)} is at or above fail_on {fail_on}"
                           + (f" ({ref.group(1)})" if ref else ""))
    incomplete += [f"{ac} is UNVERIFIED" for ac, verdict in acs if verdict == "UNVERIFIED"]
    incomplete += [f"{step} was skipped by --only (blocking)" for step in ONLY_BLOCKING.findall(gates)]
    verdict = "FAIL" if failing else "INCOMPLETE" if incomplete else "PASS"
    spec = re.search(r"^Spec: `([^`]+)`", text, re.M)
    spec_path = lookup_spec(root, spec.group(1)) if spec else None
    timing = load_timing(root) if spec_path else {}
    say_result(f"VERDICT {verdict}")
    for reason in failing or incomplete:
        say_result(f"REASON {reason}")
    old = header.group(1)
    start, end = header.span(1)
    new_text = text[:start] + verdict + text[end:]
    # Evidence sits directly below the Verdict line, in the file's line ending; an existing one is replaced,
    # or removed when the report has no spec. A named spec that cannot be found leaves the line alone.
    evidence = None
    if spec_path:
        evidence = evidence_line(acs, spec_path.read_text(encoding="utf-8"))
        say_result(f"EVIDENCE {evidence}")
    elif spec:
        print(f"WARN spec not found: {spec.group(1)}; no Evidence line")
    # Wall time follows Evidence: minutes from the spec's open start to now. Without a start, a line a
    # PASS report already has stays (a forced rerun after the start closed).
    wall = None
    if spec_path:
        slug = spec_slug(spec_path)
        started = timing.get(slug, {}).get("started")
        if started is None:
            print(f"WARN no start time for {spec_path.name}")
        else:
            wall = f"Wall time: {max(1, round((time.time() - started) / 60))} min"
            if verdict == "PASS":
                del timing[slug]
                save_timing(root, timing)
    if spec_path or not spec:
        new_text = re.sub(r"(^Verdict[^\n]*?)(\r?\n)(?:Evidence: [^\n]*\n)?(Wall time: [^\n]*\n)?",
                          lambda m: f"{m[1]}{m[2]}" + (f"Evidence: {evidence}{m[2]}" if evidence else "")
                          + (f"{wall}{m[2]}" if wall else m[3] or "" if old == "PASS" else ""),
                          new_text, count=1, flags=re.M)
    if new_text != text:
        report.write_bytes(new_text.encode("utf-8"))
    if old != verdict:
        print(f"CHANGED {old} -> {verdict}")
    return 0 if verdict == "PASS" else 1


# ---------------------------------------------------------------- proof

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


# ---------------------------------------------------------------- stats

FINDING_RULE = re.compile(r"^- \[(\w+)\] ([\w-]+/[\w-]+) ")
RULE_TO_ADD = re.compile(r"^- (.+?): ")


def report_sections(text: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip().lower(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def cmd_stats(args: argparse.Namespace) -> int:
    root = repo_root()
    folder = harness_home(root) / "reports"
    runs: dict[str, list[dict]] = {}
    for path in sorted(folder.glob("*-verify*.md")):
        text = path.read_text(encoding="utf-8")
        verdict = REPORT_VERDICT.search(text)
        if not verdict:
            continue
        spec = re.search(r"^Spec: `([^`]+)`", text, re.M)
        key = Path(spec.group(1)).stem if spec else re.sub(r"-verify(-\d+)?$", "", path.stem)
        sections = report_sections(text)
        runs.setdefault(key, []).append({
            "report": path.name,
            "pass": verdict.group(1) == "PASS",
            "fix_rounds": len(re.findall(r"^## Fix round", text, re.M)),
            "wall": int(m.group(1)) if (m := WALL_TIME.search(text)) else None,
            "rules": {m.group(2) for line in sections.get("findings (confirmed)", "").splitlines()
                      if (m := FINDING_RULE.match(line.strip()))},
            "lint": {m.group(1) for line in sections.get("rules to add", "").splitlines()
                     if (m := RULE_TO_ADD.match(line.strip()))},
        })
    specs = list(runs.items())[-args.last:]
    if not specs:
        print("STATS no verify reports yet")
        return 0
    first_pass = sum(1 for _, reports in specs if reports[0]["pass"] and reports[0]["fix_rounds"] == 0)
    # A new verify after a non-PASS one is a fix round; a forced rerun after a PASS is not.
    rounds = [sum(not prev["pass"] for prev in reports[:-1]) + sum(r["fix_rounds"] for r in reports)
              for _, reports in specs]
    print(f"STATS {len(specs)} spec(s), {sum(len(r) for _, r in specs)} verify report(s)")
    print(f"FIRST-PASS {first_pass}/{len(specs)} ({100 * first_pass // len(specs)}%): PASS on the first verify, no fix round")
    print(f"FIX ROUNDS per spec: avg {sum(rounds) / len(rounds):.1f}, max {max(rounds)}")
    walls = [w for _, reports in specs if (w := next((r["wall"] for r in reversed(reports)
                                                      if r["pass"] and r["wall"] is not None), None)) is not None]
    if walls:
        print(f"WALL TIME to verified: median {statistics.median(walls):g} min over {len(walls)} spec(s)")
    for title, field in (("findings", "rules"), ("proposed lint rules", "lint")):
        seen: dict[str, list[str]] = {}
        for key, reports in specs:
            for item in set().union(*(r[field] for r in reports)):
                seen.setdefault(item, []).append(key)
        recurring = sorted(((k, v) for k, v in seen.items() if len(v) >= 2), key=lambda kv: -len(kv[1]))
        print(f"{'WARN' if recurring else 'OK  '} recurring {title} (in 2+ specs): {len(recurring)}")
        for item, keys in recurring[:MAX_LISTED]:
            print(f"     {item}: {len(keys)} specs ({', '.join(keys[-3:])})")
    return 0


# ---------------------------------------------------------------- features

# A feature map lists the product's features as users see them, in two levels: an area, and indented
# under it the actions a user takes there, each verified on its own:
#   - catalog: Catalog | docs: kb/admin/catalog.md
#     - catalog-item: Create and edit an item | docs: kb/admin/catalog.md#item | paths: src/catalog/item/**
# An area without actions is verified as one feature. `features` joins the map with the feature specs and
# their newest verify reports, so a campaign shows what is verified, failing, stale (its code changed
# since the PASS), or not started, and an area is only as good as its worst action.
FEATURE_LINE = re.compile(r"^- `?([a-z0-9][a-z0-9-]*)`?: (.+)$")
REPORT_HEAD = re.compile(r"Head: `([0-9a-f]{4,40})`")
AC_ROW = re.compile(r"^\| *(AC-\d+) *\| *(PASS|FAIL|UNVERIFIED)", re.M)
FEATURE_ORDER = ["FAIL", "STALE", "INCOMPLETE", "SPEC", "DERIVED", "NONE", "PASS"]


def feature_map(root: Path, config: dict) -> tuple[Path | None, list[dict]]:
    rel = config.get("project", {}).get("features")
    if not rel:
        return None, []
    path = next((p for p in (root / rel, harness_home(root).parent / rel) if p.is_file()), None)
    if not path:
        die(f"project.features: {rel} not found")
    entries, area = [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        found = FEATURE_LINE.match(line.strip())
        if not found:
            continue
        nested = line[:len(line) - len(line.lstrip())] != ""
        if nested and not area:
            die(f"{path.name}: action '{found.group(1)}' is indented but has no area line above it")
        title, *fields = (part.strip() for part in found.group(2).split(" | "))
        entry = {"slug": found.group(1), "title": title, "area": area if nested else None}
        if not nested:
            area = found.group(1)
        for field in fields:
            key, _, value = field.partition(":")
            entry[key.strip()] = [v.strip() for v in value.split(",") if v.strip()]
        entries.append(entry)
    return path, entries


def feature_status(root: Path, spec: Path, globs: list[str]) -> tuple[str, str]:
    status, detail = feature_verdict(root, spec, globs)
    card = spec_field(spec, "tracker_ref")
    return status, detail + (f" [card {card}]" if card else "")


def feature_verdict(root: Path, spec: Path, globs: list[str]) -> tuple[str, str]:
    if spec_field(spec, "status") == "derived":
        return "DERIVED", f"{spec.name}: ACs derived by an audit, not confirmed"
    reports = spec_reports(root, spec)
    if not reports:
        return "SPEC", f"{spec.name}: not verified yet"
    text = reports[-1].read_text(encoding="utf-8")
    verdicts, heads = REPORT_VERDICT.findall(text), REPORT_HEAD.findall(text)
    acs = Counter(verdict for _, verdict in AC_ROW.findall(text))
    detail = f"{reports[-1].name} (AC {acs['PASS']}/{acs['FAIL']}/{acs['UNVERIFIED']} pass/fail/unverified)"
    verdict = verdicts[-1] if verdicts else "INCOMPLETE"
    if verdict == "PASS" and heads and globs:
        changed = subprocess.run(["git", "rev-list", "--count", f"{heads[-1]}..HEAD", "--", *globs],
                                 cwd=root, capture_output=True, text=True)
        if changed.returncode != 0:
            return "STALE", f"{detail}; its Head {heads[-1]} is not in this history"
        if int(changed.stdout.strip() or 0):
            return "STALE", f"{detail}; {changed.stdout.strip()} commit(s) touched its paths since"
    return verdict, detail


def cmd_features(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    map_path, entries = feature_map(root, config)
    specs = sorted({p for d in (harness_dir(root), harness_home(root)) for p in (d / "specs").glob("*.md")})
    feature_specs = [s for s in specs if spec_field(s, "feature") or spec_field(s, "source_doc")]

    def best(candidates: list[Path]) -> Path:
        """A feature's confirmed spec wins over an audit's derived one; then the newest."""
        return max(candidates, key=lambda s: (spec_field(s, "status") != "derived", s.stat().st_mtime))

    areas_with_actions = {e["area"] for e in entries if e["area"]}
    rows: dict[str, tuple[str, str, str]] = {}  # slug -> (status, title, detail)
    used: set[Path] = set()
    for entry in entries:
        docs = entry.get("docs", [])
        matched = [s for s in feature_specs
                   if spec_field(s, "feature") == entry["slug"] or spec_field(s, "source_doc") in docs]
        used.update(matched)
        if entry["slug"] in areas_with_actions:  # an area's verdict comes from its actions
            entry["candidates"] = [s.name for s in matched]
            continue
        if not matched:
            rows[entry["slug"]] = ("NONE", entry["title"], "no feature spec")
            continue
        spec = best(matched)
        status, detail = feature_status(root, spec, spec_list(spec, "paths") or entry.get("paths", []))
        rows[entry["slug"]] = (status, entry["title"], detail)
    extras: dict[str, list[Path]] = {}
    for spec in feature_specs:
        if spec not in used:
            extras.setdefault(spec_field(spec, "feature") or spec_field(spec, "source_doc"), []).append(spec)
    extra_rows = []
    for group in extras.values():
        spec = best(group)
        status, detail = feature_status(root, spec, spec_list(spec, "paths") or [])
        extra_rows.append((status, spec_field(spec, "feature") or spec_slug(spec), spec_field(spec, "title"),
                           detail + ("; not in the feature map" if entries else "")))
    if not rows and not extra_rows:
        print("FEATURES none: set project.features to a feature map, or verify one with /trust-harness:verify --feature")
        return 0

    rank = FEATURE_ORDER.index
    counts = Counter([r[0] for r in rows.values()] + [r[0] for r in extra_rows])
    source = f" in {map_path.relative_to(root) if map_path.is_relative_to(root) else map_path}" if map_path else ""
    print(f"FEATURES {len(rows) + len(extra_rows)} to verify ({len(areas_with_actions)} area(s) split into actions){source}: "
          + ", ".join(f"{counts[s]} {s}" for s in FEATURE_ORDER if counts[s]))
    blocks = []
    for entry in entries:
        if entry["area"]:
            continue
        if entry["slug"] in rows:
            if not args.slug or args.slug == entry["slug"]:
                status, title, detail = rows[entry["slug"]]
                blocks.append((rank(status), [f"  {status:<10} {entry['slug']}: {title} — {detail}"]))
            continue
        actions = [e for e in entries if e["area"] == entry["slug"]]
        if args.slug and args.slug not in (entry["slug"], *(a["slug"] for a in actions)):
            continue
        if args.slug and args.slug != entry["slug"]:
            actions = [a for a in actions if a["slug"] == args.slug]
        statuses = [rows[a["slug"]][0] for a in actions]
        worst = min(statuses, key=rank)
        tally = Counter(statuses)
        candidates = f"; candidate ACs in {', '.join(entry['candidates'])}" if entry.get("candidates") else ""
        lines = [f"  {worst:<10} {entry['slug']}: {entry['title']} — {len(actions)} action(s): "
                 + ", ".join(f"{tally[s]} {s}" for s in FEATURE_ORDER if tally[s]) + candidates]
        for action in sorted(actions, key=lambda a: rank(rows[a["slug"]][0])):
            status, title, detail = rows[action["slug"]]
            lines.append(f"    {status:<10} {action['slug']}: {title} — {detail}")
        blocks.append((rank(worst), lines))
    for status, slug, title, detail in extra_rows:
        if not args.slug or args.slug == slug:
            blocks.append((rank(status), [f"  {status:<10} {slug}: {title} — {detail}"]))
    for _, lines in sorted(blocks, key=lambda b: b[0]):
        for line in lines:
            say_result(line)
    missing = [slug for slug, row in rows.items() if not next((e for e in entries if e["slug"] == slug), {}).get("paths")]
    if missing:
        print(f"WARN {len(missing)} feature(s) without paths in the map: {', '.join(missing[:10])}")
    return 0


# ---------------------------------------------------------------- findings ledger

# A scan samples the code; absence from one run proves nothing. The ledger remembers every confirmed
# finding across runs, so a run's findings split into new, known, and regressed, decided findings
# (accepted, false-positive) stop coming back, and the runs of one scope show whether scanning converges.
FINDING_LINE = re.compile(r"^- \[(\w+)\] ([\w-]+/[\w-]+) (\S+?):(\d+)(?:-\d+)? — (.*?)(?: \[F-\d+ [^\]]*\])?$")
FINDING_TAG = re.compile(r" \[(F-\d+) [^\]]*\]$")
FINDING_STATUSES = {"open", "fixed", "accepted", "false-positive"}
SEVERITIES = ["blocker", "major", "minor", "nit"]
SEVERITY_TAG = re.compile(r"\[(?:" + "|".join(SEVERITIES) + r")\]")


def ledger_path(root: Path) -> Path:
    home = harness_home(root)
    return contained(home, home / "findings.json")


def load_ledger(root: Path) -> dict:
    path = ledger_path(root)
    if not path.exists():
        return {"findings": {}, "runs": []}
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        die(f"{path}: invalid JSON: {error}")
    for key, entry in ledger.get("findings", {}).items():
        if not FINDING_ID.fullmatch(key) or not FINDING_ID.fullmatch(str(entry.get("maybe") or "F-0")):
            die(f"{path}: finding id or maybe value is not F-<n>: {key}")
    for key, alias in ledger.get("merged", {}).items():
        if not isinstance(alias, dict):
            die(f"{path}: merged finding {key} is not an object")
        if not FINDING_ID.fullmatch(key) or not FINDING_ID.fullmatch(str(alias.get("into"))):
            die(f"{path}: merged id or into value is not F-<n>: {key}")
        if key in ledger.get("findings", {}):
            die(f"{path}: {key} is both a finding and a merged id")
        if not all(isinstance(alias.get(field), str) for field in ("rule", "path")):
            die(f"{path}: merged finding {key} needs a string rule and path")
    return ledger


def save_ledger(root: Path, ledger: dict) -> None:
    path = ledger_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def cited_file(root: Path, rel: str) -> tuple[str, Path | None, str]:
    """(path as the ledger keys it, the file, a warning) for a cited path.

    In a workspace a finding cites `<repo>:<path>`; a bare path is accepted when exactly one repo has it.
    """
    membership = workspace_of(root)
    if not membership:
        return rel, root / rel if (root / rel).is_file() else None, ""
    workspace, own = membership
    repos = workspace_repos(workspace)
    name, _, rest = rel.partition(":")
    if rest and name in repos:
        return rel, repos[name] / rest if (repos[name] / rest).is_file() else None, ""
    if own:
        return f"{own}:{rel}", root / rel if (root / rel).is_file() else None, ""
    hits = [(n, p / rel) for n, p in repos.items() if (p / rel).is_file()]
    if len(hits) == 1:
        return f"{hits[0][0]}:{rel}", hits[0][1], ""
    if hits:
        return rel, None, f"{rel} exists in {', '.join(n for n, _ in hits)}: cite it as <repo>:{rel}"
    return rel, (workspace / rel) if (workspace / rel).is_file() else None, ""


def file_line_hashes(path: Path | None) -> list[str]:
    """One hash per line, whitespace removed: a hash survives the line moving, not the line changing."""
    if not path:
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return [hashlib.sha256(t.encode()).hexdigest()[:12] if (t := re.sub(r"\s+", "", l)) else "" for l in lines]


def nearby_hashes(hashes: list[str], line: int, around: int) -> list[str]:
    """The cited line's hash first, then its neighbours: they absorb a reviewer citing a line or two off."""
    order = [line] + [line + d * s for d in range(1, around + 1) for s in (-1, 1)]
    return [hashes[n - 1] for n in order if 0 < n <= len(hashes)]


def scope_state(root: Path) -> str:
    """Code state of the repo, or of every repo in a workspace: overlap between runs means something only
    when both runs saw the same code."""
    membership = workspace_of(root)
    roots = [membership[0], *workspace_repos(membership[0]).values()] if membership else [root]
    return hashlib.sha256("".join(code_state(r) for r in roots).encode()).hexdigest()[:12]


def report_scope(report: Path) -> str:
    """Runs of the same scope share a name: the report name without its date and -<n> suffix."""
    return re.sub(r"-\d+$", "", re.sub(r"^\d{4}-\d{2}-\d{2}-", "", report.stem))


def classify(entry: dict, exact: bool) -> str:
    status = entry["status"]
    if status == "fixed":
        return "regressed" if exact else "possibly regressed"
    if status in ("accepted", "false-positive"):
        return status if exact else f"possibly {status}"
    return "known" if exact else "possibly known"


def cmd_findings_record(args: argparse.Namespace) -> int:
    root = repo_root()
    report = contained(harness_home(root), Path(args.report))
    if not report.is_file():
        die(f"report not found: {args.report}")
    ledger = load_ledger(root)
    earlier = next((run for run in ledger["runs"] if run["report"] == report.name), None)
    recorded = bool(earlier and earlier["found"])
    text = report.read_text(encoding="utf-8")
    match = re.search(r"^## Findings (?:\(confirmed\)|by area)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not match:
        die(f"{report.name}: no '## Findings (confirmed)' or '## Findings by area' section")
    # A line with a severity tag that is not a finding line would record as nothing and lock the report.
    malformed = [line for line in match.group(1).splitlines()
                 if SEVERITY_TAG.search(line) and not FINDING_LINE.match(line.strip())
                 and not line.startswith("Suppressed by the ledger:")]
    for line in malformed:
        print(f"MALFORMED {line.strip()}")
    if malformed:
        die(f"{report.name}: {len(malformed)} finding line(s) not in the format '- [severity] rule path:line — problem'")
    if recorded and not any(FINDING_LINE.match(line.strip()) and not FINDING_TAG.search(line.strip())
                            for line in match.group(1).splitlines()):
        print(f"RECORDED already: {report.name}")
        return 0
    findings = ledger["findings"]
    # Ids are never reused: reports cite them, and a merged finding's id stays retired.
    next_id = max(ledger.get("next_id", 1), max((int(k[2:]) for k in (*findings, *ledger.get("merged", {}))), default=0) + 1)
    today = time.strftime("%Y-%m-%d")
    kept, suppressed, found, tally = [], [], [], Counter()
    for line in match.group(1).splitlines():
        parsed = FINDING_LINE.match(line.strip())
        if recorded and (not parsed or FINDING_TAG.search(line.strip())):
            # Recorded before: only lines a fix round added are new; the rest stay as they are.
            if line.strip() != "None.":
                kept.append(line)
            continue
        if not parsed:
            if not line.startswith("Suppressed by the ledger:") and line.strip() != "None.":
                kept.append(line)
            continue
        severity, rule, rel, number, problem = parsed.groups()
        path, file, warning = cited_file(root, rel)
        if warning:
            print(f"WARN {warning}")
        hashes = file_line_hashes(file)
        nearby = nearby_hashes(hashes, int(number), around=3)
        digest = nearby[0] if nearby else ""
        same_place = [(k, e) for k, e in findings.items()
                      if e["rule"] == rule and e["path"] == path and not e.get("maybe")]
        known = {k: {e["line_hash"], *e.get("aliases", [])} - {""} for k, e in same_place}
        exact = next(((k, e) for k, e in same_place if digest in known[k]), None)
        # Not the same line, but maybe the same finding: cited a few lines off, or its old line was edited
        # away. Only a person or the triage can tell, so it stays apart until `findings resolve`.
        near = next(((k, e) for k, e in same_place if known[k] & set(nearby[1:])), None)
        gone = [(k, e) for k, e in same_place if not known[k] & set(hashes)]
        hit = near or (gone[-1] if gone else None)
        if exact and exact[1]["status"] in ("accepted", "false-positive"):
            key, entry = exact
            entry["last_seen"] = today
            found.append(key)
            suppressed.append(f"{key} {entry['status']} ({entry['reason']})")
            tally["suppressed"] += 1
            print(f"SUPPRESSED {key} {entry['status']}: {one_line(rule)} {one_line(path)} — {one_line(entry['reason'])}")
            continue
        if exact:
            key, entry = exact
            label = classify(entry, True)
            if entry["status"] == "fixed":
                entry["status"], entry["fixed_ref"] = "open", ""
            tally[label] += 1
        else:
            key = f"F-{next_id}"
            next_id += 1
            entry = findings[key] = {"rule": rule, "path": path, "line_hash": digest, "severity": severity,
                                     "title": problem.split(" Fix:", 1)[0][:120], "status": "open",
                                     "reason": "", "fixed_ref": "", "first_seen": today, "report": report.name,
                                     "maybe": hit[0] if hit else ""}
            label = f"new, {classify(hit[1], False)} {hit[0]}" if hit else "new"
            tally["possibly" if hit else "new"] += 1
        entry["last_seen"] = today
        found.append(key)
        kept.append(FINDING_TAG.sub("", line.rstrip()) + f" [{key} {label}]")
        print(f"{label.split(',')[0].upper()} {key} [{severity}] {one_line(rule)} {one_line(path)}" + (f" ({label})" if "," in label else ""))
    if not any(FINDING_LINE.match(line.strip()) for line in kept):
        kept.insert(0, "None.")
    if suppressed:
        kept.append(f"\nSuppressed by the ledger: {', '.join(suppressed)}")
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept).strip())
    report.write_text(text[:match.start(1)] + body + "\n\n" + text[match.end(1):].lstrip("\n"), encoding="utf-8")
    ledger["next_id"] = next_id
    if recorded:
        earlier["found"] += [key for key in dict.fromkeys(found) if key not in earlier["found"]]
    elif earlier:  # recorded as empty, e.g. by a version that dropped lines it could not read: fill that run in
        earlier.update(found=found, model=args.model or "")
    else:
        ledger["runs"].append({"report": report.name, "scope": report_scope(report), "date": today,
                               "model": args.model or "", "state": scope_state(root), "found": found})
    save_ledger(root, ledger)
    print(f"RECORDED {len(found)} finding(s): {tally['new']} new, {tally['possibly']} possibly seen before, "
          f"{tally['known']} known, {tally['regressed']} regressed, {tally['suppressed']} suppressed (they don't count toward the verdict)")
    if tally["possibly"]:
        say_result("NEXT resolve each 'possibly' finding: findings resolve <new id> --same-as <old id>, or --distinct")
    return 0


def cmd_findings_resolve(args: argparse.Namespace) -> int:
    root = repo_root()
    if not FINDING_ID.fullmatch(args.id):
        die(f"{args.id}: not a finding id, F-<n>")
    ledger = load_ledger(root)
    findings = ledger["findings"]
    entry = findings.get(args.id)
    if not entry:
        die(f"unknown finding {args.id}")
    if args.same_as is not None and not FINDING_ID.fullmatch(args.same_as):
        die(f"--same-as {args.same_as}: not a finding id, F-<n>")
    if args.distinct:
        entry["maybe"] = ""
        print(f"DISTINCT {args.id} stays a finding of its own")
    else:
        target = findings.get(args.same_as)
        if not target or args.same_as == args.id:
            die(f"--same-as {args.same_as}: not another finding in the ledger")
        del findings[args.id]
        ledger.setdefault("merged", {})[args.id] = {"into": args.same_as, "rule": entry["rule"], "path": entry["path"]}
        target["last_seen"] = entry["last_seen"]
        target["aliases"] = sorted({*target.get("aliases", []), entry["line_hash"], *entry.get("aliases", [])} - {"", target["line_hash"]})
        for run in ledger["runs"]:
            run["found"] = list(dict.fromkeys(args.same_as if k == args.id else k for k in run["found"]))
        print(f"MERGED {args.id} into {args.same_as} ({target['status']})")
        if target["status"] in ("accepted", "false-positive"):
            say_result(f"NEXT {args.same_as} is {target['status']}: a line merged into it no longer counts, the verdict follows the alias")
        elif target["status"] == "fixed":
            target["status"], target["fixed_ref"] = "open", ""
            print(f"REGRESSED {args.same_as}: it was fixed and is back")
    save_ledger(root, ledger)
    return 0


def cmd_findings_set(args: argparse.Namespace) -> int:
    root = repo_root()
    ledger = load_ledger(root)
    if args.status in ("accepted", "false-positive") and not args.reason:
        die(f"{args.status} needs --reason: the next reader must see why it is not a bug")
    if args.status == "fixed" and not args.ref:
        die("fixed needs --ref: the commit or the regression test that proves the fix")
    for key in args.ids:
        entry = ledger["findings"].get(key)
        if not entry:
            die(f"unknown finding {key}")
        entry["status"] = args.status
        entry["reason"] = args.reason or entry["reason"]
        entry["fixed_ref"] = args.ref or ""
        print(f"SET {key} {args.status}: {one_line(entry['rule'])} {one_line(entry['path'])}")
    save_ledger(root, ledger)
    return 0


def cmd_findings_show(args: argparse.Namespace) -> int:
    root = repo_root()
    ledger = load_ledger(root)
    findings = ledger["findings"]
    by_status = Counter(e["status"] for e in findings.values())
    open_by_severity = Counter(e["severity"] for e in findings.values() if e["status"] == "open")
    print(f"LEDGER {len(findings)} finding(s): " + ", ".join(f"{by_status[s]} {s}" for s in sorted(FINDING_STATUSES)))
    print("OPEN " + ", ".join(f"{open_by_severity[s]} {s}" for s in SEVERITIES if open_by_severity[s]) if by_status["open"] else "OPEN none")
    serious = [(k, e) for k, e in findings.items() if e["status"] == "open" and e["severity"] in ("blocker", "major")]
    for key, entry in sorted(serious, key=lambda kv: SEVERITIES.index(kv[1]["severity"]))[:MAX_LISTED]:
        maybe = f" (possibly {entry['maybe']})" if entry.get("maybe") else ""
        print(f"  {key} [{entry['severity']}] {one_line(entry['rule'])} {one_line(entry['path'])}{maybe} — {one_line(entry['title'])}")
    scopes: dict[str, list[dict]] = {}
    for run in ledger["runs"]:
        scopes.setdefault(run["scope"], []).append(run)

    def first_found(run: dict) -> list[dict]:
        return [findings[k] for k in run["found"] if k in findings and findings[k]["report"] == run["report"]]

    for scope, runs in scopes.items():
        if args.scope and scope != args.scope:
            continue
        last = runs[-5:]
        serious_new = [sum(1 for e in first_found(r) if e["severity"] in ("blocker", "major") and not e.get("maybe"))
                       for r in last]
        pending = sorted({k for r in runs[-2:] for k in r["found"]
                          if k in findings and findings[k].get("maybe") and findings[k]["report"] == r["report"]})
        print(f"SCOPE {one_line(scope)}: {len(runs)} run(s); new blocker+major per run, oldest first: "
              + " ".join(str(n) for n in serious_new))
        if len(runs) < 2:
            say_result("  CONVERGED unknown: needs 2 runs")
            continue
        one, two = set(runs[-2]["found"]), set(runs[-1]["found"])
        both = len(one & two)
        same_code = runs[-2].get("state") and runs[-2]["state"] == runs[-1].get("state")
        if not same_code:
            print("  ESTIMATE none: the code changed between the last two runs, so their overlap says nothing about coverage")
        else:
            print(f"  REDISCOVERY {len(two) - len(first_found(runs[-1]))}/{len(two)} of the last run's findings were seen before")
            if both:
                estimate = round(len(one) * len(two) / both)
                print(f"  ESTIMATE ~{estimate} issue(s) of the kinds these runs find; ~{max(estimate - len(one | two), 0)} not found yet")
            elif one and two:
                print("  ESTIMATE none: the last two runs share no finding, so most issues are still unfound")
        if pending:
            say_result(f"  NOT CONVERGED: resolve the findings that are possibly seen before first ({', '.join(pending)})")
        elif serious_new[-2:] == [0, 0]:
            say_result("  CONVERGED: the last 2 runs found no new blocker or major")
        else:
            say_result("  NOT CONVERGED: fix the open findings by class (rule, test, every copy) before the next run")
    return 0


SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".harness"}
OTHER_TOOL_FILES = ["AGENTS.md", "GEMINI.md", ".cursorrules", ".windsurfrules", ".github/copilot-instructions.md"]


def tokens(n_bytes: int) -> int:
    return (n_bytes + 3) // 4


def walk_files(base: Path, name: str) -> list[Path]:
    found = []
    for path in base.rglob(name):
        if not SKIP_DIRS.intersection(path.relative_to(base).parts[:-1]):
            found.append(path)
    return sorted(found)


def frontmatter(text: str) -> str:
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return match.group(1) if match else ""


def listing_bytes(text: str) -> int:
    """Bytes of the name and description a skill or agent lists at startup (the rest of its frontmatter isn't)."""
    head = frontmatter(text)
    fields = re.findall(r"^(name|description):(.*(?:\n[ \t]+.*)*)", head, re.M)
    return sum(len(value.strip().encode()) for _, value in fields) or len(head.encode())


def imports(path: Path, base: Path) -> list[Path]:
    """Files a CLAUDE.md pulls in with @path lines (one level), which load with it."""
    found = []
    for ref in re.findall(r"(?:^|\s)@([\w./~-]+\.\w+)", path.read_text(encoding="utf-8", errors="replace")):
        target = (Path(ref).expanduser() if ref.startswith("~") else path.parent / ref).resolve()
        if target.is_file() and target != path.resolve():
            found.append(target)
    return found


def context_inventory(base: Path, config: dict | None) -> dict[str, list[tuple[int, str]]]:
    """Agent-facing text under base, grouped by when it enters an agent's context: (bytes, label)."""
    groups: dict[str, list[tuple[int, str]]] = {"always": [], "per-agent": [], "per-review": [], "on-demand": [], "other-tools": []}
    seen: set[Path] = set()

    def add(group: str, path: Path, n_bytes: int | None = None, note: str = "") -> None:
        seen.add(path.resolve())
        shown = path.relative_to(base) if path.is_relative_to(base) else path
        groups[group].append((path.stat().st_size if n_bytes is None else n_bytes, f"{shown}{note}"))

    for name in ("CLAUDE.md", "CLAUDE.local.md"):
        for path in walk_files(base, name):
            top = path.parent == base
            add("always" if top else "on-demand", path, note="" if top else " (when Claude works in its folder)")
            for target in imports(path, base):
                add("always" if top else "on-demand", target, note=f" (@import from {path.name})")
    for folder in (base / ".claude/rules",):
        for path in sorted(folder.rglob("*.md")) if folder.is_dir() else []:
            scoped = "paths:" in frontmatter(path.read_text(encoding="utf-8", errors="replace"))
            add("on-demand" if scoped else "always", path, note=" (path-scoped rule)" if scoped else "")
    for kind in ("skills", "agents"):
        for root_dir in (base / ".claude" / kind, base / ".agents" / kind):
            pattern = "*/SKILL.md" if kind == "skills" else "*.md"
            for path in sorted(root_dir.glob(pattern)) if root_dir.is_dir() else []:
                text = path.read_text(encoding="utf-8", errors="replace")
                shown = path.parent if kind == "skills" else path
                add("always", path, listing_bytes(text))
                groups["always"][-1] = (listing_bytes(text), f"{shown.relative_to(base)} (name + description)")
                body = len(text.encode()) - len(frontmatter(text).encode())
                extra = sum(f.stat().st_size for f in path.parent.rglob("*") if f.is_file() and f != path) if kind == "skills" else 0
                groups["on-demand"].append((body, f"{shown.relative_to(base)} (body, when used)"))
                if extra:
                    groups["on-demand"].append((extra, f"{shown.relative_to(base)} (references, when a step needs them)"))
    if config:
        docs = config.get("project", {}).get("docs", [])
        guides = [step["guide"] for step in config.get("step", []) if step.get("guide")]
        for rel in dict.fromkeys([*docs, *guides]):
            path = base / rel
            if path.is_file():
                also = " (also always loaded)" if path.resolve() in seen else ""
                groups["per-agent" if rel in docs else "per-review"].append((path.stat().st_size, f"{rel}{also}"))
    for rel in OTHER_TOOL_FILES:
        path = base / rel
        if path.is_file() and path.resolve() not in seen:
            add("other-tools", path)
    for path in sorted((base / ".cursor/rules").rglob("*")) if (base / ".cursor/rules").is_dir() else []:
        if path.is_file():
            add("other-tools", path)
    return groups


CONTEXT_HEADINGS = {
    "always": "ALWAYS ~{} tokens in every session (Claude Code loads these at start)",
    "per-agent": "PER AGENT ~{} tokens read by every trust-harness builder and reviewer (project.docs)",
    "per-review": "PER REVIEW ~{} tokens read by each reviewer whose files a review step's guide matches",
    "on-demand": "ON DEMAND ~{} tokens, only when used",
    "other-tools": "OTHER TOOLS ~{} tokens, read by other agents (Codex, Cursor, Copilot), not by Claude Code",
}


def cmd_context(args: argparse.Namespace) -> int:
    root = repo_root()
    config_path = harness_dir(root) / "config.toml"
    config = load_config(root, args.config) if config_path.exists() or args.config else None
    bases = [root]
    membership = workspace_of(root)
    if membership and membership[0] != root:
        bases.insert(0, membership[0])
    for base in bases:
        groups = context_inventory(base, config if base == root else None)
        print(f"CONTEXT {base} (tokens ~ bytes/4)")
        for group, items in groups.items():
            if not items:
                continue
            print(CONTEXT_HEADINGS[group].format(tokens(sum(n for n, _ in items))))
            print_list([f"~{tokens(n)} {label}" for n, label in sorted(items, key=lambda item: -item[0])], indent="  ")
    return 0


def cmd_workspace(args: argparse.Namespace) -> int:
    workspace = find_workspace(Path.cwd())
    if not workspace:
        membership = workspace_of(repo_root())
        workspace = membership[0] if membership else None
    if not workspace:
        here = Path.cwd()
        nested = sorted({str(g.parent.relative_to(here)) for depth in ("*", "*/*", "*/*/*")
                         for g in here.glob(depth + "/.git")})
        print("WORKSPACE none (no .harness/workspace.toml at or above this folder): single-repo mode")
        if nested:
            print(f"NESTED {len(nested)} git repo(s) below this folder; init can set up workspace mode: " + ", ".join(nested[:10]))
        return 0
    repos = workspace_repos(workspace)
    shared = read_toml(workspace / ".harness" / "workspace.toml")
    print(f"WORKSPACE {workspace} | harness {workspace / '.harness'} | {len(repos)} repo(s) | "
          f"{len(shared.get('step', []))} workspace step(s)")
    for name, path in repos.items():
        branch = git("branch", "--show-current", cwd=path).strip() or "(detached)"
        changed = len([line for line in git("status", "--porcelain", cwd=path).splitlines() if line])
        has_config = (workspace / ".harness" / "repos" / name / "config.toml").is_file()
        print(f"REPO {name} {path} | branch {branch} | {changed} changed | config {'yes' if has_config else 'MISSING'}")
    return 0


# ---------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", help="path to config.toml (default: <repo>/.harness/config.toml)")
    parser.add_argument("--repo", help="workspace repo name or path to act on (default: the current folder's repo)")
    sub = parser.add_subparsers(dest="command", required=True)

    def scoped(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--base", help="base ref to diff against (default: project.base_branch)")
        p.add_argument("--all", action="store_true", help="whole repository instead of the diff")
        return p

    p = scoped("scope", "changed files and applicable steps")
    p.add_argument("--on", choices=sorted(STAGES), default="verify")
    p.add_argument("--spec", help="spec path; its acceptance criteria join the STATE fingerprint")
    p.add_argument("--with", dest="with_", help="comma-separated optional step ids to run")
    p.add_argument("--only", help="comma-separated step ids; every other step is skipped")
    p.set_defaults(func=cmd_scope)

    p = scoped("checks", "run command steps")
    p.add_argument("--on", choices=sorted(STAGES), default="verify")
    p.add_argument("--only", help="comma-separated step ids")
    p.add_argument("--with", dest="with_", help="comma-separated optional step ids to run")
    p.add_argument("--no-cache", action="store_true", help="rerun steps that already passed on this exact code")
    p.add_argument("--workspace", action="store_true", help="run the workspace's cross-repo steps instead")
    p.add_argument("--spec", help="spec path: its steps: choose optional steps; a feature spec's paths replace the diff")
    p.set_defaults(func=cmd_checks)

    p = sub.add_parser("git", help="repository hygiene report")
    p.add_argument("--base", help="base ref (default: project.base_branch)")
    p.add_argument("--history", type=int, help="scan the last N commits instead of base..HEAD")
    p.add_argument("--spec", help="spec the commits belong to; checks its conventions.commit_ref footer")
    p.set_defaults(func=cmd_git)

    p = scoped("naming", "naming convention check")
    p.set_defaults(func=cmd_naming)

    p = sub.add_parser("inventory", help="size and churn map")
    p.add_argument("--path", help="limit to a folder")
    p.add_argument("--depth", type=int, default=2, help="folder depth to group by")
    p.add_argument("--since", default="90.days", help="churn window, git --since syntax")
    p.set_defaults(func=cmd_inventory)

    p = sub.add_parser("where", help="print the .harness/ folder in use")
    p.set_defaults(func=cmd_where)

    p = sub.add_parser("workspace", help="list the workspace's repos")
    p.set_defaults(func=cmd_workspace)

    p = sub.add_parser("context", help="agent-facing text by when it loads, with token estimates")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("spec-check", help="check a spec's structure")
    p.add_argument("spec", help="spec path or file name")
    p.set_defaults(func=cmd_spec_check)

    p = sub.add_parser("proof", help="proof of a spec's scenario from the running app")
    proof_sub = p.add_subparsers(dest="proof_command", required=True)
    q = proof_sub.add_parser("run", help="run the proof script for one scenario")
    q.add_argument("spec", help="spec path, slug, or tracker card id")
    q.add_argument("--scenario", required=True)
    q.set_defaults(func=cmd_proof_run)
    q = proof_sub.add_parser("finish", help="print the manifest, publish, and apply proof.keep")
    q.add_argument("spec", help="spec path, slug, or tracker card id")
    q.add_argument("--verdict", choices=["PASS", "FAIL", "INCOMPLETE"], required=True)
    q.add_argument("--tracker", choices=["ok", "failed"], help="outcome of the tracker event `proof`")
    q.set_defaults(func=cmd_proof_finish)

    p = sub.add_parser("features", help="every feature with its spec and newest verdict")
    p.add_argument("slug", nargs="?", help="one area (with its actions) or one action")
    p.set_defaults(func=cmd_features)

    p = sub.add_parser("findings", help="the ledger of confirmed findings across runs")
    findings_sub = p.add_subparsers(dest="findings_command", required=True)
    q = findings_sub.add_parser("record", help="match a report's confirmed findings against the ledger")
    q.add_argument("report", help="verify or audit report path")
    q.add_argument("--model", help="model of the reviewer that produced the findings")
    q.set_defaults(func=cmd_findings_record)
    q = findings_sub.add_parser("resolve", help="decide a finding recorded as possibly seen before")
    q.add_argument("id", help="the new finding, F-<n>")
    how = q.add_mutually_exclusive_group(required=True)
    how.add_argument("--same-as", help="the earlier finding it repeats: merge into it")
    how.add_argument("--distinct", action="store_true", help="a finding of its own")
    q.set_defaults(func=cmd_findings_resolve)
    q = findings_sub.add_parser("set", help="mark findings fixed, accepted, false-positive, or open")
    q.add_argument("ids", nargs="+", help="finding ids, F-<n>")
    q.add_argument("--status", choices=sorted(FINDING_STATUSES), required=True)
    q.add_argument("--reason", help="why (required for accepted and false-positive)")
    q.add_argument("--ref", help="commit or regression test (required for fixed)")
    q.set_defaults(func=cmd_findings_set)
    q = findings_sub.add_parser("show", help="open findings and, per scope, whether runs converge")
    q.add_argument("--scope", help="one scope (a report name without date), default all")
    q.set_defaults(func=cmd_findings_show)

    p = sub.add_parser("stats", help="loop health from verify reports")
    p.add_argument("--last", type=int, default=20, help="most recent specs to count")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("report-path", help="print the next free report path")
    p.add_argument("--kind", choices=["verify", "audit"], required=True)
    p.add_argument("--spec", help="verify: the spec the report is for")
    p.add_argument("--label", help="verify without a spec: a name (default: the branch); audit: the audited path")
    p.set_defaults(func=cmd_report_path)

    p = sub.add_parser("verdict", help="compute a verify report's verdict and fix its header")
    p.add_argument("report", help="the verify report")
    p.set_defaults(func=cmd_verdict)

    with guarded_output():
        args = parser.parse_args()
        global REPO_ARG
        REPO_ARG = args.repo
        return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

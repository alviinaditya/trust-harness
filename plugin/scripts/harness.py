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
  context    agent-facing text (CLAUDE.md, rules, skills, docs) by when it loads, with token estimates
  proof      run the project's proof script for a scenario (run), then publish and clean up (finish)
  stats      loop health from verify reports: first-pass rate, fix rounds, recurring findings

Workspace mode: a folder whose .harness/workspace.toml lists several git repos
(see references/config.md). --repo picks the repo to act on; each repo's config
lives in <workspace>/.harness/repos/<name>/config.toml and inherits the
workspace's base tables.

Needs Python 3.11+ (tomllib) and git. No third-party packages.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from collections import Counter
from pathlib import Path

STEP_KINDS = {"command", "review", "agent"}
STAGES = {"build", "verify", "audit"}
DEFAULT_STAGES = ["verify", "audit"]
MAX_LISTED = 40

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

def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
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
        print(f"{indent}{item}")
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
    return config


def validate_steps(steps: list[dict]) -> None:
    required = {"command": "run", "agent": "agent"}
    seen: set[str] = set()
    for step in steps:
        step_id = step.get("id")
        if not step_id:
            die("every [[step]] needs an id")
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


def applicable_steps(config: dict, files: list[str] | None, stage: str) -> list[tuple[dict, list[str] | None]]:
    selected = []
    for step in config.get("step", []):
        if stage not in step.get("on", DEFAULT_STAGES):
            continue
        scoped = step_files(step, files)
        if scoped is None or scoped:
            selected.append((step, scoped))
    return selected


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


def scope_for(args: argparse.Namespace, root: Path, config: dict) -> tuple[list[str] | None, str]:
    if args.all:
        return None, "whole repository"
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


def cmd_scope(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    files, label = scope_for(args, root, config)
    print(f"SCOPE {label}")
    state = verify_state(root, args.config, args.spec, label)
    print(f"STATE {state}")
    if args.spec:
        report = verified_report(root, find_spec(root, args.spec), state)
        if report:
            print(f"VERIFIED {report} (its last verdict is PASS at this same state; --force reruns)")
    if files is not None:
        print(f"CHANGED {len(files)} files")
        print_list(files)
        if not files:
            return 0
        new_docs = new_markdown(root, config, args, files)
        if new_docs:
            print(f"NEW MARKDOWN {len(new_docs)} file(s){' not named in the spec' if args.spec else ''} (rubric D2: keep only if asked for)")
            print_list(new_docs)
    print(f"STEPS for stage '{args.on}'")
    for step, scoped in applicable_steps(config, files, args.on):
        if step["kind"] == "review":
            target = resolve_review_source(root, step)
        else:
            target = step.get("run") or step.get("agent")
        blocking = "blocking" if step.get("blocking", True) else "advisory"
        print(f"  [{step['kind']}] {step['id']} ({blocking}): {target}")
        if scoped is not None and step["kind"] != "command":
            print_list(scoped, indent="      ")
    return 0


# ---------------------------------------------------------------- checks

def tail(text: str, lines: int) -> str:
    clean = ANSI.sub("", text).rstrip().splitlines()
    return "\n".join(clean[-lines:])


def code_state(root: Path) -> str:
    """Fingerprint of the code under test: HEAD, uncommitted diff, untracked files."""
    digest = hashlib.sha256()
    digest.update(git("rev-parse", "HEAD", cwd=root, ok_codes=(0, 128)).encode())
    digest.update(git("diff", "HEAD", "--binary", cwd=root, ok_codes=(0, 128)).encode())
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
    if not matches:
        die(f"spec not found: {spec}")
    return matches[0]


def spec_slug(spec: Path) -> str:
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", spec.stem)


REPORT_VERDICT = re.compile(r"^Verdict[^*\n]*\*\*(PASS|FAIL|INCOMPLETE)\*\*", re.M)
REPORT_STATE = re.compile(r"State: `([^`]+)`")


def verified_report(root: Path, spec: Path, state: str) -> Path | None:
    """The spec's newest verify report, when its last verdict is PASS at this exact state."""
    reports = sorted((harness_home(root) / "reports").glob(f"*-{spec_slug(spec)}-verify*.md"),
                     key=lambda r: r.stat().st_mtime)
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


def verify_state(root: Path, config_override: str | None, spec: str | None, scope_label: str) -> str:
    """What a verify verdict depends on: the code, the diff's base, the harness config, the spec's criteria."""
    digest = hashlib.sha256((code_state(root) + scope_label).encode())
    config_path = Path(config_override) if config_override else harness_dir(root) / "config.toml"
    digest.update(config_path.read_bytes())
    membership = workspace_of(root)
    if membership:
        digest.update((membership[0] / ".harness" / "workspace.toml").read_bytes())
    if spec:
        digest.update(spec_criteria(find_spec(root, spec)).encode())
    return digest.hexdigest()[:12]


def render_command(step: dict, scoped: list[str] | None) -> str:
    """Fill the optional {files} placeholder with the step's files, or '.' for all."""
    command = step["run"]
    if "{files}" not in command:
        return command
    if scoped is None:
        return command.replace("{files}", ".")
    quoted = " ".join("'" + f.replace("'", "'\\''") + "'" for f in scoped)
    return command.replace("{files}", quoted)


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
    return run_steps(args, root, config, files, label, harness_dir(root) / "logs", state)


def workspace_checks(args: argparse.Namespace) -> int:
    """The workspace's own steps (cross-repo checks), run from the workspace root, never cached."""
    workspace = find_workspace(Path.cwd()) or (workspace_of(repo_root()) or (None,))[0]
    if not workspace:
        die("--workspace: no .harness/workspace.toml at or above this folder")
    config = read_toml(workspace / ".harness" / "workspace.toml")
    validate_steps(config.get("step", []))
    return run_steps(args, workspace, config, None, "workspace", workspace / ".harness" / "logs", None)


def run_steps(args: argparse.Namespace, root: Path, config: dict, files: list[str] | None,
              label: str, log_dir: Path, state: str | None) -> int:
    only = set(args.only.split(",")) if args.only else None
    tail_lines = config.get("checks", {}).get("tail_lines", 25)
    log_dir.mkdir(parents=True, exist_ok=True)
    steps = [
        (step, scoped)
        for step, scoped in applicable_steps(config, files, args.on)
        if step["kind"] == "command" and (only is None or step["id"] in only)
    ]
    print(f"SCOPE {label} | stage '{args.on}' | {len(steps)} command step(s)")
    blocking_failures = []
    for step, scoped in steps:
        command = render_command(step, scoped)
        pass_file = log_dir / f"{step['id']}.pass"
        key = state and hashlib.sha256(f"{state}\n{command}".encode()).hexdigest()
        if key and pass_file.exists() and pass_file.read_text() == key:
            print(f"PASS {step['id']} (cached: same code and command as the last pass; --no-cache reruns)")
            continue
        pass_file.unlink(missing_ok=True)
        started = time.monotonic()
        try:
            result = subprocess.run(
                command, shell=True, cwd=root, capture_output=True, text=True,
                timeout=step.get("timeout", 900),
            )
            output, code = result.stdout + result.stderr, result.returncode
        except subprocess.TimeoutExpired as error:
            output, code = f"{error.stdout or ''}{error.stderr or ''}\nTIMEOUT", -1
        elapsed = time.monotonic() - started
        log_path = log_dir / f"{step['id']}.log"
        log_path.write_text(f"$ {command}\n{output}")
        shown_log = log_path.relative_to(root) if log_path.is_relative_to(root) else log_path

        blocking = step.get("blocking", True)
        if code == 0:
            if key:
                pass_file.write_text(key)
            print(f"PASS {step['id']} ({elapsed:.1f}s)")
            continue
        status = "FAIL" if blocking else "WARN"
        print(f"{status} {step['id']} ({elapsed:.1f}s, exit {code}) log: {shown_log}")
        print("  | " + tail(output, tail_lines).replace("\n", "\n  | "))
        if blocking:
            blocking_failures.append(step["id"])

    if blocking_failures:
        print(f"RESULT FAIL: {', '.join(blocking_failures)}")
        return 1
    print("RESULT PASS")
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


def soft_config(root: Path) -> dict:
    """The repo's config, or only the workspace's shared tables when it has none (the workspace root)."""
    return load_config(root, None) if (harness_dir(root) / "config.toml").exists() else workspace_base(root)


def spec_field(spec: Path, key: str) -> str:
    found = re.search(rf"^{key}:[ \t]*['\"]?([^'\"\n]*?)['\"]?[ \t]*$", frontmatter(spec.read_text(encoding="utf-8")), re.M)
    value = found.group(1).strip() if found else ""
    return "" if value.startswith("<") else value


def commit_ref(conventions: dict, spec: Path) -> str:
    """The footer line every commit of this spec carries (conventions.commit_ref with the card id), or ''."""
    template, ref = conventions.get("commit_ref", ""), spec_field(spec, "tracker_ref")
    return template.replace("{tracker_ref}", ref) if template and ref else ""


def report(title: str, problems: list[str]) -> int:
    print(f"{'OK  ' if not problems else 'WARN'} {title}: {len(problems)}")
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
    print(f"GIT {label}: {len(commits)} commit(s)")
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

    print(f"RESULT {'WARN' if problems else 'PASS'}: {problems} hygiene issue(s)")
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

    print(f"NAMING {label}: {len(candidates)} file(s) checked")
    problems = report("file names breaking the convention", bad_files)
    problems += report("folder names breaking the convention", sorted(bad_dirs))
    print(f"RESULT {'WARN' if problems else 'PASS'}: {problems} naming issue(s)")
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
          f"{sum(text_files.values())} lines), ignored: {', '.join(skip)}")
    print(f"BY FOLDER (depth {group_depth}): files / lines")
    for name, (count, total) in sorted(by_group.items(), key=lambda item: -item[1][1])[:30]:
        print(f"  {name}: {count} / {total}")

    extensions = Counter(Path(f).suffix or "(none)" for f in text_files)
    print("BY EXTENSION: " + ", ".join(f"{ext} {n}" for ext, n in extensions.most_common(12)))

    print("LONGEST FILES (lines)")
    for f, n in sorted(text_files.items(), key=lambda item: -item[1])[:15]:
        print(f"  {n} {f}")

    churn = Counter(
        f for f in git("log", f"--since={args.since}", "--format=", "--name-only", cwd=root).splitlines()
        if f and f in lines
    )
    print(f"HOTSPOTS (commits touching file since {args.since})")
    for f, n in churn.most_common(15):
        print(f"  {n} {f}")
    return 0


def cmd_where(args: argparse.Namespace) -> int:
    print(harness_dir(repo_root()))
    return 0


SPEC_STATUSES = {"draft", "approved", "in-progress", "verified", "failed", "derived"}
AC_METHODS = {"test", "command", "review", "manual", "proof"}
AC_SOURCES = {"agent", "user", "default"}


def spec_problems(path: Path, workspace: Path | None) -> list[str]:
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    fields = dict(re.findall(r"^([a-z_]+):[ \t]*(.*)$", front.group(1), re.M)) if front else {}
    if not front:
        problems.append("no frontmatter (--- block at the top)")
    for key in ("title", "status", "created", "base"):
        if front and not fields.get(key, "").strip():
            problems.append(f"frontmatter: '{key}' is missing or empty")
    if fields.get("status") and fields["status"].strip() not in SPEC_STATUSES:
        problems.append(f"frontmatter: status '{fields['status'].strip()}' is not one of {sorted(SPEC_STATUSES)}")

    sections = {h.strip().lower() for h in re.findall(r"^## (.+)$", text, re.M)}
    for name in ("goal", "approach", "tasks", "acceptance criteria"):
        if name not in sections:
            problems.append(f"section '## {name.capitalize()}' is missing")
    if not re.search(r"^Docs: \S", text, re.M):
        problems.append("no 'Docs:' line (doc sections to fix in place, or 'none')")

    tasks = re.findall(r"^- \[[ xX]\] T(\d+)(?: \[([^\]]+)\])?:", text, re.M)
    if not tasks:
        problems.append("no tasks ('- [ ] T1: ...')")
    repos = re.findall(r"[\w.-]+", fields.get("repos", ""))
    if repos:
        known = set(workspace_repos(workspace)) if workspace else set()
        problems += [f"repos: '{r}' is not a workspace repo" for r in repos if workspace and r not in known]
        problems += [f"task T{n} has no [repo] tag" for n, tag in tasks if not tag]
        problems += [f"task T{n}: [{tag}] is not in repos" for n, tag in tasks if tag and tag not in (*repos, "workspace")]

    blocks = re.split(r"^- \[[ xX]\] (?=AC-\d+:)", text.split("## Acceptance criteria", 1)[-1], flags=re.M)[1:]
    if not blocks:
        problems.append("no acceptance criteria ('- [ ] AC-1: ...')")
    seen: set[str] = set()
    for block in blocks:
        ac = block.split(":", 1)[0]
        if ac in seen:
            problems.append(f"{ac} appears twice")
        seen.add(ac)
        method = re.search(r"^\s+- method: *(\S+)", block, re.M)
        if not method or method.group(1) not in AC_METHODS:
            problems.append(f"{ac}: method must be one of {sorted(AC_METHODS)}")
        if not re.search(r"^\s+- how: *\S", block, re.M):
            problems.append(f"{ac}: 'how' is missing")
        elif method and method.group(1) == "proof" and not re.search(r"^\s+- how: *scenario [a-z0-9._-]+:", block, re.M):
            problems.append(f"{ac}: a proof AC's how starts with 'scenario <name>:'")
        source = re.search(r"^\s+- source: *(\S+)", block, re.M)
        if not source or source.group(1) not in AC_SOURCES:
            problems.append(f"{ac}: source must be one of {sorted(AC_SOURCES)}")
    return problems


def cmd_spec_check(args: argparse.Namespace) -> int:
    root = repo_root()
    path = find_spec(root, args.spec)
    membership = workspace_of(root)
    problems = spec_problems(path, membership[0] if membership else find_workspace(Path.cwd()))
    print(f"SPEC {path}")
    config = soft_config(root)
    if "- method: proof" in path.read_text(encoding="utf-8") and not config.get("proof", {}).get("enabled"):
        problems.append("an AC uses method proof, but [proof] is off in the config")
    footer = commit_ref(config.get("conventions", {}), path)
    if footer:
        print(f"COMMIT FOOTER {footer}")
    report("problems", problems)
    print(f"RESULT {'FAIL' if problems else 'PASS'}")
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
    print(path)
    return 0


# ---------------------------------------------------------------- proof

PROOF_KEEP = {"all", "failed", "none"}
PROOF_TARGETS = {"tracker", "command"}
INLINE_SUFFIXES = {".txt", ".log", ".json", ".http", ".md", ".har", ".yaml", ".yml"}


def proof_settings(root: Path) -> dict:
    proof = soft_config(root).get("proof", {})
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


def run_shell(command: str, cwd: Path, timeout: int) -> tuple[str, int]:
    try:
        result = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return result.stdout + result.stderr, result.returncode
    except subprocess.TimeoutExpired as error:
        partial = b"".join(x if isinstance(x, bytes) else (x or "").encode() for x in (error.stdout, error.stderr))
        return partial.decode(errors="replace") + "\nTIMEOUT", -1


def fill(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", shlex.quote(value))
    return template


def proof_folder(root: Path, spec: Path) -> Path:
    return harness_home(root) / "proof" / spec_slug(spec)


def manifest(folder: Path) -> list[tuple[str, int, str]]:
    return [(str(f.relative_to(folder)), f.stat().st_size, hashlib.sha256(f.read_bytes()).hexdigest()[:16])
            for f in sorted(folder.rglob("*")) if f.is_file()]


def print_manifest(rows: list[tuple[str, int, str]]) -> None:
    for name, size, digest in rows:
        print(f"  {name} {size} B sha256:{digest}")


def cmd_proof_run(args: argparse.Namespace) -> int:
    root = repo_root()
    proof = proof_settings(root)
    spec = find_spec(root, args.spec)
    if not re.fullmatch(r"[a-z0-9._-]+", args.scenario):
        die("scenario names use a-z, 0-9, '.', '_', '-'")
    out = proof_folder(root, spec) / args.scenario
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    workspace = (workspace_of(root) or (root, None))[0]
    command = fill(proof["run"], {"scenario": args.scenario, "out": str(out), "workspace": str(workspace)})
    started = time.monotonic()
    output, code = run_shell(command, root, proof.get("timeout", 300))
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
        print(f"FAIL proof is {total_mb:.1f} MB, over proof.max_mb = {limit}")
    if code != 0:
        print("  | " + tail(output, 15).replace("\n", "\n  | "))
    ignored = subprocess.run(["git", "check-ignore", "-q", str(out / "run.log")], cwd=out, capture_output=True)
    if ignored.returncode == 1:
        print("WARN this proof folder is not ignored by git: add `.harness/**/proof/` to .gitignore")
    return 0 if ok else 1


def cmd_proof_finish(args: argparse.Namespace) -> int:
    root = repo_root()
    proof = proof_settings(root)
    spec = find_spec(root, args.spec)
    folder = proof_folder(root, spec)
    if not folder.exists():
        print("PROOF none")
        return 0
    print(f"MANIFEST {folder}")
    print_manifest(manifest(folder))
    targets = proof.get("publish", [])
    published = True
    if "tracker" in targets:
        if not args.tracker:
            print("NEXT fire tracker event `proof` with the manifest above, then rerun with --tracker ok|failed")
            return 2
        print(f"PUBLISH tracker {args.tracker.upper()}")
        published &= args.tracker == "ok"
    if "command" in targets:
        command = fill(proof["publish_command"], {"dir": str(folder), "spec": str(spec)})
        output, code = run_shell(command, root, proof.get("timeout", 300))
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
    p.set_defaults(func=cmd_scope)

    p = scoped("checks", "run command steps")
    p.add_argument("--on", choices=sorted(STAGES), default="verify")
    p.add_argument("--only", help="comma-separated step ids")
    p.add_argument("--no-cache", action="store_true", help="rerun steps that already passed on this exact code")
    p.add_argument("--workspace", action="store_true", help="run the workspace's cross-repo steps instead")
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

    p = sub.add_parser("stats", help="loop health from verify reports")
    p.add_argument("--last", type=int, default=20, help="most recent specs to count")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("report-path", help="print the next free report path")
    p.add_argument("--kind", choices=["verify", "audit"], required=True)
    p.add_argument("--spec", help="verify: the spec the report is for")
    p.add_argument("--label", help="verify without a spec: a name (default: the branch); audit: the audited path")
    p.set_defaults(func=cmd_report_path)

    args = parser.parse_args()
    global REPO_ARG
    REPO_ARG = args.repo
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

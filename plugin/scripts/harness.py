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

Needs Python 3.11+ (tomllib) and git. No third-party packages.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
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


def repo_root() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    if result.returncode != 0:
        die("not inside a git repository")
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

def harness_dir(root: Path) -> Path:
    """<checkout>/.harness, or the main checkout's when a git worktree has none.

    .harness/ is untracked, so a new worktree never gets its own copy.
    """
    local = root / ".harness"
    if local.exists():
        return local
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root).strip()
    main = Path(common).parent / ".harness"
    return main if main.exists() else local


def load_config(root: Path, override: str | None) -> dict:
    path = Path(override) if override else harness_dir(root) / "config.toml"
    if not path.exists():
        die(f"no config at {path}. Run /trust-harness:init first.")
    try:
        with path.open("rb") as handle:
            config = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        die(f"{path}: invalid TOML: {error}")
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


def cmd_scope(args: argparse.Namespace) -> int:
    root = repo_root()
    config = load_config(root, args.config)
    files, label = scope_for(args, root, config)
    print(f"SCOPE {label}")
    print(f"STATE {verify_state(root, args.config, args.spec, label)}")
    if files is not None:
        print(f"CHANGED {len(files)} files")
        print_list(files)
        if not files:
            return 0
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


def verify_state(root: Path, config_override: str | None, spec: str | None, scope_label: str) -> str:
    """What a verify verdict depends on: the code, the diff's base, the harness config, the spec's criteria."""
    digest = hashlib.sha256((code_state(root) + scope_label).encode())
    config_path = Path(config_override) if config_override else harness_dir(root) / "config.toml"
    digest.update(config_path.read_bytes())
    if spec:
        path = Path(spec) if Path(spec).is_absolute() else root / spec
        if not path.exists():
            path = harness_dir(root) / "specs" / Path(spec).name
        if not path.exists():
            die(f"spec not found: {spec}")
        digest.update(spec_criteria(path).encode())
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
    root = repo_root()
    config = load_config(root, args.config)
    files, label = scope_for(args, root, config)
    if files is not None and not files:
        print(f"SCOPE {label}: no changed files, nothing to check")
        return 0
    only = set(args.only.split(",")) if args.only else None
    tail_lines = config.get("checks", {}).get("tail_lines", 25)
    log_dir = harness_dir(root) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    state = None if args.no_cache else code_state(root)  # taken before steps write anything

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

def commit_log(root: Path, rev_range: list[str]) -> list[dict]:
    raw = git("log", "--format=%x1e%h%x1f%P%x1f%s", "--name-only", *rev_range, cwd=root)
    commits = []
    for record in raw.split("\x1e")[1:]:
        header, _, body = record.partition("\n")
        short_hash, parents, subject = header.split("\x1f", 2)
        commits.append({
            "hash": short_hash,
            "merge": len(parents.split()) > 1,
            "subject": subject,
            "files": len([line for line in body.splitlines() if line.strip()]),
        })
    return commits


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


# ---------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", help="path to config.toml (default: <repo>/.harness/config.toml)")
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
    p.set_defaults(func=cmd_checks)

    p = sub.add_parser("git", help="repository hygiene report")
    p.add_argument("--base", help="base ref (default: project.base_branch)")
    p.add_argument("--history", type=int, help="scan the last N commits instead of base..HEAD")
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

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

"""Repository hygiene (git subcommand): commit messages, branches, junk files, size, secrets."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from .output import one_line, report, say_result
from .repo import git, load_config, matches, repo_root, tracked_files
from .scope import changed_files, resolve_base
from .specs import commit_ref, find_spec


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

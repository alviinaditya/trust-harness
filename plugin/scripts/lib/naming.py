"""File and folder names against the project's naming convention (naming subcommand)."""

from __future__ import annotations

import argparse
import re

from .output import die, one_line, report, say_result
from .repo import ignored_paths, load_config, matches, repo_root, tracked_files
from .scope import scope_for


def stem(name: str) -> str:
    return name.split(".", 1)[0]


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


def name_style(path: str, naming: dict) -> str | None:
    for rule in naming.get("rules", []):
        if matches(path, [rule["glob"]]):
            return rule["style"]
    return naming.get("files")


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

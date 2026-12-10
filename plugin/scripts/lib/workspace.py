"""Workspace and where subcommands."""

from __future__ import annotations

import argparse
from pathlib import Path

from .repo import find_workspace, git, harness_dir, read_toml, repo_root, workspace_of, workspace_repos


def cmd_where(args: argparse.Namespace) -> int:
    print(harness_dir(repo_root()))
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

"""Agent-facing text by when it loads, with token estimates (context subcommand)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from .output import frontmatter, print_list
from .repo import harness_dir, load_config, repo_root, workspace_of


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

"""Size and churn map of the repository (inventory subcommand)."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from .output import one_line
from .repo import git, ignored_paths, load_config, matches, repo_root, tracked_files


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

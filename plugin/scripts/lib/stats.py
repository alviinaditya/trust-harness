"""Loop health from verify reports (stats subcommand)."""

from __future__ import annotations

import argparse
import re
import statistics
from pathlib import Path

from .output import MAX_LISTED
from .repo import harness_home, repo_root
from .specs import REPORT_VERDICT, WALL_TIME, report_sections


FINDING_RULE = re.compile(r"^- \[(\w+)\] ([\w-]+/[\w-]+) ")


RULE_TO_ADD = re.compile(r"^- (.+?): ")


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

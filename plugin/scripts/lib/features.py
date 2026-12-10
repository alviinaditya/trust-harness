"""The feature map joined with specs and newest verdicts (features subcommand)."""

from __future__ import annotations

import argparse
import re
import subprocess
from collections import Counter
from pathlib import Path

from .output import die, say_result
from .repo import harness_dir, harness_home, load_config, repo_root
from .specs import AC_ROW, REPORT_VERDICT, spec_field, spec_list, spec_reports, spec_slug


# A feature map lists the product's features as users see them, in two levels: an area, and indented
# under it the actions a user takes there, each verified on its own:
#   - catalog: Catalog | docs: kb/admin/catalog.md
#     - catalog-item: Create and edit an item | docs: kb/admin/catalog.md#item | paths: src/catalog/item/**
# An area without actions is verified as one feature. `features` joins the map with the feature specs and
# their newest verify reports, so a campaign shows what is verified, failing, stale (its code changed
# since the PASS), or not started, and an area is only as good as its worst action.
FEATURE_LINE = re.compile(r"^- `?([a-z0-9][a-z0-9-]*)`?: (.+)$")


REPORT_HEAD = re.compile(r"Head: `([0-9a-f]{4,40})`")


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

"""Spec lookup and structure checks, report paths, report parsing (spec-check and report-path subcommands)."""

from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

from .output import die, frontmatter, one_line, report, say_result
from .repo import contained, find_workspace, git, harness_dir, harness_home, repo_root, soft_config, workspace_of, workspace_repos, workspace_steps


AC_ROW = re.compile(r"^\| *(AC-\d+) *\| *(PASS|FAIL|UNVERIFIED)", re.M)


def report_sections(text: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip().lower(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def spec_list(spec: Path, key: str) -> list[str] | None:
    """An inline frontmatter list, `key: [a, b]`; None when the key is absent."""
    found = re.search(rf"^{key}:[ \t]*(.*)$", frontmatter(spec.read_text(encoding="utf-8")), re.M)
    if not found:
        return None
    return [v.strip().strip("'\"") for v in found.group(1).strip().strip("[]").split(",") if v.strip().strip("'\"")]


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


def spec_field(spec: Path, key: str) -> str:
    found = re.search(rf"^{key}:[ \t]*['\"]?([^'\"\n]*?)['\"]?[ \t]*$", frontmatter(spec.read_text(encoding="utf-8")), re.M)
    value = found.group(1).strip() if found else ""
    return "" if value.startswith("<") else value


def commit_ref(conventions: dict, spec: Path) -> str:
    """The footer line every commit of this spec carries (conventions.commit_ref with the card id), or ''."""
    template, ref = conventions.get("commit_ref", ""), spec_field(spec, "tracker_ref")
    return template.replace("{tracker_ref}", ref) if template and ref else ""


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

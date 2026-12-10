"""Changed files, the steps that apply to them, and the scope subcommand."""

from __future__ import annotations

import argparse
import subprocess
import time
from pathlib import Path

from .output import die, one_line, print_list, say_result
from .repo import DEFAULT_STAGES, git, ignored_paths, invariants_for, load_config, matches, repo_root, tracked_files, workspace_of, workspace_steps
from .specs import find_spec, spec_list, spec_slug, verified_report
from .state import load_timing, save_timing, verify_state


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


def known_step_ids(config: dict, ids: list[str], source: str, root: Path) -> set[str]:
    """`ids` as a set, dying on any that is not a step id of the config.

    In a workspace repo an id only another repo of the workspace has is ignored here, since each repo runs
    the ids its config has.
    """
    known = {step["id"] for step in config.get("step", [])}
    membership = workspace_of(root) if any(i not in known for i in ids) else None
    if membership and membership[1]:
        known |= {step["id"] for step in workspace_steps(membership[0])}
    unknown = [i for i in ids if i not in known]
    if unknown:
        die(f"{source}: unknown step id(s) {', '.join(unknown)}; the config's steps are {', '.join(sorted(known))}")
    return set(ids)


def split_ids(value: str | None) -> list[str]:
    return [i.strip() for i in (value or "").split(",") if i.strip()]


def chosen_steps(config: dict, args: argparse.Namespace, root: Path) -> set[str]:
    """Step ids the spec's `steps:` and --with choose; optional steps run only when chosen.

    A spec may name steps only another repo has, so its ids this config lacks are ignored (spec-check
    validates them); an unknown --with id dies.
    """
    known = {step["id"] for step in config.get("step", [])}
    spec_ids = spec_list(find_spec(root, args.spec), "steps") if args.spec else None
    return {i for i in spec_ids or [] if i in known} | known_step_ids(config, split_ids(args.with_), "--with", root)


def only_steps(config: dict, args: argparse.Namespace, root: Path) -> set[str] | None:
    """Step ids named by --only, or None when every selected step runs."""
    return known_step_ids(config, split_ids(args.only), "--only", root) if args.only else None


def applicable_steps(config: dict, files: list[str] | None, stage: str, chosen: set[str],
                     only: set[str] | None) -> tuple[list[tuple[dict, list[str] | None]], list[tuple[dict, str]]]:
    """The steps to run for the stage and files, and the matching steps dropped with the reason."""
    selected, skipped = [], []
    for step in config.get("step", []):
        if stage not in step.get("on", DEFAULT_STAGES):
            continue
        scoped = step_files(step, files)
        if scoped is not None and not scoped:
            continue
        if only is not None:
            kind = "optional" if step.get("optional") else "blocking" if step.get("blocking", True) else "advisory"
            reason = None if step["id"] in only else f"--only, {kind}"
        else:
            reason = "optional, not chosen" if step.get("optional") and step["id"] not in chosen else None
        if reason:
            skipped.append((step, reason))
        else:
            selected.append((step, scoped))
    return selected, skipped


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


def feature_globs(root: Path, args: argparse.Namespace) -> list[str] | None:
    """The `paths:` of a feature spec (one that verifies existing code), when --spec names one."""
    spec = getattr(args, "spec", None)
    return spec_list(find_spec(root, spec), "paths") if spec else None


def scope_for(args: argparse.Namespace, root: Path, config: dict) -> tuple[list[str] | None, str]:
    if args.all:
        return None, "whole repository"
    globs = feature_globs(root, args)
    if globs:
        skip = ignored_paths(config)
        files = sorted(f for f in tracked_files(root) if matches(f, globs) and not matches(f, skip))
        return files, f"feature files in {', '.join(globs)}"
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
    print(f"SCOPE {one_line(label)}")
    chosen, only = chosen_steps(config, args, root), only_steps(config, args, root)
    state = verify_state(root, args.config, args.spec, label, chosen, only)
    say_result(f"STATE {state}")
    if args.spec:
        slug = spec_slug(find_spec(root, args.spec))
        report = verified_report(root, find_spec(root, args.spec), state)
        if report:
            say_result(f"VERIFIED {one_line(str(report))} (its last verdict is PASS at this same state; --force reruns)")
        elif files:
            timing = load_timing(root)
            if slug not in timing:
                save_timing(root, {**timing, slug: {"started": int(time.time())}})
    feature = feature_globs(root, args)
    if files is not None:
        print(f"{'FILES' if feature else 'CHANGED'} {len(files)} files")
        print_list(files)
        if not files:
            if feature:
                print("WARN the spec's paths match no tracked file: fix `paths:`")
            return 0
        new_docs = [] if feature else new_markdown(root, config, args, files)
        if new_docs:
            print(f"NEW MARKDOWN {len(new_docs)} file(s){' not named in the spec' if args.spec else ''} (rubric D2: keep only if asked for)")
            print_list(new_docs)
    print(f"STEPS for stage '{args.on}'")
    selected, skipped = applicable_steps(config, files, args.on, chosen, only)
    for step, scoped in selected:
        if step["kind"] == "review":
            target = resolve_review_source(root, step)
        else:
            target = step.get("run") or step.get("agent")
        blocking = "blocking" if step.get("blocking", True) else "advisory"
        print(f"  [{step['kind']}] {step['id']} ({blocking}): {one_line(target)}")
        if scoped is not None and step["kind"] != "command":
            print_list(scoped, indent="      ")
    for step, reason in skipped:
        say_result(f"  SKIPPED {step['id']} ({one_line(reason)})")
    invariants = invariants_for(config, files)
    if invariants:
        steps = {step["id"]: step for step in config.get("step", [])}
        unchecked = [i for i in invariants if not i.get("check")]
        print(f"INVARIANTS {len(invariants)} ({len(invariants) - len(unchecked)} enforced by a step, {len(unchecked)} review-only)")
        for invariant in invariants:
            check = invariant.get("check")
            how = f"step {check}" + ("" if steps[check].get("blocking", True) else " (advisory)") if check else "review-only"
            print(f"  {one_line(invariant['id'])} {how}: {one_line(invariant['statement'])}")
        if unchecked:
            print(f"WARN {len(unchecked)} invariant(s) without a deterministic check: "
                  "reviewers judge them each time; give each a command step (lint rule, architecture test) when one can decide it")
    return 0

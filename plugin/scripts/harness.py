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
  workspace  the repos of a multi-repo workspace, with branch, changes, and config
  spec-check a spec's structure: frontmatter, sections, task and AC format
  report-path the next free report path, so a report never overwrites another
  verdict    a verify report's PASS, FAIL or INCOMPLETE from its ACs, checks, skips, and findings
  context    agent-facing text (CLAUDE.md, rules, skills, docs) by when it loads, with token estimates
  proof      run the project's proof script for a scenario (run), then publish and clean up (finish)
  stats      loop health from verify reports: first-pass rate, fix rounds, recurring findings
  findings   ledger of confirmed findings across runs: record a report, set a status, show convergence
  features   every feature of the feature map with its spec and newest verdict: PASS, FAIL, STALE, NONE, ...

Workspace mode: a folder whose .harness/workspace.toml lists several git repos
(see references/config.md). --repo picks the repo to act on; each repo's config
lives in <workspace>/.harness/repos/<name>/config.toml and inherits the
workspace's base tables.

Needs Python 3.11+ (tomllib) and git. No third-party packages.
"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # so an installed plugin gets no __pycache__
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import repo
from lib.checks import cmd_checks
from lib.context import cmd_context
from lib.features import cmd_features
from lib.findings import FINDING_STATUSES, cmd_findings_record, cmd_findings_resolve, cmd_findings_set, cmd_findings_show
from lib.githygiene import cmd_git
from lib.inventory import cmd_inventory
from lib.naming import cmd_naming
from lib.output import guarded_output
from lib.proof import cmd_proof_finish, cmd_proof_run
from lib.repo import STAGES
from lib.scope import cmd_scope
from lib.specs import cmd_report_path, cmd_spec_check
from lib.stats import cmd_stats
from lib.verdict import cmd_verdict
from lib.workspace import cmd_where, cmd_workspace


def main() -> int:
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", help="path to config.toml (default: <repo>/.harness/config.toml)")
    parser.add_argument("--repo", help="workspace repo name or path to act on (default: the current folder's repo)")
    sub = parser.add_subparsers(dest="command", required=True)

    def scoped(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--base", help="base ref to diff against (default: project.base_branch)")
        p.add_argument("--all", action="store_true", help="whole repository instead of the diff")
        return p

    p = scoped("scope", "changed files and applicable steps")
    p.add_argument("--on", choices=sorted(STAGES), default="verify")
    p.add_argument("--spec", help="spec path; its acceptance criteria join the STATE fingerprint")
    p.add_argument("--with", dest="with_", help="comma-separated optional step ids to run")
    p.add_argument("--only", help="comma-separated step ids; every other step is skipped")
    p.set_defaults(func=cmd_scope)

    p = scoped("checks", "run command steps")
    p.add_argument("--on", choices=sorted(STAGES), default="verify")
    p.add_argument("--only", help="comma-separated step ids")
    p.add_argument("--with", dest="with_", help="comma-separated optional step ids to run")
    p.add_argument("--no-cache", action="store_true", help="rerun steps that already passed on this exact code")
    p.add_argument("--workspace", action="store_true", help="run the workspace's cross-repo steps instead")
    p.add_argument("--spec", help="spec path: its steps: choose optional steps; a feature spec's paths replace the diff")
    p.set_defaults(func=cmd_checks)

    p = sub.add_parser("git", help="repository hygiene report")
    p.add_argument("--base", help="base ref (default: project.base_branch)")
    p.add_argument("--history", type=int, help="scan the last N commits instead of base..HEAD")
    p.add_argument("--spec", help="spec the commits belong to; checks its conventions.commit_ref footer")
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

    p = sub.add_parser("workspace", help="list the workspace's repos")
    p.set_defaults(func=cmd_workspace)

    p = sub.add_parser("context", help="agent-facing text by when it loads, with token estimates")
    p.set_defaults(func=cmd_context)

    p = sub.add_parser("spec-check", help="check a spec's structure")
    p.add_argument("spec", help="spec path or file name")
    p.set_defaults(func=cmd_spec_check)

    p = sub.add_parser("proof", help="proof of a spec's scenario from the running app")
    proof_sub = p.add_subparsers(dest="proof_command", required=True)
    q = proof_sub.add_parser("run", help="run the proof script for one scenario")
    q.add_argument("spec", help="spec path, slug, or tracker card id")
    q.add_argument("--scenario", required=True)
    q.set_defaults(func=cmd_proof_run)
    q = proof_sub.add_parser("finish", help="print the manifest, publish, and apply proof.keep")
    q.add_argument("spec", help="spec path, slug, or tracker card id")
    q.add_argument("--verdict", choices=["PASS", "FAIL", "INCOMPLETE"], required=True)
    q.add_argument("--tracker", choices=["ok", "failed"], help="outcome of the tracker event `proof`")
    q.set_defaults(func=cmd_proof_finish)

    p = sub.add_parser("features", help="every feature with its spec and newest verdict")
    p.add_argument("slug", nargs="?", help="one area (with its actions) or one action")
    p.set_defaults(func=cmd_features)

    p = sub.add_parser("findings", help="the ledger of confirmed findings across runs")
    findings_sub = p.add_subparsers(dest="findings_command", required=True)
    q = findings_sub.add_parser("record", help="match a report's confirmed findings against the ledger")
    q.add_argument("report", help="verify or audit report path")
    q.add_argument("--model", help="model of the reviewer that produced the findings")
    q.set_defaults(func=cmd_findings_record)
    q = findings_sub.add_parser("resolve", help="decide a finding recorded as possibly seen before")
    q.add_argument("id", help="the new finding, F-<n>")
    how = q.add_mutually_exclusive_group(required=True)
    how.add_argument("--same-as", help="the earlier finding it repeats: merge into it")
    how.add_argument("--distinct", action="store_true", help="a finding of its own")
    q.set_defaults(func=cmd_findings_resolve)
    q = findings_sub.add_parser("set", help="mark findings fixed, accepted, false-positive, or open")
    q.add_argument("ids", nargs="+", help="finding ids, F-<n>")
    q.add_argument("--status", choices=sorted(FINDING_STATUSES), required=True)
    q.add_argument("--reason", help="why (required for accepted and false-positive)")
    q.add_argument("--ref", help="commit or regression test (required for fixed)")
    q.set_defaults(func=cmd_findings_set)
    q = findings_sub.add_parser("show", help="open findings and, per scope, whether runs converge")
    q.add_argument("--scope", help="one scope (a report name without date), default all")
    q.set_defaults(func=cmd_findings_show)

    p = sub.add_parser("stats", help="loop health from verify reports")
    p.add_argument("--last", type=int, default=20, help="most recent specs to count")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("report-path", help="print the next free report path")
    p.add_argument("--kind", choices=["verify", "audit"], required=True)
    p.add_argument("--spec", help="verify: the spec the report is for")
    p.add_argument("--label", help="verify without a spec: a name (default: the branch); audit: the audited path")
    p.set_defaults(func=cmd_report_path)

    p = sub.add_parser("verdict", help="compute a verify report's verdict and fix its header")
    p.add_argument("report", help="the verify report")
    p.set_defaults(func=cmd_verdict)

    with guarded_output():
        args = parser.parse_args()
        repo.REPO_ARG = args.repo
        return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

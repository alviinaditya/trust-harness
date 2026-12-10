"""The ledger of confirmed findings across runs (findings subcommand)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

from .output import MAX_LISTED, die, one_line, say_result
from .repo import contained, harness_home, repo_root, workspace_of, workspace_repos
from .state import code_state


FINDING_ID = re.compile(r"F-\d+")


# A scan samples the code; absence from one run proves nothing. The ledger remembers every confirmed
# finding across runs, so a run's findings split into new, known, and regressed, decided findings
# (accepted, false-positive) stop coming back, and the runs of one scope show whether scanning converges.
FINDING_LINE = re.compile(r"^- \[(\w+)\] ([\w-]+/[\w-]+) (\S+?):(\d+)(?:-\d+)? — (.*?)(?: \[F-\d+ [^\]]*\])?$")


FINDING_TAG = re.compile(r" \[(F-\d+) [^\]]*\]$")


FINDING_STATUSES = {"open", "fixed", "accepted", "false-positive"}


SEVERITIES = ["blocker", "major", "minor", "nit"]


SEVERITY_TAG = re.compile(r"\[(?:" + "|".join(SEVERITIES) + r")\]")


def ledger_path(root: Path) -> Path:
    home = harness_home(root)
    return contained(home, home / "findings.json")


def load_ledger(root: Path) -> dict:
    path = ledger_path(root)
    if not path.exists():
        return {"findings": {}, "runs": []}
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        die(f"{path}: invalid JSON: {error}")
    for key, entry in ledger.get("findings", {}).items():
        if not FINDING_ID.fullmatch(key) or not FINDING_ID.fullmatch(str(entry.get("maybe") or "F-0")):
            die(f"{path}: finding id or maybe value is not F-<n>: {key}")
    for key, alias in ledger.get("merged", {}).items():
        if not isinstance(alias, dict):
            die(f"{path}: merged finding {key} is not an object")
        if not FINDING_ID.fullmatch(key) or not FINDING_ID.fullmatch(str(alias.get("into"))):
            die(f"{path}: merged id or into value is not F-<n>: {key}")
        if key in ledger.get("findings", {}):
            die(f"{path}: {key} is both a finding and a merged id")
        if not all(isinstance(alias.get(field), str) for field in ("rule", "path")):
            die(f"{path}: merged finding {key} needs a string rule and path")
    return ledger


def save_ledger(root: Path, ledger: dict) -> None:
    path = ledger_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def cited_file(root: Path, rel: str) -> tuple[str, Path | None, str]:
    """(path as the ledger keys it, the file, a warning) for a cited path.

    In a workspace a finding cites `<repo>:<path>`; a bare path is accepted when exactly one repo has it.
    """
    membership = workspace_of(root)
    if not membership:
        return rel, root / rel if (root / rel).is_file() else None, ""
    workspace, own = membership
    repos = workspace_repos(workspace)
    name, _, rest = rel.partition(":")
    if rest and name in repos:
        return rel, repos[name] / rest if (repos[name] / rest).is_file() else None, ""
    if own:
        return f"{own}:{rel}", root / rel if (root / rel).is_file() else None, ""
    hits = [(n, p / rel) for n, p in repos.items() if (p / rel).is_file()]
    if len(hits) == 1:
        return f"{hits[0][0]}:{rel}", hits[0][1], ""
    if hits:
        return rel, None, f"{rel} exists in {', '.join(n for n, _ in hits)}: cite it as <repo>:{rel}"
    return rel, (workspace / rel) if (workspace / rel).is_file() else None, ""


def file_line_hashes(path: Path | None) -> list[str]:
    """One hash per line, whitespace removed: a hash survives the line moving, not the line changing."""
    if not path:
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return [hashlib.sha256(t.encode()).hexdigest()[:12] if (t := re.sub(r"\s+", "", l)) else "" for l in lines]


def nearby_hashes(hashes: list[str], line: int, around: int) -> list[str]:
    """The cited line's hash first, then its neighbours: they absorb a reviewer citing a line or two off."""
    order = [line] + [line + d * s for d in range(1, around + 1) for s in (-1, 1)]
    return [hashes[n - 1] for n in order if 0 < n <= len(hashes)]


def scope_state(root: Path) -> str:
    """Code state of the repo, or of every repo in a workspace: overlap between runs means something only
    when both runs saw the same code."""
    membership = workspace_of(root)
    roots = [membership[0], *workspace_repos(membership[0]).values()] if membership else [root]
    return hashlib.sha256("".join(code_state(r) for r in roots).encode()).hexdigest()[:12]


def report_scope(report: Path) -> str:
    """Runs of the same scope share a name: the report name without its date and -<n> suffix."""
    return re.sub(r"-\d+$", "", re.sub(r"^\d{4}-\d{2}-\d{2}-", "", report.stem))


def classify(entry: dict, exact: bool) -> str:
    status = entry["status"]
    if status == "fixed":
        return "regressed" if exact else "possibly regressed"
    if status in ("accepted", "false-positive"):
        return status if exact else f"possibly {status}"
    return "known" if exact else "possibly known"


def cmd_findings_record(args: argparse.Namespace) -> int:
    root = repo_root()
    report = contained(harness_home(root), Path(args.report))
    if not report.is_file():
        die(f"report not found: {args.report}")
    ledger = load_ledger(root)
    earlier = next((run for run in ledger["runs"] if run["report"] == report.name), None)
    recorded = bool(earlier and earlier["found"])
    text = report.read_text(encoding="utf-8")
    match = re.search(r"^## Findings (?:\(confirmed\)|by area)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not match:
        die(f"{report.name}: no '## Findings (confirmed)' or '## Findings by area' section")
    # A line with a severity tag that is not a finding line would record as nothing and lock the report.
    malformed = [line for line in match.group(1).splitlines()
                 if SEVERITY_TAG.search(line) and not FINDING_LINE.match(line.strip())
                 and not line.startswith("Suppressed by the ledger:")]
    for line in malformed:
        print(f"MALFORMED {line.strip()}")
    if malformed:
        die(f"{report.name}: {len(malformed)} finding line(s) not in the format '- [severity] rule path:line — problem'")
    if recorded and not any(FINDING_LINE.match(line.strip()) and not FINDING_TAG.search(line.strip())
                            for line in match.group(1).splitlines()):
        print(f"RECORDED already: {report.name}")
        return 0
    findings = ledger["findings"]
    # Ids are never reused: reports cite them, and a merged finding's id stays retired.
    next_id = max(ledger.get("next_id", 1), max((int(k[2:]) for k in (*findings, *ledger.get("merged", {}))), default=0) + 1)
    today = time.strftime("%Y-%m-%d")
    kept, suppressed, found, tally = [], [], [], Counter()
    for line in match.group(1).splitlines():
        parsed = FINDING_LINE.match(line.strip())
        if recorded and (not parsed or FINDING_TAG.search(line.strip())):
            # Recorded before: only lines a fix round added are new; the rest stay as they are.
            if line.strip() != "None.":
                kept.append(line)
            continue
        if not parsed:
            if not line.startswith("Suppressed by the ledger:") and line.strip() != "None.":
                kept.append(line)
            continue
        severity, rule, rel, number, problem = parsed.groups()
        path, file, warning = cited_file(root, rel)
        if warning:
            print(f"WARN {warning}")
        hashes = file_line_hashes(file)
        nearby = nearby_hashes(hashes, int(number), around=3)
        digest = nearby[0] if nearby else ""
        same_place = [(k, e) for k, e in findings.items()
                      if e["rule"] == rule and e["path"] == path and not e.get("maybe")]
        known = {k: {e["line_hash"], *e.get("aliases", [])} - {""} for k, e in same_place}
        exact = next(((k, e) for k, e in same_place if digest in known[k]), None)
        # Not the same line, but maybe the same finding: cited a few lines off, or its old line was edited
        # away. Only a person or the triage can tell, so it stays apart until `findings resolve`.
        near = next(((k, e) for k, e in same_place if known[k] & set(nearby[1:])), None)
        gone = [(k, e) for k, e in same_place if not known[k] & set(hashes)]
        hit = near or (gone[-1] if gone else None)
        if exact and exact[1]["status"] in ("accepted", "false-positive"):
            key, entry = exact
            entry["last_seen"] = today
            found.append(key)
            suppressed.append(f"{key} {entry['status']} ({entry['reason']})")
            tally["suppressed"] += 1
            print(f"SUPPRESSED {key} {entry['status']}: {one_line(rule)} {one_line(path)} — {one_line(entry['reason'])}")
            continue
        if exact:
            key, entry = exact
            label = classify(entry, True)
            if entry["status"] == "fixed":
                entry["status"], entry["fixed_ref"] = "open", ""
            tally[label] += 1
        else:
            key = f"F-{next_id}"
            next_id += 1
            entry = findings[key] = {"rule": rule, "path": path, "line_hash": digest, "severity": severity,
                                     "title": problem.split(" Fix:", 1)[0][:120], "status": "open",
                                     "reason": "", "fixed_ref": "", "first_seen": today, "report": report.name,
                                     "maybe": hit[0] if hit else ""}
            label = f"new, {classify(hit[1], False)} {hit[0]}" if hit else "new"
            tally["possibly" if hit else "new"] += 1
        entry["last_seen"] = today
        found.append(key)
        kept.append(FINDING_TAG.sub("", line.rstrip()) + f" [{key} {label}]")
        print(f"{label.split(',')[0].upper()} {key} [{severity}] {one_line(rule)} {one_line(path)}" + (f" ({label})" if "," in label else ""))
    if not any(FINDING_LINE.match(line.strip()) for line in kept):
        kept.insert(0, "None.")
    if suppressed:
        kept.append(f"\nSuppressed by the ledger: {', '.join(suppressed)}")
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept).strip())
    report.write_text(text[:match.start(1)] + body + "\n\n" + text[match.end(1):].lstrip("\n"), encoding="utf-8")
    ledger["next_id"] = next_id
    if recorded:
        earlier["found"] += [key for key in dict.fromkeys(found) if key not in earlier["found"]]
    elif earlier:  # recorded as empty, e.g. by a version that dropped lines it could not read: fill that run in
        earlier.update(found=found, model=args.model or "")
    else:
        ledger["runs"].append({"report": report.name, "scope": report_scope(report), "date": today,
                               "model": args.model or "", "state": scope_state(root), "found": found})
    save_ledger(root, ledger)
    print(f"RECORDED {len(found)} finding(s): {tally['new']} new, {tally['possibly']} possibly seen before, "
          f"{tally['known']} known, {tally['regressed']} regressed, {tally['suppressed']} suppressed (they don't count toward the verdict)")
    if tally["possibly"]:
        say_result("NEXT resolve each 'possibly' finding: findings resolve <new id> --same-as <old id>, or --distinct")
    return 0


def cmd_findings_resolve(args: argparse.Namespace) -> int:
    root = repo_root()
    if not FINDING_ID.fullmatch(args.id):
        die(f"{args.id}: not a finding id, F-<n>")
    ledger = load_ledger(root)
    findings = ledger["findings"]
    entry = findings.get(args.id)
    if not entry:
        die(f"unknown finding {args.id}")
    if args.same_as is not None and not FINDING_ID.fullmatch(args.same_as):
        die(f"--same-as {args.same_as}: not a finding id, F-<n>")
    if args.distinct:
        entry["maybe"] = ""
        print(f"DISTINCT {args.id} stays a finding of its own")
    else:
        target = findings.get(args.same_as)
        if not target or args.same_as == args.id:
            die(f"--same-as {args.same_as}: not another finding in the ledger")
        del findings[args.id]
        ledger.setdefault("merged", {})[args.id] = {"into": args.same_as, "rule": entry["rule"], "path": entry["path"]}
        target["last_seen"] = entry["last_seen"]
        target["aliases"] = sorted({*target.get("aliases", []), entry["line_hash"], *entry.get("aliases", [])} - {"", target["line_hash"]})
        for run in ledger["runs"]:
            run["found"] = list(dict.fromkeys(args.same_as if k == args.id else k for k in run["found"]))
        print(f"MERGED {args.id} into {args.same_as} ({target['status']})")
        if target["status"] in ("accepted", "false-positive"):
            say_result(f"NEXT {args.same_as} is {target['status']}: a line merged into it no longer counts, the verdict follows the alias")
        elif target["status"] == "fixed":
            target["status"], target["fixed_ref"] = "open", ""
            print(f"REGRESSED {args.same_as}: it was fixed and is back")
    save_ledger(root, ledger)
    return 0


def cmd_findings_set(args: argparse.Namespace) -> int:
    root = repo_root()
    ledger = load_ledger(root)
    if args.status in ("accepted", "false-positive") and not args.reason:
        die(f"{args.status} needs --reason: the next reader must see why it is not a bug")
    if args.status == "fixed" and not args.ref:
        die("fixed needs --ref: the commit or the regression test that proves the fix")
    for key in args.ids:
        entry = ledger["findings"].get(key)
        if not entry:
            die(f"unknown finding {key}")
        entry["status"] = args.status
        entry["reason"] = args.reason or entry["reason"]
        entry["fixed_ref"] = args.ref or ""
        print(f"SET {key} {args.status}: {one_line(entry['rule'])} {one_line(entry['path'])}")
    save_ledger(root, ledger)
    return 0


def cmd_findings_show(args: argparse.Namespace) -> int:
    root = repo_root()
    ledger = load_ledger(root)
    findings = ledger["findings"]
    by_status = Counter(e["status"] for e in findings.values())
    open_by_severity = Counter(e["severity"] for e in findings.values() if e["status"] == "open")
    print(f"LEDGER {len(findings)} finding(s): " + ", ".join(f"{by_status[s]} {s}" for s in sorted(FINDING_STATUSES)))
    print("OPEN " + ", ".join(f"{open_by_severity[s]} {s}" for s in SEVERITIES if open_by_severity[s]) if by_status["open"] else "OPEN none")
    serious = [(k, e) for k, e in findings.items() if e["status"] == "open" and e["severity"] in ("blocker", "major")]
    for key, entry in sorted(serious, key=lambda kv: SEVERITIES.index(kv[1]["severity"]))[:MAX_LISTED]:
        maybe = f" (possibly {entry['maybe']})" if entry.get("maybe") else ""
        print(f"  {key} [{entry['severity']}] {one_line(entry['rule'])} {one_line(entry['path'])}{maybe} — {one_line(entry['title'])}")
    scopes: dict[str, list[dict]] = {}
    for run in ledger["runs"]:
        scopes.setdefault(run["scope"], []).append(run)

    def first_found(run: dict) -> list[dict]:
        return [findings[k] for k in run["found"] if k in findings and findings[k]["report"] == run["report"]]

    for scope, runs in scopes.items():
        if args.scope and scope != args.scope:
            continue
        last = runs[-5:]
        serious_new = [sum(1 for e in first_found(r) if e["severity"] in ("blocker", "major") and not e.get("maybe"))
                       for r in last]
        pending = sorted({k for r in runs[-2:] for k in r["found"]
                          if k in findings and findings[k].get("maybe") and findings[k]["report"] == r["report"]})
        print(f"SCOPE {one_line(scope)}: {len(runs)} run(s); new blocker+major per run, oldest first: "
              + " ".join(str(n) for n in serious_new))
        if len(runs) < 2:
            say_result("  CONVERGED unknown: needs 2 runs")
            continue
        one, two = set(runs[-2]["found"]), set(runs[-1]["found"])
        both = len(one & two)
        same_code = runs[-2].get("state") and runs[-2]["state"] == runs[-1].get("state")
        if not same_code:
            print("  ESTIMATE none: the code changed between the last two runs, so their overlap says nothing about coverage")
        else:
            print(f"  REDISCOVERY {len(two) - len(first_found(runs[-1]))}/{len(two)} of the last run's findings were seen before")
            if both:
                estimate = round(len(one) * len(two) / both)
                print(f"  ESTIMATE ~{estimate} issue(s) of the kinds these runs find; ~{max(estimate - len(one | two), 0)} not found yet")
            elif one and two:
                print("  ESTIMATE none: the last two runs share no finding, so most issues are still unfound")
        if pending:
            say_result(f"  NOT CONVERGED: resolve the findings that are possibly seen before first ({', '.join(pending)})")
        elif serious_new[-2:] == [0, 0]:
            say_result("  CONVERGED: the last 2 runs found no new blocker or major")
        else:
            say_result("  NOT CONVERGED: fix the open findings by class (rule, test, every copy) before the next run")
    return 0

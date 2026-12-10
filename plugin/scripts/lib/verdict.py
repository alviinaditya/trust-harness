"""A verify report's verdict from its ACs, checks, skips and findings (verdict subcommand)."""

from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

from .findings import FINDING_LINE, FINDING_TAG, SEVERITIES, cited_file, load_ledger
from .output import die, say_result
from .repo import contained, harness_home, load_config, repo_root, soft_config, workspace_of
from .specs import AC_METHOD, AC_ROW, REPORT_VERDICT, ac_blocks, lookup_spec, report_sections, spec_slug
from .state import load_timing, save_timing


CHECKS_RESULT = re.compile(r"^(?:([\w.-]+) )?checks: RESULT (PASS|FAIL)", re.M)


CHECKS_INLINE = re.compile(r"checks: RESULT (?:PASS|FAIL)")


ONLY_BLOCKING = re.compile(r"(\S+) \(--only, blocking\)")


RESOLVED_STATUSES = {"fixed", "accepted", "false-positive"}


def evidence_line(acs: list[tuple[str, str]], spec_text: str) -> str:
    """Counts of the report's PASS ACs by the kind of evidence their spec method gives."""
    methods = {b.split(":", 1)[0]: m.group(1) for b in ac_blocks(spec_text)
               if (m := AC_METHOD.search(b))}
    kinds = [methods.get(ac, "unknown") for ac, verdict in acs if verdict == "PASS"]
    executed = sum(k in ("test", "command", "proof") for k in kinds)
    line = f"{executed} executed (test/command/proof), {kinds.count('review')} judged (review), {kinds.count('manual')} manual"
    return line + (f", {kinds.count('unknown')} unknown" if "unknown" in kinds else "")


def live_finding(findings: dict, merged: dict, tag: str) -> dict:
    """The live finding a merged id points to, following chains; a loop or a missing target dies."""
    seen = [tag]
    while True:
        target = merged[seen[-1]]["into"]
        if target in findings:
            return findings[target]
        if target in seen or target not in merged:
            die(f"merged finding {tag} points to {target}, which is "
                + ("part of an alias loop" if target in seen else "not in the ledger") + f" (chain: {' -> '.join([*seen, target])})")
        seen.append(target)


def cmd_verdict(args: argparse.Namespace) -> int:
    root = repo_root()
    report = contained(harness_home(root), Path(args.report))
    if not report.is_file():
        die(f"report not found: {args.report}")
    text = report.read_bytes().decode("utf-8")
    header = REPORT_VERDICT.search(text)
    if not header:
        die(f"{report.name}: no 'Verdict: **PASS|FAIL|INCOMPLETE**' line")
    config = soft_config(root, args.config) if workspace_of(root) else load_config(root, args.config)
    fail_on = config.get("verify", {}).get("fail_on", "major")
    if fail_on not in SEVERITIES:
        die(f"verify.fail_on must be one of {SEVERITIES}, got '{fail_on}'")
    ledger = load_ledger(root)
    findings, merged = ledger["findings"], ledger.get("merged", {})
    failing, incomplete = [], []
    sections = report_sections(text)
    # Gate results are per key (the repo prefix, "" without one): Gates sets them, then each fix round, oldest
    # to newest, overrides only the keys it has lines for. A gate line must stand on its own line: one
    # written mid-sentence fails closed instead of being skipped.
    gates = sections.get("gates", "")
    if not CHECKS_RESULT.search(gates):
        incomplete.append("## Gates has no 'checks: RESULT <PASS|FAIL>' line on its own line")
    fix_rounds = [body for title, body in sections.items() if title.startswith("fix round")]
    results = {}
    for body in [gates, *fix_rounds]:
        lines = CHECKS_RESULT.findall(body)
        if len(CHECKS_INLINE.findall(body)) > len(lines):
            incomplete.append(f"{'## Gates' if body is gates else 'a fix round'} has 'checks: RESULT' inside a sentence: "
                              "the line must stand on its own")
        section = {}
        for key, result in lines:
            section[key] = "FAIL" if "FAIL" in (result, section.get(key)) else "PASS"
        results.update(section)
    failing += [f"{key} checks: RESULT FAIL".strip() for key, result in results.items() if result == "FAIL"]
    acs = AC_ROW.findall(text)
    failing += [f"{ac} is FAIL" for ac, verdict in acs if verdict == "FAIL"]
    for line in sections.get("findings (confirmed)", "").splitlines():
        found = FINDING_LINE.match(line.strip())
        if not found:
            continue
        severity = found.group(1)
        if severity not in SEVERITIES:
            die(f"{report.name}: unknown severity '{severity}' in: {line.strip()}")
        ref = FINDING_TAG.search(line.strip())
        entry = findings.get(ref.group(1), {}) if ref else {}
        own = entry
        if ref and ref.group(1) in merged:
            # A merged finding's line is matched on its own rule and path; its status is the live finding's.
            own = merged[ref.group(1)]
            entry = live_finding(findings, merged, ref.group(1))
        if (entry.get("status") in RESOLVED_STATUSES and own["rule"] == found.group(2)
                and own["path"] == cited_file(root, found.group(3))[0]):
            continue
        if SEVERITIES.index(severity) <= SEVERITIES.index(fail_on):
            failing.append(f"[{severity}] {found.group(2)} {found.group(3)}:{found.group(4)} is at or above fail_on {fail_on}"
                           + (f" ({ref.group(1)})" if ref else ""))
    incomplete += [f"{ac} is UNVERIFIED" for ac, verdict in acs if verdict == "UNVERIFIED"]
    incomplete += [f"{step} was skipped by --only (blocking)" for step in ONLY_BLOCKING.findall(gates)]
    verdict = "FAIL" if failing else "INCOMPLETE" if incomplete else "PASS"
    spec = re.search(r"^Spec: `([^`]+)`", text, re.M)
    spec_path = lookup_spec(root, spec.group(1)) if spec else None
    timing = load_timing(root) if spec_path else {}
    say_result(f"VERDICT {verdict}")
    for reason in failing or incomplete:
        say_result(f"REASON {reason}")
    old = header.group(1)
    start, end = header.span(1)
    new_text = text[:start] + verdict + text[end:]
    # Evidence sits directly below the Verdict line, in the file's line ending; an existing one is replaced,
    # or removed when the report has no spec. A named spec that cannot be found leaves the line alone.
    evidence = None
    if spec_path:
        evidence = evidence_line(acs, spec_path.read_text(encoding="utf-8"))
        say_result(f"EVIDENCE {evidence}")
    elif spec:
        print(f"WARN spec not found: {spec.group(1)}; no Evidence line")
    # Wall time follows Evidence: minutes from the spec's open start to now. Without a start, a line a
    # PASS report already has stays (a forced rerun after the start closed).
    wall = None
    if spec_path:
        slug = spec_slug(spec_path)
        started = timing.get(slug, {}).get("started")
        if started is None:
            print(f"WARN no start time for {spec_path.name}")
        else:
            wall = f"Wall time: {max(1, round((time.time() - started) / 60))} min"
            if verdict == "PASS":
                del timing[slug]
                save_timing(root, timing)
    if spec_path or not spec:
        new_text = re.sub(r"(^Verdict[^\n]*?)(\r?\n)(?:Evidence: [^\n]*\n)?(Wall time: [^\n]*\n)?",
                          lambda m: f"{m[1]}{m[2]}" + (f"Evidence: {evidence}{m[2]}" if evidence else "")
                          + (f"{wall}{m[2]}" if wall else m[3] or "" if old == "PASS" else ""),
                          new_text, count=1, flags=re.M)
    if new_text != text:
        report.write_bytes(new_text.encode("utf-8"))
    if old != verdict:
        print(f"CHANGED {old} -> {verdict}")
    return 0 if verdict == "PASS" else 1

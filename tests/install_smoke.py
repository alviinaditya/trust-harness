#!/usr/bin/env python3
"""Smoke test of the installed plugin: python3 tests/install_smoke.py (needs the claude CLI, no model).

Installs the plugin into a temporary Claude config dir, then runs the installed scripts against
examples/sample-app in a throwaway git repo: each harness feature gets a stage that plants a violation,
asserts it is caught, removes it, and asserts the result is clean again. Review and agent steps need a
model, so the smoke only checks that `scope` lists them. Nothing outside the temp dir is touched: the
Claude config dir and the trust store (XDG_STATE_HOME) both live inside it, and it is removed at the end.
Exit 0 and SMOKE PASS on success, 1 and SMOKE FAIL <what> on a failed assertion, 2 without claude.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-app"
SPEC = ".harness/specs/2026-01-01-notes-search.md"
FEATURE_SPEC = ".harness/specs/2026-01-01-notes-add.md"
GIT = ["git", "-c", "user.name=smoke", "-c", "user.email=smoke@example.com"]


class SmokeFail(Exception):
    pass


def run(cmd: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
    try:
        result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=300,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise SmokeFail(f"{' '.join(cmd)} timed out after 300 s") from None
    return result.returncode, result.stdout + result.stderr


def expect(ok: bool, what: str, output: str = "") -> None:
    if not ok:
        tail = "\n".join(output.strip().splitlines()[-15:])
        raise SmokeFail(what + (f"\n{tail}" if tail else ""))


def has(pattern: str, output: str) -> bool:
    return re.search(pattern, output, re.M) is not None


class Sandbox:
    """The installed plugin plus a throwaway git repo holding a copy of the sample app."""

    def __init__(self, tmp: Path, harness: Path, plugin: Path, env: dict[str, str]) -> None:
        self.harness, self.plugin, self.env = harness, plugin, env
        self.trust = harness.with_name("trust.py")
        self.app = tmp / "app"
        self.cli, self.store = self.app / "notes" / "cli.py", self.app / "notes" / "store.py"
        self.features_doc = self.app / "docs" / "features.md"

    def git(self, *args: str) -> None:
        code, out = run([*GIT, *args], self.app, self.env)
        expect(code == 0, f"git {' '.join(args)} failed", out)

    def reset(self) -> None:
        self.git("checkout", "--", ".")
        self.git("clean", "-fdq")

    def harness_cmd(self, *args: str) -> tuple[int, str]:
        return run(["python3", str(self.harness), *args], self.app, self.env)

    def state(self) -> str:
        code, out = self.harness_cmd("scope", "--spec", SPEC)
        found = re.search(r"^STATE (\S+)", out, re.M)
        expect(code == 0 and found is not None, "scope --spec printed no STATE", out)
        return found.group(1)


def stage_install(tmp: Path, env: dict[str, str]) -> Sandbox:
    for step in (["marketplace", "add", str(REPO)], ["install", "trust-harness@owsem.id"]):
        code, out = run(["claude", "plugin", *step], tmp, env)
        expect(code == 0, f"claude plugin {step[0]} exited {code}", out)
    scripts = list((tmp / "claude" / "plugins" / "cache").glob("*/trust-harness/*/scripts/harness.py"))
    expect(len(scripts) == 1, f"expected one installed harness.py, found {len(scripts)}")
    harness, plugin = scripts[0], scripts[0].parents[1]
    resolved = plugin.resolve()
    expect(resolved != REPO and REPO not in resolved.parents, f"installed plugin {resolved} is inside the repo")
    shipped = [p for p in resolved.rglob("*") if {"examples", "tests"} & set(p.relative_to(resolved).parts)]
    expect(not shipped, f"the installed plugin contains examples/ or tests/ files: {shipped[:3]}")
    sb = Sandbox(tmp, harness, plugin, env)
    shutil.copytree(SAMPLE, sb.app, ignore=shutil.ignore_patterns("harness", "__pycache__"))
    (sb.app / ".harness" / "specs").mkdir(parents=True)
    shutil.copy(SAMPLE / "harness" / "config.toml", sb.app / ".harness" / "config.toml")
    shutil.copy(SAMPLE / "harness" / "spec.md", sb.app / SPEC)
    shutil.copy(SAMPLE / "harness" / "feature-notes-add.md", sb.app / FEATURE_SPEC)
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "chore: sample"]):
        sb.git(*args)
    (sb.app / ".git" / "info" / "exclude").write_text(".harness/\n__pycache__/\n")
    print("SMOKE install ok")
    return sb


def stage_state_stable(sb: Sandbox) -> None:
    before = sb.state()
    (sb.plugin / ".orphaned_at").write_text("0")
    (sb.plugin / ".in_use").mkdir()
    (sb.plugin / ".in_use" / str(os.getpid())).write_text("")
    expect(sb.state() == before, "STATE changed after Claude Code wrote .orphaned_at and .in_use into the plugin")
    probe = sb.plugin / "references" / "smoke.md"
    probe.parent.mkdir(exist_ok=True)
    probe.write_text("smoke\n")
    try:
        expect(sb.state() != before, "STATE did not change when a file was added to the installed plugin")
    finally:
        probe.unlink()
    print("SMOKE state-stable ok")


def stage_untrusted(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("checks", "--all")
    expect(code != 0 and "UNTRUSTED" in out and "RESULT PASS" not in out,
           "checks ran or passed before the commands were trusted", out)
    print("SMOKE untrusted ok")


def stage_trusted_checks(sb: Sandbox) -> None:
    root = sb.app.resolve()
    code, out = run(["python3", str(sb.trust), str(root)], sb.app, sb.env)
    line = next((l for l in out.splitlines() if l.startswith("NEXT run yourself: ! ")), None)
    expect(line is not None, "trust.py printed no NEXT run yourself line", out)
    token = shlex.split(line.removeprefix("NEXT run yourself: ! "))[-1]
    expect(re.fullmatch(r"[0-9a-f]{32}", token) is not None, "trust.py token is not 32 hex chars", out)
    code, out = run(["python3", str(sb.trust), str(root), token], sb.app, sb.env)
    expect(code == 0, f"trust.py with the token exited {code}", out)
    code, out = sb.harness_cmd("checks", "--all")
    expect(code == 0 and "RESULT PASS" in out, "checks did not pass after trusting", out)
    print("SMOKE trusted-checks ok")


def stage_steps(sb: Sandbox) -> None:
    cli = sb.cli
    cli.write_text(cli.read_text() + "# build\n")
    code, out = sb.harness_cmd("checks", "--on", "build")
    expect(code == 0 and has(r"^PASS compile", out) and has(r"^PASS no-raw-io", out)
           and not has(r"^(PASS|WARN|FAIL) (test|todo-markers|e2e)\b", out),
           "checks --on build did not run just the build steps", out)
    cli.write_text(cli.read_text() + "def broken(:\n")
    code, out = sb.harness_cmd("checks", "--on", "build")
    expect(code != 0 and has(r"^FAIL compile", out), "a syntax error in the changed file did not fail compile ({files})", out)
    sb.reset()
    cli.write_text(cli.read_text() + "# TODO later\n")
    code, out = sb.harness_cmd("checks", "--on", "verify")
    expect(code == 0 and has(r"^WARN todo-markers", out) and has(r"^RESULT PASS", out),
           "a failing non-blocking step did not warn while checks passed", out)
    expect(not has(r"^(PASS|WARN|FAIL) e2e", out), "the optional e2e step ran without being chosen", out)
    code, out = sb.harness_cmd("scope", "--on", "verify")
    expect(has(r"^  SKIPPED e2e \(optional, not chosen\)", out), "scope did not skip the optional step", out)
    expect(has(r"^  \[review\] docs-match-code \(blocking\)", out) and has(r"^  \[agent\] security \(advisory\)", out),
           "scope did not list the review and agent steps", out)
    code, out = sb.harness_cmd("scope", "--on", "verify", "--spec", SPEC)
    expect(has(r"^  \[command\] e2e ", out) and not has(r"^  SKIPPED e2e", out),
           "the spec's steps: did not choose the optional step", out)
    code, out = sb.harness_cmd("checks", "--on", "verify", "--with", "e2e")
    expect(code == 0 and has(r"^PASS e2e", out), "--with did not run the optional step", out)
    sb.reset()
    sb.features_doc.write_text(sb.features_doc.read_text() + "\n")
    code, out = sb.harness_cmd("checks", "--on", "verify")
    expect(code == 0 and has(r"^PASS test", out) and not has(r"^(PASS|WARN|FAIL) (compile|no-raw-io|todo-markers)", out),
           "steps whose paths match no changed file were not skipped", out)
    sb.reset()
    print("SMOKE steps ok")


def stage_invariant(sb: Sandbox) -> None:
    (sb.app / "notes" / "export.py").write_text("def dump(path):\n    return open(path).read()\n")
    code, out = sb.harness_cmd("checks", "--on", "verify")
    expect(code != 0 and has(r"^FAIL no-raw-io .*invariant INV-1 broken", out) and has(r"^RESULT FAIL: no-raw-io", out),
           "a raw file access outside notes/store.py did not fail checks naming INV-1", out)
    sb.reset()
    code, out = sb.harness_cmd("checks", "--all")
    expect(code == 0 and has(r"^RESULT PASS", out), "checks still failed after the raw file access was removed", out)
    code, out = sb.harness_cmd("scope", "--all")
    expect(has(r"^  INV-1 step no-raw-io", out), "scope did not list INV-1 with its check step", out)
    print("SMOKE invariant ok")


def stage_conventions(sb: Sandbox) -> None:
    (sb.app / "notes" / "BadName.py").write_text("X = 1\n")
    code, out = sb.harness_cmd("naming")
    expect(has(r"^RESULT WARN", out) and "notes/BadName.py" in out, "naming did not flag a badly named file", out)
    sb.reset()
    code, out = sb.harness_cmd("naming", "--all")
    expect(code == 0 and has(r"^RESULT PASS", out), "naming still flagged the sample after the file was removed", out)
    code, out = sb.harness_cmd("spec-check", SPEC)
    expect(code == 0 and has(r"^SPEC ", out) and has(r"^COMMIT FOOTER Refs: NOTE-1$", out),
           "spec-check did not print the SPEC and COMMIT FOOTER lines", out)
    sb.git("checkout", "-q", "-b", "Feature_X")
    sb.features_doc.write_text(sb.features_doc.read_text() + "\nMatching is a substring match.\n")
    sb.git("commit", "-q", "-a", "-m", "Add stuff")
    code, out = sb.harness_cmd("git", "--spec", SPEC)
    for problem in ("commit subjects not matching conventions.commit_pattern", "commits without the footer 'Refs: NOTE-1'",
                    "branch names not matching conventions.branch_pattern"):
        expect(has(rf"^WARN {re.escape(problem)}", out), f"git --spec did not flag: {problem}", out)
    sb.git("branch", "-m", "feat/notes-search")
    sb.git("commit", "-q", "--amend", "-m", "docs: note substring matching", "-m", "Refs: NOTE-1")
    for cmd in (("git", "--spec", SPEC), ("naming",)):
        code, out = sb.harness_cmd(*cmd)
        expect(code == 0 and has(r"^RESULT PASS", out), f"{cmd[0]} flagged a conforming branch and commit", out)
    print("SMOKE conventions ok")


def stage_features(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("features")
    expect(code == 0 and has(r"^FEATURES 3 to verify \(2 area\(s\) split into actions\)", out), "features did not count the sample's features", out)
    for row in (r"  SPEC +capture: Capture notes", r"    SPEC +notes-add: Add a note", r"    NONE +notes-list: List notes",
                r"  NONE +search: Search notes", r"    NONE +notes-find: Find notes by word"):
        expect(has(rf"^{row}", out), f"features has no row matching {row!r}", out)
    code, out = sb.harness_cmd("features", "notes-add")
    expect(has(r"^    SPEC +notes-add:", out) and "notes-find" not in out, "features <slug> did not narrow to one action", out)
    print("SMOKE features ok")


def stage_proof(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("proof", "run", "--scenario", "add-and-list", SPEC)
    expect(code == 0 and has(r"^PROOF add-and-list PASS", out) and has(r"^  transcript\.txt \d+ B sha256:[0-9a-f]{16}$", out),
           "proof run did not pass and list the transcript", out)
    transcript = sb.app / ".harness" / "proof" / "notes-search" / "add-and-list" / "transcript.txt"
    expect(transcript.read_text() == "added note 1\nadded note 2\n1. buy milk\n2. call Ada\n", "proof transcript has the wrong text")
    code, out = sb.harness_cmd("proof", "run", "--scenario", "nope", SPEC)
    expect(code != 0 and has(r"^PROOF nope FAIL", out) and "unknown scenario: nope" in out, "proof run did not fail an unknown scenario", out)
    code, out = sb.harness_cmd("proof", "finish", "--verdict", "PASS", SPEC)
    expect(code == 0 and has(r"^MANIFEST ", out) and has(r"^  add-and-list/transcript\.txt ", out) and has(r"^KEPT ", out),
           "proof finish did not print the manifest and keep the files", out)
    print("SMOKE proof ok")


def write_report(sb: Sandbox, findings: str) -> Path:
    code, out = sb.harness_cmd("report-path", "--kind", "verify", "--spec", SPEC)
    expect(code == 0, "report-path failed", out)
    path = Path(out.strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# Verify: Notes search\n\n"
        f"Verdict: **INCOMPLETE** · Base: `main` · Head: `smoke` · State: `{sb.state()}` · Date: 2026-01-01\n"
        f"Spec: `{SPEC}`\n\n"
        "## Acceptance criteria\n| AC | Verdict | Evidence |\n|---|---|---|\n"
        "| AC-1 | PASS | test test_cli.py::CliTest.test_find_ignores_case passed |\n"
        "| AC-2 | PASS | test test_cli.py::CliTest.test_find_prints_nothing_without_match passed |\n\n"
        "## Gates\nchecks: RESULT PASS (test, e2e)\n\n"
        f"## Findings (confirmed)\n{findings}\n")
    return path


def finding(sb: Sandbox, path: Path, text: str, rule: str, problem: str) -> str:
    line = next(n for n, content in enumerate(path.read_text().splitlines(), 1) if text in content)
    return f"- [major] {rule} {path.relative_to(sb.app)}:{line} — {problem}. Fix: handle it.\n"


def stage_findings(sb: Sandbox) -> None:
    first = write_report(sb, finding(sb, sb.store, "return json.loads", "practice/P2", "load() raises on a corrupt file"))
    code, out = sb.harness_cmd("findings", "record", str(first))
    expect(code == 0 and has(r"^NEW F-1 \[major\] practice/P2 notes/store.py", out) and "[F-1 new]" in first.read_text(),
           "findings record did not record the finding as new", out)
    repeat = write_report(sb, finding(sb, sb.store, "if not path.exists()", "practice/P2", "load() raises on a corrupt file"))
    code, out = sb.harness_cmd("findings", "record", str(repeat))
    expect(code == 0 and has(r"^NEW F-2 .*possibly known F-1", out) and has(r"^NEXT resolve each 'possibly' finding", out),
           "findings record did not offer the repeat as possibly seen", out)
    code, out = sb.harness_cmd("findings", "resolve", "F-2", "--same-as", "F-1")
    expect(code == 0 and has(r"^MERGED F-2 into F-1 \(open\)", out), "findings resolve --same-as did not merge", out)
    code, out = sb.harness_cmd("findings", "show")
    expect(has(r"^LEDGER 1 finding\(s\): .*1 open", out) and has(r"^  F-1 \[major\] practice/P2 notes/store.py", out),
           "findings show did not list the merged open finding", out)
    code, out = sb.harness_cmd("findings", "set", "F-1", "--status", "fixed", "--ref", "smoke")
    expect(code == 0 and has(r"^SET F-1 fixed", out), "findings set did not close the finding", out)
    code, out = sb.harness_cmd("findings", "show")
    expect(has(r"^LEDGER 1 finding\(s\): .*1 fixed, 0 open", out) and has(r"^OPEN none", out),
           "findings show still reports the fixed finding as open", out)
    code, out = sb.harness_cmd("stats")
    expect(code == 0 and has(r"^STATS 1 spec\(s\), 2 verify report\(s\)", out), "stats did not count the two reports", out)
    print("SMOKE findings ok")


def stage_verdict(sb: Sandbox) -> None:
    report = write_report(sb, finding(sb, sb.cli, "store.add(", "practice/P1", "a --file in a missing folder ends in a traceback"))
    code, out = sb.harness_cmd("findings", "record", str(report))
    found = re.search(r"^NEW (F-\d+) \[major\] practice/P1", out, re.M)
    expect(code == 0 and found is not None, "findings record did not record the new major finding", out)
    code, out = sb.harness_cmd("verdict", str(report))
    expect(has(r"^VERDICT FAIL", out) and "**FAIL**" in report.read_text(), "an open major finding did not give VERDICT FAIL", out)
    code, out = sb.harness_cmd("findings", "set", found.group(1), "--status", "fixed", "--ref", "smoke")
    expect(code == 0, "findings set did not close the second finding", out)
    with report.open("a") as handle:
        handle.write("\n## Fix round 1\nThe CLI prints one error line.\nchecks: RESULT PASS (test)\n")
    code, out = sb.harness_cmd("verdict", str(report))
    expect(has(r"^VERDICT PASS", out) and has(r"^Wall time: \d+ min", report.read_text()),
           "the fixed finding and fix round did not give VERDICT PASS with a Wall time line", out)
    code, out = sb.harness_cmd("stats")
    expect(has(r"^WALL TIME to verified: median", out), "stats printed no wall time after the PASS", out)
    print("SMOKE verdict ok")


def stage_verified(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("scope", "--spec", SPEC)
    expect(has(r"^VERIFIED ", out), "scope --spec did not print VERIFIED after a PASS verdict", out)
    print("SMOKE verified ok")


def smoke(tmp: Path) -> None:
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp / "claude"), "XDG_STATE_HOME": str(tmp / "state"),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    sb = stage_install(tmp, env)
    for stage in (stage_state_stable, stage_untrusted, stage_trusted_checks, stage_steps, stage_invariant,
                  stage_conventions, stage_features, stage_proof, stage_findings, stage_verdict, stage_verified):
        stage(sb)


def main() -> int:
    if shutil.which("claude") is None:
        print("SMOKE needs the claude CLI on PATH", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="install-smoke-"))
    print(f"SMOKE temp {tmp}")
    try:
        smoke(tmp)
    except SmokeFail as error:
        print(f"SMOKE FAIL {error}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("SMOKE PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

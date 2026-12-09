#!/usr/bin/env python3
"""Smoke test of the installed plugin: python3 tests/install_smoke.py (needs the claude CLI, no model).

Installs the plugin into a temporary Claude config dir, then runs the installed scripts against
examples/sample-app in a throwaway git repo. Nothing outside the temp dir is touched: the Claude
config dir and the trust store (XDG_STATE_HOME) both live inside it, and it is removed at the end.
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
SPEC = ".harness/specs/2026-01-01-sample.md"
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


def smoke(tmp: Path) -> None:
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp / "claude"), "XDG_STATE_HOME": str(tmp / "state"),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for step in (["marketplace", "add", str(REPO)], ["install", "trust-harness@owsem.id"]):
        code, out = run(["claude", "plugin", *step], tmp, env)
        expect(code == 0, f"claude plugin {step[0]} exited {code}", out)
    print("SMOKE install ok")

    scripts = list((tmp / "claude" / "plugins" / "cache").glob("*/trust-harness/*/scripts/harness.py"))
    expect(len(scripts) == 1, f"expected one installed harness.py, found {len(scripts)}")
    harness, plugin = scripts[0], scripts[0].parents[1]
    resolved = plugin.resolve()
    expect(resolved != REPO and REPO not in resolved.parents, f"installed plugin {resolved} is inside the repo")
    trust = harness.with_name("trust.py")

    app = tmp / "app"
    shutil.copytree(SAMPLE, app, ignore=shutil.ignore_patterns("harness", "__pycache__"))
    (app / ".harness" / "specs").mkdir(parents=True)
    shutil.copy(SAMPLE / "harness" / "config.toml", app / ".harness" / "config.toml")
    shutil.copy(SAMPLE / "harness" / "spec.md", app / SPEC)
    for cmd in (["git", "init", "-q", "-b", "main"], ["git", "add", "."], [*GIT, "commit", "-q", "-m", "chore: sample"]):
        code, out = run(cmd, app, env)
        expect(code == 0, f"{' '.join(cmd)} failed", out)
    (app / ".git" / "info" / "exclude").write_text(".harness/\n")

    def harness_cmd(*args: str) -> tuple[int, str]:
        return run(["python3", str(harness), *args], app, env)

    def state() -> str:
        code, out = harness_cmd("scope", "--spec", SPEC)
        found = re.search(r"^STATE (\S+)", out, re.M)
        expect(code == 0 and found is not None, "scope --spec printed no STATE", out)
        return found.group(1)

    before = state()
    (plugin / ".orphaned_at").write_text("0")
    (plugin / ".in_use").mkdir()
    (plugin / ".in_use" / str(os.getpid())).write_text("")
    expect(state() == before, "STATE changed after Claude Code wrote .orphaned_at and .in_use into the plugin")
    probe = plugin / "references" / "smoke.md"
    probe.parent.mkdir(exist_ok=True)
    probe.write_text("smoke\n")
    try:
        expect(state() != before, "STATE did not change when a file was added to the installed plugin")
    finally:
        probe.unlink()
    print("SMOKE state-stable ok")

    code, out = harness_cmd("checks", "--all")
    expect(code != 0 and "UNTRUSTED" in out and "RESULT PASS" not in out,
           "checks ran or passed before the commands were trusted", out)
    print("SMOKE untrusted ok")

    root = app.resolve()
    code, out = run(["python3", str(trust), str(root)], app, env)
    line = next((l for l in out.splitlines() if l.startswith("NEXT run yourself: ! ")), None)
    expect(line is not None, "trust.py printed no NEXT run yourself line", out)
    token = shlex.split(line.removeprefix("NEXT run yourself: ! "))[-1]
    expect(re.fullmatch(r"[0-9a-f]{32}", token) is not None, "trust.py token is not 32 hex chars", out)
    code, out = run(["python3", str(trust), str(root), token], app, env)
    expect(code == 0, f"trust.py with the token exited {code}", out)
    code, out = harness_cmd("checks", "--all")
    expect(code == 0 and "RESULT PASS" in out, "checks did not pass after trusting", out)
    print("SMOKE trusted-checks ok")

    code, report = harness_cmd("report-path", "--kind", "verify", "--spec", SPEC)
    expect(code == 0, "report-path failed", report)
    report_path = Path(report.strip())
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        "# Verify: Sample greeting\n\n"
        f"Verdict: **INCOMPLETE** · Base: `main` · Head: `smoke` · State: `{state()}` · Date: 2026-01-01\n"
        f"Spec: `{SPEC}`\n\n"
        "## Acceptance criteria\n| AC | Verdict | Evidence |\n|---|---|---|\n"
        "| AC-1 | PASS | test test_greeting.py passed |\n\n"
        "## Gates\nchecks: RESULT PASS (test)\n\n"
        "## Findings (confirmed)\nNone.\n")
    code, out = harness_cmd("verdict", str(report_path))
    expect(code == 0 and "VERDICT PASS" in out, "verdict was not PASS", out)
    print("SMOKE verdict ok")

    code, out = harness_cmd("scope", "--spec", SPEC)
    expect("VERIFIED" in out, "scope --spec did not print VERIFIED after a PASS verdict", out)
    print("SMOKE verified ok")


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

#!/usr/bin/env python3
"""Smoke test of the installed plugin in workspace mode: python3 tests/workspace_smoke.py (needs claude, git, go,
node and npm, plus network for `npm ci`; no model).

Installs the plugin into a temporary Claude config dir, then builds the examples/workspace layout in a temp dir:
the environment repo (the example minus projects/ and harness/, which seeds .harness/) and each projects/<name>
as its own git repo. Each stage plants a violation, asserts the installed harness catches it, removes it, and
asserts the result is clean again. Review and agent steps need a model and are not run. Nothing outside the temp
dir is touched: the Claude config dir, HOME and the XDG dirs, TMPDIR, the trust store and the Go and npm caches all live
inside it, and it is removed at the end. Exit 0 and SMOKE PASS on success, 1 and SMOKE FAIL <what> on a failed
assertion, 2 when a tool is missing.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "workspace"
SPEC = ".harness/specs/2026-01-01-notes-search.md"
TOOLS = ("claude", "git", "go", "node", "npm")
GIT = ["git", "-c", "user.name=smoke", "-c", "user.email=smoke@example.com"]
NAMES = ("api", "web")


class SmokeFail(Exception):
    pass


def run(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int = 300) -> tuple[int, str]:
    try:
        result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise SmokeFail(f"{' '.join(cmd)} timed out after {timeout} s") from None
    return result.returncode, result.stdout + result.stderr


def expect(ok: bool, what: str, output: str = "") -> None:
    if not ok:
        tail = "\n".join(output.strip().splitlines()[-15:])
        raise SmokeFail(what + (f"\n{tail}" if tail else ""))


def has(pattern: str, output: str) -> bool:
    return re.search(pattern, output, re.M) is not None


class Sandbox:
    """The installed plugin plus a throwaway workspace: an environment repo and the api and web repos."""

    def __init__(self, tmp: Path, harness: Path, env: dict[str, str]) -> None:
        self.harness, self.env = harness, env
        self.trust = harness.with_name("trust.py")
        self.ws = tmp / "ws"
        self.repos = {name: self.ws / "projects" / name for name in NAMES}

    def git(self, repo: Path, *args: str) -> None:
        code, out = run([*GIT, *args], repo, self.env)
        expect(code == 0, f"git {' '.join(args)} failed in {repo.name}", out)

    def reset(self, *names: str) -> None:
        for name in names:
            self.git(self.repos[name], "checkout", "--", ".")
            self.git(self.repos[name], "clean", "-fdq")

    def harness_cmd(self, *args: str, repo: str | None = None) -> tuple[int, str]:
        scope = ["--repo", repo] if repo else []
        return run(["python3", str(self.harness), *scope, *args], self.ws, self.env)

    def plant(self, name: str, relative: str, text: str) -> None:
        path = self.repos[name] / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def branch(self, name: str, branch: str, subject: str, *footer: str) -> None:
        """Move a repo to a new branch off main with one commit that touches a Go or TypeScript comment."""
        repo = self.repos[name]
        self.git(repo, "checkout", "-q", "-b", branch, "main")
        target = repo / ("cmd/routes/main.go" if name == "api" else "src/main.tsx")
        target.write_text(target.read_text() + "// change\n")
        self.git(repo, "commit", "-q", "-a", "-m", subject, *(arg for line in footer for arg in ("-m", line)))

    def back_to_main(self, name: str) -> None:
        repo = self.repos[name]
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "branch", "-q", "-D", *(self.branches(name)))

    def branches(self, name: str) -> list[str]:
        _, out = run(["git", "branch", "--format=%(refname:short)"], self.repos[name], self.env)
        return [line for line in out.split() if line != "main"]


def toolchain_env(tmp: Path, env: dict[str, str]) -> dict[str, str]:
    cache = tmp / "cache"
    for sub in ("gotmp", "tmp", "home", "config", "data"):
        (cache / sub).mkdir(parents=True)
    return {**env, "HOME": str(cache / "home"), "XDG_CONFIG_HOME": str(cache / "config"),
            "XDG_DATA_HOME": str(cache / "data"), "XDG_CACHE_HOME": str(cache / "xdg"), "TMPDIR": str(cache / "tmp"),
            "GOCACHE": str(cache / "go-build"), "GOPATH": str(cache / "gopath"),
            "GOMODCACHE": str(cache / "gopath" / "pkg" / "mod"), "GOTMPDIR": str(cache / "gotmp"),
            "GOTOOLCHAIN": "local", "GOPROXY": "off", "npm_config_cache": str(cache / "npm")}


def stage_install(tmp: Path, env: dict[str, str]) -> Sandbox:
    for step in (["marketplace", "add", str(REPO)], ["install", "trust-harness@owsem.id"]):
        code, out = run(["claude", "plugin", *step], tmp, env)
        expect(code == 0, f"claude plugin {step[0]} exited {code}", out)
    scripts = list((tmp / "claude" / "plugins" / "cache").glob("*/trust-harness/*/scripts/harness.py"))
    expect(len(scripts) == 1, f"expected one installed harness.py, found {len(scripts)}")
    sb = Sandbox(tmp, scripts[0], env)
    ignore = shutil.ignore_patterns("projects", "harness", "node_modules", "dist")
    shutil.copytree(EXAMPLE, sb.ws, ignore=ignore)
    shutil.copytree(EXAMPLE / "harness" / "repos", sb.ws / ".harness" / "repos")
    shutil.copy(EXAMPLE / "harness" / "workspace.toml", sb.ws / ".harness" / "workspace.toml")
    (sb.ws / ".harness" / "specs").mkdir()
    shutil.copy(EXAMPLE / "harness" / "spec.md", sb.ws / SPEC)
    shutil.copy(EXAMPLE / "harness" / "gitignore", sb.ws / ".gitignore")
    for name, path in sb.repos.items():
        shutil.copytree(EXAMPLE / "projects" / name, path, ignore=ignore)
    for repo in (sb.ws, *sb.repos.values()):
        for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "chore: seed"]):
            sb.git(repo, *args)
    code, out = run(["npm", "ci", "--no-audit", "--no-fund"], sb.repos["web"], env, timeout=600)
    expect(code == 0, "npm ci failed", out)
    print("SMOKE install ok")
    return sb


def stage_workspace(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("workspace")
    expect(code == 0 and has(rf"^WORKSPACE {re.escape(str(sb.ws))} ", out), "workspace did not print WORKSPACE <path>", out)
    for name in NAMES:
        expect(has(rf"^REPO {name} {re.escape(str(sb.repos[name]))} \| branch main \| 0 changed \| config yes$", out),
               f"workspace has no REPO line for {name} with its config", out)
    code, out = sb.harness_cmd("where", repo="api")
    expect(has(rf"^{re.escape(str(sb.ws / '.harness' / 'repos' / 'api'))}$", out), "--repo api where is not the workspace's repos/api folder", out)
    print("SMOKE workspace ok")


def trust(sb: Sandbox, root: Path) -> None:
    code, out = run(["python3", str(sb.trust), str(root)], sb.ws, sb.env)
    line = next((l for l in out.splitlines() if l.startswith("NEXT run yourself: ! ")), None)
    expect(line is not None, f"trust.py printed no NEXT run yourself line for {root.name}", out)
    token = shlex.split(line.removeprefix("NEXT run yourself: ! "))[-1]
    code, out = run(["python3", str(sb.trust), str(root), token], sb.ws, sb.env)
    expect(code == 0 and has(r"^TRUSTED ", out), f"trust.py with the token exited {code} for {root.name}", out)


def stage_repo_checks(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("checks", "--on", "build", "--all", repo="api")
    expect(code == 2 and has(r"^UNTRUSTED gofmt:", out) and "RESULT PASS" not in out, "api checks ran before the commands were trusted", out)
    for root in (sb.ws, *sb.repos.values()):
        trust(sb, root)
    code, out = sb.harness_cmd("checks", "--on", "build", "--all", repo="api")
    expect(code == 0 and all(has(rf"^PASS {step}\b", out) for step in ("gofmt", "vet", "no-raw-store"))
           and not has(r"^(PASS|WARN|FAIL) test\b", out) and has(r"^RESULT PASS", out),
           "api checks --on build did not run just the build steps and pass", out)
    code, out = sb.harness_cmd("checks", "--all", repo="web")
    expect(code == 0 and all(has(rf"^PASS {step}\b", out) for step in ("typecheck", "test", "build"))
           and has(r"^RESULT PASS", out), "web checks did not run typecheck, test and build and pass", out)
    sb.plant("api", "internal/http/ugly.go", "package   httpapi\n")
    code, out = sb.harness_cmd("checks", "--on", "build", repo="api")
    expect(code != 0 and has(r"^FAIL gofmt", out), "an unformatted Go file did not fail api's gofmt step", out)
    sb.reset("api")
    code, out = sb.harness_cmd("checks", "--on", "build", "--all", repo="api")
    expect(code == 0 and has(r"^RESULT PASS", out), "api checks still failed after the unformatted file was removed", out)
    print("SMOKE repo-checks ok")


def stage_inherit(sb: Sandbox) -> None:
    commit_problem = "commit subjects not matching conventions.commit_pattern"
    branch_problem = "branch names not matching conventions.branch_pattern"
    sb.branch("api", "Feature_X", "Add stuff")
    code, out = sb.harness_cmd("git", repo="api")
    expect(has(rf"^WARN {commit_problem}", out) and has(rf"^WARN {branch_problem}", out),
           "api did not apply the workspace's commit and branch patterns", out)
    sb.git(sb.repos["api"], "branch", "-m", "ui/restyle")
    sb.git(sb.repos["api"], "commit", "-q", "--amend", "-m", "chore: tweak")
    code, out = sb.harness_cmd("git", repo="api")
    expect(has(rf"^WARN {branch_problem}", out) and not has(rf"^WARN {commit_problem}", out),
           "api accepted ui/restyle, which only web's override allows", out)
    sb.branch("web", "ui/restyle", "Add stuff")
    code, out = sb.harness_cmd("git", repo="web")
    expect(has(rf"^WARN {commit_problem}", out) and not has(rf"^WARN {branch_problem}", out),
           "web did not inherit commit_pattern or did not accept its overridden branch_pattern", out)
    sb.git(sb.repos["web"], "commit", "-q", "--amend", "-m", "chore: tweak")
    code, out = sb.harness_cmd("git", repo="web")
    expect(code == 0 and has(r"^RESULT PASS", out), "web flagged a conforming commit on its overridden branch", out)
    for name in NAMES:
        sb.back_to_main(name)
    print("SMOKE inherit ok")


def stage_invariants(sb: Sandbox) -> None:
    sb.plant("web", "src/components/leak.tsx", 'export const leak = () => fetch("/notes");\n')
    code, out = sb.harness_cmd("checks", "--on", "build", repo="web")
    expect(code != 0 and has(r"^FAIL fetch-only-in-client .*invariant WEB-1 broken", out) and has(r"^RESULT FAIL: fetch-only-in-client", out),
           "a fetch outside src/api/client.ts did not fail web's checks naming WEB-1", out)
    sb.reset("web")
    code, out = sb.harness_cmd("checks", "--on", "build", "--all", repo="web")
    expect(code == 0 and has(r"^RESULT PASS", out), "web checks still failed after the fetch was removed", out)
    sb.plant("api", "internal/http/cache.go",
             'package httpapi\n\nimport "example.com/notes-api/internal/store"\n\nvar cache []store.Note\n')
    code, out = sb.harness_cmd("checks", "--on", "build", repo="api")
    expect(code != 0 and has(r"^FAIL no-raw-store .*invariant API-1 broken", out) and has(r"^RESULT FAIL: no-raw-store", out),
           "a note slice outside internal/store did not fail api's checks naming API-1", out)
    sb.reset("api")
    code, out = sb.harness_cmd("checks", "--on", "build", "--all", repo="api")
    expect(code == 0 and has(r"^RESULT PASS", out), "api checks still failed after the note slice was removed", out)
    for name, step in (("api", "no-raw-store"), ("web", "fetch-only-in-client")):
        run_cmd = next(s for s in tomllib.loads((EXAMPLE / "harness" / "repos" / name / "config.toml").read_text())["step"]
                       if s["id"] == step)["run"]
        bare = sb.ws.parent / "not-a-repo"
        bare.mkdir(exist_ok=True)
        code, out = run(["sh", "-c", run_cmd], bare, sb.env)
        expect(code != 0, f"{step} passed outside a git repo instead of failing closed", out)
    for name, rule in (("api", "API-1 step no-raw-store"), ("web", "WEB-1 step fetch-only-in-client")):
        code, out = sb.harness_cmd("scope", "--all", repo=name)
        expect(has(rf"^  {rule}", out), f"{name} scope did not list {rule}", out)
    print("SMOKE invariants ok")


def stage_contract(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("checks", "--workspace")
    expect(code == 0 and has(r"^PASS contract\b", out) and has(r"^RESULT PASS", out),
           "checks --workspace did not pass on the clean layout", out)
    routes = sb.repos["api"] / "internal" / "http" / "routes.go"
    routes.write_text(routes.read_text().replace('"/notes/find"', '"/notes/search"'))
    code, out = sb.harness_cmd("checks", "--workspace")
    expect(code != 0 and has(r"^FAIL contract\b", out) and "missing route GET /notes/find" in out
           and "extra route GET /notes/search" in out, "a renamed API route did not fail the contract step naming it", out)
    sb.reset("api")
    code, out = sb.harness_cmd("checks", "--workspace")
    expect(code == 0 and has(r"^RESULT PASS", out), "the contract step still failed after the route was restored", out)
    print("SMOKE contract ok")


def stage_cross_repo(sb: Sandbox) -> None:
    code, out = sb.harness_cmd("spec-check", SPEC)
    expect(code == 0 and has(r"^SPEC ", out) and has(r"^COMMIT FOOTER Refs: NOTE-1$", out),
           "spec-check did not accept the cross-repo spec and print its COMMIT FOOTER", out)
    sb.branch("api", "feat/notes-search", "Add find route")
    sb.branch("web", "feat/notes-search", "feat(web): add find box", "Refs: NOTE-1")
    code, out = sb.harness_cmd("git", "--spec", SPEC, repo="api")
    for problem in ("commit subjects not matching conventions.commit_pattern", "commits without the footer 'Refs: NOTE-1'"):
        expect(has(rf"^WARN {re.escape(problem)}", out), f"api git --spec did not flag: {problem}", out)
    code, out = sb.harness_cmd("git", "--spec", SPEC, repo="web")
    expect(code == 0 and has(r"^RESULT PASS", out), "web git --spec flagged a conforming commit", out)
    sb.git(sb.repos["api"], "commit", "-q", "--amend", "-m", "feat(api): add find route", "-m", "Refs: NOTE-1")
    code, out = sb.harness_cmd("git", "--spec", SPEC, repo="api")
    expect(code == 0 and has(r"^RESULT PASS", out), "api git --spec still flagged the commit after it was fixed", out)
    sb.plant("web", "src/components/note-item.tsx", "export const NoteItem = () => null;\n")
    code, out = sb.harness_cmd("naming", repo="web")
    expect(has(r"^RESULT WARN", out) and "src/components/note-item.tsx" in out, "web naming did not flag a badly named component", out)
    sb.reset("web")
    code, out = sb.harness_cmd("naming", repo="web")
    expect(code == 0 and has(r"^RESULT PASS", out), "web naming still flagged after the component was removed", out)
    print("SMOKE cross-repo ok")


def stage_verdict(sb: Sandbox) -> None:
    states = {}
    for name in NAMES:
        code, out = sb.harness_cmd("scope", "--spec", SPEC, repo=name)
        found = re.search(r"^STATE (\S+)", out, re.M)
        expect(code == 0 and found is not None, f"{name} scope --spec printed no STATE", out)
        states[name] = found.group(1)
    code, out = sb.harness_cmd("report-path", "--kind", "verify", "--spec", SPEC)
    expect(code == 0, "report-path failed", out)
    report = Path(out.strip())
    expect(report.parent == sb.ws / ".harness" / "reports", f"report path {report} is not in the workspace's .harness/reports", out)

    def line_of(repo: str, relative: str, text: str) -> int:
        lines = (sb.repos[repo] / relative).read_text().splitlines()
        found = next((n for n, content in enumerate(lines, 1) if text in content), None)
        expect(found is not None, f"{relative} has no line containing {text!r}")
        return found

    handler = "internal/http/handlers.go"
    client = "src/api/client.ts"
    findings = (
        f"- [major] practice/P2 api:{handler}:{line_of('api', handler, 'json.NewDecoder')} — add accepts a body of any size. Fix: limit it.\n"
        f"- [minor] practice/P1 web:{client}:{line_of('web', client, 'HTTP ${res.status}')} — the error drops the response body. Fix: include it.\n")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        "# Verify: Notes search\n\n"
        f"Verdict: **INCOMPLETE** · Base: `main` · Head: `smoke` · State: `api={states['api']}, web={states['web']}` · Date: 2026-01-01\n"
        f"Spec: `{SPEC}`\n\n"
        "## Acceptance criteria\n| AC | Verdict | Evidence |\n|---|---|---|\n"
        "| AC-1 | PASS | test handlers_test.go::TestFindIgnoresCase passed |\n"
        "| AC-2 | PASS | `checks --workspace --only contract` exit 0; output shows PASS contract |\n\n"
        "## Gates\napi checks: RESULT PASS (gofmt, vet, test)\nweb checks: RESULT PASS (typecheck, test, build)\n\n"
        f"## Findings (confirmed)\n{findings}\n")
    code, out = sb.harness_cmd("findings", "record", str(report))
    expect(code == 0 and has(rf"^NEW F-1 \[major\] practice/P2 api:{re.escape(handler)}", out)
           and has(rf"^NEW F-2 \[minor\] practice/P1 web:{re.escape(client)}", out),
           "findings record did not keep the repo in each finding's path", out)
    ledger_text = (sb.ws / ".harness" / "findings.json").read_text()
    try:
        entries = json.loads(ledger_text)
    except ValueError:
        entries = None
    expect(entries is not None, "the workspace ledger is not valid JSON", ledger_text)
    rows = entries.get("findings", {}).values()
    for path in (f"api:{handler}", f"web:{client}"):
        row = next((r for r in rows if isinstance(r, dict) and r.get("path") == path), None)
        expect(row is not None and row.get("line_hash"), f"the ledger has no entry for {path} with a line_hash", ledger_text)
    code, out = sb.harness_cmd("verdict", str(report), repo="api")
    expect(has(r"^VERDICT FAIL", out) and "**FAIL**" in report.read_text(), "an open major finding did not give VERDICT FAIL", out)
    code, out = sb.harness_cmd("findings", "set", "F-1", "--status", "fixed", "--ref", "smoke")
    expect(code == 0, "findings set did not close the major finding", out)
    with report.open("a") as handle:
        handle.write("\n## Fix round 1\nThe handler limits the body.\napi checks: RESULT PASS (test)\n")
    code, out = sb.harness_cmd("verdict", str(report), repo="api")
    expect(has(r"^VERDICT PASS", out) and has(r"^Wall time: \d+ min", report.read_text()),
           "the fixed finding and fix round did not give VERDICT PASS with a Wall time line", out)
    print("SMOKE verdict ok")


def stage_verified(sb: Sandbox) -> None:
    for name in NAMES:
        code, out = sb.harness_cmd("scope", "--spec", SPEC, repo=name)
        expect(has(r"^VERIFIED ", out), f"{name} scope --spec did not print VERIFIED after a PASS verdict", out)
    print("SMOKE verified ok")


def smoke(tmp: Path) -> None:
    env = toolchain_env(tmp, {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp / "claude"), "XDG_STATE_HOME": str(tmp / "state"),
                              "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    sb = stage_install(tmp, env)
    for stage in (stage_workspace, stage_repo_checks, stage_inherit, stage_invariants, stage_contract,
                  stage_cross_repo, stage_verdict, stage_verified):
        stage(sb)


def main() -> int:
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    if missing:
        print(f"SMOKE needs {', '.join(missing)} on PATH", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="workspace-smoke-")).resolve()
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

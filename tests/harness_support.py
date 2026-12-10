"""Shared fixtures for the behavior tests: the script paths, run_py, the sample configs and the two base cases."""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugin" / "scripts" / "harness.py"
TRUST = SCRIPT.with_name("trust.py")


def run_py(script, cwd, state, *args):
    """Run a plugin script with the trust store kept in `state`, never in the real home."""
    result = subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True,
                            env={**os.environ, "XDG_STATE_HOME": str(state)})
    return result.returncode, result.stdout + result.stderr


def trust_root(cwd, state, root, *extra):
    """What the user does with the printed NEXT line: review (no token), then run the line it prints. Results are ignored so bad configs still reach the CLI."""
    _, out = run_py(TRUST, cwd, state, str(root), *extra)
    line = next((l for l in out.splitlines() if l.startswith("NEXT")), None)
    if line:
        run_py(TRUST, cwd, state, *shlex.split(line.split("! python3 ", 1)[1])[1:])


def next_line(root):
    """The NEXT line trust.py prints for `root`, as a compiled pattern."""
    return re.compile(rf"NEXT run yourself: ! python3 {re.escape(shlex.quote(str(TRUST)))} "
                      rf"{re.escape(shlex.quote(str(root)))}")


CONFIG = textwrap.dedent("""
    [project]
    base_branch = "main"
    ignore = ["gen/**"]

    [conventions]
    commit_pattern = '^(feat|fix|chore|test)(\\([a-z-]+\\))?: \\S'
    branch_pattern = '^(main|feat/[a-z0-9-]+)$'

    [naming]
    files = "kebab-case"
    check_dirs = true
    rules = [ { glob = "**/*.tsx", style = "PascalCase" } ]

    [git]
    junk_patterns = ["*.log", ".env"]
    allow_patterns = [".env.example"]
    secret_ignore = ["**/*.fixtures.py"]
    max_file_kb = 1

    [[step]]
    id = "ok"
    kind = "command"
    run = "echo fine"

    [[step]]
    id = "broken"
    kind = "command"
    run = "echo first-line; echo boom >&2; exit 3"
    paths = ["src/**"]

    [[step]]
    id = "soft"
    kind = "command"
    run = "exit 1"
    blocking = false
    paths = ["docs/**"]

    [[step]]
    id = "files-arg"
    kind = "command"
    run = "echo got {files}"
    paths = ["**/*.py"]

    [[step]]
    id = "style-guide"
    kind = "review"
    guide = "docs/style.md"
    paths = ["**/*.tsx"]
""")


WORKSPACE = textwrap.dedent("""
    [workspace]
    name = "acme"
    repos = ["projects/*"]

    [conventions]
    commit_pattern = '^(feat|fix|chore)(\\([a-z-]+\\))?: \\S'

    [checks]
    tail_lines = 3

    [[step]]
    id = "both-repos-present"
    kind = "command"
    run = "test -d projects/api && test -d projects/web"

    [[step]]
    id = "contract-sync"
    kind = "command"
    run = "cmp -s projects/api/contract.txt projects/web/contract.txt"
""")


REPO_CONFIG = textwrap.dedent("""
    [checks]
    tail_lines = 7

    [[step]]
    id = "own"
    kind = "command"
    run = "echo in-$(basename $(pwd))"
""")


class HarnessCase(unittest.TestCase):
    """A throwaway git repo with the sample config, and the helpers more than one area uses."""

    next_line = staticmethod(next_line)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.state_tmp.name)
        self.trusted = set()
        self.root = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.write(".harness/config.toml", CONFIG)
        self.write(".git/info/exclude", ".harness/\n")
        self.write("README.md", "readme\n")
        self.git("add", ".")
        self.git("commit", "-qm", "chore: start")
        self.git("checkout", "-qb", "feat/thing")

    def tearDown(self):
        self.tmp.cleanup()
        self.state_tmp.cleanup()

    def trust(self, root=None):
        root = root or self.root
        key = (str(root), (self.root / ".harness/config.toml").read_text())
        if key not in self.trusted:  # the user trusts again only when the config they saw changed
            self.trusted.add(key)
            trust_root(self.root, self.state, root)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def run_cli(self, *args, trusted=True):
        if trusted and {"checks", "proof"} & set(args):  # the only commands that run configured commands
            self.trust()
        return run_py(SCRIPT, self.root, self.state, *args)

    OPTIONAL = textwrap.dedent("""
        [[step]]
        id = "e2e"
        kind = "command"
        run = "echo e2e-ran"
        optional = true
        paths = ["src/**"]

        [[step]]
        id = "doctor"
        kind = "command"
        run = "echo doctor-ran"
        optional = true
        paths = ["docs/**"]
    """)

    def use_optional_steps(self, spec_steps=None):
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text() + self.OPTIONAL)
        self.write("src/app.py", "x = 1\n")
        if spec_steps is not None:
            self.write(".harness/specs/s.md", f"---\nstatus: approved\nsteps: [{spec_steps}]\n---\n## Acceptance criteria\n- [ ] AC-1: works\n")

    def use_proof(self, **settings):
        lines = "".join(f"{k} = {v}\n" for k, v in settings.items())
        self.write(".harness/config.toml", CONFIG.replace("[naming]", "[proof]\n" + lines + "\n[naming]"))

    def next_of(self, out):
        """The token on the NEXT line of trust.py's review output."""
        line = next(l for l in out.splitlines() if l.startswith("NEXT"))
        self.assertRegex(line, r" [0-9a-f]{32}$")
        return line.split()[-1]

    def step_config(self, step_id, run="true"):
        self.write(".harness/config.toml", f'[[step]]\nid = {json.dumps(step_id)}\nkind = "command"\nrun = {json.dumps(run)}\n')

    def findings_report(self, name, *lines, dropped=0):
        body = "\n".join(lines) or "None."
        if "audit" in name:  # the audit format: findings grouped under area headings
            text = f"# Audit: x\n\n## Top fixes\n1. x\n\n## Findings by area\n### src\n{body}\n\n## Rules to add\n"
        else:
            text = f"# Verify\n\n## Findings (confirmed)\n{body}\n\nDropped as unconfirmed: {dropped}\n\n## Next steps\n1. x\n"
        self.write(f".harness/reports/{name}.md", text)
        return str(self.root / f".harness/reports/{name}.md")

    def verdict_report(self, acs=("PASS",), gates="checks: RESULT PASS (ok 0.1s)", findings="None.", header="PASS", tail=""):
        rows = "\n".join(f"| AC-{i} | {v} | evidence |" for i, v in enumerate(acs, 1))
        self.write(".harness/reports/v-verify.md",
                   f"# Verify: x\n\nVerdict: **{header}** (after 2 fix rounds) \u00b7 Base: `main` \u00b7 Date: 2026-12-09\n\n"
                   f"## Acceptance criteria\n| AC | Verdict | Evidence |\n|---|---|---|\n{rows}\n\n"
                   f"## Gates\n{gates}\n\n## Findings (confirmed)\n{findings}\n\nDropped as unconfirmed: 0\n\n## Next steps\n1. x\n{tail}")
        return str(self.root / ".harness/reports/v-verify.md")

    def evidence_report(self, acs, spec="2026-12-09-x"):
        methods = ["test", "command", "proof", "review", "manual", "test"]
        blocks = "".join(f"- [ ] AC-{i}: t\n  - method: {m}\n  - how: h\n" for i, m in enumerate(methods, 1))
        self.write(f".harness/specs/{spec}.md", f"# S\n\n## Acceptance criteria\n{blocks}")
        self.write("src/x.py", "x = 1\n")  # a changed file, so scope opens the spec's start
        report = self.verdict_report(acs=acs)
        text = Path(report).read_text()
        Path(report).write_text(text.replace("\n\n## Acceptance", f"\nSpec: `.harness/specs/{spec}.md`\n\n## Acceptance", 1))
        return report

    def timing(self):
        return json.loads((self.root / ".harness/timing.json").read_text())

    def age_start(self, minutes, slug="x"):
        timing = self.timing()
        timing[slug]["started"] -= minutes * 60
        (self.root / ".harness/timing.json").write_text(json.dumps(timing))

    def merged_pair(self):
        """F-1 and F-2 (same rule and file, cited apart) recorded in one report, F-2 merged into F-1."""
        self.write("src/a.py", "x = 1\ny = 2\n")
        first = "- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x."
        second = "- [major] practice/P7 src/a.py:2 \u2014 bad again. Fix: x."
        report = self.verdict_report(findings=f"{first}\n{second}")
        self.run_cli("findings", "record", report)
        self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")
        return report

    def three_findings(self):
        """F-1, F-2 and F-3 (same rule and file, cited apart) recorded in one report, none merged."""
        self.write("src/a.py", "x = 1\ny = 2\nz = 3\n")
        lines = [f"- [major] practice/P7 src/a.py:{n} \u2014 bad {n}. Fix: x." for n in (1, 2, 3)]
        self.run_cli("findings", "record", self.verdict_report(findings="\n".join(lines)))
        return lines

    SPEC = textwrap.dedent("""
        ---
        title: Thing
        status: approved
        created: 2026-01-01
        base: main
        ---

        # Thing

        ## Goal
        Do the thing.

        ## Approach
        Small change.

        Docs: docs/guide.md#usage

        ## Tasks
        - [ ] T1: add it — check: tests

        ## Acceptance criteria
        - [ ] AC-1: it works
          - method: test
          - how: tests/test_thing.py
          - source: agent
          - case: positive
        - [ ] AC-3: bad input is rejected and nothing is saved
          - method: test
          - how: tests/test_thing.py
          - source: agent
          - case: negative
    """).lstrip()


class WorkspaceCase(unittest.TestCase):
    """An env repo whose .harness/workspace.toml lists service repos under projects/."""

    next_line = staticmethod(next_line)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.state_tmp.name)
        self.ws = Path(self.tmp.name) / "env"
        self.init_repo(self.ws)
        self.write(self.ws, ".gitignore", "projects/\n")
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE)
        for name in ("api", "web"):
            repo = self.ws / "projects" / name
            self.init_repo(repo)
            self.write(repo, "contract.txt", "v1\n")
            self.commit(repo, "chore: start")
        self.write(self.ws, ".harness/repos/api/config.toml", REPO_CONFIG)
        self.commit(self.ws, "chore: env")

    def tearDown(self):
        self.tmp.cleanup()
        self.state_tmp.cleanup()

    def trust(self, *roots):
        for root in roots:
            trust_root(self.ws, self.state, root)

    def init_repo(self, path):
        path.mkdir(parents=True, exist_ok=True)
        for args in (("init", "-q", "-b", "main"), ("config", "user.email", "test@example.invalid"),
                     ("config", "user.name", "Test")):
            subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)

    def write(self, repo, rel, content):
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def commit(self, repo, message):
        subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-qm", message], cwd=repo, check=True, capture_output=True)

    def run_cli(self, *args, cwd=None, trusted=True):
        if trusted and {"checks", "proof"} & set(args):
            self.trust(self.ws, *(self.ws / "projects").glob("*"))
        return run_py(SCRIPT, cwd or self.ws, self.state, *args)

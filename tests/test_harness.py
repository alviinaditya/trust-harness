"""Behavior tests for plugin/scripts/harness.py, run against throwaway git repos.

Run: python3 -m unittest discover -s tests
"""

import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

# Split so this file itself never matches the secret scan.
FAKE_KEY_HEADER = "-----BEGIN " + "PRIVATE KEY-----"

SCRIPT = Path(__file__).resolve().parent.parent / "plugin" / "scripts" / "harness.py"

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


class HarnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def run_cli(self, *args):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.root, capture_output=True, text=True
        )
        return result.returncode, result.stdout + result.stderr

    def test_scope_lists_changed_files_and_matching_steps(self):
        self.write("src/app.py", "x = 1\n")
        self.write("gen/out.py", "generated\n")
        code, out = self.run_cli("scope")
        self.assertEqual(code, 0)
        self.assertIn("CHANGED 1 files", out)
        self.assertRegex(out, r"STATE [0-9a-f]{12}")
        self.assertIn("src/app.py", out)
        self.assertNotIn("gen/out.py", out)
        self.assertIn("broken", out)
        self.assertNotIn("style-guide", out)

    def test_state_changes_with_criteria_and_config_but_not_checkboxes(self):
        self.write("src/app.py", "x = 1\n")
        spec = ".harness/specs/s.md"
        self.write(spec, "---\nstatus: approved\n---\n## Acceptance criteria\n- [ ] AC-1: works\n## Notes\n")

        def state(*extra):
            code, out = self.run_cli("scope", "--spec", spec, *extra)
            self.assertEqual(code, 0, out)
            return re.search(r"STATE ([0-9a-f]{12})", out).group(1)

        first = state()
        self.assertNotEqual(state("--all"), first)
        self.write(spec, "---\nstatus: verified\n---\n## Acceptance criteria\n- [x] AC-1: works\n## Notes\nbuilt\n")
        self.assertEqual(state(), first)
        self.write(spec, "---\nstatus: verified\n---\n## Acceptance criteria\n- [x] AC-1: works fast\n## Notes\n")
        changed = state()
        self.assertNotEqual(changed, first)
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text() + "\n# new step soon\n")
        self.assertNotEqual(state(), changed)

    def test_scope_resolves_review_sources(self):
        self.write("src/card.tsx", "")
        code, out = self.run_cli("scope")
        self.assertIn("MISSING guide docs/style.md", out)
        self.write("docs/style.md", "rules\n")
        code, out = self.run_cli("scope")
        self.assertIn(str(self.root / "docs/style.md"), out)

    def test_checks_fail_on_blocking_step_and_show_tail(self):
        self.write("src/app.py", "x = 1\n")
        code, out = self.run_cli("checks")
        self.assertEqual(code, 1)
        self.assertIn("PASS ok", out)
        self.assertIn("FAIL broken", out)
        self.assertIn("boom", out)
        self.assertIn("got 'src/app.py'", (self.root / ".harness/logs/files-arg.log").read_text())
        self.assertIn("RESULT FAIL: broken", out)

    def test_advisory_step_warns_without_failing(self):
        self.write("docs/notes.md", "hi\n")
        code, out = self.run_cli("checks")
        self.assertEqual(code, 0)
        self.assertIn("WARN soft", out)
        self.assertIn("RESULT PASS", out)

    def test_passing_step_is_cached_until_the_code_changes(self):
        self.write("src/app.py", "x = 1\n")
        self.write("counter.sh", "echo run >> runs.txt\n")
        self.write(".git/info/exclude", ".harness/\nruns.txt\n")  # step output, like coverage/
        self.write(".harness/config.toml", CONFIG + '\n[[step]]\nid = "counted"\nkind = "command"\nrun = "sh counter.sh"\n')
        self.run_cli("checks", "--only", "counted")
        _, out = self.run_cli("checks", "--only", "counted")
        self.assertIn("PASS counted (cached", out)
        self.assertEqual((self.root / "runs.txt").read_text().count("run"), 1)
        self.write("src/app.py", "x = 2\n")
        _, out = self.run_cli("checks", "--only", "counted")
        self.assertNotIn("cached", out)
        _, out = self.run_cli("checks", "--only", "counted", "--no-cache")
        self.assertNotIn("cached", out)
        self.assertEqual((self.root / "runs.txt").read_text().count("run"), 3)

    def test_failing_step_is_never_cached(self):
        self.write("src/app.py", "x = 1\n")
        self.run_cli("checks", "--only", "broken")
        code, out = self.run_cli("checks", "--only", "broken")
        self.assertEqual(code, 1)
        self.assertNotIn("cached", out)

    def test_checks_only_filters_steps(self):
        self.write("src/app.py", "x = 1\n")
        code, out = self.run_cli("checks", "--only", "ok")
        self.assertEqual(code, 0)
        self.assertNotIn("broken", out)

    def test_no_changes_means_nothing_to_check(self):
        code, out = self.run_cli("checks")
        self.assertEqual(code, 0)
        self.assertIn("nothing to check", out)

    def test_git_flags_hygiene_problems(self):
        self.write("debug.log", "noise\n")
        self.write(".env", "TOKEN=x\n")
        self.write(".env.example", "TOKEN=\n")
        self.write("big.txt", "x" * 4096)
        self.write("key.pem", FAKE_KEY_HEADER + "\nabc\n")
        self.write("src/cert.fixtures.py", f"KEY = '{FAKE_KEY_HEADER}'\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Added stuff")
        self.git("commit", "-q", "--allow-empty", "-m", "wip")
        self.git("commit", "-q", "--allow-empty", "-m", "test(api): cover login")
        code, out = self.run_cli("git")
        self.assertEqual(code, 0)
        self.assertIn("Added stuff", out)
        self.assertIn("WARN WIP/fixup/temporary commits: 1", out)
        self.assertIn("debug.log", out)
        self.assertIn(".env\n", out)
        self.assertNotIn(".env.example", out)
        self.assertIn("big.txt", out)
        self.assertIn("key.pem:1", out)
        self.assertNotIn("abc", out)
        self.assertNotIn("cert.fixtures.py", out)
        self.assertNotIn("cover login", out)

    def test_git_flags_badly_named_merged_branch(self):
        self.git("checkout", "-qb", "Worktree_Agent_1")
        self.write("src/a.py", "a\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: a")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'Worktree_Agent_1'", "Worktree_Agent_1")
        code, out = self.run_cli("git", "--history", "5")
        self.assertIn("merged branch 'Worktree_Agent_1'", out)

    def test_git_checks_commit_scopes_footers_and_the_spec_card(self):
        conventions = ("[conventions]\ncommit_scopes = [\"fleet\", \"release\"]\n"
                       "commit_footers = [\"Refs\", \"BREAKING CHANGE\"]\ncommit_ref = \"Refs: {tracker_ref}\"\n")
        self.write(".harness/config.toml", CONFIG.replace("[conventions]\n", conventions))
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\ntracker_ref: CLO-7"))
        _, out = self.run_cli("spec-check", "thing")
        self.assertIn("COMMIT FOOTER Refs: CLO-7", out)
        for message in ("feat(fleet): good\n\n- detail\n\nRefs: CLO-7",
                        "feat(fleet)!: drop it\n\nRefs: CLO-7\nBREAKING CHANGE: old agents stop",
                        "feat(api): wrong scope\n\nRefs: CLO-7",
                        "fix(fleet): extra footer\n\nRefs: CLO-7\nCo-Authored-By: Bot <b@example.invalid>",
                        "fix(fleet): other card\n\nRefs: CLO-8",
                        "fix(fleet): no blank line\nsecond line\n\nRefs: CLO-7"):
            self.git("commit", "-q", "--allow-empty", "-m", message)
        _, out = self.run_cli("git", "--spec", "CLO-7")
        self.assertIn("WARN commit scopes not in conventions.commit_scopes: 1", out)
        self.assertIn("(api) feat(api): wrong scope", out)
        self.assertIn("WARN commit footers not in conventions.commit_footers: 1", out)
        self.assertIn("Co-Authored-By: Bot", out)
        self.assertIn("WARN commits without the footer 'Refs: CLO-7': 1", out)
        self.assertIn("other card", out)
        self.assertIn("WARN commit subjects not followed by a blank line: 1", out)
        _, out = self.run_cli("git")
        self.assertNotIn("without the footer", out)

    PROOF_SPEC_AC = "- [ ] AC-2: the page shows the total\n  - method: proof\n  - how: scenario home: the page reads Total 3\n  - source: agent\n"

    def use_proof(self, **settings):
        lines = "".join(f"{k} = {v}\n" for k, v in settings.items())
        self.write(".harness/config.toml", CONFIG.replace("[naming]", "[proof]\n" + lines + "\n[naming]"))

    def test_proof_runs_the_script_and_finish_keeps_or_deletes_by_verdict(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC + self.PROOF_SPEC_AC)
        code, out = self.run_cli("spec-check", "thing")
        self.assertIn("method proof, but [proof] is off", out)
        self.write("proof.sh", "echo \"Total 3\" > \"$2/page.txt\"; printf 'x%.0s' $(seq 1 5000) > \"$2/shot.png\"\n")
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', keep='"failed"')
        self.assertEqual(self.run_cli("spec-check", "thing")[0], 0)
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "home")
        self.assertEqual(code, 0, out)
        self.assertIn("PROOF home PASS", out)
        self.assertRegex(out, r"page.txt 8 B sha256:[0-9a-f]{16}")
        self.assertIn("INLINE page.txt, run.log", out)
        folder = self.root / ".harness/proof/thing"
        _, out = self.run_cli("proof", "finish", "thing", "--verdict", "FAIL")
        self.assertIn("KEPT", out)
        self.assertTrue(folder.exists())
        _, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS")
        self.assertIn("home/shot.png 5000 B", out)
        self.assertIn("DELETED", out)
        self.assertFalse(folder.exists())

    def test_proof_fails_over_the_size_cap_and_never_deletes_an_unpublished_copy(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("proof.sh", "head -c 2000000 /dev/zero > \"$2/video.webm\"\n")
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', max_mb="1", keep='"none"',
                       publish='["tracker", "command"]', publish_command='"exit 4"')
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "big")
        self.assertEqual(code, 1)
        self.assertIn("over proof.max_mb = 1", out)
        code, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS")
        self.assertEqual(code, 2)
        self.assertIn("big/video.webm 2000000 B", out)
        self.assertIn("NEXT fire tracker event `proof`", out)
        _, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS", "--tracker", "ok")
        self.assertIn("PUBLISH command FAILED (exit 4)", out)
        self.assertIn("KEPT", out)
        self.assertTrue((self.root / ".harness/proof/thing/big/video.webm").exists())
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "Bad Name")
        self.assertIn("scenario names use", out)

    def test_stats_counts_first_pass_fix_rounds_and_recurring_findings(self):
        def report(name, spec, verdict, findings="", rules="", fix=False):
            body = (f"# Verify\n\nVerdict: **{verdict}** · State: `s`\nSpec: `.harness/specs/{spec}.md`\n\n"
                    f"## Findings (confirmed)\n{findings}\n## Rules to add\n{rules}\n")
            if fix:
                body += "## Fix round\nVerdict after fix: **PASS** · State: `t`\n"
            self.write(f".harness/reports/{name}.md", body)
        dup = "- [major] bloat/B3 src/a.py:1 — copy. Fix: reuse.\n"
        lint = "- ruff TID251: bans time.time. Message: \"use clock.now\". Catches: 1.\n"
        report("2026-01-01-a-verify", "2026-01-01-a", "PASS")
        report("2026-01-02-b-verify", "2026-01-02-b", "FAIL", dup, lint, fix=True)
        report("2026-01-03-c-verify", "2026-01-03-c", "FAIL", dup, lint)
        report("2026-01-04-c-verify", "2026-01-03-c", "PASS")
        code, out = self.run_cli("stats")
        self.assertEqual(code, 0, out)
        self.assertIn("STATS 3 spec(s), 4 verify report(s)", out)
        self.assertIn("FIRST-PASS 1/3 (33%)", out)
        self.assertIn("FIX ROUNDS per spec: avg 0.7, max 1", out)
        self.assertIn("bloat/B3: 2 specs", out)
        self.assertIn("ruff TID251: 2 specs", out)

    def test_naming_uses_rules_dirs_and_conventional_names(self):
        self.write("src/MyModule.py", "")
        self.write("src/user-card.tsx", "")
        self.write("src/UserCard.tsx", "")
        self.write("Bad_Dir/ok-file.py", "")
        self.write("LICENSE", "")
        code, out = self.run_cli("naming")
        self.assertEqual(code, 0)
        self.assertIn("src/MyModule.py (expected kebab-case)", out)
        self.assertIn("src/user-card.tsx (expected PascalCase)", out)
        self.assertNotIn("src/UserCard.tsx", out)
        self.assertIn("Bad_Dir/", out)
        self.assertNotIn("LICENSE", out)

    def test_inventory_reports_sizes(self):
        self.write("src/a.py", "1\n2\n3\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: a")
        code, out = self.run_cli("inventory")
        self.assertEqual(code, 0)
        self.assertIn("3 src/a.py", out)

    def test_worktree_uses_main_checkout_harness(self):
        self.write("src/app.py", "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: app")
        worktree = self.root.parent / (self.root.name + "-wt")
        self.git("worktree", "add", "-q", "-b", "feat/wt", str(worktree))
        try:
            (worktree / "src/new.py").write_text("y = 2\n")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "checks", "--only", "files-arg"],
                cwd=worktree, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("'src/new.py'", (self.root / ".harness/logs/files-arg.log").read_text())
            where = subprocess.run([sys.executable, str(SCRIPT), "where"], cwd=worktree,
                                   capture_output=True, text=True).stdout.strip()
            self.assertEqual(where, str(self.root / ".harness"))
        finally:
            self.git("worktree", "remove", "--force", str(worktree))

    def test_verify_mode_scans_only_changed_files(self):
        self.git("checkout", "-q", "main")
        self.write("old.log", "already tracked on main\n")
        self.write("old-key.pem", FAKE_KEY_HEADER + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", "chore: legacy files")
        self.git("checkout", "-q", "feat/thing")
        self.git("rebase", "-q", "main")
        self.write("src/new.py", "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: new")
        _, out = self.run_cli("git")
        self.assertNotIn("old.log", out)
        self.assertNotIn("old-key.pem", out)
        _, out = self.run_cli("git", "--history", "5")
        self.assertIn("old.log", out)
        self.assertIn("old-key.pem:1", out)

    def test_git_ignores_dirty_tree_outside_history_mode(self):
        self.write("src/wip.py", "z = 3\n")
        _, out = self.run_cli("git")
        self.assertNotIn("uncommitted", out)
        _, out = self.run_cli("git", "--history", "5")
        self.assertIn("WARN uncommitted or untracked changes in the working tree: 1", out)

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
    """).lstrip()

    def test_spec_check_accepts_a_good_spec_and_names_each_problem(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        code, out = self.run_cli("spec-check", "2026-01-01-thing.md")
        self.assertEqual(code, 0, out)
        bad = (self.SPEC.replace("status: approved", "status: done").replace("Docs: docs/guide.md#usage\n", "")
               .replace("  - method: test", "  - method: vibes").replace("  - source: agent\n", ""))
        self.write(".harness/specs/2026-01-01-bad.md", bad + "- [ ] AC-1: again\n  - method: test\n  - how: x\n  - source: user\n")
        code, out = self.run_cli("spec-check", "2026-01-01-bad.md")
        self.assertEqual(code, 1)
        for problem in ("status 'done'", "no 'Docs:' line", "AC-1: method must be", "AC-1: source must be", "AC-1 appears twice"):
            self.assertIn(problem, out)

    def test_a_spec_is_found_by_slug_or_tracker_card(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\ntracker_ref: CLO-7"))
        self.write(".harness/specs/2026-01-02-other.md", self.SPEC.replace("base: main", "base: main\ntracker_ref: CLO-17"))
        for arg in ("thing", "CLO-7", "clo-7"):
            code, out = self.run_cli("spec-check", arg)
            self.assertIn("2026-01-01-thing.md", out, arg)
        code, out = self.run_cli("spec-check", "CLO-1")
        self.assertNotEqual(code, 0)
        self.assertIn("spec not found", out)

    def test_scope_says_verified_only_for_a_pass_report_at_the_same_state(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("src/app.py", "x = 1\n")
        state = re.search(r"STATE (\w+)", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1]).group(1)
        report = ".harness/reports/2026-01-02-thing-verify.md"
        self.write(report, f"# Verify\n\nVerdict: **FAIL** · State: `{state}`\n")
        self.assertNotIn("VERIFIED", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1])
        self.write(report, f"# Verify\n\nVerdict: **FAIL** · State: `old`\n\n## Fix round\nVerdict after fix: **PASS** · State: `{state}`\n")
        self.assertIn("VERIFIED", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1])
        self.write("src/app.py", "x = 2\n")
        self.assertNotIn("VERIFIED", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1])

    def test_scope_lists_new_markdown_the_spec_does_not_name(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("docs/guide.md", "usage\n")
        self.write("NOTES.md", "summary of changes\n")
        self.write("README.md", "readme changed\n")
        out = self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1]
        self.assertIn("NEW MARKDOWN 1 file(s) not named in the spec", out)
        self.assertIn("  NOTES.md", out)
        self.assertNotIn("  docs/guide.md\n      ", out.split("NEW MARKDOWN")[1].split("STEPS")[0])
        self.assertNotIn("README.md", out.split("NEW MARKDOWN")[1].split("STEPS")[0])  # changed, not new

    def test_report_path_never_reuses_a_name(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        first = Path(self.run_cli("report-path", "--kind", "verify", "--spec", "2026-01-01-thing.md")[1].strip())
        self.assertRegex(first.name, r"^\d{4}-\d{2}-\d{2}-thing-verify\.md$")
        first.parent.mkdir(parents=True, exist_ok=True)
        first.write_text("x")
        second = Path(self.run_cli("report-path", "--kind", "verify", "--spec", "2026-01-01-thing.md")[1].strip())
        self.assertEqual(second.name, first.name.replace(".md", "-2.md"))
        audit = self.run_cli("report-path", "--kind", "audit", "--label", "src/api")[1].strip()
        self.assertRegex(audit, r"-audit-src-api\.md$")

    def test_context_groups_agent_text_by_when_it_loads(self):
        self.write("CLAUDE.md", "Rules. See @docs/extra.md\n")
        self.write("docs/extra.md", "x" * 400)
        self.write("docs/style.md", "y" * 800)
        self.write("pkg/CLAUDE.md", "nested\n")
        self.write(".claude/skills/demo/SKILL.md", "---\nname: demo\ndescription: Demo skill.\nlicense: MIT\n---\n" + "body " * 100)
        self.write(".claude/skills/demo/references/more.md", "z" * 4000)
        self.write("AGENTS.md", "for codex\n")
        self.write(".harness/config.toml", CONFIG.replace('ignore = ["gen/**"]', 'ignore = ["gen/**"]\ndocs = ["docs/extra.md"]'))
        code, out = self.run_cli("context")
        self.assertEqual(code, 0, out)
        always = out.split("ALWAYS")[1].split("PER AGENT")[0]
        self.assertIn("CLAUDE.md", always)
        self.assertIn("~100 docs/extra.md (@import from CLAUDE.md)", always)
        self.assertIn("~4 .claude/skills/demo (name + description)", always)  # license not counted
        self.assertIn("docs/extra.md (also always loaded)", out.split("PER AGENT")[1].split("PER REVIEW")[0])
        self.assertIn("~200 docs/style.md", out.split("PER REVIEW")[1])  # guide of the style-guide step
        on_demand = out.split("ON DEMAND")[1]
        self.assertIn("pkg/CLAUDE.md (when Claude works in its folder)", on_demand)
        self.assertIn("~1000 .claude/skills/demo (references", on_demand)
        self.assertIn("AGENTS.md", out.split("OTHER TOOLS")[1])

    def test_invalid_config_is_rejected(self):
        self.write(".harness/config.toml", '[[step]]\nid = "x"\nkind = "review"\n')
        code, out = self.run_cli("scope")
        self.assertEqual(code, 2)
        self.assertIn("needs 'skill' or 'guide'", out)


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


class WorkspaceTest(unittest.TestCase):
    """An env repo whose .harness/workspace.toml lists service repos under projects/."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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

    def run_cli(self, *args, cwd=None):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.ws,
                                capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def test_workspace_lists_repos_and_missing_configs(self):
        code, out = self.run_cli("workspace")
        self.assertEqual(code, 0, out)
        self.assertIn("2 repo(s) | 2 workspace step(s)", out)
        self.assertRegex(out, r"REPO api .*branch main \| 0 changed \| config yes")
        self.assertRegex(out, r"REPO web .*config MISSING")

    def test_repo_flag_runs_its_steps_in_the_repo_with_workspace_config(self):
        code, out = self.run_cli("--repo", "api", "checks", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS own", out)
        self.assertIn("in-api", (self.ws / ".harness/repos/api/logs/own.log").read_text())
        _, where = self.run_cli("--repo", "api", "where")
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))
        # From inside the repo, no flag needed.
        _, where = self.run_cli("where", cwd=self.ws / "projects/api")
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))

    def test_repo_config_inherits_workspace_tables_and_overrides_keys(self):
        repo = self.ws / "projects/api"
        subprocess.run(["git", "checkout", "-qb", "feat/x"], cwd=repo, check=True)
        self.write(repo, "a.txt", "a\n")
        self.commit(repo, "bad subject")
        code, out = self.run_cli("--repo", "api", "git")
        self.assertIn("commit subjects not matching conventions.commit_pattern: 1", out)  # inherited
        self.write(self.ws, ".harness/repos/api/config.toml", REPO_CONFIG + "[[step]]\nid = \"bad\"\nkind = \"command\"\nrun = \"seq 1 20; exit 1\"\n")
        code, out = self.run_cli("--repo", "api", "checks", "--all", "--only", "bad")
        self.assertEqual(code, 1)
        self.assertIn("  | 20", out)
        self.assertIn("  | 14", out)  # repo's tail_lines = 7 overrides the workspace's 3
        self.assertNotIn("  | 13", out)

    def test_a_repo_lists_its_own_commit_scopes(self):
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE.replace(
            "[conventions]\n", "[conventions]\ncommit_scopes = [\"shared\"]\n"))
        self.write(self.ws, ".harness/repos/api/config.toml", "[conventions]\ncommit_scopes = [\"fleet\"]\n" + REPO_CONFIG)
        repo = self.ws / "projects/api"
        subprocess.run(["git", "checkout", "-qb", "feat/x"], cwd=repo, check=True)
        for message in ("feat(fleet): ok", "feat(shared): only the workspace's"):
            subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", message], cwd=repo, check=True)
        _, out = self.run_cli("--repo", "api", "git")
        self.assertIn("commit scopes not in conventions.commit_scopes: 1", out)
        self.assertIn("(shared)", out)

    def test_workspace_proof_runs_a_workspace_script_and_warns_when_not_ignored(self):
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE.replace(
            "[checks]", "[proof]\nenabled = true\nrun = \"sh {workspace}/dev/proof.sh {scenario} {out}\"\n\n[checks]"))
        self.write(self.ws, "dev/proof.sh", "pwd > \"$2/where.txt\"\n")
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", "---\ntitle: X\nstatus: approved\ncreated: 2026-01-01\nbase: main\n---\n")
        code, out = self.run_cli("--repo", "api", "proof", "run", "x", "--scenario", "install")
        self.assertEqual(code, 0, out)
        self.assertIn("WARN this proof folder is not ignored", out)
        where = self.ws / ".harness/proof/x/install/where.txt"
        self.assertEqual(where.read_text().strip(), str(self.ws / "projects/api"))
        self.write(self.ws, ".gitignore", "projects/\n.harness/**/proof/\n")
        _, out = self.run_cli("proof", "run", "x", "--scenario", "install")
        self.assertNotIn("not ignored", out)

    def test_worktree_outside_the_workspace_still_finds_it(self):
        repo = self.ws / "projects/api"
        worktree = Path(self.tmp.name) / "api-wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/wt", str(worktree)], cwd=repo, check=True)
        _, where = self.run_cli("where", cwd=worktree)
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))

    def test_workspace_steps_run_from_the_workspace_root(self):
        code, out = self.run_cli("checks", "--workspace")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS both-repos-present", out)
        self.assertIn("PASS contract-sync", out)
        self.write(self.ws / "projects/web", "contract.txt", "v2\n")
        code, out = self.run_cli("checks", "--workspace", cwd=self.ws / "projects/web")
        self.assertEqual(code, 1, out)
        self.assertIn("RESULT FAIL: contract-sync", out)

    def test_state_covers_workspace_config_and_finds_workspace_specs(self):
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", "## Acceptance criteria\n- [ ] AC-1: works\n")
        state = lambda: re.search(r"STATE (\w+)", self.run_cli("--repo", "api", "scope", "--spec", "2026-01-01-x.md")[1]).group(1)
        first = state()
        self.assertEqual(first, state())
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE + "\n[models]\nreviewer = \"opus\"\n")
        self.assertNotEqual(first, state())

    def test_nested_repos_are_reported_before_a_workspace_exists(self):
        (self.ws / ".harness/workspace.toml").unlink()
        code, out = self.run_cli("workspace")
        self.assertIn("WORKSPACE none", out)
        self.assertIn("NESTED 2 git repo(s)", out)
        self.assertIn("projects/api", out)

    def test_spec_check_validates_repo_tags_in_a_workspace(self):
        spec = textwrap.dedent("""
            ---
            title: X
            status: approved
            created: 2026-01-01
            base: { api: main }
            repos: [api, nope]
            ---
            ## Goal
            g
            ## Approach
            a

            Docs: none
            ## Tasks
            - [ ] T1 [api]: a
            - [ ] T2: b
            - [ ] T3 [web]: c
            ## Acceptance criteria
            - [ ] AC-1: ok
              - method: test
              - how: t
              - source: agent
        """).lstrip()
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", spec)
        code, out = self.run_cli("spec-check", "2026-01-01-x.md")
        self.assertEqual(code, 1, out)
        self.assertIn("repos: 'nope' is not a workspace repo", out)
        self.assertIn("task T2 has no [repo] tag", out)
        self.assertIn("task T3: [web] is not in repos", out)

    def test_repo_without_config_points_to_its_workspace_path(self):
        code, out = self.run_cli("--repo", "web", "checks", "--all")
        self.assertEqual(code, 2)
        self.assertIn(str(self.ws / ".harness/repos/web/config.toml"), out)


if __name__ == "__main__":
    unittest.main()

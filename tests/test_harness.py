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

    def test_invalid_config_is_rejected(self):
        self.write(".harness/config.toml", '[[step]]\nid = "x"\nkind = "review"\n')
        code, out = self.run_cli("scope")
        self.assertEqual(code, 2)
        self.assertIn("needs 'skill' or 'guide'", out)


if __name__ == "__main__":
    unittest.main()

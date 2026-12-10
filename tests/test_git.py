"""Tests for the git subcommand: hygiene, branches, commits."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import CONFIG, HarnessCase

# Split so this file itself never matches the secret scan.
FAKE_KEY_HEADER = "-----BEGIN " + "PRIVATE KEY-----"


class GitTest(HarnessCase):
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
        self.assertRegex(out, r"(?m)^COMMIT FOOTER Refs: CLO-7$")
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


if __name__ == "__main__":
    unittest.main()

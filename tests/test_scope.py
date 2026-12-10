"""Tests for scope: changed files, matching steps, invariants, review sources."""

import re
import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class ScopeTest(HarnessCase):
    def test_scope_lists_changed_files_and_matching_steps(self):
        self.write("src/app.py", "x = 1\n")
        self.write("gen/out.py", "generated\n")
        code, out = self.run_cli("scope")
        self.assertEqual(code, 0)
        self.assertIn("CHANGED 1 files", out)
        self.assertRegex(out, r"(?m)^STATE [0-9a-f]{12}$")
        self.assertIn("src/app.py", out)
        self.assertNotIn("gen/out.py", out)
        self.assertIn("broken", out)
        self.assertNotIn("style-guide", out)

    def test_scope_resolves_review_sources(self):
        self.write("src/card.tsx", "")
        code, out = self.run_cli("scope")
        self.assertIn("MISSING guide docs/style.md", out)
        self.write("docs/style.md", "rules\n")
        code, out = self.run_cli("scope")
        self.assertIn(str(self.root / "docs/style.md"), out)

    def test_no_changes_means_nothing_to_check(self):
        code, out = self.run_cli("checks")
        self.assertEqual(code, 0)
        self.assertIn("nothing to check", out)

    def test_invariants_are_listed_by_scope_and_named_when_their_step_fails(self):
        config = self.root / ".harness/config.toml"
        base = config.read_text()
        config.write_text(base + '\n[[invariant]]\nid = "INV-1"\nstatement = "x"\ncheck = "nope"\n')
        code, out = self.run_cli("scope")
        self.assertNotEqual(code, 0)
        self.assertIn("check 'nope' is not the id of a command step", out)
        config.write_text(base + textwrap.dedent("""
            [[invariant]]
            id = "INV-1"
            statement = "Source code never shells out."
            check = "broken"
            paths = ["src/**"]

            [[invariant]]
            id = "INV-2"
            statement = "Every handler checks the tenant."
            paths = ["src/**"]

            [[invariant]]
            id = "INV-3"
            statement = "Docs build."
            paths = ["docs/**"]
        """))
        self.write("src/app.py", "x = 1\n")
        code, out = self.run_cli("scope")
        self.assertEqual(code, 0, out)
        self.assertIn("INVARIANTS 2 (1 enforced by a step, 1 review-only)", out)
        self.assertIn("INV-1 step broken: Source code never shells out.", out)
        self.assertIn("INV-2 review-only: Every handler checks the tenant.", out)
        self.assertNotIn("INV-3", out)
        self.assertIn("WARN 1 invariant(s) without a deterministic check", out)
        code, out = self.run_cli("checks", "--only", "broken")
        self.assertIn("invariant INV-1 broken;", out)

    def test_scope_says_verified_only_for_a_pass_report_at_the_same_state(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("src/app.py", "x = 1\n")
        state = re.search(r"STATE (\w+)", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1]).group(1)
        report = ".harness/reports/2026-01-02-thing-verify.md"
        self.write(report, f"# Verify\n\nVerdict: **FAIL** · State: `{state}`\n")
        self.assertNotIn("VERIFIED", self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1])
        self.write(report, f"# Verify\n\nVerdict: **FAIL** · State: `old`\n\n## Fix round\nVerdict after fix: **PASS** · State: `{state}`\n")
        (self.root / ".harness/timing.json").unlink()
        self.assertRegex(self.run_cli("scope", "--spec", "2026-01-01-thing.md")[1], r"(?m)^VERIFIED ")
        self.assertFalse((self.root / ".harness/timing.json").exists())  # a verified spec opens no start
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

    def test_invalid_config_is_rejected(self):
        self.write(".harness/config.toml", '[[step]]\nid = "x"\nkind = "review"\n')
        code, out = self.run_cli("scope")
        self.assertEqual(code, 2)
        self.assertIn("needs 'skill' or 'guide'", out)


if __name__ == "__main__":
    unittest.main()

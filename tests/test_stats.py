"""Tests for stats."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class StatsTest(HarnessCase):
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

    def test_stats_shows_the_median_wall_time_of_the_pass_reports_that_have_one(self):
        def report(name, spec, verdict, wall=""):
            self.write(f".harness/reports/{name}.md", f"# V\n\nVerdict: **{verdict}** \u00b7 State: `s`\n{wall}Spec: `.harness/specs/{spec}.md`\n")
        report("2026-01-01-a-verify", "2026-01-01-a", "PASS")
        self.assertNotIn("WALL TIME", self.run_cli("stats")[1])
        report("2026-01-02-b-verify", "2026-01-02-b", "PASS", "Wall time: 10 min\n")
        report("2026-01-03-c-verify", "2026-01-03-c", "FAIL", "Wall time: 99 min\n")
        report("2026-01-04-d-verify", "2026-01-04-d", "PASS", "Wall time: 40 min\n")
        report("2026-01-05-e-verify", "2026-01-05-e", "PASS", "Wall time: 20 min\n")
        self.assertIn("WALL TIME to verified: median 20 min over 3 spec(s)\n", self.run_cli("stats")[1])


if __name__ == "__main__":
    unittest.main()

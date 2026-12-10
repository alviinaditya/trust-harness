"""Tests for spec-check, spec lookup and report paths."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class SpecsTest(HarnessCase):
    def test_spec_check_accepts_a_good_spec_and_names_each_problem(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        code, out = self.run_cli("spec-check", "2026-01-01-thing.md")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"(?m)^SPEC .*thing\.md$")
        self.assertRegex(out, r"(?m)^RESULT PASS$")
        bad = (self.SPEC.replace("status: approved", "status: done").replace("Docs: docs/guide.md#usage\n", "")
               .replace("  - method: test", "  - method: vibes").replace("  - source: agent\n", ""))
        self.write(".harness/specs/2026-01-01-bad.md", bad + "- [ ] AC-1: again\n  - method: test\n  - how: x\n  - source: user\n")
        code, out = self.run_cli("spec-check", "2026-01-01-bad.md")
        self.assertEqual(code, 1)
        for problem in ("status 'done'", "no 'Docs:' line", "AC-1: method must be", "AC-1: source must be", "AC-1 appears twice"):
            self.assertIn(problem, out)

    def test_spec_check_wants_positive_and_negative_cases(self):
        only_happy = self.SPEC.split("- [ ] AC-3")[0]
        self.write(".harness/specs/2026-01-01-thing.md", only_happy)
        code, out = self.run_cli("spec-check", "thing")
        self.assertEqual(code, 1)
        self.assertIn("no AC with case: negative", out)
        self.write(".harness/specs/2026-01-01-thing.md", only_happy + "\nNegative cases: none — a read-only label\n")
        self.assertEqual(self.run_cli("spec-check", "thing")[0], 0)
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("  - case: positive\n", ""))
        code, out = self.run_cli("spec-check", "thing")
        self.assertIn("AC-1: case must be one of", out)
        self.assertIn("no AC with case: positive", out)
        default = "- [ ] AC-4: All blocking steps pass.\n  - method: command\n  - how: checks\n  - source: default\n"
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC + default)
        self.assertEqual(self.run_cli("spec-check", "thing")[0], 0)

    def test_spec_check_flags_steps_that_are_not_optional(self):
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text() + self.OPTIONAL)
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\nsteps: [e2e]"))
        self.assertEqual(self.run_cli("spec-check", "thing")[0], 0)
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\nsteps: [e2e, ok, ghost]"))
        code, out = self.run_cli("spec-check", "thing")
        self.assertEqual(code, 1)
        self.assertIn("'ok' is not the id of an optional step", out)
        self.assertIn("'ghost' is not the id of an optional step", out)

    def test_spec_check_flags_steps_when_the_config_has_none(self):
        self.write(".harness/config.toml", "[checks]\ntail_lines = 5\n")
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\nsteps: [ghost]"))
        code, out = self.run_cli("spec-check", "thing")
        self.assertEqual(code, 1)
        self.assertIn("'ghost' is not the id of an optional step", out)

    def test_a_spec_is_found_by_slug_or_tracker_card(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC.replace("base: main", "base: main\ntracker_ref: CLO-7"))
        self.write(".harness/specs/2026-01-02-other.md", self.SPEC.replace("base: main", "base: main\ntracker_ref: CLO-17"))
        for arg in ("thing", "CLO-7", "clo-7"):
            code, out = self.run_cli("spec-check", arg)
            self.assertIn("2026-01-01-thing.md", out, arg)
        code, out = self.run_cli("spec-check", "CLO-1")
        self.assertNotEqual(code, 0)
        self.assertIn("spec not found", out)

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


if __name__ == "__main__":
    unittest.main()

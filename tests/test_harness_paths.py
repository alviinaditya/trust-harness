"""Tests for the harness paths: symlinked ledgers, reports, logs and timing are refused."""

import json
import re
import shutil
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class HarnessPathsTest(HarnessCase):
    def test_a_symlinked_ledger_or_report_is_refused_and_nothing_outside_is_written(self):
        victim = Path(self.state_tmp.name) / "victim.json"
        (self.root / ".harness/findings.json").symlink_to(victim)  # dangling
        for args in (("findings", "show"), ("findings", "set", "F-1", "--status", "open")):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 2, out)
            self.assertIn("symlink", out)
        self.assertFalse(victim.exists())
        (self.root / ".harness/findings.json").unlink()
        reports = self.root / ".harness/reports"
        reports.mkdir(parents=True)
        slug = re.sub(r"[^a-z0-9._-]+", "-", f"{time.strftime('%Y-%m-%d')}-audit-x")
        (reports / f"{slug}.md").symlink_to(victim)
        code, out = self.run_cli("report-path", "audit", "--label", "x")
        self.assertEqual(code, 2, out)
        self.assertFalse(victim.exists())
        victim.write_text("Verdict: **FAIL**\n## Gates\nchecks: RESULT PASS\n")
        (reports / "v-verify.md").symlink_to(victim)
        code, out = self.run_cli("verdict", str(reports / "v-verify.md"))
        self.assertEqual(code, 2, out)
        self.assertIn("**FAIL**", victim.read_text())

    def test_findings_record_refuses_a_report_outside_the_harness_or_through_a_symlink(self):
        victim = Path(self.state_tmp.name) / "victim-verify.md"
        victim.write_text("# Verify\n\n## Findings (confirmed)\n- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x.\n\nDropped as unconfirmed: 0\n")
        before = victim.read_bytes()
        reports = self.root / ".harness/reports"
        reports.mkdir(parents=True)
        (reports / "link-verify.md").symlink_to(victim)
        for report in (str(victim), str(reports / "link-verify.md")):
            code, out = self.run_cli("findings", "record", report)
            self.assertEqual(code, 2, out)
        self.assertEqual(victim.read_bytes(), before)
        self.assertFalse((self.root / ".harness/findings.json").exists())

    def test_a_symlinked_harness_home_is_refused_and_nothing_outside_is_written(self):
        outside = Path(self.state_tmp.name) / "outside"
        shutil.move(self.root / ".harness", outside)
        (self.root / ".harness").symlink_to(outside)
        (outside / "specs").mkdir()
        (outside / "specs/2026-01-01-thing.md").write_text(self.SPEC)
        (outside / "findings.json").write_text(json.dumps({"findings": {}, "next_id": 1, "runs": []}))
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"')

        def snapshot():
            return {str(p.relative_to(outside)): p.read_bytes() for p in sorted(outside.rglob("*")) if p.is_file()}

        before = snapshot()
        for args in (("findings", "set", "F-1", "--status", "open"), ("checks", "--all"),
                     ("proof", "finish", "thing", "--verdict", "PASS"), ("report-path", "--kind", "audit", "--label", "x")):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 2, (args, out))
            self.assertIn("symlink", out, args)
        self.assertEqual(snapshot(), before)

    def test_symlinked_log_paths_are_refused_and_nothing_outside_is_written(self):
        outside = Path(self.state_tmp.name) / "outside"
        outside.mkdir()
        self.step_config("ok", "echo fine")
        (self.root / ".harness/logs").symlink_to(outside)
        code, out = self.run_cli("checks", "--all")
        self.assertEqual(code, 2, out)
        self.assertEqual(list(outside.iterdir()), [])
        (self.root / ".harness/logs").unlink()
        victim = outside / "victim.txt"
        victim.write_text("keep\n")
        (self.root / ".harness/logs").mkdir()
        (self.root / ".harness/logs/ok.log").symlink_to(victim)
        code, out = self.run_cli("checks", "--all")
        self.assertEqual(code, 2, out)
        self.assertEqual(victim.read_text(), "keep\n")

    def test_a_symlinked_timing_file_is_refused_and_nothing_outside_is_written(self):
        report = self.evidence_report(("PASS",) * 6)
        victim = Path(self.state_tmp.name) / "victim.json"
        (self.root / ".harness/timing.json").symlink_to(victim)
        before = Path(report).read_text()
        for args in (("scope", "--spec", "x"), ("verdict", report)):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 2, out)
            self.assertIn("symlink", out)
        self.assertFalse(victim.exists())
        self.assertNotIn("VERDICT", out)
        self.assertNotIn("Wall time:", Path(report).read_text())
        self.assertEqual(Path(report).read_text(), before)


if __name__ == "__main__":
    unittest.main()

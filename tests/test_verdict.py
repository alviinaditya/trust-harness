"""Tests for verdicts, evidence lines and wall time."""

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class VerdictTest(HarnessCase):
    def test_verdict_passes_a_clean_report_and_fails_on_a_failing_ac(self):
        report = self.verdict_report(acs=("PASS", "PASS (fix round 1; was FAIL)"))
        code, out = self.run_cli("verdict", report)
        self.assertEqual((code, out), (0, "VERDICT PASS\n"))
        code, out = self.run_cli("verdict", self.verdict_report(acs=("PASS", "FAIL")))
        self.assertEqual(code, 1)
        self.assertIn("VERDICT FAIL", out)
        self.assertRegex(out, r"(?m)^REASON AC-2 is FAIL$")

    def test_verdict_counts_passed_acs_by_method_and_writes_the_evidence_line_once(self):
        report = self.evidence_report(("PASS", "PASS", "PASS", "PASS", "FAIL", "UNVERIFIED"))
        want = "3 executed (test/command/proof), 1 judged (review), 0 manual"
        code, out = self.run_cli("verdict", report)
        self.assertRegex(out, r"(?m)^EVIDENCE " + re.escape(want) + "$")
        self.assertLess(out.index("VERDICT"), out.index("EVIDENCE"))
        self.run_cli("verdict", report)
        lines = Path(report).read_text().splitlines()
        self.assertEqual(sum(l.startswith("Evidence: ") for l in lines), 1)
        at = next(i for i, l in enumerate(lines) if l.startswith("Verdict:"))
        self.assertEqual(lines[at + 1], f"Evidence: {want}")
        self.assertTrue(lines[at + 2].startswith("Spec: "))

    def test_verdict_writes_the_wall_time_below_evidence_and_a_rerun_replaces_it(self):
        report = self.evidence_report(("FAIL",) + ("PASS",) * 5)
        self.run_cli("scope", "--spec", "x")
        self.age_start(30)
        self.assertEqual(self.run_cli("verdict", report)[0], 1)
        lines = Path(report).read_text().splitlines()
        at = next(i for i, l in enumerate(lines) if l.startswith("Evidence: "))
        self.assertEqual(lines[at + 1], "Wall time: 30 min")
        self.assertTrue(lines[at + 2].startswith("Spec: "))
        self.age_start(15)  # the fix round: the start is still open after a FAIL
        Path(report).write_text(Path(report).read_text().replace("| AC-1 | FAIL", "| AC-1 | PASS", 1))
        self.assertEqual(self.run_cli("verdict", report)[0], 0)
        self.assertIn("\nWall time: 45 min\nSpec: ", Path(report).read_text())
        self.assertEqual(Path(report).read_text().count("Wall time: "), 1)

    def test_a_pass_verdict_closes_the_start_but_fail_and_incomplete_leave_it_open(self):
        report = self.evidence_report(("FAIL",) + ("PASS",) * 5)
        self.run_cli("scope", "--spec", "x")
        self.run_cli("verdict", report)
        self.assertIn("x", self.timing())
        Path(report).write_text(Path(report).read_text().replace("| AC-1 | FAIL", "| AC-1 | UNVERIFIED", 1))
        self.assertEqual(self.run_cli("verdict", report)[0], 1)
        self.assertIn("x", self.timing())
        Path(report).write_text(Path(report).read_text().replace("| AC-1 | UNVERIFIED", "| AC-1 | PASS", 1))
        self.assertEqual(self.run_cli("verdict", report)[0], 0)
        self.assertNotIn("x", self.timing())
        self.run_cli("verdict", report)  # a forced rerun keeps the PASS report's line
        self.assertEqual(Path(report).read_text().count("Wall time: 1 min"), 1)
        self.run_cli("scope", "--spec", "x")
        self.assertIn("x", self.timing())

    def test_verdict_without_a_start_warns_and_writes_no_wall_time(self):
        report = self.evidence_report(("PASS",) * 6)
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 0, out)
        self.assertIn("WARN no start time for 2026-12-09-x.md\n", out)
        self.assertIn("VERDICT PASS", out)
        self.assertNotIn("Wall time:", Path(report).read_text())

    def test_a_malformed_timing_file_dies_before_any_verdict(self):
        report = self.evidence_report(("PASS",) * 6)
        before = Path(report).read_text()
        for bad in ("[]", '{"x": {"started": "a"}}', '{"x": 5}', "{"):
            (self.root / ".harness/timing.json").write_text(bad)
            for args in (("scope", "--spec", "x"), ("verdict", report)):
                code, out = self.run_cli(*args)
                self.assertEqual(code, 2, out)
                self.assertIn("is corrupt: fix or delete it", out)
                self.assertNotIn("VERDICT", out)
            self.assertEqual(Path(report).read_text(), before)

    def test_an_incomplete_report_loses_a_wall_time_line_the_model_wrote(self):
        report = self.evidence_report(("PASS",) * 5 + ("UNVERIFIED",))
        Path(report).write_text(Path(report).read_text().replace("\nSpec: ", "\nWall time: 99 min\nSpec: ", 1)
                                .replace("**PASS**", "**INCOMPLETE**", 1))
        self.assertEqual(self.run_cli("verdict", report)[0], 1)
        self.assertNotIn("Wall time:", Path(report).read_text())

    def test_verdict_replaces_a_stale_evidence_line_and_keeps_crlf(self):
        report = self.evidence_report(("PASS",) * 5)
        text = Path(report).read_text().replace("\nSpec:", "\nEvidence: old\nSpec:", 1)
        Path(report).write_bytes(text.replace("\n", "\r\n").encode())
        self.run_cli("verdict", report)
        data = Path(report).read_bytes()
        self.assertEqual(data.count(b"Evidence: "), 1)
        self.assertIn(b"Evidence: 3 executed (test/command/proof), 1 judged (review), 1 manual\r\nSpec: ", data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_verdict_writes_no_evidence_for_spec_none_and_counts_unknown_acs(self):
        report = self.verdict_report(acs=("PASS",))
        Path(report).write_text(Path(report).read_text().replace("\n\n## Acceptance", "\nSpec: none\n\n## Acceptance", 1))
        before = Path(report).read_bytes()
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        self.assertEqual(Path(report).read_bytes(), before)
        Path(report).write_text(Path(report).read_text().replace("\nSpec:", "\nEvidence: old\nSpec:", 1))
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        self.assertNotIn("Evidence:", Path(report).read_text())
        report = self.evidence_report(("PASS",) * 7)
        code, out = self.run_cli("verdict", report)
        self.assertIn("EVIDENCE 4 executed (test/command/proof), 1 judged (review), 1 manual, 1 unknown\n", out)

    def test_verdict_with_a_missing_spec_warns_and_still_exits_by_the_verdict(self):
        report = self.evidence_report(("PASS", "FAIL"), spec="2026-12-09-x")
        (self.root / ".harness/specs/2026-12-09-x.md").unlink()
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1)
        self.assertIn("VERDICT FAIL\n", out)
        self.assertIn("WARN spec not found: .harness/specs/2026-12-09-x.md; no Evidence line\n", out)
        self.assertNotIn("EVIDENCE", out)
        text = Path(report).read_text()
        self.assertIn("Verdict: **FAIL**", text)
        self.assertNotIn("Evidence:", text)

    def test_verdict_takes_the_last_checks_result_line(self):
        fail, ok = "checks: RESULT FAIL (test 1s)", "checks: RESULT PASS (test 1s)"
        code, out = self.run_cli("verdict", self.verdict_report(gates=fail))
        self.assertEqual(code, 1)
        self.assertIn("REASON checks: RESULT FAIL", out)
        code, out = self.run_cli("verdict", self.verdict_report(gates=fail, tail=f"\n## Fix round 1\n{ok}\n"))
        self.assertEqual((code, out), (0, "VERDICT PASS\n"))
        code, out = self.run_cli("verdict", self.verdict_report(gates=ok, tail=f"\n## Fix round 1\n{fail}\n"))
        self.assertEqual(code, 1)

    def test_verdict_reads_gate_lines_only_from_gates_and_fix_rounds(self):
        quote = "- [minor] practice/P1 a.py:1 \u2014 prints checks: RESULT FAIL. Fix: x."
        report = self.verdict_report(findings=quote, tail="\n1. rerun so checks: RESULT FAIL clears\ncore checks: RESULT FAIL\n")
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        gates = "api checks: RESULT FAIL (t 1s)\nweb checks: RESULT PASS (t 1s)"
        code, out = self.run_cli("verdict", self.verdict_report(gates=gates))
        self.assertEqual(code, 1)
        self.assertIn("REASON api checks: RESULT FAIL", out)

    def test_verdict_keeps_each_repos_gate_result_until_that_repo_reruns(self):
        gates = "api checks: RESULT FAIL (t 1s)\nweb checks: RESULT PASS (t 1s)"
        code, out = self.run_cli("verdict", self.verdict_report(gates=gates, tail="\n## Fix round 1\nweb checks: RESULT PASS (t 1s)\n"))
        self.assertEqual(code, 1)
        self.assertIn("REASON api checks: RESULT FAIL", out)
        code, out = self.run_cli("verdict", self.verdict_report(gates=gates, tail="\n## Fix round 1\napi checks: RESULT PASS (t 1s)\n"))
        self.assertEqual((code, out), (0, "VERDICT PASS\n"))

    def test_verdict_fails_closed_on_a_gate_line_not_on_its_own_line(self):
        inline = "## Fix round 1\nRerun done, so checks: RESULT PASS (t 1s) now.\n"
        code, out = self.run_cli("verdict", self.verdict_report(tail="\n" + inline))
        self.assertEqual(code, 1)
        self.assertIn("VERDICT INCOMPLETE", out)
        self.assertIn("must stand on its own", out)
        code, out = self.run_cli("verdict", self.verdict_report(gates="Everything passed: checks: RESULT PASS (t 1s)"))
        self.assertEqual(code, 1)
        self.assertIn("VERDICT INCOMPLETE", out)
        self.assertIn("REASON ## Gates has no", out)
        code, out = self.run_cli("verdict", self.verdict_report(gates="none"))
        self.assertIn("REASON ## Gates has no", out)
        mixed = "checks: RESULT PASS (t 1s)\n- api checks: RESULT FAIL"
        code, out = self.run_cli("verdict", self.verdict_report(gates=mixed))
        self.assertEqual(code, 1)
        self.assertIn("VERDICT INCOMPLETE", out)
        self.assertIn("REASON ## Gates has 'checks: RESULT' inside a sentence", out)
        code, out = self.run_cli("verdict", self.verdict_report(tail="\n## Fix round 1\nchecks: RESULT PASS (t 1s)\n- api checks: RESULT FAIL\n"))
        self.assertEqual(code, 1)
        self.assertIn("REASON a fix round has 'checks: RESULT' inside a sentence", out)

    def test_verdict_is_incomplete_for_the_skipped_steps_template_form(self):
        gates = "checks: RESULT PASS (ok 0s)\nskipped steps: e2e (--only, blocking)"
        code, out = self.run_cli("verdict", self.verdict_report(gates=gates))
        self.assertEqual(code, 1)
        self.assertIn("REASON e2e was skipped by --only (blocking)", out)

    def test_verdict_counts_a_finding_whose_ledger_entry_is_a_different_finding(self):
        major = "- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x."
        report = self.verdict_report(findings=major)
        self.run_cli("findings", "record", report)
        self.run_cli("findings", "set", "F-1", "--status", "fixed", "--ref", "abc123")
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        other = self.verdict_report(findings=major.replace("P7", "P9").replace("a.py", "c.py") + " [F-1 new]")
        self.assertEqual(self.run_cli("verdict", other)[0], 1)

    def test_verdict_follows_a_merged_finding_to_the_live_one(self):
        report = self.merged_pair()
        ledger = json.loads((self.root / ".harness/findings.json").read_text())
        self.assertEqual(ledger["merged"], {"F-2": {"into": "F-1", "rule": "practice/P7", "path": "src/a.py"}})
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1)
        self.assertIn("(F-2)", out)  # F-1 is open, so the merged line still fails
        self.run_cli("findings", "set", "F-1", "--status", "fixed", "--ref", "abc123")
        code, out = self.run_cli("verdict", report)
        self.assertEqual((code, out.splitlines()[0]), (0, "VERDICT PASS"))

    def test_verdict_matches_a_merged_line_on_its_own_rule_and_path(self):
        self.write("src/a.py", "x = 1\ny = 2\n")
        self.write("src/b.py", "z = 3\n")
        report = self.verdict_report(findings="- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x.\n"
                                              "- [major] practice/P9 src/a.py:2 \u2014 other rule. Fix: y.")
        self.run_cli("findings", "record", report)
        self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")
        self.run_cli("findings", "set", "F-1", "--status", "fixed", "--ref", "abc123")
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        text = Path(report).read_text()
        for edit in (("P9", "P8"), ("src/a.py:2", "src/b.py:1")):
            Path(report).write_text(text.replace(*edit))
            code, out = self.run_cli("verdict", report)
            self.assertEqual(code, 1, edit)
            self.assertIn("(F-2)", out)

    def test_verdict_follows_chained_merges_and_dies_on_loops_and_dangling_aliases(self):
        lines = self.three_findings()
        self.assertIn("MERGED F-3", self.run_cli("findings", "resolve", "F-3", "--same-as", "F-2")[1])
        self.assertIn("MERGED F-2", self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")[1])
        path = self.root / ".harness/findings.json"
        ledger = json.loads(path.read_text())
        self.assertEqual({k: v["into"] for k, v in ledger["merged"].items()}, {"F-2": "F-1", "F-3": "F-2"})
        report = self.verdict_report(findings=lines[2] + " [F-3 new]")
        self.run_cli("findings", "set", "F-1", "--status", "fixed", "--ref", "abc123")
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        for into, message in (("F-3", "alias loop"), ("F-9", "not in the ledger")):
            ledger["merged"]["F-2"]["into"] = into
            path.write_text(json.dumps(ledger))
            code, out = self.run_cli("verdict", report)
            self.assertNotEqual(code, 0)
            self.assertIn(message, out)

    def test_verdict_parses_a_crlf_report(self):
        report = self.verdict_report(acs=("PASS",), gates="checks: RESULT FAIL (t 1s)")
        Path(report).write_bytes(Path(report).read_bytes().replace(b"\n", b"\r\n"))
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1)
        self.assertIn("REASON checks: RESULT FAIL", out)

    def test_verdict_counts_findings_at_or_above_fail_on_unless_the_ledger_resolved_them(self):
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text() + '\n[verify]\nfail_on = "major"\n')
        major = "- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x."
        minor = "- [minor] practice/P8 src/b.py:2 \u2014 meh. Fix: y."
        report = self.verdict_report(findings=minor)
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        report = self.verdict_report(findings=f"{major}\n{minor}")
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1)
        self.assertIn("REASON [major] practice/P7 src/a.py:1", out)
        self.assertNotIn("P8", out)
        config.write_text(config.read_text().replace('"major"', '"minor"'))
        self.assertIn("REASON [minor] practice/P8 src/b.py:2", self.run_cli("verdict", self.verdict_report(findings=minor))[1])
        report = self.verdict_report(findings=f"{major}\n{minor}")
        self.run_cli("findings", "record", report)
        self.assertEqual(self.run_cli("verdict", report)[0], 1)
        self.run_cli("findings", "set", "F-1", "--status", "fixed", "--ref", "abc123")
        code, out = self.run_cli("verdict", report)
        self.assertIn("REASON [minor] practice/P8", out)
        self.assertNotIn("P7", out)
        config.write_text(config.read_text().replace('"minor"', '"major"'))
        self.assertEqual(self.run_cli("verdict", report)[0], 0)

    def test_verdict_is_incomplete_for_unverified_acs_and_blocking_only_skips_in_gates(self):
        code, out = self.run_cli("verdict", self.verdict_report(acs=("PASS", "UNVERIFIED")))
        self.assertEqual(code, 1)
        self.assertIn("VERDICT INCOMPLETE", out)
        self.assertIn("REASON AC-2 is UNVERIFIED", out)
        gates = "checks: RESULT PASS (ok 0s)\nSKIPPED e2e (--only, blocking)"
        code, out = self.run_cli("verdict", self.verdict_report(gates=gates))
        self.assertIn("VERDICT INCOMPLETE", out)
        self.assertIn("REASON e2e was skipped by --only (blocking)", out)
        for kind in ("advisory", "optional"):
            gates = f"checks: RESULT PASS (ok 0s)\nSKIPPED e2e (--only, {kind})"
            self.assertEqual(self.run_cli("verdict", self.verdict_report(gates=gates))[0], 0)
        outside = self.verdict_report(tail="\n## Fix rounds\nSKIPPED e2e (--only, blocking)\n")
        self.assertEqual(self.run_cli("verdict", outside), (0, "VERDICT PASS\n"))

    def test_verdict_rewrites_only_the_header_token_and_refuses_a_report_without_one(self):
        report = self.verdict_report(acs=("FAIL",), header="PASS")
        before = Path(report).read_bytes()
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1)
        self.assertIn("CHANGED PASS -> FAIL", out)
        after = Path(report).read_bytes()
        self.assertEqual(after, before.replace(b"**PASS**", b"**FAIL**", 1))
        self.assertNotIn("CHANGED", self.run_cli("verdict", report)[1])
        self.assertEqual(Path(report).read_bytes(), after)
        bare = self.root / ".harness/reports/bare.md"
        bare.write_text("# Verify\n\n| AC-1 | PASS | x |\n")
        code, out = self.run_cli("verdict", str(bare))
        self.assertEqual(code, 2)
        self.assertEqual(bare.read_text(), "# Verify\n\n| AC-1 | PASS | x |\n")


if __name__ == "__main__":
    unittest.main()

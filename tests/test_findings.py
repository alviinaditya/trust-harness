"""Tests for the findings ledger."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class FindingsTest(HarnessCase):
    def test_findings_record_refuses_malformed_finding_lines_and_writes_nothing(self):
        self.write("src/a.py", "x = 1\n")
        good = "- [major] practice/P7 src/a.py:1 — bad. Fix: x."
        for bad in ("1. [major] practice/P7 src/a.py:1 — bad. Fix: x.",
                    "* [major] practice/P7 src/a.py:1 — bad. Fix: x.",
                    "- [major] practice/P7 src/a.py:1 bad. Fix: x."):
            report = self.findings_report("2026-01-01-kb-1-verify", good, bad)
            before = (Path(report).read_bytes(), self.ledger_bytes())
            code, out = self.run_cli("findings", "record", report)
            self.assertNotEqual(code, 0, out)
            self.assertIn(f"MALFORMED {bad}", out)
            self.assertEqual((Path(report).read_bytes(), self.ledger_bytes()), before)

    def ledger_bytes(self):
        path = self.root / ".harness/findings.json"
        return path.read_bytes() if path.exists() else b""

    def test_findings_record_accepts_non_finding_lines(self):
        for name, lines in (("2026-01-01-kb-1-verify", ["None.", "Suppressed by the ledger: F-1 accepted (was [major])"]),
                            ("2026-01-02-audit", ["None."])):
            code, out = self.run_cli("findings", "record", self.findings_report(name, *lines, dropped=2))
            self.assertEqual(code, 0, out)
            self.assertIn("RECORDED 0 finding(s)", out)
        self.write(".harness/reports/2026-01-03-audit.md",
                            "## Findings by area\n### src\nNone.\n### lib\nNone.\n\n## Rules to add\n")
        code, out = self.run_cli("findings", "record", str(self.root / ".harness/reports/2026-01-03-audit.md"))
        self.assertEqual(code, 0, out)
        self.assertIn("RECORDED 0 finding(s)", out)

    def test_findings_record_records_an_empty_run_again_but_not_one_with_findings(self):
        self.write("src/a.py", "x = 1\n")
        report = self.findings_report("2026-01-01-kb-1-verify")
        self.assertIn("RECORDED 0 finding(s)", self.run_cli("findings", "record", report)[1])
        self.assertIn("RECORDED 0 finding(s)", self.run_cli("findings", "record", self.findings_report("2026-01-02-kb-2-verify"))[1])
        report = self.findings_report("2026-01-01-kb-1-verify", "- [major] practice/P7 src/a.py:1 — bad. Fix: x.")
        code, out = self.run_cli("findings", "record", report)
        self.assertIn("NEW F-1", out)
        runs = json.loads((self.root / ".harness/findings.json").read_text())["runs"]
        self.assertEqual([(run["report"][:10], run["found"]) for run in runs],
                         [("2026-01-01", ["F-1"]), ("2026-01-02", [])])
        before = (Path(report).read_bytes(), self.ledger_bytes())
        self.assertIn("RECORDED already", self.run_cli("findings", "record", report)[1])
        self.assertEqual((Path(report).read_bytes(), self.ledger_bytes()), before)

    def test_findings_record_tags_only_the_untagged_lines_a_fix_round_added(self):
        self.write("src/a.py", "x = 1\ny = 2\n")
        one = "- [major] practice/P7 src/a.py:1 \u2014 bad. Fix: x."
        two = "- [major] practice/P8 src/a.py:2 \u2014 worse. Fix: y."
        report = self.findings_report("2026-01-01-kb-1-verify", one)
        self.run_cli("findings", "record", report)
        tagged = Path(report).read_text()
        self.assertIn("Fix: x. [F-1 new]", tagged)
        Path(report).write_text(tagged.replace("[F-1 new]", "[F-1 new]\n" + two))
        code, out = self.run_cli("findings", "record", report)
        self.assertIn("NEW F-2", out)
        text = Path(report).read_text()
        self.assertIn("Fix: x. [F-1 new]", text)
        self.assertIn("Fix: y. [F-2 new]", text)
        runs = json.loads((self.root / ".harness/findings.json").read_text())["runs"]
        self.assertEqual(runs[0]["found"], ["F-1", "F-2"])
        before = (Path(report).read_bytes(), self.ledger_bytes())
        self.assertIn("RECORDED already", self.run_cli("findings", "record", report)[1])
        self.assertEqual((Path(report).read_bytes(), self.ledger_bytes()), before)

    def test_findings_ledger_matches_moved_lines_and_flags_changed_ones(self):
        self.write("src/a.py", "import os\nos.system(cmd)\n")
        sqli = "- [blocker] practice/P7 src/a.py:{} — shell built from input. Fix: use a list."
        first = self.findings_report("2026-01-01-kb-1-verify", sqli.format(2), dropped=1)
        code, out = self.run_cli("findings", "record", first)
        self.assertEqual(code, 0, out)
        self.assertIn("NEW F-1 [blocker] practice/P7 src/a.py", out)
        text = Path(first).read_text()
        self.assertIn("Fix: use a list. [F-1 new]", text)
        self.assertIn("Dropped as unconfirmed: 1", text)
        self.assertIn("RECORDED already", self.run_cli("findings", "record", first)[1])

        self.write("src/a.py", "# header\nimport os\n  os.system(cmd)\n")
        second = self.findings_report("2026-01-02-audit", sqli.format(3))
        code, out = self.run_cli("findings", "record", second)
        self.assertIn("KNOWN F-1", out)
        text = Path(second).read_text()
        self.assertIn("### src\n- [blocker] practice/P7 src/a.py:3 — shell built from input. Fix: use a list. [F-1 known]", text)

        third = self.findings_report("2026-01-03-audit", sqli.format(1))  # cited two lines off
        code, out = self.run_cli("findings", "record", third)
        self.assertIn("NEW F-2 [blocker] practice/P7 src/a.py (new, possibly known F-1)", out)
        self.assertRegex(out, r"(?m)^NEXT resolve each 'possibly' finding")
        code, out = self.run_cli("findings", "show")
        self.assertIn("SCOPE audit: 2 run(s); new blocker+major per run, oldest first: 0 0", out)
        self.assertRegex(out, r"(?m)^  NOT CONVERGED: resolve the findings that are possibly seen before first \(F-2\)$")
        self.assertIn("MERGED F-2 into F-1", self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")[1])
        code, out = self.run_cli("findings", "show")
        self.assertIn("LEDGER 1 finding(s)", out)
        self.assertRegex(out, r"(?m)^  CONVERGED: the last 2 runs found no new blocker or major$")
        again = self.findings_report("2026-01-05-audit", sqli.format(1))  # the merged citation now matches
        self.assertIn("KNOWN F-1", self.run_cli("findings", "record", again)[1])

        self.write("src/a.py", "# header\nimport os\nos.system(other)\n")  # the line itself is edited
        fourth = self.findings_report("2026-01-04-audit", sqli.format(3))
        code, out = self.run_cli("findings", "record", fourth)
        self.assertIn("NEW F-3 [blocker] practice/P7 src/a.py (new, possibly known F-1)", out)
        self.run_cli("findings", "resolve", "F-3", "--distinct")
        code, out = self.run_cli("findings", "show")
        self.assertIn("oldest first: 0 0 0 1", out)
        self.assertIn("ESTIMATE none: the code changed between the last two runs", out)

    def test_findings_nearby_distinct_bug_is_not_merged(self):
        self.write("src/a.py", "def load(id):\n    return db.get(id)\n\ndef save(id, v):\n    db.put(id, v)\n")
        bug = "- [major] security/V2 src/a.py:{} — skips owner check. Fix: check owner."
        self.run_cli("findings", "record", self.findings_report("2026-01-01-audit", bug.format(2)))
        code, out = self.run_cli("findings", "record", self.findings_report("2026-01-02-audit", bug.format(5)))
        self.assertIn("NEW F-2 [major] security/V2 src/a.py (new, possibly known F-1)", out)
        self.assertNotIn("KNOWN", out)

    def test_findings_decided_ones_are_suppressed_and_fixed_ones_come_back_as_regressed(self):
        self.write("src/a.py", "x = eval(data)\ny = 1\n")
        bug = "- [major] practice/P7 src/a.py:1 — eval on input. Fix: parse."
        other = "- [minor] tidy/T4 src/a.py:2 — unused. Fix: delete."
        self.run_cli("findings", "record", self.findings_report("2026-01-01-kb-1-verify", bug, other))
        code, out = self.run_cli("findings", "set", "F-1", "--status", "accepted")
        self.assertNotEqual(code, 0)
        self.assertIn("needs --reason", out)
        self.run_cli("findings", "set", "F-1", "--status", "accepted", "--reason", "input is a signed config")
        report = self.findings_report("2026-01-02-kb-1-verify", bug)
        code, out = self.run_cli("findings", "record", report)
        self.assertIn("SUPPRESSED F-1 accepted", out)
        text = Path(report).read_text()
        self.assertIn("None.", text)
        self.assertIn("Suppressed by the ledger: F-1 accepted (input is a signed config)", text)
        self.assertNotIn("- [major]", text)

        self.assertNotEqual(self.run_cli("findings", "set", "F-2", "--status", "fixed")[0], 0)
        self.run_cli("findings", "set", "F-2", "--status", "fixed", "--ref", "abc123")
        code, out = self.run_cli("findings", "record", self.findings_report("2026-01-03-kb-1-verify", other))
        self.assertIn("REGRESSED F-2", out)
        code, out = self.run_cli("findings", "show")
        self.assertIn("LEDGER 2 finding(s): 1 accepted, 0 false-positive, 0 fixed, 1 open", out)

    def test_findings_show_tells_whether_runs_converge(self):
        self.write("src/a.py", "\n".join(f"v{n} = {n}" for n in range(1, 20)) + "\n")
        line = "- [major] bloat/B3 src/a.py:{} — copy {}. Fix: reuse."
        self.run_cli("findings", "record", self.findings_report("2026-01-01-audit", line.format(1, 1), line.format(9, 9)))
        self.assertRegex(self.run_cli("findings", "show")[1], r"(?m)^  CONVERGED unknown: needs 2 runs$")
        self.run_cli("findings", "record", self.findings_report("2026-01-02-audit", line.format(9, 9), line.format(17, 17)))
        code, out = self.run_cli("findings", "show")
        self.assertIn("SCOPE audit: 2 run(s); new blocker+major per run, oldest first: 2 1", out)
        self.assertIn("REDISCOVERY 1/2", out)
        self.assertIn("ESTIMATE ~4 issue(s)", out)
        self.assertRegex(out, r"(?m)^  NOT CONVERGED: fix the open findings by class")
        self.assertIn("F-3 [major] bloat/B3 src/a.py", out)
        self.run_cli("findings", "record", self.findings_report("2026-01-03-audit", line.format(1, 1)))
        self.run_cli("findings", "record", self.findings_report("2026-01-04-audit", line.format(17, 17)))
        code, out = self.run_cli("findings", "show", "--scope", "audit")
        self.assertRegex(out, r"(?m)^  CONVERGED: the last 2 runs found no new blocker or major$")

    def test_merging_into_an_accepted_finding_prints_the_genuine_next_line(self):
        self.three_findings()
        self.run_cli("findings", "set", "F-1", "--status", "accepted", "--reason", "signed config")
        out = self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")[1]
        self.assertIn("MERGED F-2 into F-1 (accepted)", out)
        self.assertRegex(out, r"(?m)^NEXT F-1 is accepted: a line merged into it no longer counts, the verdict follows the alias$")

    def test_a_merge_carries_the_merged_findings_own_aliases_along(self):
        lines = self.three_findings()
        self.run_cli("findings", "resolve", "F-3", "--distinct")  # recorded near the others, so it starts as "possibly"
        self.run_cli("findings", "resolve", "F-2", "--same-as", "F-1")
        self.run_cli("findings", "resolve", "F-1", "--same-as", "F-3")  # F-1 already holds F-2's line
        out = self.run_cli("findings", "record", self.verdict_report(findings=lines[1]))[1]
        self.assertIn("KNOWN F-3", out)

    def test_the_ledger_refuses_malformed_merged_entries(self):
        self.merged_pair()
        path = self.root / ".harness/findings.json"
        good = json.loads(path.read_text())
        cases = (("not an object", {"F-2": "F-1"}), ("string rule and path", {"F-2": {"into": "F-1", "rule": 3, "path": "p"}}),
                 ("string rule and path", {"F-2": {"into": "F-1", "rule": "r"}}))
        for message, merged in cases:
            ledger = json.loads(json.dumps(good))
            ledger["merged"] = merged
            path.write_text(json.dumps(ledger))
            code, out = self.run_cli("findings", "show")
            self.assertNotEqual(code, 0)
            self.assertIn(message, out)
        ledger = json.loads(json.dumps(good))
        ledger["merged"]["F-1"] = {"into": "F-2", "rule": "r", "path": "p"}
        path.write_text(json.dumps(ledger))
        code, out = self.run_cli("findings", "show")
        self.assertNotEqual(code, 0)
        self.assertIn("both a finding and a merged id", out)

    def test_the_ledger_refuses_merged_ids_that_are_not_finding_ids(self):
        self.merged_pair()
        path = self.root / ".harness/findings.json"
        good = json.loads(path.read_text())
        for key, into in (("bad", "F-1"), ("F-2", "nope")):
            ledger = json.loads(json.dumps(good))
            ledger["merged"] = {key: {"into": into, "rule": "r", "path": "p"}}
            path.write_text(json.dumps(ledger))
            code, out = self.run_cli("findings", "show")
            self.assertNotEqual(code, 0)
            self.assertIn("merged id or into value is not F-<n>", out)

    def test_findings_record_never_hands_out_a_merged_id_again(self):
        self.merged_pair()
        path = self.root / ".harness/findings.json"
        ledger = json.loads(path.read_text())
        ledger.pop("next_id")
        path.write_text(json.dumps(ledger))
        self.write("src/c.py", "w = 1\n")
        report = self.findings_report("2026-01-09-kb-9-verify", "- [minor] tidy/T1 src/c.py:1 \u2014 meh. Fix: y.")
        self.assertIn("NEW F-3", self.run_cli("findings", "record", report)[1])


if __name__ == "__main__":
    unittest.main()

"""Tests for proof scripts."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class ProofTest(HarnessCase):
    PROOF_SPEC_AC = "- [ ] AC-2: the page shows the total\n  - method: proof\n  - how: scenario home: the page reads Total 3\n  - source: agent\n  - case: positive\n"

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
        self.assertRegex(out, r"(?m)^FAIL proof is \d+\.\d MB, over proof.max_mb = 1")
        code, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS")
        self.assertEqual(code, 2)
        self.assertIn("big/video.webm 2000000 B", out)
        self.assertRegex(out, r"(?m)^NEXT fire tracker event `proof`")
        _, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS", "--tracker", "ok")
        self.assertIn("PUBLISH command FAILED (exit 4)", out)
        self.assertIn("KEPT", out)
        self.assertTrue((self.root / ".harness/proof/thing/big/video.webm").exists())
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "Bad Name")
        self.assertIn("scenario names use", out)

    def test_proof_scenario_dots_are_rejected(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"')
        for bad in ("..", "."):
            code, out = self.run_cli("proof", "run", "thing", "--scenario", bad)
            self.assertEqual(code, 2, out)
            self.assertIn("scenario names use", out)

    def test_proof_values_reach_the_commands_only_through_the_environment(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("proof.sh", 'printf "%s|%s" "$1" "$HARNESS_SCENARIO" > "$2/seen.txt"\n')
        run = "# it's a comment\nsh proof.sh {scenario} {out} '{out}' \"{out}\""
        self.use_proof(enabled="true", run=json.dumps(run), publish='["command"]',
                       publish_command=json.dumps("printf %s {spec} {dir} > published.txt"))
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "home")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.root / ".harness/proof/thing/home/seen.txt").read_text(), "home|home")
        self.assertEqual(self.run_cli("proof", "finish", "thing", "--verdict", "FAIL")[0], 0)
        spec = self.root / ".harness/specs/2026-01-01-thing.md"
        self.assertEqual((self.root / "published.txt").read_text(), f"{spec}{self.root / '.harness/proof/thing'}")
        self.assertIn("$ # it's a comment", (self.root / ".harness/proof/thing/home/run.log").read_text())

    def test_a_spec_name_holding_a_placeholder_and_a_substitution_runs_nothing(self):
        name = "2026-01-01-a{spec}$(touch PWNED).md"
        self.write(f".harness/specs/{name}", self.SPEC)
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', publish='["command"]',
                       publish_command='"ls {dir} >/dev/null"', keep='"none"')
        self.write("proof.sh", "true\n")
        for args in (("run", name, "--scenario", "home"), ("finish", name, "--verdict", "PASS")):
            code, out = self.run_cli("proof", *args)
            self.assertEqual(code, 2, out)
            self.assertFalse(list(self.root.rglob("PWNED")))

    def test_a_spec_slug_of_dots_cannot_make_proof_touch_the_harness_folder(self):
        name = "2026-01-01-...md"  # slug ".."
        self.write(f".harness/specs/{name}", self.SPEC)
        self.write(".harness/victim.txt", "keep\n")
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', keep='"none"')
        for args in (("finish", name, "--verdict", "PASS"), ("run", name, "--scenario", "home")):
            code, out = self.run_cli("proof", *args)
            self.assertEqual(code, 2, out)
            self.assertEqual((self.root / ".harness/victim.txt").read_text(), "keep\n")
        self.assertTrue((self.root / ".harness/config.toml").exists())

    def test_a_symlinked_proof_folder_is_refused_and_nothing_outside_changes(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        outside = Path(self.state_tmp.name) / "outside"
        (outside / "thing/home").mkdir(parents=True)
        (outside / "thing/home/victim.txt").write_text("keep\n")
        (self.root / ".harness/proof").symlink_to(outside)
        self.use_proof(enabled="true", run='"touch {out}/made.txt"', keep='"none"')
        for args in (("finish", "thing", "--verdict", "PASS"), ("run", "thing", "--scenario", "home")):
            code, out = self.run_cli("proof", *args)
            self.assertEqual(code, 2, out)
            self.assertEqual((outside / "thing/home/victim.txt").read_text(), "keep\n")
            self.assertFalse((outside / "thing/home/made.txt").exists())
            self.assertFalse((outside / "thing/home/run.log").exists())

    def test_a_symlinked_proof_scenario_folder_is_refused(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        outside = Path(self.state_tmp.name) / "outside"
        outside.mkdir()
        (outside / "victim.txt").write_text("keep\n")
        (self.root / ".harness/proof/thing").mkdir(parents=True)
        (self.root / ".harness/proof/thing/home").symlink_to(outside)
        self.use_proof(enabled="true", run='"touch {out}/made.txt"')
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "home")
        self.assertEqual(code, 2, out)
        self.assertEqual([p.name for p in outside.iterdir()], ["victim.txt"])


if __name__ == "__main__":
    unittest.main()

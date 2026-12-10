"""Tests for the trust store and the trust.py command."""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import CONFIG, HarnessCase, SCRIPT, TRUST, run_py


class TrustTest(HarnessCase):
    MARK_STEP = '\n[[step]]\nid = "mark"\nkind = "command"\nrun = "touch marker.txt"\n'

    def use_marker_step(self):
        self.write(".harness/config.toml", CONFIG + self.MARK_STEP)

    def test_untrusted_commands_run_nothing_and_print_the_trust_line(self):
        self.use_marker_step()
        code, out = self.run_cli("checks", "--all", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED mark: touch marker.txt", out)
        self.assertIn("UNTRUSTED ok: echo fine", out)
        self.assertEqual(len([l for l in out.splitlines() if self.next_line(self.root).fullmatch(l)]), 1)
        self.assertEqual(out.count("NEXT"), 1)
        self.assertNotIn("PASS", out)
        self.assertFalse((self.root / "marker.txt").exists())
        self.assertFalse(any((self.root / ".harness/logs").glob("*.log")))

    def test_trusted_steps_run_and_changing_one_run_untrusts_only_that_step(self):
        self.use_marker_step()
        self.trust()
        code, out = self.run_cli("checks", "--all", "--only", "ok,mark", trusted=False)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "marker.txt").exists())
        (self.root / "marker.txt").unlink()
        self.write(".harness/config.toml", CONFIG + self.MARK_STEP.replace("marker.txt", "other.txt"))
        code, out = self.run_cli("checks", "--all", "--only", "ok,mark", "--no-cache", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertEqual([l for l in out.splitlines() if l.startswith("UNTRUSTED")], ["UNTRUSTED mark: touch other.txt"])
        self.assertFalse((self.root / "other.txt").exists())
        self.assertFalse((self.root / "marker.txt").exists())

    def test_the_store_is_outside_the_repo_keyed_by_root_and_repo_files_are_ignored(self):
        self.use_marker_step()
        digest = hashlib.sha256(b"touch marker.txt").hexdigest()
        for planted in (".harness/trusted.json", "trusted.json", "trust-harness/trusted.json"):
            self.write(planted, json.dumps({str(self.root): [digest]}))
        code, out = self.run_cli("checks", "--all", "--only", "mark", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertFalse((self.root / "marker.txt").exists())
        self.trust()
        store = json.loads((self.state / "trust-harness/trusted.json").read_text())
        self.assertIn(digest, store[str(self.root.resolve())])
        # The same command in another repo is a different root: still untrusted.
        other = tempfile.TemporaryDirectory()
        try:
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other.name, check=True)
            (Path(other.name) / ".harness").mkdir()
            (Path(other.name) / ".harness/config.toml").write_text(CONFIG + self.MARK_STEP)
            code, out = run_py(SCRIPT, other.name, self.state, "checks", "--all", "--only", "mark")
            self.assertEqual(code, 2, out)
            self.assertIn("UNTRUSTED mark: touch marker.txt", out)
            self.assertFalse((Path(other.name) / "marker.txt").exists())
        finally:
            other.cleanup()

    def test_a_corrupt_store_trusts_nothing(self):
        self.use_marker_step()
        trust_file = self.state / "trust-harness/trusted.json"
        trust_file.parent.mkdir(parents=True)
        trust_file.write_text("{not json")
        code, _ = self.run_cli("checks", "--all", "--only", "mark", trusted=False)
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "marker.txt").exists())

    def test_trust_script_prints_every_command_it_records(self):
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', publish='["command"]',
                       publish_command='"cp -r {dir} /dev/null"')
        code, out = run_py(TRUST, self.root, self.state, str(self.root))
        self.assertEqual(code, 2, out)
        code, out = run_py(TRUST, self.root, self.state, str(self.root), self.next_of(out))
        self.assertEqual(code, 0, out)
        for line in ("TRUSTED ok: echo fine", "TRUSTED broken: echo first-line; echo boom >&2; exit 3",
                     "TRUSTED files-arg: echo got {files}", "TRUSTED proof.run: sh proof.sh {scenario} {out}",
                     "TRUSTED proof.publish: cp -r {dir} /dev/null"):
            self.assertIn(line, out.splitlines())
        self.assertNotIn("style-guide", out)
        self.assertEqual(run_py(TRUST, self.root, self.state)[0], 2)
        self.assertIn("nothing untrusted", run_py(TRUST, self.root, self.state, str(self.root))[1])

    def test_a_stale_token_is_refused_and_records_nothing(self):
        self.use_marker_step()
        _, out = run_py(TRUST, self.root, self.state, str(self.root))
        digest = self.next_of(out)
        self.write(".harness/config.toml", CONFIG + self.MARK_STEP.replace("marker.txt", "other.txt"))
        code, out = run_py(TRUST, self.root, self.state, str(self.root), digest)
        self.assertEqual(code, 2, out)
        self.assertIn("changed since they were listed", out)
        self.assertFalse((self.state / "trust-harness/trusted.json").exists())
        self.assertEqual(run_py(TRUST, self.root, self.state, str(self.root), "nope")[0], 2)
        self.assertEqual(self.run_cli("checks", "--all", trusted=False)[0], 2)

    def test_trust_takes_two_steps_review_first_then_the_token(self):
        self.use_marker_step()
        code, out = self.run_cli("checks", "--all", "--only", "mark", trusted=False)
        self.assertEqual(code, 2)
        steps = ("ok: echo fine", "files-arg: echo got {files}", "mark: touch marker.txt")
        for step in steps:
            self.assertIn(f"UNTRUSTED {step}", out)
        next_lines = [l for l in out.splitlines() if l.startswith("NEXT")]
        self.assertEqual(len(next_lines), 1)
        self.assertNotRegex(next_lines[0], r"[0-9a-f]{32}")
        store = self.state / "trust-harness/trusted.json"
        code, review = run_py(TRUST, self.root, self.state, str(self.root))
        self.assertEqual(code, 2, review)
        lines = review.splitlines()
        self.assertFalse(store.exists())  # reviewing records nothing
        digest_at = next(i for i, l in enumerate(lines) if l.startswith("NEXT"))
        for step in steps:
            self.assertLess(lines.index(f"UNTRUSTED {step}"), digest_at)
        self.assertEqual(self.run_cli("checks", "--all", "--only", "mark", trusted=False)[0], 2)
        self.assertEqual(run_py(TRUST, self.root, self.state, str(self.root), self.next_of(review))[0], 0)
        self.assertTrue(store.exists())
        self.assertEqual(self.run_cli("checks", "--all", "--only", "mark", trusted=False)[0], 0)

    def test_a_cached_pass_does_not_skip_the_trust_check(self):
        self.use_marker_step()
        self.run_cli("checks", "--all", "--only", "mark")
        self.assertTrue((self.root / ".harness/logs/mark.pass").exists())
        shutil.rmtree(self.state)
        code, out = self.run_cli("checks", "--all", "--only", "mark", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED mark: touch marker.txt", out)
        self.assertNotIn("PASS", out)

    def test_a_digest_computed_from_repo_content_records_nothing(self):
        self.use_marker_step()
        run_py(TRUST, self.root, self.state, str(self.root))
        hashes = sorted(hashlib.sha256(c.encode()).hexdigest()
                        for c in ("echo fine", "echo first-line; echo boom >&2; exit 3", "echo got {files}", "touch marker.txt"))
        for forged in (hashlib.sha256("\n".join(hashes).encode()).hexdigest(), hashes[0], ""):
            code, out = run_py(TRUST, self.root, self.state, str(self.root), forged)
            self.assertEqual(code, 2, out)
            self.assertIn("nothing recorded", out)
        self.assertFalse((self.state / "trust-harness/trusted.json").exists())

    def test_a_token_works_once_and_only_for_its_root(self):
        self.use_marker_step()
        _, out = run_py(TRUST, self.root, self.state, str(self.root))
        token = self.next_of(out)
        other = Path(self.state_tmp.name) / "other"
        other.mkdir()
        self.assertEqual(run_py(TRUST, self.root, self.state, str(other), token)[0], 2)
        pending = json.loads((self.state / "trust-harness/pending.json").read_text())
        self.assertEqual(pending[str(self.root.resolve())]["token"], token)
        self.assertEqual(run_py(TRUST, self.root, self.state, str(self.root), token)[0], 0)
        self.assertEqual(json.loads((self.state / "trust-harness/pending.json").read_text()), {})
        self.write(".harness/config.toml", CONFIG + self.MARK_STEP.replace("marker.txt", "other.txt"))
        self.assertEqual(run_py(TRUST, self.root, self.state, str(self.root), token)[0], 2)  # replayed
        _, out = run_py(TRUST, self.root, self.state, str(self.root))
        self.assertNotEqual(self.next_of(out), token)  # a review replaces the root's pending entry

    def test_config_override_commands_are_trusted_through_trust_py_config(self):
        other = Path(self.state_tmp.name) / "other.toml"
        other.write_text('[[step]]\nid = "mine"\nkind = "command"\nrun = "touch mine.txt"\n')
        code, out = run_py(SCRIPT, self.root, self.state, "--config", str(other), "checks", "--all")
        self.assertEqual(code, 2, out)
        self.assertEqual([l for l in out.splitlines() if l.startswith("UNTRUSTED")], ["UNTRUSTED mine: touch mine.txt"])
        next_line = next(l for l in out.splitlines() if l.startswith("NEXT"))
        self.assertTrue(next_line.endswith(f"--config {shlex.quote(str(other))}"), next_line)
        self.assertFalse((self.root / "mine.txt").exists())
        _, review = run_py(TRUST, self.root, self.state, str(self.root), "--config", str(other))
        token_line = next(l for l in review.splitlines() if l.startswith("NEXT"))
        self.assertRegex(token_line, rf" [0-9a-f]{{32}} --config {re.escape(shlex.quote(str(other)))}$")
        self.assertEqual(run_py(TRUST, self.root, self.state, str(self.root), self.next_of(review.replace(" --config " + shlex.quote(str(other)), "")))[0], 2)  # without --config: refused
        self.assertEqual(run_py(TRUST, self.root, self.state, *shlex.split(token_line.split("! python3 ", 1)[1])[1:])[0], 0)
        code, out = run_py(SCRIPT, self.root, self.state, "--config", str(other), "checks", "--all")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "mine.txt").exists())

    def test_a_relative_or_in_repo_state_home_falls_back_to_the_default_store(self):
        self.use_marker_step()
        home = tempfile.TemporaryDirectory()
        try:
            for state in ("relative/state", str(self.root / "state")):
                env = {**os.environ, "HOME": home.name, "XDG_STATE_HOME": state}
                subprocess.run([sys.executable, str(TRUST), str(self.root)], cwd=self.root, env=env, capture_output=True)
                digest = self.next_of(subprocess.run([sys.executable, str(TRUST), str(self.root)], cwd=self.root,
                                                     env=env, capture_output=True, text=True).stdout)
                subprocess.run([sys.executable, str(TRUST), str(self.root), digest], cwd=self.root, env=env,
                               capture_output=True)
                self.assertTrue((Path(home.name) / ".local/state/trust-harness/trusted.json").exists())
                self.assertFalse((self.root / "state").exists())
                self.assertFalse((self.root / "relative").exists())
                (Path(home.name) / ".local/state/trust-harness/trusted.json").unlink()
        finally:
            home.cleanup()

    def test_recording_into_a_corrupt_store_dies_and_leaves_it_unchanged(self):
        self.use_marker_step()
        trust_file = self.state / "trust-harness/trusted.json"
        trust_file.parent.mkdir(parents=True)
        trust_file.write_text("{not json")
        _, out = run_py(TRUST, self.root, self.state, str(self.root))
        code, out = run_py(TRUST, self.root, self.state, str(self.root), self.next_of(out))
        self.assertEqual(code, 2, out)
        self.assertIn("corrupt", out)
        self.assertEqual(trust_file.read_text(), "{not json")

    def test_untrusted_proof_commands_run_nothing(self):
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("proof.sh", "touch proof-ran.txt\n")
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"')
        code, out = self.run_cli("proof", "run", "thing", "--scenario", "home", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED proof.run: sh proof.sh {scenario} {out}", out)
        self.assertRegex(out, self.next_line(self.root))
        self.assertFalse((self.root / "proof-ran.txt").exists())
        self.assertFalse((self.root / ".harness/proof").exists())
        self.assertEqual(self.run_cli("proof", "run", "thing", "--scenario", "home")[0], 0)
        self.assertTrue((self.root / "proof-ran.txt").exists())
        self.use_proof(enabled="true", run='"sh proof.sh {scenario} {out}"', publish='["command"]',
                       publish_command='"touch published.txt"')
        code, out = self.run_cli("proof", "finish", "thing", "--verdict", "PASS", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED proof.publish: touch published.txt", out)
        self.assertNotIn("UNTRUSTED proof.run", out)
        self.assertFalse((self.root / "published.txt").exists())
        self.assertTrue((self.root / ".harness/proof/thing").exists())
        self.assertEqual(self.run_cli("proof", "finish", "thing", "--verdict", "PASS")[0], 0)
        self.assertTrue((self.root / "published.txt").exists())


if __name__ == "__main__":
    unittest.main()

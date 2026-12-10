"""Tests for checks: running command steps, optional steps, caching, file arguments."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import CONFIG, HarnessCase, SCRIPT, run_py


class ChecksTest(HarnessCase):
    def test_checks_fail_on_blocking_step_and_show_tail(self):
        self.write("src/app.py", "x = 1\n")
        code, out = self.run_cli("checks")
        self.assertEqual(code, 1)
        self.assertIn("PASS ok", out)
        self.assertIn("FAIL broken", out)
        self.assertIn("boom", out)
        self.assertIn("got src/app.py", (self.root / ".harness/logs/files-arg.log").read_text())
        self.assertIn("RESULT FAIL: broken", out)

    def test_advisory_step_warns_without_failing(self):
        self.write("docs/notes.md", "hi\n")
        code, out = self.run_cli("checks")
        self.assertEqual(code, 0)
        self.assertIn("WARN soft", out)
        self.assertRegex(out, r"(?m)^RESULT PASS$")

    def test_passing_step_is_cached_until_the_code_changes(self):
        self.write("src/app.py", "x = 1\n")
        self.write("counter.sh", "echo run >> runs.txt\n")
        self.write(".git/info/exclude", ".harness/\nruns.txt\n")  # step output, like coverage/
        self.write(".harness/config.toml", CONFIG + '\n[[step]]\nid = "counted"\nkind = "command"\nrun = "sh counter.sh"\n')
        self.run_cli("checks", "--only", "counted")
        _, out = self.run_cli("checks", "--only", "counted")
        self.assertRegex(out, r"(?m)^PASS counted .*cached")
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

    def test_optional_step_is_skipped_unless_chosen(self):
        self.use_optional_steps()
        code, out = self.run_cli("scope")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"(?m)^  SKIPPED e2e \(optional, not chosen\)")
        self.assertNotIn("[command] e2e", out)
        self.assertNotIn("doctor", out)  # its paths match nothing
        code, out = self.run_cli("checks")
        self.assertNotIn("e2e", out)
        self.assertIn("PASS ok", out)

    def test_spec_steps_choose_optional_steps(self):
        self.use_optional_steps("e2e, doctor")
        out = self.run_cli("scope", "--spec", "s.md")[1]
        self.assertIn("[command] e2e", out)
        self.assertNotIn("SKIPPED", out)
        self.assertNotIn("doctor", out)  # chosen, but its paths do not match
        self.assertIn("PASS e2e", self.run_cli("checks", "--spec", "s.md")[1])

    def test_with_flag_chooses_optional_steps(self):
        self.use_optional_steps()
        self.assertIn("[command] e2e", self.run_cli("scope", "--with", "e2e")[1])
        self.assertIn("PASS e2e", self.run_cli("checks", "--with", "e2e")[1])

    def test_only_runs_named_steps_and_scope_names_the_rest(self):
        self.use_optional_steps()
        out = self.run_cli("scope", "--only", "e2e")[1]
        self.assertIn("[command] e2e", out)
        self.assertIn("SKIPPED ok (--only, blocking)", out)
        self.assertIn("SKIPPED broken (--only, blocking)", out)
        self.assertNotIn("SKIPPED e2e", out)
        self.assertIn("SKIPPED e2e (--only, optional)", self.run_cli("scope", "--only", "ok")[1])
        code, out = self.run_cli("checks", "--only", "e2e")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS e2e", out)
        self.assertNotIn("PASS ok", out)

    def test_unknown_step_ids_and_bad_optional_are_errors(self):
        self.use_optional_steps("nope")
        for args in (("scope", "--with", "nope"), ("checks", "--with", "nope"), ("scope", "--only", "nope"),
                     ("checks", "--only", "ok,nope")):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 2, args)
            self.assertIn("nope", out)
            self.assertNotIn("PASS", out)
        self.write(".harness/config.toml", CONFIG + '\n[[step]]\nid = "x"\nkind = "command"\nrun = "true"\noptional = "yes"\n')
        code, out = self.run_cli("scope")
        self.assertEqual(code, 2)
        self.assertIn("step 'x': optional must be true or false", out)

    def test_a_spec_step_id_unknown_to_this_config_is_ignored(self):
        self.use_optional_steps("nope")
        code, out = self.run_cli("scope", "--spec", "s.md")
        self.assertEqual(code, 0, out)
        self.assertNotIn("[command] e2e", out)
        self.assertIn("SKIPPED e2e (optional, not chosen)", out)

    def commit_file(self, name):
        self.write(name, "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: add")

    def test_a_file_name_reaches_the_command_as_data_in_every_template_context(self):
        templates = {
            "plain": "echo {files}",
            "heredoc": "cat <<EOF\n{files}\nEOF",
            "comment": "# each file's name\necho '{files}'",
            "quoted": "echo '{files}' \"x {files}\"",
        }
        name = "a;touch PWNED;$(touch PWNED2)`touch PWNED3`.py"
        self.commit_file(name)
        for step_id, template in templates.items():
            self.step_config(step_id, template)
            code, out = self.run_cli("checks")
            self.assertEqual(code, 0, out)
            self.assertFalse(list(self.root.rglob("PWNED*")), step_id)
        self.step_config("plain", "printf '%s\\n' {files} > got.txt")
        self.assertEqual(self.run_cli("checks")[0], 0)
        self.assertEqual((self.root / "got.txt").read_text(), name + "\n")

    def test_scoped_files_are_separate_arguments_and_all_files_is_a_dot(self):
        self.commit_file("a b.py")
        self.step_config("count", "echo $# {files} > argc.txt")
        self.assertEqual(self.run_cli("checks")[0], 0)
        self.assertEqual((self.root / "argc.txt").read_text(), "1 a b.py\n")
        self.assertIn("a b.py", (self.root / ".harness/logs/count.log").read_text())
        self.assertEqual(self.run_cli("checks", "--all", "--no-cache")[0], 0)
        self.assertEqual((self.root / "argc.txt").read_text(), "1 .\n")

    def test_the_pass_cache_is_not_reused_for_different_files(self):
        self.step_config("seen", "echo {files} >> .harness/seen.txt")
        self.commit_file("one.py")
        self.assertEqual(self.run_cli("checks")[0], 0)
        self.assertEqual(self.run_cli("checks")[0], 0)  # same code, same files: cached
        self.assertEqual((self.root / ".harness/seen.txt").read_text(), "one.py\n")
        self.commit_file("two.py")
        self.assertEqual(self.run_cli("checks")[0], 0)
        self.assertIn("one.py two.py", (self.root / ".harness/seen.txt").read_text())

    def test_worktree_uses_main_checkout_harness(self):
        self.write("src/app.py", "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: app")
        worktree = self.root.parent / (self.root.name + "-wt")
        self.git("worktree", "add", "-q", "-b", "feat/wt", str(worktree))
        try:
            (worktree / "src/new.py").write_text("y = 2\n")
            self.trust(worktree)
            code, out = run_py(SCRIPT, worktree, self.state, "checks", "--only", "files-arg")
            self.assertEqual(code, 0, out)
            self.assertIn("src/new.py", (self.root / ".harness/logs/files-arg.log").read_text())
            where = run_py(SCRIPT, worktree, self.state, "where")[1].strip()
            self.assertEqual(where, str(self.root / ".harness"))
        finally:
            self.git("worktree", "remove", "--force", str(worktree))


if __name__ == "__main__":
    unittest.main()

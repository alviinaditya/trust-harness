"""Tests for the verify STATE and the timing file."""

import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase, SCRIPT, run_py


class StateTest(HarnessCase):
    def test_state_changes_with_criteria_and_config_but_not_checkboxes(self):
        self.write("src/app.py", "x = 1\n")
        spec = ".harness/specs/s.md"
        self.write(spec, "---\nstatus: approved\n---\n## Acceptance criteria\n- [ ] AC-1: works\n## Notes\n")

        def state(*extra):
            code, out = self.run_cli("scope", "--spec", spec, *extra)
            self.assertEqual(code, 0, out)
            return re.search(r"STATE ([0-9a-f]{12})", out).group(1)

        first = state()
        self.assertNotEqual(state("--all"), first)
        self.write(spec, "---\nstatus: verified\n---\n## Acceptance criteria\n- [x] AC-1: works\n## Notes\nbuilt\n")
        self.assertEqual(state(), first)
        self.write(spec, "---\nstatus: verified\n---\n## Acceptance criteria\n- [x] AC-1: works fast\n## Notes\n")
        changed = state()
        self.assertNotEqual(changed, first)
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text() + "\n# new step soon\n")
        self.assertNotEqual(state(), changed)

    def test_state_depends_on_the_chosen_steps(self):
        self.use_optional_steps("")
        self.write(".harness/specs/with-e2e.md", "---\nstatus: approved\nsteps: [e2e]\n---\n## Acceptance criteria\n- [ ] AC-1: works\n")
        states = [re.search(r"STATE (\w+)", self.run_cli("scope", "--spec", "s.md", *extra)[1]).group(1)
                  for extra in ((), ("--with", "e2e"), ("--only", "e2e"), ("--only", "ok"))]
        self.assertEqual(len(set(states)), 4)
        self.assertNotEqual(re.search(r"STATE (\w+)", self.run_cli("scope", "--spec", "with-e2e.md")[1]).group(1), states[0])

    def test_scope_spec_records_a_start_once_and_keeps_it_across_reruns(self):
        report = self.evidence_report(("PASS",) * 6)
        self.assertEqual(self.run_cli("scope", "--spec", "x")[0], 0)
        started = self.timing()["x"]["started"]
        self.assertAlmostEqual(started, time.time(), delta=60)
        self.age_start(30)
        self.run_cli("scope", "--spec", "x")
        self.assertEqual(self.timing()["x"]["started"], started - 1800)
        self.run_cli("scope", "--all")
        self.assertEqual(list(self.timing()), ["x"])

    def test_scope_stamps_no_start_when_the_scope_has_no_changed_files(self):
        self.write(".harness/specs/2026-12-09-y.md", self.SPEC)
        code, out = self.run_cli("scope", "--spec", "y")
        self.assertIn("CHANGED 0 files", out)
        self.assertFalse((self.root / ".harness/timing.json").exists())

    def test_state_includes_the_plugin_and_ignores_bytecode(self):
        copy = tempfile.TemporaryDirectory()
        self.addCleanup(copy.cleanup)
        plugin = Path(copy.name) / "plugin"
        shutil.copytree(SCRIPT.parent.parent, plugin, ignore=shutil.ignore_patterns("__pycache__"))
        script = plugin / "scripts" / "harness.py"
        self.write(".harness/specs/2026-01-01-thing.md", self.SPEC)
        self.write("src/app.py", "x = 1\n")

        def scope():
            return run_py(script, self.root, self.state, "scope", "--spec", "2026-01-01-thing.md")[1]

        out = scope()
        state = re.search(r"STATE (\w+)", out).group(1)
        self.assertEqual(scope(), out)
        subprocess.run([sys.executable, "-m", "compileall", "-q", str(plugin)], check=True)
        self.assertTrue(list(plugin.rglob("*.pyc")))
        self.assertIn(f"STATE {state}", scope())
        report = ".harness/reports/2026-01-02-thing-verify.md"
        self.write(report, f"# Verify\n\nVerdict: **PASS** · State: `{state}`\n")
        self.assertIn("VERIFIED", scope())
        (plugin / ".in_use").mkdir()
        (plugin / ".in_use" / "123").write_text("")
        (plugin / ".orphaned_at").write_text("1")
        self.assertIn(f"STATE {state}", scope())
        manifest = plugin / ".claude-plugin" / "plugin.json"
        original = manifest.read_text()
        manifest.write_text(original + "\n")
        self.assertNotIn(f"STATE {state}", scope())
        manifest.write_text(original)
        reference = next((plugin / "references").glob("*.md"))
        reference.write_text(reference.read_text() + "\nrubric changed\n")
        changed = scope()
        self.assertNotIn(f"STATE {state}", changed)
        self.assertNotIn("VERIFIED", changed)

    def test_state_changes_when_a_cli_module_changes(self):
        copy = tempfile.TemporaryDirectory()
        self.addCleanup(copy.cleanup)
        plugin = Path(copy.name) / "plugin"
        shutil.copytree(SCRIPT.parent.parent, plugin, ignore=shutil.ignore_patterns("__pycache__"))
        self.write("src/app.py", "x = 1\n")

        def state():
            out = run_py(plugin / "scripts" / "harness.py", self.root, self.state, "scope")[1]
            return re.search(r"STATE (\w+)", out).group(1)

        before = state()
        module = plugin / "scripts" / "lib" / "naming.py"
        module.write_text(module.read_text() + "\n# edited\n")
        self.assertNotEqual(state(), before)
        run_py(plugin / "scripts" / "trust.py", self.root, self.state, str(self.root))
        self.assertEqual(list(plugin.rglob("__pycache__")), [], "the scripts wrote bytecode into the plugin")


if __name__ == "__main__":
    unittest.main()

"""Tests for the naming subcommand."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class NamingTest(HarnessCase):
    def test_naming_uses_rules_dirs_and_conventional_names(self):
        self.write("src/MyModule.py", "")
        self.write("src/user-card.tsx", "")
        self.write("src/UserCard.tsx", "")
        self.write("Bad_Dir/ok-file.py", "")
        self.write("LICENSE", "")
        code, out = self.run_cli("naming")
        self.assertEqual(code, 0)
        self.assertIn("src/MyModule.py (expected kebab-case)", out)
        self.assertIn("src/user-card.tsx (expected PascalCase)", out)
        self.assertNotIn("src/UserCard.tsx", out)
        self.assertIn("Bad_Dir/", out)
        self.assertNotIn("LICENSE", out)

    def test_clean_hygiene_and_naming_results_start_the_line(self):
        self.write("src/a.py", "1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: a")
        self.assertRegex(self.run_cli("naming", "--all")[1], r"(?m)^RESULT PASS: 0 naming")
        self.assertRegex(self.run_cli("git", "--history", "3")[1], r"(?m)^RESULT PASS: 0 hygiene")


if __name__ == "__main__":
    unittest.main()

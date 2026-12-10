"""Tests for inventory sizes."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class InventoryTest(HarnessCase):
    def test_inventory_reports_sizes(self):
        self.write("src/a.py", "1\n2\n3\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: a")
        code, out = self.run_cli("inventory")
        self.assertEqual(code, 0)
        self.assertIn("3 src/a.py", out)


if __name__ == "__main__":
    unittest.main()

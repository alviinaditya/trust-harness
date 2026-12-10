"""Tests for module size and unused imports."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase, SCRIPT


class StructureTest(HarnessCase):
    def test_every_script_stays_under_400_lines(self):
        root = SCRIPT.parents[2]
        for path in sorted([*SCRIPT.parent.rglob("*.py"), *(root / "tests").rglob("*.py")]):
            count = len(path.read_text().splitlines())
            self.assertLessEqual(count, 400, f"{path.relative_to(root)} has {count} lines; split it by area")

    def test_no_script_imports_a_name_it_never_uses(self):
        import ast
        unused = []
        for path in sorted(SCRIPT.parent.rglob("*.py")):
            tree = ast.parse(path.read_text())
            bound = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        bound[(alias.asname or alias.name).split(".")[0]] = node.lineno
                elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                    for alias in node.names:
                        bound[alias.asname or alias.name] = node.lineno
            loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            # A local of the same name hides an import: the import looks used but never is.
            rebound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            rebound |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
            rebound |= {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            unused += [f"{path.relative_to(SCRIPT.parent)}:{line} {name}" for name, line in bound.items()
                       if name not in loaded or name in rebound]
        self.assertEqual(unused, [], "imported but never used, or hidden by a local of the same name")


if __name__ == "__main__":
    unittest.main()

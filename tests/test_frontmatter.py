"""Frontmatter guard for skills and agents.

An unquoted YAML value such as `argument-hint: [spec]` parses as a list, which
Claude Code rejects. This parses every frontmatter block like Claude Code does.

Run: python3 -m unittest discover -s tests
"""

import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # PyYAML is optional for contributors
    yaml = None

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
STRING_FIELDS = {"name", "description", "argument-hint", "allowed-tools", "model", "tools", "color"}


@unittest.skipIf(yaml is None, "PyYAML not installed")
class FrontmatterTest(unittest.TestCase):
    def test_frontmatter_parses_and_string_fields_are_strings(self):
        files = [*PLUGIN.glob("skills/*/SKILL.md"), *PLUGIN.glob("agents/*.md")]
        self.assertTrue(files)
        for path in files:
            with self.subTest(file=str(path.relative_to(PLUGIN))):
                data = yaml.safe_load(path.read_text().split("---")[1])
                self.assertIsInstance(data.get("name"), str)
                self.assertIsInstance(data.get("description"), str)
                for field in STRING_FIELDS & data.keys():
                    self.assertIsInstance(data[field], str, f"{field}: quote this value")


if __name__ == "__main__":
    unittest.main()

"""Tests for the context subcommand: agent-facing text by when it loads."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import CONFIG, HarnessCase


class ContextTest(HarnessCase):
    def test_context_groups_agent_text_by_when_it_loads(self):
        self.write("CLAUDE.md", "Rules. See @docs/extra.md\n")
        self.write("docs/extra.md", "x" * 400)
        self.write("docs/style.md", "y" * 800)
        self.write("pkg/CLAUDE.md", "nested\n")
        self.write(".claude/skills/demo/SKILL.md", "---\nname: demo\ndescription: Demo skill.\nlicense: MIT\n---\n" + "body " * 100)
        self.write(".claude/skills/demo/references/more.md", "z" * 4000)
        self.write("AGENTS.md", "for codex\n")
        self.write(".harness/config.toml", CONFIG.replace('ignore = ["gen/**"]', 'ignore = ["gen/**"]\ndocs = ["docs/extra.md"]'))
        code, out = self.run_cli("context")
        self.assertEqual(code, 0, out)
        always = out.split("ALWAYS")[1].split("PER AGENT")[0]
        self.assertIn("CLAUDE.md", always)
        self.assertIn("~100 docs/extra.md (@import from CLAUDE.md)", always)
        self.assertIn("~4 .claude/skills/demo (name + description)", always)  # license not counted
        self.assertIn("docs/extra.md (also always loaded)", out.split("PER AGENT")[1].split("PER REVIEW")[0])
        self.assertIn("~200 docs/style.md", out.split("PER REVIEW")[1])  # guide of the style-guide step
        on_demand = out.split("ON DEMAND")[1]
        self.assertIn("pkg/CLAUDE.md (when Claude works in its folder)", on_demand)
        self.assertIn("~1000 .claude/skills/demo (references", on_demand)
        self.assertIn("AGENTS.md", out.split("OTHER TOOLS")[1])


if __name__ == "__main__":
    unittest.main()

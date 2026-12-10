"""Tests for the feature map and the features subcommand."""

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import HarnessCase


class FeaturesTest(HarnessCase):
    FEATURE_SPEC = textwrap.dedent("""\
        ---
        title: SSH access
        status: approved
        created: 2026-01-01
        feature: ssh
        paths: [src/ssh/**, web/ssh/**]
        ---

        # SSH access

        ## Goal
        Users change the SSH port safely.

        ## Acceptance criteria
        - [ ] AC-1: A bad port is rejected and the old port stays.
          - method: test
          - how: src/ssh/port.test.py
          - source: doc
          - case: negative
        - [ ] AC-2: A valid port is saved.
          - method: test
          - how: src/ssh/port.test.py
          - source: doc
          - case: positive
        """)

    def test_feature_spec_checks_its_own_fields_and_normal_specs_stay_strict(self):
        self.write(".harness/specs/2026-01-01-feature-ssh.md", self.FEATURE_SPEC)
        code, out = self.run_cli("spec-check", "feature-ssh")
        self.assertEqual(code, 0, out)
        self.write(".harness/specs/2026-01-01-feature-ssh.md",
                   self.FEATURE_SPEC.replace("paths: [src/ssh/**, web/ssh/**]", "paths:\n  - src/ssh/**"))
        code, out = self.run_cli("spec-check", "feature-ssh")
        self.assertIn("a feature spec needs 'paths' as one inline list", out)
        self.write(".harness/specs/2026-01-01-plain.md", self.FEATURE_SPEC.replace("feature: ssh\n", "base: main\n"))
        code, out = self.run_cli("spec-check", "plain")
        self.assertNotEqual(code, 0)
        self.assertIn("no tasks", out)
        self.assertIn("section '## Approach' is missing", out)

    def test_feature_spec_scopes_scope_and_checks_to_its_paths(self):
        self.write("src/ssh/port.py", "x = 1\n")
        self.write("src/other.py", "y = 1\n")
        self.write(".harness/specs/2026-01-01-feature-ssh.md", self.FEATURE_SPEC)
        self.git("add", ".")
        self.git("commit", "-qm", "feat: ssh")
        self.write("README.md", "changed on this branch\n")
        code, out = self.run_cli("scope", "--spec", "feature-ssh")
        self.assertEqual(code, 0, out)
        self.assertIn("SCOPE feature files in src/ssh/**, web/ssh/**", out)
        self.assertIn("FILES 1 files", out)
        self.assertIn("src/ssh/port.py", out)
        self.assertNotIn("README.md", out)
        code, out = self.run_cli("checks", "--spec", "feature-ssh", "--only", "files-arg")
        self.assertIn("PASS files-arg", out)
        self.assertIn("got src/ssh/port.py", (self.root / ".harness/logs/files-arg.log").read_text())

    def test_features_lists_every_feature_with_its_newest_verdict(self):
        config = self.root / ".harness/config.toml"
        config.write_text(config.read_text().replace("[project]\n", '[project]\nfeatures = "docs/features.md"\n', 1))
        self.write("docs/features.md", "# Features\n\n"
                   "- access: Access | docs: kb/access.md\n"
                   "  - ssh: SSH access | docs: kb/access.md#ssh | paths: src/ssh/**\n"
                   "  - dns: DNS records | docs: kb/access.md#dns | paths: src/dns/**\n"
                   "- backup: Backups | docs: kb/backup.md | paths: src/backup/**\n"
                   "- billing: Billing | docs: kb/billing.md | paths: src/billing/**\n"
                   "- mail: Mail\n")
        self.write("src/ssh/port.py", "x = 1\n")
        self.write("src/dns/zone.py", "x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feat: code")
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=self.root,
                              capture_output=True, text=True).stdout.strip()
        for slug in ("ssh", "dns", "backup"):
            self.write(f".harness/specs/2026-01-01-feature-{slug}.md",
                       self.FEATURE_SPEC.replace("feature: ssh", f"feature: {slug}\ntracker_ref: QA-{slug}")
                       .replace("src/ssh/**", f"src/{slug}/**"))
        self.write(".harness/specs/audit-billing.md", "---\ntitle: Billing\nstatus: derived\nsource_doc: kb/billing.md\n---\n")
        self.write(".harness/specs/audit-access.md", "---\ntitle: Access\nstatus: derived\nsource_doc: kb/access.md\n---\n")
        self.write(".harness/specs/2026-01-01-feature-other-dns.md",  # its slug ends like dns's: no report mix-up
                   self.FEATURE_SPEC.replace("feature: ssh", "feature: other-dns"))
        rows = "| AC-1 | PASS | x |\n| AC-2 | FAIL | y |\n"
        self.write(".harness/reports/2026-01-02-feature-ssh-verify.md",
                   f"# Verify\n\nVerdict: **PASS** · Base: `x` · Head: `{head}` · State: `s`\n\n{rows}")
        self.write(".harness/reports/2026-01-02-feature-dns-verify.md",
                   f"# Verify\n\nVerdict: **PASS** · Base: `x` · Head: `{head}` · State: `s`\n\n{rows}")
        self.write(".harness/reports/2026-01-02-x-feature-other-dns-verify.md",  # another spec's report
                   f"# Verify\n\nVerdict: **FAIL** · Base: `x` · Head: `{head}` · State: `s`\n")
        self.write("src/dns/zone.py", "x = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "fix: dns")
        code, out = self.run_cli("features")
        self.assertEqual(code, 0, out)
        self.assertIn("FEATURES 6 to verify (1 area(s) split into actions) in docs/features.md: "
                      "1 STALE, 2 SPEC, 1 DERIVED, 1 NONE, 1 PASS", out)
        self.assertIn("  STALE      access: Access — 2 action(s): 1 STALE, 1 PASS; candidate ACs in audit-access.md\n"
                      "    STALE      dns: DNS records", out)
        self.assertNotIn("DERIVED    audit-access", out)
        self.assertIn("SPEC       other-dns: SSH access — 2026-01-01-feature-other-dns.md: not verified yet; not in the feature map", out)
        self.assertRegex(out, r"(?m)^    PASS       ssh: SSH access")
        self.assertIn("    PASS       ssh: SSH access — 2026-01-02-feature-ssh-verify.md (AC 1/1/0", out)
        self.assertIn("STALE      dns: DNS records", out)
        self.assertIn("1 commit(s) touched its paths since [card QA-dns]", out)
        self.assertIn("DERIVED    billing: Billing", out)
        self.assertIn("NONE       mail: Mail", out)
        self.assertIn("WARN 1 feature(s) without paths in the map: mail", out)
        code, out = self.run_cli("features", "ssh")
        self.assertIn("access: Access — 1 action(s): 1 PASS", out)
        self.assertNotIn("dns", out.split("\n", 1)[1])
        self.write("docs/features.md", "  - orphan: No area\n")
        code, out = self.run_cli("features")
        self.assertIn("action 'orphan' is indented but has no area line above it", out)


if __name__ == "__main__":
    unittest.main()

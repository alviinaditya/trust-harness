"""Tests for workspace mode."""

import os
import re
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # harness_support sits beside the tests, however they are launched

from harness_support import REPO_CONFIG, SCRIPT, WORKSPACE, WorkspaceCase, run_py, trust_root


class WorkspaceTest(WorkspaceCase):
    def test_workspace_lists_repos_and_missing_configs(self):
        code, out = self.run_cli("workspace")
        self.assertEqual(code, 0, out)
        self.assertIn("2 repo(s) | 2 workspace step(s)", out)
        self.assertRegex(out, r"REPO api .*branch main \| 0 changed \| config yes")
        self.assertRegex(out, r"REPO web .*config MISSING")

    def test_repo_flag_runs_its_steps_in_the_repo_with_workspace_config(self):
        code, out = self.run_cli("--repo", "api", "checks", "--all")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS own", out)
        self.assertIn("in-api", (self.ws / ".harness/repos/api/logs/own.log").read_text())
        _, where = self.run_cli("--repo", "api", "where")
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))
        # From inside the repo, no flag needed.
        _, where = self.run_cli("where", cwd=self.ws / "projects/api")
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))

    def test_a_workspace_spec_may_name_a_step_only_one_repo_has(self):
        self.write(self.ws, ".harness/repos/web/config.toml",
                   '[[step]]\nid = "e2e"\nkind = "command"\nrun = "true"\noptional = true\n')
        spec = "---\ntitle: X\nstatus: approved\ncreated: 2026-01-01\nbase: main\nsteps: [e2e%s]\n---\n"
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", spec % "")
        code, out = self.run_cli("--repo", "api", "scope", "--spec", "x")
        self.assertEqual(code, 0, out)
        self.assertNotIn("'e2e' is not the id of an optional step", self.run_cli("spec-check", "x")[1])
        self.assertNotIn("'e2e' is not the id of an optional step", self.run_cli("--repo", "api", "spec-check", "x")[1])
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", spec % ", ghost")
        out = self.run_cli("spec-check", "x")[1]
        self.assertIn("'ghost' is not the id of an optional step", out)
        self.assertNotIn("'e2e' is not the id of an optional step", out)
        self.assertIn("'ghost' is not the id of an optional step", self.run_cli("--repo", "api", "spec-check", "x")[1])

    def test_workspace_steps_cannot_be_optional(self):
        self.write(self.ws, ".harness/workspace.toml",
                   WORKSPACE + '\n[[step]]\nid = "smoke"\nkind = "command"\nrun = "true"\noptional = true\n')
        code, out = self.run_cli("checks", "--workspace")
        self.assertEqual(code, 2, out)
        self.assertIn("workspace step 'smoke': optional is only for a repo's own steps", out)

    def test_another_repos_invalid_config_does_not_break_a_repo_without_step_ids(self):
        self.write(self.ws, ".harness/repos/web/config.toml", "[[step\n")
        code, out = self.run_cli("--repo", "api", "scope")
        self.assertEqual(code, 0, out)

    def test_with_may_name_a_step_only_another_repo_has(self):
        self.write(self.ws, ".harness/repos/web/config.toml",
                   '[[step]]\nid = "e2e"\nkind = "command"\nrun = "true"\noptional = true\n')
        code, out = self.run_cli("--repo", "api", "scope", "--with", "e2e")
        self.assertEqual(code, 0, out)
        self.assertNotIn("e2e", out)
        code, out = self.run_cli("--repo", "api", "scope", "--with", "ghost")
        self.assertEqual(code, 2, out)

    def test_repo_config_inherits_workspace_tables_and_overrides_keys(self):
        repo = self.ws / "projects/api"
        subprocess.run(["git", "checkout", "-qb", "feat/x"], cwd=repo, check=True)
        self.write(repo, "a.txt", "a\n")
        self.commit(repo, "bad subject")
        code, out = self.run_cli("--repo", "api", "git")
        self.assertIn("commit subjects not matching conventions.commit_pattern: 1", out)  # inherited
        self.write(self.ws, ".harness/repos/api/config.toml", REPO_CONFIG + "[[step]]\nid = \"bad\"\nkind = \"command\"\nrun = \"seq 1 20; exit 1\"\n")
        code, out = self.run_cli("--repo", "api", "checks", "--all", "--only", "bad")
        self.assertEqual(code, 1)
        self.assertIn("  | 20", out)
        self.assertIn("  | 14", out)  # repo's tail_lines = 7 overrides the workspace's 3
        self.assertNotIn("  | 13", out)

    def test_a_repo_lists_its_own_commit_scopes(self):
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE.replace(
            "[conventions]\n", "[conventions]\ncommit_scopes = [\"shared\"]\n"))
        self.write(self.ws, ".harness/repos/api/config.toml", "[conventions]\ncommit_scopes = [\"fleet\"]\n" + REPO_CONFIG)
        repo = self.ws / "projects/api"
        subprocess.run(["git", "checkout", "-qb", "feat/x"], cwd=repo, check=True)
        for message in ("feat(fleet): ok", "feat(shared): only the workspace's"):
            subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", message], cwd=repo, check=True)
        _, out = self.run_cli("--repo", "api", "git")
        self.assertIn("commit scopes not in conventions.commit_scopes: 1", out)
        self.assertIn("(shared)", out)

    def test_workspace_proof_runs_a_workspace_script_and_warns_when_not_ignored(self):
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE.replace(
            "[checks]", "[proof]\nenabled = true\nrun = \"sh {workspace}/dev/proof.sh {scenario} {out}\"\n\n[checks]"))
        self.write(self.ws, "dev/proof.sh", "pwd > \"$2/where.txt\"\n")
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", "---\ntitle: X\nstatus: approved\ncreated: 2026-01-01\nbase: main\n---\n")
        code, out = self.run_cli("--repo", "api", "proof", "run", "x", "--scenario", "install")
        self.assertEqual(code, 0, out)
        self.assertIn("WARN this proof folder is not ignored", out)
        where = self.ws / ".harness/proof/x/install/where.txt"
        self.assertEqual(where.read_text().strip(), str(self.ws / "projects/api"))
        self.write(self.ws, ".gitignore", "projects/\n.harness/**/proof/\n")
        _, out = self.run_cli("proof", "run", "x", "--scenario", "install")
        self.assertNotIn("not ignored", out)

    def spaced_workspace(self, repo_step, workspace_step):
        """Move the fixture to a path with a space, with one step using {workspace} in the repo's config and one in the workspace's."""
        self.ws = Path(self.tmp.name) / "sp ace" / "env"
        self.init_repo(self.ws)
        self.write(self.ws, ".gitignore", "projects/\n")
        self.write(self.ws, ".harness/workspace.toml", textwrap.dedent("""
            [workspace]
            name = "acme"
            repos = ["projects/*"]

            [[step]]
            id = "ws-step"
            kind = "command"
            run = "%s"
            """ % workspace_step))
        self.init_repo(self.ws / "projects" / "api")
        self.write(self.ws, ".harness/repos/api/config.toml",
                   '[[step]]\nid = "repo-step"\nkind = "command"\nrun = "%s"\n' % repo_step)

    def test_workspace_placeholder_is_one_argument_and_never_in_the_shell_text(self):
        self.spaced_workspace("printf 'repo-got=<%s>' {workspace}", "printf 'ws-got=<%s>' {workspace}")
        code, out = self.run_cli("--repo", "api", "checks", "--all")
        self.assertEqual(code, 0, out)
        code, out = self.run_cli("checks", "--workspace")
        self.assertEqual(code, 0, out)
        for step_id, line in (("repo-step", f"repo-got=<{self.ws}>"), ("ws-step", f"ws-got=<{self.ws}>")):
            log = next(self.ws.rglob(f"{step_id}.log")).read_text()
            self.assertIn(line, log)
            self.assertRegex(log, r'(?m)^\$ printf .* "\$HARNESS_WORKSPACE"$')
            self.assertEqual(log.splitlines()[0].count(str(self.ws)), 0, log)

    def test_a_step_using_the_workspace_placeholder_is_never_cached(self):
        self.spaced_workspace("true {workspace}", "true")
        self.write(self.ws, ".harness/repos/api/config.toml", textwrap.dedent('''
            [[step]]
            id = "repo-step"
            kind = "command"
            run = "true {workspace}"

            [[step]]
            id = "plain"
            kind = "command"
            run = "true"
            '''))
        for _ in range(2):
            code, out = self.run_cli("--repo", "api", "checks", "--all")
            self.assertEqual(code, 0, out)
        self.assertRegex(out, r"(?m)^PASS repo-step \(\d")
        self.assertNotRegex(out, r"(?m)^PASS repo-step \(cached")
        self.assertRegex(out, r"(?m)^PASS plain \(cached")

    def test_workspace_placeholder_outside_workspace_mode_stops_checks_before_any_step_runs(self):
        repo = Path(self.tmp.name) / "single"
        self.init_repo(repo)
        marker = repo / "ran.txt"
        self.write(repo, ".harness/config.toml", textwrap.dedent("""
            [[step]]
            id = "first"
            kind = "command"
            run = "touch ran.txt"

            [[step]]
            id = "needs-ws"
            kind = "command"
            run = "ls {workspace}"
            """))
        trust_root(repo, self.state, repo)
        code, out = run_py(SCRIPT, repo, self.state, "checks", "--all")
        self.assertEqual(code, 2, out)
        self.assertIn("ERROR: step 'needs-ws' uses {workspace}", out)
        self.assertIn("is not part of a workspace (no .harness/workspace.toml above it, or its repos globs don't match it)", out)
        self.assertFalse(marker.exists())

    def test_a_step_outside_workspace_mode_keeps_an_inherited_harness_workspace(self):
        repo = Path(self.tmp.name) / "single"
        self.init_repo(repo)
        self.write(repo, ".harness/config.toml", textwrap.dedent("""
            [[step]]
            id = "env"
            kind = "command"
            run = 'printf "%s" "$HARNESS_WORKSPACE" > env.txt'
            """))
        trust_root(repo, self.state, repo)
        with mock.patch.dict(os.environ, {"HARNESS_WORKSPACE": "inherited"}):
            code, out = run_py(SCRIPT, repo, self.state, "checks", "--all", "--no-cache")
        self.assertEqual(code, 0, out)
        self.assertEqual((repo / "env.txt").read_text(), "inherited")

    def verdict_report_at_workspace(self, finding):
        self.write(self.ws, ".harness/reports/v-verify.md",
                   "# Verify: x\n\nVerdict: **PASS** \u00b7 Base: `main` \u00b7 Date: 2026-12-10\n\n"
                   "## Acceptance criteria\n| AC | Verdict | Evidence |\n|---|---|---|\n| AC-1 | PASS | e |\n\n"
                   f"## Gates\nchecks: RESULT PASS (ok 0.1s)\n\n## Findings (confirmed)\n{finding}\n\n"
                   "Dropped as unconfirmed: 0\n\n## Next steps\n1. x\n")
        return ".harness/reports/v-verify.md"

    def test_verdict_at_the_workspace_root_uses_the_workspace_fail_on(self):
        report = self.verdict_report_at_workspace("- [minor] tidy/T1 src/a.py:1 \u2014 meh. Fix: y.")
        self.assertFalse((self.ws / ".harness/config.toml").exists())
        self.assertEqual(self.run_cli("verdict", report), (0, "VERDICT PASS\n"))
        workspace_toml = self.ws / ".harness/workspace.toml"
        workspace_toml.write_text(workspace_toml.read_text() + '\n[verify]\nfail_on = "minor"\n')
        code, out = self.run_cli("verdict", report)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"(?m)^VERDICT FAIL$")
        self.assertRegex(out, r"(?m)^REASON \[minor\] tidy/T1")

    def test_verdict_in_a_single_repo_without_a_config_still_dies(self):
        repo = Path(self.tmp.name) / "single"
        self.init_repo(repo)
        self.write(repo, ".harness/reports/r.md", "Verdict: **PASS**\n")
        code, out = run_py(SCRIPT, repo, self.state, "verdict", ".harness/reports/r.md")
        self.assertEqual(code, 2, out)
        self.assertIn("no config at", out)

    def test_workspace_findings_need_the_repo_when_a_path_is_in_two_repos(self):
        finding = "- [blocker] security/V1 {} — raw query. Fix: bind it."
        self.write(self.ws, ".harness/reports/2026-01-01-audit.md",
                   "# Audit\n\n## Findings by area\n### api\n" + "\n".join([
                       finding.format("contract.txt:1"), finding.format("api:contract.txt:1")]) + "\n")
        code, out = self.run_cli("findings", "record", str(self.ws / ".harness/reports/2026-01-01-audit.md"))
        self.assertEqual(code, 0, out)
        self.assertIn("WARN contract.txt exists in api, web: cite it as <repo>:contract.txt", out)
        self.assertIn("NEW F-2 [blocker] security/V1 api:contract.txt", out)
        ledger = (self.ws / ".harness/findings.json").read_text()
        self.assertRegex(ledger, r'"line_hash": "[0-9a-f]{12}"')

    def test_worktree_outside_the_workspace_still_finds_it(self):
        repo = self.ws / "projects/api"
        worktree = Path(self.tmp.name) / "api-wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/wt", str(worktree)], cwd=repo, check=True)
        _, where = self.run_cli("where", cwd=worktree)
        self.assertEqual(where.strip(), str(self.ws / ".harness/repos/api"))

    def test_workspace_and_member_repo_steps_are_each_trusted_for_their_own_root(self):
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE + '\n[[step]]\nid = "mark"\nkind = "command"\nrun = "touch ws-marker.txt"\n')
        code, out = self.run_cli("checks", "--workspace", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED mark: touch ws-marker.txt", out)
        self.assertIn("UNTRUSTED both-repos-present: test -d projects/api && test -d projects/web", out)
        self.assertRegex(out, self.next_line(self.ws))
        self.assertFalse((self.ws / "ws-marker.txt").exists())
        code, out = self.run_cli("--repo", "api", "checks", "--all", trusted=False)
        self.assertEqual(code, 2, out)
        self.assertIn("UNTRUSTED own: echo in-$(basename $(pwd))", out)
        api = self.ws / "projects/api"
        self.assertRegex(out, self.next_line(api))
        self.assertFalse((self.ws / ".harness/repos/api/logs/own.log").exists())
        self.trust(self.ws)  # the workspace root does not vouch for a member repo
        self.assertEqual(self.run_cli("--repo", "api", "checks", "--all", trusted=False)[0], 2)
        self.assertEqual(self.run_cli("checks", "--workspace", trusted=False)[0], 0)
        self.assertTrue((self.ws / "ws-marker.txt").exists())
        self.trust(api)
        self.assertEqual(self.run_cli("--repo", "api", "checks", "--all", trusted=False)[0], 0)

    def test_workspace_steps_run_from_the_workspace_root(self):
        code, out = self.run_cli("checks", "--workspace")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS both-repos-present", out)
        self.assertIn("PASS contract-sync", out)
        self.write(self.ws / "projects/web", "contract.txt", "v2\n")
        code, out = self.run_cli("checks", "--workspace", cwd=self.ws / "projects/web")
        self.assertEqual(code, 1, out)
        self.assertIn("RESULT FAIL: contract-sync", out)

    def test_state_covers_workspace_config_and_finds_workspace_specs(self):
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", "## Acceptance criteria\n- [ ] AC-1: works\n")
        state = lambda: re.search(r"STATE (\w+)", self.run_cli("--repo", "api", "scope", "--spec", "2026-01-01-x.md")[1]).group(1)
        first = state()
        self.assertEqual(first, state())
        self.write(self.ws, ".harness/workspace.toml", WORKSPACE + "\n[models]\nreviewer = \"opus\"\n")
        self.assertNotEqual(first, state())

    def test_nested_repos_are_reported_before_a_workspace_exists(self):
        (self.ws / ".harness/workspace.toml").unlink()
        code, out = self.run_cli("workspace")
        self.assertIn("WORKSPACE none", out)
        self.assertIn("NESTED 2 git repo(s)", out)
        self.assertIn("projects/api", out)

    def test_spec_check_validates_repo_tags_in_a_workspace(self):
        spec = textwrap.dedent("""
            ---
            title: X
            status: approved
            created: 2026-01-01
            base: { api: main }
            repos: [api, nope]
            ---
            ## Goal
            g
            ## Approach
            a

            Docs: none
            ## Tasks
            - [ ] T1 [api]: a
            - [ ] T2: b
            - [ ] T3 [web]: c
            ## Acceptance criteria
            - [ ] AC-1: ok
              - method: test
              - how: t
              - source: agent
        """).lstrip()
        self.write(self.ws, ".harness/specs/2026-01-01-x.md", spec)
        code, out = self.run_cli("spec-check", "2026-01-01-x.md")
        self.assertEqual(code, 1, out)
        self.assertIn("repos: 'nope' is not a workspace repo", out)
        self.assertIn("task T2 has no [repo] tag", out)
        self.assertIn("task T3: [web] is not in repos", out)

    def test_repo_without_config_points_to_its_workspace_path(self):
        code, out = self.run_cli("--repo", "web", "checks", "--all")
        self.assertEqual(code, 2)
        self.assertIn(str(self.ws / ".harness/repos/web/config.toml"), out)


if __name__ == "__main__":
    unittest.main()

# Workspace mode

For a system split across several git repos (services, frontends, a contracts repo) that live under one folder: the **workspace**. The workspace is itself a git repo (the environment repo: agent setup, docs, harness files); the service repos are cloned inside it and ignored by it.

`harness.py workspace` tells you which mode you're in. `WORKSPACE none` means single-repo mode: ignore this file. Otherwise it prints the workspace and one `REPO <name> <path> | branch | changed | config` line per repo.

## Layout

```
<workspace>/                     the environment repo; run Claude here
  CLAUDE.md                      the system map: which service calls which, contracts, ports
  .mcp.json                      shared MCP servers, such as the task tracker
  .harness/
    workspace.toml               [workspace] repos globs, tables every repo inherits, cross-repo [[step]]s
    repos/<name>/config.toml     one repo's steps and overrides (same format as a single-repo config)
    repos/<name>/logs/           that repo's step logs and pass cache (gitignored)
    specs/  reports/             all specs and reports, single-repo and cross-repo
    logs/                        workspace step logs (gitignored)
  projects/...                   the service repos (ignored by the environment repo)
```

- A repo's config inherits every table of `workspace.toml` except `[workspace]` and its `[[step]]`s; a key set in the repo's config wins. Put shared conventions, models, `plan.default_acs`, and `[tracker]` in `workspace.toml`. Lists are replaced, not merged: a repo's `conventions.commit_scopes` is that repo's whole list.
- The workspace's own `[[step]]`s check what no single repo can: contract compatibility, cross-service integration tests. They run from the workspace root with `checks --workspace`, and can't be `optional`. Steps (a repo's too) can use `{workspace}` for the workspace root, e.g. `run = "node {workspace}/dev/check-contract.mjs"`.
- Commit `workspace.toml`, `repos/*/config.toml`, `specs/`, and `findings.json` (the findings ledger, one for the workspace; its paths carry the repo, `gateway:internal/x.go`) in the environment repo, so a clone carries the whole setup. Ignore `.harness/**/logs/`, `.harness/**/proof/`, and `.harness/timing.json`.
- Proof that spans repos (an end-to-end stack under `dev/`) goes in `workspace.toml`: `run = "{workspace}/dev/proof.sh {scenario} {out}"`. Files land in `<workspace>/.harness/proof/<spec>/`.

## Running the CLI

- Add `--repo <name>` before the subcommand for every repo command: `harness.py --repo gateway scope`, `harness.py --repo gateway checks --on build`. Without it the CLI acts on the repo of the current folder, which at the workspace root is the environment repo.
- `harness.py checks --workspace [--on <stage>] [--only <ids>]` runs the workspace steps. They are never cached.
- `harness.py --repo <name> where` prints that repo's harness folder (`.harness/repos/<name>`). Specs and reports always go to `<workspace>/.harness/specs` and `<workspace>/.harness/reports`.

## Subagent briefs

Every builder, reviewer, and verifier brief names the repo's absolute path as `Repo: <path>` (several for the ac-verifier: `Repos: <name>=<path>, ...`). File paths in the brief are relative to that repo. In a report, a finding cites `<repo>:<path>:<line>` so the findings ledger knows which repo it is in; triage adds the repo to findings a reviewer cited without it. The agents run git and project commands there.

## Specs

A spec that touches more than one repo is a cross-repo spec. Its frontmatter adds:

```yaml
repos: [gateway, agent]          # every repo the spec changes
base: { gateway: main, agent: main }
branch: feat/<slug>              # the same branch name in every repo
```

Prefix each task with its repo: `- [ ] T1 [gateway]: ...`. An AC that spans repos (agent registers through the gateway) names its method: a test in one repo that exercises the other's contract, or a workspace step (`command`, how: `checks --workspace --only <id>`). A spec for one repo has `repos: [<name>]`.

## Per skill

- **init**: at the workspace root, when the user wants several repos verified, write `.harness/workspace.toml` from `${CLAUDE_PLUGIN_ROOT}/templates/workspace.toml` with the `repos` globs and the shared tables, then run the normal detection for each repo (read its manifests by path) and write `.harness/repos/<name>/config.toml` with only its steps and differences. Add `.harness/**/logs/` to the environment repo's `.gitignore`. Ask the user to trust the commands of both the workspace root and each repo (give the user `! python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trust.py" <root>` for each; it lists the commands and prints a second line with a one-time token; only that line records). Smoke-test with `--repo <name> scope` per repo and `checks --workspace --on verify`.
- **plan**: read the workspace `CLAUDE.md` and the docs it names to find which repos the feature touches, then each touched repo's config (`--repo <name> scope`). Write the spec to the workspace's `specs/`. Default ACs come from the merged config of each touched repo; list each once.
- **build**: create `branch:` in every repo of the spec (from its `base:`). Plan units per repo; a unit never owns files in two repos. After each batch, run `--repo <name> checks --on build --spec <spec>` for each repo the batch touched, all in one message, and `checks --workspace --on build` if any workspace step runs on `build`. Commit per repo, in that repo's format. In the tracker, name the repo in each task-done event.
- **verify**: for each repo in `repos:`, run `--repo <name> scope --spec <spec>` (with `--with`/`--only` when given), and in one message `--repo <name> checks --spec <spec>` (same flags), `git --spec <spec>`, and `naming` for every repo plus `checks --workspace`, together with one quality reviewer per repo (each with its repo's review steps from its `scope`). Each repo runs the `--with`/`--only` and `steps:` ids its config has. The ac-verifier gets every repo path. The report's header has one State per repo: `State: gateway=<state>, agent=<state>`. Answer from an earlier PASS report only when every repo's `scope` prints `VERIFIED` with that report. Gate results are listed per repo, one `<repo> checks: RESULT <PASS|FAIL>` line each, and a fix round writes lines only for the repos it reran. `findings record` and `verdict <report>` run at the workspace root, without `--repo`.
- **audit**: with `--repo <name>`, audit that repo; without, audit every repo that has a config, one area set per repo, and grade each repo in its own scorecard column.

## Tracker

One board for the whole workspace, whichever tracker it is: set `[tracker]` in `workspace.toml`. A cross-repo spec is one card or task; name its repos with the tracker's labels, tags, or components (one per repo) so the board can be filtered by service.

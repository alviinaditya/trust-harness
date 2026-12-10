# Notes system

Two services in `projects/`, each its own git repo, ignored by this environment repo (`harness/gitignore` is its `.gitignore`).

- `projects/api`: Go, stdlib only, serves notes on 127.0.0.1:8081. `internal/store` is the only package that keeps notes (API-1).
- `projects/web`: React, Vite, TypeScript. Only `src/api/client.ts` calls fetch (WEB-1). It reads `src/api/routes.json`.
- `contracts/notes.json`: the routes both sides agree on. A change to the API starts there; the `contract` step (`checks --workspace`) fails when the Go route table or the web route table drifts from it.

Verification config: `.harness/` (workspace.toml, repos/api, repos/web). Run harness commands with `--repo api` or `--repo web`.

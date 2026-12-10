// Compares contracts/notes.json with the routes the Go API serves and the web client's route table.
// Run from the workspace root: node dev/check-contract.mjs. Exits 1 and names each missing or extra route.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const read = (file) => JSON.parse(readFileSync(root + file, "utf8")).routes;
const keys = (routes) => new Set(routes.map((r) => `${r.method} ${r.path}`));

const contract = keys(read("contracts/notes.json"));
const sides = {
  "api (go run ./cmd/routes)": keys(JSON.parse(
    execFileSync("go", ["run", "./cmd/routes"], { cwd: root + "projects/api", encoding: "utf8" })).routes),
  "web (src/api/routes.json)": keys(read("projects/web/src/api/routes.json")),
};

let drift = false;
for (const [name, actual] of Object.entries(sides)) {
  for (const route of contract) {
    if (!actual.has(route)) { console.log(`${name}: missing route ${route}`); drift = true; }
  }
  for (const route of actual) {
    if (!contract.has(route)) { console.log(`${name}: extra route ${route}`); drift = true; }
  }
}
process.exit(drift ? 1 : 0);

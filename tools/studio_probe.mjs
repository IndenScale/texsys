// Newline-delimited JSON driver for desktop verification, benchmarks and pytest fixtures.
// Requests travel over the caller's stdin/stdout without a window or network listener.
import { createInterface } from "node:readline";
import { existsSync } from "node:fs";
import path from "node:path";
import { handleFiles } from "../desktop/main/files.mjs";
import { handleGit, stagedCommitDiff } from "../desktop/main/git.mjs";
import { handleSearch } from "../desktop/main/search.mjs";
import { handleTerminal } from "../desktop/main/terminal.mjs";
import { SidecarPool } from "../desktop/main/sidecar.mjs";

const services = {
  files: handleFiles,
  git: handleGit,
  search: handleSearch,
  terminal: handleTerminal,
};
const pool = new SidecarPool({ python: process.env.TEXSYS_PYTHON });
let lease, previous;
try {
  for await (const line of createInterface({ input: process.stdin })) {
    try {
      const { root, build, method, query, body, params } = JSON.parse(line);
      if (root !== previous) {
        await lease?.release();
        lease = pool.acquire(root);
        previous = root;
      }
      const project = existsSync(path.join(root, "texsys.toml"));
      const ctx = {
        root,
        build: build ?? (project ? (await lease.request("workspace.info")).build : "build"),
      };
      if (project) ctx.domain = lease.request;
      const value =
        method.startsWith("domain.") || method.startsWith("workspace.")
          ? await lease.request(method, params ?? { query, body })
          : method === "git.stagedCommitDiff"
            ? await stagedCommitDiff(root, ctx.build, body.snapshot)
            : await services[method.split(".")[0]](ctx, method, query, body);
      process.stdout.write(JSON.stringify({ value }) + "\n");
    } catch (error) {
      process.stdout.write(JSON.stringify({ error: error.message, status: error.status }) + "\n");
    }
  }
} finally {
  await pool.close();
}

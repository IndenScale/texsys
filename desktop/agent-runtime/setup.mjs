// Install only the optional DSH runtime. Existing user profiles and global installs stay in place.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const args = ["ci", "--ignore-scripts", "--no-audit", "--no-fund"];
const npmScript = process.env.npm_execpath;
const launch = npmScript ? [process.execPath, [npmScript, ...args]] : ["npm", args];
const result = spawnSync(...launch, { cwd: root, stdio: "inherit" });
if (result.error) throw result.error;
if (result.status !== 0) process.exit(result.status ?? 1);
fs.writeFileSync(
  path.join(root, "node_modules", ".studio-node"),
  fs.realpathSync.native(process.execPath) + "\n",
  { mode: 0o600 },
);

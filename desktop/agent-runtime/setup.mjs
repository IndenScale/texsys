// Install only the optional DSH runtime. Existing user profiles and global installs stay in place.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const isBun = typeof process.versions?.bun === "string";
const hasBunLock = fs.existsSync(path.join(root, "bun.lock"));
const bunArgs = hasBunLock
  ? ["install", "--frozen-lockfile", "--ignore-scripts"]
  : ["install", "--ignore-scripts"];
const npmArgs = ["ci", "--ignore-scripts", "--no-audit", "--no-fund"];
const npmScript = process.env.npm_execpath;
const launch = isBun
  ? [process.execPath, bunArgs]
  : npmScript
    ? [process.execPath, [npmScript, ...npmArgs]]
    : ["bun", bunArgs];
const result = spawnSync(...launch, { cwd: root, stdio: "inherit" });
if (result.error) throw result.error;
if (result.status !== 0) process.exit(result.status ?? 1);
fs.writeFileSync(
  path.join(root, "node_modules", ".studio-node"),
  fs.realpathSync.native(process.execPath) + "\n",
  { mode: 0o600 },
);

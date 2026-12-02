// Run Node.js test-runner files using Electron's embedded Node runtime when available.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { pathToFileURL } from "node:url";

const repoRoot = fileURLToPath(new URL("..", import.meta.url));
const esbuildPreload = pathToFileURL(
  path.join(repoRoot, "src", "texsys", "assets", "studio", "esbuild.mjs"),
).href;
const desktopPkg = path.join(repoRoot, "desktop", "package.json");
let electronBin = null;
if (fs.existsSync(desktopPkg)) {
  try {
    const require = createRequire(desktopPkg);
    const resolved = require("electron");
    if (typeof resolved === "string" && fs.existsSync(resolved)) {
      electronBin = resolved;
    }
  } catch {
    electronBin = null;
  }
}

const args = process.argv.slice(2);
if (args.length === 0) {
  console.error("Usage: bun tools/run-node-tests.mjs <test-files...>");
  process.exit(2);
}

const bin = electronBin ?? "node";
const existingNodeOptions = process.env.NODE_OPTIONS ? `${process.env.NODE_OPTIONS} ` : "";
const env = {
  ...process.env,
  NODE_OPTIONS: `${existingNodeOptions}--import=${esbuildPreload}`,
  ...(electronBin ? { ELECTRON_RUN_AS_NODE: "1" } : {}),
};
const result = spawnSync(bin, ["--test", ...args], {
  stdio: "inherit",
  env,
});
if (result.error) throw result.error;
process.exit(result.status ?? 1);

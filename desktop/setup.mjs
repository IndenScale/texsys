// npm ci --ignore-scripts installs the locked sources; explicitly install only the desktop binaries.
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
function run(bin, args, options = {}) {
  const result = spawnSync(bin, args, { stdio: "inherit", ...options });
  if (result.error) throw result.error;
  if (result.status !== 0)
    throw new Error(`Command failed: ${path.basename(bin)} (${result.status})`);
}
run(process.execPath, [require.resolve("electron/install.js")]);
const ptyRoot = path.dirname(require.resolve("node-pty/package.json"));
const prebuilt = path.join(ptyRoot, "prebuilds", `${process.platform}-${process.arch}`);
if (existsSync(path.join(prebuilt, "spawn-helper")))
  chmodSync(path.join(prebuilt, "spawn-helper"), 0o755);
if (!existsSync(path.join(prebuilt, process.platform === "win32" ? "conpty.node" : "pty.node"))) {
  const electronVersion = require("electron/package.json").version;
  const rebuildEnv = {
    ...process.env,
    npm_config_runtime: "electron",
    npm_config_target: electronVersion,
    npm_config_disturl: "https://electronjs.org/headers",
  };
  if (typeof process.versions?.bun === "string") {
    run(
      process.platform === "win32" ? "bunx.exe" : "bunx",
      [
        "node-gyp",
        "rebuild",
        `--target=${electronVersion}`,
        "--dist-url=https://electronjs.org/headers",
      ],
      { cwd: ptyRoot, env: rebuildEnv },
    );
  } else {
    run(
      process.platform === "win32" ? "npm.cmd" : "npm",
      ["rebuild", "node-pty", "--build-from-source"],
      { cwd: path.resolve(ptyRoot, "../.."), env: rebuildEnv },
    );
  }
}
// Load the addon with Electron's own Node runtime so a binary mismatch fails during setup.
run(require("electron"), ["-e", 'require("node-pty")'], {
  cwd: path.resolve(ptyRoot, "../.."),
  env: { ...process.env, ELECTRON_RUN_AS_NODE: "1" },
});

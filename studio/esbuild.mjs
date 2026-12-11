// Ensure esbuild-wasm spawns the active JS runtime (e.g. bun or Electron) instead of "node".
import childProcess from "node:child_process";
import { createRequire } from "node:module";

const originalSpawn = childProcess.spawn;
if (!childProcess.spawn.__texsysEsbuildPatched) {
  function patchedSpawn(command, args, options) {
    if (command === "node" && Array.isArray(args) && args[0]?.includes("esbuild-wasm")) {
      return originalSpawn.call(this, process.execPath, args, options);
    }
    return originalSpawn.call(this, command, args, options);
  }
  patchedSpawn.__texsysEsbuildPatched = true;
  childProcess.spawn = patchedSpawn;
}

export function loadEsbuild(anchorPath) {
  const require = createRequire(anchorPath);
  return require("esbuild-wasm");
}

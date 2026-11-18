import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const desktop = fileURLToPath(new URL("../", import.meta.url));
export const repo = path.dirname(path.resolve(desktop));
export let renderer = path.join(desktop, "dist");
// The development entry point uses its own published assets. Production stays in dist.
export function useDevelopmentRenderer(directory) {
  renderer = path.resolve(directory);
}
export const assets = path.join(repo, "src", "texsys", "assets", "studio");

export function pythonExecutable() {
  if (process.env.TEXSYS_PYTHON) {
    if (!path.isAbsolute(process.env.TEXSYS_PYTHON))
      throw new Error("TEXSYS_PYTHON must be an absolute interpreter path.");
    return process.env.TEXSYS_PYTHON;
  }
  const local = path.join(
    repo,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
  if (existsSync(local)) return local;
  return local; // A missing interpreter is reported when a project requests its first domain operation.
}

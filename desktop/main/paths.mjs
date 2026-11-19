import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const desktop = fileURLToPath(new URL("../", import.meta.url));
export const repo = path.dirname(path.resolve(desktop));
export let renderer = path.join(desktop, "dist");
// The development entry point uses its own published assets. Production stays in dist.
export function useDevelopmentRenderer(directory) {
  renderer = path.resolve(directory);
}
const packagedAssets = path.join(desktop, "app-assets");
export const sharedAssets = existsSync(packagedAssets)
  ? packagedAssets
  : path.join(repo, "src", "texsys", "assets");
export const assets = path.join(sharedAssets, "studio");

function packagedPython() {
  const manifest = path.join(desktop, "runtime-python.json");
  if (!existsSync(manifest)) return null;
  try {
    const parsed = JSON.parse(readFileSync(manifest, "utf8"));
    if (typeof parsed?.python === "string" && path.isAbsolute(parsed.python) && existsSync(parsed.python))
      return parsed.python;
  } catch {
    // Ignore malformed runtime metadata and fall back to PATH lookup.
  }
  return null;
}

export function pythonExecutable() {
  if (process.env.TEXSYS_PYTHON) {
    if (!path.isAbsolute(process.env.TEXSYS_PYTHON))
      throw new Error("TEXSYS_PYTHON must be an absolute interpreter path.");
    return process.env.TEXSYS_PYTHON;
  }
  if (sharedAssets === packagedAssets)
    return packagedPython() ?? (process.platform === "win32" ? "python" : "python3");
  const local = path.join(
    repo,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
  return local; // A missing interpreter is reported when a project requests its first domain operation.
}

/** Console scripts from the selected interpreter must be available to project workers and terminals. */
export function withPythonPath(python, env = process.env) {
  if (!path.isAbsolute(python)) return { ...env };
  const bin = path.dirname(python);
  const key =
    process.platform === "win32"
      ? (Object.keys(env).find((name) => name.toUpperCase() === "PATH") ?? "PATH")
      : "PATH";
  const previous = env[key] ?? (process.platform === "win32" ? "" : "/usr/bin:/bin");
  if (previous.split(path.delimiter)[0] === bin) return { ...env };
  return { ...env, [key]: previous ? bin + path.delimiter + previous : bin };
}

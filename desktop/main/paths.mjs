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
export const assets = existsSync(packagedAssets)
  ? path.join(packagedAssets, "studio")
  : path.join(repo, "studio");

function bundledPythonCandidates() {
  return process.platform === "win32"
    ? ["python-runtime/python.exe", "python-runtime/Scripts/python.exe"]
    : ["python-runtime/bin/python3", "python-runtime/bin/python"];
}

function resolvePackagedCandidate(relativePath) {
  if (typeof relativePath !== "string" || !relativePath || path.isAbsolute(relativePath)) {
    return null;
  }
  const candidate = path.resolve(desktop, relativePath);
  const rootWithSep = desktop.endsWith(path.sep) ? desktop : desktop + path.sep;
  if (!candidate.startsWith(rootWithSep)) return null;
  return existsSync(candidate) ? candidate : null;
}

function packagedPython() {
  const manifest = path.join(desktop, "runtime-python.json");
  if (existsSync(manifest)) {
    try {
      const parsed = JSON.parse(readFileSync(manifest, "utf8"));
      const bundled = resolvePackagedCandidate(parsed?.bundledPython);
      if (bundled) return bundled;
      for (const fallback of bundledPythonCandidates()) {
        const resolved = resolvePackagedCandidate(fallback);
        if (resolved) return resolved;
      }
      if (
        typeof parsed?.python === "string" &&
        path.isAbsolute(parsed.python) &&
        existsSync(parsed.python)
      )
        return parsed.python;
    } catch {
      // Ignore malformed runtime metadata and fall back to bundled default or PATH lookup.
    }
  }
  for (const fallback of bundledPythonCandidates()) {
    const resolved = resolvePackagedCandidate(fallback);
    if (resolved) return resolved;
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
  const dirs = [bin];
  if (process.platform === "win32") {
    const scriptsDir = path.join(bin, "Scripts");
    if (existsSync(scriptsDir)) dirs.unshift(scriptsDir);
  }
  const key =
    process.platform === "win32"
      ? (Object.keys(env).find((name) => name.toUpperCase() === "PATH") ?? "PATH")
      : "PATH";
  const previous = env[key] ?? (process.platform === "win32" ? "" : "/usr/bin:/bin");
  const currentEntries = previous ? previous.split(path.delimiter).filter(Boolean) : [];
  const missing = dirs.filter((dir) => !currentEntries.includes(dir));
  if (missing.length === 0) return { ...env };
  return { ...env, [key]: [...missing, ...currentEntries].join(path.delimiter) };
}

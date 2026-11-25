import fs from "node:fs";
import path from "node:path";

export type ResolvedTexsysCommand = {
  command: string;
  baseArgs: string[];
  source: "configured" | "workspace-venv" | "path" | "uv";
};

function isExecutable(filePath: string): boolean {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) return false;
    if (process.platform === "win32") return true;
    fs.accessSync(filePath, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function findInPath(binary: string, envPath = process.env.PATH ?? ""): string | null {
  const exts =
    process.platform === "win32"
      ? (process.env.PATHEXT ?? ".EXE;.CMD;.BAT").split(";").filter(Boolean)
      : [""];
  for (const dir of envPath.split(path.delimiter)) {
    if (!dir) continue;
    for (const ext of exts) {
      const candidate = path.join(dir, binary + ext);
      if (isExecutable(candidate)) return candidate;
    }
  }
  return null;
}

/**
 * Resolve the texsys CLI executable deterministically without requiring Tex Studio.
 */
export function resolveTexsysCommand(
  workspaceRoot: string | undefined,
  configuredPath = "",
  envPath = process.env.PATH ?? "",
): ResolvedTexsysCommand {
  const trimmed = configuredPath.trim();
  if (trimmed) {
    return { command: trimmed, baseArgs: [], source: "configured" };
  }

  const venvBin = process.platform === "win32" ? "Scripts" : "bin";
  const exeName = process.platform === "win32" ? "texsys.exe" : "texsys";
  if (workspaceRoot) {
    const localVenv = path.join(workspaceRoot, ".venv", venvBin, exeName);
    if (isExecutable(localVenv)) {
      return { command: localVenv, baseArgs: [], source: "workspace-venv" };
    }
  }

  const onPath = findInPath("texsys", envPath);
  if (onPath) {
    return { command: onPath, baseArgs: [], source: "path" };
  }

  const uvPath = findInPath("uv", envPath);
  if (uvPath) {
    return { command: uvPath, baseArgs: ["run", "texsys"], source: "uv" };
  }

  return { command: "texsys", baseArgs: [], source: "path" };
}
